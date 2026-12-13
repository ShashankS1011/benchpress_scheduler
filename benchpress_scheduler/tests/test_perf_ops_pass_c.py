"""Pass C: performance (P-01 to P-09), install and operations (I-03 to I-06, host_name).

Run: bench --site scheduler.localhost run-tests --app benchpress_scheduler --module benchpress_scheduler.tests.test_perf_ops_pass_c
Uses the t37 factory world; committed, removed in tearDownClass."""

import io
import os
from contextlib import redirect_stdout
from datetime import datetime, timedelta
from unittest import mock

import frappe
from frappe.tests import IntegrationTestCase

from benchpress_scheduler.api import report_cache, reports
from benchpress_scheduler.engine import booking as engine
from benchpress_scheduler.engine import history
from benchpress_scheduler.engine import slots, validation
from benchpress_scheduler.jobs import health
from benchpress_scheduler.setup import install
from benchpress_scheduler.tests import factory

BOOKING = "Scheduler Booking"
HOST_ROW = "Scheduler Booking Host"


def utcnow():
	return datetime.utcnow().replace(microsecond=0)


def count_sql(fn):
	"""(result, [sql text]) of `fn`, counting every statement that goes through frappe.db.sql."""
	log = []
	real = frappe.db.sql

	def counted(query, *a, **kw):
		log.append(" ".join(str(query).split()))
		return real(query, *a, **kw)

	with mock.patch.object(frappe.db, "sql", counted):
		out = fn()
	return out, log


def site_conf(drop=(), **extra):
	"""The site config without `drop` and with `extra`. Built here so that no test keeps the config (which holds the
	database password) in a local variable: the test runner prints the locals of a failing test."""
	return frappe._dict({k: v for k, v in frappe.local.conf.items() if k not in drop}, **extra)


def index_columns(doctype: str) -> dict[str, list[str]]:
	rows = frappe.db.sql(f"show index from `tab{doctype}`", as_dict=True)
	out: dict[str, list[str]] = {}
	for r in sorted(rows, key=lambda r: (r.Key_name, r.Seq_in_index)):
		out.setdefault(r.Key_name, []).append(r.Column_name)
	return out


class TestPassC(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls._patch = mock.patch.object(frappe, "enqueue", lambda *a, **k: None)
		cls._patch.start()
		cls.w = factory.build_world()
		cls.ev_pending = factory.make_event(host=cls.w.host_a.name, requires_confirmation=1)
		cls.ev_cap = factory.make_event(host=cls.w.host_b.name, per_email_active_cap=1)
		frappe.db.commit()  # nosemgrep
		cls.i = 300

	@classmethod
	def tearDownClass(cls):
		cls._patch.stop()
		frappe.set_user("Administrator")
		factory.cleanup()
		report_cache.clear()
		super().tearDownClass()

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.db.rollback()

	def book(self, event, hour=10, **kw):
		"""A booking on a day nobody else uses."""
		TestPassC.i += 1
		res = factory.book(event.name, factory.future_slot(TestPassC.i - 280, hour), TestPassC.i, **kw)
		frappe.db.commit()  # nosemgrep
		return res.booking

	# -- P-01, P-02: indexes ---------------------------------------------------------------------------
	def test_every_composite_index_exists_and_the_patch_can_run_twice(self):
		from benchpress_scheduler.patches import booking_indexes

		def have():
			return {dt: index_columns(dt) for dt in {d for d, _f in install.COMPOSITE_INDEXES}}

		before = have()
		for doctype, fields in install.COMPOSITE_INDEXES:
			self.assertIn(fields, list(before[doctype].values()), f"{doctype} {fields}")
		for wanted in (
			["status", "end_utc"],
			["status", "start_utc", "end_utc", "no_show", "event_type"],
			["status", "expires_at_utc"],
			["event_type", "invitee_email"],
		):
			self.assertIn((BOOKING, wanted), install.COMPOSITE_INDEXES)
		from benchpress_scheduler.patches import scale_read_indexes

		booking_indexes.execute()
		booking_indexes.execute()
		scale_read_indexes.execute()
		scale_read_indexes.execute()
		install.ensure_indexes()
		self.assertEqual(have(), before)  # nothing added twice, nothing dropped
		# P5/P6: the wide status index replaced (status, start_utc); the single status and start_utc ones are gone
		names = {r.Key_name for r in frappe.db.sql(f"show index from `tab{BOOKING}`", as_dict=True)}
		self.assertIn("status_start_utc_end_utc_no_show_event_type_index", names)
		self.assertFalse(names & {"status_start_utc_index", "status", "start_utc"}, names)

	def test_the_patch_is_listed_after_the_model_sync(self):
		"""I-06: patches.txt has both sections, lists every patch file once, and the patch that needs the new column
		runs after the DocTypes are synced."""
		from frappe.modules.patch_handler import PatchType, get_patches_from_app

		pre = get_patches_from_app("benchpress_scheduler", patch_type=PatchType.pre_model_sync)
		post = get_patches_from_app("benchpress_scheduler", patch_type=PatchType.post_model_sync)
		self.assertIn("benchpress_scheduler.patches.booking_indexes", post)
		self.assertIn("benchpress_scheduler.patches.canonical_time_zones", pre)
		folder = frappe.get_app_path("benchpress_scheduler", "patches")
		files = {f"benchpress_scheduler.patches.{f[:-3]}" for f in os.listdir(folder) if f.endswith(".py") and f != "__init__.py"}
		self.assertEqual(sorted(pre + post), sorted(files))
		text = open(frappe.get_app_path("benchpress_scheduler", "patches.txt")).read()
		self.assertIn("[pre_model_sync]", text)
		self.assertIn("[post_model_sync]", text)

	def test_the_scans_can_use_the_new_indexes(self):
		now = utcnow()
		for label, sql, args, index in (
			("upcoming count", "select count(*) from `tabScheduler Booking` where status = 'Confirmed' and end_utc > %s", (now,), "status_end_utc_index"),
			("completion scan", "select name from `tabScheduler Booking` where status = 'Confirmed' and end_utc <= %s order by end_utc limit 200", (now,), "status_end_utc_index"),
			("expiry scan", "select name from `tabScheduler Booking` where status = 'Pending' and expires_at_utc <= %s order by expires_at_utc limit 200", (now,), "status_expires_at_utc_index"),
			("dashboard count", "select count(*) from `tabScheduler Booking` where status in ('Confirmed', 'Completed') and start_utc >= %s and start_utc < %s", (now - timedelta(days=30), now), "status_start_utc_end_utc_no_show_event_type_index"),
			("an invitee's bookings", "select name from `tabScheduler Booking` where event_type = %s and invitee_email = %s and status in ('Pending', 'Confirmed') and end_utc > %s", ("x", "x@example.com", now), "event_type_invitee_email_index"),
		):
			plan = frappe.db.sql("explain " + sql, args, as_dict=True)[0]
			self.assertIn(index, (plan.possible_keys or "").split(","), label)
			self.assertNotEqual(plan.type, "ALL", label)

	# -- P-05: the slot engine reads the window ---------------------------------------------------------
	def test_a_host_row_carries_the_bookings_start_and_follows_a_reschedule(self):
		b = self.book(self.w.event_a)
		self.assertEqual(frappe.get_all(HOST_ROW, filters={"parent": b.name}, pluck="booking_start_utc"), [b.start_utc])
		moved = engine.reschedule(b.name, b.start_utc + timedelta(hours=2)).booking
		frappe.db.commit()  # nosemgrep
		self.assertEqual(frappe.get_all(HOST_ROW, filters={"parent": b.name}, pluck="booking_start_utc"), [moved.start_utc])
		team = self.book(self.w.event_collective, hour=15)
		self.assertEqual(set(frappe.get_all(HOST_ROW, filters={"parent": team.name}, pluck="booking_start_utc")), {team.start_utc})

	def test_slots_read_only_the_window_and_never_miss_a_row_without_a_start(self):
		b = self.book(self.w.event_a)
		host = self.w.host_a.name
		near = (b.start_utc - timedelta(days=1), b.start_utc + timedelta(days=1))
		far = (b.start_utc + timedelta(days=40), b.start_utc + timedelta(days=41))
		self.assertIn(b.name, [r.name for r in slots._load_bookings([host], *near, None, False)])
		self.assertNotIn(b.name, [r.name for r in slots._load_bookings([host], *far, None, False)])
		plan = frappe.db.sql(
			"explain select b.name from `tabScheduler Booking Host` h join `tabScheduler Booking` b on b.name = h.parent"
			" where h.host = %s and (h.booking_start_utc is null or (h.booking_start_utc < %s and h.booking_start_utc > %s))",
			(host, near[1], near[0]),
			as_dict=True,
		)
		self.assertIn("host_booking_start_utc_index", ",".join(p.possible_keys or "" for p in plan))
		self.assertIsNone(slots.find_slot(self.w.event_a.name, b.start_utc))
		# a row from before the column existed: no start on it. The booking still blocks its slot.
		frappe.db.sql("update `tabScheduler Booking Host` set booking_start_utc = null where parent = %s", b.name)
		self.assertIn(b.name, [r.name for r in slots._load_bookings([host], *near, None, False)])
		self.assertIsNone(slots.find_slot(self.w.event_a.name, b.start_utc))
		self.assertNotIn(b.name, [r.name for r in slots._load_bookings([host], *far, None, False)])  # its own times still decide
		# the patch fills it, and a second run changes nothing
		install.sync_host_starts()
		self.assertEqual(frappe.get_all(HOST_ROW, filters={"parent": b.name}, pluck="booking_start_utc"), [b.start_utc])
		frappe.db.sql("update `tabScheduler Booking Host` set booking_start_utc = %s where parent = %s", (b.start_utc + timedelta(days=90), b.name))
		install.sync_host_starts()  # a start that differs from the booking is corrected too
		self.assertEqual(frappe.get_all(HOST_ROW, filters={"parent": b.name}, pluck="booking_start_utc"), [b.start_utc])

	# -- P-03: expiry and completion -------------------------------------------------------------------
	def _overdue(self, n):
		made = [self.book(self.ev_pending, created_by="Invitee") for _ in range(n)]
		for b in made:
			self.assertEqual(b.status, "Pending")
			frappe.db.set_value(BOOKING, b.name, "expires_at_utc", utcnow() - timedelta(minutes=1))
		frappe.db.commit()  # nosemgrep
		return made

	def test_expiry_works_through_a_backlog_in_batches(self):
		made = self._overdue(5)
		names = [b.name for b in made]
		# no time left after the first batch: one batch of 2, the rest waits for the next run
		self.assertEqual(engine.expire_pending(now=utcnow(), limit=2, names=names, budget=-1), 2)
		# a normal run takes every batch
		self.assertEqual(engine.expire_pending(now=utcnow(), limit=2, names=names), 3)
		self.assertEqual(engine.expire_pending(now=utcnow(), limit=2, names=names), 0)
		for b in made:
			doc = frappe.get_doc(BOOKING, b.name)
			self.assertEqual(doc.status, "Expired")
			self.assertEqual([h.lock_key for h in doc.hosts], [None])
			last = history.get_entries(doc)[-1]
			self.assertEqual((last.action, last.actor, last.from_start_utc), ("expired", "Administrator", b.start_utc))
			jobs = frappe.get_all("Scheduler Job", filters={"booking": b.name, "action": "cancelled"}, pluck="kind")
			self.assertIn("mail", jobs)
			self.assertIsNotNone(slots.find_slot(self.ev_pending.name, b.start_utc), "the slot is free again")
			doc.save(ignore_permissions=True)  # what was written passes the document's own rules

	def test_expiry_takes_far_fewer_statements_than_a_document_save(self):
		a, b = self._overdue(2)
		engine.expire_pending(now=utcnow(), names=[a.name])  # warm up
		done, log = count_sql(lambda: engine.expire_pending(now=utcnow(), names=[b.name]))
		self.assertEqual(done, 1)
		# before: about 70 statements for a one-host booking (load for update twice, save three child tables, reload)
		self.assertLess(len(log), 45, "\n".join(log))
		self.assertFalse([q for q in log if q.lower().startswith("update `tabscheduler booking reminder`")])

	def test_expiry_leaves_a_booking_alone_that_was_answered_meanwhile(self):
		kept, gone = self._overdue(2)
		frappe.db.set_value(BOOKING, kept.name, "status", "Confirmed")  # accepted a moment before the task ran
		frappe.db.commit()  # nosemgrep
		self.assertEqual(engine.expire_pending(now=utcnow(), names=[kept.name, gone.name]), 1)
		self.assertEqual(frappe.db.get_value(BOOKING, kept.name, "status"), "Confirmed")
		self.assertFalse(frappe.get_all("Scheduler Job", filters={"booking": kept.name, "action": "cancelled"}))
		self.assertEqual(frappe.db.get_value(BOOKING, gone.name, "status"), "Expired")

	def test_one_booking_that_fails_does_not_stop_the_batch(self):
		bad, good = self._overdue(2)
		real = engine.outbox.plan

		def flaky(doc, *a, **k):
			if doc.name == bad.name:
				raise RuntimeError("boom")
			return real(doc, *a, **k)

		with mock.patch.object(engine.outbox, "plan", flaky), mock.patch.object(engine, "log_error_redacted") as logged:
			self.assertEqual(engine.expire_pending(now=utcnow(), names=[bad.name, good.name]), 1)
		self.assertTrue(logged.called)
		self.assertEqual(frappe.db.get_value(BOOKING, bad.name, "status"), "Pending")  # rolled back as a whole, tried again next run
		self.assertEqual(frappe.db.get_value(BOOKING, good.name, "status"), "Expired")

	def test_completion_is_a_lean_write(self):
		old, running = self.book(self.w.event_a), self.book(self.w.event_a)
		now = utcnow()
		for name, start in ((old.name, now - timedelta(hours=2)), (running.name, now - timedelta(minutes=10))):
			doc = frappe.get_doc(BOOKING, name)
			frappe.db.set_value(BOOKING, name, {"start_utc": start, "end_utc": start + timedelta(minutes=30)})
		frappe.db.commit()  # nosemgrep
		done, log = count_sql(lambda: engine.complete_finished(now=now, names=[old.name, running.name]))
		self.assertEqual(done, 1)
		self.assertLess(len(log), 14, "\n".join(log))  # before: about 19 statements for the one booking
		doc = frappe.get_doc(BOOKING, old.name)
		self.assertEqual(doc.status, "Completed")
		last = history.get_entries(doc)[-1]
		self.assertEqual((last.action, last.actor), ("completed", "Administrator"))
		self.assertEqual([h.lock_key for h in doc.hosts], [None])
		self.assertEqual(frappe.db.get_value(BOOKING, running.name, "status"), "Confirmed")
		self.assertEqual(engine.complete_finished(now=now, names=[old.name, running.name]), 0)

	# -- P-06: the zone list ---------------------------------------------------------------------------
	def test_the_zone_list_is_read_from_disk_once(self):
		from benchpress_scheduler.api import public

		validation._zones.cache_clear()
		self.addCleanup(validation._zones.cache_clear)
		with mock.patch.object(validation, "available_timezones", wraps=validation.available_timezones) as read:
			for _ in range(3):
				self.assertEqual(engine._validate_invitee("Demo Invitee", "t37.zone@example.com", "Asia/Calcutta")[2], "Asia/Kolkata")
				self.assertTrue(validation.known_zone("Europe/Berlin"))
				self.assertFalse(validation.known_zone("Mars/Base"))
				self.assertFalse(validation.known_zone(None))
			self.assertEqual(read.call_count, 1)
		for module in (engine, public):
			self.assertFalse(hasattr(module, "available_timezones"), module.__name__)
		with self.assertRaises(frappe.ValidationError):
			engine._validate_invitee("Demo Invitee", "t37.zone@example.com", "Mars/Base")

	# -- P-07: the invitee's own bookings ---------------------------------------------------------------
	def test_create_reads_the_invitees_bookings_only_when_a_rule_needs_them(self):
		"""The cap and the "one seat per session" rule are the only users of that locking read. An event type saved
		through the app always has a cap (1 to 50), so in practice the read runs and the (event_type, invitee_email)
		index keeps it to this invitee's rows; a type without a cap (written past the form) skips it."""
		real = engine._active_bookings_of
		no_cap = factory.make_event(host=self.w.host_b.name)
		frappe.db.set_value("Scheduler Event Type", no_cap.name, "per_email_active_cap", 0)
		frappe.db.commit()  # nosemgrep
		with mock.patch.object(engine, "_active_bookings_of", side_effect=real) as mine:
			self.book(no_cap)  # one-on-one, no cap
			self.assertEqual(mine.call_count, 0)
			first = self.book(self.ev_cap, email="t37.cap@example.com")  # a cap of 1 per email
			self.assertEqual(mine.call_count, 1)
			with self.assertRaises(frappe.ValidationError) as caught:
				self.book(self.ev_cap, email="t37.cap@example.com")
			self.assertEqual(getattr(caught.exception, "sched_code", "EMAIL_CAP"), "EMAIL_CAP")
			self.assertEqual(mine.call_count, 2)
			self.book(self.w.event_group, hour=14)  # a group session: one seat per email
			self.assertEqual(mine.call_count, 3)
		self.assertEqual(first.status, "Confirmed")

	# -- P-09: the report cache -------------------------------------------------------------------------
	def _report_sql(self, **kw):
		rep, log = count_sql(lambda: reports.get_report(**({"period": "last_30"} | kw)))
		return rep, [q for q in log if "from `tabscheduler booking" in q.lower()]

	def test_a_report_is_computed_once_a_minute_per_user_and_filters(self):
		report_cache.clear()
		frappe.set_user(self.w.emails["admin"])
		first, sql = self._report_sql()
		self.assertTrue(sql)
		again, sql = self._report_sql()
		self.assertEqual(sql, [], "the second call within a minute reads no booking")
		self.assertEqual(again, first)
		_other, sql = self._report_sql(period="last_90")  # other filters: its own result
		self.assertTrue(sql)
		frappe.set_user(self.w.emails["host_a"])  # another user: their own result and reach
		mine, sql = self._report_sql()
		self.assertTrue(sql)
		self.assertEqual(mine["scope"], "host")
		self.assertNotEqual(mine, first, "a host is never handed the admin's cached answer")
		with mock.patch.object(frappe.cache, "set_value", wraps=frappe.cache.set_value) as stored:
			report_cache.clear()
			reports.get_report(period="last_30")
		kept = [c for c in stored.call_args_list if str(c.args[0]).startswith("sched_report:")]
		self.assertEqual([c.kwargs.get("expires_in_sec") for c in kept], [60])

	def test_a_changed_booking_drops_the_cached_reports_at_once(self):
		report_cache.clear()
		frappe.set_user(self.w.emails["admin"])
		args = {"period": "custom", "date_from": utcnow().date().isoformat(), "date_to": (utcnow().date() + timedelta(days=120)).isoformat()}
		total = reports.get_report(**args)["kpis"]["total"]["value"]
		frappe.set_user("Administrator")
		b = self.book(self.w.event_a)  # a guest books
		frappe.set_user(self.w.emails["admin"])
		self.assertEqual(reports.get_report(**args)["kpis"]["total"]["value"], total + 1)
		cancelled = reports.get_report(**args)["kpis"]["cancelled"]["value"]
		frappe.set_user("Administrator")
		engine.cancel(b.name, "no longer needed")
		frappe.db.commit()  # nosemgrep
		frappe.set_user(self.w.emails["admin"])
		self.assertEqual(reports.get_report(**args)["kpis"]["cancelled"]["value"], cancelled + 1)
		# the 5-minute task writes without the document: it drops the cache itself
		p = self._overdue(1)[0]
		frappe.set_user(self.w.emails["admin"])
		declined = reports.get_report(**args)["kpis"]["declined"]["value"]
		frappe.set_user("Administrator")
		engine.expire_pending(now=utcnow(), names=[p.name])
		frappe.set_user(self.w.emails["admin"])
		self.assertEqual(reports.get_report(**args)["kpis"]["declined"]["value"], declined + 1)

	def test_a_cache_that_cannot_be_reached_never_fails_a_report_or_a_booking(self):
		frappe.set_user(self.w.emails["admin"])
		real_get, real_set = frappe.cache.get_value, frappe.cache.set_value

		def down(real):
			def call(key, *a, **kw):
				if str(key).startswith("sched_report"):
					raise RuntimeError("cache down")
				return real(key, *a, **kw)

			return call

		with mock.patch.object(frappe.cache, "set_value", down(real_set)), mock.patch.object(frappe.cache, "get_value", down(real_get)):
			self.assertIn("kpis", reports.get_report(period="last_30"))
			report_cache.clear()
			frappe.set_user("Administrator")
			self.assertEqual(self.book(self.w.event_a, hour=13).status, "Confirmed")

	# -- I-03: the workspace time zone on install --------------------------------------------------------
	def test_default_timezone_is_the_sites_zone_or_the_fallback(self):
		saved = frappe.db.sql("select field, value from `tabSingles` where doctype = 'Scheduler Settings'")

		def restore():
			frappe.db.delete("Singles", {"doctype": "Scheduler Settings"})
			for field, value in saved:
				frappe.db.sql("insert into `tabSingles` (doctype, field, value) values ('Scheduler Settings', %s, %s)", (field, value))
			frappe.clear_document_cache("Scheduler Settings", "Scheduler Settings")

		self.addCleanup(restore)
		stored = lambda: frappe.db.sql("select value from `tabSingles` where doctype = 'Scheduler Settings' and field = 'default_timezone'")[0][0]  # noqa: E731
		for site_zone, expected in (("Europe/Berlin", "Europe/Berlin"), (None, "Asia/Kolkata"), ("", "Asia/Kolkata")):
			frappe.db.delete("Singles", {"doctype": "Scheduler Settings"})
			frappe.clear_document_cache("Scheduler Settings", "Scheduler Settings")
			install.ensure_singles(site_zone)
			self.assertEqual(stored(), expected, repr(site_zone))
		# the row Frappe leaves at install is there but empty: that is "never set", not an admin's choice
		for blank in (None, ""):
			frappe.db.sql("update `tabSingles` set value = %s where doctype = 'Scheduler Settings' and field = 'default_timezone'", (blank,))
			frappe.clear_document_cache("Scheduler Settings", "Scheduler Settings")
			install.ensure_singles("Europe/London")
			self.assertEqual(stored(), "Europe/London", repr(blank))
		# a zone an admin chose is never replaced
		install.ensure_singles("America/New_York")
		self.assertEqual(stored(), "Europe/London")
		self.assertEqual(install.FALLBACK_ZONE, "Asia/Kolkata")

	# -- I-04: demo commands on a site without the flag ----------------------------------------------------
	def test_a_demo_command_without_the_flag_prints_one_line(self):
		from benchpress_scheduler.demo import load

		for command in (load.run, load.remove):
			out = io.StringIO()
			with mock.patch.object(frappe.local, "conf", site_conf(drop=("scheduler_allow_demo",))), mock.patch.object(load, "_from_command_line", return_value=True):
				with redirect_stdout(out), self.assertRaises(SystemExit) as stopped:
					command()
			self.assertEqual(stopped.exception.code, 1)
			lines = out.getvalue().strip().splitlines()
			self.assertEqual(len(lines), 1, lines)
			self.assertIn("Demo data is off on this site", lines[0])
			self.assertIn(f"bench --site {frappe.local.site} set-config scheduler_allow_demo 1", lines[0])
			self.assertNotIn("Traceback", out.getvalue())
		# inside the app (a web request, a test) it stays a permission error
		with mock.patch.object(frappe.local, "conf", site_conf(drop=("scheduler_allow_demo",))), self.assertRaises(frappe.PermissionError):
			load.run()

	# -- I-05: uninstall ----------------------------------------------------------------------------------
	def test_uninstall_removes_the_roles_and_the_scheduled_jobs(self):
		jobs = {"method": ("like", "benchpress_scheduler.%")}
		self.assertEqual(frappe.get_hooks("after_uninstall", app_name="benchpress_scheduler"), ["benchpress_scheduler.setup.install.after_uninstall"])
		self.assertGreaterEqual(frappe.db.count("Scheduled Job Type", jobs), 3)
		self.assertTrue(frappe.db.count("Has Role", {"role": ("in", install.ROLES)}))
		with mock.patch.object(frappe.db, "commit"):  # the hook commits; here it must not, so the rollback restores all
			install.after_uninstall()
		try:
			self.assertEqual(frappe.db.count("Scheduled Job Type", jobs), 0)
			self.assertEqual(frappe.db.count("Has Role", {"role": ("in", install.ROLES)}), 0)
			self.assertEqual(frappe.db.count("Role", {"name": ("in", install.ROLES)}), 0)
		finally:
			frappe.db.rollback()
			frappe.clear_cache()
		self.assertEqual(frappe.db.count("Role", {"name": ("in", install.ROLES)}), 2)
		self.assertGreaterEqual(frappe.db.count("Scheduled Job Type", jobs), 3)

	# -- host_name: the address in mailed links ------------------------------------------------------------
	def test_health_says_which_address_mailed_links_use(self):
		"""Mail is written in a background job, which has no browser request: without host_name Frappe builds links
		from the site's name, plain http (and the bench port on a development bench)."""
		with mock.patch.object(frappe.local, "conf", site_conf(drop=("host_name", "hostname"))):
			out = health.link_address()
			self.assertFalse(out["host_name_set"])
			self.assertTrue(out["link_base_url"].startswith(f"http://{frappe.local.site}"), out)
			self.assertEqual(out["link_base_url"], frappe.utils.get_url(allow_header_override=False))
		production = site_conf(drop=("hostname", "developer_mode", "http_port", "webserver_port"), host_name="https://book.example.com")
		with mock.patch.object(frappe.local, "conf", production):
			self.assertEqual(health.link_address(), {"host_name_set": True, "link_base_url": "https://book.example.com"})
			frappe.set_user(self.w.emails["admin"])
			from benchpress_scheduler.api import admin

			res = admin.get_health()
			self.assertEqual((res["host_name_set"], res["link_base_url"]), (True, "https://book.example.com"))
