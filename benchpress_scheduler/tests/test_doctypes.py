"""T-10: core doctypes, permissions, install defaults, branding record (plan §2).

Run: bench --site scheduler.localhost run-tests --app benchpress_scheduler --module benchpress_scheduler.tests.test_doctypes

The permission tests drive the same code path as /api/resource: frappe.get_doc(...).insert()/save()
and frappe.client.get_list/get, all as a non-admin session user.
"""

import json
import os

import frappe
from frappe.tests import IntegrationTestCase

from benchpress_scheduler import branding
from benchpress_scheduler.setup import install

MODULE = "Benchpress Scheduler"
FDEV_DOCTYPES = [
	"Scheduler Settings",
	"Scheduler Branding",
	"Scheduler Host",
	"Scheduler Schedule",
	"Scheduler Schedule Hours",
	"Scheduler Date Override",
	"Scheduler Team",
	"Scheduler Team Member",
	"Scheduler Event Type",
	"Scheduler Event Host",
	"Scheduler Event Question",
	"Scheduler Event Reminder",
	"Scheduler Booking",
	"Scheduler Booking Host",
	"Scheduler Booking History",
	"Scheduler Booking Reminder",
]
HOST_A = "t10.host.a@example.com"
HOST_B = "t10.host.b@example.com"
HOST_C = "t10.host.c@example.com"
ADMIN = "t10.admin@example.com"
START = "2030-01-07 09:00:00"
END = "2030-01-07 09:30:00"


def make_user(email, roles):
	if frappe.db.exists("User", email):
		frappe.delete_doc("User", email, force=True, ignore_permissions=True)
	user = frappe.get_doc(
		{
			"doctype": "User",
			"email": email,
			"first_name": "T10",
			"send_welcome_email": 0,
			"enabled": 1,
			"roles": [{"role": r} for r in roles],
		}
	)
	user.flags.ignore_permissions = True
	user.insert()
	return email


def make_host(user, slug, **kw):
	doc = frappe.get_doc(
		{"doctype": "Scheduler Host", "user": user, "slug": slug, "display_name": slug.title(), "timezone": "UTC", **kw}
	)
	doc.insert(ignore_permissions=True)
	return doc


def make_event(host=None, team=None, slug="intro", **kw):
	data = {
		"doctype": "Scheduler Event Type",
		"owner_kind": "Team" if team else "Host",
		"title": "Intro call",
		"slug": slug,
		"kind": "One-on-one",
		"duration_minutes": 30,
		**({"team": team} if team else {"host": host}),
		**kw,
	}
	return frappe.get_doc(data)


def make_booking(event_type, host, start=START, end=END, uid=None, **kw):
	doc = frappe.get_doc(
		{
			"doctype": "Scheduler Booking",
			"event_type": event_type,
			"status": "Confirmed",
			"start_utc": start,
			"end_utc": end,
			"invitee_name": "Demo Invitee",
			"invitee_email": "demo.invitee@example.com",
			"hosts": [{"host": host, "role": "Organizer"}],
			"history": [{"at_utc": start, "actor": "invitee", "action": "created", "to_start_utc": start}],
			**({"booking_uid": uid} if uid else {}),
			**kw,
		}
	)
	doc.insert(ignore_permissions=True)
	return doc


class TestDoctypes(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		frappe.set_user("Administrator")
		cls.users = {
			HOST_A: make_user(HOST_A, ["Scheduler Host"]),
			HOST_B: make_user(HOST_B, ["Scheduler Host"]),
			HOST_C: make_user(HOST_C, ["Scheduler Host"]),
			ADMIN: make_user(ADMIN, ["Scheduler Admin"]),
		}
		cls.ha = make_host(HOST_A, "t10-host-a")
		cls.hb = make_host(HOST_B, "t10-host-b")
		cls.hc = make_host(HOST_C, "t10-host-c")
		cls.sched_a = frappe.get_doc(
			{"doctype": "Scheduler Schedule", "host": cls.ha.name, "title": "Work", "timezone": "UTC",
			 "hours": [{"weekday": "Monday", "start_time": "09:00:00", "end_time": "17:00:00"}]}
		).insert(ignore_permissions=True)
		cls.sched_b = frappe.get_doc(
			{"doctype": "Scheduler Schedule", "host": cls.hb.name, "title": "Work", "timezone": "UTC"}
		).insert(ignore_permissions=True)
		cls.ev_a = make_event(host=cls.ha.name).insert(ignore_permissions=True)
		cls.ev_b = make_event(host=cls.hb.name).insert(ignore_permissions=True)
		cls.bk_a = make_booking(cls.ev_a.name, cls.ha.name, uid="bk_" + "a" * 24)
		cls.bk_b = make_booking(cls.ev_b.name, cls.hb.name, uid="bk_" + "b" * 24)
		# a team: A manages, B is a member, C is outside
		cls.team = frappe.get_doc(
			{"doctype": "Scheduler Team", "title": "Demo Team", "slug": "t10-team",
			 "members": [{"host": cls.ha.name, "is_manager": 1}, {"host": cls.hb.name, "is_manager": 0}]}
		).insert(ignore_permissions=True)
		cls.ev_team = make_event(
			team=cls.team.name, slug="team-call", kind="Round robin",
			hosts=[{"host": cls.ha.name, "role": "Rotating"}, {"host": cls.hb.name, "role": "Rotating"}],
		).insert(ignore_permissions=True)
		cls.bk_team = make_booking(
			cls.ev_team.name, cls.hb.name, start="2030-01-08 09:00:00", end="2030-01-08 09:30:00",
			uid="bk_" + "c" * 24,
		)
		frappe.db.commit()  # nosemgrep: fixtures must be visible to the HTTP-free session switches below

	@classmethod
	def tearDownClass(cls):
		"""Remove only what this class created (the site also holds other tickets' data)."""
		frappe.set_user("Administrator")
		frappe.db.rollback()
		hosts = frappe.get_all("Scheduler Host", filters={"user": ("like", "t10.%")}, pluck="name")
		teams = frappe.get_all("Scheduler Team", filters={"slug": ("like", "t10-%")}, pluck="name")
		events = frappe.get_all("Scheduler Event Type", filters={"host": ("in", hosts or ["~none~"])}, pluck="name")
		events += frappe.get_all("Scheduler Event Type", filters={"team": ("in", teams or ["~none~"])}, pluck="name")
		for name in frappe.get_all("Scheduler Booking", filters={"event_type": ("in", events or ["~none~"])}, pluck="name"):
			frappe.delete_doc("Scheduler Booking", name, force=True, ignore_permissions=True)
		for dt, names in (
			("Scheduler Event Type", events),
			("Scheduler Team", teams),
			("Scheduler Schedule", frappe.get_all("Scheduler Schedule", filters={"host": ("in", hosts or ["~none~"])}, pluck="name")),
		):
			for name in names:
				frappe.delete_doc(dt, name, force=True, ignore_permissions=True)
		for host in hosts:
			frappe.db.set_value("Scheduler Host", host, "default_schedule", None)
			frappe.delete_doc("Scheduler Host", host, force=True, ignore_permissions=True)
		for email in (HOST_A, HOST_B, HOST_C, ADMIN):
			frappe.delete_doc("User", email, force=True, ignore_permissions=True)
		frappe.db.commit()  # nosemgrep
		super().tearDownClass()

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.db.rollback()
		frappe.clear_document_cache("Scheduler Branding", "Scheduler Branding")  # the cache is not transactional

	# ------------------------------------------------------------------ structure
	def test_sixteen_fdev_doctypes_exist_in_the_module(self):
		for name in FDEV_DOCTYPES:
			self.assertTrue(frappe.db.exists("DocType", name), name)
			self.assertEqual(frappe.db.get_value("DocType", name, "module"), MODULE, name)
		self.assertEqual(len(FDEV_DOCTYPES), 16)

	def test_no_tenant_company_ip_or_user_agent_field(self):
		banned = {"tenant", "company", "organization", "ip", "ip_address", "user_agent", "useragent"}
		for name in FDEV_DOCTYPES:
			fields = {f.fieldname for f in frappe.get_meta(name).fields}
			self.assertFalse(fields & banned, f"{name}: {fields & banned}")
		fields = {f.fieldname for f in frappe.get_meta("Scheduler Booking").fields}
		self.assertFalse([f for f in fields if "agent" in f or f.startswith("ip") or f.endswith("_ip")])

	def test_booking_fields(self):
		fields = {f.fieldname for f in frappe.get_meta("Scheduler Booking").fields}
		for name in (
			"booking_uid event_type kind status start_utc end_utc session_key invitee_name invitee_email "
			"invitee_timezone answers sequence ics_uid manage_token_hash token_expires_utc idempotency_key "
			"created_at_utc reschedule_key prev_token_hash prev_token_until_utc buffer_before_min "
			"buffer_after_min location_type location_text join_url conference_state created_by "
			"expires_at_utc consent_at_utc consent_text cancel_reason external hosts history reminders"
		).split():
			self.assertIn(name, fields)

	def _indexes(self, doctype):
		rows = frappe.db.sql(f"show index from `tab{doctype}`", as_dict=True)
		out = {}
		for r in rows:
			out.setdefault(r["Key_name"], {"unique": not r["Non_unique"], "cols": []})["cols"].append(r["Column_name"])
		return list(out.values())

	def _has_index(self, doctype, cols, unique=None):
		for ix in self._indexes(doctype):
			if ix["cols"][: len(cols)] == cols and (unique is None or ix["unique"] == unique):
				return True
		return False

	def test_unique_indexes_of_plan_2_5(self):
		for doctype, col in (
			("Scheduler Booking", "booking_uid"),
			("Scheduler Booking", "manage_token_hash"),
			("Scheduler Booking", "idempotency_key"),
			("Scheduler Booking Host", "lock_key"),
			("Scheduler Host", "user"),
			("Scheduler Host", "slug"),
			("Scheduler Team", "slug"),
			("Scheduler Event Type", "route_key"),
		):
			self.assertTrue(self._has_index(doctype, [col], unique=True), f"{doctype}.{col}")

	def test_search_indexes_of_plan_2_5(self):
		self.assertTrue(self._has_index("Scheduler Booking", ["event_type", "start_utc"]))
		self.assertTrue(self._has_index("Scheduler Booking", ["event_type", "created_at_utc"]))
		self.assertTrue(self._has_index("Scheduler Booking", ["session_key"]))
		self.assertTrue(self._has_index("Scheduler Booking", ["prev_token_hash"]))
		self.assertTrue(self._has_index("Scheduler Booking Host", ["host"]))

	def test_unique_rejects_duplicates_and_allows_many_nulls(self):
		# two bookings without idempotency key, token hash or lock key must coexist (NULL, not '')
		other = make_booking(self.ev_a.name, self.ha.name, start="2030-01-09 09:00:00", end="2030-01-09 09:30:00")
		third = make_booking(self.ev_a.name, self.ha.name, start="2030-01-10 09:00:00", end="2030-01-10 09:30:00")
		self.assertNotEqual(other.name, third.name)
		self.assertTrue(other.booking_uid.startswith("bk_") and len(other.booking_uid) == 27)
		self.assertTrue(other.created_at_utc)
		# the lock key backstop: the same host at the same start cannot be booked twice
		with self.assertRaises(frappe.UniqueValidationError):
			make_booking(self.ev_a.name, self.ha.name)
		frappe.db.rollback()
		# duplicate slug / route key
		with self.assertRaises(frappe.ValidationError):
			make_host(HOST_C, "t10-host-a")
		with self.assertRaises(frappe.ValidationError):
			make_event(host=self.ha.name, slug="intro").insert(ignore_permissions=True)

	def test_lock_key_is_null_when_not_active_or_group(self):
		keys = frappe.get_all("Scheduler Booking Host", filters={"parent": self.bk_a.name}, pluck="lock_key")
		self.assertEqual(keys, [f"{self.ha.name}|{START}"])
		doc = frappe.get_doc("Scheduler Booking", self.bk_a.name)
		doc.status = "Cancelled"
		doc.save(ignore_permissions=True)
		keys = frappe.get_all("Scheduler Booking Host", filters={"parent": self.bk_a.name}, pluck="lock_key")
		self.assertEqual(keys, [None])
		group = make_booking(self.ev_a.name, self.ha.name, start="2030-02-01 09:00:00", end="2030-02-01 09:30:00", kind="Group")
		self.assertEqual(frappe.get_all("Scheduler Booking Host", filters={"parent": group.name}, pluck="lock_key"), [None])
		self.assertTrue(group.session_key)

	# ------------------------------------------------------------------ DocType permission rows
	def test_booking_is_read_only_for_host_and_admin_roles(self):
		rows = frappe.get_all(
			"DocPerm", filters={"parent": "Scheduler Booking"}, fields=["role", "read", "write", "create", "delete"]
		)
		by_role = {r.role: r for r in rows}
		for role in ("Scheduler Host", "Scheduler Admin"):
			r = by_role[role]
			self.assertEqual((r.read, r.write, r.create, r.delete), (1, 0, 0, 0), role)
		self.assertNotIn("Guest", by_role)
		self.assertNotIn("All", by_role)

	def test_singles_are_not_readable_by_hosts(self):
		for dt in ("Scheduler Settings", "Scheduler Branding"):
			roles = {p.role for p in frappe.get_meta(dt).permissions if p.read}
			self.assertNotIn("Scheduler Host", roles)

	# ------------------------------------------------------------------ install defaults
	def _default_branding(self):
		"""Set the install-default branding for this test and put the site's own branding back afterwards
		(a loaded demo uses 'Demo Co'). Rolled back with the test run's transaction either way."""
		from benchpress_scheduler.setup.install import BRANDING_DEFAULTS

		doc = frappe.get_doc("Scheduler Branding")
		before = {k: doc.get(k) for k in BRANDING_DEFAULTS}
		for k, v in BRANDING_DEFAULTS.items():
			doc.set(k, v)
		doc.save(ignore_permissions=True)

		def restore():
			d = frappe.get_doc("Scheduler Branding")
			for k, v in before.items():
				d.set(k, v)
			d.save(ignore_permissions=True)

		self.addCleanup(restore)

	def test_singles_defaults(self):
		self._default_branding()
		b = frappe.get_doc("Scheduler Branding")
		self.assertEqual(b.organisation_name, "Benchpress Scheduler")
		self.assertEqual(b.short_name, "Scheduler")
		# C2 (plan 40 §8.3, T-24): the default colours are the ones in design/brand-defaults.json
		with open(os.path.join(frappe.get_app_path("benchpress_scheduler"), "design", "brand-defaults.json")) as f:
			defaults = json.load(f)
		self.assertEqual(b.primary_color, defaults["primary_color"])
		self.assertEqual(b.accent_color, defaults["accent_color"])
		s = frappe.get_doc("Scheduler Settings")
		self.assertEqual(
			(s.week_start, s.time_format, s.default_min_notice_minutes, s.default_window_days,
			 s.pending_expiry_hours, s.jitsi_base_url, s.show_powered_by),
			("Monday", "12 h", 60, 30, 48, "https://meet.jit.si", 1),
		)
		self.assertTrue(s.default_timezone)

	def test_default_timezone_follows_system_settings_else_the_fallback(self):
		"""I-03: the site's zone when it has one, else install.FALLBACK_ZONE (more cases in test_perf_ops_pass_c)."""
		from unittest import mock

		frappe.db.delete("Singles", {"doctype": "Scheduler Settings"})
		for zone, expected in (("Europe/Berlin", "Europe/Berlin"), (None, install.FALLBACK_ZONE), ("", install.FALLBACK_ZONE)):
			frappe.db.delete("Singles", {"doctype": "Scheduler Settings"})
			frappe.clear_document_cache("Scheduler Settings", "Scheduler Settings")
			with mock.patch.object(frappe.db, "get_single_value", return_value=zone):
				install.ensure_singles()
			self.assertEqual(frappe.db.get_single_value("Scheduler Settings", "default_timezone"), expected)

	def test_install_does_not_overwrite_admin_values(self):
		doc = frappe.get_doc("Scheduler Settings")
		doc.show_powered_by = 0
		doc.week_start = "Sunday"
		doc.save()
		install.ensure_singles()
		self.assertEqual(int(frappe.db.get_single_value("Scheduler Settings", "show_powered_by")), 0)
		self.assertEqual(frappe.db.get_single_value("Scheduler Settings", "week_start"), "Sunday")

	def test_colours_must_be_rrggbb_and_text_is_sanitised(self):
		doc = frappe.get_doc("Scheduler Branding")
		for bad in ("red", "#12345", "#GGGGGG", "4361EE", "#4361EE; x"):
			doc = frappe.get_doc("Scheduler Branding")
			doc.primary_color = bad
			with self.assertRaises(frappe.ValidationError, msg=bad):
				doc.save()
		doc = frappe.get_doc("Scheduler Branding")
		doc.organisation_name = "<b>Demo</b> <script>x</script>Co"
		doc.logo = "javascript:alert(1)"
		with self.assertRaises(frappe.ValidationError):
			doc.save()
		doc = frappe.get_doc("Scheduler Branding")
		doc.organisation_name = "<b>Demo</b> <script>x</script>Co"
		doc.logo = "/files/demo-logo.png"
		doc.primary_color = "#0f8c80"
		doc.save()
		self.assertEqual(doc.organisation_name, "Demo xCo")
		self.assertEqual(doc.primary_color, "#0F8C80")

	def test_settings_validation(self):
		doc = frappe.get_doc("Scheduler Settings")
		for field, value in (
			("default_timezone", "Mars/Base"),
			("jitsi_base_url", "http://meet.example.com"),
			("jitsi_base_url", "https://user:pw@meet.example.com"),
			("privacy_policy_url", "javascript:alert(1)"),
			("embed_allowed_origins", "https://a.example.com/path"),
			("default_window_days", 0),
		):
			doc = frappe.get_doc("Scheduler Settings")
			doc.set(field, value)
			with self.assertRaises(frappe.ValidationError, msg=f"{field}={value}"):
				doc.save()

	def test_branding_helpers_and_login_context(self):
		doc = frappe.get_doc("Scheduler Branding")
		doc.organisation_name = "Demo Co"
		doc.logo = "/files/demo-logo.png"
		doc.email_footer_text = "Footer"
		doc.save()
		self.assertEqual(branding.get_branding()["organisation_name"], "Demo Co")
		public = branding.get_public_branding()
		self.assertNotIn("email_footer_text", public)
		ctx = frappe._dict(title="Login")
		branding.update_website_context(ctx)
		self.assertEqual(ctx.app_name, "Demo Co")
		self.assertEqual(ctx.logo, "/files/demo-logo.png")
		self.assertNotIn("rappe", ctx.footer_powered)
		doc.logo = ""
		doc.save()
		ctx = frappe._dict()
		branding.update_website_context(ctx)
		self.assertTrue(ctx.logo.startswith("/assets/benchpress_scheduler/"))

	def test_login_page_text_has_no_framework_name(self):
		import re

		self._default_branding()

		from frappe.website.serve import get_response_content

		from werkzeug.test import EnvironBuilder

		frappe.set_user("Guest")
		frappe.local.request = EnvironBuilder(path="/login", base_url="http://scheduler.localhost").get_request()
		frappe.local.path = "login"
		html = get_response_content("login")
		html = re.sub(r"(?s)<!--.*?-->|<script.*?</script>|<style.*?</style>", "", html)
		text = re.sub(r"<[^>]+>", " ", html)
		self.assertNotIn("Frappe", text)
		self.assertIn("Benchpress Scheduler", html)
		# the app's own sign-in page (www/login.py, owner 12 Dec 2026) draws "Sign in" in the browser; the server page
		# carries the product name and the app's assets, never Frappe's login form
		self.assertNotIn('id="login_email"', html)
		self.assertIn("/assets/benchpress_scheduler/", html)

	# ------------------------------------------------------------------ permissions: read isolation
	def _as(self, user):
		frappe.set_user(user)

	def test_host_a_cannot_read_host_b_rows_through_get_list_and_get(self):
		self._as(HOST_A)
		for dt, mine, theirs in (
			("Scheduler Schedule", self.sched_a.name, self.sched_b.name),
			("Scheduler Event Type", self.ev_a.name, self.ev_b.name),
			("Scheduler Booking", self.bk_a.name, self.bk_b.name),
		):
			names = {r["name"] for r in frappe.client.get_list(dt, fields=["name"], limit_page_length=100)}
			self.assertIn(mine, names, dt)
			self.assertNotIn(theirs, names, dt)
			with self.assertRaises(frappe.PermissionError, msg=dt):
				frappe.client.get(dt, theirs)
			self.assertTrue(frappe.client.get(dt, mine))
		self._as(HOST_B)
		names = {r["name"] for r in frappe.client.get_list("Scheduler Booking", fields=["name"])}
		self.assertNotIn(self.bk_a.name, names)
		self.assertIn(self.bk_b.name, names)

	def test_hosts_see_active_hosts_and_inactive_only_when_own(self):
		frappe.db.set_value("Scheduler Host", self.hc.name, "is_active", 0)
		self._as(HOST_A)
		names = {r["name"] for r in frappe.client.get_list("Scheduler Host", fields=["name"])}
		self.assertIn(self.hb.name, names)
		self.assertNotIn(self.hc.name, names)
		self._as(HOST_C)
		names = {r["name"] for r in frappe.client.get_list("Scheduler Host", fields=["name"])}
		self.assertIn(self.hc.name, names)

	def test_team_visibility_and_booking_for_managers(self):
		self._as(HOST_A)  # manager of the team
		self.assertEqual([r["name"] for r in frappe.client.get_list("Scheduler Team", fields=["name"])], [self.team.name])
		self.assertIn(self.bk_team.name, {r["name"] for r in frappe.client.get_list("Scheduler Booking", fields=["name"])})
		self.assertIn(self.ev_team.name, {r["name"] for r in frappe.client.get_list("Scheduler Event Type", fields=["name"])})
		self._as(HOST_B)  # member, attended
		self.assertIn(self.bk_team.name, {r["name"] for r in frappe.client.get_list("Scheduler Booking", fields=["name"])})
		self.assertIn(self.ev_team.name, {r["name"] for r in frappe.client.get_list("Scheduler Event Type", fields=["name"])})
		self._as(HOST_C)  # outsider
		self.assertEqual(frappe.client.get_list("Scheduler Team", fields=["name"]), [])
		self.assertNotIn(self.ev_team.name, {r["name"] for r in frappe.client.get_list("Scheduler Event Type", fields=["name"])})
		with self.assertRaises(frappe.PermissionError):
			frappe.client.get("Scheduler Booking", self.bk_team.name)

	def test_admin_reads_everything(self):
		self._as(ADMIN)
		names = {r["name"] for r in frappe.client.get_list("Scheduler Booking", fields=["name"], limit_page_length=100)}
		self.assertTrue({self.bk_a.name, self.bk_b.name, self.bk_team.name} <= names)

	# ------------------------------------------------------------------ permissions: writes
	def test_booking_cannot_be_written_by_host_or_admin(self):
		for user in (HOST_A, ADMIN):
			self._as(user)
			doc = frappe.get_doc("Scheduler Booking", self.bk_a.name)
			doc.invitee_name = "Changed"
			with self.assertRaises(frappe.PermissionError, msg=user):
				doc.save()
			with self.assertRaises(frappe.PermissionError, msg=user):
				frappe.delete_doc("Scheduler Booking", self.bk_a.name)
			with self.assertRaises(frappe.PermissionError, msg=user):
				frappe.get_doc(
					{"doctype": "Scheduler Booking", "event_type": self.ev_a.name, "status": "Pending", "start_utc": START,
					 "end_utc": END, "invitee_name": "x", "invitee_email": "x@example.com",
					 "hosts": [{"host": self.ha.name}]}
				).insert()

	def test_host_creates_own_event_type_but_not_for_another_host(self):
		self._as(HOST_A)
		ok = make_event(host=self.ha.name, slug="mine").insert()
		self.assertEqual(ok.route_key, "h/t10-host-a/mine")
		with self.assertRaises(frappe.PermissionError):
			make_event(host=self.hb.name, slug="stolen").insert()

	def test_host_creates_team_event_only_when_manager(self):
		self._as(HOST_B)  # member, not manager
		with self.assertRaises(frappe.PermissionError):
			make_event(team=self.team.name, slug="by-member", kind="Collective",
				hosts=[{"host": self.hb.name, "role": "Fixed"}]).insert()
		doc = frappe.get_doc("Scheduler Event Type", self.ev_team.name)
		doc.title = "Changed by member"
		with self.assertRaises(frappe.PermissionError):
			doc.save()
		self._as(HOST_A)  # manager
		doc = make_event(team=self.team.name, slug="by-manager", kind="Collective",
			hosts=[{"host": self.ha.name, "role": "Fixed"}, {"host": self.hb.name, "role": "Fixed"}]).insert()
		self.assertEqual(doc.route_key, "t/t10-team/by-manager")

	def test_new_values_are_judged_on_write(self):
		self._as(HOST_A)
		doc = frappe.get_doc("Scheduler Event Type", self.ev_a.name)
		doc.host = self.hb.name  # move my row to B: the new value is out of scope
		with self.assertRaises(frappe.PermissionError):
			doc.save()
		frappe.db.rollback()
		sched = frappe.get_doc("Scheduler Schedule", self.sched_a.name)
		sched.host = self.hb.name
		with self.assertRaises(frappe.PermissionError):
			sched.save()
		with self.assertRaises(frappe.PermissionError):
			frappe.get_doc({"doctype": "Scheduler Schedule", "host": self.hb.name, "title": "x", "timezone": "UTC"}).insert()

	def test_host_cannot_write_other_hosts_event_or_schedule(self):
		self._as(HOST_A)
		for dt, name in (("Scheduler Event Type", self.ev_b.name), ("Scheduler Schedule", self.sched_b.name)):
			with self.assertRaises(frappe.PermissionError):
				frappe.get_doc(dt, name).check_permission("write")
			with self.assertRaises(frappe.PermissionError):
				frappe.client.set_value(dt, name, "title", "pwned")
			with self.assertRaises(frappe.PermissionError):
				frappe.delete_doc(dt, name)

	# ------------------------------------------------------------------ protected fields (plan §2.4-3)
	def test_host_cannot_change_user_or_is_active(self):
		"""Permission level 1: Frappe keeps the stored value of a field the host may not write."""
		self._as(HOST_A)
		doc = frappe.get_doc("Scheduler Host", self.ha.name)
		doc.user = HOST_B
		doc.is_active = 0
		doc.save()
		row = frappe.db.get_value("Scheduler Host", self.ha.name, ["user", "is_active"], as_dict=True)
		self.assertEqual((row.user, row.is_active), (HOST_A, 1))
		doc = frappe.get_doc("Scheduler Host", self.ha.name)
		doc.bio = "<b>Hello</b>"
		doc.display_name = "Ada Demo"
		doc.save()
		self.assertEqual(doc.bio, "Hello")
		# other hosts' rows are read only
		other = frappe.get_doc("Scheduler Host", self.hb.name)
		other.bio = "x"
		with self.assertRaises(frappe.PermissionError):
			other.save()
		# an admin can
		self._as(ADMIN)
		doc = frappe.get_doc("Scheduler Host", self.ha.name)
		doc.is_active = 0
		doc.save()
		self.assertEqual(frappe.db.get_value("Scheduler Host", self.ha.name, "is_active"), 0)

	def test_host_cannot_change_protected_event_type_fields(self):
		"""Permission level 1: moving the event type to someone else is refused by the permission hook; the other
		fields keep their stored values (Frappe resets a field the host may not write)."""
		self._as(HOST_A)
		for field, value in (("owner_kind", "Team"), ("host", self.hb.name)):
			doc = frappe.get_doc("Scheduler Event Type", self.ev_a.name)
			doc.set(field, value)
			with self.assertRaises(frappe.PermissionError, msg=field):
				doc.save()
			frappe.db.rollback()
		for field, value in (("team", self.team.name), ("route_key", "h/someone/else"), ("is_demo", 1)):
			doc = frappe.get_doc("Scheduler Event Type", self.ev_a.name)
			doc.set(field, value)
			doc.save()
		row = frappe.db.get_value("Scheduler Event Type", self.ev_a.name, ["host", "route_key", "is_demo"], as_dict=True)
		self.assertEqual((row.host, row.route_key, row.is_demo), (self.ha.name, "h/t10-host-a/intro", 0))
		# creating with is_demo set is quietly reset for a host
		doc = make_event(host=self.ha.name, slug="demo-try", is_demo=1).insert()
		self.assertEqual(doc.is_demo, 0)
		# an admin may
		self._as(ADMIN)
		doc = frappe.get_doc("Scheduler Event Type", self.ev_a.name)
		doc.is_demo = 1
		doc.save()

	def test_route_key_is_always_computed_and_follows_slug_changes(self):
		self._as(HOST_A)
		doc = make_event(host=self.ha.name, slug="calc", route_key="h/bogus/x").insert()
		self.assertEqual(doc.route_key, "h/t10-host-a/calc")
		self._as(ADMIN)
		host = frappe.get_doc("Scheduler Host", self.ha.name)
		host.slug = "t10-renamed"
		host.save()
		self.assertEqual(frappe.db.get_value("Scheduler Event Type", self.ev_a.name, "route_key"), "h/t10-renamed/intro")

	# ------------------------------------------------------------------ field rules (REST can't skip them)
	def test_event_type_field_rules(self):
		self._as(HOST_A)
		cases = {
			"duration_minutes": [0, 4, 721, -5],
			"buffer_before_min": [-5, 121, 7],
			"buffer_after_min": [130, 3],
			"seats": [0, 501],
			"window_days": [0, 731],
			"min_notice_minutes": [-1],
			"max_per_day": [-1],
			"slug": ["Bad Slug", "-ab", "a", "x" * 60, "ab-"],
			"color": ["blue", "#12", "#ZZZZZZ"],
			"location_type": ["Telepathy"],
		}
		for field, values in cases.items():
			for value in values:
				doc = make_event(host=self.ha.name, slug="rules")
				doc.set(field, value)
				with self.assertRaises(frappe.ValidationError, msg=f"{field}={value}"):
					doc.insert()
		doc = make_event(host=self.ha.name, slug="rules", title="x" * 141)
		with self.assertRaises(frappe.ValidationError):
			doc.insert()
		doc = make_event(host=self.ha.name, slug="rules", description="y" * 4001)
		with self.assertRaises(frappe.ValidationError):
			doc.insert()
		# location rules
		for loc, val in (("Custom link", "http://meet.example.com/x"), ("Custom link", "javascript:alert(1)"),
				("Custom link", ""), ("Phone", "call me"), ("In person", "")):
			doc = make_event(host=self.ha.name, slug="loc", location_type=loc, location_value=val)
			with self.assertRaises(frappe.ValidationError, msg=f"{loc}={val}"):
				doc.insert()
		ok = make_event(host=self.ha.name, slug="loc", location_type="Custom link", location_value="https://meet.example.com/room").insert()
		self.assertEqual(ok.location_value, "https://meet.example.com/room")
		# a location that needs an account is refused while nothing is connected
		with self.assertRaises(frappe.ValidationError):
			make_event(host=self.ha.name, slug="meet", location_type="Google Meet").insert()

	def test_event_type_questions_reminders_hosts(self):
		self._as(HOST_A)
		q = lambda **k: {"key": "company", "label": "Company", "type": "short text", **k}
		bad = [
			{"questions": [q(key="Bad Key")]},
			{"questions": [q(), q()]},
			{"questions": [q(type="dropdown", options="")]},
			{"questions": [q(key=f"q{i}") for i in range(21)]},
			{"questions": [q(type="dropdown", options="\n".join(str(i) for i in range(51)))]},
			{"questions": [q(type="nope")]},
			{"reminders": [{"minutes_before": 0, "recipient": "Invitee"}]},
			{"reminders": [{"minutes_before": 60, "recipient": "Invitee"}, {"minutes_before": 60, "recipient": "Invitee"}]},
			{"hosts": [{"host": self.ha.name, "role": "Fixed"}]},  # a host list on a host event type
		]
		for extra in bad:
			doc = make_event(host=self.ha.name, slug="qs-x", **extra)
			with self.assertRaises(frappe.ValidationError, msg=str(extra)):
				doc.insert()
		ok = make_event(
			host=self.ha.name, slug="qs-x",
			questions=[q(type="radio", options="A\nB")], reminders=[{"minutes_before": 60, "recipient": "Both"}],
		).insert()
		self.assertEqual(ok.questions[0].options, "A\nB")
		# team rules
		self._as(HOST_A)
		for extra in (
			{"hosts": []},
			{"hosts": [{"host": self.hc.name, "role": "Fixed"}]},  # not a member
			{"kind": "Round robin", "hosts": [{"host": self.ha.name, "role": "Fixed"}]},  # no rotating host
		):
			doc = make_event(team=self.team.name, slug="tr-x", **{"kind": "Collective", **extra})
			with self.assertRaises(frappe.ValidationError, msg=str(extra)):
				doc.insert()

	def test_schedule_rules(self):
		self._as(HOST_A)
		base = {"doctype": "Scheduler Schedule", "host": self.ha.name, "title": "S", "timezone": "UTC"}
		bad = [
			{"timezone": "Nowhere/Land"},
			{"hours": [{"weekday": "Monday", "start_time": "10:00:00", "end_time": "09:00:00"}]},
			{"hours": [{"weekday": "Monday", "start_time": "09:00:00", "end_time": "12:00:00"},
				{"weekday": "Monday", "start_time": "11:00:00", "end_time": "13:00:00"}]},
			{"hours": [{"weekday": "Funday", "start_time": "09:00:00", "end_time": "12:00:00"}]},
			{"overrides": [{"date_from": "2030-03-02", "date_to": "2030-03-01", "is_unavailable": 1}]},
			{"overrides": [{"date_from": "2030-03-01", "start_time": "10:00:00", "end_time": "09:00:00"}]},
			{"overrides": [{"date_from": "2030-03-01", "start_time": "09:00:00", "end_time": "11:00:00"},
				{"date_from": "2030-03-01", "start_time": "10:00:00", "end_time": "12:00:00"}]},
		]
		for extra in bad:
			with self.assertRaises(frappe.ValidationError, msg=str(extra)):
				frappe.get_doc({**base, **extra}).insert()
		ok = frappe.get_doc(
			{**base, "hours": [{"weekday": "Monday", "start_time": "09:00:00", "end_time": "12:00:00"},
				{"weekday": "Monday", "start_time": "13:00:00", "end_time": "17:00:00"}],
			 "overrides": [{"date_from": "2030-03-01", "is_unavailable": 1}]}
		).insert()
		self.assertEqual(str(ok.overrides[0].date_to), "2030-03-01")
		# a second schedule is not the default; the first stays
		self.assertEqual(frappe.db.get_value("Scheduler Host", self.ha.name, "default_schedule"), self.sched_a.name)
		self.assertEqual(ok.is_default, 0)

	def test_default_schedule_follows_is_default(self):
		self._as(HOST_A)
		other = frappe.get_doc({"doctype": "Scheduler Schedule", "host": self.ha.name, "title": "Two", "timezone": "UTC", "is_default": 1}).insert()
		self.assertEqual(frappe.db.get_value("Scheduler Host", self.ha.name, "default_schedule"), other.name)
		self.assertEqual(frappe.db.get_value("Scheduler Schedule", self.sched_a.name, "is_default"), 0)
		frappe.delete_doc("Scheduler Schedule", other.name)
		self.assertEqual(frappe.db.get_value("Scheduler Host", self.ha.name, "default_schedule"), self.sched_a.name)

	def test_host_and_team_slug_rules(self):
		for slug in ("team", "r", "e", "embed", "api", "assets", "Bad Slug", "ab", "-abc", "abc-"):
			with self.assertRaises(frappe.ValidationError, msg=slug):
				make_host(HOST_C, slug)
		with self.assertRaises(frappe.ValidationError):
			make_host(HOST_C, "t10-valid", timezone="Mars/Base")
		with self.assertRaises(frappe.ValidationError):
			frappe.get_doc({"doctype": "Scheduler Team", "title": "T", "slug": "api"}).insert(ignore_permissions=True)
		with self.assertRaises(frappe.ValidationError):
			frappe.get_doc({"doctype": "Scheduler Team", "title": "T", "slug": "t10-team"}).insert(ignore_permissions=True)
		with self.assertRaises(frappe.ValidationError):
			frappe.get_doc({"doctype": "Scheduler Team", "title": "T", "slug": "t10-dup",
				"members": [{"host": self.ha.name}, {"host": self.ha.name}]}).insert(ignore_permissions=True)

	def test_booking_rules(self):
		for extra in ({"invitee_email": "not-an-email"}, {"end_utc": START}, {"status": "Completed"}, {"invitee_name": "  "}):
			with self.assertRaises(frappe.ValidationError, msg=str(extra)):
				make_booking(self.ev_a.name, self.ha.name, start="2030-05-01 09:00:00", end="2030-05-01 09:30:00", **extra)
		doc = make_booking(self.ev_a.name, self.ha.name, start="2030-05-02 09:00:00", end="2030-05-02 09:30:00",
			invitee_name="<i>Zed</i>", cancel_reason="<b>x</b>")
		self.assertEqual(doc.invitee_name, "Zed")

	# ------------------------------------------------------------------ audit and status table
	def test_saved_history_row_cannot_be_edited_or_deleted(self):
		doc = frappe.get_doc("Scheduler Booking", self.bk_a.name)
		self.assertEqual(len(doc.history), 1)
		doc.history[0].note = "rewritten"
		with self.assertRaises(frappe.ValidationError):
			doc.save(ignore_permissions=True)
		doc = frappe.get_doc("Scheduler Booking", self.bk_a.name)
		doc.history[0].action = "something else"
		with self.assertRaises(frappe.ValidationError):
			doc.save(ignore_permissions=True)
		doc = frappe.get_doc("Scheduler Booking", self.bk_a.name)
		doc.remove(doc.history[0])
		with self.assertRaises(frappe.ValidationError):
			doc.save(ignore_permissions=True)
		doc = frappe.get_doc("Scheduler Booking", self.bk_a.name)
		doc.history = []
		with self.assertRaises(frappe.ValidationError):
			doc.save(ignore_permissions=True)
		# appending is fine, and the saved row stays as it was
		doc = frappe.get_doc("Scheduler Booking", self.bk_a.name)
		doc.append("history", {"at_utc": "2030-01-01 10:00:00", "actor": "host", "action": "note", "note": "ok"})
		doc.save(ignore_permissions=True)
		doc.reload()
		self.assertEqual([r.action for r in doc.history], ["created", "note"])

	def test_status_table(self):
		allowed = {
			"Pending": {"Confirmed", "Declined", "Expired", "Cancelled"},
			"Confirmed": {"Cancelled", "Completed"},
			"Completed": {"No-show"},
		}
		statuses = ["Pending", "Confirmed", "Cancelled", "Declined", "Expired", "Completed", "No-show"]
		n = 0
		for frm in statuses:
			for to in statuses:
				if frm == to:
					continue
				n += 1
				day = f"2031-{(n % 12) + 1:02d}-{(n // 12) + 1:02d}"
				doc = make_booking(self.ev_a.name, self.ha.name, start=f"{day} 09:00:00", end=f"{day} 09:30:00", status="Pending", is_demo=1)
				frappe.db.set_value("Scheduler Booking", doc.name, "status", frm)  # put it in `frm` directly
				doc = frappe.get_doc("Scheduler Booking", doc.name)
				doc.status = to
				if to in allowed.get(frm, set()):
					doc.save(ignore_permissions=True)
					self.assertEqual(frappe.db.get_value("Scheduler Booking", doc.name, "status"), to)
				else:
					with self.assertRaises(frappe.ValidationError, msg=f"{frm} -> {to}"):
						doc.save(ignore_permissions=True)
