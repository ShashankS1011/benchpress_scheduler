"""T-13: booking engine (engine/booking.py, engine/tokens.py) against the database.

Run: bench --site scheduler.localhost run-tests --app benchpress_scheduler --module benchpress_scheduler.tests.test_eng_booking

The fixtures are COMMITTED (the concurrency tests need a second database connection to see them) and
removed in tearDownClass: users t12.t13*, slugs t12-t13*. frappe.enqueue is patched, so no worker runs.
"""

import hashlib
import threading
import time as _time
from datetime import datetime, timedelta
from unittest import mock

import frappe
from frappe.tests import IntegrationTestCase

from benchpress_scheduler.engine import booking as eng
from benchpress_scheduler.engine import history
from benchpress_scheduler.engine import slots as slot_eng
from benchpress_scheduler.engine import tokens
from benchpress_scheduler.jobs import outbox
from benchpress_scheduler.tests import factory
from benchpress_scheduler.tests.test_eng_slots import make_event, make_host, make_schedule, make_user

NOW = datetime(2027, 1, 4, 8, 0)  # Monday 08:00 UTC
TUE = datetime(2027, 1, 5)
T10 = TUE.replace(hour=10)
_n = [0]


def key():
	_n[0] += 1
	return f"t13-key-{_n[0]:06d}-{frappe.generate_hash(length=8)}"


def args(i=1, **kw):
	base = {"name": f"Demo Invitee {i}", "email": f"demo.invitee{i}@example.com", "tz": "Europe/Berlin", "answers": {}, "consent": True, "idempotency_key": key()}
	base.update(kw)
	return base


def code_of(exc_or_ctx):
	return (frappe.local.response or {}).get("sched_error", {}).get("code")


def run_in_thread(fn, results, idx, gate=None):
	site, sites_path = frappe.local.site, frappe.local.sites_path

	def target():
		try:
			frappe.init(site=site, sites_path=sites_path)
			frappe.connect()
			frappe.set_user("Administrator")
			frappe.flags.in_test = True
			# MariaDB 11.8 defaults to snapshot isolation: a locking read of a row changed after the
			# transaction's first read fails. Turn it on here so the test holds whatever the server default is.
			frappe.db.sql("SET SESSION innodb_snapshot_isolation = ON")
			if gate:
				gate.wait(10)
			try:
				results[idx] = ("ok", fn())
			except BaseException as exc:
				results[idx] = ("err", code_of(exc) or type(exc).__name__)
		finally:
			frappe.destroy()

	t = threading.Thread(target=target)
	t.start()
	return t


class BookingCase(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		frappe.set_user("Administrator")
		cls.wipe()
		cls.host = make_host("t13a")
		cls.sched = make_schedule(cls.host.name)
		frappe.db.set_value("Scheduler Host", cls.host.name, "default_schedule", cls.sched.name)
		frappe.db.commit()  # nosemgrep

	@classmethod
	def purge_bookings(cls):
		"""Committed bookings of the fixture hosts would block the next test's slots."""
		factory.retry_on_deadlock(cls._purge_bookings)

	@classmethod
	def _purge_bookings(cls):
		frappe.db.rollback()
		hosts = frappe.get_all("Scheduler Host", filters={"slug": ("like", "t12-t13%")}, pluck="name")
		names = frappe.get_all("Scheduler Booking Host", filters={"host": ("in", hosts or ["~none~"])}, pluck="parent")
		for n in set(names):
			for j in frappe.get_all("Scheduler Job", filters={"booking": n}, pluck="name"):
				frappe.delete_doc("Scheduler Job", j, force=True, ignore_permissions=True)
			frappe.delete_doc("Scheduler Booking", n, force=True, ignore_permissions=True)
		frappe.db.commit()  # nosemgrep

	@classmethod
	def wipe(cls):
		cls.purge_bookings()
		frappe.db.rollback()
		hosts = frappe.get_all("Scheduler Host", filters={"slug": ("like", "t12-t13%")}, pluck="name")
		events = frappe.get_all("Scheduler Event Type", filters={"host": ("in", hosts or ["~none~"])}, pluck="name")
		team_events = frappe.get_all("Scheduler Event Host", filters={"host": ("in", hosts or ["~none~"])}, pluck="parent")
		events = list(set(events) | set(team_events))
		for n in frappe.get_all("Scheduler Booking", filters={"event_type": ("in", events or ["~none~"])}, pluck="name"):
			for j in frappe.get_all("Scheduler Job", filters={"booking": n}, pluck="name"):
				frappe.delete_doc("Scheduler Job", j, force=True, ignore_permissions=True)
			frappe.delete_doc("Scheduler Booking", n, force=True, ignore_permissions=True)
		for n in events:
			frappe.delete_doc("Scheduler Event Type", n, force=True, ignore_permissions=True)
		for n in hosts:
			frappe.db.set_value("Scheduler Host", n, "default_schedule", None)
		for n in frappe.get_all("Scheduler Schedule", filters={"host": ("in", hosts or ["~none~"])}, pluck="name"):
			frappe.delete_doc("Scheduler Schedule", n, force=True, ignore_permissions=True)
		for n in hosts:
			frappe.delete_doc("Scheduler Host", n, force=True, ignore_permissions=True)
		for u in frappe.get_all("User", filters={"email": ("like", "t12.t13%")}, pluck="name"):
			frappe.delete_doc("User", u, force=True, ignore_permissions=True)
		frappe.db.commit()  # nosemgrep

	@classmethod
	def tearDownClass(cls):
		frappe.set_user("Administrator")
		cls.wipe()
		super().tearDownClass()

	def setUp(self):
		self.enqueued = []
		p = mock.patch.object(frappe, "enqueue", side_effect=lambda *a, **k: self.enqueued.append(k.get("name")))
		p.start()
		self.addCleanup(p.stop)
		self.addCleanup(self.purge_bookings)

	def event(self, **kw):
		ev = make_event(host=self.host.name, window_days=60, **kw)
		frappe.db.commit()  # nosemgrep
		return ev

	def book(self, ev, start=T10, i=1, **kw):
		return eng.create(ev, start, now=NOW, **args(i, **kw))

	def active(self, ev):
		return frappe.get_all("Scheduler Booking", filters={"event_type": ev.name, "status": ("in", ["Pending", "Confirmed"])}, pluck="name")

	def err(self, fn, *a, **kw):
		with self.assertRaises(frappe.ValidationError) as ctx:
			fn(*a, **kw)
		return code_of(ctx.exception), ctx.exception

	# ---------------------------------------------------------------------------------- create basics
	def test_create_confirmed_with_token_history_and_lock_key(self):
		ev = self.event()
		r = self.book(ev)
		self.assertFalse(r.replayed)
		self.assertEqual(len(r.manage_token), 43)
		b = r.booking
		self.assertEqual(b.status, "Confirmed")
		self.assertEqual(b.manage_token_hash, hashlib.sha256(r.manage_token.encode()).hexdigest())
		self.assertEqual(b.sequence, 0)
		self.assertTrue(b.ics_uid.startswith(b.booking_uid))
		self.assertEqual(b.created_at_utc, NOW)
		self.assertEqual([(h.action, h.actor, h.at_utc, h.to_start_utc) for h in history.get_entries(b)], [("created", "Guest", NOW, T10)])
		self.assertFalse(frappe.db.exists("Version", {"ref_doctype": "Scheduler Booking", "docname": b.name}), "an insert writes no Version")
		self.assertTrue(all(h.lock_key for h in b.hosts))
		self.assertEqual(b.token_expires_utc, b.end_utc + timedelta(days=7))
		self.assertTrue(b.join_url.startswith("https://"))  # Jitsi room, no HTTP
		# the raw token exists nowhere in the booking row or in the job payloads
		raw = frappe.db.sql("select * from `tabScheduler Booking` where name=%s", b.name, as_dict=True)[0]
		self.assertNotIn(r.manage_token, repr(raw))
		jobs = frappe.get_all("Scheduler Job", filters={"booking": b.name}, fields=["payload", "name"])
		self.assertTrue(jobs)
		self.assertNotIn(r.manage_token, repr([j.payload for j in jobs]))

	def test_unique_indexes(self):
		idx = frappe.db.sql(
			"select column_name, non_unique from information_schema.statistics where table_schema=database() and table_name='tabScheduler Booking' and column_name in ('idempotency_key','manage_token_hash')",
			as_dict=True,
		)
		self.assertEqual({r.column_name: r.non_unique for r in idx}, {"idempotency_key": 0, "manage_token_hash": 0})

	def test_validation_errors_are_invalid(self):
		ev = self.event()
		code, _e = self.err(eng.create, ev, T10, now=NOW, **args(email="not-an-email"))
		self.assertEqual(code, "INVALID")
		code, _e = self.err(eng.create, ev, T10, now=NOW, **args(tz="Mars/Base"))
		self.assertEqual(code, "INVALID")
		code, _e = self.err(eng.create, ev, T10, now=NOW, **args(idempotency_key="short"))
		self.assertEqual(code, "INVALID")

	def test_outside_window_and_taken_codes(self):
		ev = self.event(min_notice_minutes=240)
		code, _e = self.err(eng.create, ev, NOW + timedelta(hours=1), now=NOW, **args())
		self.assertEqual(code, "OUTSIDE_WINDOW")
		self.book(ev)
		code, _e = self.err(eng.create, ev, T10, now=NOW, **args(2))
		self.assertEqual(code, "SLOT_TAKEN")

	def test_answers_are_cleaned_and_required_enforced(self):
		ev = self.event(
			questions=[
				{"key": "company", "label": "Company", "type": "short text", "required": 1},
				{"key": "plan", "label": "Plan", "type": "dropdown", "options": "A\nB"},
			]
		)
		code, _e = self.err(eng.create, ev, T10, now=NOW, **args(answers={"plan": "A"}))
		self.assertEqual(code, "INVALID")
		r = self.book(ev, answers={"company": "<b>Demo Co</b>", "plan": "B", "stray": "x"})
		import json

		self.assertEqual(json.loads(r.booking.answers), {"company": "Demo Co", "plan": "B"})

	# ------------------------------------------------------------------------------------ concurrency
	def two(self, ev, f1, f2):
		gate = threading.Barrier(2)
		res = {}
		ts = [run_in_thread(f1, res, 0, gate), run_in_thread(f2, res, 1, gate)]
		for t in ts:
			t.join(30)
		return [res[0], res[1]]

	def test_two_connections_same_slot_one_confirmed(self):
		ev = self.event()
		a1, a2 = args(1), args(2)
		out = self.two(
			ev,
			lambda: eng.create(ev.name, T10, now=NOW, **a1).booking.name,
			lambda: eng.create(ev.name, T10, now=NOW, **a2).booking.name,
		)
		self.assertEqual(sorted(o[0] for o in out), ["err", "ok"], out)
		self.assertEqual([o[1] for o in out if o[0] == "err"], ["SLOT_TAKEN"])
		frappe.db.rollback()
		self.assertEqual(len(self.active(ev)), 1)

	def test_two_connections_overlapping_starts_only_the_lock_can_stop_it(self):
		ev = self.event(duration_minutes=60)  # 10:00 and 10:30 overlap but have different lock_keys
		a1, a2 = args(1), args(2)
		out = self.two(
			ev,
			lambda: eng.create(ev.name, T10, now=NOW, **a1).booking.name,
			lambda: eng.create(ev.name, T10 + timedelta(minutes=30), now=NOW, **a2).booking.name,
		)
		self.assertEqual(sum(1 for o in out if o[0] == "ok"), 1, out)
		frappe.db.rollback()
		self.assertEqual(len(self.active(ev)), 1)

	def test_concurrent_same_key_returns_same_booking(self):
		ev = self.event()
		a = args(1)
		out = self.two(
			ev,
			lambda: (lambda r: (r.booking.name, r.manage_token, r.replayed))(eng.create(ev.name, T10, now=NOW, **a)),
			lambda: (lambda r: (r.booking.name, r.manage_token, r.replayed))(eng.create(ev.name, T10, now=NOW, **a)),
		)
		self.assertEqual([o[0] for o in out], ["ok", "ok"], out)
		(n1, t1, r1), (n2, t2, r2) = out[0][1], out[1][1]
		self.assertEqual(n1, n2)
		self.assertEqual(sorted([r1, r2]), [False, True])
		replay_token = t1 if r1 else t2
		self.assertEqual(replay_token, "")
		frappe.db.rollback()
		self.assertEqual(len(self.active(ev)), 1)

	def test_sequential_replay_and_mismatches(self):
		ev = self.event()
		a = args(1)
		first = eng.create(ev, T10, now=NOW, **a)
		again = eng.create(ev, T10, now=NOW, **a)
		self.assertTrue(again.replayed)
		self.assertEqual(again.manage_token, "")
		self.assertEqual(again.booking.name, first.booking.name)
		for change in ({"email": "other.person@example.com"},):
			code, exc = self.err(eng.create, ev, T10, now=NOW, **{**a, **change})
			self.assertEqual(code, "INVALID")
			self.assertNotIn(first.booking.name, str(exc))
		code, _e = self.err(eng.create, ev, T10 + timedelta(minutes=30), now=NOW, **a)
		self.assertEqual(code, "INVALID")
		ev2 = self.event()
		code, exc = self.err(eng.create, ev2, T10, now=NOW, **a)
		self.assertEqual(code, "INVALID")
		self.assertNotIn(first.booking.name, str(exc))
		self.assertEqual(len(self.active(ev)), 1)

	def test_deadlock_and_lock_timeout_become_slot_taken(self):
		ev = self.event()
		for exc in (frappe.QueryDeadlockError("1213"), frappe.QueryTimeoutError("1205")):
			with mock.patch.object(slot_eng, "find_slot", side_effect=exc):
				code, _e = self.err(eng.create, ev, T10, now=NOW, **args())
			self.assertEqual(code, "SLOT_TAKEN")
		self.assertEqual(self.active(ev), [])

	def test_real_lock_timeout_is_slot_taken_after_five_seconds(self):
		ev = self.event()
		held, release = threading.Event(), threading.Event()
		res = {}

		def holder():
			H = frappe.qb.DocType("Scheduler Host")
			frappe.qb.from_(H).select(H.name).where(H.name == self.host.name).for_update().run()
			held.set()
			release.wait(20)
			frappe.db.rollback()

		t = run_in_thread(holder, res, 0)
		self.assertTrue(held.wait(10))
		started = _time.monotonic()
		try:
			code, _e = self.err(eng.create, ev, T10, now=NOW, **args())
		finally:
			release.set()
			t.join(20)
		waited = _time.monotonic() - started
		self.assertEqual(code, "SLOT_TAKEN")
		self.assertGreaterEqual(waited, 4.5)
		self.assertLess(waited, 9)
		self.assertEqual(self.active(ev), [])

	# --------------------------------------------------------------------------------------- tokens
	def test_reschedule_rotates_token_and_keeps_identity(self):
		ev = self.event()
		r = self.book(ev)
		b = r.booking
		k = key()
		new = eng.reschedule_by_token(r.manage_token, T10 + timedelta(minutes=30), k, now=NOW)
		self.assertFalse(new.replayed)
		nb = new.booking
		self.assertEqual((nb.booking_uid, nb.ics_uid), (b.booking_uid, b.ics_uid))
		self.assertEqual(nb.sequence, 1)
		self.assertNotEqual(new.manage_token, r.manage_token)
		self.assertEqual(nb.manage_token_hash, tokens.hash_token(new.manage_token))
		self.assertEqual(nb.prev_token_hash, tokens.hash_token(r.manage_token))
		self.assertEqual(nb.prev_token_until_utc, NOW + timedelta(minutes=10))
		self.assertEqual(nb.reschedule_key, k)
		self.assertEqual(nb.start_utc, T10 + timedelta(minutes=30))

	def test_old_token_grace_rules(self):
		ev = self.event()
		r = self.book(ev)
		k = key()
		new = eng.reschedule_by_token(r.manage_token, T10 + timedelta(minutes=30), k, now=NOW)
		# same key within 10 minutes: replayed, no token
		again = eng.reschedule_by_token(r.manage_token, T10 + timedelta(minutes=30), k, now=NOW + timedelta(minutes=5))
		self.assertTrue(again.replayed)
		self.assertEqual(again.manage_token, "")
		self.assertEqual(again.booking.name, new.booking.name)
		self.assertEqual(again.booking.sequence, 1)
		# another key: NOT_FOUND
		code, _e = self.err(eng.reschedule_by_token, r.manage_token, T10 + timedelta(hours=1), key(), now=NOW + timedelta(minutes=5))
		self.assertEqual(code, "NOT_FOUND")
		# the same key after 10 minutes: NOT_FOUND
		code, _e = self.err(eng.reschedule_by_token, r.manage_token, T10 + timedelta(minutes=30), k, now=NOW + timedelta(minutes=11))
		self.assertEqual(code, "NOT_FOUND")
		# the old token cannot cancel or read either
		code, _e = self.err(eng.cancel_by_token, r.manage_token, now=NOW)
		self.assertEqual(code, "NOT_FOUND")
		self.assertIsNone(eng.get_by_token(r.manage_token, now=NOW))
		self.assertIsNotNone(eng.get_by_token(new.manage_token, now=NOW))

	def test_reschedule_treats_own_slot_as_free_and_other_slot_taken(self):
		ev = self.event(duration_minutes=60)
		r = self.book(ev)
		self.book(ev, T10 + timedelta(hours=4), i=2)
		moved = eng.reschedule(r.booking.name, T10 + timedelta(minutes=30), now=NOW)  # 10:30-11:30 overlaps its own 10:00-11:00
		self.assertEqual(moved.booking.start_utc, T10 + timedelta(minutes=30))
		code, _e = self.err(eng.reschedule, r.booking.name, T10 + timedelta(hours=4), now=NOW)
		self.assertEqual(code, "SLOT_TAKEN")

	def test_cancel_clears_lock_key_and_offers_slot_again(self):
		ev = self.event()
		r = self.book(ev)
		self.assertIsNone(slot_eng.find_slot(ev, T10, now=NOW, use_external=False))
		done = eng.cancel_by_token(r.manage_token, "no longer needed", now=NOW)
		self.assertEqual(done.status, "Cancelled")
		self.assertEqual(done.sequence, 1)
		self.assertTrue(all(not h.lock_key for h in done.hosts))
		self.assertIsNotNone(slot_eng.find_slot(ev, T10, now=NOW, use_external=False))
		again = eng.cancel(done.name, "", now=NOW)  # second cancel is a no-op
		self.assertEqual([(h.action, h.actor, h.note) for h in history.get_entries(again)], [("created", "Guest", ""), ("cancelled", "Guest", "no longer needed")])
		r2 = self.book(ev, i=2)
		self.assertEqual(r2.booking.status, "Confirmed")

	def test_history_has_three_rows(self):
		ev = self.event()
		r = self.book(ev)
		eng.reschedule_by_token(r.manage_token, T10 + timedelta(minutes=30), key(), now=NOW)
		b = eng.cancel(r.booking.name, "x", now=NOW)
		entries = history.get_entries(b)
		self.assertEqual([h.action for h in entries], ["created", "rescheduled", "cancelled"])
		# the invitee's link writes as Guest whoever is signed in; a host call keeps the signed-in user
		self.assertEqual([h.actor for h in entries], ["Guest", "Guest", "Administrator"])
		self.assertEqual((entries[0].to_start_utc, entries[1].from_start_utc, entries[1].to_start_utc), (T10, T10, T10 + timedelta(minutes=30)))
		self.assertEqual((entries[2].from_start_utc, entries[2].note), (T10 + timedelta(minutes=30), "x"))
		self.assertEqual(frappe.session.user, "Administrator")

	# ------------------------------------------------------------------------------------------ group
	def test_group_seats(self):
		ev = self.event(kind="Group", seats=3)
		made = [self.book(ev, i=i) for i in (1, 2, 3)]
		self.assertEqual(len(self.active(ev)), 3)
		code, _e = self.err(eng.create, ev, T10, now=NOW, **args(4))
		self.assertEqual(code, "SLOT_TAKEN")
		eng.cancel(made[0].booking.name, now=NOW)
		self.book(ev, i=5)
		code, _e = self.err(eng.create, ev, T10, now=NOW, **args(6))
		self.assertEqual(code, "SLOT_TAKEN")
		self.assertEqual(len(self.active(ev)), 3)
		ev2 = self.event(kind="Group", seats=3)
		late = T10 + timedelta(hours=4)
		self.book(ev2, late, i=1)
		code, _e = self.err(eng.create, ev2, late, now=NOW, **args(1))  # same person twice
		self.assertEqual(code, "INVALID")

	def test_group_concurrent_last_seat(self):
		ev = self.event(kind="Group", seats=1)
		a1, a2 = args(1), args(2)
		out = self.two(
			ev,
			lambda: eng.create(ev.name, T10, now=NOW, **a1).booking.name,
			lambda: eng.create(ev.name, T10, now=NOW, **a2).booking.name,
		)
		self.assertEqual(sorted(o[0] for o in out), ["err", "ok"], out)
		frappe.db.rollback()
		self.assertEqual(len(self.active(ev)), 1)

	def test_group_concurrent_n_seats_gives_exactly_n(self):
		ev = self.event(kind="Group", seats=3)
		gate = threading.Barrier(6)
		res = {}
		ts = [
			run_in_thread(lambda a=args(i): eng.create(ev.name, T10, now=NOW, **a).booking.name, res, i, gate)
			for i in range(6)
		]
		for t in ts:
			t.join(30)
		out = [res[i] for i in range(6)]
		self.assertEqual(sum(1 for o in out if o[0] == "ok"), 3, out)
		self.assertEqual(sorted(o[1] for o in out if o[0] == "err"), ["SLOT_TAKEN"] * 3, out)
		frappe.db.rollback()
		self.assertEqual(len(self.active(ev)), 3)

	# ---------------------------------------------------------------------------------------- pending
	def test_pending_holds_slot_accept_decline_expire(self):
		ev = self.event(requires_confirmation=1)
		r = self.book(ev)
		self.assertEqual(r.booking.status, "Pending")
		self.assertTrue(r.booking.expires_at_utc)
		code, _e = self.err(eng.create, ev, T10, now=NOW, **args(2))
		self.assertEqual(code, "SLOT_TAKEN")
		self.assertEqual(eng.accept(r.booking.name, now=NOW).status, "Confirmed")
		self.assertEqual(eng.accept(r.booking.name, now=NOW).status, "Confirmed")  # double click is harmless
		# decline frees the slot
		r2 = self.book(ev, T10 + timedelta(hours=4), i=3)
		self.assertEqual(eng.decline(r2.booking.name, "busy", now=NOW).status, "Declined")
		self.assertIsNotNone(slot_eng.find_slot(ev, T10 + timedelta(hours=4), now=NOW, use_external=False))
		# expiry frees the slot
		r3 = self.book(ev, T10 + timedelta(hours=5), i=4)
		mine = [r3.booking.name]  # never sweep other data on the site (the demo's own Pending request)
		self.assertEqual(eng.expire_pending(now=NOW + timedelta(hours=1), names=mine), 0)
		self.assertEqual(eng.expire_pending(now=NOW + timedelta(hours=60), names=mine), 1)
		self.assertEqual(frappe.db.get_value("Scheduler Booking", r3.booking.name, "status"), "Expired")
		self.assertTrue(all(not h.lock_key for h in frappe.get_doc("Scheduler Booking", r3.booking.name).hosts))
		decided = {
			name: history.get_entries(frappe.get_doc("Scheduler Booking", name))[-1]
			for name in (r.booking.name, r2.booking.name, r3.booking.name)
		}
		self.assertEqual([(h.action, h.actor) for h in decided.values()], [("accepted", "Administrator"), ("declined", "Administrator"), ("expired", "Administrator")])
		self.assertEqual(decided[r2.booking.name].note, "busy")
		self.assertEqual(len(history.get_entries(frappe.get_doc("Scheduler Booking", r.booking.name))), 2, "a double click writes nothing")

	def test_accept_after_expiry_is_refused(self):
		ev = self.event(requires_confirmation=1)
		r = self.book(ev)
		frappe.set_user("Guest")  # whoever answers, the expiry is the system's
		try:
			code, _e = self.err(eng.accept, r.booking.name, now=NOW + timedelta(hours=60))
		finally:
			frappe.set_user("Administrator")
		self.assertEqual(code, "INVALID")
		self.assertEqual(frappe.db.get_value("Scheduler Booking", r.booking.name, "status"), "Expired")
		last = history.get_entries(frappe.get_doc("Scheduler Booking", r.booking.name))[-1]
		self.assertEqual((last.action, last.actor, last.from_start_utc), ("expired", "Administrator", T10))

	# --------------------------------------------------------------------------------------- email cap
	def test_per_email_cap(self):
		ev = self.event()
		for h in (10, 11, 14):
			self.book(ev, TUE.replace(hour=h), i=1)
		code, _e = self.err(eng.create, ev, TUE.replace(hour=15), now=NOW, **args(1))
		self.assertEqual(code, "EMAIL_CAP")
		self.book(ev, TUE.replace(hour=15), i=2)  # another email is fine

	# --------------------------------------------------------------------------- no provider under lock
	def test_no_provider_call_between_lock_and_commit(self):
		ev = self.event()
		state = {"locked": False, "calls": []}
		real_lock = eng._lock_hosts

		def lock(names):
			real_lock(names)
			state["locked"] = True

		def guarded(name):
			def f(*a, **k):
				state["calls"].append((name, state["locked"]))
				return {}

			return f

		real_plan, real_jitsi = outbox.plan, eng.jitsi.new_room_url
		seen = []

		def plan(*a, **k):
			seen.append("plan")
			return real_plan(*a, **k)

		def room(*a, **k):
			seen.append("jitsi")
			return real_jitsi(*a, **k)

		with (
			mock.patch.object(eng, "_lock_hosts", side_effect=lock),
			mock.patch.object(slot_eng, "_external_busy", side_effect=guarded("busy")),
			mock.patch("benchpress_scheduler.integrations.busy.get_busy", side_effect=guarded("get_busy")),
			mock.patch("benchpress_scheduler.integrations.ssrf.safe_request", side_effect=AssertionError("provider call")),
			mock.patch("requests.sessions.Session.request", side_effect=AssertionError("provider call")),
			mock.patch.object(outbox, "plan", side_effect=plan),
			mock.patch.object(eng.jitsi, "new_room_url", side_effect=room),
		):
			self.book(ev)
		self.assertTrue(state["locked"])
		self.assertEqual(state["calls"], [("busy", False)])  # free/busy ran once, before the lock
		self.assertEqual(sorted(seen), ["jitsi", "plan"])

	def test_external_busy_before_lock_blocks_host(self):
		ev = self.event()
		busy = {self.host.name: [(T10 + timedelta(minutes=10), T10 + timedelta(minutes=20))]}
		with mock.patch.object(slot_eng, "_external_busy", return_value=busy):
			code, _e = self.err(eng.create, ev, T10, now=NOW, **args())
		self.assertEqual(code, "SLOT_TAKEN")

	# ------------------------------------------------------------------------------------ team kinds
	def team_event(self, kind, rotating_hosts, fixed_hosts=()):
		team = frappe.get_doc({"doctype": "Scheduler Team", "title": "T13 team", "slug": f"t12-t13-team-{frappe.generate_hash(length=6).lower()}", "members": [{"host": h.name} for h in [*fixed_hosts, *rotating_hosts]]}).insert(ignore_permissions=True)
		rows = [{"host": h.name, "role": "Fixed"} for h in fixed_hosts] + [{"host": h.name, "role": "Rotating", "priority": "Medium", "weight": 100} for h in rotating_hosts]
		ev = make_event(team=team.name, kind=kind, hosts=rows)
		frappe.db.commit()  # nosemgrep
		self.addCleanup(self._drop_team, team.name)
		return ev

	def _drop_team(self, name):
		frappe.db.rollback()
		frappe.db.delete("Scheduler Team Member", {"parent": name})
		frappe.delete_doc("Scheduler Team", name, force=True, ignore_permissions=True)
		frappe.db.commit()  # nosemgrep

	def extra_host(self, tag):
		h = make_host(tag)
		s = make_schedule(h.name)
		frappe.db.set_value("Scheduler Host", h.name, "default_schedule", s.name)
		frappe.db.commit()  # nosemgrep
		return h

	def test_round_robin_locks_every_host_and_assigns(self):
		h2, h3 = self.extra_host("t13b"), self.extra_host("t13c")
		fixed = self.extra_host("t13d")
		ev = self.team_event("Round robin", [self.host, h2, h3], [fixed])
		locked = []
		real = eng._lock_hosts
		with mock.patch.object(eng, "_lock_hosts", side_effect=lambda n: (locked.append(sorted(n)), real(n))[1]):
			r = self.book(ev)
		self.assertEqual(locked[0], sorted([self.host.name, h2.name, h3.name, fixed.name]))
		roles = {x.role: x.host for x in r.booking.hosts}
		self.assertIn(roles["Assigned"], (self.host.name, h2.name, h3.name))
		self.assertEqual(roles["Fixed"], fixed.name)
		self.assertEqual(r.booking.created_at_utc, NOW)
		# the next booking goes to a host with fewer bookings
		r2 = self.book(ev, T10 + timedelta(minutes=30), i=2)
		self.assertNotEqual({x.role: x.host for x in r2.booking.hosts}["Assigned"], roles["Assigned"])

	def test_collective_books_all_hosts(self):
		h2 = self.extra_host("t13e")
		ev = self.team_event("Collective", [], [self.host, h2])
		r = self.book(ev)
		self.assertEqual(sorted(x.host for x in r.booking.hosts), sorted([self.host.name, h2.name]))
		self.assertEqual(len([x for x in r.booking.hosts if x.role == "Organizer"]), 1)
		code, _e = self.err(eng.create, ev, T10, now=NOW, **args(2))
		self.assertEqual(code, "SLOT_TAKEN")

	# -------------------------------------------------------------------------------------- write-back
	def test_public_view_and_write_back(self):
		ev = self.event()
		r = self.book(ev)
		view = eng.public_view(r.booking, now=NOW)
		self.assertEqual(view["uid"], r.booking.booking_uid)
		self.assertEqual(view["conference_state"], "Ready")
		self.assertTrue(view["join_url"].startswith("https://"))
		self.assertTrue(view["can_cancel"])
		self.assertNotIn("invitee_email", view)
		eng.set_join_url(r.booking.name, "https://meet.google.com/abc-defg-hij", "Ready")
		eng.set_external(r.booking.name, "meet_event", "123")
		eng.set_calendar_event(r.booking.name, self.host.name, "google", "evt1")
		frappe.db.commit()  # nosemgrep
		b = frappe.get_doc("Scheduler Booking", r.booking.name)
		self.assertEqual((b.join_url, b.conference_state), ("https://meet.google.com/abc-defg-hij", "Ready"))
		self.assertIn("meet_event", b.external)
		self.assertEqual(b.hosts[0].calendar_event_id, "evt1")
		with self.assertRaises(ValueError):
			eng.set_join_url(r.booking.name, "javascript:alert(1)")

	def test_resolve_event_ref(self):
		ev = self.event()
		self.assertEqual(eng.resolve_event_ref(ev.route_key).name, ev.name)
		self.assertIsNone(eng.resolve_event_ref("h/nobody-here/nothing"))
		self.assertIsNone(eng.resolve_event_ref("../etc/passwd"))
