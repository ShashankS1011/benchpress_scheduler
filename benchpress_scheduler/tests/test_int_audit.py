"""T-47: Track Changes must not leak secrets into Version rows; the daily purge keeps the right rows.

Run: bench --site scheduler.localhost run-tests --app benchpress_scheduler --module benchpress_scheduler.tests.test_int_audit
No network. Fake secrets only.
"""

from datetime import timedelta

import frappe
from frappe.tests import IntegrationTestCase

from benchpress_scheduler.tests.test_int_jobs import JobCase, now

CLIENT_SECRET_1 = "FAKE-zoho-client-secret-AAA111"
CLIENT_SECRET_2 = "FAKE-zoho-client-secret-BBB222"
HOOK_SECRET_1 = "FAKE-webhook-secret-CCC333"
HOOK_SECRET_2 = "FAKE-webhook-secret-DDD444"
TRACKED = [
	"Scheduler Settings", "Scheduler Branding", "Scheduler Team", "Scheduler Event Type", "Scheduler Webhook",
]


def version_text(doctype, docname):
	rows = frappe.get_all("Version", filters={"ref_doctype": doctype, "docname": docname}, fields=["data"])
	return "\n".join(r.data or "" for r in rows)


class TestTrackChanges(IntegrationTestCase):
	def test_track_changes_flags(self):
		for dt in TRACKED:
			self.assertTrue(frappe.get_meta(dt).track_changes, dt)

	def test_webhook_secret_not_in_version(self):
		frappe.set_user("Administrator")
		doc = frappe.get_doc({
			"doctype": "Scheduler Webhook", "url": "https://hooks.example.com/t47", "scope": "Workspace",
			"is_active": 1, "secret": HOOK_SECRET_1, "events": [{"event": "booking.created"}],
		}).insert(ignore_permissions=True)
		self.addCleanup(lambda: (frappe.delete_doc("Scheduler Webhook", doc.name, force=True, ignore_permissions=True), frappe.db.commit()))  # nosemgrep
		doc.reload()
		doc.secret = HOOK_SECRET_2
		doc.url = "https://hooks.example.com/t47b"
		doc.save(ignore_permissions=True, ignore_version=False)
		frappe.db.commit()  # nosemgrep
		text = version_text("Scheduler Webhook", doc.name)
		self.assertIn("t47b", text)  # the change itself is tracked
		self.assertIn("url", text)
		for s in (HOOK_SECRET_1, HOOK_SECRET_2):
			self.assertNotIn(s, text)
			self.assertNotIn(s, "\n".join(frappe.get_all("Version", pluck="data", limit=500) or []))

	def test_client_secret_not_in_version(self):
		frappe.set_user("Administrator")
		doc = frappe.get_doc("Scheduler Integration Settings")
		old = doc.get_password("zoho_client_secret", raise_exception=False)
		old_dc = doc.zoho_dc
		self.addCleanup(lambda: (self._restore(old, old_dc),))
		doc.zoho_client_secret = CLIENT_SECRET_1
		doc.save(ignore_permissions=True, ignore_version=False)
		doc.reload()
		doc.zoho_client_secret = CLIENT_SECRET_2
		new_dc = "eu" if old_dc != "eu" else "com"
		doc.zoho_dc = new_dc
		doc.save(ignore_permissions=True, ignore_version=False)
		frappe.db.commit()  # nosemgrep
		text = version_text("Scheduler Integration Settings", "Scheduler Integration Settings")
		all_text = "\n".join(frappe.get_all("Version", pluck="data", limit=500) or [])
		self.assertIn("zoho_dc", text)  # versions are written, so the absence below means something
		for s in (CLIENT_SECRET_1, CLIENT_SECRET_2):
			self.assertNotIn(s, text)
			self.assertNotIn(s, all_text)

	def _restore(self, old, dc):
		doc = frappe.get_doc("Scheduler Integration Settings")
		doc.zoho_client_secret = old or ""
		doc.zoho_dc = dc
		doc.save(ignore_permissions=True, ignore_version=True)
		frappe.db.commit()  # nosemgrep


class TestDailyPurge(JobCase):
	"""Old finished jobs are removed by Frappe's Log Settings clean-up (findings 1.10), with the retention of
	Settings > Workspace "Keep the activity log for"."""

	def clear_scheduler_jobs(self):
		"""Frappe's own call path (LogSettings.clear_logs), limited to the Scheduler Job row so no other log is cleared."""
		log_settings = frappe.get_single("Log Settings")
		log_settings.logs_to_clear = [row for row in log_settings.logs_to_clear if row.ref_doctype == "Scheduler Job"]
		self.assertEqual(len(log_settings.logs_to_clear), 1)
		log_settings.clear_logs()

	def set_retention(self, days):
		"""Settings > Workspace writes the Scheduler Job row of Frappe's Log Settings itself (System Manager)."""
		from benchpress_scheduler.benchpress_scheduler.doctype.scheduler_job.scheduler_job import set_log_retention

		set_log_retention(days)
		frappe.db.commit()  # nosemgrep

	def retention_in_log_settings(self):
		return frappe.db.get_value("Logs To Clear", {"parent": "Log Settings", "ref_doctype": "Scheduler Job"}, "days")

	def test_scheduler_job_is_a_log_settings_type_with_a_seven_day_default(self):
		from frappe.core.doctype.log_settings.log_settings import _supports_log_clearing

		self.assertTrue(_supports_log_clearing("Scheduler Job"))
		self.assertEqual(frappe.get_hooks("default_log_clearing_doctypes")["Scheduler Job"][-1], 7)

	def test_the_retention_lives_only_in_log_settings(self):
		self.assertFalse(frappe.get_meta("Scheduler Settings").has_field("log_retention_days"))
		old = self.retention_in_log_settings() or 7
		self.addCleanup(self.set_retention, old)
		self.set_retention(30)
		self.assertEqual(self.retention_in_log_settings(), 30)
		self.set_retention(7)
		self.assertEqual(self.retention_in_log_settings(), 7)

	def test_only_finished_jobs_older_than_the_retention_go(self):
		old_value = self.retention_in_log_settings()
		self.addCleanup(self.set_retention, old_value or 7)
		self.set_retention(7)
		old = {status: self.make_job(status=status) for status in ("Sent", "Skipped", "Dead", "Failed")}
		unfinished = {status: self.make_job(status=status) for status in ("Queued", "Running", "Sending", "Retrying")}
		young = self.make_job(status="Sent")
		for name in [*old.values(), *unfinished.values()]:
			frappe.db.set_value("Scheduler Job", name, "modified", now() - timedelta(days=8), update_modified=False)
		frappe.db.set_value("Scheduler Job", young, "modified", now() - timedelta(days=6), update_modified=False)
		frappe.db.commit()  # nosemgrep
		self.clear_scheduler_jobs()
		for status, name in old.items():
			self.assertFalse(frappe.db.exists("Scheduler Job", name), status)
		# unfinished work is never removed, however old
		for status, name in unfinished.items():
			self.assertTrue(frappe.db.exists("Scheduler Job", name), status)
		self.assertTrue(frappe.db.exists("Scheduler Job", young))
