"""SEC-05 deploy patches: booking mail moves to Frappe's ``redact_message_after_send``.

Covers ``patches/booking_mail_redacted_by_frappe.py`` (flag unsent booking mail, redact sent booking mail that still
holds a manage link), the sweep it hands over to (``notify/redact.py``: sent mail Frappe left readable, failed mail
deleted after a 3-day grace) and ``patches/activity_log_in_log_settings.py``.

Run: bench --site scheduler.localhost run-tests --module benchpress_scheduler.tests.test_patch_mail_redaction

Rolled back, never committed. The patch and the sweep act on EVERY booking mail of the site, and Frappe's
``EmailQueue.redact_message`` commits (``update_db(commit=True)``). So each test holds the transaction open
(``frappe.db.commit`` does nothing while it runs) and rolls it back afterwards: the site's own mail is never changed.
Fixtures: invented addresses ``*@example.com``, one in-transaction Email Account, Email Queue rows built by
``frappe.sendmail`` exactly as ``notify/mail.py`` queues them.
"""

import email
import re
import unittest
from datetime import timedelta
from unittest import mock

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_to_date, now_datetime

from benchpress_scheduler.compat import MAIL_REDACTION, REDACTED_MESSAGE
from benchpress_scheduler.notify import redact
from benchpress_scheduler.patches import activity_log_in_log_settings, booking_mail_redacted_by_frappe

BOOKING = "Scheduler Booking"
MANAGE_LINK = re.compile(r"/book/r#([A-Za-z0-9_-]+)")


class RolledBackCase(IntegrationTestCase):
	"""Every test runs in one open transaction that is rolled back at its end."""

	def setUp(self):
		super().setUp()
		frappe.set_user("Administrator")
		frappe.db.rollback()  # start clean: nothing of a previous test leaks in
		self.addCleanup(self.restore)
		# hold the transaction open: Frappe's redact_message commits, and the patch touches every booking mail of the
		# site. Patched on the connection object only; reads and writes run for real.
		patcher = mock.patch.object(frappe.local.db, "commit", lambda *args, **kwargs: None)
		patcher.start()
		self.addCleanup(patcher.stop)

	def restore(self):
		frappe.db.rollback()
		for single in ("Log Settings", "Scheduler Settings"):
			frappe.clear_document_cache(single, single)
		frappe.local.outgoing_email_account = {}
		frappe.set_user("Administrator")


@unittest.skipUnless(MAIL_REDACTION, "the patch and the sweep it pairs with need Frappe 16.28+ redaction")
class MailPatchCase(RolledBackCase):
	def setUp(self):
		super().setUp()
		self.uid = frappe.generate_hash(length=8)
		self.sender = f"bp.redact.{self.uid}@example.com"
		frappe.get_doc(
			{
				"doctype": "Email Account",
				"email_account_name": f"BP redact {self.uid}",
				"email_id": self.sender,
				"enable_outgoing": 1,
				"default_outgoing": 0,
				"smtp_server": "localhost",
				"no_smtp_authentication": 1,
				"awaiting_password": 0,
			}
		).insert(ignore_permissions=True)
		frappe.local.outgoing_email_account = {}

	# ---- fixtures
	def queue_mail(self, *, invitee=True, reference_doctype=BOOKING, flag=False, status="Not Sent", age=None):
		"""One queued mail as notify/mail.py writes it. `invitee` mail carries a manage link, host mail does not.
		`age` (timedelta) puts its last change that far in the past. Returns (queue name, token or None)."""
		token = frappe.generate_hash(length=32) if invitee else None
		who = "guest" if invitee else "host"
		link = f'<p><a href="https://scheduler.example.com/book/r#{token}">Reschedule or cancel</a></p>' if token else ""
		queue = frappe.sendmail(
			recipients=[f"bp.{who}.{frappe.generate_hash(length=6)}@example.com"],
			sender=self.sender,
			subject=f"Confirmed: Intro call {self.uid}",
			message=f"<p>Your booking is confirmed.</p>{link}",
			reference_doctype=reference_doctype,
			reference_name=f"bk_{frappe.generate_hash(length=24)}" if reference_doctype == BOOKING else "Administrator",
			add_unsubscribe_link=0,
			delayed=True,
			redact_message_after_send=flag,
		)
		self.assertTrue(queue, "frappe.sendmail queued nothing")
		if token:
			self.assertEqual(self.tokens_in(queue.name), {token}, "fixture: the queued mail must carry its manage link")
		if status != "Not Sent":
			frappe.db.set_value("Email Queue", queue.name, "status", status, update_modified=False)
		if age is not None:
			frappe.db.set_value("Email Queue", queue.name, "modified", now_datetime() - age, update_modified=False)
		return queue.name, token

	# ---- reading the stored copy
	def tokens_in(self, name):
		"""The manage-link tokens in the decoded text parts (HTML and plain text) of the stored mail; finds a token a
		quoted-printable soft line break split in the raw message."""
		raw = frappe.db.get_value("Email Queue", name, "message") or ""
		found = set()
		for part in email.message_from_string(raw).walk():
			if part.is_multipart() or part.get_content_maintype() != "text":
				continue
			body = (part.get_payload(decode=True) or b"").decode(part.get_content_charset() or "utf-8", "replace")
			found.update(MANAGE_LINK.findall(body))
		return found

	def row(self, name):
		return frappe.db.get_value(
			"Email Queue", name, ["status", "redact_message_after_send", "message", "modified"], as_dict=True
		)

	def assertRedacted(self, name, token):
		stored = self.row(name)
		self.assertEqual(self.tokens_in(name), set())
		self.assertNotIn("/book/r#", stored.message)
		self.assertNotIn(token, stored.message)
		self.assertIn(REDACTED_MESSAGE, stored.message)
		# the headers stay: Desk still shows who got which mail
		self.assertIn(f"Confirmed: Intro call {self.uid}", email.message_from_string(stored.message)["Subject"])

	def assertUntouched(self, name, before):
		after = self.row(name)
		self.assertEqual(after.redact_message_after_send, before.redact_message_after_send)
		self.assertEqual(after.message, before.message)
		self.assertEqual(after.status, before.status)

	def run_patch(self):
		booking_mail_redacted_by_frappe.execute()


class TestBookingMailPatch(MailPatchCase):
	def test_unsent_booking_mail_gets_the_flag_and_keeps_its_link(self):
		name, token = self.queue_mail(invitee=True, flag=False, status="Not Sent")
		self.run_patch()
		stored = self.row(name)
		self.assertEqual(stored.redact_message_after_send, 1)
		self.assertEqual(stored.status, "Not Sent")
		# it still has to go out with a working link
		self.assertEqual(self.tokens_in(name), {token})

	def test_sent_booking_mail_from_the_last_day_loses_its_manage_link(self):
		name, token = self.queue_mail(invitee=True, flag=False, status="Sent", age=timedelta(hours=2))
		self.run_patch()
		self.assertRedacted(name, token)
		self.assertEqual(self.row(name).status, "Sent")

	def test_sent_booking_mail_of_any_age_loses_its_manage_link(self):
		"""The old sweep stopped working on Frappe 16.55, so an older sent copy may still hold a live link."""
		name, token = self.queue_mail(invitee=True, flag=False, status="Sent", age=timedelta(days=20))
		self.run_patch()
		self.assertRedacted(name, token)

	def test_unsent_host_mail_is_not_flagged(self):
		"""A host's copy carries no manage link; notify/mail.py queues it without the flag so it stays readable."""
		name, _ = self.queue_mail(invitee=False, flag=False, status="Not Sent")
		before = self.row(name)
		self.run_patch()
		self.assertUntouched(name, before)

	def test_sent_host_mail_from_the_last_day_keeps_its_body(self):
		name, _ = self.queue_mail(invitee=False, flag=False, status="Sent", age=timedelta(hours=2))
		before = self.row(name)
		self.run_patch()
		self.assertUntouched(name, before)
		self.assertNotIn(REDACTED_MESSAGE, self.row(name).message)

	def test_non_booking_mail_is_left_untouched(self):
		other = [
			self.queue_mail(invitee=True, reference_doctype="User", status="Not Sent")[0],
			self.queue_mail(invitee=True, reference_doctype="User", status="Sent", age=timedelta(hours=2))[0],
			self.queue_mail(invitee=True, reference_doctype=None, status="Sent", age=timedelta(hours=2))[0],
		]
		before = {name: self.row(name) for name in other}
		self.run_patch()
		for name in other:
			self.assertUntouched(name, before[name])

	def test_error_booking_mail_keeps_its_body_through_the_patch(self):
		"""A System Manager may still retry it from Desk; only the sweep drops it, after the grace."""
		name, token = self.queue_mail(invitee=True, flag=False, status="Error", age=timedelta(hours=2))
		before = self.row(name)
		self.run_patch()
		after = self.row(name)
		self.assertEqual(after.message, before.message)
		self.assertEqual(after.status, "Error")
		self.assertEqual(self.tokens_in(name), {token})
		# the grace counts from the failure: the patch must not restart it
		self.assertEqual(after.modified, before.modified)

	def test_running_the_patch_twice_changes_nothing_more(self):
		names = {
			"unsent": self.queue_mail(invitee=True, status="Not Sent")[0],
			"sent, last day": self.queue_mail(invitee=True, status="Sent", age=timedelta(hours=2))[0],
			"sent, older": self.queue_mail(invitee=True, status="Sent", age=timedelta(days=2))[0],
			"error": self.queue_mail(invitee=True, status="Error", age=timedelta(hours=2))[0],
			"sent by Frappe, flagged": self.queue_mail(invitee=True, flag=True, status="Sent", age=timedelta(hours=1))[0],
		}
		self.run_patch()
		first = {label: self.row(name) for label, name in names.items()}
		self.run_patch()
		for label, name in names.items():
			second = self.row(name)
			for field in ("status", "redact_message_after_send", "message", "modified"):
				self.assertEqual(second[field], first[label][field], f"{label}: {field} changed on the second run")


class TestBookingMailSweep(MailPatchCase):
	"""notify/redact.py: sent booking mail Frappe left readable is redacted; booking mail in Error keeps its body for
	ERROR_GRACE (3 days) and is then deleted, so a Desk retry can never send a redacted, empty mail."""

	def assertDeleted(self, name):
		self.assertFalse(frappe.db.exists("Email Queue", name))
		self.assertFalse(frappe.db.exists("Email Queue Recipient", {"parent": name}))

	def test_error_mail_from_before_the_deploy_is_deleted_by_the_sweep_after_the_grace(self):
		name, token = self.queue_mail(invitee=True, flag=False, status="Error", age=timedelta(days=4))
		self.run_patch()
		self.assertEqual(self.tokens_in(name), {token})  # the patch itself leaves it
		redact.redact_booking_mail()
		self.assertDeleted(name)

	def test_error_mail_keeps_its_link_inside_the_grace_and_goes_after(self):
		name, token = self.queue_mail(invitee=True, flag=True, status="Error")
		failed_at = self.row(name).modified
		with self.freeze_time(add_to_date(failed_at, days=3, minutes=-1)):
			redact.redact_booking_mail()
		self.assertEqual(self.tokens_in(name), {token})
		with self.freeze_time(add_to_date(failed_at, days=2)):
			redact.redact_booking_mail()
		self.assertEqual(self.tokens_in(name), {token})
		with self.freeze_time(add_to_date(failed_at, days=3, minutes=1)):
			redact.redact_booking_mail()
		self.assertDeleted(name)

	def test_sent_mail_frappe_failed_to_redact_is_redacted_by_the_sweep(self):
		"""Frappe commits Sent before it redacts, and only logs a failed redaction."""
		from frappe.email.doctype.email_queue.email_queue import EmailQueue

		name, token = self.queue_mail(invitee=True, flag=True, status="Not Sent")
		with mock.patch.object(EmailQueue, "redact_message", side_effect=RuntimeError("worker died")):
			frappe.get_doc("Email Queue", name).send()  # under tests Frappe marks it Sent without a mail server
		self.assertEqual(self.row(name).status, "Sent")
		self.assertEqual(self.tokens_in(name), {token})
		redact.redact_booking_mail()
		self.assertRedacted(name, token)

	def test_sweep_leaves_unsent_unflagged_and_host_mail(self):
		unsent, unsent_token = self.queue_mail(invitee=True, flag=True, status="Not Sent", age=timedelta(days=5))
		sent, sent_token = self.queue_mail(invitee=True, flag=False, status="Sent", age=timedelta(days=5))
		host, _ = self.queue_mail(invitee=False, flag=False, status="Error", age=timedelta(days=5))
		host_before = self.row(host)
		redact.redact_booking_mail()
		self.assertEqual(self.tokens_in(unsent), {unsent_token})
		self.assertEqual(self.tokens_in(sent), {sent_token})  # unflagged: the deploy patch handles it
		self.assertUntouched(host, host_before)

	def test_a_second_sweep_finds_nothing_more(self):
		name, token = self.queue_mail(invitee=True, flag=True, status="Sent", age=timedelta(days=4))
		redact.redact_booking_mail()
		self.assertRedacted(name, token)
		first = self.row(name)
		redact.redact_booking_mail()
		self.assertEqual(self.row(name), first)


class TestLogSettingsPatch(RolledBackCase):
	"""patches/activity_log_in_log_settings.py: one Scheduler Job row in Log Settings, with the configured days."""

	def scheduler_job_rows(self):
		return frappe.get_all(
			"Logs To Clear",
			filters={"parent": "Log Settings", "parenttype": "Log Settings", "ref_doctype": "Scheduler Job"},
			pluck="days",
		)

	def drop_scheduler_job_row(self):
		frappe.db.delete("Logs To Clear", {"parent": "Log Settings", "ref_doctype": "Scheduler Job"})
		self.assertEqual(self.scheduler_job_rows(), [])

	def configure(self, days):
		"""The value a site stored before the field left Scheduler Settings (it stays in the Singles table)."""
		singles = frappe.qb.DocType("Singles")
		frappe.db.delete("Singles", {"doctype": "Scheduler Settings", "field": "log_retention_days"})
		frappe.qb.into(singles).columns(singles.doctype, singles.field, singles.value).insert(
			"Scheduler Settings", "log_retention_days", str(days)
		).run()

	def test_creates_one_row_with_the_configured_days(self):
		self.drop_scheduler_job_row()
		self.configure(21)
		activity_log_in_log_settings.execute()
		self.assertEqual(self.scheduler_job_rows(), [21])

	def test_running_it_twice_keeps_one_row(self):
		self.drop_scheduler_job_row()
		self.configure(21)
		activity_log_in_log_settings.execute()
		activity_log_in_log_settings.execute()
		self.assertEqual(self.scheduler_job_rows(), [21])

	def test_an_existing_row_takes_the_configured_days(self):
		self.drop_scheduler_job_row()
		self.configure(7)
		activity_log_in_log_settings.execute()
		self.configure(45)
		activity_log_in_log_settings.execute()
		self.assertEqual(self.scheduler_job_rows(), [45])

	def test_no_value_falls_back_to_seven_days(self):
		self.drop_scheduler_job_row()
		self.configure(0)
		activity_log_in_log_settings.execute()
		self.assertEqual(self.scheduler_job_rows(), [7])
