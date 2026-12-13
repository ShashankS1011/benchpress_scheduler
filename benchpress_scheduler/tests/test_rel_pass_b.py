"""Pass B, reliability (docs: prod-readiness 11 and 22). One class per finding; each test failed on the code before its fix.

Run: bench --site scheduler.localhost run-tests --app benchpress_scheduler --module benchpress_scheduler.tests.test_rel_pass_b

The race tests use real threads, each with its own database connection and snapshot isolation on (the MariaDB 11.8
default, and CI's), released together by a barrier, as in test_eng_booking.
"""

import json
import threading
import time
import types
from datetime import timedelta
from unittest import mock

import frappe
import frappe.client

from benchpress_scheduler.api import admin as admin_api
from benchpress_scheduler.api import host as host_api
from benchpress_scheduler.api import public
from benchpress_scheduler.engine import booking as eng
from benchpress_scheduler.engine import slots as slot_eng
from benchpress_scheduler.engine import tasks as engine_tasks
from benchpress_scheduler.integrations import google, zoho_calendar, zoho_crm
from benchpress_scheduler.jobs import outbox, runner, tasks
from benchpress_scheduler.notify import delivery, ics
from benchpress_scheduler.tests import test_eng_booking as eb
from benchpress_scheduler.tests import test_int_google as g
from benchpress_scheduler.tests import test_int_mail as m
from benchpress_scheduler.tests import test_int_zoho_calendar as zc
from benchpress_scheduler.tests import test_int_zoho_crm as crm

TOKEN = "TOKEN-relb-0123456789abcdefghijklmnopqrstuvwx"


def race(names, results=None):
	"""Run `runner.run_job` for every job name at the same moment, one thread and one database connection each."""
	site, sites_path = frappe.local.site, frappe.local.sites_path
	gate = threading.Barrier(len(names))
	results = results if results is not None else {}

	def target(name):
		try:
			frappe.init(site=site, sites_path=sites_path)
			frappe.connect()
			frappe.set_user("Administrator")
			frappe.flags.in_test = True
			frappe.db.sql("SET SESSION innodb_snapshot_isolation = ON")
			# a first read opens the snapshot early, as a worker does when it loads the job
			frappe.db.get_value("Scheduler Job", name, "status")
			gate.wait(10)
			results[name] = runner.run_job(name)
		finally:
			frappe.destroy()

	threads = [threading.Thread(target=target, args=(n,)) for n in names]
	for t in threads:
		t.start()
	for t in threads:
		t.join(60)
	return results


def no_outgoing_mail():
	"""The site has no outgoing account, whatever the demo or the site config holds."""
	from frappe.email.doctype.email_account.email_account import EmailAccount

	frappe.local.outgoing_email_account = {}
	return mock.patch.object(EmailAccount, "find_outgoing", return_value=None)


def job_rows(names):
	return {n: frappe.db.get_value("Scheduler Job", n, ["status", "reason"], as_dict=True) for n in names}


# --------------------------------------------------------------------------- R-01, R-02: mail checks the booking


class TestR01R02MailFollowsTheBooking(m.MailCase):
	def mail_jobs(self, names):
		return [n for n in names if frappe.db.get_value("Scheduler Job", n, "kind") == "mail"]

	def set_status(self, doc, status, bump=True):
		values = {"status": status}
		if bump:
			values["sequence"] = int(doc.sequence or 0) + 1
		frappe.db.set_value("Scheduler Booking", doc.name, values)
		frappe.db.commit()  # nosemgrep

	def test_a_confirmation_that_runs_after_the_cancel_sends_nothing(self):
		self.default_account()
		doc = self.booking(invitee_email="relb.invitee@example.com")
		created = self.mail_jobs(outbox.plan(doc.name, "created", TOKEN))
		frappe.db.commit()  # nosemgrep
		self.set_status(doc, "Cancelled")
		cancelled = self.mail_jobs(outbox.plan(doc.name, "cancelled"))
		frappe.db.commit()  # nosemgrep
		for n in cancelled + created:  # the worker was behind: the cancel mail went first
			runner.run_job(n)
		rows = job_rows(created)
		self.assertEqual({r.status for r in rows.values()}, {"Skipped"}, rows)
		self.assertEqual({r.reason for r in rows.values()}, {"The booking is not confirmed."})
		subjects = [q.subject for q in self.queued(doc)]
		self.assertTrue(subjects and all(s.startswith("Cancelled") for s in subjects), subjects)

	def test_a_retried_confirmation_of_a_cancelled_booking_sends_nothing(self):
		doc = self.booking(invitee_email="relb.invitee@example.com")
		self.expect_fail = True
		with no_outgoing_mail():
			names = self.send(doc, "created", TOKEN)  # no outgoing account yet: Failed
		self.assertEqual({frappe.db.get_value("Scheduler Job", n, "status") for n in names}, {"Failed"})
		self.set_status(doc, "Cancelled")
		self.default_account()
		for n in names:
			outbox.retry(n)
		frappe.db.commit()  # nosemgrep
		for n in names:
			runner.run_job(n)
		self.assertEqual({r.status for r in job_rows(names).values()}, {"Skipped"})
		self.assertEqual(self.queued(doc), [])

	def test_a_reschedule_mail_of_a_cancelled_booking_sends_nothing(self):
		self.default_account()
		doc = self.booking(invitee_email="relb.invitee@example.com")
		moved = self.mail_jobs(outbox.plan(doc.name, "rescheduled", TOKEN))
		frappe.db.commit()  # nosemgrep
		self.set_status(doc, "Cancelled")
		for n in moved:
			runner.run_job(n)
		self.assertEqual({r.status for r in job_rows(moved).values()}, {"Skipped"})

	def test_the_request_mail_still_goes_after_a_quick_accept_but_not_after_a_decline(self):
		self.default_account()
		accepted = self.booking(status="Pending", invitee_email="relb.accepted@example.com")
		declined = self.booking(status="Pending", invitee_email="relb.declined@example.com")
		jobs = {}
		for doc in (accepted, declined):
			jobs[doc.name] = self.mail_jobs(outbox.plan(doc.name, "pending", TOKEN))
		frappe.db.commit()  # nosemgrep
		self.set_status(accepted, "Confirmed", bump=False)  # the request mail carries the only manage link
		self.set_status(declined, "Declined")
		for names in jobs.values():
			for n in names:
				runner.run_job(n)
		self.assertEqual({r.status for r in job_rows(jobs[accepted.name]).values()}, {"Sending"})  # handed to the mail queue
		self.assertEqual({r.status for r in job_rows(jobs[declined.name]).values()}, {"Skipped"})

	def test_a_moved_request_plans_mail_only(self):
		doc = self.booking(status="Pending", location_type="Jitsi", join_url="https://meet.jit.si/relb-room")
		names = outbox.plan(doc.name, "rescheduled", TOKEN)
		frappe.db.commit()  # nosemgrep
		kinds = sorted(frappe.db.get_value("Scheduler Job", n, "kind") for n in names)
		self.assertEqual(kinds, ["mail", "mail"])

	def test_the_moved_request_mail_has_no_invitation_and_no_join_link(self):
		self.default_account()
		doc = self.booking(status="Pending", location_type="Jitsi", join_url="https://meet.jit.si/relb-room",
			invitee_email="relb.invitee@example.com")
		self.send(doc, "rescheduled", TOKEN)
		invitee = self.by_to(self.queued(doc), "relb.invitee@example.com")
		self.assertEqual(invitee.ics, "")
		self.assertNotIn("meet.jit.si", invitee.html + invitee.text)
		self.assertTrue(invitee.subject.startswith("Request moved:"), invitee.subject)
		self.assertIn("still need to accept", invitee.text)
		self.assertIn("Waiting for confirmation", invitee.text)

	def test_the_mailed_invitation_of_an_unconfirmed_booking_has_no_join_link(self):
		doc = self.booking(status="Pending", location_type="Jitsi", join_url="https://meet.jit.si/relb-room")
		self.assertNotIn("meet.jit.si", ics.for_invitee(doc))
		frappe.db.set_value("Scheduler Booking", doc.name, "status", "Confirmed")
		self.assertIn("meet.jit.si", ics.for_invitee(frappe.get_doc("Scheduler Booking", doc.name)))


# --------------------------------------------------------------------------- R-03, R-04: Zoho CRM


class TestR03R04Crm(crm.CrmCase):
	def fake_crm(self, delay=0.0):
		calls = []
		counter = [0]

		def insert(_self, module, records, trigger=None):
			calls.append(("insert", module))
			counter[0] += 1
			time.sleep(delay)
			return [{"details": {"id": f"EVT{counter[0]}"}}]

		def upsert(_self, module, records, duplicate_fields, trigger=None):
			calls.append(("upsert", module))
			return [{"details": {"id": "LEAD1"}}]

		def update(_self, module, record_id, record, trigger=None):
			calls.append(("update", module, record_id))
			return [{"details": {"id": record_id}}]

		patches = [
			mock.patch.object(zoho_crm.ZohoCrm, "insert", insert),
			mock.patch.object(zoho_crm.ZohoCrm, "upsert", upsert),
			mock.patch.object(zoho_crm.ZohoCrm, "update", update),
			mock.patch.object(zoho_crm.ZohoCrm, "require_fields", lambda *a, **k: None),
			mock.patch.object(zoho_crm.ZohoCrm, "find_contact_row", lambda *a, **k: None),
		]
		for p in patches:
			p.start()
			self.addCleanup(p.stop)
		return calls

	def confirm_again(self):
		frappe.db.set_value("Scheduler Booking", self.booking.name, "status", "Confirmed")
		frappe.db.commit()  # nosemgrep

	def test_a_created_job_that_runs_after_the_cancel_creates_nothing(self):
		calls = self.fake_crm()
		frappe.db.set_value("Scheduler Booking", self.booking.name, "status", "Cancelled")
		frappe.db.commit()  # nosemgrep
		self.addCleanup(self.confirm_again)
		_, cancel = self.run_crm("cancelled")
		_, create = self.run_crm("created")
		self.assertEqual(cancel.status, "Skipped")
		self.assertEqual((create.status, create.reason), ("Skipped", "The booking is not confirmed."))
		self.assertEqual(calls, [])
		self.assertEqual(self.external(), {})

	def test_two_jobs_of_one_booking_at_once_make_one_crm_event(self):
		calls = self.fake_crm(delay=1.0)
		names = [self.make_job("crm", provider="Zoho", action=a) for a in ("created", "rescheduled")]
		race(names)
		rows = job_rows(names)
		self.assertEqual([c for c in calls if c[0] == "insert"], [("insert", "Events")], (calls, rows))
		self.assertLessEqual({r.status for r in rows.values()}, {"Sent", "Skipped"}, rows)
		self.assertIn("Sent", {r.status for r in rows.values()}, rows)
		self.assertEqual(self.external()["zoho_event_id"], "EVT1")


# --------------------------------------------------------------------------- R-04: Zoho Calendar


class TestR04ZohoCalendar(zc.CalendarCase):
	def test_two_jobs_of_one_booking_at_once_make_one_calendar_event(self):
		created, updated = [], []

		def create_event(_self, conn, booking, host="", *, conference=""):
			created.append(booking.name)
			time.sleep(1.0)
			return {"event_id": f"cal1|EV{len(created)}"}

		def update_event(_self, conn, external_id, booking, host=""):
			updated.append(external_id)

		with mock.patch.object(zoho_calendar.ZohoCalendar, "create_event", create_event), mock.patch.object(
			zoho_calendar.ZohoCalendar, "update_event", update_event
		):
			names = [self.make_job("calendar", provider="Zoho", action=a) for a in ("created", "rescheduled")]
			race(names)
		rows = job_rows(names)
		self.assertEqual(len(created), 1, (created, rows))
		self.assertEqual({r.status for r in rows.values()} - {"Skipped"}, {"Sent"}, rows)
		self.assertEqual(self.host_row().calendar_event_id, "cal1|EV1")
		self.assertIn(updated, ([], ["cal1|EV1"]))  # the second job saw the first one's event


# --------------------------------------------------------------------------- R-13: Google, calendar and Meet together


class TestR13Google(g.GoogleCase):
	def test_the_calendar_job_and_the_meeting_job_at_once_make_one_event(self):
		self.conn = self.connect()
		self.set_meet()
		created = []

		def create_event(_self, conn, booking, host, *, meet=False):
			created.append(meet)
			time.sleep(1.0)
			return {"event_id": "relbevent1", "meet_state": "success", "meet_url": g.MEET_URL}

		def get_event(_self, conn, event_id):
			return {"event_id": event_id, "meet_state": "success", "meet_url": g.MEET_URL}

		with mock.patch.object(google.GoogleCalendar, "create_event", create_event), mock.patch.object(
			google.GoogleCalendar, "get_event", get_event
		):
			names = [
				self.make_job("calendar", provider="Google", action="created"),
				self.make_job("meeting", provider="Google", action="created"),
			]
			race(names)
		rows = job_rows(names)
		self.assertEqual(len(created), 1, (created, rows))
		self.assertLessEqual({r.status for r in rows.values()}, {"Sent", "Skipped"}, rows)
		self.assertEqual(rows[names[1]].status, "Sent", rows)
		self.assertEqual(frappe.db.get_value("Scheduler Booking", self.booking.name, "join_url"), g.MEET_URL)


# --------------------------------------------------------------------------- R-05: Sent means sent


class TestR05MailDelivery(m.MailCase):
	def setUp(self):
		super().setUp()
		self.default_account()

	def mail_job(self, doc, recipient="invitee"):
		names = [n for n in self.send(doc, "created", TOKEN)]
		for n in names:
			if json.loads(frappe.db.get_value("Scheduler Job", n, "payload") or "{}").get("recipient") == recipient:
				return n
		raise AssertionError("no mail job")

	def queue_of(self, job):
		return frappe.db.get_value("Scheduler Job", job, "response_excerpt").removeprefix(delivery.QUEUE_PREFIX)

	def test_a_mail_job_waits_as_sending_until_the_queue_row_is_sent(self):
		doc = self.booking(invitee_email="relb.invitee@example.com")
		job = self.mail_job(doc)
		self.assertEqual(frappe.db.get_value("Scheduler Job", job, "status"), "Sending")
		self.assertEqual(frappe.db.count("__Auth", {"doctype": "Scheduler Job", "name": job}), 1)  # token kept
		delivery.sync_mail_jobs()
		self.assertEqual(frappe.db.get_value("Scheduler Job", job, "status"), "Sending")  # Not Sent yet
		frappe.db.set_value("Email Queue", self.queue_of(job), "status", "Sent")
		frappe.db.commit()  # nosemgrep
		self.assertEqual(delivery.sync_mail_jobs()["sent"], 1)
		row = frappe.db.get_value("Scheduler Job", job, ["status", "reason"], as_dict=True)
		self.assertEqual((row.status, row.reason), ("Sent", "The email server took this email."))
		self.assertEqual(frappe.db.count("__Auth", {"doctype": "Scheduler Job", "name": job}), 0)

	def test_a_queue_row_in_error_fails_the_job_and_shows_in_health_and_dashboard(self):
		doc = self.booking(invitee_email="relb.invitee@example.com")
		job = self.mail_job(doc, "host")
		frappe.db.set_value("Email Queue", self.queue_of(job), {"status": "Error", "error": "Traceback (most recent call last):\n  File x\nSMTPRecipientsRefused: 550 Mailbox unavailable"})
		frappe.db.commit()  # nosemgrep
		before = admin_api.get_health()["mail_failed_7d"]
		delivery.sync_mail_jobs()
		row = frappe.db.get_value("Scheduler Job", job, ["status", "reason"], as_dict=True)
		self.assertEqual(row.status, "Failed")
		self.assertEqual(row.reason, "mail_failed: The email server did not take this email. SMTPRecipientsRefused: 550 Mailbox unavailable")
		health = admin_api.get_health()
		self.assertEqual(health["mail_failed_7d"], before + 1)
		self.assertIn("mail_failed", host_api.get_dashboard()["warnings"])  # Administrator: every booking
		frappe.set_user(m.H1)
		self.addCleanup(frappe.set_user, "Administrator")
		dash = host_api.get_dashboard()
		self.assertIn("mail_failed", dash["warnings"])
		self.assertEqual(dash["alerts"]["mail_failed"], 1)
		frappe.set_user(m.H2)  # not on that booking
		self.assertNotIn("mail_failed", host_api.get_dashboard()["warnings"])

	def test_a_failed_job_follows_its_queue_row_when_it_is_sent_again_from_desk(self):
		doc = self.booking(invitee_email="relb.invitee@example.com")
		job = self.mail_job(doc)
		frappe.db.set_value("Email Queue", self.queue_of(job), "status", "Error")
		frappe.db.commit()  # nosemgrep
		delivery.sync_mail_jobs()
		self.assertEqual(frappe.db.get_value("Scheduler Job", job, "status"), "Failed")
		frappe.db.set_value("Email Queue", self.queue_of(job), "status", "Sent")
		frappe.db.commit()  # nosemgrep
		delivery.sync_mail_jobs()
		self.assertEqual(frappe.db.get_value("Scheduler Job", job, "status"), "Sent")

	def test_a_queue_row_removed_before_it_was_sent_fails_the_job(self):
		doc = self.booking(invitee_email="relb.invitee@example.com")
		job = self.mail_job(doc)
		frappe.delete_doc("Email Queue", self.queue_of(job), force=True, ignore_permissions=True)
		frappe.db.commit()  # nosemgrep
		delivery.sync_mail_jobs()
		row = frappe.db.get_value("Scheduler Job", job, ["status", "reason"], as_dict=True)
		self.assertEqual((row.status, row.reason), ("Failed", "mail_failed: The email was removed from the queue before it was sent."))

	def test_the_sweep_follows_the_queue(self):
		doc = self.booking(invitee_email="relb.invitee@example.com")
		job = self.mail_job(doc)
		self.assertEqual(frappe.db.get_value("Scheduler Job", job, "status"), "Sending")
		frappe.db.set_value("Email Queue", self.queue_of(job), "status", "Sent")
		frappe.db.commit()  # nosemgrep
		tasks.sweep()
		self.assertEqual(frappe.db.get_value("Scheduler Job", job, "status"), "Sent")


# --------------------------------------------------------------------------- R-09: mail held back until mail is set up


class TestR09MailAfterSetup(m.MailCase):
	def failed_without_mail(self, doc):
		self.expect_fail = True
		with no_outgoing_mail():
			names = self.send(doc, "created", TOKEN)
		self.assertEqual({frappe.db.get_value("Scheduler Job", n, "status") for n in names}, {"Failed"})
		return names

	def test_mail_that_failed_because_email_was_not_set_up_goes_once_it_is(self):
		doc = self.booking(invitee_email="relb.invitee@example.com")
		names = self.failed_without_mail(doc)
		self.default_account()
		tasks.sweep()  # every minute
		self.assertEqual({frappe.db.get_value("Scheduler Job", n, "status") for n in names}, {"Queued"})
		for n in names:
			runner.run_job(n)
		self.assertEqual({frappe.db.get_value("Scheduler Job", n, "status") for n in names}, {"Sending"})
		invitee = self.by_to(self.queued(doc), "relb.invitee@example.com")
		self.assertIn("/book/r#" + TOKEN, invitee.html)  # the held mail still carries the manage link

	def test_cancelled_and_past_bookings_are_not_mailed_later(self):
		cancelled = self.booking(invitee_email="relb.cancelled@example.com")
		past = self.booking(invitee_email="relb.past@example.com")
		held = self.failed_without_mail(cancelled) + self.failed_without_mail(past)
		frappe.db.set_value("Scheduler Booking", cancelled.name, "status", "Cancelled")
		frappe.db.set_value("Scheduler Booking", past.name, {"start_utc": m.future(-3), "end_utc": m.future(-3) + m.timedelta(minutes=30)})
		frappe.db.commit()  # nosemgrep
		self.default_account()
		self.assertEqual(set(delivery.requeue_for_mail_setup()) & set(held), set())

	def test_saving_an_outgoing_account_queues_the_re_send(self):
		self.failed_without_mail(self.booking(invitee_email="relb.invitee@example.com"))
		frappe.enqueue.reset_mock()
		self.default_account()  # inserts and commits: the hook runs after the commit
		methods = [c.args[0] for c in frappe.enqueue.call_args_list if c.args]
		self.assertIn("benchpress_scheduler.notify.delivery.requeue_for_mail_setup", methods)


# --------------------------------------------------------------------------- R-06, R-14: a broken calendar, a stopped scheduler


class TestR06R14Warnings(g.GoogleCase):
	def setUp(self):
		super().setUp()
		self.conn = self.connect()
		self.outgoing_account()

	def outgoing_account(self):
		"""A default outgoing account of our own (CI has none); the site's own default comes back afterwards."""
		site_default = frappe.db.get_value("Email Account", {"default_outgoing": 1}, "name")
		doc = frappe.get_doc(
			{"doctype": "Email Account", "email_account_name": "RELB outgoing", "email_id": "relb.outgoing@example.com",
			 "enable_outgoing": 1, "default_outgoing": 1, "smtp_server": "localhost", "no_smtp_authentication": 1,
			 "awaiting_password": 0}
		).insert(ignore_permissions=True)
		frappe.db.commit()  # nosemgrep
		frappe.local.outgoing_email_account = {}

		def restore():
			frappe.db.rollback()
			frappe.delete_doc("Email Account", doc.name, force=True, ignore_permissions=True)
			if site_default and frappe.db.exists("Email Account", site_default):
				frappe.db.set_value("Email Account", site_default, "default_outgoing", 1)
			for n in frappe.get_all("Email Queue", filters={"reference_doctype": "Scheduler Connection"}, pluck="name"):
				frappe.delete_doc("Email Queue", n, force=True, ignore_permissions=True)
			frappe.local.outgoing_email_account = {}
			frappe.db.commit()  # nosemgrep

		self.addCleanup(restore)

	def reconnect_mails(self):
		return frappe.get_all(
			"Email Queue", filters={"reference_doctype": "Scheduler Connection", "reference_name": self.conn}, fields=["name", "message"]
		)

	def test_the_host_is_mailed_once_when_the_calendar_connection_breaks(self):
		google.set_status(self.conn, "Needs reauth", "Google no longer accepts the saved connection.")
		self.assertIn("sched-connection-check", [k.get("job_id") for k in [c.kwargs for c in frappe.enqueue.call_args_list]])
		from benchpress_scheduler.notify import connection

		self.assertEqual(connection.check_connections()["mailed"], 1)
		self.assertEqual(connection.check_connections()["mailed"], 0)  # once per break
		mails = self.reconnect_mails()
		self.assertEqual(len(mails), 1)
		self.assertIn("Connect your Google account again", mails[0].message)
		self.assertIn("/scheduler/integrations", mails[0].message)
		to = frappe.get_all("Email Queue Recipient", filters={"parent": mails[0].name}, pluck="recipient")
		self.assertEqual(to, [g.HOST_USER])

	def test_the_host_and_the_admin_are_warned_on_the_dashboard_and_in_health(self):
		google.set_status(self.conn, "Needs reauth", "Google no longer accepts the saved connection.")
		health = admin_api.get_health()
		self.assertIn(self.host.name, [c["host"] for c in health["calendars_to_reconnect"]])
		admin = host_api.get_dashboard()  # Administrator has no host profile
		self.assertIn("calendars_need_reconnect", admin["warnings"])
		self.assertIn(self.host.display_name, [c["display_name"] for c in admin["alerts"]["calendars_to_reconnect"]])
		self.as_user(g.HOST_USER)
		mine = host_api.get_dashboard()
		self.assertIn("calendar_needs_reconnect", mine["warnings"])
		self.assertEqual(mine["alerts"]["calendar_provider"], "Google")
		self.assertNotIn("calendars_need_reconnect", mine["warnings"])

	def test_reconnecting_re_queues_the_calendar_jobs_that_failed(self):
		from benchpress_scheduler.notify import connection

		google.set_status(self.conn, "Needs reauth", "Google no longer accepts the saved connection.")
		job = self.make_job("calendar", provider="Google", action="created")
		runner.run_job(job)
		self.assertEqual(frappe.db.get_value("Scheduler Job", job, "status"), "Failed")
		connection.check_connections()
		frappe.enqueue.reset_mock()
		self.conn = self.connect()  # the host connects again
		restore = [c for c in frappe.enqueue.call_args_list if c.args and c.args[0] == "benchpress_scheduler.notify.connection.restored"]
		self.assertEqual(len(restore), 1)
		self.assertEqual(connection.restored(restore[0].kwargs["name"]), [job])
		self.assertEqual(frappe.db.get_value("Scheduler Job", job, "status"), "Queued")
		self.assertIsNone(frappe.db.get_value("Scheduler Connection", self.conn, "reauth_notified_at_utc"))

	def test_a_stopped_scheduler_warns_admins_only(self):
		from benchpress_scheduler.jobs import health

		with mock.patch.object(health, "scheduler_enabled", return_value=False):
			self.assertIn("scheduler_off", host_api.get_dashboard()["warnings"])
			self.as_user(g.HOST_USER)
			self.assertNotIn("scheduler_off", host_api.get_dashboard()["warnings"])


# --------------------------------------------------------------------------- R-07, R-08: hosts, schedules, event types


def own_tests_only(cls):
	"""eb.BookingCase carries its own tests; a subclass here runs only the tests it defines."""
	for name in dir(cls):
		if name.startswith("test_") and name not in cls.__dict__:
			setattr(cls, name, None)
	return cls


@own_tests_only
class TestR07R08Lifecycle(eb.BookingCase):
	def book(self, ev, start=None, **kw):
		return eng.create(ev.name, start or eb.T10, now=eb.NOW, **eb.args(**kw))

	def set_user_enabled(self, user, value):
		frappe.db.set_value("User", user, "enabled", value)
		frappe.db.commit()  # nosemgrep

	def test_a_host_whose_user_is_disabled_offers_no_slots_and_takes_no_booking(self):
		ev = self.event()
		self.assertTrue(slot_eng.compute_slots(ev, eb.TUE, eb.TUE + timedelta(days=1), now=eb.NOW))
		self.set_user_enabled(self.host.user, 0)
		self.addCleanup(self.set_user_enabled, self.host.user, 1)
		self.assertEqual(slot_eng.compute_slots(ev, eb.TUE, eb.TUE + timedelta(days=1), now=eb.NOW), [])
		frappe.local.response = frappe._dict()
		with self.assertRaises(frappe.ValidationError):
			self.book(ev)
		self.assertEqual(eb.code_of(None), "SLOT_TAKEN")
		with self.assertRaises(frappe.DoesNotExistError):
			public.get_public_page(event_ref=ev.route_key)
		with self.assertRaises(frappe.DoesNotExistError):
			public.get_public_page(event_ref="h/" + self.host.slug)
		row = next(r for r in admin_api.list_hosts() if r["name"] == self.host.name)
		self.assertEqual((row["is_active"], row["user_enabled"]), (1, 0))

	def test_the_only_schedule_cannot_be_deleted_while_an_active_event_type_uses_it(self):
		host = eb.make_host("t13only")
		sched = eb.make_schedule(host.name)
		ev = eb.make_event(host=host.name)
		frappe.db.commit()  # nosemgrep
		with self.assertRaises(frappe.ValidationError) as ctx:
			frappe.delete_doc("Scheduler Schedule", sched.name)
		self.assertIn("This is the only schedule, and 1 active event type uses it.", str(ctx.exception))
		frappe.db.rollback()
		self.assertTrue(frappe.db.exists("Scheduler Schedule", sched.name))
		second = eb.make_schedule(host.name)  # with a second schedule the first can go
		frappe.delete_doc("Scheduler Schedule", sched.name)
		frappe.db.set_value("Scheduler Event Type", ev.name, "is_active", 0)  # and the last one once nothing uses it
		frappe.delete_doc("Scheduler Schedule", second.name)
		frappe.db.commit()  # nosemgrep

	def test_a_switched_off_host_keeps_their_upcoming_bookings_movable(self):
		ev = self.event()
		res = self.book(ev)
		frappe.db.commit()  # nosemgrep
		frappe.client.set_value("Scheduler Host", self.host.name, "is_active", 0)  # Settings > People, through REST
		self.addCleanup(lambda: (frappe.client.set_value("Scheduler Host", self.host.name, "is_active", 1), frappe.db.commit()))
		frappe.db.commit()  # nosemgrep
		listed = next(r for r in admin_api.list_hosts() if r["name"] == self.host.name)
		self.assertEqual((listed["is_active"], listed["upcoming"]), (0, 1))
		with self.assertRaises(frappe.ValidationError):
			self.book(ev, start=eb.TUE.replace(hour=11), i=2)  # no new bookings
		moved = eng.reschedule_by_token(res.manage_token, eb.TUE.replace(hour=14), eb.key(), now=eb.NOW)
		self.assertEqual(moved.booking.start_utc, eb.TUE.replace(hour=14))
		eng.cancel_by_token(moved.manage_token, now=eb.NOW)
		self.assertEqual(frappe.db.get_value("Scheduler Booking", res.booking.name, "status"), "Cancelled")

	def test_an_event_type_turned_off_keeps_its_bookings_movable(self):
		ev = self.event()
		res = self.book(ev)
		frappe.db.commit()  # nosemgrep
		frappe.client.set_value("Scheduler Event Type", ev.name, "is_active", 0)  # Event types, through REST
		frappe.db.commit()  # nosemgrep
		listed = next(r for r in host_api.list_event_types(scope="all") if r["name"] == ev.name)
		self.assertEqual((listed["is_active"], listed["upcoming"]), (0, 1))
		with self.assertRaises(frappe.DoesNotExistError):
			public.get_slots(event_ref=ev.route_key, month="2027-01")  # the page itself is gone
		frappe.local.request = types.SimpleNamespace(method="POST", content_length=100, path="/api/method/x", get_data=lambda cache=True: b"")
		frappe.local.request_ip = "10.9.8.7"
		frappe.local.form_dict = frappe._dict(event_ref=ev.route_key)
		self.addCleanup(lambda: setattr(frappe.local, "request", None))
		slots = public.get_slots(event_ref=ev.route_key, month="2027-01", reschedule_token=res.manage_token)["slots"]
		self.assertTrue(slots)
		moved = eng.reschedule_by_token(res.manage_token, eb.TUE.replace(hour=14), eb.key(), now=eb.NOW)
		self.assertEqual(moved.booking.status, "Confirmed")


# --------------------------------------------------------------------------- R-10: reminders that fell due while pending


@own_tests_only
class TestR10Reminders(eb.BookingCase):
	def test_accepting_inside_the_reminder_time_sends_no_reminder(self):
		ev = self.event(requires_confirmation=1, reminders=[{"minutes_before": 1440, "recipient": "Invitee"}])
		res = eng.create(ev.name, eb.T10, now=eb.NOW, **eb.args())  # 26 hours ahead: the reminder is due in 2 hours
		frappe.db.commit()  # nosemgrep
		self.assertEqual(len(frappe.get_doc("Scheduler Booking", res.booking.name).reminders), 1)
		later = eb.T10 - timedelta(hours=2)  # accepted 2 hours before the meeting
		eng.accept(res.booking.name, now=later)
		self.assertEqual(frappe.get_doc("Scheduler Booking", res.booking.name).reminders, [])
		due = [r for r in engine_tasks._due_reminders(later, 1000) if r.parent == res.booking.name]
		self.assertEqual(due, [])


# --------------------------------------------------------------------------- R-11: purge keeps up, reminder scan index


class TestR11Purge(m.MailCase):
	def test_the_purge_removes_every_old_job_not_only_one_batch(self):
		doc = self.booking()
		old = frappe.utils.add_days(frappe.utils.now_datetime(), -400)
		names = []
		for i in range(5):
			job = frappe.get_doc(
				{"doctype": "Scheduler Job", "kind": "webhook", "provider": "Webhook", "action": "created", "status": "Sent",
				 "booking": doc.name, "booking_uid": doc.booking_uid, "idempotency_key": f"relb-purge-{i}-{frappe.generate_hash(length=6)}"}
			).insert(ignore_permissions=True)
			frappe.db.set_value("Scheduler Job", job.name, "modified", old, update_modified=False)
			names.append(job.name)
		frappe.db.commit()  # nosemgrep
		from benchpress_scheduler.benchpress_scheduler.doctype.scheduler_job import scheduler_job

		with mock.patch.object(scheduler_job, "CLEAR_BATCH", 2):
			self.assertGreaterEqual(scheduler_job.SchedulerJob.clear_old_logs(7), 5)
		self.assertEqual(frappe.db.count("Scheduler Job", {"name": ("in", names)}), 0)

	def test_the_reminder_scan_has_an_index(self):
		rows = frappe.db.sql("show index from `tabScheduler Booking Reminder`", as_dict=True)
		by_name = {}
		for r in rows:
			by_name.setdefault(r.Key_name, []).append((r.Seq_in_index, r.Column_name))
		self.assertIn(["sent_at_utc", "due_at_utc"], [[c for _s, c in sorted(cols)] for cols in by_name.values()])


# --------------------------------------------------------------------------- R-12: the time zone patch scans each table once


class TestR12Patch(m.MailCase):
	def test_one_update_per_table_and_every_alias_renamed(self):
		from benchpress_scheduler.patches import canonical_time_zones as patch

		doc = self.booking()
		frappe.db.set_value("Scheduler Booking", doc.name, "invitee_timezone", "Asia/Saigon", update_modified=False)
		frappe.db.set_value("Scheduler Host", self.h2.name, "timezone", "Asia/Calcutta", update_modified=False)
		real = frappe.db.sql
		updates = []

		def counting(query, *a, **k):
			if str(query).lstrip().lower().startswith("update"):
				updates.append(query)
			return real(query, *a, **k)

		with mock.patch.object(frappe.db, "sql", side_effect=counting):
			patch.execute()
		self.assertEqual(len(updates), 4, updates)  # three tables and the workspace default
		self.assertEqual(frappe.db.get_value("Scheduler Booking", doc.name, "invitee_timezone"), "Asia/Ho_Chi_Minh")
		self.assertEqual(frappe.db.get_value("Scheduler Host", self.h2.name, "timezone"), "Asia/Kolkata")
		frappe.db.rollback()
