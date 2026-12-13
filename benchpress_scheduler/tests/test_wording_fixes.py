"""Wording faults found by the user-guide team (docs/guide-project/60-build-report.md section 6): plural counts,
current time zone names everywhere, answer labels as the host wrote them, the demo panel for staff only."""

from datetime import datetime, timedelta
from unittest import mock

import frappe
import frappe.client
from frappe.tests import IntegrationTestCase

from benchpress_scheduler.api import host as api
from benchpress_scheduler.engine import tz as _tz
from benchpress_scheduler.engine.validation import check_timezone, plural
from benchpress_scheduler.notify import mail
from benchpress_scheduler.tests import factory

BOOKING = "Scheduler Booking"


class TestPlural(IntegrationTestCase):
	def test_plural_picks_the_form(self):
		self.assertEqual(plural(1, "{0} booking", "{0} bookings"), "1 booking")
		self.assertEqual(plural(0, "{0} booking", "{0} bookings"), "0 bookings")
		self.assertEqual(plural(4, "{0} booking", "{0} bookings"), "4 bookings")

	def test_reminder_relative_text(self):
		now = datetime(2026, 12, 7, 10, 0)
		self.assertEqual(mail.relative_text(now + timedelta(minutes=1), now, "UTC"), "in 1 minute")
		self.assertEqual(mail.relative_text(now + timedelta(minutes=30), now, "UTC"), "in 30 minutes")
		self.assertEqual(mail.relative_text(now + timedelta(minutes=65), now, "UTC"), "in about 1 hour")
		self.assertEqual(mail.relative_text(now + timedelta(hours=3), now, "UTC"), "in about 3 hours")
		self.assertEqual(mail.relative_text(now + timedelta(days=3), now, "UTC"), "in 3 days")


class TestZoneNames(IntegrationTestCase):
	def test_canonical(self):
		self.assertEqual(_tz.canonical("Asia/Calcutta"), "Asia/Kolkata")
		self.assertEqual(_tz.canonical("Europe/Kiev"), "Europe/Kyiv")
		self.assertEqual(_tz.canonical("Europe/Berlin"), "Europe/Berlin")
		self.assertEqual(_tz.canonical(""), "")
		self.assertEqual(check_timezone("Asia/Calcutta"), "Asia/Kolkata")

	def test_mail_shows_the_current_name_and_a_gmt_offset(self):
		start = datetime(2026, 12, 8, 5, 0)
		text = mail.when_text(start, start + timedelta(minutes=30), "Asia/Calcutta", False)
		self.assertIn("(Asia/Kolkata, GMT+5:30)", text)
		self.assertNotIn("Calcutta", text)
		self.assertNotIn("IST", text)
		self.assertIn("(Europe/Berlin, GMT+1)", mail.when_text(start, start + timedelta(minutes=30), "Europe/Berlin", False))
		self.assertIn("(America/New_York, GMT-5)", mail.when_text(start, start + timedelta(minutes=30), "America/New_York", False))
		self.assertIn("(UTC)", mail.when_text(start, start + timedelta(minutes=30), "UTC", False))

	def test_patch_rewrites_stored_aliases(self):
		from benchpress_scheduler.patches import canonical_time_zones

		host = frappe.get_all("Scheduler Host", pluck="name", limit=1)
		if not host:
			self.skipTest("no host on this site")
		old = frappe.db.get_value("Scheduler Host", host[0], "timezone")
		frappe.db.set_value("Scheduler Host", host[0], "timezone", "Asia/Calcutta", update_modified=False)
		try:
			canonical_time_zones.execute()
			self.assertEqual(frappe.db.get_value("Scheduler Host", host[0], "timezone"), "Asia/Kolkata")
		finally:
			frappe.db.set_value("Scheduler Host", host[0], "timezone", old, update_modified=False)
			frappe.db.rollback()


class TestWithWorld(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls._patch = mock.patch.object(frappe, "enqueue", lambda *a, **k: None)
		cls._patch.start()
		cls.w = factory.build_world()

	@classmethod
	def tearDownClass(cls):
		cls._patch.stop()
		frappe.set_user("Administrator")
		factory.cleanup()
		super().tearDownClass()

	def tearDown(self):
		frappe.db.rollback()
		frappe.set_user("Administrator")

	def call(self, persona, method, **kw):
		frappe.set_user(self.w.emails[persona])
		frappe.local.response = frappe._dict(docs=[])
		try:
			return getattr(api, method)(**kw)
		finally:
			frappe.set_user("Administrator")

	def test_invitee_zone_is_stored_with_its_current_name(self):
		res = factory.book(self.w.event_a.name, factory.future_slot(14, 10), 71, tz="Asia/Calcutta")
		self.assertEqual(frappe.db.get_value(BOOKING, res.booking.name, "invitee_timezone"), "Asia/Kolkata")

	def test_host_zone_is_stored_with_its_current_name(self):
		doc = frappe.get_doc("Scheduler Host", self.w.host_b.name)
		doc.timezone = "Asia/Calcutta"
		doc.save(ignore_permissions=True)
		self.assertEqual(frappe.db.get_value("Scheduler Host", doc.name, "timezone"), "Asia/Kolkata")

	def test_answers_carry_the_question_label_as_written(self):
		ev = frappe.get_doc("Scheduler Event Type", self.w.event_a.name)
		ev.append("questions", {"key": "company_name", "label": "Company name", "type": "short text", "required": 0})
		ev.save(ignore_permissions=True)
		frappe.db.commit()  # nosemgrep
		res = factory.book(ev.name, factory.future_slot(15, 10), 72, answers={"company_name": "Demo Co"})
		frappe.db.commit()  # nosemgrep
		data = self.call("host_a", "get_booking", uid=res.booking.name)["booking"]
		self.assertEqual(data["answers"], {"company_name": "Demo Co"})  # unchanged field
		self.assertEqual(data["answer_rows"], [{"key": "company_name", "label": "Company name", "value": "Demo Co"}])

	def test_delete_schedule_message_counts_one_event_type(self):
		sched = frappe.get_doc("Scheduler Schedule", self.w.schedule_a.name)
		frappe.db.set_value("Scheduler Event Type", self.w.event_a.name, "schedule", sched.name)
		frappe.db.commit()  # nosemgrep
		users = frappe.db.count("Scheduler Event Type", {"schedule": sched.name})
		try:
			frappe.set_user(self.w.emails["host_a"])
			frappe.client.delete("Scheduler Schedule", sched.name)  # the controller's on_trash refuses it
		except Exception as e:  # noqa: BLE001
			text = str(e) + " " + " ".join(str(m) for m in (frappe.local.message_log or []))
		else:
			self.fail("deleting a schedule in use should be refused")
		finally:
			frappe.set_user("Administrator")
		frappe.db.set_value("Scheduler Event Type", self.w.event_a.name, "schedule", None)
		frappe.db.commit()  # nosemgrep
		self.assertNotIn("(s)", text)
		self.assertIn(plural(users, "used by {0} event type.", "used by {0} event types."), text)


class TestDemoPanel(IntegrationTestCase):
	def test_only_staff_see_the_reset_panel(self):
		from benchpress_scheduler.www import scheduler as page

		with mock.patch.dict(frappe.conf, {"scheduler_demo_mode": 1, "scheduler_allow_demo": 0}):
			self.assertFalse(page.demo_allowed("staff@example.com", {"System Manager"}))  # the reset would refuse (SEC-02)
		with mock.patch.dict(frappe.conf, {"scheduler_demo_mode": 1, "scheduler_allow_demo": 1}):
			self.assertFalse(page.demo_allowed("demo.admin@example.com", {"Scheduler Admin", "Scheduler Host"}))
			self.assertFalse(page.demo_allowed("demo.host1@example.com", {"Scheduler Host"}))
			self.assertTrue(page.demo_allowed("staff@example.com", {"System Manager"}))
			self.assertTrue(page.demo_allowed("Administrator", set()))
		with mock.patch.dict(frappe.conf, {"scheduler_demo_mode": 0}):
			self.assertFalse(page.demo_allowed("staff@example.com", {"System Manager"}))
