"""T-17: host booking API and dashboard (plan §3.3).

Run: bench --site scheduler.localhost run-tests --app benchpress_scheduler --module benchpress_scheduler.tests.test_api_bookings
Uses the t37 factory world (users t37.*, slugs t37-*); committed, removed in tearDownClass."""

import json
from datetime import datetime, timedelta
from unittest import mock

import frappe
from frappe.tests import IntegrationTestCase

from benchpress_scheduler.api import host as api
from benchpress_scheduler.engine import booking as eng
from benchpress_scheduler.engine import history
from benchpress_scheduler.tests import factory

BOOKING = "Scheduler Booking"


class Base(IntegrationTestCase):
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

	def as_(self, persona):
		frappe.set_user(self.w.emails[persona])

	def call(self, persona, method, **kw):
		self.as_(persona)
		frappe.local.response = frappe._dict(docs=[])
		try:
			return getattr(api, method)(**kw)
		finally:
			frappe.set_user("Administrator")

	def status_of(self, persona, method, **kw):
		try:
			self.call(persona, method, **kw)
			return 200
		except Exception as exc:  # noqa: BLE001
			return int(getattr(exc, "http_status_code", 500))

	def uids(self, persona, tab="upcoming", **kw):
		res = self.call(persona, "list_bookings", tab=tab, page_size=100, **kw)
		return {r["uid"] for r in res["rows"]}, res

	def new_booking(self, event=None, days=12, hour=10, i=None, **kw):
		i = i or 50 + frappe.db.count(BOOKING)
		start = factory.future_slot(days, hour)
		res = factory.book(event or self.w.event_a.name, start, i, **kw)
		frappe.db.commit()  # nosemgrep
		return res.booking

	def move(self, name, start, minutes=30):
		frappe.db.set_value(BOOKING, name, {"start_utc": start, "end_utc": start + timedelta(minutes=minutes)})
		# the host rows carry the start too (the document keeps them equal on every save; the lists walk them)
		frappe.db.set_value("Scheduler Booking Host", {"parent": name}, "booking_start_utc", start)
		frappe.db.commit()  # nosemgrep


class TestListBookings(Base):
	def test_scope_own_attended_team_admin(self):
		w = self.w
		a, _ = self.uids("host_a")
		self.assertIn(w.booking_a.name, a)
		self.assertNotIn(w.booking_b.name, a)
		b, _ = self.uids("host_b")
		self.assertIn(w.booking_b.name, b)
		self.assertNotIn(w.booking_a.name, b)
		self.assertNotIn(w.booking_team.name, b)
		m, _ = self.uids("manager")
		self.assertIn(w.booking_team.name, m)  # the manager sees the team's bookings
		self.assertNotIn(w.booking_a.name, m)
		self.assertNotIn(w.booking_b.name, m)
		adm, _ = self.uids("admin")
		self.assertTrue({w.booking_a.name, w.booking_b.name, w.booking_team.name} <= adm)
		sysm, _ = self.uids("sysmgr")
		self.assertTrue({w.booking_a.name, w.booking_b.name, w.booking_team.name} <= sysm)
		# a team booking is visible to the host it was assigned to ("attended")
		assigned = w.team_booking_host
		persona = "host_a" if assigned == w.host_a.name else "manager"
		self.assertIn(w.booking_team.name, self.uids(persona)[0])

	def test_no_role_and_guest_are_refused(self):
		self.assertEqual(self.status_of("nobody", "list_bookings", tab="upcoming"), 403)
		frappe.set_user("Guest")
		with self.assertRaises(frappe.PermissionError):
			api.list_bookings(tab="upcoming")

	def test_filters_run_in_sql_and_total_ignores_the_page(self):
		w = self.w
		extra = self.new_booking(w.event_a.name, days=13, hour=11)
		everything = {r["uid"] for r in self.call("host_a", "list_bookings", tab="upcoming", page_size=100)["rows"]}
		self.assertTrue({w.booking_a.name, extra.name} <= everything)
		one = self.call("host_a", "list_bookings", tab="upcoming", page=1, page_size=1)
		self.assertEqual(len(one["rows"]), 1)
		self.assertGreaterEqual(one["total"], 2)
		self.assertEqual(one["total"], len(everything))
		# the second page is the next row, ordered by start
		two = self.call("host_a", "list_bookings", tab="upcoming", page=2, page_size=1)
		self.assertNotEqual(one["rows"][0]["uid"], two["rows"][0]["uid"])
		# event type
		got, _ = self.uids("host_a", event_type=w.event_a.name)
		self.assertIn(w.booking_a.name, got)
		self.assertEqual(self.uids("host_a", event_type=w.event_group.name)[0], set())
		# host (admin only sees someone else's by filtering)
		got, _ = self.uids("admin", host=w.host_a.name)
		self.assertIn(w.booking_a.name, got)
		self.assertNotIn(w.booking_b.name, got)
		# search by invitee name and email, case-insensitive; never matches another host's rows for a host
		self.assertIn(w.booking_a.name, self.uids("host_a", search="INVITEE 1")[0])
		self.assertIn(w.booking_a.name, self.uids("host_a", search="t37.invitee1@")[0])
		self.assertEqual(self.uids("host_a", search="invitee 2")[0], set())
		# dates are local days of the viewer's zone (host A is in Europe/Berlin), end date inclusive
		day = w.booking_a.start_utc.date().isoformat()
		self.assertIn(w.booking_a.name, self.uids("host_a", date_from=day, date_to=day)[0])
		before = (w.booking_a.start_utc.date() - timedelta(days=1)).isoformat()
		self.assertNotIn(w.booking_a.name, self.uids("host_a", date_from=before, date_to=before)[0])
		after = (w.booking_a.start_utc.date() + timedelta(days=1)).isoformat()
		self.assertNotIn(w.booking_a.name, self.uids("host_a", date_from=after)[0])

	def test_bad_arguments_are_417(self):
		self.assertEqual(self.status_of("host_a", "list_bookings", tab="nope"), 417)
		self.assertEqual(self.status_of("host_a", "list_bookings", tab="past", date_from="31/12/2026"), 417)
		self.assertEqual(self.status_of("host_a", "list_bookings", tab="past", date_from="2026-12-10", date_to="2026-12-01"), 417)
		self.assertEqual(self.status_of("host_a", "list_bookings", tab="past", page="x"), 417)
		# a page size above the cap is clamped, not an error
		self.assertEqual(self.call("host_a", "list_bookings", tab="upcoming", page_size=100000)["total"] >= 1, True)

	def test_search_wildcards_and_quotes_are_data(self):
		for term in ("%", "' or 1=1 --", "\\", "_"):
			res = self.call("host_b", "list_bookings", tab="upcoming", search=term)
			self.assertNotIn(self.w.booking_a.name, {r["uid"] for r in res["rows"]})

	def test_tabs(self):
		w = self.w
		past = self.new_booking(w.event_a.name, days=14, hour=10)
		self.move(past.name, datetime.utcnow() - timedelta(days=2))
		cancelled = self.new_booking(w.event_a.name, days=15, hour=10)
		self.as_("host_a")
		api.cancel_booking(cancelled.name)
		frappe.set_user("Administrator")
		pend_ev = factory.make_event(host=w.host_a.name, requires_confirmation=1)
		frappe.db.commit()  # nosemgrep
		pending = self.new_booking(pend_ev.name, days=16, hour=10, created_by="Invitee")
		self.assertEqual(pending.status, "Pending")
		self.assertIn(past.name, self.uids("host_a", "past")[0])
		self.assertNotIn(past.name, self.uids("host_a", "upcoming")[0])
		self.assertIn(cancelled.name, self.uids("host_a", "cancelled")[0])
		self.assertNotIn(cancelled.name, self.uids("host_a", "upcoming")[0])
		self.assertIn(pending.name, self.uids("host_a", "pending")[0])
		self.assertNotIn(pending.name, self.uids("host_a", "upcoming")[0])
		# order: upcoming oldest first, past newest first
		rows = self.call("host_a", "list_bookings", tab="upcoming", page_size=100)["rows"]
		starts = [r["start"] for r in rows]
		self.assertEqual(starts, sorted(starts))
		row = next(r for r in rows if r["uid"] == w.booking_a.name)
		for key in ("uid", "status", "event_title", "color", "kind", "start", "end", "invitee_name", "invitee_email", "hosts", "location_type"):
			self.assertIn(key, row)
		self.assertTrue(row["start"].endswith("Z"))
		self.assertEqual(row["hosts"], [w.host_a.display_name])


class TestGetBooking(Base):
	def test_detail_has_answers_history_integrations_and_no_token(self):
		w = self.w
		res = self.call("host_a", "get_booking", uid=w.booking_a.name)
		b = res["booking"]
		self.assertEqual(b["uid"], w.booking_a.name)
		self.assertIn("answers", b)
		self.assertIn("location", b)
		self.assertEqual([h["action"] for h in res["history"]], ["created"])
		self.assertEqual(res["history"][0]["by"], w.booking_a.invitee_name)
		from benchpress_scheduler.jobs import outbox

		self.assertEqual(len(res["integrations"]), len(outbox.status_for(w.booking_a.name)))
		self.assertTrue(res["integrations"], "the create planned at least the mail jobs")
		for key in ("kind", "provider", "status", "reason", "at"):
			self.assertIn(key, res["integrations"][0])
		dump = json.dumps(res, default=str)
		tok = frappe.db.get_value(BOOKING, w.booking_a.name, ["manage_token_hash", "prev_token_hash"])
		self.assertNotIn(tok[0], dump)
		self.assertNotIn(w.manage_tokens["a"], dump)
		self.assertNotIn("token", dump.lower())
		self.assertNotIn("hash", dump.lower())

	def test_other_hosts_get_403_and_unknown_is_404(self):
		w = self.w
		self.assertEqual(self.status_of("host_b", "get_booking", uid=w.booking_a.name), 403)
		self.assertEqual(self.status_of("nobody", "get_booking", uid=w.booking_a.name), 403)
		self.assertEqual(self.status_of("host_a", "get_booking", uid="bk_doesnotexist"), 404)
		self.assertEqual(self.status_of("manager", "get_booking", uid=w.booking_team.name), 200)
		self.assertEqual(self.status_of("host_b", "get_booking", uid=w.booking_team.name), 403)

	def test_answers_are_returned(self):
		ev = factory.make_event(
			host=self.w.host_a.name,
			questions=[{"key": "company", "label": "Company", "type": "short text", "required": 0}],
		)
		frappe.db.commit()  # nosemgrep
		b = self.new_booking(ev.name, days=17, answers={"company": "Demo Co"})
		res = self.call("host_a", "get_booking", uid=b.name)
		self.assertEqual(res["booking"]["answers"], {"company": "Demo Co"})


class TestWrites(Base):
	def history_of(self, name):
		return history.get_entries(frappe.get_doc(BOOKING, name))

	def test_cancel_writes_history_naming_the_user_and_403_for_others(self):
		w = self.w
		b = self.new_booking(w.event_a.name, days=18)
		self.assertEqual(self.status_of("host_b", "cancel_booking", uid=b.name), 403)
		row = self.call("host_a", "cancel_booking", uid=b.name, reason="Demo reason")
		self.assertEqual(row["status"], "Cancelled")
		last = self.history_of(b.name)[-1]
		self.assertEqual((last.action, last.actor), ("cancelled", w.emails["host_a"]))
		self.assertEqual(last.note, "Demo reason")
		detail = self.call("host_a", "get_booking", uid=b.name)
		self.assertEqual(detail["history"][-1]["by"], frappe.db.get_value("User", w.emails["host_a"], "full_name"))

	def test_reschedule_writes_history_and_keeps_uid(self):
		w = self.w
		b = self.new_booking(w.event_a.name, days=19, hour=10)
		new = b.start_utc + timedelta(hours=1)
		self.assertEqual(self.status_of("host_b", "reschedule_booking", uid=b.name, start=new.isoformat() + "Z"), 403)
		row = self.call("host_a", "reschedule_booking", uid=b.name, start=new.strftime("%Y-%m-%dT%H:%M:%SZ"))
		self.assertEqual(row["uid"], b.name)
		self.assertEqual(row["start"], new.strftime("%Y-%m-%dT%H:%M:%SZ"))
		last = self.history_of(b.name)[-1]
		self.assertEqual((last.action, last.actor), ("rescheduled", w.emails["host_a"]))
		self.assertEqual(self.status_of("host_a", "reschedule_booking", uid=b.name, start="not a date"), 417)
		self.assertEqual(self.status_of("host_a", "reschedule_booking", uid=b.name, start="2020-01-01T10:00:00Z"), 417)

	def test_accept_and_decline_write_history(self):
		w = self.w
		ev = factory.make_event(host=w.host_a.name, requires_confirmation=1)
		frappe.db.commit()  # nosemgrep
		p1 = self.new_booking(ev.name, days=20, hour=10, created_by="Invitee")
		p2 = self.new_booking(ev.name, days=20, hour=11, created_by="Invitee")
		self.assertEqual(self.status_of("host_b", "accept_booking", uid=p1.name), 403)
		self.assertEqual(self.status_of("host_b", "decline_booking", uid=p2.name), 403)
		self.assertEqual(self.call("host_a", "accept_booking", uid=p1.name)["status"], "Confirmed")
		self.assertEqual(self.call("host_a", "decline_booking", uid=p2.name, reason="Demo no")["status"], "Declined")
		for name, action in ((p1.name, "accepted"), (p2.name, "declined")):
			last = self.history_of(name)[-1]
			self.assertEqual((last.action, last.actor), (action, w.emails["host_a"]))

	def test_manager_and_admin_can_act_on_a_team_booking(self):
		w = self.w
		b = self.new_booking(w.event_rr.name, days=21, hour=10)
		self.assertEqual(self.call("manager", "cancel_booking", uid=b.name)["status"], "Cancelled")
		self.assertEqual(self.history_of(b.name)[-1].actor, w.emails["manager"])
		c = self.new_booking(w.event_rr.name, days=21, hour=11)
		self.assertEqual(self.call("admin", "cancel_booking", uid=c.name)["status"], "Cancelled")
		self.assertEqual(self.status_of("host_b", "cancel_booking", uid=self.new_booking(w.event_rr.name, days=21, hour=12).name), 403)

	def test_a_host_never_sees_the_name_of_the_admin_who_acted(self):
		w = self.w
		b = self.new_booking(w.event_a.name, days=21, hour=13)
		self.call("admin", "cancel_booking", uid=b.name, reason="Demo reason")
		self.assertEqual(self.history_of(b.name)[-1].actor, w.emails["admin"])
		admin_name = frappe.db.get_value("User", w.emails["admin"], "full_name")
		self.assertEqual(self.call("host_a", "get_booking", uid=b.name)["history"][-1]["by"], "Admin")
		self.assertEqual(self.call("admin", "get_booking", uid=b.name)["history"][-1]["by"], admin_name)
		self.assertNotIn(admin_name, json.dumps(self.call("host_a", "get_booking", uid=b.name)["history"]))

	def test_history_rows_keep_their_shape_and_times(self):
		w = self.w
		b = self.new_booking(w.event_a.name, days=21, hour=14)
		new = b.start_utc + timedelta(hours=1)
		self.call("host_a", "reschedule_booking", uid=b.name, start=new.strftime("%Y-%m-%dT%H:%M:%SZ"))
		self.call("host_a", "cancel_booking", uid=b.name, reason="Demo reason")
		rows = self.call("host_a", "get_booking", uid=b.name)["history"]
		self.assertEqual([row["action"] for row in rows], ["created", "rescheduled", "cancelled"])
		self.assertEqual({tuple(sorted(row)) for row in rows}, {("action", "at", "by", "from", "note", "to")})
		iso = "%Y-%m-%dT%H:%M:%SZ"
		self.assertEqual(rows[0]["to"], b.start_utc.strftime(iso), "the created row keeps the first start after a move")
		self.assertEqual((rows[1]["from"], rows[1]["to"]), (b.start_utc.strftime(iso), new.strftime(iso)))
		self.assertEqual((rows[2]["from"], rows[2]["note"]), (new.strftime(iso), "Demo reason"))
		self.assertEqual(rows[0]["by"], b.invitee_name)
		self.assertTrue(rows[0]["at"] <= rows[1]["at"] <= rows[2]["at"])

	def test_reschedule_slots_count_the_own_slot_as_free(self):
		w = self.w
		b = self.new_booking(w.event_a.name, days=22, hour=10)
		month = b.start_utc.strftime("%Y-%m")
		res = self.call("host_a", "get_reschedule_slots", uid=b.name, month=month)
		self.assertEqual(res["month"], month)
		self.assertEqual(res["duration_minutes"], 30)
		starts = {s["start"] for s in res["slots"]}
		self.assertIn(b.start_utc.strftime("%Y-%m-%dT%H:%M:%SZ"), starts)
		self.assertEqual(self.status_of("host_b", "get_reschedule_slots", uid=b.name, month=month), 403)
		self.assertEqual(self.status_of("host_a", "get_reschedule_slots", uid=b.name, month="2026-13"), 417)


class TestDashboard(Base):
	def test_shape_and_scope(self):
		w = self.w
		d = self.call("host_a", "get_dashboard")
		for key in ("checklist", "today", "upcoming", "pending", "counts", "event_types", "warnings"):
			self.assertIn(key, d)
		self.assertIn(w.booking_a.name, {r["uid"] for r in d["upcoming"]})
		self.assertNotIn(w.booking_b.name, {r["uid"] for r in d["upcoming"]})
		keys = {c["key"]: c["done"] for c in d["checklist"]}
		self.assertTrue(keys["event_type"] and keys["share"])
		self.assertIn(w.event_a.name, {e["name"] for e in d["event_types"]})
		self.assertNotIn(w.event_b.name, {e["name"] for e in d["event_types"]})
		self.assertTrue(all(e["url"].startswith("/book/") for e in d["event_types"]))
		# an admin without a host profile has no checklist
		self.assertEqual(self.call("admin", "get_dashboard")["checklist"], [])
		self.assertEqual(self.status_of("nobody", "get_dashboard"), 403)

	def test_checklist_has_the_google_calendar_step_third_once_google_is_set_up(self):
		from benchpress_scheduler.integrations import state

		with mock.patch.object(state, "google_client_configured", return_value=False):
			keys = [c["key"] for c in self.call("host_a", "get_dashboard")["checklist"]]
		self.assertEqual(keys, ["profile", "availability", "event_type", "share"])
		with (
			mock.patch.object(state, "google_client_configured", return_value=True),
			mock.patch.object(state, "host_calendar_connection", return_value=None),
		):
			steps = self.call("host_a", "get_dashboard")["checklist"]
		self.assertEqual([c["key"] for c in steps], ["profile", "availability", "calendar", "event_type", "share"])
		self.assertFalse(steps[2]["done"])
		with (
			mock.patch.object(state, "google_client_configured", return_value=True),
			mock.patch.object(state, "host_calendar_connection", return_value={"name": "conn"}),
		):
			self.assertTrue(self.call("host_a", "get_dashboard")["checklist"][2]["done"])

	def test_pending_and_today(self):
		w = self.w
		ev = factory.make_event(host=w.host_a.name, requires_confirmation=1)
		frappe.db.commit()  # nosemgrep
		p = self.new_booking(ev.name, days=23, hour=10, created_by="Invitee")
		self.assertIn(p.name, {r["uid"] for r in self.call("host_a", "get_dashboard")["pending"]})
		# a booking later today shows under today
		t = self.new_booking(w.event_a.name, days=24, hour=10)
		now = datetime.utcnow()
		self.move(t.name, now + timedelta(minutes=30))
		d = self.call("host_a", "get_dashboard")
		if (now + timedelta(minutes=30)).date() == now.date():  # not within half an hour of midnight UTC
			self.assertIn(t.name, {r["uid"] for r in d["today"]})

	def test_counts_are_meetings_held_as_on_reports(self):
		"""The tiles say "meetings held": the same number as the Reports "Meetings held" tile for the same days.
		A no-show is not held, so it is in the Past list but not in the count."""
		from benchpress_scheduler.api import reports

		from zoneinfo import ZoneInfo

		w = self.w
		# A10R2-D1: the tiles count host A's days (Europe/Berlin), so each booking sits at midday of the Berlin date
		# N days ago (as naive UTC), never near a day edge: the test gives the same counts at any hour of the UTC day.
		berlin = ZoneInfo("Europe/Berlin")
		zone_today = datetime.now(berlin).date()
		made = []
		for days_ago in (1, 3, 6, 10, 20, 29, 40):
			b = self.new_booking(w.event_a.name, days=25 + len(made), hour=10)
			noon = datetime.combine(zone_today - timedelta(days=days_ago), datetime.min.time().replace(hour=12), berlin)
			self.move(b.name, noon.astimezone(ZoneInfo("UTC")).replace(tzinfo=None))
			made.append(b.name)
		before = self.call("host_a", "get_dashboard")["counts"]
		frappe.db.set_value(BOOKING, made[0], "no_show", 1)  # 1 day ago, marked as a no-show
		frappe.db.commit()  # nosemgrep
		after = self.call("host_a", "get_dashboard")["counts"]
		self.assertEqual((after["d7"], after["d30"]), (before["d7"] - 1, before["d30"] - 1), "a no-show is not a meeting held")
		zone_today = datetime.now(berlin).date()  # again, in case the Berlin day turned while the test ran
		for key, days in (("d7", 7), ("d30", 30)):
			lo = (zone_today - timedelta(days=days - 1)).isoformat()
			count = after[key]
			self.as_("host_a")
			try:
				rep = reports.get_report(period="custom", date_from=lo, date_to=zone_today.isoformat())
			finally:
				frappe.set_user("Administrator")
			self.assertEqual(count, rep["kpis"]["held"]["value"], key)
		counts = self.call("host_a", "get_dashboard")["counts"]
		self.assertGreaterEqual(counts["d7"], 2)
		self.assertGreater(counts["d30"], counts["d7"])
		# host B sees none of host A's
		self.assertEqual(self.call("host_b", "get_dashboard")["counts"]["d30"], 0)

	def test_warning_email_not_set_up_for_host_and_admin(self):
		from frappe.email.doctype.email_account.email_account import EmailAccount

		accounts = frappe.get_all("Email Account", filters={"enable_outgoing": 1}, pluck="name")
		for n in accounts:
			frappe.db.set_value("Email Account", n, "enable_outgoing", 0)
		frappe.db.commit()  # nosemgrep

		def restore():
			for n in accounts:
				frappe.db.set_value("Email Account", n, "enable_outgoing", 1)
			frappe.local.outgoing_email_account = {}
			frappe.db.commit()  # nosemgrep

		self.addCleanup(restore)
		frappe.local.outgoing_email_account = {}
		conf = frappe._dict({k: v for k, v in frappe.conf.items() if k != "mail_server"})
		with mock.patch.object(frappe, "are_emails_muted", return_value=False), mock.patch.object(frappe, "conf", conf):
			self.assertIn("email_not_set_up", self.call("host_a", "get_dashboard")["warnings"])
			self.assertIn("email_not_set_up", self.call("admin", "get_dashboard")["warnings"])
		# a muted site with no real account still counts as not set up (Frappe invents a dummy one)
		with mock.patch.object(frappe, "are_emails_muted", return_value=True), mock.patch.object(frappe, "conf", conf):
			self.assertIn("email_not_set_up", self.call("host_a", "get_dashboard")["warnings"])
		restore()
		with mock.patch.object(EmailAccount, "find_default_outgoing", return_value=frappe._dict(email_id="demo.outbox@example.com", name="Demo outbox")):
			self.assertEqual(self.call("host_a", "get_dashboard")["warnings"], [])


class TestTeamCounts(Base):
	def test_counts_the_assigned_host_and_gives_the_rule(self):
		w = self.w
		res = self.call("manager", "get_team_counts", name=w.team.name)
		# assignment rules (44-ux §3): the general text, one text per method and the rules line; no fair-share words
		self.assertIn("assignment rules are checked first, highest priority first", res["rule_text"])
		self.assertEqual(set(res["rule_texts"]), {"Round Robin", "Load Balancing"})
		# 53-design-review §2 (DR1-02): the order note says the turn order, so each method's line adds one new fact
		self.assertEqual(
			res["rule_texts"]["Round Robin"],
			"A host who is busy at the time the invitee picks is skipped, and the turn goes to the next free host.",
		)
		self.assertEqual(res["rule_texts"]["Load Balancing"], "Upcoming meetings are counted across all of a host's event types.")
		self.assertTrue(res["rules_text"].startswith("Assignment rules are checked first."))
		for text in (res["rule_text"], res["rules_text"], *res["rule_texts"].values()):
			self.assertNotIn("weight", text)
			self.assertNotIn("random", text)
		by = {r["host"]: r for r in res["rows"]}
		for r in res["rows"]:
			self.assertEqual(set(r), {"host", "display_name", "confirmed"})
		self.assertEqual(set(by), {w.host_m.name, w.host_a.name})
		self.assertEqual(by[w.team_booking_host]["confirmed"], 1)
		self.assertEqual(sum(r["confirmed"] for r in res["rows"]), 1)
		self.assertEqual(self.status_of("host_b", "get_team_counts", name=w.team.name), 403)
		self.assertEqual(self.status_of("host_a", "get_team_counts", name=w.team.name), 200)
