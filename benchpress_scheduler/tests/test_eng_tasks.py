"""T-17: the 5-minute task (plan §9.3): reminders once, Pending expiry, Completed.

Run: bench --site scheduler.localhost run-tests --app benchpress_scheduler --module benchpress_scheduler.tests.test_eng_tasks
Uses the t37 factory world; committed, removed in tearDownClass."""

from datetime import datetime, timedelta
from unittest import mock

import frappe
from frappe.tests import IntegrationTestCase

from benchpress_scheduler.engine import history, tasks
from benchpress_scheduler.tests import factory

BOOKING = "Scheduler Booking"
REMINDER = "Scheduler Booking Reminder"


def utcnow():
	return datetime.utcnow().replace(microsecond=0)


class TestTasks(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls._patch = mock.patch.object(frappe, "enqueue", lambda *a, **k: None)
		cls._patch.start()
		cls.w = factory.build_world()
		cls.ev_remind = factory.make_event(
			host=cls.w.host_a.name,
			reminders=[{"minutes_before": 60 * 24, "recipient": "Both"}, {"minutes_before": 60, "recipient": "Invitee"}],
		)
		cls.ev_pending = factory.make_event(host=cls.w.host_a.name, requires_confirmation=1)
		frappe.db.commit()  # nosemgrep
		cls.i = 100  # day = i - 70, from day 31 on

	@classmethod
	def tearDownClass(cls):
		cls._patch.stop()
		frappe.set_user("Administrator")
		factory.cleanup()
		super().tearDownClass()

	def tearDown(self):
		frappe.db.rollback()

	def book(self, event, days=None, hour=10, **kw):
		"""A booking on a day nobody else uses (`days` is ignored: every call takes the next free day)."""
		TestTasks.i += 1
		res = factory.book(event.name, factory.future_slot(TestTasks.i - 70, hour), TestTasks.i, **kw)
		frappe.db.commit()  # nosemgrep
		return res.booking

	def reminders(self, name):
		return frappe.get_all(REMINDER, filters={"parent": name}, fields=["name", "recipient", "due_at_utc", "sent_at_utc"], order_by="due_at_utc, recipient")

	def reminder_jobs(self, name):
		return frappe.get_all("Scheduler Job", filters={"booking": name, "action": "reminder"}, fields=["name", "status", "idempotency_key", "payload"])

	def due(self, name, minutes_ago=5):
		"""Make every reminder of the booking due (a past due time, still before the meeting)."""
		frappe.db.sql(
			"update `tabScheduler Booking Reminder` set due_at_utc = %s where parent = %s", (utcnow() - timedelta(minutes=minutes_ago), name)
		)
		frappe.db.commit()  # nosemgrep

	# -- reminders -----------------------------------------------------------------------------------
	def test_each_due_reminder_is_sent_once(self):
		b = self.book(self.ev_remind)
		rows = self.reminders(b.name)
		self.assertEqual(len(rows), 3)  # day-before: invitee + host; hour-before: invitee
		self.assertFalse(self.reminder_jobs(b.name))
		self.assertEqual(tasks.send_reminders(utcnow()), 0)  # nothing is due yet
		self.due(b.name)
		tasks.send_reminders(utcnow())
		jobs = self.reminder_jobs(b.name)
		# one mail job per invitee row and one per host row: 2 invitee reminders + 1 host job
		self.assertEqual(len(jobs), 3)
		self.assertTrue(all(r.sent_at_utc for r in self.reminders(b.name)))
		self.assertEqual(len({j.idempotency_key for j in jobs}), 3)
		# a second run (and a third) sends nothing new
		self.assertEqual(tasks.send_reminders(utcnow()), 0)
		self.assertEqual(tasks.every_five_minutes()["reminders"], 0)
		self.assertEqual(len(self.reminder_jobs(b.name)), 3)
		self.assertEqual(len(self.reminder_jobs(b.name)), len({j.idempotency_key for j in self.reminder_jobs(b.name)}))

	def test_a_reminder_more_than_a_day_late_is_skipped(self):
		# P2 (scale test): the scan reads one day of due reminders; an older unsent row is never sent
		b = self.book(self.ev_remind)
		self.due(b.name, minutes_ago=25 * 60)
		self.assertEqual(tasks._due_reminders(utcnow(), 200), [])
		self.assertEqual(tasks.send_reminders(utcnow()), 0)
		self.due(b.name, minutes_ago=23 * 60)
		self.assertEqual({r.parent for r in tasks._due_reminders(utcnow(), 200)}, {b.name})

	def test_the_claim_is_a_conditional_update(self):
		b = self.book(self.ev_remind)
		self.due(b.name)
		row = self.reminders(b.name)[0]
		self.assertTrue(tasks._claim(row.name, utcnow()))
		self.assertFalse(tasks._claim(row.name, utcnow()))  # the second claimant loses
		frappe.db.rollback()
		self.assertIsNone(frappe.db.get_value(REMINDER, row.name, "sent_at_utc"))

	def test_two_overlapping_runs_plan_each_reminder_once(self):
		b = self.book(self.ev_remind)
		self.due(b.name)
		# the second run starts after the first has claimed but the SELECT of both saw the rows
		stale = tasks._due_reminders(utcnow(), 200)
		self.assertTrue([r for r in stale if r.parent == b.name])
		tasks.send_reminders(utcnow())
		self.assertEqual(len(self.reminder_jobs(b.name)), 3)
		with mock.patch.object(tasks, "_due_reminders", return_value=stale):
			self.assertEqual(tasks.send_reminders(utcnow()), 0)
		self.assertEqual(len(self.reminder_jobs(b.name)), 3)

	def test_only_confirmed_future_bookings_get_reminders(self):
		pend = self.book(self.ev_pending, created_by="Invitee")
		self.assertEqual(pend.status, "Pending")
		frappe.db.sql("update `tabScheduler Booking Reminder` set due_at_utc = %s where parent = %s", (utcnow() - timedelta(minutes=5), pend.name))
		# a Pending booking has no reminder rows from the engine: give it one to prove the status guard
		if not self.reminders(pend.name):
			doc = frappe.get_doc(BOOKING, pend.name)
			doc.append("reminders", {"recipient": "Invitee", "due_at_utc": utcnow() - timedelta(minutes=5)})
			doc.save(ignore_permissions=True)
		frappe.db.commit()  # nosemgrep
		cancelled = self.book(self.ev_remind)
		self.due(cancelled.name)
		frappe.set_user(self.w.emails["host_a"])
		from benchpress_scheduler.api import host as api

		api.cancel_booking(cancelled.name)
		frappe.set_user("Administrator")
		started = self.book(self.ev_remind)
		self.due(started.name)
		frappe.db.sql("update `tabScheduler Booking` set start_utc = %s, end_utc = %s where name = %s", (utcnow() - timedelta(minutes=10), utcnow() + timedelta(minutes=20), started.name))
		frappe.db.commit()  # nosemgrep
		tasks.send_reminders(utcnow())
		for b in (pend, cancelled, started):
			self.assertFalse(self.reminder_jobs(b.name), b.name)
			self.assertFalse(any(r.sent_at_utc for r in self.reminders(b.name)), b.name)

	def test_a_failing_booking_does_not_stop_the_others(self):
		b1, b2 = self.book(self.ev_remind), self.book(self.ev_remind)
		self.due(b1.name)
		self.due(b2.name)
		real = tasks.outbox.plan
		calls = []

		def flaky(doc, *a, **k):
			calls.append(doc.name)
			if doc.name == b1.name:
				raise RuntimeError("boom")
			return real(doc, *a, **k)

		with mock.patch.object(tasks.outbox, "plan", flaky):
			tasks.send_reminders(utcnow())
		self.assertTrue(self.reminder_jobs(b2.name))
		self.assertFalse(self.reminder_jobs(b1.name))
		self.assertFalse(any(r.sent_at_utc for r in self.reminders(b1.name)), "a failed plan leaves the claim undone")
		tasks.send_reminders(utcnow())  # next run: b1 is retried
		self.assertTrue(self.reminder_jobs(b1.name))

	# -- Pending expiry -------------------------------------------------------------------------------
	def test_pending_past_expiry_becomes_expired_and_frees_the_slot(self):
		p = self.book(self.ev_pending, created_by="Invitee")
		self.assertEqual(p.status, "Pending")
		fresh = self.book(self.ev_pending, created_by="Invitee")
		frappe.db.set_value(BOOKING, p.name, "expires_at_utc", utcnow() - timedelta(minutes=1))
		frappe.db.commit()  # nosemgrep
		out = tasks.every_five_minutes()
		self.assertGreaterEqual(out["expired"], 1)
		self.assertEqual(frappe.db.get_value(BOOKING, p.name, "status"), "Expired")
		self.assertEqual(frappe.db.get_value(BOOKING, fresh.name, "status"), "Pending")
		hist = history.get_entries(frappe.get_doc(BOOKING, p.name))[-1]
		self.assertEqual((hist.action, hist.actor), ("expired", "Administrator"))
		self.assertEqual(tasks.every_five_minutes()["expired"], 0)

	# -- Completed ------------------------------------------------------------------------------------
	def test_confirmed_past_end_becomes_completed(self):
		old, running, fut = self.book(self.ev_remind), self.book(self.ev_remind), self.book(self.ev_remind)
		now = utcnow()
		frappe.db.set_value(BOOKING, old.name, {"start_utc": now - timedelta(hours=2), "end_utc": now - timedelta(hours=1, minutes=30)})
		frappe.db.set_value(BOOKING, running.name, {"start_utc": now - timedelta(minutes=10), "end_utc": now + timedelta(minutes=20)})
		frappe.db.commit()  # nosemgrep
		out = tasks.every_five_minutes()
		self.assertGreaterEqual(out["completed"], 1)
		self.assertEqual(frappe.db.get_value(BOOKING, old.name, "status"), "Completed")
		self.assertEqual(frappe.db.get_value(BOOKING, running.name, "status"), "Confirmed")
		self.assertEqual(frappe.db.get_value(BOOKING, fut.name, "status"), "Confirmed")
		last = history.get_entries(frappe.get_doc(BOOKING, old.name))[-1]
		self.assertEqual((last.action, last.actor), ("completed", "Administrator"))
		# Completed frees nothing and keeps counting for round robin; a second run changes nothing
		self.assertEqual(tasks.every_five_minutes()["completed"], 0)

	def test_a_step_that_raises_does_not_stop_the_next(self):
		with mock.patch.object(tasks, "expire_pending", side_effect=RuntimeError("boom")), mock.patch.object(tasks, "log_error_redacted"):
			out = tasks.every_five_minutes()
		self.assertEqual(out["expired"], 0)
		self.assertIn("completed", out)

	def test_the_hook_is_registered(self):
		from benchpress_scheduler import hooks

		self.assertIn("benchpress_scheduler.engine.tasks.every_five_minutes", hooks.scheduler_events["cron"]["*/5 * * * *"])
