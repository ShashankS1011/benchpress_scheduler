"""T-15: team scheduling, round robin, and the shared team fixtures (rewritten for assignment rules, A-02).

Owner decision D-2 (docs/assignment-rules/40-plan.md §2, §4) removed the fair-share pick (priority, bookings per
weight, booked longest ago, random), so its tests went. What still holds stays here: the slots are the union of the
rotating hosts, a fixed host cuts that union, a cancelled booking frees the time, a reschedule keeps the host when
they are free, round robin and one-on-one share a host and a start, and strict turns give an equal share. Who gets
the meeting (Round Robin, Load Balancing, rules, pointers, fallback, concurrency) is tests/test_eng_assign.py.

Run: bench --site scheduler.localhost run-tests --app benchpress_scheduler --module benchpress_scheduler.tests.test_eng_roundrobin

Fixtures are committed (a second DB connection is used in test_eng_collective) and removed in
tearDownClass: users t12.t15*, host slugs t12-t15*, team slugs t12-t15-team-*, assignment rules on those hosts
or titled "T15 ...". frappe.enqueue is patched. A subclass may set `prefix` to use other names.
"""

from datetime import datetime, timedelta
from unittest import mock

import frappe
from frappe.tests import IntegrationTestCase

from benchpress_scheduler.engine import booking as eng
from benchpress_scheduler.engine import slots as slot_eng
from benchpress_scheduler.tests.test_eng_booking import args, code_of
from benchpress_scheduler.tests.test_eng_slots import make_event, make_host, make_schedule

NOW = datetime(2027, 1, 4, 8, 0)  # Monday 08:00 UTC
TUE = datetime(2027, 1, 5)
T10 = TUE.replace(hour=10)
PREFIX = "t15"
_n = [0]


class TeamFixtures:
	"""Mixin: committed hosts and teams under the t15 prefix (or `prefix`), wiped before and after the class."""

	prefix = PREFIX

	@classmethod
	def wipe(cls):
		PREFIX = cls.prefix  # noqa: N806
		frappe.db.rollback()
		hosts = frappe.get_all("Scheduler Host", filters={"slug": ("like", f"t12-{PREFIX}%")}, pluck="name")
		rules = set(frappe.get_all("Scheduler Assignment Rule Host", filters={"host": ("in", hosts or ["~none~"])}, pluck="parent"))
		rules |= set(frappe.get_all("Scheduler Assignment Rule", filters={"title": ("like", f"{PREFIX.upper()} %")}, pluck="name"))
		for n in rules:
			frappe.delete_doc("Scheduler Assignment Rule", n, force=True, ignore_permissions=True)
		events = set(frappe.get_all("Scheduler Event Type", filters={"host": ("in", hosts or ["~none~"])}, pluck="name"))
		events |= set(frappe.get_all("Scheduler Event Host", filters={"host": ("in", hosts or ["~none~"])}, pluck="parent"))
		for n in frappe.get_all("Scheduler Booking Host", filters={"host": ("in", hosts or ["~none~"])}, pluck="parent"):
			for j in frappe.get_all("Scheduler Job", filters={"booking": n}, pluck="name"):
				frappe.delete_doc("Scheduler Job", j, force=True, ignore_permissions=True)
			frappe.delete_doc("Scheduler Booking", n, force=True, ignore_permissions=True)
		for n in events:
			frappe.db.set_value("Scheduler Event Type", n, "rr_last_host", None, update_modified=False)
			frappe.delete_doc("Scheduler Event Type", n, force=True, ignore_permissions=True)
		for n in frappe.get_all("Scheduler Team", filters={"slug": ("like", f"t12-{PREFIX}-team-%")}, pluck="name"):
			frappe.db.delete("Scheduler Team Member", {"parent": n})
			frappe.delete_doc("Scheduler Team", n, force=True, ignore_permissions=True)
		for n in hosts:
			frappe.db.set_value("Scheduler Host", n, "default_schedule", None)
		for n in frappe.get_all("Scheduler Schedule", filters={"host": ("in", hosts or ["~none~"])}, pluck="name"):
			frappe.delete_doc("Scheduler Schedule", n, force=True, ignore_permissions=True)
		for n in hosts:
			frappe.delete_doc("Scheduler Host", n, force=True, ignore_permissions=True)
		for u in frappe.get_all("User", filters={"email": ("like", f"t12.{PREFIX}%")}, pluck="name"):
			frappe.delete_doc("User", u, force=True, ignore_permissions=True)
		frappe.db.commit()  # nosemgrep

	def new_host(self, tag):
		_n[0] += 1
		h = make_host(f"{self.prefix}{tag}{_n[0]}")
		s = make_schedule(h.name)
		frappe.db.set_value("Scheduler Host", h.name, "default_schedule", s.name)
		frappe.db.commit()  # nosemgrep
		return h

	def team_event(self, kind, rotating=(), fixed=(), **kw):
		"""A team event type; the rotating hosts in the given order (the turn order)."""
		team = frappe.get_doc(
			{"doctype": "Scheduler Team", "title": f"{self.prefix.upper()} team",
			 "slug": f"t12-{self.prefix}-team-{frappe.generate_hash(length=6).lower()}",
			 "members": [{"host": h.name} for h in [*fixed, *rotating]]}
		).insert(ignore_permissions=True)
		rows = [{"host": h.name, "role": "Fixed"} for h in fixed] + [{"host": h.name, "role": "Rotating"} for h in rotating]
		ev = make_event(team=team.name, kind=kind, hosts=rows, **kw)
		frappe.db.commit()  # nosemgrep
		return ev

	def own_event(self, host, **kw):
		ev = make_event(host=host.name, **kw)
		frappe.db.commit()  # nosemgrep
		return ev

	def block(self, host, start, minutes=30, status="Confirmed"):
		"""A one-on-one booking on the host's own event type (is_demo so any status can be set)."""
		ev = self.own_event(host)
		b = frappe.get_doc(
			{"doctype": "Scheduler Booking", "event_type": ev.name, "kind": "One-on-one", "status": status,
			 "start_utc": start, "end_utc": start + timedelta(minutes=minutes), "invitee_name": "Demo Invitee",
			 "invitee_email": "demo.blocker@example.com", "is_demo": 1,
			 "hosts": [{"host": host.name, "role": "Organizer"}]}
		).insert(ignore_permissions=True)
		frappe.db.commit()  # nosemgrep
		return b

	def seed(self, ev, host, status="Confirmed", created=NOW - timedelta(days=1), day_offset=0, minute=0):
		"""A past Assigned round-robin booking with a chosen created_at_utc (direct insert, is_demo)."""
		_n[0] += 1
		start = datetime(2026, 11, 1, 9, minute) + timedelta(days=day_offset, minutes=30 * _n[0])
		doc = frappe.get_doc(
			{"doctype": "Scheduler Booking", "event_type": ev.name, "kind": "Round robin", "status": status,
			 "start_utc": start, "end_utc": start + timedelta(minutes=30), "invitee_name": "Demo Invitee",
			 "invitee_email": f"demo.seed{frappe.generate_hash(length=6)}@example.com", "is_demo": 1,
			 "created_at_utc": created, "hosts": [{"host": host.name, "role": "Assigned"}]}
		).insert(ignore_permissions=True)
		return doc

	def purge_bookings(self):
		frappe.db.rollback()
		hosts = frappe.get_all("Scheduler Host", filters={"slug": ("like", f"t12-{self.prefix}%")}, pluck="name")
		for n in set(frappe.get_all("Scheduler Booking Host", filters={"host": ("in", hosts or ["~none~"])}, pluck="parent")):
			for j in frappe.get_all("Scheduler Job", filters={"booking": n}, pluck="name"):
				frappe.delete_doc("Scheduler Job", j, force=True, ignore_permissions=True)
			frappe.delete_doc("Scheduler Booking", n, force=True, ignore_permissions=True)
		frappe.db.commit()  # nosemgrep

	def err(self, fn, *a, **kw):
		with self.assertRaises(frappe.ValidationError) as ctx:
			fn(*a, **kw)
		return code_of(ctx.exception)

	def assigned_of(self, booking):
		return next(r.host for r in booking.hosts if r.role == "Assigned")


class TestRoundRobin(TeamFixtures, IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		frappe.set_user("Administrator")
		cls.wipe()

	@classmethod
	def tearDownClass(cls):
		frappe.set_user("Administrator")
		cls.wipe()
		super().tearDownClass()

	def setUp(self):
		p = mock.patch.object(frappe, "enqueue")
		p.start()
		self.addCleanup(p.stop)
		self.addCleanup(self.purge_bookings)
		self.a, self.b, self.c = self.new_host("a"), self.new_host("b"), self.new_host("c")

	def book(self, ev, start=T10, i=1, now=NOW, **kw):
		return eng.create(ev, start, now=now, **args(i, **kw))

	# ---------------------------------------------------------------------------------- slot answer
	def test_slots_are_the_union_of_rotating_hosts_and_say_nothing_about_hosts(self):
		ev = self.team_event("Round robin", [self.a, self.b, self.c])
		self.block(self.a, T10)
		self.block(self.b, T10)
		self.block(self.a, T10.replace(hour=9))
		out = slot_eng.get_month_slots(ev, "2027-01", now=NOW)
		starts = {s["start"] for s in out}
		self.assertIn("2027-01-05T10:00:00Z", starts)  # c is free
		self.assertIn("2027-01-05T09:00:00Z", starts)  # b and c are free
		for s in out:
			self.assertEqual(set(s), {"start"})
		self.block(self.c, T10)
		starts = {s["start"] for s in slot_eng.get_month_slots(ev, "2027-01", now=NOW)}
		self.assertNotIn("2027-01-05T10:00:00Z", starts)  # every rotating host busy

	def test_fixed_host_cuts_the_union(self):
		fixed = self.new_host("d")
		ev = self.team_event("Round robin", [self.a, self.b], [fixed])
		self.block(fixed, T10)
		self.block(fixed, T10.replace(hour=11))
		starts = {s["start"] for s in slot_eng.get_month_slots(ev, "2027-01", now=NOW)}
		self.assertNotIn("2027-01-05T10:00:00Z", starts)
		self.assertNotIn("2027-01-05T11:00:00Z", starts)
		self.assertIn("2027-01-05T09:00:00Z", starts)
		self.assertEqual(self.err(eng.create, ev, T10, now=NOW, **args()), "SLOT_TAKEN")
		# a fixed host stays on the booking next to the assigned rotating host, and is never the one picked
		r = self.book(ev, T10.replace(hour=9))
		roles = {x.role: x.host for x in r.booking.hosts}
		self.assertEqual(roles["Fixed"], fixed.name)
		self.assertEqual(roles["Assigned"], self.a.name)  # first in the turn order

	def counts(self, ev):
		rows = frappe.get_all("Scheduler Booking", filters={"event_type": ev.name, "status": ("in", ["Pending", "Confirmed"])}, pluck="name")
		out = {}
		for n in rows:
			h = self.assigned_of(frappe.get_doc("Scheduler Booking", n))
			out[h] = out.get(h, 0) + 1
		return out

	# ------------------------------------------------------------------------------ fairness
	def run_bookings(self, ev, n):
		for i in range(n):
			day, slot = divmod(i, 6)
			start = T10 + timedelta(days=day, minutes=30 * slot - 60)  # 09:00 .. 11:30, Tue onwards
			if (start.weekday() >= 5):
				start += timedelta(days=7 - start.weekday())
			self.book(ev, start, i=i + 1, now=NOW + timedelta(minutes=i))
		return self.counts(ev)

	def test_fairness_three_equal_hosts_ten_each(self):
		ev = self.team_event("Round robin", [self.a, self.b, self.c])
		counts = self.run_bookings(ev, 30)
		self.assertEqual(sum(counts.values()), 30)
		self.assertEqual(counts, {self.a.name: 10, self.b.name: 10, self.c.name: 10})  # strict turns

	# ------------------------------------------------------------------------------ lifecycle
	def test_cancelled_booking_frees_the_time(self):
		ev = self.team_event("Round robin", [self.a, self.b])
		r1 = self.book(ev, T10, i=1)
		r2 = self.book(ev, T10, i=2, now=NOW + timedelta(minutes=1))
		self.assertEqual({self.assigned_of(r1.booking), self.assigned_of(r2.booking)}, {self.a.name, self.b.name})
		self.assertEqual(self.err(eng.create, ev, T10, now=NOW + timedelta(minutes=2), **args(3)), "SLOT_TAKEN")
		first = self.assigned_of(r1.booking)
		eng.cancel(r1.booking.name, "test", "host", now=NOW + timedelta(minutes=3))
		r3 = self.book(ev, T10, i=4, now=NOW + timedelta(minutes=4))
		self.assertEqual(self.assigned_of(r3.booking), first)  # the only host free at 10:00 again

	def test_reschedule_keeps_the_host_when_free_and_moves_when_busy(self):
		ev = self.team_event("Round robin", [self.a, self.b])
		r = self.book(ev, T10)
		host = self.assigned_of(r.booking)
		other = self.b if host == self.a.name else self.a
		moved = eng.reschedule(r.booking.name, T10.replace(hour=11), actor="host", now=NOW + timedelta(minutes=5))
		self.assertEqual(self.assigned_of(moved.booking), host)
		# now the assigned host is busy at 14:00: the other host takes it
		self.block(self.a if host == self.a.name else self.b, T10.replace(hour=14))
		moved = eng.reschedule(r.booking.name, T10.replace(hour=14), actor="host", now=NOW + timedelta(minutes=6))
		self.assertEqual(self.assigned_of(moved.booking), other.name)

	def test_round_robin_and_one_on_one_share_a_host_and_start(self):
		ev = self.team_event("Round robin", [self.a])
		own = self.own_event(self.a)
		r = self.book(ev, T10)
		self.assertEqual(self.err(eng.create, own, T10, now=NOW, **args(2)), "SLOT_TAKEN")
		own2 = self.own_event(self.a)
		eng.create(own2, T10.replace(hour=11), now=NOW, **args(3))
		self.assertEqual(self.err(eng.create, ev, T10.replace(hour=11), now=NOW, **args(4)), "SLOT_TAKEN")
		self.assertEqual(r.booking.status, "Confirmed")
