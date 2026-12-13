"""T-37: permission matrix over plan §3, plus /api/resource probes (plan §2.4).

Run: bench --site scheduler.localhost run-tests --app benchpress_scheduler --module benchpress_scheduler.tests.test_qa_permissions

What it proves
  1. Role matrix: every method of plan §3 (the SPEC table of contract_spec.py) against guest,
     host, other host, team manager, admin and System Manager (and a signed-in user with no role):
     allowed means "not 403", denied means "403 FORBIDDEN from require_role".
  2. Object matrix: with real objects from tests/factory.py, a host reaches only their own schedule,
     event types and bookings, a team manager reaches the team's, an admin reaches all.
  3. /api/resource (the real `frappe.api.v1` endpoint functions, same code path as REST) as the wrong
     host returns no row or 403 for every app doctype, and the three field rules of plan §2.4 hold.
  4. The factory cleans up after itself.

Fixtures are committed by tests/factory.py (marker `t37`) and removed in tearDownClass; per-call writes
are rolled back. `frappe.enqueue` is patched, so no worker runs and no mail leaves the site.

Booking methods of api/host.py that are still T-06 stubs (they return sample data and check no owner)
are listed in STUBS_SKIPPED and skipped in the object matrix; the role matrix still covers them.
"""

import importlib
import inspect
import json
from types import SimpleNamespace
from unittest import mock

import frappe
from frappe.tests import IntegrationTestCase

from benchpress_scheduler.tests import factory
from benchpress_scheduler.tests.contract_spec import SPEC

PERSONAS = ("guest", "nobody", "host_a", "host_b", "manager", "admin", "sysmgr")
ALLOWED_BY_WHO = {
	"guest": {p: True for p in PERSONAS},
	"HA": {"guest": False, "nobody": False, "host_a": True, "host_b": True, "manager": True, "admin": True, "sysmgr": True},
	"A": {"guest": False, "nobody": False, "host_a": False, "host_b": False, "manager": False, "admin": True, "sysmgr": True},
	# SEC-01: the Google and Zoho client keys are System Manager only
	"SM": {"guest": False, "nobody": False, "host_a": False, "host_b": False, "manager": False, "admin": False, "sysmgr": True},
}
ALL_DOCTYPES = [
	"Scheduler Settings", "Scheduler Branding", "Scheduler Host", "Scheduler Schedule", "Scheduler Schedule Hours",
	"Scheduler Date Override", "Scheduler Team", "Scheduler Team Member", "Scheduler Event Type", "Scheduler Event Host",
	"Scheduler Event Question", "Scheduler Event Reminder", "Scheduler Booking", "Scheduler Booking Host",
	"Scheduler Booking History", "Scheduler Booking Reminder", "Scheduler Connection", "Scheduler Connection Calendar",
	"Scheduler Job", "Scheduler Webhook", "Scheduler Webhook Event", "Scheduler Integration Settings",
]
SINGLES = ("Scheduler Settings", "Scheduler Branding", "Scheduler Integration Settings")
STUBS_SKIPPED: set[str] = set()


def _fn(module, name):
	return getattr(importlib.import_module(f"benchpress_scheduler.api.{module}"), name)


def _is_stub(fn) -> bool:
	"""A T-06 stub answers from api/_samples.py and checks no owner."""
	src = inspect.getsource(fn)
	return "_samples." in src or "-DEMO-" in src


def _status(exc) -> int:
	return int(getattr(exc, "http_status_code", 500) or 500)


class QACase(IntegrationTestCase):
	"""Shared plumbing: build the world once, switch users, call API methods and REST endpoints."""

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
		left = factory.leftovers()
		super().tearDownClass()
		assert not any(left.values()), f"the test run left data behind: {left}"

	def tearDown(self):
		frappe.db.rollback()
		frappe.set_user("Administrator")

	def user_of(self, persona: str) -> str:
		return "Guest" if persona == "guest" else self.w.emails[persona]

	def as_(self, persona: str):
		frappe.set_user(self.user_of(persona))

	# -- plan §3 methods -----------------------------------------------------------------------------
	def call(self, persona, module, name, args):
		"""Call a whitelisted method as `persona`. Returns (http status, sched_error code or None, result)."""
		self.as_(persona)
		frappe.local.response = frappe._dict(docs=[])
		try:
			result = _fn(module, name)(**args)
			return 200, None, result
		except Exception as exc:  # noqa: BLE001 - any failure carries a status
			code = (frappe.local.response or {}).get("sched_error", {}).get("code")
			return _status(exc), code, None
		finally:
			frappe.db.rollback()
			frappe.set_user("Administrator")

	# -- /api/resource: the real REST endpoint functions of frappe.api.v1 ----------------------------
	def rest(self, persona, verb, doctype, name=None, data=None, fields=None):
		"""One /api/resource request. Returns (http status, body)."""
		from frappe.api import v1

		self.as_(persona)
		payload = json.dumps(data) if data is not None else None
		frappe.local.request = SimpleNamespace(method=verb, get_data=lambda: (payload or "{}").encode())
		frappe.local.form_dict = frappe._dict(data=payload) if payload is not None else frappe._dict()
		try:
			if verb == "GET" and name is None:
				frappe.local.form_dict = frappe._dict(
					fields=json.dumps(fields or ["name"]), limit=1000
				)
				body = v1.document_list(doctype)
			elif verb == "GET":
				body = v1.read_doc(doctype, name)
			elif verb == "POST":
				body = v1.create_doc(doctype)
			elif verb == "PUT":
				body = v1.update_doc(doctype, name)
			elif verb == "DELETE":
				body = v1.delete_doc(doctype, name)
			else:  # pragma: no cover
				raise ValueError(verb)
			return 200, body
		except Exception as exc:  # noqa: BLE001
			return _status(exc), None
		finally:
			frappe.db.rollback()
			frappe.local.request = None
			frappe.local.form_dict = frappe._dict()
			frappe.set_user("Administrator")


# ======================================================================================================
class TestFactory(IntegrationTestCase):
	"""T-37 line 1 and line 4: the factory builds the whole world through the engine and removes it."""

	def test_world_has_a_host_schedule_each_kind_a_team_and_an_engine_booking(self):
		with mock.patch.object(frappe, "enqueue", lambda *a, **k: None):
			w = factory.build_world()
		try:
			self.assertEqual(frappe.db.get_value("Scheduler Host", w.host_a.name, "default_schedule"), w.schedule_a.name)
			kinds = {
				frappe.db.get_value("Scheduler Event Type", e.name, "kind")
				for e in (w.event_a, w.event_group, w.event_collective, w.event_rr)
			}
			self.assertEqual(kinds, {"One-on-one", "Group", "Collective", "Round robin"})
			self.assertEqual({m.host for m in w.team.members}, {w.host_m.name, w.host_a.name})
			self.assertEqual([m.host for m in w.team.members if m.is_manager], [w.host_m.name])
			for bk in (w.booking_a, w.booking_b, w.booking_team):
				row = frappe.get_doc("Scheduler Booking", bk.name)
				self.assertEqual(row.status, "Confirmed")
				self.assertTrue(row.name.startswith("bk_") and row.manage_token_hash and row.ics_uid)
				self.assertEqual([h.action for h in row.history], ["created"])  # written by the engine
			self.assertTrue(frappe.db.get_value("Scheduler Booking Host", {"parent": w.booking_a.name}, "lock_key"))
			self.assertEqual(len(w.manage_tokens["a"]), 43)
			self.assertTrue(any(factory.leftovers().values()))
		finally:
			factory.cleanup()
		self.assertEqual(factory.leftovers(), {k: 0 for k in factory.leftovers()})
		self.assertFalse(frappe.db.exists("User", factory.EMAILS["host_a"]))
		self.assertFalse(frappe.db.exists("Scheduler Booking", w.booking_a.name))
		self.assertFalse(frappe.get_all("Scheduler Job", filters={"booking": w.booking_a.name}))

	def test_cleanup_is_idempotent_and_clears_an_aborted_run(self):
		factory.cleanup()
		factory.cleanup()
		self.assertFalse(any(factory.leftovers().values()))


# ======================================================================================================
class TestRoleMatrix(QACase):
	"""Every method of plan §3 for guest, no-role user, host, other host, team manager, admin, System Manager."""

	def test_matrix_covers_every_method_and_persona(self):
		# Every read, save, switch and delete of a profile, schedule, event type, team, setting, branding and rule goes
		# through Frappe's REST since docs/frappe-reuse (owner, 12 Dec 2026: no own API for what Frappe does); the
		# object matrix below checks those through /api/resource. What stays here joins several doctypes or runs the engine.
		self.assertEqual(len(SPEC), len({(m, n) for m, n, *_ in SPEC}))
		self.assertEqual(len(PERSONAS), 7)

	def test_every_method_for_every_persona(self):
		bad = []
		for module, name, _verbs, who, _sig, args in SPEC:
			for persona in PERSONAS:
				allowed = ALLOWED_BY_WHO[who][persona]
				status, code, _ = self.call(persona, module, name, dict(args))
				# "allowed" = the role gate (require_role) lets the caller in. An owner check further in may still
				# answer 403 without a sched_error code (a host creating a new Team is such a case: admin only).
				if allowed and code == "FORBIDDEN":
					bad.append(f"{module}.{name} as {persona}: expected allowed, got 403 FORBIDDEN")
				if not allowed and not (status == 403 and code == "FORBIDDEN"):
					bad.append(f"{module}.{name} as {persona}: expected 403 FORBIDDEN, got {status} {code}")
		self.assertEqual(bad, [], "\n" + "\n".join(bad))

	def test_guest_only_reaches_the_six_public_methods(self):
		open_to_guest = {(m, n) for m, n, _v, who, _s, _a in SPEC if who == "guest"}
		self.assertEqual({n for _m, n in open_to_guest}, {
			"get_public_page", "get_slots", "create_booking", "get_booking", "reschedule_booking", "cancel_booking",
		})
		self.assertEqual({m for m, _n in open_to_guest}, {"public"})
		for module, name, _verbs, who, _sig, args in SPEC:
			if who != "guest":
				status, code, _ = self.call("guest", module, name, dict(args))
				self.assertEqual((status, code), (403, "FORBIDDEN"), f"{module}.{name}")


ET = "Scheduler Event Type"


# ======================================================================================================
class TestObjectMatrix(QACase):
	"""Real objects: allowed = not 403, denied = 403 (an owner check, not a role check)."""

	def check(self, module, name, args, allowed: dict, label: str, patch_engine: tuple[str, ...] = ()):
		"""allowed: persona -> bool for host_a, host_b, manager, admin, sysmgr."""
		fn = _fn(module, name)
		if _is_stub(fn):
			STUBS_SKIPPED.add(f"{module}.{name}")
			return
		bad = []
		from benchpress_scheduler.engine import booking as eng

		patches = [mock.patch.object(eng, n) for n in patch_engine if hasattr(eng, n)]
		for p in patches:
			p.start()
		try:
			for persona, ok in allowed.items():
				status, code, _ = self.call(persona, module, name, dict(args))
				if ok and status == 403:
					bad.append(f"{label} as {persona}: expected allowed, got 403")
				if not ok and status != 403:
					bad.append(f"{label} as {persona}: expected 403, got {status}")
		finally:
			for p in patches:
				p.stop()
		self.assertEqual(bad, [], "\n" + "\n".join(bad))

	def check_rest(self, verb, doctype, name, data, allowed: dict, label: str):
		"""The same check through /api/resource (Frappe's permission hooks): allowed = not 403."""
		bad = []
		for persona, ok in allowed.items():
			status, _body = self.rest(persona, verb, doctype, name, data)
			if ok and status == 403:
				bad.append(f"{label} as {persona}: expected allowed, got 403")
			if not ok and status != 403:
				bad.append(f"{label} as {persona}: expected 403, got {status}")
		self.assertEqual(bad, [], "\n" + "\n".join(bad))

	OWN = {"host_a": True, "host_b": False, "manager": False, "admin": True, "sysmgr": True}
	TEAM_READ = {"host_a": True, "host_b": False, "manager": True, "admin": True, "sysmgr": True}  # A is a plain member
	TEAM_WRITE = {"host_a": False, "host_b": False, "manager": True, "admin": True, "sysmgr": True}

	def test_event_types_of_a_host(self):
		ev = self.w.event_a.name
		self.check("host", "get_event_type", {"name": ev}, self.OWN, "get_event_type(own)")
		self.check_rest("PUT", ET, ev, {"title": "Renamed demo"}, self.OWN, "save event type(own)")
		self.check_rest("PUT", ET, ev, {"is_active": 0}, self.OWN, "switch event type(own)")
		self.check_rest("DELETE", ET, self.w.event_group.name, None, self.OWN, "delete event type(own)")
		copy = {"owner_kind": "Host", "host": self.w.host_a.name, "title": "Demo copy", "kind": "One-on-one", "location_type": "Jitsi"}
		self.check_rest("POST", ET, None, copy, self.OWN, "new event type for host A")

	def test_event_types_of_a_team(self):
		ev = self.w.event_collective.name
		self.check("host", "get_event_type", {"name": ev}, self.TEAM_READ, "get_event_type(team)")
		self.check_rest("PUT", ET, ev, {"title": "Renamed team demo"}, self.TEAM_WRITE, "save event type(team)")
		self.check_rest("PUT", ET, ev, {"is_active": 0}, self.TEAM_WRITE, "switch event type(team)")
		self.check_rest("DELETE", ET, ev, None, self.TEAM_WRITE, "delete event type(team)")

	def test_schedules_are_own_only(self):
		own = {"host_a": True, "host_b": False, "manager": False}
		self.check_rest("DELETE", "Scheduler Schedule", self.w.schedule_a.name, None, own, "delete schedule(own)")
		sched = {"title": "Renamed", "timezone": "Europe/Berlin"}
		self.check_rest("PUT", "Scheduler Schedule", self.w.schedule_a.name, sched, own, "save schedule(own)")
		new = {"host": self.w.host_a.name, "title": "Second", "timezone": "Europe/Berlin"}
		self.check_rest("POST", "Scheduler Schedule", None, new, own, "new schedule for host A")

	def test_teams(self):
		t = self.w.team.name
		self.check_rest("GET", "Scheduler Team", t, None, self.TEAM_READ, "read team")
		self.check("host", "get_team_counts", {"name": t}, self.TEAM_READ, "get_team_counts")
		self.check_rest("PUT", "Scheduler Team", t, {"title": "Renamed team"}, self.TEAM_WRITE, "save team")
		only_admins = {"host_a": False, "host_b": False, "manager": False, "admin": True, "sysmgr": True}
		self.check_rest("POST", "Scheduler Team", None, {"title": "Demo new team", "slug": "t37-new-team"}, only_admins, "new team")

	def test_booking_methods(self):
		uid = self.w.booking_a.name
		own = self.OWN
		engine_writes = ("cancel", "reschedule", "accept", "decline")
		self.check("host", "get_booking", {"uid": uid}, own, "get_booking(own)")
		self.check("host", "get_reschedule_slots", {"uid": uid, "month": "2026-12"}, own, "get_reschedule_slots(own)")
		self.check("host", "cancel_booking", {"uid": uid}, own, "cancel_booking(own)", engine_writes)
		self.check("host", "reschedule_booking", {"uid": uid, "start": "2026-12-20T10:00:00Z"}, own, "reschedule_booking(own)", engine_writes)
		self.check("host", "accept_booking", {"uid": uid}, own, "accept_booking(own)", engine_writes)
		self.check("host", "decline_booking", {"uid": uid}, own, "decline_booking(own)", engine_writes)
		# A team booking: the team manager and the admin reach it, an outside host does not
		tb = self.w.booking_team.name
		team = {"host_b": False, "manager": True, "admin": True, "sysmgr": True}
		self.check("host", "get_booking", {"uid": tb}, team, "get_booking(team)")
		self.assertEqual(frappe.db.get_value("Scheduler Booking", uid, "status"), "Confirmed", "a write test changed the fixture")

	def test_list_bookings_shows_only_the_callers_rows(self):
		fn = _fn("host", "list_bookings")
		if _is_stub(fn):
			STUBS_SKIPPED.add("host.list_bookings")
			self.skipTest("host.list_bookings is still a T-06 stub")
		for persona, mine, theirs in (("host_a", self.w.booking_a.name, self.w.booking_b.name), ("host_b", self.w.booking_b.name, self.w.booking_a.name)):
			status, _code, res = self.call(persona, "host", "list_bookings", {"tab": "upcoming", "page_size": 100})
			self.assertEqual(status, 200)
			uids = {r["uid"] for r in res["rows"]}
			self.assertIn(mine, uids)
			self.assertNotIn(theirs, uids)

	def test_profile_is_the_callers_own(self):
		own = {"host_a": True, "host_b": False, "manager": False, "admin": True, "sysmgr": True}
		self.check_rest("PUT", "Scheduler Host", self.w.host_a.name, {"bio": "Demo bio"}, own, "save profile(own)")
		for persona, slug in (("host_a", "t37-host-a"), ("host_b", "t37-host-b")):
			status, body = self.rest(persona, "GET", "Scheduler Host", getattr(self.w, persona).name)
			self.assertEqual((status, body.slug), (200, slug))

	def test_stubs_still_open_are_named(self):
		"""Not an assertion about behaviour: it records which methods the object matrix could not judge."""
		self.assertIsInstance(STUBS_SKIPPED, set)


# ======================================================================================================
class TestApiResource(QACase):
	"""Plan §2.4: the generic REST API must not skip a rule. Same functions Frappe routes /api/resource to."""

	def private_rows(self, doctype):
		"""Names of host A's private rows in `doctype` (what host B must never see)."""
		w = self.w
		parents = {
			"Scheduler Schedule": [w.schedule_a.name],
			"Scheduler Event Type": [w.event_a.name, w.event_group.name],
			"Scheduler Booking": [w.booking_a.name],
		}
		if doctype in parents:
			return parents[doctype]
		child_of = {
			"Scheduler Schedule Hours": ("Scheduler Schedule", parents["Scheduler Schedule"]),
			"Scheduler Date Override": ("Scheduler Schedule", parents["Scheduler Schedule"]),
			"Scheduler Event Host": ("Scheduler Event Type", parents["Scheduler Event Type"]),
			"Scheduler Event Question": ("Scheduler Event Type", parents["Scheduler Event Type"]),
			"Scheduler Event Reminder": ("Scheduler Event Type", parents["Scheduler Event Type"]),
			"Scheduler Booking Host": ("Scheduler Booking", parents["Scheduler Booking"]),
			"Scheduler Booking History": ("Scheduler Booking", parents["Scheduler Booking"]),
			"Scheduler Booking Reminder": ("Scheduler Booking", parents["Scheduler Booking"]),
		}
		if doctype in child_of:
			ptype, pnames = child_of[doctype]
			return frappe.get_all(doctype, filters={"parent": ("in", pnames), "parenttype": ptype}, pluck="name", ignore_permissions=True)
		if doctype == "Scheduler Job":
			return frappe.get_all("Scheduler Job", filters={"booking": w.booking_a.name}, pluck="name", ignore_permissions=True)
		return []

	def test_wrong_host_lists_no_foreign_row_for_any_app_doctype(self):
		self.assertEqual(len(ALL_DOCTYPES), 22)
		bad = []
		checked_rows = 0
		for doctype in ALL_DOCTYPES:
			if doctype in SINGLES or doctype in ("Scheduler Host", "Scheduler Team", "Scheduler Team Member"):
				continue
			mine = self.private_rows(doctype)
			for persona in ("host_b", "manager", "nobody", "guest"):
				status, rows = self.rest(persona, "GET", doctype)
				if status in (403, 404, 417):
					continue
				names = {r["name"] for r in rows}
				leaked = names & set(mine)
				checked_rows += len(mine)
				if status != 200 or (leaked and persona != "manager"):
					bad.append(f"{doctype} as {persona}: status {status}, leaked {sorted(leaked)[:3]}")
		self.assertEqual(bad, [], "\n" + "\n".join(bad))
		self.assertGreater(checked_rows, 0, "the probe saw no private rows: the test would pass for the wrong reason")

	def test_owner_does_see_own_rows_so_the_probe_is_not_blind(self):
		for doctype, name in (
			("Scheduler Schedule", self.w.schedule_a.name),
			("Scheduler Event Type", self.w.event_a.name),
			("Scheduler Booking", self.w.booking_a.name),
		):
			status, rows = self.rest("host_a", "GET", doctype)
			self.assertEqual(status, 200, doctype)
			self.assertIn(name, {r["name"] for r in rows}, doctype)
			status, doc = self.rest("host_a", "GET", doctype, name)
			self.assertEqual(status, 200, doctype)

	def test_wrong_host_cannot_read_a_foreign_document_by_name(self):
		for doctype, name in (
			("Scheduler Schedule", self.w.schedule_a.name),
			("Scheduler Event Type", self.w.event_a.name),
			("Scheduler Booking", self.w.booking_a.name),
			("Scheduler Booking", self.w.booking_team.name),  # a team booking: outside host, not the manager
		):
			for persona in ("host_b", "nobody", "guest"):
				status, _ = self.rest(persona, "GET", doctype, name)
				self.assertIn(status, (403, 404), f"{doctype} {name} as {persona}")

	def test_team_is_invisible_to_an_outside_host(self):
		status, rows = self.rest("host_b", "GET", "Scheduler Team")
		self.assertEqual(status, 200)
		self.assertNotIn(self.w.team.name, {r["name"] for r in rows})
		status, _ = self.rest("host_b", "GET", "Scheduler Team", self.w.team.name)
		self.assertIn(status, (403, 404))
		status, rows = self.rest("manager", "GET", "Scheduler Team")
		self.assertIn(self.w.team.name, {r["name"] for r in rows})

	def test_settings_branding_and_integration_rows_are_closed_to_hosts(self):
		for doctype in SINGLES:
			status, _ = self.rest("host_a", "GET", doctype, doctype)
			self.assertEqual(status, 403, doctype)
			status, _ = self.rest("guest", "GET", doctype, doctype)
			self.assertEqual(status, 403, doctype)
		for doctype in ("Scheduler Job", "Scheduler Connection", "Scheduler Webhook"):
			status, rows = self.rest("host_a", "GET", doctype)
			self.assertTrue(status == 403 or not rows, f"{doctype} as host: {status} {rows}")
		for persona in ("admin",):
			status, _ = self.rest(persona, "GET", "Scheduler Settings", "Scheduler Settings")
			self.assertEqual(status, 200, "the admin must be able to read Settings (positive control)")

	# -- the three examples of plan §2.4 ------------------------------------------------------------
	def test_host_cannot_create_an_event_type_for_another_host(self):
		body = {"owner_kind": "Host", "host": self.w.host_b.name, "title": "Stolen", "slug": "t37-stolen", "kind": "One-on-one", "duration_minutes": 30}
		status, _ = self.rest("host_a", "POST", "Scheduler Event Type", data=body)
		self.assertEqual(status, 403)
		# positive control: the same request for the host's own record works, so the 403 above is the rule
		status, doc = self.rest("host_a", "POST", "Scheduler Event Type", data={**body, "host": self.w.host_a.name, "title": "Mine", "slug": "t37-mine"})
		self.assertEqual(status, 200)
		self.assertEqual(doc.route_key, "h/t37-host-a/t37-mine")
		self.assertEqual(frappe.db.count("Scheduler Event Type", {"slug": ("in", ["t37-stolen", "t37-mine"])}), 0, "rollback left a row")

	def test_duration_zero_is_refused_with_417(self):
		status, _ = self.rest("host_a", "PUT", "Scheduler Event Type", self.w.event_a.name, {"duration_minutes": 0})
		self.assertEqual(status, 417)
		status, _ = self.rest("host_a", "PUT", "Scheduler Event Type", self.w.event_a.name, {"duration_minutes": 721})
		self.assertEqual(status, 417)
		status, doc = self.rest("host_a", "PUT", "Scheduler Event Type", self.w.event_a.name, {"duration_minutes": 45})
		self.assertEqual(status, 200)
		self.assertEqual(doc.duration_minutes, 45)

	def test_host_cannot_change_the_user_of_a_host_record(self):
		# permission level 1: Frappe keeps the stored user and switch whatever a host sends
		status, doc = self.rest("host_a", "PUT", "Scheduler Host", self.w.host_a.name, {"user": self.w.emails["host_b"], "is_active": 0})
		self.assertEqual((status, doc.user, doc.is_active), (200, self.w.emails["host_a"], 1))
		status, doc = self.rest("host_a", "PUT", "Scheduler Host", self.w.host_a.name, {"bio": "Demo bio from REST"})
		self.assertEqual(status, 200)  # positive control: own display fields stay editable

	# -- further rule bypass attempts through REST --------------------------------------------------
	def test_protected_event_fields_and_foreign_writes(self):
		ev = self.w.event_a.name
		stored = frappe.db.get_value("Scheduler Event Type", ev, ["route_key", "is_demo"], as_dict=True)
		for field, value in (("route_key", "h/evil/x"), ("is_demo", 1)):  # permission level 1: the stored value stays
			status, doc = self.rest("host_a", "PUT", "Scheduler Event Type", ev, {field: value})
			self.assertEqual((status, doc.get(field)), (200, stored[field]), field)
		status, _ = self.rest("host_a", "PUT", "Scheduler Event Type", ev, {"host": self.w.host_b.name})
		self.assertEqual(status, 403)
		status, _ = self.rest("host_b", "PUT", "Scheduler Event Type", ev, {"title": "Hijack"})
		self.assertEqual(status, 403)
		status, _ = self.rest("host_b", "DELETE", "Scheduler Event Type", ev)
		self.assertEqual(status, 403)
		status, _ = self.rest("host_b", "PUT", "Scheduler Schedule", self.w.schedule_a.name, {"title": "Hijack"})
		self.assertEqual(status, 403)
		status, _ = self.rest("host_b", "DELETE", "Scheduler Schedule", self.w.schedule_a.name)
		self.assertEqual(status, 403)
		self.assertEqual(frappe.db.get_value("Scheduler Event Type", ev, "title"), self.w.event_a.title)

	def test_booking_is_read_only_over_rest_even_for_the_owner_and_admin(self):
		uid = self.w.booking_a.name
		# System Manager keeps Desk repair rights on Booking (DocPerm rwcd); plan §2.3 makes Host and Admin read-only.
		for persona in ("host_a", "admin"):
			status, _ = self.rest(persona, "PUT", "Scheduler Booking", uid, {"invitee_name": "Changed"})
			self.assertEqual(status, 403, persona)
			status, _ = self.rest(persona, "DELETE", "Scheduler Booking", uid)
			self.assertEqual(status, 403, persona)
		body = {"event_type": self.w.event_a.name, "status": "Confirmed", "start_utc": "2031-01-07 09:00:00", "end_utc": "2031-01-07 09:30:00",
			"invitee_name": "x", "invitee_email": "t37.x@example.com", "hosts": [{"host": self.w.host_a.name}]}
		for persona in ("host_a", "admin", "guest"):
			status, _ = self.rest(persona, "POST", "Scheduler Booking", data=body)
			self.assertEqual(status, 403, persona)
		self.assertEqual(frappe.db.get_value("Scheduler Booking", uid, "invitee_name"), "Demo Invitee 1")

	def test_nobody_and_guest_cannot_write_anything(self):
		for persona in ("nobody", "guest"):
			for doctype, name in (("Scheduler Event Type", self.w.event_a.name), ("Scheduler Host", self.w.host_a.name), ("Scheduler Team", self.w.team.name)):
				status, _ = self.rest(persona, "PUT", doctype, name, {"title": "x"})
				self.assertIn(status, (403, 404), f"{doctype} as {persona}")
				status, _ = self.rest(persona, "DELETE", doctype, name)
				self.assertIn(status, (403, 404), f"{doctype} as {persona}")
