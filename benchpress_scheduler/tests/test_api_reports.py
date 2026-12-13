"""R-APP-10: reports API (KPIs, series, breakdowns, CSV) and no-show marking.

Run: bench --site scheduler.localhost run-tests --app benchpress_scheduler --module benchpress_scheduler.tests.test_api_reports
Fixtures come from tests/factory.py (marker t37) and are committed, then removed in tearDownClass. The
performance test bulk-inserts 50,000 bookings (marker t37.perf) and deletes them with one statement each."""

import csv
import io
import os
import time
from datetime import timedelta
from unittest import mock

import frappe
from frappe.tests import IntegrationTestCase

from benchpress_scheduler.api import reports as api
from benchpress_scheduler.engine import history
from benchpress_scheduler.engine import tz as _tz
from benchpress_scheduler.engine.validation import utcnow
from benchpress_scheduler.tests import factory

PERF_ROWS = 50_000
PERF_BUDGET_S = 0.5  # a development machine (measured: 0.26 s for the slowest of the four calls)
PERF_BUDGET_CI_S = 1.0  # a shared CI runner (the environment variable CI is set)


def insert_booking(event, host, start, *, status="Confirmed", minutes=30, tag="x", no_show=0, **kw):
	"""A booking with a given status and any start (is_demo skips the new-booking status rule)."""
	doc = frappe.get_doc(
		{
			"doctype": "Scheduler Booking",
			"event_type": event,
			"status": status,
			"start_utc": start,
			"end_utc": start + timedelta(minutes=minutes),
			"invitee_name": f"Demo Invitee {tag}",
			"invitee_email": f"{factory.PREFIX}.rep.{tag}@example.com",
			"is_demo": 1,
			"no_show": no_show,
			"hosts": [{"host": host, "role": "Organizer"}],
			**kw,
		}
	)
	doc.insert(ignore_permissions=True)
	return doc


def as_user(email):
	frappe.set_user(email)


class TestApiReports(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		with mock.patch.object(frappe, "enqueue", lambda *a, **k: None):
			cls.w = w = factory.build_world()
		cls.now = utcnow().replace(microsecond=0)
		d = timedelta
		a, b, ev_a, ev_b, rr = w.host_a.name, w.host_b.name, w.event_a.name, w.event_b.name, w.event_rr.name
		# host A, event A, inside "last 30 days": 3 held (one will be marked no-show in a test), 1 cancelled,
		# 1 pending, 1 declined. Every start is a different minute so the lock keys never clash.
		cls.held = [insert_booking(ev_a, a, cls.now - d(days=3 + i, minutes=7 * i), tag=f"a{i}") for i in range(3)]
		cls.cancelled = insert_booking(ev_a, a, cls.now - d(days=8, minutes=3), status="Cancelled", tag="ac", cancel_reason="=evil()")
		cls.pending = insert_booking(ev_a, a, cls.now - d(days=9, minutes=5), status="Pending", tag="ap")
		cls.declined = insert_booking(ev_a, a, cls.now - d(days=10, minutes=9), status="Declined", tag="ad")
		# the 30 days before that
		for i in range(2):
			insert_booking(ev_a, a, cls.now - d(days=40 + i, minutes=2 * i), tag=f"ao{i}")
		# host B (Kolkata), event B: one held booking
		cls.b_held = insert_booking(ev_b, b, cls.now - d(days=2, minutes=11), tag="b0")
		# the team's round-robin event: one booking each for the manager and host A
		cls.team_m = insert_booking(rr, w.host_m.name, cls.now - d(days=4, minutes=13), tag="m0")
		cls.team_a = insert_booking(rr, a, cls.now - d(days=5, minutes=17), tag="m1")
		frappe.db.commit()  # nosemgrep: second connection and user switches must see the rows

	@classmethod
	def tearDownClass(cls):
		frappe.set_user("Administrator")
		_drop_perf()
		factory.cleanup()
		super().tearDownClass()

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.db.rollback()

	def report(self, user, **kw):
		as_user(user)
		kw.setdefault("period", "last_30")
		return api.get_report(**kw)

	# -- permission matrix ---------------------------------------------------------------------------

	def test_guest_and_roleless_are_refused(self):
		for user in ("Guest", self.w.emails["nobody"]):
			as_user(user)
			for fn in (api.get_report, api.get_report_filters, api.export_csv):
				with self.assertRaises(frappe.PermissionError, msg=f"{user} {fn.__name__}"):
					fn()
			with self.assertRaises(frappe.PermissionError):
				api.set_no_show(self.held[0].name)

	def titles(self, rep):
		return {r["event_type"] for r in rep["by_event_type"]}

	def test_admin_and_system_manager_see_everything(self):
		for key in ("admin", "sysmgr"):
			rep = self.report(self.w.emails[key])
			self.assertEqual(rep["scope"], "admin")
			self.assertLessEqual({self.w.event_a.name, self.w.event_b.name, self.w.event_rr.name}, self.titles(rep))
			hosts = {r["host"] for r in rep["by_host"]}
			self.assertLessEqual({self.w.host_a.name, self.w.host_b.name, self.w.host_m.name}, hosts)

	def test_host_sees_only_own_and_cannot_widen_with_filters(self):
		rep = self.report(self.w.emails["host_a"])
		self.assertEqual(rep["scope"], "host")
		self.assertEqual(rep["by_host"], [])
		self.assertEqual(self.titles(rep), {self.w.event_a.name, self.w.event_rr.name})
		# the host filter is ignored for a plain host, and asking for another host's event type returns nothing
		again = self.report(self.w.emails["host_a"], host=self.w.host_b.name)
		self.assertEqual(again["kpis"]["total"], rep["kpis"]["total"])
		other = self.report(self.w.emails["host_a"], event_type=self.w.event_b.name)
		self.assertEqual(other["kpis"]["total"]["value"], 0)

	def test_other_host_sees_only_their_own(self):
		rep = self.report(self.w.emails["host_b"])
		self.assertEqual(self.titles(rep), {self.w.event_b.name})
		self.assertEqual(rep["kpis"]["total"]["value"], 1)

	def test_manager_sees_team_bookings_and_team_hosts_only(self):
		rep = self.report(self.w.emails["manager"])
		self.assertEqual(rep["scope"], "manager")
		# the team's round-robin bookings (one each), not host A's or host B's own event types
		self.assertEqual(self.titles(rep), {self.w.event_rr.name})
		self.assertEqual(rep["kpis"]["total"]["value"], 2)
		self.assertEqual({r["host"] for r in rep["by_host"]}, {self.w.host_a.name, self.w.host_m.name})
		# a host filter works for a manager
		one = self.report(self.w.emails["manager"], host=self.w.host_m.name)
		self.assertEqual(one["kpis"]["total"]["value"], 1)

	def test_filter_options_follow_scope(self):
		as_user(self.w.emails["host_a"])
		f = api.get_report_filters()
		self.assertEqual((f["scope"], f["hosts"]), ("host", []))
		as_user(self.w.emails["manager"])
		f = api.get_report_filters()
		self.assertEqual(f["scope"], "manager")
		self.assertEqual({h["value"] for h in f["hosts"]}, {self.w.host_a.name, self.w.host_m.name})
		as_user(self.w.emails["admin"])
		f = api.get_report_filters()
		self.assertIn(self.w.host_b.name, {h["value"] for h in f["hosts"]})
		self.assertIn(self.w.team.name, {t["value"] for t in f["teams"]})

	# -- counts ----------------------------------------------------------------------------------------

	def test_counts_and_delta_for_one_event_type(self):
		rep = self.report(self.w.emails["admin"], event_type=self.w.event_a.name)
		k = rep["kpis"]
		self.assertEqual(k["total"], {"value": 6, "previous": 2})
		self.assertEqual(k["held"], {"value": 3, "previous": 2})
		self.assertEqual(k["cancelled"]["value"], 1)
		self.assertEqual(k["pending"]["value"], 1)
		self.assertEqual(k["declined"]["value"], 1)
		self.assertEqual(k["no_show"]["value"], 0)
		self.assertAlmostEqual(k["cancel_rate"]["value"], round(1 / 6, 4))
		row = rep["by_event_type"][0]
		self.assertEqual((row["total"], row["held"], row["cancelled"], row["no_show"], row["share"]), (6, 3, 1, 0, 1))
		self.assertEqual(sum(d["count"] for d in rep["series"]), 6)
		self.assertEqual(rep["grain"], "day")
		self.assertEqual(len(rep["series"]), 30)
		# the heatmap counts bookings that are not cancelled, declined or expired
		self.assertEqual(sum(sum(r) for r in rep["heatmap"]), 4)

	def test_team_filter_and_by_host_totals(self):
		rep = self.report(self.w.emails["admin"], team=self.w.team.name)
		self.assertEqual(rep["kpis"]["total"]["value"], 2)
		self.assertEqual({r["host"]: r["total"] for r in rep["by_host"]}, {self.w.host_m.name: 1, self.w.host_a.name: 1})

	def test_week_grain_for_long_periods(self):
		rep = self.report(self.w.emails["admin"], period="last_90", event_type=self.w.event_a.name)
		self.assertEqual(rep["grain"], "week")
		self.assertEqual(sum(d["count"] for d in rep["series"]), 8)
		self.assertTrue(all(_tz.to_date(d["date"]).weekday() == 0 for d in rep["series"]))

	def test_period_presets_and_errors(self):
		as_user(self.w.emails["admin"])
		now = self.now.replace(year=2026, month=3, day=15, hour=12)
		# "This month" is the whole calendar month (days to come included), compared with the whole month before
		p = api.resolve_period("this_month", now=now)
		self.assertEqual((p["first"].isoformat(), p["last"].isoformat(), p["days"]), ("2026-03-01", "2026-03-31", 31))
		self.assertEqual((p["prev_first"].isoformat(), p["prev_last"].isoformat()), ("2026-02-01", "2026-02-28"))
		p = api.resolve_period("this_month", now=now.replace(month=12, day=9))
		self.assertEqual((p["first"].isoformat(), p["last"].isoformat()), ("2026-12-01", "2026-12-31"))
		self.assertEqual((p["prev_first"].isoformat(), p["prev_last"].isoformat()), ("2026-11-01", "2026-11-30"))
		p = api.resolve_period("this_month", now=now.replace(month=2, day=28))
		self.assertEqual((p["last"].isoformat(), p["prev_first"].isoformat(), p["prev_last"].isoformat()), ("2026-02-28", "2026-01-01", "2026-01-31"))
		p = api.resolve_period("last_month", now=now)
		self.assertEqual((p["first"].isoformat(), p["last"].isoformat(), p["days"]), ("2026-02-01", "2026-02-28", 28))
		self.assertEqual(p["prev_last"].isoformat(), "2026-01-31")
		self.assertEqual(api.resolve_period("this_year", now=now)["first"].isoformat(), "2026-01-01")
		for bad in (
			dict(period="nope"),
			dict(period="custom", date_from="2026-01-02", date_to="2026-01-01"),
			dict(period="custom", date_from="2020-01-01", date_to="2026-01-01"),
			dict(period="custom", date_from="x", date_to="2026-01-01"),
		):
			with self.assertRaises(frappe.ValidationError, msg=str(bad)):
				api.get_report(**bad)

	def test_period_boundaries_in_a_non_utc_zone(self):
		# host B works in Asia/Kolkata (UTC+5:30), so the local day D runs from D-1 18:30 UTC to D 18:30 UTC
		day = (self.now - timedelta(days=20)).date()
		at = lambda d, h, m: _tz.to_dt(f"{d.isoformat()} {h:02d}:{m:02d}:00")  # noqa: E731
		prev = day - timedelta(days=1)
		ev, host = self.w.event_b.name, self.w.host_b.name
		inside = [at(prev, 18, 30), at(day, 18, 29)]  # first and last minute of the local day
		outside = [at(prev, 18, 29), at(day, 18, 30)]
		for i, start in enumerate(inside + outside):
			insert_booking(ev, host, start, tag=f"z{i}")
		frappe.db.commit()  # nosemgrep
		rep = self.report(self.w.emails["host_b"], period="custom", date_from=day.isoformat(), date_to=day.isoformat())
		self.assertEqual(rep["period"]["zone"], "Asia/Kolkata")
		self.assertEqual(rep["kpis"]["total"]["value"], 2)
		self.assertEqual([d["count"] for d in rep["series"]], [2])
		# the previous period is the day before: one booking at 18:29 UTC of D-2... plus the 18:29 of D-1 (local D-1)
		self.assertEqual(rep["kpis"]["total"]["previous"], 1)

	# -- CSV -------------------------------------------------------------------------------------------

	def csv_rows(self, user, **kw):
		as_user(user)
		kw.setdefault("period", "last_30")
		api.export_csv(**kw)
		resp = frappe.local.response
		self.assertEqual(resp["type"], "download")
		self.assertTrue(resp["filename"].startswith("bookings-") and resp["filename"].endswith(".csv"))
		text = resp["filecontent"].decode("utf-8-sig")
		return list(csv.reader(io.StringIO(text)))

	def test_csv_columns_content_and_filename(self):
		rows = self.csv_rows(self.w.emails["admin"], event_type=self.w.event_a.name)
		self.assertEqual(tuple(rows[0]), api.CSV_COLUMNS)
		self.assertEqual(len(rows) - 1, 6)
		by = {r[0]: dict(zip(rows[0], r)) for r in rows[1:]}
		held = by[self.held[0].name]
		self.assertEqual(held["Host(s)"], f"Demo {factory.PREFIX}-host-a")
		self.assertEqual(held["Status"], "Confirmed")
		self.assertEqual(held["No-show"], "No")
		self.assertRegex(held["Start (UTC)"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
		# the viewer's zone: the admin's own, else the workspace zone (set on install since 0.2.0), else UTC
		workspace = frappe.db.get_single_value("Scheduler Settings", "default_timezone") or "UTC"
		self.assertTrue(held["Start (viewer zone)"].endswith(("Europe/Berlin", workspace, "UTC")), held["Start (viewer zone)"])
		# a cancel reason that looks like a formula is neutralised
		self.assertEqual(by[self.cancelled.name]["Cancel reason"], "'=evil()")
		self.assertEqual(by[self.cancelled.name]["Status"], "Cancelled")
		self.assertIn("-to-", frappe.local.response["filename"])

	def test_csv_follows_permissions(self):
		rows = self.csv_rows(self.w.emails["host_b"])
		emails = {r[4] for r in rows[1:]}
		self.assertEqual(emails, {f"{factory.PREFIX}.rep.b0@example.com"})
		mgr = self.csv_rows(self.w.emails["manager"])
		self.assertEqual({r[1] for r in mgr[1:]}, {self.w.event_rr.title})
		self.assertEqual(len(mgr) - 1, 2)

	def test_csv_is_capped(self):
		with mock.patch.object(api, "EXPORT_LIMIT", 3):
			rows = self.csv_rows(self.w.emails["admin"], event_type=self.w.event_a.name)
		self.assertEqual(len(rows) - 1, 3)

	# -- no-show ---------------------------------------------------------------------------------------

	def history(self, name):
		return [(h.action, h.actor) for h in history.get_entries(frappe.get_doc("Scheduler Booking", name))]

	def test_mark_and_undo_no_show_with_history(self):
		target = self.held[1]
		as_user(self.w.emails["host_a"])
		before = self.history(target.name)
		out = api.set_no_show(target.name, True)
		self.assertTrue(out["no_show"])
		self.assertEqual(out["no_show_by"], self.w.emails["host_a"])
		self.assertTrue(out["no_show_at"])
		self.assertEqual(self.history(target.name), before + [("no_show_marked", self.w.emails["host_a"])])
		self.assertEqual(frappe.db.get_value("Scheduler Booking", target.name, "status"), "Confirmed")
		# marking twice changes nothing
		api.set_no_show(target.name, True)
		self.assertEqual(self.history(target.name), before + [("no_show_marked", self.w.emails["host_a"])])
		# the report moves it from held to no-show
		rep = self.report(self.w.emails["admin"], event_type=self.w.event_a.name)
		self.assertEqual((rep["kpis"]["held"]["value"], rep["kpis"]["no_show"]["value"]), (2, 1))
		self.assertAlmostEqual(rep["kpis"]["no_show_rate"]["value"], round(1 / 3, 4))
		# list rows carry the flag
		from benchpress_scheduler.api import host as host_api

		as_user(self.w.emails["host_a"])
		rows = host_api.list_bookings("past", event_type=self.w.event_a.name)["rows"]
		self.assertEqual({r["uid"]: r["no_show"] for r in rows}[target.name], True)
		# undo
		out = api.set_no_show(target.name, False)
		self.assertFalse(out["no_show"])
		self.assertEqual(self.history(target.name), before + [("no_show_marked", self.w.emails["host_a"]), ("no_show_cleared", self.w.emails["host_a"])])
		doc = frappe.get_doc("Scheduler Booking", target.name)
		self.assertFalse(doc.no_show_marked_by or doc.no_show_at_utc)

	def test_only_past_confirmed_bookings_can_be_marked(self):
		as_user(self.w.emails["host_a"])
		with self.assertRaises(frappe.ValidationError):  # the factory booking is 9 days ahead
			api.set_no_show(self.w.booking_a.name, True)
		with self.assertRaises(frappe.ValidationError):
			api.set_no_show(self.pending.name, True)
		with self.assertRaises(frappe.ValidationError):
			api.set_no_show(self.cancelled.name, True)
		self.assertFalse(frappe.db.get_value("Scheduler Booking", self.w.booking_a.name, "no_show"))

	def test_no_show_permissions(self):
		other = self.held[2]
		as_user(self.w.emails["host_b"])
		with self.assertRaises(frappe.PermissionError):
			api.set_no_show(other.name, True)
		# an admin may, and so may the manager for a team booking, but not for a plain host booking
		as_user(self.w.emails["manager"])
		self.assertTrue(api.set_no_show(self.team_a.name, True)["no_show"])
		with self.assertRaises(frappe.PermissionError):
			api.set_no_show(other.name, True)
		as_user(self.w.emails["admin"])
		self.assertTrue(api.set_no_show(other.name, True)["no_show"])
		self.assertFalse(api.set_no_show(other.name, False)["no_show"])
		api.set_no_show(self.team_a.name, False)

	# -- performance -----------------------------------------------------------------------------------

	def test_fifty_thousand_bookings_stay_fast(self):
		"""Reports at 50,000 bookings in the period, checked three ways, so that a slow shared machine cannot fail it
		and a real regression cannot pass:

		1. the number of queries is the same as with a handful of bookings (no per-booking loop);
		2. the query plan of the per-host table starts from the bookings of the period, not from every host row;
		3. the time of an uncached call, best of three, under a budget: 0.5 s on a development machine and 1 s when
		   CI is set. GitHub's shared runners are slower and vary from run to run (the old single 300 ms limit
		   failed there at 0.303 s with nothing changed); 1 s is the line the performance audit drew for "slow".

		The 60 second result cache (P-09) is cleared before every timed call: this measures the computation."""
		small = {}
		for who in ("admin", "host_a", "manager"):
			as_user(self.w.emails[who])
			small[who] = _queries(lambda: api.get_report(period="last_30"))[0]
		_bulk_insert(self.w.event_a.name, [self.w.host_a.name, self.w.host_b.name, self.w.host_m.name], self.now)
		try:
			for who, kw in (("admin", {}), ("host_a", {}), ("manager", {"period": "last_90"}), ("admin", {"period": "this_year"})):
				user = self.w.emails[who]
				as_user(user)
				args = {"period": "last_30"} | kw
				api.get_report(**args)  # warm the caches (host lookup, zone)
				took = None
				for _ in range(3):  # best of three: one slow sample on a shared machine is noise, a slow query is slow every time
					api.report_cache.clear()
					t0 = time.perf_counter()
					rep = api.get_report(**args)
					took = min(took or 1e9, time.perf_counter() - t0)
				print(f"get_report {user}: {took * 1000:.0f} ms, total {rep['kpis']['total']['value']}")
				self.assertLess(took, _perf_budget(), user)
				# 1. no per-booking loop
				n, log = _queries(lambda: api.get_report(**args))
				self.assertLessEqual(n, small[who] + 2, f"{who}: {n} queries at 50,000 bookings, {small[who]} with a few")
				# 2. the plans
				for sql, values in log:
					if "tabScheduler Booking" not in sql or not sql.lstrip().lower().startswith("select"):
						continue
					plan = frappe.db.sql("explain " + sql, values, as_dict=True)
					if "straight_join" in sql:
						self.assertEqual(plan[0].table, "tabScheduler Booking", f"{who}: per-host table must start from the bookings")
			as_user(self.w.emails["admin"])
			rep = api.get_report(period="last_90", event_type=self.w.event_a.name)
			self.assertGreaterEqual(rep["kpis"]["total"]["value"], PERF_ROWS)
		finally:
			frappe.set_user("Administrator")
			_drop_perf()


def _perf_budget() -> float:
	return PERF_BUDGET_CI_S if os.environ.get("CI") else PERF_BUDGET_S


def _queries(fn) -> tuple[int, list]:
	"""Run `fn` with the report cache cleared; return how many SQL statements it ran and their (sql, values)."""
	api.report_cache.clear()
	log = []
	real = frappe.db.sql

	def counted(query, values=(), *a, **kw):
		log.append((str(query), values))
		return real(query, values, *a, **kw)

	with mock.patch.object(frappe.db, "sql", counted):
		fn()
	return len(log), log


PERF_TAG = f"{factory.PREFIX}.perf"


def _bulk_insert(event, real_hosts, now):
	"""PERF_ROWS bookings over the last 28 days, spread over ten hosts (the given ones plus seven that have no record,
	which the report does not mind), through bulk_insert (no controller). A host owns 5,000 of them."""
	hosts = list(real_hosts) + [f"{PERF_TAG}-host-{n}" for n in range(7)]
	_drop_perf()
	stamp = now.strftime("%Y-%m-%d %H:%M:%S")
	cols = [
		"name", "creation", "modified", "modified_by", "owner", "docstatus", "idx", "booking_uid", "event_type", "kind",
		"status", "start_utc", "end_utc", "invitee_name", "invitee_email", "created_at_utc", "no_show", "is_demo",
	]
	hcols = ["name", "creation", "modified", "modified_by", "owner", "docstatus", "idx", "parent", "parentfield", "parenttype", "host", "role"]
	rows, hrows = [], []
	base = now - timedelta(days=28)
	for i in range(PERF_ROWS):
		uid = f"bk_perf{i:07d}"
		start = base + timedelta(minutes=(i * 13) % (28 * 24 * 60))
		end = start + timedelta(minutes=30)
		status = ("Confirmed", "Confirmed", "Confirmed", "Cancelled", "Pending", "Completed")[i % 6]
		rows.append(
			(uid, stamp, stamp, "Administrator", "Administrator", 0, 0, uid, event, "One-on-one", status,
			 start.strftime("%Y-%m-%d %H:%M:%S"), end.strftime("%Y-%m-%d %H:%M:%S"), f"Perf {i}", f"{PERF_TAG}{i}@example.com",
			 stamp, 1 if i % 17 == 0 else 0, 1)
		)
		hrows.append((f"perfh{i:07d}", stamp, stamp, "Administrator", "Administrator", 0, 1, uid, "hosts", "Scheduler Booking", hosts[i % len(hosts)], "Organizer"))
	frappe.db.bulk_insert("Scheduler Booking", cols, rows, chunk_size=5000)
	frappe.db.bulk_insert("Scheduler Booking Host", hcols, hrows, chunk_size=5000)
	api.report_cache.clear()  # rows written without the document events
	frappe.db.commit()  # nosemgrep


def _drop_perf():
	frappe.db.delete("Scheduler Booking Host", {"parent": ("like", "bk_perf%")})
	frappe.db.delete("Scheduler Booking", {"invitee_email": ("like", f"{PERF_TAG}%")})
	api.report_cache.clear()
	frappe.db.commit()  # nosemgrep
