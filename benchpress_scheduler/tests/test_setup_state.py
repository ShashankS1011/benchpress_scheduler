"""T-06 (UI redesign): the methods of plan 40 §3.1 and §3.2, their roles and their frozen shapes. The resend of
§3.3 is Frappe's resend_invitation since the move to User Invitation (tests/test_invite_states.py).

Run: bench --site scheduler.localhost run-tests --app benchpress_scheduler --module benchpress_scheduler.tests.test_setup_state

  host.get_setup_state     GET   Scheduler Host or Admin
  admin.list_invite_states GET   Scheduler Admin

T-06 froze the shapes (TestSetupStateContract). T-18 computes get_setup_state for real: TestSetupStateRules checks
each rule of plan 40 §2.2, `waiting_on`, and the leak rules as host, admin, Guest and no-role. T-19 computes the
invite methods for real (their rules are in tests/test_invite_states.py); the shape checks here stay.
The leak rule of plan 40 §1 D-30 is checked for every caller: no `admins` key, no admin name, address or
count, and `workspace` is None for a host."""

import importlib
import inspect
from types import SimpleNamespace

import frappe
from frappe.tests import IntegrationTestCase

NOROLE = "t06s.norole@example.com"
HOST = "t06s.host@example.com"
ADMIN = "t06s.admin@example.com"
SYSMGR = "t06s.sysmgr@example.com"
USERS = {NOROLE: [], HOST: ["Scheduler Host"], ADMIN: ["Scheduler Admin"], SYSMGR: ["System Manager"]}

METHODS = {
	# (module, name): (verbs, roles label, sample args)
	("host", "get_setup_state"): (["GET"], "HA", {}),
	("admin", "list_invite_states"): (["GET"], "A", {}),
}
STEP_KEYS = ["email", "integrations", "branding", "people", "teams"]
STEP_FIELDS = {"key", "done", "required", "by", "can_do", "detail"}


def _fn(module, name):
	return getattr(importlib.import_module(f"benchpress_scheduler.api.{module}"), name)


def _make_user(email, roles):
	if frappe.db.exists("User", email):
		frappe.delete_doc("User", email, force=True, ignore_permissions=True, delete_permanently=True)
	user = frappe.get_doc(
		{
			"doctype": "User",
			"email": email,
			"first_name": "T06S",
			"send_welcome_email": 0,
			"enabled": 1,
			"roles": [{"role": r} for r in roles],
		}
	)
	user.flags.ignore_permissions = True
	user.insert()


class TestSetupStateContract(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		for email, roles in USERS.items():
			_make_user(email, roles)
		frappe.db.commit()  # nosemgrep - the users must exist across set_user calls; removed in tearDownClass

	@classmethod
	def tearDownClass(cls):
		frappe.set_user("Administrator")
		frappe.db.rollback()
		for email in USERS:
			if frappe.db.exists("User", email):
				frappe.delete_doc("User", email, force=True, ignore_permissions=True, delete_permanently=True)
		frappe.db.commit()  # nosemgrep
		super().tearDownClass()

	def tearDown(self):
		frappe.db.rollback()
		frappe.set_user("Administrator")

	def _call(self, user, module, name, args=None):
		"""(status, sched_error code, result) as `user`."""
		frappe.set_user(user)
		frappe.local.response = frappe._dict(docs=[])
		try:
			return 200, None, _fn(module, name)(**(args if args is not None else METHODS[(module, name)][2]))
		except Exception as exc:  # noqa: BLE001 - every refusal carries a status
			code = (frappe.local.response or {}).get("sched_error", {}).get("code")
			return int(getattr(exc, "http_status_code", 500) or 500), code, None
		finally:
			frappe.set_user("Administrator")

	# -- verbs and signatures -------------------------------------------------------------------------
	def test_whitelisted_with_exact_verbs_and_type_hints(self):
		for (module, name), (verbs, _who, _args) in METHODS.items():
			fn = _fn(module, name)
			self.assertIn(fn, frappe.whitelisted, name)
			self.assertNotIn(fn, frappe.guest_methods, name)
			actual = [v for v in frappe.allowed_http_methods_for_whitelisted_func[fn] if v != "QUERY"]
			self.assertEqual(actual, verbs, name)
			for p in inspect.signature(fn).parameters.values():
				self.assertIsNot(p.annotation, inspect.Parameter.empty, f"{name}({p.name})")

	def test_every_method_is_in_the_contract_spec(self):
		from benchpress_scheduler.tests.contract_spec import SPEC

		rows = {(m, n): (list(v), who, sig, a) for m, n, v, who, sig, a in SPEC}
		self.assertEqual(rows[("host", "get_setup_state")], (["GET"], "HA", "", {}))
		self.assertEqual(rows[("admin", "list_invite_states")], (["GET"], "A", "", {}))
		self.assertNotIn(("admin", "resend_invite"), rows)

	# -- roles: 403 for Guest and no-role on both, for a host on the admin method ------------
	def test_guest_gets_403_from_all_three(self):
		for module, name in METHODS:
			self.assertEqual(self._call("Guest", module, name)[:2], (403, "FORBIDDEN"), name)

	def test_user_without_a_scheduler_role_gets_403_from_all_three(self):
		for module, name in METHODS:
			self.assertEqual(self._call(NOROLE, module, name)[:2], (403, "FORBIDDEN"), name)

	def test_host_gets_403_from_the_admin_methods_and_reads_the_setup_state(self):
		self.assertEqual(self._call(HOST, "admin", "list_invite_states")[:2], (403, "FORBIDDEN"))
		status, _code, result = self._call(HOST, "host", "get_setup_state")
		self.assertEqual(status, 200)
		self.assertIsNone(result["workspace"])

	def test_admin_and_system_manager_pass_all_three(self):
		for user in (ADMIN, SYSMGR, "Administrator"):
			for module, name in METHODS:
				status, code, _ = self._call(user, module, name)
				self.assertNotEqual((status, code), (403, "FORBIDDEN"), f"{name} as {user}")

	# -- shapes (plan 40 §3.1 to §3.3) -----------------------------------------------------------------
	def test_setup_state_shape_for_a_host(self):
		_s, _c, result = self._call(HOST, "host", "get_setup_state")
		self.assertEqual(set(result), {"waiting_on", "workspace"})
		self.assertIsNone(result["workspace"])
		for row in result["waiting_on"]:
			self.assertEqual(set(row), {"key", "by"})
			self.assertIn(row["key"], ("email", "calendar_keys", "mail_failed"))
			self.assertIn(row["by"], ("system_manager", "scheduler_admin"))

	def test_setup_state_shape_for_an_admin(self):
		_s, _c, result = self._call(ADMIN, "host", "get_setup_state")
		self.assertEqual(set(result), {"waiting_on", "workspace"})
		ws = result["workspace"]
		self.assertEqual(set(ws), {"ready", "steps"})
		self.assertIsInstance(ws["ready"], bool)
		self.assertEqual([s["key"] for s in ws["steps"]], STEP_KEYS)
		for step in ws["steps"]:
			self.assertEqual(set(step), STEP_FIELDS, step["key"])
			self.assertIn(step["by"], ("system_manager", "scheduler_admin"))
			self.assertIsInstance(step["detail"], dict)
		by = {s["key"]: s["by"] for s in ws["steps"]}
		self.assertEqual(by, {"email": "system_manager", "integrations": "system_manager", "branding": "scheduler_admin", "people": "scheduler_admin", "teams": "scheduler_admin"})
		required = {s["key"]: s["required"] for s in ws["steps"]}
		self.assertEqual(required, {"email": True, "integrations": False, "branding": True, "people": True, "teams": False})

	def test_no_admin_is_named_or_counted_to_anyone(self):
		"""D-30: one shape for every caller, no `admins` key and no admin identity anywhere in the answer."""
		for user in (HOST, ADMIN, SYSMGR, "Administrator"):
			_s, _c, result = self._call(user, "host", "get_setup_state")
			self.assertNotIn("admins", result, user)
			text = frappe.as_json(result)
			for needle in ("admins", ADMIN, SYSMGR, "Demo Admin", "Arjun Rao", "demo.admin@", "T06S"):
				self.assertNotIn(needle, text, f"{needle!r} in the answer for {user}")
		_s, _c, host_answer = self._call(HOST, "host", "get_setup_state")
		self.assertNotIn("@", frappe.as_json(host_answer))  # no address of any kind goes to a host

	def test_email_account_name_goes_to_admins_only(self):
		_s, _c, host_answer = self._call(HOST, "host", "get_setup_state")
		self.assertNotIn("account", frappe.as_json(host_answer))

	def test_invite_states_shape(self):
		_s, _c, rows = self._call(ADMIN, "admin", "list_invite_states")
		self.assertIsInstance(rows, list)
		for row in rows:
			self.assertEqual(set(row), {"name", "signed_in", "invited_at", "can_resend", "invitation"})
			self.assertIn(row["signed_in"], (0, 1))
			self.assertIn(row["can_resend"], (0, 1))
			if row["signed_in"]:
				self.assertIsNone(row["invited_at"])


# ======================================================================================================
# T-18: the rules of plan 40 §2.2 computed for real, `waiting_on`, and the leak rules (D-30, NF-SEC-04).
# ======================================================================================================

from unittest.mock import patch  # noqa: E402

from benchpress_scheduler.api import _setup  # noqa: E402

R_ADMIN = "t18s.admin@example.com"
R_HOST = "t18s.host@example.com"
R_NOROLE = "t18s.norole@example.com"
R_USERS = {R_ADMIN: ["Scheduler Admin"], R_HOST: ["Scheduler Host"], R_NOROLE: []}
DEMO_HOST1 = "demo.host1@example.com"
DEMO_ADMIN = "demo.admin@example.com"
STEP_DETAIL_KEYS = {
	"email": {"account"},
	"integrations": {"google", "zoho"},
	"branding": set(),
	"people": {"hosts", "invited"},
	"teams": {"teams"},
}
# Every key the answer may hold, at any depth. Anything else (an `admins` key, an admin count) fails the leak test.
ALLOWED_KEYS = {
	"waiting_on", "workspace", "key", "by", "ready", "steps", "done", "required", "can_do", "detail",
	"account", "google", "zoho", "hosts", "invited", "teams",
}
SM = "system_manager"
SA = "scheduler_admin"


def _keys(value) -> set:
	out = set()
	if isinstance(value, dict):
		for k, v in value.items():
			out.add(k)
			out |= _keys(v)
	elif isinstance(value, list):
		for v in value:
			out |= _keys(v)
	return out


def _admin_identities() -> list[str]:
	"""Names and addresses of every enabled user holding Scheduler Admin or System Manager (what must never leak)."""
	users = set(
		frappe.get_all(
			"Has Role",
			filters={"role": ("in", ["Scheduler Admin", "System Manager"]), "parenttype": "User"},
			pluck="parent",
		)
	)
	users.discard("Administrator")
	out = []
	for row in frappe.get_all("User", filters={"name": ("in", list(users) or [""])}, fields=["name", "full_name"]):
		out.append(row.name)
		if row.full_name:
			out.append(row.full_name)
	return out


def _clear_branding():
	frappe.clear_document_cache("Scheduler Branding", "Scheduler Branding")


class TestSetupStateRules(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		for email, roles in R_USERS.items():
			_make_user(email, roles)
		frappe.db.commit()  # nosemgrep - the users must exist across set_user calls; removed in tearDownClass

	@classmethod
	def tearDownClass(cls):
		frappe.set_user("Administrator")
		frappe.db.rollback()
		for email in R_USERS:
			if frappe.db.exists("User", email):
				frappe.delete_doc("User", email, force=True, ignore_permissions=True, delete_permanently=True)
		frappe.db.commit()  # nosemgrep
		_clear_branding()
		super().tearDownClass()

	def setUp(self):
		frappe.set_user("Administrator")
		_clear_branding()

	def tearDown(self):
		frappe.db.rollback()
		_clear_branding()
		frappe.set_user("Administrator")

	# -- helpers --------------------------------------------------------------------------------------
	def _state(self, user):
		frappe.set_user(user)
		frappe.local.response = frappe._dict(docs=[])
		try:
			return _fn("host", "get_setup_state")()
		finally:
			frappe.set_user("Administrator")

	def _steps(self, user=R_ADMIN):
		return {s["key"]: s for s in self._state(user)["workspace"]["steps"]}

	def _waiting(self, user=R_HOST):
		return {w["key"]: w["by"] for w in self._state(user)["waiting_on"]}

	def _branding(self, **values):
		base = {"organisation_name": "Benchpress Scheduler", "logo": "", "primary_color": "#0F766E"}
		base.update(values)
		frappe.db.set_single_value("Scheduler Branding", base)
		_clear_branding()

	def _host_profile(self, user=R_HOST, slug="t18s-host"):
		from benchpress_scheduler.tests.factory import make_host

		return make_host(user, slug).name

	def _all_hosts_inactive(self):
		frappe.db.set_value("Scheduler Host", {"is_active": 1}, "is_active", 0, update_modified=False)

	def _all_teams_inactive(self):
		frappe.db.set_value("Scheduler Team", {"is_active": 1}, "is_active", 0, update_modified=False)

	# -- shape: §3.1 exactly ------------------------------------------------------------------------
	def test_steps_in_fixed_order_with_the_fields_of_plan_3_1(self):
		for user in (R_ADMIN, "Administrator"):
			ws = self._state(user)["workspace"]
			self.assertEqual([s["key"] for s in ws["steps"]], STEP_KEYS, user)
			for step in ws["steps"]:
				self.assertEqual(set(step), STEP_FIELDS)
				self.assertIsInstance(step["done"], bool)
				self.assertIsInstance(step["required"], bool)
				self.assertIsInstance(step["can_do"], bool)
				self.assertEqual(set(step["detail"]), STEP_DETAIL_KEYS[step["key"]], step["key"])
			steps = {s["key"]: s for s in ws["steps"]}
			self.assertIsInstance(steps["email"]["detail"]["account"], str)
			self.assertIsInstance(steps["integrations"]["detail"]["google"], bool)
			self.assertIsInstance(steps["integrations"]["detail"]["zoho"], bool)
			for key, field in (("people", "hosts"), ("people", "invited"), ("teams", "teams")):
				self.assertIsInstance(steps[key]["detail"][field], int)

	def test_workspace_is_null_for_a_host_and_given_to_admins(self):
		self.assertIsNone(self._state(R_HOST)["workspace"])
		for user in (R_ADMIN, "Administrator"):
			self.assertIsInstance(self._state(user)["workspace"], dict, user)

	def test_can_do_is_staff_for_email_and_integrations_and_admin_for_the_rest(self):
		admin = self._steps(R_ADMIN)
		self.assertEqual({k: s["can_do"] for k, s in admin.items()},
			{"email": False, "integrations": False, "branding": True, "people": True, "teams": True})
		staff = self._steps("Administrator")
		self.assertTrue(all(s["can_do"] for s in staff.values()))

	# -- §2.2 rule: email ---------------------------------------------------------------------------
	def test_email_done_follows_email_ready(self):
		from benchpress_scheduler.api._common import email_ready

		self.assertEqual(self._steps()["email"]["done"], email_ready())
		with patch.object(_setup, "email_ready", return_value=False):
			step = self._steps()["email"]
			self.assertFalse(step["done"])
			self.assertEqual(step["detail"], {"account": ""})
			self.assertEqual(self._waiting().get("email"), SM)
		with patch.object(_setup, "email_ready", return_value=True):
			self.assertTrue(self._steps()["email"]["done"])
			self.assertNotIn("email", self._waiting())

	def test_email_account_name_is_the_stored_default_outgoing_account(self):
		from benchpress_scheduler.api._common import email_ready

		if not email_ready():
			self.skipTest("no outgoing Email Account on this site")
		account = self._steps()["email"]["detail"]["account"]
		self.assertTrue(account)
		self.assertTrue(frappe.db.exists("Email Account", account))

	# -- §2.2 rule: integrations --------------------------------------------------------------------
	def test_integrations_done_with_a_google_or_zoho_client_and_never_required(self):
		from benchpress_scheduler.integrations.state import google_client_configured, zoho_client_configured

		real = self._steps()["integrations"]
		self.assertEqual(real["done"], google_client_configured() or zoho_client_configured())
		for google, zoho in ((False, False), (True, False), (False, True), (True, True)):
			with patch.object(_setup, "google_client_configured", return_value=google), patch.object(
				_setup, "zoho_client_configured", return_value=zoho
			):
				step = self._steps()["integrations"]
				self.assertEqual(step["done"], google or zoho, (google, zoho))
				self.assertFalse(step["required"])
				self.assertEqual(step["detail"], {"google": google, "zoho": zoho})
				waiting = self._waiting()
				if google or zoho:
					self.assertNotIn("calendar_keys", waiting)
				else:
					self.assertEqual(waiting.get("calendar_keys"), SM)

	def test_integrations_not_done_does_not_block_ready(self):
		self._branding(organisation_name="Example Clinic Group")
		self._host_profile()
		with patch.object(_setup, "email_ready", return_value=True), patch.object(
			_setup, "google_client_configured", return_value=False
		), patch.object(_setup, "zoho_client_configured", return_value=False):
			self.assertTrue(self._state(R_ADMIN)["workspace"]["ready"])

	# -- §2.2 rule: branding ------------------------------------------------------------------------
	def test_branding_done_when_the_name_differs_or_a_logo_is_set_colour_ignored(self):
		self._branding()
		self.assertFalse(self._steps()["branding"]["done"], "default name, no logo")
		self._branding(primary_color="#123456")
		self.assertFalse(self._steps()["branding"]["done"], "a colour alone does not count")
		self._branding(organisation_name="Example Clinic Group")
		self.assertTrue(self._steps()["branding"]["done"], "own name")
		self._branding(logo="/files/example-logo.png")
		self.assertTrue(self._steps()["branding"]["done"], "default name with a logo")
		step = self._steps()["branding"]
		self.assertTrue(step["required"])
		self.assertEqual(step["detail"], {})

	# -- §2.2 rule: people --------------------------------------------------------------------------
	def test_people_done_with_at_least_one_active_host(self):
		self._all_hosts_inactive()
		step = self._steps()["people"]
		self.assertFalse(step["done"])
		self.assertEqual(step["detail"], {"hosts": 0, "invited": 0})
		self.assertTrue(step["required"])
		self._host_profile()
		step = self._steps()["people"]
		self.assertTrue(step["done"])
		self.assertEqual(step["detail"]["hosts"], 1)

	def test_people_hosts_and_invited_counts(self):
		self._host_profile()
		step = self._steps()["people"]
		self.assertEqual(step["detail"]["hosts"], frappe.db.count("Scheduler Host", {"is_active": 1}))
		users = frappe.get_all("Scheduler Host", filters={"is_active": 1}, pluck="user")
		never = frappe.db.count("User", {"name": ("in", users), "last_login": ("is", "not set")})
		self.assertEqual(step["detail"]["invited"], never)
		self.assertGreaterEqual(never, 1)  # the host made here has never signed in
		frappe.db.set_value("User", R_HOST, "last_login", frappe.utils.now(), update_modified=False)
		self.assertEqual(self._steps()["people"]["detail"]["invited"], never - 1)

	# -- §2.2 rule: teams ---------------------------------------------------------------------------
	def test_teams_done_with_at_least_one_active_team_and_not_required(self):
		from benchpress_scheduler.tests.factory import make_team

		self._all_teams_inactive()
		step = self._steps()["teams"]
		self.assertFalse(step["done"])
		self.assertFalse(step["required"])
		self.assertEqual(step["detail"], {"teams": 0})
		make_team("T18 Example Team", "t18s-team", [(self._host_profile(), True)])
		step = self._steps()["teams"]
		self.assertTrue(step["done"])
		self.assertEqual(step["detail"], {"teams": 1})

	# -- §2.2 rule: ready -----------------------------------------------------------------------------
	def test_ready_is_true_when_every_required_step_is_done(self):
		self._branding(organisation_name="Example Clinic Group")
		self._host_profile()
		self._all_teams_inactive()  # teams is not required
		with patch.object(_setup, "google_client_configured", return_value=False), patch.object(
			_setup, "zoho_client_configured", return_value=False
		):
			with patch.object(_setup, "email_ready", return_value=True):
				ws = self._state(R_ADMIN)["workspace"]
				self.assertTrue(ws["ready"])
				self.assertEqual(ws["ready"], all(s["done"] for s in ws["steps"] if s["required"]))
			with patch.object(_setup, "email_ready", return_value=False):
				self.assertFalse(self._state(R_ADMIN)["workspace"]["ready"], "email missing")
			with patch.object(_setup, "email_ready", return_value=True):
				self._branding()
				self.assertFalse(self._state(R_ADMIN)["workspace"]["ready"], "branding missing")
				self._branding(organisation_name="Example Clinic Group")
				self._all_hosts_inactive()
				self.assertFalse(self._state(R_ADMIN)["workspace"]["ready"], "no active host")

	# -- waiting_on -----------------------------------------------------------------------------------
	def test_waiting_on_lists_every_gap_with_by(self):
		host = self._host_profile()
		calls = []

		def failed(h=None, now=None):
			calls.append(h)
			return 2 if h == host else 0

		with patch.object(_setup, "email_ready", return_value=False), patch.object(
			_setup, "google_client_configured", return_value=False
		), patch.object(_setup, "zoho_client_configured", return_value=False), patch.object(
			_setup, "failed_mail", side_effect=failed
		):
			answer = self._state(R_HOST)
		self.assertEqual(
			answer["waiting_on"],
			[{"key": "email", "by": SM}, {"key": "calendar_keys", "by": SM}, {"key": "mail_failed", "by": SA}],
		)
		self.assertEqual(calls, [host], "failed mail is counted on the caller's own bookings only")

	def test_waiting_on_is_empty_when_nothing_is_missing(self):
		self._host_profile()
		with patch.object(_setup, "email_ready", return_value=True), patch.object(
			_setup, "google_client_configured", return_value=True
		), patch.object(_setup, "failed_mail", return_value=0):
			self.assertEqual(self._state(R_HOST)["waiting_on"], [])

	def test_mail_failed_uses_the_dashboard_rule(self):
		from benchpress_scheduler.jobs import health

		host = self._host_profile()
		self.assertEqual(health.failed_mail(host), 0)  # a new host has no failed mail
		self.assertNotIn("mail_failed", self._waiting())
		self.assertIs(_setup.failed_mail, health.failed_mail)

	def test_no_mail_failed_for_a_user_without_a_host_profile(self):
		with patch.object(_setup, "failed_mail", return_value=5) as failed:
			self.assertNotIn("mail_failed", self._waiting(R_HOST))  # R_HOST has no profile in this test
			failed.assert_not_called()

	# -- leaks: host, admin, Guest, no-role (NF-SEC-04, D-30) ---------------------------------------------
	def _assert_no_leak(self, answer, user, host_side):
		self.assertNotIn("admins", answer, user)
		extra = _keys(answer) - ALLOWED_KEYS
		self.assertFalse(extra, f"unexpected keys for {user}: {extra}")
		text = frappe.as_json(answer)
		for needle in _admin_identities() + [R_ADMIN, "Demo Admin", "Arjun Rao", DEMO_ADMIN, "Administrator"]:
			self.assertNotIn(needle, text, f"{needle!r} in the answer for {user}")
		if host_side:
			self.assertIsNone(answer["workspace"])
			self.assertNotIn("@", text)
			self.assertNotIn("account", text)
			for account in frappe.get_all("Email Account", pluck="name"):
				self.assertNotIn(account, text, f"Email Account name in the answer for {user}")

	def test_no_leak_to_a_host_with_every_gap_open(self):
		host = self._host_profile()
		with patch.object(_setup, "email_ready", return_value=False), patch.object(
			_setup, "failed_mail", side_effect=lambda h=None, now=None: 1 if h == host else 0
		):
			self._assert_no_leak(self._state(R_HOST), R_HOST, host_side=True)
		self._assert_no_leak(self._state(R_HOST), R_HOST, host_side=True)

	def test_no_leak_to_an_admin(self):
		for user in (R_ADMIN, "Administrator"):
			self._assert_no_leak(self._state(user), user, host_side=False)

	def test_guest_and_no_role_get_nothing(self):
		for user in ("Guest", R_NOROLE):
			frappe.set_user(user)
			frappe.local.response = frappe._dict(docs=[])
			try:
				with self.assertRaises(frappe.PermissionError):
					_fn("host", "get_setup_state")()
				self.assertEqual(frappe.local.response.get("sched_error", {}).get("code"), "FORBIDDEN")
				self.assertNotIn("message", frappe.local.response)
			finally:
				frappe.set_user("Administrator")

	def test_demo_host1_gets_waiting_on_and_workspace_only_and_no_admin(self):
		"""Acceptance (T-18): as demo.host1, the key set is exactly waiting_on and workspace, and the serialised
		answer names no admin. Runs on a site with the demo loaded (scheduler.localhost)."""
		if not frappe.db.exists("User", DEMO_HOST1):
			self.skipTest("demo data not loaded on this site")
		answer = self._state(DEMO_HOST1)
		self.assertEqual(set(answer), {"waiting_on", "workspace"})
		self.assertIsNone(answer["workspace"])
		text = frappe.as_json(answer)
		self.assertNotIn("Demo Admin", text)
		self.assertNotIn("Arjun Rao", text)
		self.assertNotIn(DEMO_ADMIN, text)
		self._assert_no_leak(answer, DEMO_HOST1, host_side=True)

	# -- read-only ------------------------------------------------------------------------------------
	def test_the_method_writes_nothing(self):
		def snapshot():
			return (
				frappe.db.count("Scheduler Host"),
				frappe.db.count("Scheduler Team"),
				frappe.db.sql("select count(*), max(value) from `tabSingles` where doctype='Scheduler Branding'"),
			)

		before = snapshot()
		with patch.object(frappe.db, "commit") as commit:
			for user in (R_HOST, R_ADMIN, "Administrator"):
				self._state(user)
		commit.assert_not_called()
		self.assertEqual(before, snapshot())
