"""The booking reads at scale (api/booking_reads.py, docs/qa/scale-perf-design.md).

The lists, counts and reports read `permissions.booking_reach` as branches that never overlap, not through
`frappe.get_list` with the permission hook's OR condition. These tests pin the two renderings of the one rule
together (per persona, tab and host filter, and with User Permissions), and check the capped counts, the paging
bound, the deadlines, the long-report guard, the booking invariants the reads rely on and the batched lookups.

Run: bench --site scheduler.localhost run-tests --module benchpress_scheduler.tests.test_scale_reads
Uses the t37 factory world; committed, removed in tearDownClass."""

import time
from datetime import timedelta
from unittest import mock

import frappe
from frappe.query_builder import CustomFunction
from frappe.query_builder.functions import Count
from frappe.tests import IntegrationTestCase

from benchpress_scheduler.api import admin as admin_api
from benchpress_scheduler.api import booking_reads as reads
from benchpress_scheduler.api import host as api
from benchpress_scheduler.api import report_cache, reports
from benchpress_scheduler.engine import availability
from benchpress_scheduler.engine import booking as engine
from benchpress_scheduler.engine import slots
from benchpress_scheduler.engine.validation import utcnow
from benchpress_scheduler.integrations import state
from benchpress_scheduler.patches import booking_host_once
from benchpress_scheduler.permissions import booking_reach
from benchpress_scheduler.tests import factory
from benchpress_scheduler.tests.test_int_jobs import give_google_token

BOOKING = "Scheduler Booking"
HOST_ROW = "Scheduler Booking Host"
PERSONAS = ("admin", "host_a", "host_b", "manager")
TAB_FILTERS = {
	"upcoming": lambda now: [["status", "=", "Confirmed"], ["end_utc", ">", now]],
	"pending": lambda now: [["status", "=", "Pending"]],
	"past": lambda now: [["status", "in", list(api.PAST_STATUSES)], ["end_utc", "<=", now]],
	"cancelled": lambda now: [["status", "in", list(api.CLOSED_STATUSES)]],
}
Sleep = CustomFunction("SLEEP", ["seconds"])


class TestScaleReads(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls._enqueue = mock.patch.object(frappe, "enqueue", lambda *args, **kwargs: None)
		cls._enqueue.start()
		cls.world = world = factory.build_world()
		made = []
		plan = (
			(world.event_a, 14, 9),
			(world.event_a, 15, 9),
			(world.event_b, 14, 11),
			(world.event_collective, 16, 15),
			(world.event_rr, 17, 13),
			(world.event_b, 18, 9),
		)
		for number, (event, days, hour) in enumerate(plan):
			made.append(factory.book(event.name, factory.future_slot(days, hour), 200 + number).booking)
		engine.cancel(made[1].name, "test")
		# two in the past: the document keeps its host rows' start equal to its own, so set both
		for booking, days in ((made[2], -3), (made[3], -5)):
			start = factory.future_slot(days, 10)
			frappe.db.set_value(BOOKING, booking.name, {"start_utc": start, "end_utc": start + timedelta(minutes=30)})
			frappe.db.set_value(HOST_ROW, {"parent": booking.name}, "booking_start_utc", start)
		frappe.db.commit()  # nosemgrep
		cls.made = made

	@classmethod
	def tearDownClass(cls):
		cls._enqueue.stop()
		frappe.set_user("Administrator")
		factory.cleanup()
		frappe.db.commit()  # nosemgrep
		super().tearDownClass()

	def tearDown(self):
		frappe.db.rollback()
		frappe.set_user("Administrator")

	def as_(self, persona):
		frappe.set_user(self.world.emails[persona])
		frappe.local.response = frappe._dict(docs=[])

	def hook_names(self, persona, tab, host=None) -> set:
		"""What Frappe's own machinery (booking_query and User Permissions in get_list) gives this persona."""
		self.as_(persona)
		filters = [[BOOKING, *condition] for condition in TAB_FILTERS[tab](utcnow())]
		if host:
			filters.append([HOST_ROW, "host", "=", host])
		return set(frappe.get_list(BOOKING, filters=filters, pluck="name", limit=0))

	def listed(self, persona, tab, **kwargs) -> dict:
		self.as_(persona)
		return api.list_bookings(tab, page_size=100, **kwargs)

	# -- the reach: the same rule as the permission hook ---------------------------------------------------------

	def test_every_tab_lists_exactly_what_the_permission_hook_allows(self):
		for persona in PERSONAS:
			for tab in api.TABS:
				with self.subTest(persona=persona, tab=tab):
					wanted = self.hook_names(persona, tab)
					got = self.listed(persona, tab)
					self.assertEqual({row["uid"] for row in got["rows"]}, wanted)
					self.assertEqual((got["total"], got["total_capped"]), (len(wanted), False))

	def test_the_host_filter_narrows_within_the_reach(self):
		world = self.world
		for persona in ("admin", "manager", "host_a"):
			for host in (world.host_a.name, world.host_m.name, world.host_b.name):
				with self.subTest(persona=persona, host=host):
					wanted = self.hook_names(persona, "upcoming", host) | self.hook_names(persona, "past", host)
					got = {row["uid"] for tab in ("upcoming", "past") for row in self.listed(persona, tab, host=host)["rows"]}
					self.assertEqual(got, wanted)

	def test_the_branches_never_overlap(self):
		self.as_("manager")
		reach = booking_reach()
		self.assertTrue(reach["events"])
		filters = reads.Filters(statuses=reports.STATUSES)
		names = reads.page_names(reach, None, filters, newest_first=False, offset=0, length=1000)
		self.assertEqual(len(names), len(set(names)), "a booking listed twice")
		seen: set = set()
		for branch in reads.branches(reach):
			alone = {name for _start, name in reads.ordered(branch, filters, filters.statuses, False, 1000)}
			self.assertFalse(seen & alone, branch)
			seen |= alone
		self.assertEqual(seen, set(names))
		self.assertEqual(reads.count(reach, None, filters, cap=None)[0], len(names))
		self.assertIn(self.world.booking_team.name, names)

	def test_user_permissions_narrow_the_lists_and_reports_as_get_list_does(self):
		world = self.world
		user = world.emails["host_a"]
		grant = frappe.get_doc(
			{"doctype": "User Permission", "user": user, "allow": "Scheduler Event Type", "for_value": world.event_a.name}
		).insert(ignore_permissions=True)
		try:
			for tab in ("upcoming", "cancelled"):
				wanted = self.hook_names("host_a", tab)
				self.assertTrue(wanted, tab)
				self.assertEqual({frappe.db.get_value(BOOKING, name, "event_type") for name in wanted}, {world.event_a.name})
				self.assertEqual({row["uid"] for row in self.listed("host_a", tab)["rows"]}, wanted)
			self.as_("host_a")
			report_cache.clear()
			now = utcnow()
			report = reports.get_report(
				period="custom", date_from=now.date().isoformat(), date_to=(now + timedelta(days=60)).date().isoformat()
			)
			self.assertEqual({row["event_type"] for row in report["by_event_type"]}, {world.event_a.name})
		finally:
			frappe.set_user("Administrator")
			frappe.delete_doc("User Permission", grant.name, ignore_permissions=True, force=True)
			report_cache.clear()

	# -- lists: order, paging, capped counts, deadlines ----------------------------------------------------------

	def test_pages_tile_the_list_in_start_order(self):
		whole = [row["uid"] for row in self.listed("admin", "upcoming")["rows"]]
		self.assertGreaterEqual(len(whole), 4)
		paged = []
		for page in range(1, len(whole) + 1):
			self.as_("admin")
			paged += [row["uid"] for row in api.list_bookings("upcoming", page=page, page_size=1)["rows"]]
		self.assertEqual(paged, whole)
		starts = [frappe.db.get_value(BOOKING, name, "start_utc") for name in whole]
		self.assertEqual(starts, sorted(starts))
		past = [row["start"] for row in self.listed("admin", "past")["rows"]]
		self.assertEqual(past, sorted(past, reverse=True))

	def test_the_count_is_capped_and_pages_stop_at_the_cap(self):
		self.as_("admin")
		self.assertGreater(api.list_bookings("upcoming", page_size=1)["total"], 2)
		with mock.patch.object(reads, "COUNT_CAP", 2), mock.patch.object(reads, "MAX_OFFSET", 2):
			self.as_("admin")
			listed = api.list_bookings("upcoming", page_size=1)
			self.assertEqual((listed["total"], listed["total_capped"]), (2, True))
			self.as_("admin")
			self.assertEqual(len(api.list_bookings("upcoming", page=2, page_size=1)["rows"]), 1)
			self.as_("admin")
			with self.assertRaises(frappe.ValidationError):
				api.list_bookings("upcoming", page=3, page_size=1)

	def test_a_search_that_runs_too_long_says_so(self):
		self.as_("admin")
		self.assertTrue(api.list_bookings("upcoming", search="Demo Invitee")["rows"])
		with mock.patch.object(reads, "within_time", return_value=None):
			self.as_("admin")
			with self.assertRaises(frappe.ValidationError):
				api.list_bookings("upcoming", search="Demo Invitee")

	def test_a_count_cut_off_by_its_deadline_still_answers(self):
		real = reads.within_time

		def no_count(seconds, function, *args, **kwargs):
			return None if function is reads.count else real(seconds, function, *args, **kwargs)

		self.as_("admin")
		with mock.patch.object(reads, "within_time", side_effect=no_count):
			listed = api.list_bookings("upcoming", search="Demo Invitee", page_size=1)
		self.assertTrue(listed["total_capped"])
		self.assertEqual(listed["total"], 2)  # this page, and a next page offered

	def test_the_deadline_covers_every_statement_together(self):
		"""Three statements of 0.6 s under a 1 s deadline: the second gets the 0.4 s left, the third none, and the whole
		call ends near 1 s, not 1.8 s. A statement the deadline cuts is told from a real error."""

		def three_sleeps():
			for _ in range(3):
				reads.run(lambda hints: frappe.qb.select(Sleep(0.6)))
			return "finished"

		started = time.monotonic()
		self.assertIsNone(reads.within_time(1.0, three_sleeps))
		self.assertLess(time.monotonic() - started, 1.4)
		self.assertEqual(reads.within_time(1.0, lambda: "fast"), "fast")
		self.assertIsNone(frappe.local.flags.get("booking_read_deadline"))
		with self.assertRaises(Exception):
			reads.within_time(1.0, lambda: frappe.db.sql("select * from `tabNo Such Table`"))
		doc_field = frappe.qb.DocType("DocField")
		first, second, third = doc_field.as_("first"), doc_field.as_("second"), doc_field.as_("third")
		cross = frappe.qb.from_(first).from_(second).from_(third).select(Count("*"))
		self.assertIsNone(reads.within_time(0.3, reads.run, lambda hints: cross))

	def test_a_hint_naming_a_dropped_index_falls_back(self):
		booking = frappe.qb.DocType(BOOKING)

		def build(hints):
			query = frappe.qb.from_(booking)
			return (query.force_index("no_such_index") if hints else query).select(Count("*"))

		with mock.patch.object(reads, "forget_indexes", wraps=reads.forget_indexes) as forgot:
			self.assertGreater(reads.run(build)[0][0], 0)
		self.assertTrue(forgot.called)
		with mock.patch.object(frappe.db, "db_type", "postgres"):
			self.assertFalse(reads.index_exists(BOOKING, reads.STATUS_INDEX))

	# -- what the reads rely on: a host once per booking, a bounded length -------------------------------------

	def raw_booking(self, start, end, hosts=None):
		world = self.world
		hosts = hosts or [{"host": world.host_b.name, "role": "Organizer"}]
		return frappe.get_doc(
			{
				"doctype": BOOKING,
				"event_type": world.event_b.name,
				"status": "Confirmed",
				"start_utc": start,
				"end_utc": end,
				"invitee_name": "Demo Invitee",
				"invitee_email": "t37.edge@example.com",
				"hosts": hosts,
				"history": [{"at_utc": start, "actor": "invitee", "action": "created", "to_start_utc": start}],
			}
		).insert(ignore_permissions=True)

	def test_a_host_is_on_a_booking_once(self):
		start = factory.future_slot(40, 10)
		twice = [{"host": self.world.host_b.name, "role": "Organizer"}, {"host": self.world.host_b.name, "role": "Fixed"}]
		with self.assertRaises(frappe.ValidationError):
			self.raw_booking(start, start + timedelta(minutes=30), hosts=twice)
		frappe.db.rollback()
		# rows written before the rule: the patch keeps the first
		booking = self.raw_booking(start, start + timedelta(minutes=30))
		frappe.get_doc(
			{
				"doctype": HOST_ROW,
				"parent": booking.name,
				"parenttype": BOOKING,
				"parentfield": "hosts",
				"idx": 2,
				"host": self.world.host_b.name,
				"role": "Fixed",
				"booking_start_utc": start,
			}
		).db_insert()
		self.assertEqual(frappe.db.count(HOST_ROW, {"parent": booking.name}), 2)
		booking_host_once.execute()
		self.assertEqual(frappe.get_all(HOST_ROW, filters={"parent": booking.name}, pluck="idx"), [1])

	def test_a_booking_is_never_longer_than_the_span_the_reads_assume(self):
		span = slots.MAX_BOOKING_SPAN
		edge = factory.future_slot(50, 10)
		with self.assertRaises(frappe.ValidationError):
			self.raw_booking(edge - span - timedelta(minutes=30), edge)
		frappe.db.rollback()
		longest = self.raw_booking(edge - span + timedelta(seconds=1), edge + timedelta(seconds=1))
		ended_at_edge = self.raw_booking(edge - span, edge)  # as long as allowed, starts on the bound, ends on the edge
		filters = reads.Filters(statuses=("Confirmed",), ended_after=edge, event_type=self.world.event_b.name)
		names = set(reads.page_names(None, None, filters, newest_first=False, offset=0, length=1000))
		wanted = set(
			frappe.get_all(
				BOOKING, filters={"event_type": self.world.event_b.name, "status": "Confirmed", "end_utc": (">", edge)}, pluck="name"
			)
		)
		self.assertIn(longest.name, names)
		self.assertNotIn(ended_at_edge.name, names)
		self.assertEqual(names, wanted)

	# -- reports -------------------------------------------------------------------------------------------------

	def test_reports_read_every_status_there_is(self):
		options = frappe.get_meta(BOOKING).get_field("status").options.split("\n")
		self.assertEqual(sorted(reports.STATUSES), sorted(option for option in options if option))

	def test_report_totals_equal_the_permission_hook_for_every_reach(self):
		now = utcnow()
		for persona in PERSONAS:
			with self.subTest(persona=persona):
				self.as_(persona)
				wanted = set(
					frappe.get_list(
						BOOKING,
						filters=[[BOOKING, "start_utc", ">=", now - timedelta(days=40)], [BOOKING, "start_utc", "<", now + timedelta(days=60)]],
						pluck="name",
						limit=0,
					)
				)
				report_cache.clear()
				self.as_(persona)
				report = reports.get_report(
					period="custom", date_from=(now - timedelta(days=39)).date().isoformat(), date_to=(now + timedelta(days=58)).date().isoformat()
				)
				self.assertEqual(report["kpis"]["total"]["value"], len(wanted))
				self.assertEqual(sum(row["total"] for row in report["by_event_type"]), len(wanted))
				self.assertEqual(sum(day["count"] for day in report["series"]), len(wanted))

	def test_a_report_works_out_the_reach_once(self):
		report_cache.clear()
		self.as_("manager")
		with mock.patch.object(reports, "booking_reach", wraps=reports.booking_reach) as reached:
			reports.get_report(period="last_90", team=self.world.team.name)
		self.assertEqual(reached.call_count, 1)

	def test_a_long_report_is_shared_by_the_same_reach_and_guarded(self):
		year = {"period": "custom", "date_from": "2026-01-01", "date_to": "2026-12-31"}
		report_cache.clear()
		self.as_("admin")
		with mock.patch.object(frappe.cache, "set_value", wraps=frappe.cache.set_value) as stored:
			first = reports.get_report(**year)
		kept = [call for call in stored.call_args_list if ":long:" in str(call.args[0])]
		self.assertEqual([call.kwargs.get("expires_in_sec") for call in kept], [reports.LONG_TTL_SECONDS])
		frappe.set_user("Administrator")  # another unrestricted user: the same reach, the same result
		with mock.patch.object(reports, "build_report", side_effect=AssertionError("computed again")):
			self.assertEqual(reports.get_report(**year), first)
		self.assertGreater(report_cache.HEAVY_HOLD_SECONDS, reports.LONG_REPORT_SECONDS)
		self.assertLessEqual(report_cache.HEAVY_WAIT_SECONDS, 5)
		# while another request holds the lock, a waiting one is told to try again (429)
		report_cache.clear()
		lock = frappe.cache.lock(frappe.cache.make_key(report_cache.HEAVY_LOCK), timeout=30)
		self.assertTrue(lock.acquire(blocking=False))
		try:
			with mock.patch.object(report_cache, "HEAVY_WAIT_SECONDS", 0.2):
				self.as_("admin")
				with self.assertRaises(frappe.TooManyRequestsError):
					reports.get_report(**year)
		finally:
			lock.release()
		# a report that runs past its deadline is a 417 with a message, not a 500
		with mock.patch.object(reads, "within_time", return_value=None):
			self.as_("admin")
			with self.assertRaises(frappe.ValidationError):
				reports.get_report(**year)
		self.as_("admin")
		self.assertEqual(reports.get_report(**year)["kpis"], first["kpis"])

	# -- upcoming counts, both read paths ------------------------------------------------------------------------

	def test_upcoming_counts_agree_on_both_paths(self):
		world = self.world
		events = [world.event_a.name, world.event_b.name, world.event_rr.name, world.event_collective.name]
		hosts = [world.host_a.name, world.host_b.name, world.host_m.name]
		short_events, short_hosts = api.upcoming_by_event(events), admin_api.upcoming_by_host(hosts)
		with mock.patch.object(reads, "SHORT_LIST", 0):
			self.assertEqual(api.upcoming_by_event(events), short_events)
			self.assertEqual(admin_api.upcoming_by_host(hosts), short_hosts)
		self.assertEqual(short_events.get(world.event_a.name), 2)  # the world's booking and one more; not the cancelled one
		now = utcnow()
		for host in hosts:
			parents = frappe.get_all(HOST_ROW, filters={"host": host, "parenttype": BOOKING}, pluck="parent")
			wanted = frappe.db.count(
				BOOKING, {"name": ("in", parents or [""]), "status": ("in", ["Pending", "Confirmed"]), "end_utc": (">", now)}
			)
			self.assertEqual(short_hosts.get(host, 0), wanted, host)

	# -- batched lookups -----------------------------------------------------------------------------------------

	def test_schedules_load_in_one_go_and_match_the_documents(self):
		world = self.world
		names = [world.schedule_a.name, world.schedule_b.name, "no-such-schedule"]
		loaded = slots.load_schedules(names)
		self.assertIsNone(loaded["no-such-schedule"])
		for name in names[:2]:
			self.assertEqual(loaded[name], availability.schedule_data(frappe.get_doc("Scheduler Schedule", name)))
		with CountSql() as log:
			slots.load_schedules(names)
		self.assertLessEqual(len(log), 3)

	def test_calendar_connections_load_in_one_go_and_choose_as_one_by_one(self):
		"""Host A: Google with a refresh token. Host B: Google without one, Zoho with one, so Zoho. The manager: none."""
		world = self.world

		def connection(user, provider, refresh_token=None):
			doc = frappe.get_doc(
				{"doctype": "Scheduler Connection", "provider": provider, "scope": "Host", "user": user, "status": "Active"}
			)
			if refresh_token and provider == "Google":
				give_google_token(user)
				self.addCleanup(frappe.db.delete, "Token Cache", {"user": user})
			elif refresh_token:
				doc.refresh_token = refresh_token
			doc.flags.ignore_permissions = True
			return doc.insert().name

		google_a = connection(world.emails["host_a"], "Google", "FAKE-REFRESH-A")
		connection(world.emails["host_b"], "Google")
		zoho_b = connection(world.emails["host_b"], "Zoho", "FAKE-REFRESH-B")
		hosts = [world.host_a.name, world.host_b.name, world.host_m.name]
		with CountSql() as log:
			batched = state.host_calendar_connections(hosts)
		self.assertLessEqual(len(log), 3)
		self.assertEqual({host: row["name"] for host, row in batched.items()}, {world.host_a.name: google_a, world.host_b.name: zoho_b})
		one_by_one = {host: row for host in hosts if (row := state.host_calendar_connection(host))}
		self.assertEqual(batched, one_by_one)


class CountSql:
	"""Every statement through frappe.db.sql while active."""

	def __enter__(self):
		self.log, self._real = [], frappe.db.sql

		def counted(query, *args, **kwargs):
			self.log.append(str(query))
			return self._real(query, *args, **kwargs)

		self._patch = mock.patch.object(frappe.db, "sql", counted)
		self._patch.start()
		return self.log

	def __exit__(self, *exc):
		self._patch.stop()
