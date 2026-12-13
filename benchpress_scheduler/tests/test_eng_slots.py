"""T-12: slot engine against the database (hours, buffers, notice, window, limits, statuses, busy).

Run: bench --site scheduler.localhost run-tests --app benchpress_scheduler --module benchpress_scheduler.tests.test_eng_slots

Fixtures are created inside the test transaction and rolled back; nothing is committed.
"""

import statistics
import time as _time
from datetime import datetime, timedelta
from unittest import mock

import frappe
from frappe.tests import IntegrationTestCase

from benchpress_scheduler.engine import slots as eng

SLOTS = "benchpress_scheduler.engine.slots"
NOW = datetime(2027, 1, 4, 8, 0)  # Monday 08:00 UTC
WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday")
_n = [0]


def uniq():
	_n[0] += 1
	return _n[0]


def make_user(email):
	if not frappe.db.exists("User", email):
		frappe.get_doc(
			{"doctype": "User", "email": email, "first_name": "T12", "send_welcome_email": 0, "enabled": 1,
			 "roles": [{"role": "Scheduler Host"}]}
		).insert(ignore_permissions=True)
	return email


def make_host(tag, zone="UTC"):
	return frappe.get_doc(
		{"doctype": "Scheduler Host", "user": make_user(f"t12.{tag}@example.com"), "slug": f"t12-{tag}",
		 "display_name": f"T12 {tag}", "timezone": zone}
	).insert(ignore_permissions=True)


def make_schedule(host, zone="UTC", overrides=None, hours=None):
	hours = hours or [
		{"weekday": d, "start_time": a, "end_time": b}
		for d in WEEKDAYS
		for a, b in (("09:00:00", "12:00:00"), ("14:00:00", "17:00:00"))
	]
	return frappe.get_doc(
		{"doctype": "Scheduler Schedule", "host": host, "title": "Work", "timezone": zone, "hours": hours,
		 "overrides": overrides or []}
	).insert(ignore_permissions=True)


def make_event(host=None, team=None, **kw):
	i = uniq()
	data = {
		"doctype": "Scheduler Event Type", "owner_kind": "Team" if team else "Host", "title": f"T12 call {i}",
		"slug": f"t12-call-{i}", "kind": "One-on-one", "duration_minutes": 30, "min_notice_minutes": 0,
		"window_days": 60, **({"team": team} if team else {"host": host}), **kw,
	}
	return frappe.get_doc(data).insert(ignore_permissions=True)


def make_booking(event, host, start, minutes=30, status="Confirmed", **kw):
	start = datetime.fromisoformat(start) if isinstance(start, str) else start
	end = start + timedelta(minutes=minutes)
	doc = frappe.get_doc(
		{"doctype": "Scheduler Booking", "event_type": event.name, "kind": event.kind, "status": status,
		 "start_utc": start, "end_utc": end, "invitee_name": "Demo Invitee",
		 "invitee_email": "demo.invitee@example.com", "is_demo": 1,
		 "buffer_before_min": event.buffer_before_min, "buffer_after_min": event.buffer_after_min,
		 "hosts": [{"host": host, "role": "Organizer"}], **kw}
	)
	doc.insert(ignore_permissions=True)
	return doc


def day_slots(event, day, month=None, now=NOW, **kw):
	"""'HH:MM' UTC start times of one date out of get_month_slots."""
	out = eng.get_month_slots(event, month or day[:7], now=now, **kw)
	return [s["start"][11:16] for s in out if s["start"].startswith(day)]


class TestSlotEngine(IntegrationTestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		self.host = make_host(f"a{uniq()}")  # a fresh host per test: bookings never collide
		self.sched = make_schedule(self.host.name)
		self._busy = mock.patch(f"{SLOTS}._external_busy", return_value={})
		self._busy.start()
		self.addCleanup(self._busy.stop)

	def tearDown(self):
		frappe.db.rollback()

	# ------------------------------------------------------------------ weekly hours
	def test_lunch_gap_offers_no_13_00_slot(self):
		ev = make_event(self.host.name)
		got = day_slots(ev, "2027-01-11")
		self.assertNotIn("13:00", got)
		self.assertNotIn("12:00", got)
		self.assertIn("11:30", got)
		self.assertIn("14:00", got)
		self.assertEqual(len(got), 12)
		self.assertEqual(day_slots(ev, "2027-01-09"), [])  # Saturday, no hours

	def test_month_result_shape_only_start_in_utc_z(self):
		ev = make_event(self.host.name)
		out = eng.get_month_slots(ev.name, "2027-01", now=NOW)
		self.assertTrue(out)
		for s in out:
			self.assertEqual(set(s), {"start"})
			self.assertRegex(s["start"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
		starts = [s["start"] for s in out]
		self.assertEqual(starts, sorted(starts))

	def test_month_covers_14_hours_on_each_side(self):
		ev = make_event(self.host.name, window_days=120)
		out = [s["start"] for s in eng.get_month_slots(ev.name, "2027-01", now=datetime(2026, 12, 1))]
		self.assertIn("2026-12-31T14:00:00Z", out)  # Friday, after Dec 31 10:00Z
		self.assertNotIn("2026-12-31T09:00:00Z", out)  # before the 14 h margin
		self.assertIn("2027-02-01T11:30:00Z", out)  # Monday before Feb 1 14:00Z
		self.assertNotIn("2027-02-01T14:00:00Z", out)
		with self.assertRaises(ValueError):
			eng.get_month_slots(ev.name, "2027-13", now=NOW)

	def test_inactive_event_and_missing_schedule(self):
		ev = make_event(self.host.name, is_active=0)
		self.assertEqual(eng.get_month_slots(ev.name, "2027-01", now=NOW), [])
		other = make_host("noschedule")
		ev2 = make_event(other.name)
		self.assertEqual(eng.get_month_slots(ev2.name, "2027-01", now=NOW), [])

	# ------------------------------------------------------------------ buffers
	def test_buffer_after_blocks_the_next_slot(self):
		ev = make_event(self.host.name, buffer_after_min=15)
		make_booking(ev, self.host.name, "2027-01-11 10:00:00")
		got = day_slots(ev, "2027-01-11")
		self.assertNotIn("10:00", got)
		self.assertNotIn("10:30", got)  # blocked by the 15-minute buffer
		self.assertIn("11:00", got)
		# 09:30 ends 10:00 but needs 15 minutes after: it touches the booking, so it is blocked too
		self.assertNotIn("09:30", got)
		self.assertIn("09:00", got)

	def test_buffer_before_blocks_the_previous_slot(self):
		ev = make_event(self.host.name, buffer_before_min=30)
		make_booking(ev, self.host.name, "2027-01-11 10:30:00")
		got = day_slots(ev, "2027-01-11")
		self.assertNotIn("10:00", got)
		self.assertNotIn("10:30", got)
		self.assertNotIn("11:00", got)  # the new meeting needs 30 minutes before it, the booking ends 11:00
		self.assertIn("11:30", got)
		self.assertIn("09:30", got)

	def test_other_event_types_bookings_block_too(self):
		ev = make_event(self.host.name)
		other = make_event(self.host.name)
		make_booking(other, self.host.name, "2027-01-11 10:00:00", minutes=60)
		got = day_slots(ev, "2027-01-11")
		self.assertNotIn("10:00", got)
		self.assertNotIn("10:30", got)
		self.assertIn("11:00", got)
		self.assertIn("09:30", got)

	# ------------------------------------------------------------------ notice and window
	def test_minimum_notice_4h_at_10_gives_14_or_later(self):
		ev = make_event(self.host.name, min_notice_minutes=240)
		got = day_slots(ev, "2027-01-04", now=datetime(2027, 1, 4, 10, 0))
		self.assertEqual(got[0], "14:00")
		self.assertNotIn("11:30", got)
		ev2 = make_event(self.host.name, min_notice_minutes=240)
		self.assertEqual(day_slots(ev2, "2027-01-04", now=datetime(2027, 1, 4, 10, 1))[0], "14:30")

	def test_window_14_days_nothing_on_day_15(self):
		ev = make_event(self.host.name, window_days=14)
		now = datetime(2027, 1, 4, 8, 0)  # day 1 is Monday Jan 4
		self.assertTrue(day_slots(ev, "2027-01-15", now=now))  # day 12, a Friday
		self.assertEqual(day_slots(ev, "2027-01-18", now=now), [])  # day 15
		ev8 = make_event(self.host.name, window_days=8)
		self.assertTrue(day_slots(ev8, "2027-01-11", now=now))  # day 8 is the last
		self.assertEqual(day_slots(ev8, "2027-01-12", now=now), [])  # day 9

	def test_window_day_follows_the_schedule_zone(self):
		host = make_host("tokyo", "Asia/Tokyo")
		make_schedule(host.name, "Asia/Tokyo")
		ev = make_event(host.name, window_days=1)
		# 2027-01-04 20:00Z is Tuesday 05:00 in Tokyo: day 1 is Tuesday Jan 5
		got = [s["start"] for s in eng.get_month_slots(ev.name, "2027-01", now=datetime(2027, 1, 4, 20, 0))]
		self.assertTrue(got)
		self.assertTrue(all(s.startswith("2027-01-05") for s in got), got[:3])

	# ------------------------------------------------------------------ limits
	def test_daily_limit_hides_further_slots(self):
		ev = make_event(self.host.name, max_per_day=3)
		for t in ("09:00", "09:30", "10:00"):
			make_booking(ev, self.host.name, f"2027-01-11 {t}:00")
		self.assertEqual(day_slots(ev, "2027-01-11"), [])
		self.assertTrue(day_slots(ev, "2027-01-12"))
		two = make_event(self.host.name, max_per_day=3)
		make_booking(two, self.host.name, "2027-01-13 09:00:00")
		make_booking(two, self.host.name, "2027-01-13 09:30:00")
		self.assertTrue(day_slots(two, "2027-01-13"))  # 2 of 3 used

	def test_weekly_limit_hides_the_rest_of_the_week(self):
		ev = make_event(self.host.name, max_per_week=3)
		for day in ("11", "12", "13"):
			make_booking(ev, self.host.name, f"2027-01-{day} 09:00:00")
		for day in ("11", "12", "13", "14", "15"):
			self.assertEqual(day_slots(ev, f"2027-01-{day}"), [], day)
		self.assertTrue(day_slots(ev, "2027-01-18"))  # next week (Monday start)
		self.assertTrue(day_slots(ev, "2027-01-08"))  # the week before

	def test_limits_count_only_this_event_type_and_active_statuses(self):
		ev = make_event(self.host.name, max_per_day=1)
		make_booking(make_event(self.host.name), self.host.name, "2027-01-11 09:00:00")
		self.assertTrue(day_slots(ev, "2027-01-11"))
		make_booking(ev, self.host.name, "2027-01-12 09:00:00", status="Cancelled")
		self.assertTrue(day_slots(ev, "2027-01-12"))
		make_booking(ev, self.host.name, "2027-01-13 09:00:00", status="Pending")
		self.assertEqual(day_slots(ev, "2027-01-13"), [])

	# ------------------------------------------------------------------ overrides and statuses
	def test_closed_date_override_removes_every_slot(self):
		host = make_host("closed")
		make_schedule(
			host.name,
			overrides=[{"date_from": "2027-01-12", "date_to": "2027-01-12", "is_unavailable": 1}],
		)
		ev = make_event(host.name)
		self.assertEqual(day_slots(ev, "2027-01-12"), [])
		self.assertTrue(day_slots(ev, "2027-01-13"))

	def test_available_override_replaces_the_weekly_hours(self):
		host = make_host("open")
		make_schedule(
			host.name,
			overrides=[{"date_from": "2027-01-16", "date_to": "2027-01-16", "start_time": "10:00:00", "end_time": "11:00:00"}],
		)
		ev = make_event(host.name)
		self.assertEqual(day_slots(ev, "2027-01-16"), ["10:00", "10:30"])  # a Saturday

	def test_pending_and_confirmed_block_cancelled_declined_expired_do_not(self):
		ev = make_event(self.host.name)
		for i, status in enumerate(("Pending", "Confirmed", "Cancelled", "Declined", "Expired")):
			make_booking(ev, self.host.name, f"2027-01-1{1 + i} 09:00:00", status=status)
		self.assertNotIn("09:00", day_slots(ev, "2027-01-11"))
		self.assertNotIn("09:00", day_slots(ev, "2027-01-12"))
		for day in ("13", "14", "15"):
			self.assertIn("09:00", day_slots(ev, f"2027-01-{day}"), day)

	def test_exclude_booking_for_reschedule(self):
		ev = make_event(self.host.name)
		bk = make_booking(ev, self.host.name, "2027-01-11 09:00:00")
		self.assertNotIn("09:00", day_slots(ev, "2027-01-11"))
		self.assertIn("09:00", day_slots(ev, "2027-01-11", exclude_booking=bk.name))

	# ------------------------------------------------------------------ time zones
	def test_schedule_in_berlin_converts_to_utc_per_date(self):
		host = make_host("berlin", "Europe/Berlin")
		make_schedule(host.name, "Europe/Berlin", hours=[{"weekday": "Sunday", "start_time": "09:00:00", "end_time": "10:00:00"}])
		ev = make_event(host.name, window_days=400)
		got = [s["start"] for s in eng.get_month_slots(ev.name, "2027-03", now=datetime(2027, 3, 1))]
		self.assertIn("2027-03-28T07:00:00Z", got)  # CEST
		self.assertIn("2027-03-21T08:00:00Z", got)  # CET
		self.assertNotIn("2027-03-28T08:00:00Z", got)

	# ------------------------------------------------------------------ busy blocks from integrations
	def test_external_busy_blocks_overlapping_slots(self):
		ev = make_event(self.host.name)
		busy = {self.host.name: [(datetime(2027, 1, 11, 9, 15), datetime(2027, 1, 11, 10, 15))]}
		with mock.patch(f"{SLOTS}._external_busy", return_value=busy) as m:
			got = day_slots(ev, "2027-01-11")
		self.assertTrue(m.called)
		for t in ("09:00", "09:30", "10:00"):
			self.assertNotIn(t, got)
		self.assertIn("10:30", got)

	def test_external_busy_via_get_busy_with_aware_datetimes_and_failure(self):
		from datetime import UTC

		self._busy.stop()
		ev = make_event(self.host.name)
		busy = {self.host.name: [(datetime(2027, 1, 11, 11, 0, tzinfo=UTC), datetime(2027, 1, 11, 11, 30, tzinfo=UTC))]}
		fake = mock.MagicMock(return_value=busy)
		with mock.patch.dict("sys.modules", {"benchpress_scheduler.integrations.busy": mock.MagicMock(get_busy=fake)}):
			self.assertNotIn("11:00", day_slots(ev, "2027-01-11"))
		boom = mock.MagicMock(side_effect=RuntimeError("down"))
		with mock.patch.dict("sys.modules", {"benchpress_scheduler.integrations.busy": mock.MagicMock(get_busy=boom)}):
			self.assertIn("11:00", day_slots(ev, "2027-01-11"))  # falls back to own bookings
		self._busy.start()

	def test_no_connection_only_own_bookings_count(self):
		ev = make_event(self.host.name)
		with mock.patch(f"{SLOTS}._external_busy", return_value={}):
			self.assertEqual(len(day_slots(ev, "2027-01-11")), 12)

	# ------------------------------------------------------------------ kinds
	def test_group_seats(self):
		ev = make_event(self.host.name, kind="Group", seats=2, show_seats_left=1)
		out = lambda: {s["start"]: s for s in eng.get_month_slots(ev.name, "2027-01", now=NOW)}  # noqa: E731
		self.assertEqual(out()["2027-01-11T10:00:00Z"]["seats_left"], 2)
		make_booking(ev, self.host.name, "2027-01-11 10:00:00")
		self.assertEqual(out()["2027-01-11T10:00:00Z"]["seats_left"], 1)
		self.assertNotIn("2027-01-11T10:15:00Z", out())
		make_booking(ev, self.host.name, "2027-01-11 10:00:00")
		self.assertNotIn("2027-01-11T10:00:00Z", out())
		hidden = make_event(self.host.name, kind="Group", seats=5, show_seats_left=0)
		self.assertEqual(set(eng.get_month_slots(hidden.name, "2027-01", now=NOW)[0]), {"start"})

	def test_group_daily_limit_counts_sessions_not_seats(self):
		ev = make_event(self.host.name, kind="Group", seats=5, max_per_day=1)
		make_booking(ev, self.host.name, "2027-01-11 10:00:00")
		make_booking(ev, self.host.name, "2027-01-11 10:00:00")
		got = day_slots(ev, "2027-01-11")
		self.assertEqual(got, ["10:00"])  # the existing session stays joinable, no new session opens

	def _team(self):
		self.tb = make_host("b")
		make_schedule(
			self.tb.name,
			hours=[{"weekday": "Monday", "start_time": "10:00:00", "end_time": "11:00:00"}],
		)
		self.team = frappe.get_doc(
			{"doctype": "Scheduler Team", "title": f"T12 Team {uniq()}", "slug": f"t12-team-{uniq()}",
			 "members": [{"host": self.host.name}, {"host": self.tb.name}]}
		).insert(ignore_permissions=True)

	def test_collective_is_the_intersection_and_round_robin_the_union(self):
		self._team()
		coll = make_event(team=self.team.name, kind="Collective",
			hosts=[{"host": self.host.name, "role": "Fixed"}, {"host": self.tb.name, "role": "Fixed"}])
		self.assertEqual(day_slots(coll, "2027-01-11"), ["10:00", "10:30"])
		rr = make_event(team=self.team.name, kind="Round robin",
			hosts=[{"host": self.host.name, "role": "Rotating"}, {"host": self.tb.name, "role": "Rotating"}])
		got = day_slots(rr, "2027-01-11")
		self.assertEqual(len(got), 12)  # host A's 12 cover B's two
		self.assertEqual(day_slots(rr, "2027-01-12"), day_slots(make_event(self.host.name), "2027-01-12"))
		make_booking(make_event(self.host.name), self.host.name, "2027-01-11 10:00:00")
		slot = eng.find_slot(rr, datetime(2027, 1, 11, 10, 0), now=NOW)
		self.assertEqual(slot["hosts"], [self.tb.name])  # only B is free at 10:00
		self.assertEqual(day_slots(coll, "2027-01-11"), ["10:30"])
		fixed = make_event(team=self.team.name, kind="Round robin",
			hosts=[{"host": self.tb.name, "role": "Fixed"}, {"host": self.host.name, "role": "Rotating"}])
		self.assertEqual(day_slots(fixed, "2027-01-11"), ["10:30"])  # B's hours, A rotating

	def test_inactive_host_offers_nothing(self):
		host = make_host("inactive")
		make_schedule(host.name)
		ev = make_event(host.name)
		host.db_set("is_active", 0)
		self.assertEqual(eng.get_month_slots(ev.name, "2027-01", now=NOW), [])

	def test_find_slot_for_the_booking_recheck(self):
		ev = make_event(self.host.name)
		self.assertIsNotNone(eng.find_slot(ev, datetime(2027, 1, 11, 9, 0), now=NOW))
		self.assertIsNone(eng.find_slot(ev, datetime(2027, 1, 11, 13, 0), now=NOW))
		self.assertIsNone(eng.find_slot(ev, datetime(2027, 1, 11, 9, 7), now=NOW))
		make_booking(ev, self.host.name, "2027-01-11 09:00:00")
		self.assertIsNone(eng.find_slot(ev, datetime(2027, 1, 11, 9, 0), now=NOW, for_update=True))

	# ------------------------------------------------------------------ timing
	def test_timing_p95_of_a_31_day_month_with_40_bookings_under_500_ms(self):
		host = make_host("perf")
		make_schedule(host.name, hours=[
			{"weekday": d, "start_time": a, "end_time": b} for d in WEEKDAYS
			for a, b in (("08:00:00", "12:00:00"), ("13:00:00", "18:00:00"))])
		ev = make_event(host.name, buffer_after_min=10, buffer_before_min=5, max_per_day=6, max_per_week=25)
		start = datetime(2027, 1, 4, 8, 0)
		for i in range(40):
			make_booking(ev, host.name, start + timedelta(days=i % 20, hours=(i * 7) % 9, minutes=30 * (i % 2)))
		runs = []
		for _ in range(50):
			t0 = _time.perf_counter()
			out = eng.get_month_slots(ev.name, "2027-01", now=NOW)
			runs.append((_time.perf_counter() - t0) * 1000)
		runs.sort()
		p95 = runs[int(len(runs) * 0.95) - 1]
		print(f"\nslots timing, 31-day month, 40 bookings, 50 runs: p50 {statistics.median(runs):.1f} ms, p95 {p95:.1f} ms, {len(out)} slots")
		self.assertTrue(out)
		self.assertLess(p95, 500)
