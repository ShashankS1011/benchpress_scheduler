"""T-11: integration doctypes, outbox, job runner, sweeper, Jitsi, state and busy time.

Run: bench --site scheduler.localhost run-tests --app benchpress_scheduler --module benchpress_scheduler.tests.test_int_jobs

No test uses the network: handlers are fakes, HTTP goes through `responses`. Fixtures use t11.* users.
"""

import re
import socket
import unittest
from datetime import datetime, timedelta
from unittest import mock

import frappe
import responses
from frappe.tests import IntegrationTestCase

from benchpress_scheduler.integrations import busy, jitsi, state
from benchpress_scheduler.integrations.base import ProviderError
from benchpress_scheduler.jobs import outbox, runner, tasks
from benchpress_scheduler.tests.test_doctypes import make_booking, make_event, make_host, make_user

USER = "t11.host@example.com"
USER2 = "t11.host2@example.com"
TOKEN = "RAW-MANAGE-TOKEN-0123456789abcdef"
NEW_DOCTYPES = [
	"Scheduler Job",
	"Scheduler Connection",
	"Scheduler Connection Calendar",
	"Scheduler Webhook",
	"Scheduler Webhook Event",
	"Scheduler Integration Settings",
]


def now():
	return datetime.now().replace(tzinfo=None)


def auth_rows(name):
	return frappe.db.count("__Auth", {"doctype": "Scheduler Job", "name": name})


def job_status(name):
	return frappe.db.get_value("Scheduler Job", name, "status")


class JobCase(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		frappe.set_user("Administrator")
		cls.cleanup_all()
		make_user(USER, ["Scheduler Host"])
		make_user(USER2, ["Scheduler Host"])
		cls.host = make_host(USER, "t11-host")
		cls.host2 = make_host(USER2, "t11-host2")
		cls.event = make_event(host=cls.host.name, slug="t11-call").insert(ignore_permissions=True)
		cls.booking = make_booking(cls.event.name, cls.host.name, uid="bk_" + "1" * 24)
		frappe.db.commit()  # nosemgrep

	@classmethod
	def cleanup_all(cls):
		frappe.db.rollback()
		names = frappe.get_all("Scheduler Job", filters={"booking_uid": ("like", "bk_111%")}, pluck="name")
		for n in names:
			frappe.delete_doc("Scheduler Job", n, force=True, ignore_permissions=True)
		for n in frappe.get_all("Scheduler Webhook", filters={"url": ("like", "%t11-%")}, pluck="name"):
			frappe.delete_doc("Scheduler Webhook", n, force=True, ignore_permissions=True)
		for doctype in ("Scheduler Connection", "Token Cache"):
			for n in frappe.get_all(doctype, filters={"user": ("like", "t11.%")}, pluck="name"):
				frappe.delete_doc(doctype, n, force=True, ignore_permissions=True)
		hosts = frappe.get_all("Scheduler Host", filters={"user": ("like", "t11.%")}, pluck="name")
		events = frappe.get_all("Scheduler Event Type", filters={"host": ("in", hosts or ["~none~"])}, pluck="name")
		for n in frappe.get_all("Scheduler Booking", filters={"event_type": ("in", events or ["~none~"])}, pluck="name"):
			frappe.delete_doc("Scheduler Booking", n, force=True, ignore_permissions=True)
		for n in events:
			frappe.delete_doc("Scheduler Event Type", n, force=True, ignore_permissions=True)
		for n in hosts:
			frappe.db.set_value("Scheduler Host", n, "default_schedule", None)
			frappe.delete_doc("Scheduler Host", n, force=True, ignore_permissions=True)
		for email in (USER, USER2):
			if frappe.db.exists("User", email):
				frappe.delete_doc("User", email, force=True, ignore_permissions=True)
		frappe.db.commit()  # nosemgrep

	@classmethod
	def tearDownClass(cls):
		frappe.set_user("Administrator")
		cls.cleanup_all()
		super().tearDownClass()

	def setUp(self):
		self.enqueued = []
		patcher = mock.patch.object(frappe, "enqueue", side_effect=lambda *a, **k: self.enqueued.append(k.get("name")))
		patcher.start()
		self.addCleanup(patcher.stop)
		# a mail job here waits as Sending, as with a mail server that has not answered yet (test_int_mail.TestSendAtOnce)
		from benchpress_scheduler.notify import mail as _mail

		send_patch = mock.patch.object(_mail, "SEND_AT_ONCE", False)
		send_patch.start()
		self.addCleanup(send_patch.stop)
		self.addCleanup(self.reset)

	def reset(self):
		frappe.db.rollback()
		for kind in ("mail", "webhook", "calendar", "meeting", "crm"):
			runner.register(kind, None, None)
			for p in ("Google", "Zoho"):
				runner.register(kind, p, None)
		for n in frappe.get_all("Scheduler Job", filters={"booking": self.booking.name}, pluck="name"):
			frappe.delete_doc("Scheduler Job", n, force=True, ignore_permissions=True)
		for n in frappe.get_all("Scheduler Webhook", filters={"url": ("like", "%t11-%")}, pluck="name"):
			frappe.delete_doc("Scheduler Webhook", n, force=True, ignore_permissions=True)
		for doctype in ("Scheduler Connection", "Token Cache"):
			for n in frappe.get_all(doctype, filters={"user": ("like", "t11.%")}, pluck="name"):
				frappe.delete_doc(doctype, n, force=True, ignore_permissions=True)
		frappe.db.commit()  # nosemgrep

	def make_job(self, kind="mail", status="Queued", token=None, **kw):
		doc = frappe.get_doc(
			{
				"doctype": "Scheduler Job", "kind": kind, "provider": kw.pop("provider", "Email"), "action": "created",
				"status": status, "booking": self.booking.name, "booking_uid": self.booking.booking_uid,
				"host": kw.pop("host", self.host.name), "attempts": 0, "next_try_at_utc": now(),
				"idempotency_key": f"t11:{frappe.generate_hash(length=12)}", **kw,
			}
		)
		if token:
			doc.handoff = token
		doc.insert(ignore_permissions=True)
		frappe.db.commit()  # nosemgrep
		return doc.name

	def plan_committed(self, event="created", token=None, **kw):
		names = outbox.plan(self.booking.name, event, token, **kw)
		frappe.db.commit()  # nosemgrep
		return names


class TestDoctypes(JobCase):
	def test_all_exist_and_every_secret_is_a_password_field(self):
		for name in NEW_DOCTYPES:
			self.assertTrue(frappe.db.exists("DocType", name), name)
			self.assertEqual(frappe.db.get_value("DocType", name, "module"), "Benchpress Scheduler")
		for name in NEW_DOCTYPES:
			for f in frappe.get_meta(name).fields:
				if re.search(r"token|secret|password|handoff", f.fieldname) and f.fieldtype in ("Data", "Small Text", "Text", "Long Text", "Code", "JSON", "Password"):
					self.assertEqual(f.fieldtype, "Password", f"{name}.{f.fieldname}")
		self.assertEqual(frappe.get_meta("Scheduler Connection").get_field("refresh_token").fieldtype, "Password")
		self.assertEqual(frappe.get_meta("Scheduler Connection").get_field("access_token").fieldtype, "Password")

	def test_job_idempotency_key_is_unique_and_the_composite_index_exists(self):
		self.assertTrue(frappe.get_meta("Scheduler Job").get_field("idempotency_key").unique)
		idx = frappe.db.sql("show index from `tabScheduler Job` where Key_name = 'status_next_try_at_utc_index'")
		self.assertEqual(len(idx), 2)

	def test_no_role_but_system_manager_has_rights(self):
		for name in ("Scheduler Job", "Scheduler Connection", "Scheduler Webhook", "Scheduler Integration Settings"):
			roles = {p.role for p in frappe.get_meta(name).permissions}
			self.assertEqual(roles, {"System Manager"}, name)

	def test_connection_key_is_unique_per_provider_scope_user(self):
		def conn():
			return frappe.get_doc({"doctype": "Scheduler Connection", "provider": "Google", "scope": "Host", "user": USER})

		conn().insert(ignore_permissions=True)
		with self.assertRaises(frappe.UniqueValidationError):
			conn().insert(ignore_permissions=True)

	def test_webhook_rules(self):
		def hook(**kw):
			return frappe.get_doc(
				{"doctype": "Scheduler Webhook", "url": "https://hooks.example.com/t11-a", "scope": "Workspace",
				 "events": [{"event": "booking.created"}], **kw}
			)

		hook().insert(ignore_permissions=True)
		for bad in (
			{"url": "ftp://hooks.example.com/t11"},
			{"url": "https://user:pw@hooks.example.com/t11"},
			{"events": []},
			{"scope": "Team"},
			{"events": [{"event": "booking.created"}, {"event": "booking.created"}]},
		):
			with self.assertRaises(frappe.ValidationError, msg=str(bad)):
				hook(**bad).insert(ignore_permissions=True)


def fake_outgoing_account(testcase, email="t11.outbox@example.com"):
	"""Make `EmailAccount.find_outgoing` answer with a fixture account for this test, so it does not depend on
	the site having (or not having) an outgoing Email Account such as the demo's."""
	from frappe.email.doctype.email_account.email_account import EmailAccount

	account = frappe._dict(name="T11 outbox", email_id=email, default_sender=email, enable_outgoing=1)
	patcher = mock.patch.object(EmailAccount, "find_outgoing", return_value=account)
	patcher.start()
	testcase.addCleanup(patcher.stop)
	return account


def real_outgoing_account(testcase, email="t11.outgoing@example.com"):
	"""A real default outgoing Email Account, for code that sends through Frappe's own mail (User Invitation sends at
	once), so the test does not depend on the site having one (CI has none). Removed, with its queued mail, and the
	site's default put back on cleanup, also after the test commits."""
	site_default = frappe.db.get_value("Email Account", {"default_outgoing": 1}, "name")
	account = frappe.get_doc(
		{"doctype": "Email Account", "email_account_name": "T11 outgoing", "email_id": email, "enable_outgoing": 1,
		 "default_outgoing": 1, "smtp_server": "localhost", "no_smtp_authentication": 1, "awaiting_password": 0}
	).insert(ignore_permissions=True)
	frappe.local.outgoing_email_account = {}

	def restore():
		frappe.db.rollback()
		frappe.db.delete("Email Queue", {"email_account": account.name})
		if frappe.db.exists("Email Account", account.name):
			frappe.delete_doc("Email Account", account.name, force=True, ignore_permissions=True)
		if site_default and frappe.db.exists("Email Account", site_default):
			frappe.db.set_value("Email Account", site_default, "default_outgoing", 1)
		frappe.local.outgoing_email_account = {}
		frappe.db.commit()  # nosemgrep

	testcase.addCleanup(restore)
	return account


def park_other_webhooks(testcase):
	"""Switch off every subscription that is not a test fixture (the demo's), and put them back afterwards."""
	active = frappe.get_all("Scheduler Webhook", filters={"is_active": 1, "url": ("not like", "%t11-%")}, pluck="name")
	for n in active:
		frappe.db.set_value("Scheduler Webhook", n, "is_active", 0)
	frappe.db.commit()  # nosemgrep

	def restore():
		for n in active:
			if frappe.db.exists("Scheduler Webhook", n):
				frappe.db.set_value("Scheduler Webhook", n, "is_active", 1)
		frappe.db.commit()  # nosemgrep

	testcase.addCleanup(restore)


class TestOutbox(JobCase):
	def setUp(self):
		super().setUp()
		park_other_webhooks(self)

	def test_plan_inserts_rows_and_rollback_leaves_none(self):
		names = outbox.plan(self.booking.name, "created", TOKEN)
		self.assertTrue(names)
		self.assertEqual(frappe.db.count("Scheduler Job", {"name": ["in", names]}), len(names))
		frappe.db.rollback()
		self.assertEqual(frappe.db.count("Scheduler Job", {"name": ["in", names]}), 0)
		self.assertEqual(frappe.db.count("__Auth", {"doctype": "Scheduler Job", "name": ["in", names]}), 0)
		self.assertEqual(self.enqueued, [], "a rollback must not enqueue")

	def test_created_plans_one_row_per_effect(self):
		names = self.plan_committed("created", TOKEN)
		rows = frappe.get_all("Scheduler Job", filters={"name": ["in", names]}, fields=["kind", "provider", "host"])
		kinds = sorted(r.kind for r in rows)
		self.assertEqual(kinds, ["calendar", "crm", "mail", "mail"])  # invitee + one host; no webhook, Jitsi needs no job

	def test_commit_enqueues_every_job_once(self):
		names = self.plan_committed("created")
		self.assertCountEqual(self.enqueued, names)

	def test_plan_is_idempotent_for_the_same_event_and_sequence(self):
		first = self.plan_committed("created")
		second = self.plan_committed("created")
		self.assertTrue(first)
		self.assertEqual(second, [])

	def test_pending_plans_only_mail_and_cancel_adds_meeting_for_provider_locations(self):
		pending = self.plan_committed("pending")
		self.assertEqual({r.kind for r in frappe.get_all("Scheduler Job", filters={"name": ["in", pending]}, fields=["kind"])}, {"mail"})
		self.booking.db_set("location_type", "Google Meet")
		try:
			cancelled = self.plan_committed("cancelled")
			kinds = [r.kind for r in frappe.get_all("Scheduler Job", filters={"name": ["in", cancelled]}, fields=["kind"])]
			self.assertIn("meeting", kinds)
		finally:
			self.booking.db_set("location_type", None)
			frappe.db.commit()  # nosemgrep

	def test_webhook_rows_follow_matching_active_subscriptions(self):
		def hook(scope, **kw):
			return frappe.get_doc(
				{"doctype": "Scheduler Webhook", "url": "https://hooks.example.com/t11-" + scope[0], "scope": scope,
				 "events": [{"event": "booking.created"}], **kw}
			).insert(ignore_permissions=True).name

		on = hook("Workspace")
		mine = hook("Event Type", event_type=self.event.name)
		other_event = make_event(host=self.host2.name, slug="t11-other").insert(ignore_permissions=True)
		other = hook("Event Type", event_type=other_event.name)
		paused = hook("Workspace", is_active=0)
		cancelled_only = frappe.get_doc(
			{"doctype": "Scheduler Webhook", "url": "https://hooks.example.com/t11-c", "scope": "Workspace",
			 "events": [{"event": "booking.cancelled"}]}
		).insert(ignore_permissions=True).name
		names = self.plan_committed("created")
		hooks = {r.webhook for r in frappe.get_all("Scheduler Job", filters={"name": ["in", names], "kind": "webhook"}, fields=["webhook"])}
		self.assertEqual(hooks, {on, mine})
		for n in (other, paused, cancelled_only):
			self.assertNotIn(n, hooks)
		frappe.delete_doc("Scheduler Event Type", other_event.name, force=True, ignore_permissions=True)
		frappe.db.commit()  # nosemgrep

	def test_status_for(self):
		names = self.plan_committed("created")
		rows = outbox.status_for(self.booking.name)
		self.assertEqual(len(rows), len(names))
		self.assertEqual(set(rows[0]), {"kind", "provider", "status", "reason", "at"})
		self.assertTrue(all(r["status"] == "Queued" for r in rows))

	def test_status_for_with_audience_says_who_each_mail_is_for(self):
		# T-50 (48-ceo-review M5): the booking sheet labels each email by its audience; other kinds carry "".
		self.plan_committed("created")
		rows = outbox.status_for(self.booking.name, with_audience=True)
		mails = [r for r in rows if r["kind"] == "mail"]
		self.assertEqual([r["audience"] for r in mails], ["invitee"] + ["host"] * (len(mails) - 1))
		self.assertGreater(len(mails), 1, "the fixture booking has a host, so a host mail is planned")
		self.assertTrue(all(r["audience"] == "" for r in rows if r["kind"] != "mail"))

	def test_a_job_payload_never_holds_the_token(self):
		names = self.plan_committed("created", TOKEN)
		for r in frappe.get_all("Scheduler Job", filters={"name": ["in", names]}, fields=["payload", "reason"]):
			self.assertNotIn(TOKEN, f"{r.payload} {r.reason}")


class TestRunner(JobCase):
	def test_nothing_connected_crm_and_calendar_are_skipped_with_the_right_words(self):
		names = self.plan_committed("created")
		runner.register("mail", None, lambda job: None)
		for n in names:
			runner.run_job(n)
		by_kind = {}
		for r in frappe.get_all("Scheduler Job", filters={"name": ["in", names]}, fields=["kind", "status", "reason"]):
			by_kind.setdefault(r.kind, []).append(r)
		self.assertEqual([(r.status, r.reason) for r in by_kind["crm"]], [("Skipped", "Zoho is not connected.")])
		self.assertEqual([(r.status, r.reason) for r in by_kind["calendar"]], [("Skipped", "The host has no calendar connected.")])
		self.assertTrue(all(r.status == "Sent" for r in by_kind["mail"]))

	def test_running_a_sent_job_again_changes_nothing(self):
		calls = []
		runner.register("mail", None, lambda job: calls.append(job.name))
		name = self.make_job()
		self.assertEqual(runner.run_job(name), "ran")
		before = frappe.db.get_value("Scheduler Job", name, ["status", "attempts", "modified"], as_dict=True)
		self.assertEqual(before.status, "Sent")
		self.assertEqual(runner.run_job(name), "ignored")
		self.assertEqual(frappe.db.get_value("Scheduler Job", name, ["status", "attempts", "modified"], as_dict=True), before)
		self.assertEqual(len(calls), 1)

	def test_a_missing_job_does_not_raise(self):
		self.assertEqual(runner.run_job("no-such-job"), "missing")

	def test_a_handler_without_an_installation_fails_honestly(self):
		name = self.make_job(kind="webhook", provider="Webhook")
		with mock.patch.dict(runner.HANDLERS):
			del runner.HANDLERS[("webhook", None)]
			runner.run_job(name)
		self.assertEqual(job_status(name), "Failed")
		self.assertIn("not available", frappe.db.get_value("Scheduler Job", name, "reason"))

	def test_every_exception_is_caught_and_logged_without_the_secret(self):
		def boom(job):
			secret_token = "FAKE-OAUTH-TOKEN-9876543210abcdef"
			raise RuntimeError(f"upstream said Authorization: Bearer {secret_token}")

		runner.register("mail", None, boom)
		name = self.make_job()
		before = frappe.db.count("Error Log")
		self.assertEqual(runner.run_job(name), "ran")  # nothing raised
		self.assertEqual(job_status(name), "Failed")
		reason = frappe.db.get_value("Scheduler Job", name, "reason")
		self.assertNotIn("9876543210", reason)
		self.assertEqual(frappe.db.count("Error Log"), before + 1)
		logged = frappe.get_all("Error Log", fields=["error", "method"], order_by="creation desc", limit=1)[0]
		self.assertNotIn("9876543210", logged.error or "")
		self.assertNotIn("secret_token", logged.error or "")  # no local variables

	def test_retryable_error_schedules_a_retry_then_dies_after_the_last_attempt(self):
		def down(job):
			raise ProviderError("server_error", True, "503 from provider")

		runner.register("mail", None, down)
		name = self.make_job()
		runner.run_job(name)
		row = frappe.db.get_value("Scheduler Job", name, ["status", "attempts", "next_try_at_utc"], as_dict=True)
		self.assertEqual((row.status, row.attempts), ("Retrying", 1))
		self.assertGreater(row.next_try_at_utc, now() + timedelta(seconds=30))
		self.assertEqual(runner.run_job(name), "not_due")
		frappe.db.set_value("Scheduler Job", name, {"attempts": runner.MAX_ATTEMPTS - 1, "next_try_at_utc": now()})
		frappe.db.commit()  # nosemgrep
		runner.run_job(name)
		self.assertEqual(job_status(name), "Dead")

	def test_non_retryable_error_is_failed_with_a_reason(self):
		def refused(job):
			raise ProviderError("forbidden", False, "403 nope")

		runner.register("mail", None, refused)
		name = self.make_job()
		runner.run_job(name)
		self.assertEqual(job_status(name), "Failed")
		self.assertIn("forbidden", frappe.db.get_value("Scheduler Job", name, "reason"))

	def test_handler_result_is_recorded_and_the_excerpt_is_redacted_and_cut(self):
		runner.register("mail", None, lambda job: {"response_code": 202, "response_excerpt": "ok access_token=abc123def456 " + "x" * 900})
		name = self.make_job()
		runner.run_job(name)
		row = frappe.db.get_value("Scheduler Job", name, ["status", "response_code", "response_excerpt"], as_dict=True)
		self.assertEqual((row.status, row.response_code), ("Sent", 202))
		self.assertLessEqual(len(row.response_excerpt), 500)
		self.assertNotIn("abc123def456", row.response_excerpt)

	def test_a_handler_can_report_skipped(self):
		runner.register("mail", None, lambda job: {"status": "Skipped", "reason": "invitee opted out"})
		name = self.make_job()
		runner.run_job(name)
		self.assertEqual(job_status(name), "Skipped")

	# ---- the 5 second sleep budget
	@responses.activate
	def test_a_long_retry_after_reschedules_instead_of_sleeping(self):
		responses.add(responses.GET, "https://api.example.com/x", status=429, headers={"Retry-After": "30"})

		def call(job):
			runner.http("GET", "https://api.example.com/x")

		runner.register("mail", None, call)
		name = self.make_job()
		with mock.patch("time.sleep") as sleep:
			runner.run_job(name)
		sleep.assert_not_called()
		row = frappe.db.get_value("Scheduler Job", name, ["status", "next_try_at_utc"], as_dict=True)
		self.assertEqual(row.status, "Retrying")
		self.assertGreater(row.next_try_at_utc, now() + timedelta(seconds=20))

	@responses.activate
	def test_total_sleep_of_a_job_never_exceeds_five_seconds(self):
		responses.add(responses.GET, "https://api.example.com/y", status=429, headers={"Retry-After": "2"})
		slept = []

		def call(job):
			runner.http("GET", "https://api.example.com/y")

		runner.register("mail", None, call)
		name = self.make_job()
		with mock.patch("time.sleep", side_effect=slept.append):
			runner.run_job(name)
		self.assertLessEqual(sum(slept), runner.SLEEP_BUDGET_SECONDS)
		self.assertEqual(slept, [2.0, 2.0])
		self.assertEqual(job_status(name), "Retrying")

	# ---- the hand-off token
	def test_token_is_readable_by_the_mail_handler_and_gone_after_sent(self):
		seen = []
		runner.register("mail", None, lambda job: seen.append(runner.handoff_token(job)))
		name = self.make_job(token=TOKEN)
		self.assertEqual(auth_rows(name), 1)
		runner.run_job(name)
		self.assertEqual(seen, [TOKEN])
		self.assertEqual(job_status(name), "Sent")
		self.assertEqual(auth_rows(name), 0)
		self.assertFalse(frappe.db.get_value("Scheduler Job", name, "handoff"))

	def test_token_is_gone_after_skipped_and_dead(self):
		runner.register("mail", None, lambda job: {"status": "Skipped", "reason": "no"})
		skipped = self.make_job(token=TOKEN)
		runner.run_job(skipped)
		self.assertEqual(auth_rows(skipped), 0)

		def down(job):
			raise ProviderError("timeout", True, "slow")

		runner.register("mail", None, down)
		dead = self.make_job(token=TOKEN, attempts=runner.MAX_ATTEMPTS - 1)
		runner.run_job(dead)
		self.assertEqual(job_status(dead), "Dead")
		self.assertEqual(auth_rows(dead), 0)

	def test_token_is_kept_while_retrying_and_while_failed_and_retry_sends_the_link(self):
		mails = []
		state_box = {"fail": True}

		def mail(job):
			if state_box["fail"]:
				raise ProviderError("bad_request", False, "mailbox rejected")
			mails.append(f"link#{runner.handoff_token(job)}")

		runner.register("mail", None, mail)
		name = self.make_job(token=TOKEN)
		runner.run_job(name)
		self.assertEqual(job_status(name), "Failed")
		self.assertEqual(auth_rows(name), 1, "a Failed job keeps its token so Retry can still send the link")
		state_box["fail"] = False
		self.assertTrue(outbox.retry(name)["queued"])
		frappe.db.commit()  # nosemgrep
		self.assertIn(name, self.enqueued)
		runner.run_job(name)
		self.assertEqual(mails, [f"link#{TOKEN}"])
		self.assertEqual(job_status(name), "Sent")
		self.assertEqual(auth_rows(name), 0)

	def test_retry_refuses_a_sent_job(self):
		runner.register("mail", None, lambda job: None)
		name = self.make_job()
		runner.run_job(name)
		self.assertFalse(outbox.retry(name)["queued"])
		self.assertEqual(job_status(name), "Sent")


class TestSweep(JobCase):
	def test_sweep_requeues_due_queued_and_retrying_only(self):
		past, future = now() - timedelta(minutes=5), now() + timedelta(hours=1)
		due_q = self.make_job(next_try_at_utc=past)
		due_r = self.make_job(status="Retrying", next_try_at_utc=past)
		later = self.make_job(status="Retrying", next_try_at_utc=future)
		sent = self.make_job(status="Sent", next_try_at_utc=past)
		failed = self.make_job(status="Failed", next_try_at_utc=past)
		names = tasks.sweep()
		self.assertIn(due_q, names)
		self.assertIn(due_r, names)
		for n in (later, sent, failed):
			self.assertNotIn(n, names)
		self.assertCountEqual([n for n in self.enqueued if n in (due_q, due_r, later, sent, failed)], [due_q, due_r])

	def test_sweep_never_raises(self):
		with mock.patch.object(outbox, "enqueue_jobs", side_effect=RuntimeError("redis down")):
			self.assertEqual(tasks.sweep(), [])

	def test_a_stale_running_job_is_rescued(self):
		name = self.make_job(status="Running", attempts=1)
		frappe.db.set_value("Scheduler Job", name, "modified", now() - timedelta(hours=1), update_modified=False)
		frappe.db.commit()  # nosemgrep
		names = tasks.sweep()
		self.assertIn(name, names)
		self.assertEqual(job_status(name), "Retrying")

	def test_a_fresh_running_job_is_left_alone(self):
		name = self.make_job(status="Running", attempts=1)
		tasks.sweep()
		self.assertEqual(job_status(name), "Running")

	def test_old_finished_jobs_go_and_expired_failed_tokens_are_dropped(self):
		from benchpress_scheduler.benchpress_scheduler.doctype.scheduler_job.scheduler_job import SchedulerJob

		old = self.make_job(status="Sent")
		fresh = self.make_job(status="Sent")
		frappe.db.set_value("Scheduler Job", old, "modified", now() - timedelta(days=400), update_modified=False)
		failed = self.make_job(status="Failed", token=TOKEN)
		frappe.db.set_value("Scheduler Booking", self.booking.name, "token_expires_utc", now() - timedelta(days=1), update_modified=False)
		frappe.db.commit()  # nosemgrep
		try:
			SchedulerJob.clear_old_logs(7)
			self.assertGreaterEqual(tasks.remove_expired_handoffs(), 1)
		finally:
			frappe.db.set_value("Scheduler Booking", self.booking.name, "token_expires_utc", None, update_modified=False)
			frappe.db.commit()  # nosemgrep
		self.assertFalse(frappe.db.exists("Scheduler Job", old))
		self.assertTrue(frappe.db.exists("Scheduler Job", fresh))
		self.assertEqual(job_status(failed), "Failed")
		self.assertEqual(auth_rows(failed), 0)


class TestJitsi(unittest.TestCase):
	def test_room_url_shape_and_entropy(self):
		urls = {jitsi.new_room_url("https://meet.example.com") for _ in range(200)}
		self.assertEqual(len(urls), 200)
		for url in urls:
			m = re.fullmatch(r"https://meet\.example\.com/benchpress-([A-Za-z0-9_-]{22,})", url)
			self.assertIsNotNone(m, url)

	def test_trailing_slash_is_trimmed_and_no_http_call_is_made(self):
		with mock.patch.object(socket, "socket", side_effect=AssertionError("network used")), mock.patch(
			"requests.sessions.Session.request", side_effect=AssertionError("http used")
		):
			url = jitsi.new_room_url("https://meet.example.com/")
		self.assertTrue(url.startswith("https://meet.example.com/benchpress-"))

	def test_uses_secrets_token_urlsafe_16(self):
		with mock.patch("secrets.token_urlsafe", return_value="A" * 22) as t:
			self.assertEqual(jitsi.new_room_url("https://j.example.com"), "https://j.example.com/benchpress-" + "A" * 22)
		t.assert_called_once_with(16)

	def test_adapter_returns_a_url(self):
		self.assertTrue(jitsi.Jitsi().create_meeting()["url"].startswith("https://"))


class TestJitsiSettings(JobCase):
	def test_base_comes_from_settings_and_falls_back_to_the_default(self):
		self.assertTrue(jitsi.new_room_url().startswith(jitsi.base_url() + "/benchpress-"))
		self.assertEqual(jitsi.base_url(), "https://meet.jit.si")


def give_google_token(user):
	"""A refresh token in the user's Token Cache of the calendar Connected App, which need not exist here."""
	token_cache = frappe.get_doc(
		{"doctype": "Token Cache", "user": user, "connected_app": state.GOOGLE_CALENDAR_APP, "refresh_token": "FAKE-REFRESH-TOKEN"}
	)
	token_cache.flags.ignore_links = True
	token_cache.insert(ignore_permissions=True)


class ConnectMixin:
	def connect(self, user, provider="Google", **kw):
		doc = frappe.get_doc({"doctype": "Scheduler Connection", "provider": provider, "scope": "Host", "user": user, **kw})
		if provider == "Google":
			give_google_token(user)
		else:
			doc.refresh_token = "FAKE-REFRESH-TOKEN"
		doc.insert(ignore_permissions=True)
		frappe.db.commit()  # nosemgrep
		return doc

class TestState(ConnectMixin, JobCase):
	def test_credential_free_options_are_always_selectable(self):
		opts = {o["type"]: o for o in state.location_options(self.host.name)}
		for t in ("Jitsi", "Custom link", "Phone", "In person"):
			self.assertTrue(opts[t]["selectable"])
		self.assertFalse(opts["Google Meet"]["selectable"])
		self.assertTrue(opts["Google Meet"]["reason"])
		self.assertFalse(opts["Zoho Meeting"]["selectable"])

	def test_card_state_is_never_connected_without_a_client_and_a_recent_call(self):
		self.assertEqual(state.connection_state("Zoho", "Workspace")["state"], "not_configured")
		doc = self.connect(USER)
		with mock.patch.object(state, "google_client_configured", return_value=True):
			s = state.connection_state("Google", "Host", USER)
			self.assertEqual(s["state"], "not_connected")  # token stored, never verified
			frappe.db.set_value("Scheduler Connection", doc.name, "verified_at_utc", now() - timedelta(hours=1))
			self.assertEqual(state.connection_state("Google", "Host", USER)["state"], "connected")
			frappe.db.set_value("Scheduler Connection", doc.name, "verified_at_utc", now() - timedelta(hours=30))
			self.assertEqual(state.connection_state("Google", "Host", USER)["state"], "not_connected")
			frappe.db.set_value("Scheduler Connection", doc.name, {"verified_at_utc": now(), "status": "Needs reauth"})
			self.assertEqual(state.connection_state("Google", "Host", USER)["state"], "needs_reauth")
			frappe.db.set_value("Scheduler Connection", doc.name, "status", "Error")
			self.assertEqual(state.connection_state("Google", "Host", USER)["state"], "error")
		self.assertEqual(state.connection_state("Google", "Host", "nobody@example.com")["state"], "not_connected" if state.google_client_configured() else "not_configured")

	def test_google_meet_needs_the_hosts_own_connection(self):
		self.connect(USER)
		with mock.patch.object(state, "google_client_configured", return_value=True):
			mine = {o["type"]: o for o in state.location_options(self.host.name)}
			other = {o["type"]: o for o in state.location_options(self.host2.name)}
		self.assertTrue(mine["Google Meet"]["selectable"])
		self.assertFalse(other["Google Meet"]["selectable"])

	def test_zoho_meeting_needs_a_verified_data_centre(self):
		self.connect(USER, "Zoho", dc="in")
		with mock.patch.object(state, "zoho_client_configured", return_value=True):
			with mock.patch.object(state, "_verified_dcs", return_value=set()):
				self.assertFalse({o["type"]: o for o in state.location_options(self.host.name)}["Zoho Meeting"]["selectable"])
			with mock.patch.object(state, "_verified_dcs", return_value={"in"}):
				self.assertTrue({o["type"]: o for o in state.location_options(self.host.name)}["Zoho Meeting"]["selectable"])

	def test_event_type_location_check_uses_it(self):
		ev = make_event(host=self.host.name, slug="t11-meet", location_type="Google Meet")
		with self.assertRaises(frappe.ValidationError):
			ev.insert(ignore_permissions=True)


class FakeCalendar:
	def __init__(self, blocks=None, error=None):
		self.blocks, self.error, self.calls = blocks or [], error, 0

	def freebusy(self, conn, start, end):
		self.calls += 1
		if self.error:
			raise self.error
		return self.blocks


class TestBusy(ConnectMixin, JobCase):
	START, END = datetime(2030, 1, 7, 0, 0), datetime(2030, 1, 8, 0, 0)

	def setUp(self):
		super().setUp()
		frappe.cache.delete_keys(busy.CACHE_PREFIX)
		self.addCleanup(frappe.cache.delete_keys, busy.CACHE_PREFIX)

	def test_nothing_connected_returns_empty_and_never_raises(self):
		self.assertEqual(busy.get_busy([self.host.name], self.START, self.END), {})
		self.assertEqual(busy.get_busy([], self.START, self.END), {})
		self.assertEqual(busy.get_busy(None, self.START, self.END), {})

	def test_connected_host_returns_blocks_and_the_result_is_cached(self):
		doc = self.connect(USER)
		doc.append("calendars", {"calendar_id": "primary", "check_conflicts": 1, "is_destination": 1})
		doc.save(ignore_permissions=True)
		frappe.db.commit()  # nosemgrep
		block = (datetime(2030, 1, 7, 9), datetime(2030, 1, 7, 10))
		fake = FakeCalendar([block])
		with mock.patch.object(busy, "_adapter", return_value=fake):
			first = busy.get_busy([self.host.name, self.host2.name], self.START, self.END)
			second = busy.get_busy([self.host.name], self.START, self.END)
		self.assertEqual(first, {self.host.name: [block]})
		self.assertEqual(second, {self.host.name: [block]})
		self.assertEqual(fake.calls, 1)

	def test_calendars_not_checked_for_conflicts_are_ignored(self):
		doc = self.connect(USER)
		doc.append("calendars", {"calendar_id": "primary", "check_conflicts": 0})
		doc.save(ignore_permissions=True)
		frappe.db.commit()  # nosemgrep
		fake = FakeCalendar([(self.START, self.END)])
		with mock.patch.object(busy, "_adapter", return_value=fake):
			self.assertEqual(busy.get_busy([self.host.name], self.START, self.END), {})
		self.assertEqual(fake.calls, 0)

	def test_a_failing_provider_is_swallowed_and_not_asked_again_for_a_minute(self):
		doc = self.connect(USER)
		doc.append("calendars", {"calendar_id": "primary", "check_conflicts": 1})
		doc.save(ignore_permissions=True)
		frappe.db.commit()  # nosemgrep
		for error in (ProviderError("server_error", True, "503"), RuntimeError("bug")):
			fake = FakeCalendar(error=error)
			with mock.patch.object(busy, "_adapter", return_value=fake):
				self.assertEqual(busy.get_busy([self.host.name], self.START, self.END), {})
				self.assertEqual(busy.get_busy([self.host.name], self.START, self.END), {})
			self.assertEqual(fake.calls, 1)
			frappe.cache.delete_keys(busy.CACHE_PREFIX)

	def test_a_missing_adapter_means_no_busy_time(self):
		self.connect(USER)
		with mock.patch.object(busy, "_adapter", return_value=None):
			self.assertEqual(busy.get_busy([self.host.name], self.START, self.END), {})
