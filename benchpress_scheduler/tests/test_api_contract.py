"""T-06: the API contract of plan §3 (names, signatures, verbs, roles, guest surface, limits).

Run: bench --site scheduler.localhost run-tests --app benchpress_scheduler --module benchpress_scheduler.tests.test_api_contract
"""

import ast
import importlib
import inspect
import pathlib
import re
from types import SimpleNamespace
from unittest import mock

import frappe
from frappe.tests import IntegrationTestCase

from benchpress_scheduler.engine import ratelimit
from benchpress_scheduler.tests.contract_spec import GUEST_LIMITS, SPEC, TOKEN

APP_DIR = pathlib.Path(__file__).resolve().parent.parent
API_DIR = APP_DIR / "api"
NOROLE = "t06.norole@example.com"
HOST = "t06.hostonly@example.com"
ADMIN = "t06.admin@example.com"
INVITED = "demo.host2@example.com"  # made by an older contract run (admin.invite_host, retired); removed if found


def _fn(module, name):
	return getattr(importlib.import_module(f"benchpress_scheduler.api.{module}"), name)


def _make_user(email, roles):
	if frappe.db.exists("User", email):
		frappe.delete_doc("User", email, force=True, ignore_permissions=True)
	user = frappe.get_doc(
		{
			"doctype": "User",
			"email": email,
			"first_name": "T06",
			"send_welcome_email": 0,
			"enabled": 1,
			"roles": [{"role": r} for r in roles],
		}
	)
	user.flags.ignore_permissions = True
	user.insert()
	return email


def _is_rate_limit_wrapper(fn):
	code = getattr(fn, "__code__", None)
	return bool(code) and "rate_limit.<locals>.ratelimit_decorator.<locals>.wrapper" in code.co_qualname


def _layers(fn):
	out = []
	while fn is not None:
		if _is_rate_limit_wrapper(fn):
			out.append(inspect.getclosurevars(fn).nonlocals)
		fn = getattr(fn, "__wrapped__", None)
	return out


GOOGLE_FIELDS = ("enable", "client_id", "client_secret")
ZOHO_FIELDS = ("zoho_dc", "zoho_client_id", "zoho_client_secret")
# Frappe's own guest-allowed endpoints that this app replaces (hooks.py override_whitelisted_methods): not part of the
# app's API, they keep Frappe's guest behaviour (a guest is sent to /login and back).
FRAPPE_OVERRIDES = (("oauth", "connected_app_callback"),)
CONNECTED_APP_NAMES = ("benchpress-scheduler-gmail", "benchpress-scheduler-calendar")


def _snapshot_clients():
	"""The OAuth client settings as they are now (the contract samples save fake ones)."""

	def grab(doctype, fields):
		doc = frappe.get_doc(doctype)
		out = {}
		for f in fields:
			df = doc.meta.get_field(f)
			out[f] = doc.get_password(f, raise_exception=False) if df.fieldtype == "Password" else doc.get(f)
		return out

	return {
		"google": grab("Google Settings", GOOGLE_FIELDS),
		"zoho": grab("Scheduler Integration Settings", ZOHO_FIELDS),
		"apps": {name for name in CONNECTED_APP_NAMES if frappe.db.exists("Connected App", name)},
	}


def _restore_clients(snap):
	for doctype, key in (("Google Settings", "google"), ("Scheduler Integration Settings", "zoho")):
		doc = frappe.get_doc(doctype)
		for f, v in snap[key].items():
			doc.set(f, v)
		doc.flags.ignore_permissions = True
		doc.save()
	for name in CONNECTED_APP_NAMES:
		if name not in snap["apps"] and frappe.db.exists("Connected App", name):
			frappe.delete_doc("Connected App", name, force=True, ignore_permissions=True, delete_permanently=True)


class TestApiContract(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls.clients_before = _snapshot_clients()
		cls.invited_before = bool(frappe.db.exists("User", INVITED))
		_make_user(NOROLE, [])
		_make_user(HOST, ["Scheduler Host"])
		_make_user(ADMIN, ["Scheduler Admin"])

	@classmethod
	def tearDownClass(cls):
		frappe.set_user("Administrator")
		frappe.db.rollback()
		users = (NOROLE, HOST, ADMIN) if cls.invited_before else (NOROLE, HOST, ADMIN, INVITED)
		# the contract calls commit (save_webhook, host and job rows), so the rows must be removed for real
		for name in frappe.get_all("Scheduler Webhook", filters={"owner": ("in", users)}, pluck="name"):
			frappe.delete_doc("Scheduler Webhook", name, force=True, ignore_permissions=True, delete_permanently=True)
		for name in frappe.get_all("Scheduler Host", filters={"user": ("in", users)}, pluck="name"):
			for job in frappe.get_all("Scheduler Job", filters={"host": name}, pluck="name"):
				frappe.delete_doc("Scheduler Job", job, force=True, ignore_permissions=True, delete_permanently=True)
			frappe.delete_doc("Scheduler Host", name, force=True, ignore_permissions=True, delete_permanently=True)
		for email in users:
			if frappe.db.exists("User", email):
				frappe.delete_doc("User", email, force=True, ignore_permissions=True, delete_permanently=True)
		if not cls.invited_before:
			for q in frappe.get_all("Email Queue Recipient", filters={"recipient": INVITED}, pluck="parent"):
				if frappe.db.exists("Email Queue", q):
					frappe.delete_doc("Email Queue", q, force=True, ignore_permissions=True, delete_permanently=True)
		_restore_clients(cls.clients_before)
		frappe.db.commit()  # nosemgrep
		super().tearDownClass()

	def tearDown(self):
		frappe.set_user("Administrator")

	# -- names, arguments, type hints, verbs ---------------------------------------------------------
	def test_every_method_exists_with_exact_signature(self):
		for module, name, _verbs, _who, sig, _args in SPEC:
			fn = _fn(module, name)
			self.assertEqual(str(inspect.signature(fn)), f"({sig})", f"{module}.{name}")
			for p in inspect.signature(fn).parameters.values():
				self.assertIsNot(p.annotation, inspect.Parameter.empty, f"{module}.{name}({p.name}) has no type hint")

	def test_every_method_is_whitelisted_with_the_documented_verbs(self):
		for module, name, verbs, _who, _sig, _args in SPEC:
			fn = _fn(module, name)
			self.assertIn(fn, frappe.whitelisted, f"{module}.{name}")
			actual = list(frappe.allowed_http_methods_for_whitelisted_func[fn])
			if "GET" in verbs and "GET" in actual:
				actual = [v for v in actual if v != "QUERY"]  # newer Frappe 16 adds QUERY wherever GET is allowed
			self.assertEqual(actual, list(verbs), f"{module}.{name}")

	def test_no_undocumented_whitelisted_method_in_api_modules(self):
		documented = {(m, n) for m, n, *_ in SPEC} | set(FRAPPE_OVERRIDES)
		for module in ("public", "host", "admin", "integrations", "oauth"):
			mod = importlib.import_module(f"benchpress_scheduler.api.{module}")
			for name, obj in vars(mod).items():
				if inspect.isfunction(obj) and obj in frappe.whitelisted and getattr(obj, "__module__", "") == mod.__name__:
					self.assertIn((module, name), documented, f"{module}.{name} is not in the contract")

	def test_write_methods_refuse_get(self):
		for module, name, verbs, _who, _sig, _args in SPEC:
			fn = _fn(module, name)
			if "GET" in verbs:
				continue
			frappe.local.request = SimpleNamespace(method="GET")
			try:
				with self.assertRaises(frappe.PermissionError, msg=f"{module}.{name} accepted GET"):
					frappe.handler.is_valid_http_method(fn)
			finally:
				frappe.local.request = None

	def test_read_methods_accept_get(self):
		for module, name, verbs, *_ in SPEC:
			if "GET" not in verbs:
				continue
			frappe.local.request = SimpleNamespace(method="GET")
			try:
				frappe.handler.is_valid_http_method(_fn(module, name))
			finally:
				frappe.local.request = None

	# -- roles -----------------------------------------------------------------------------------------
	def test_role_check_is_the_first_statement(self):
		for module in ("host", "admin", "integrations", "oauth"):
			tree = ast.parse((API_DIR / f"{module}.py").read_text())
			documented = {n for m, n, *_ in SPEC if m == module}
			seen = set()
			for node in tree.body:
				if isinstance(node, ast.FunctionDef) and node.name in documented:
					body = node.body
					if isinstance(body[0], ast.Expr) and isinstance(getattr(body[0], "value", None), ast.Constant):
						body = body[1:]
					first = ast.unparse(body[0])
					self.assertTrue(first.startswith("require_role("), f"{module}.{node.name}: first statement is {first!r}")
					seen.add(node.name)
			self.assertEqual(seen, documented, module)

	def test_user_without_a_scheduler_role_gets_403_from_every_non_guest_method(self):
		frappe.set_user(NOROLE)
		count = 0
		for module, name, _verbs, who, _sig, args in SPEC:
			if who == "guest":
				continue
			with self.assertRaises(frappe.PermissionError, msg=f"{module}.{name}"):
				_fn(module, name)(**args)
			count += 1
		# profiles, schedules, event types, teams, settings and rules go through Frappe's REST (docs/frappe-reuse)
		self.assertGreaterEqual(count, 35)

	def test_guest_gets_403_from_every_non_guest_method(self):
		frappe.set_user("Guest")
		for module, name, _verbs, who, _sig, args in SPEC:
			if who == "guest":
				continue
			fn = _fn(module, name)
			self.assertNotIn(fn, frappe.guest_methods, f"{module}.{name}")
			with self.assertRaises(frappe.PermissionError, msg=f"{module}.{name}"):
				fn(**args)

	def test_host_passes_host_methods_and_is_refused_by_admin_methods(self):
		frappe.set_user(HOST)
		for module, name, _verbs, who, _sig, args in SPEC:
			if who == "guest":
				continue
			fn = _fn(module, name)
			if who in ("A", "SM"):
				with self.assertRaises(frappe.PermissionError, msg=f"{module}.{name}"):
					fn(**args)
			else:
				self._call_ok(fn, args)

	def test_scheduler_admin_and_administrator_pass_everything(self):
		for user in (ADMIN, "Administrator"):
			frappe.set_user(user)
			for module, name, _verbs, who, _sig, args in SPEC:
				if who == "guest":
					continue
				if who == "SM" and user == ADMIN:  # the Google and Zoho client keys are for System Managers (SEC-01)
					with self.assertRaises(frappe.PermissionError, msg=f"{module}.{name}"):
						_fn(module, name)(**args)
					continue
				self._call_ok(_fn(module, name), args)

	def _call_ok(self, fn, args):
		try:
			fn(**args)
		except frappe.PermissionError:
			raise
		except (frappe.ValidationError, frappe.DoesNotExistError):
			pass  # honest "not configured" / "not found" refusals are fine: the role check passed

	# -- guest surface and limits --------------------------------------------------------------------
	def test_only_the_six_methods_are_allow_guest(self):
		guest = {n for _m, n, _v, who, *_ in SPEC if who == "guest"}
		self.assertEqual(guest, set(GUEST_LIMITS))
		for module in ("host", "admin", "integrations", "oauth"):
			text = (API_DIR / f"{module}.py").read_text()
			overrides = sum(1 for m, _ in FRAPPE_OVERRIDES if m == module)
			self.assertEqual(len(re.findall(r"allow_guest\s*=\s*True", text)), overrides, module)
		for module, name in FRAPPE_OVERRIDES:
			fn = _fn(module, name)
			self.assertIn(fn, frappe.guest_methods, name)
			self.assertTrue(_layers(fn), f"{name}: a guest method carries a rate limit")
		self.assertEqual(len(re.findall(r"allow_guest\s*=\s*True", (API_DIR / "public.py").read_text())), 6)
		for module, name, _v, who, *_ in SPEC:
			in_guest = _fn(module, name) in frappe.guest_methods
			self.assertEqual(in_guest, who == "guest", f"{module}.{name}")

	def test_guest_rate_limit_decorators(self):
		for name, (ip_limit, ref_limit) in GUEST_LIMITS.items():
			layers = _layers(_fn("public", name))
			counters = [layer["counter"] for layer in layers]
			self.assertEqual(len(set(counters)), len(counters), f"{name}: counters must differ")
			for layer in layers:
				self.assertEqual(layer["seconds"], 3600, name)
				self.assertTrue(layer["counter"].startswith(f"benchpress_scheduler.api.public.{name}"), name)
			per_ip = [layer for layer in layers if layer["ip_based"] is True]
			self.assertEqual(len(per_ip), 1, f"{name}: one per-IP decorator")
			self.assertEqual(per_ip[0]["limit"](), ip_limit, name)
			by_ref = [layer for layer in layers if layer["ip_based"] is False]
			if ref_limit is None:
				self.assertEqual(by_ref, [], f"{name}: token methods use the hashed counter, not key=")
				self.assertEqual(len(layers), 1, name)
			else:
				self.assertEqual(len(by_ref), 1, name)
				self.assertEqual(by_ref[0]["key"], "event_ref", name)
				self.assertEqual(by_ref[0]["limit"](), ref_limit, name)
				self.assertIsNone(per_ip[0]["key"], name)

	def test_rate_limit_multiplier_scales_limits(self):
		layer = _layers(_fn("public", "create_booking"))[0]
		with mock.patch.object(frappe, "conf", frappe._dict(scheduler_rl_multiplier=10)):
			self.assertEqual(layer["limit"](), 200 if layer["ip_based"] else 3000)

	def test_token_methods_count_on_the_hashed_token(self):
		for name in ("get_booking", "reschedule_booking", "cancel_booking"):
			frappe.set_user("Guest")
			args = next(a for m, n, *_, a in SPEC if m == "public" and n == name)
			with mock.patch.object(ratelimit, "hit_token") as hit:
				with self.assertRaises(frappe.DoesNotExistError):  # an unknown token (T-14: the engine is wired)
					_fn("public", name)(**args)
			hit.assert_called_once()
			self.assertEqual(hit.call_args.args[1], TOKEN)

	def test_token_counter_never_puts_the_raw_token_in_a_cache_key(self):
		fake_cache = mock.MagicMock()
		fake_cache.incrby.return_value = 1
		fake_cache.make_key.side_effect = lambda k: k.encode() if isinstance(k, str) else k
		with mock.patch.object(frappe.local, "cache", fake_cache, create=True):
			with mock.patch.object(frappe, "cache", fake_cache):
				ratelimit.hit_token("t06", TOKEN, 5)
		seen = repr(fake_cache.mock_calls)
		self.assertNotIn(TOKEN, seen)
		self.assertIn(ratelimit.hash_prefix(TOKEN), seen)

	def test_malformed_token_is_a_generic_not_found(self):
		frappe.set_user("Guest")
		for bad in ("", "short", "x" * 44, "!" * 43):
			for name in ("get_booking", "reschedule_booking", "cancel_booking"):
				args = dict(next(a for m, n, *_, a in SPEC if m == "public" and n == name))
				args["token"] = bad
				with self.assertRaises(frappe.DoesNotExistError, msg=f"{name} {bad!r}"):
					_fn("public", name)(**args)

	def test_get_slots_refuses_a_token_in_a_get(self):
		frappe.set_user("Guest")
		raw = _fn("public", "get_slots")
		while hasattr(raw, "__wrapped__"):
			raw = raw.__wrapped__
		frappe.local.request = SimpleNamespace(method="GET")
		try:
			with self.assertRaises(frappe.ValidationError) as ctx:
				raw(event_ref="h/demo-host-one", month="2026-12", reschedule_token=TOKEN)
			self.assertEqual(frappe.local.response["sched_error"]["code"], "INVALID")
			self.assertEqual(ctx.exception.http_status_code, 417)
		finally:
			frappe.local.request = None
		# with POST the same call goes on to the lookup (T-14: an unknown token is NOT_FOUND)
		frappe.local.request = SimpleNamespace(method="POST", content_length=0)
		try:
			with self.assertRaises(frappe.DoesNotExistError):
				raw(event_ref="h/demo-host-one", month="2026-12", reschedule_token=TOKEN)
		finally:
			frappe.local.request = None

	# -- shapes ------------------------------------------------------------------------------------------
	def test_sample_shapes(self):
		# guest answer shapes are checked against the real engine in test_api_public (T-14)
		frappe.set_user(ADMIN)
		rows = _fn("host", "list_bookings")(tab="upcoming")["rows"]
		if rows:  # the real row shape is also checked in test_api_bookings; the demo data may be absent
			self.assertEqual(
				set(rows[0]),
				{"uid", "status", "event_title", "color", "kind", "start", "end", "invitee_name", "invitee_email", "hosts", "location_type", "no_show"},
			)
		self.assertEqual(
			set(_fn("host", "get_dashboard")()),
			{"checklist", "today", "upcoming", "pending", "counts", "event_types", "warnings", "alerts"},
		)
		cards = _fn("integrations", "get_cards")()
		self.assertEqual({c["provider"] for c in cards["cards"]}, {"google", "zoho", "jitsi", "webhooks"})
		self.assertNotIn("connected", {c["state"] for c in cards["cards"]})
		self.assertEqual(
			set(_fn("admin", "get_health")()),
			{"email_ready", "scheduler_enabled", "mail_failed_7d", "mail_waiting", "calendars_to_reconnect", "queued_jobs", "failed_jobs_24h", "demo_mode", "host_name_set", "link_base_url", "scheduler_paused", "jobs_stalled"},
		)

	def test_error_body_and_status(self):
		from benchpress_scheduler.api._common import SCHED_ERROR_STATUS, sched_error

		for code, status in SCHED_ERROR_STATUS.items():
			frappe.local.response = frappe._dict()
			with self.assertRaises(frappe.ValidationError if code in ("INVALID", "SLOT_TAKEN", "EMAIL_CAP", "OUTSIDE_WINDOW", "NOT_CONFIGURED") else Exception) as ctx:
				sched_error(code, "x", {"fields": ["a"]})
			self.assertEqual(frappe.local.response["sched_error"]["code"], code)
			self.assertEqual(ctx.exception.http_status_code, status, code)

	# -- naming and logging rules (plan §8.1-13) ------------------------------------------------------------
	def test_names_that_hold_a_token_or_secret_say_so(self):
		for module, name, _v, _who, _sig, _args in SPEC:
			for p in inspect.signature(_fn(module, name)).parameters:
				if p == "code":
					self.assertEqual(module, "oauth", f"{module}.{name}({p})")
				self.assertNotRegex(p, r"^(password|passwd|jwt|bearer|refresh|access|auth|otp|pin)$", f"{module}.{name}({p})")
		for name in ("get_booking", "reschedule_booking", "cancel_booking"):
			self.assertIn("token", inspect.signature(_fn("public", name)).parameters)
		self.assertIn("reschedule_token", inspect.signature(_fn("public", "get_slots")).parameters)
		self.assertIn("client_secret", inspect.signature(_fn("integrations", "save_google_client")).parameters)

	def test_no_bare_log_error_in_the_app(self):
		offenders = []
		for path in APP_DIR.rglob("*.py"):
			if "__pycache__" in path.parts or path.name == pathlib.Path(__file__).name:
				continue
			tree = ast.parse(path.read_text())
			for node in ast.walk(tree):
				if isinstance(node, ast.Call):
					f = node.func
					is_log_error = (isinstance(f, ast.Attribute) and f.attr == "log_error" and getattr(f.value, "id", "") == "frappe") or (
						isinstance(f, ast.Name) and f.id == "log_error"
					)
					if is_log_error and not any(k.arg == "message" for k in node.keywords) and len(node.args) < 2:
						offenders.append(f"{path.relative_to(APP_DIR)}:{node.lineno}")
		self.assertEqual(offenders, [])
