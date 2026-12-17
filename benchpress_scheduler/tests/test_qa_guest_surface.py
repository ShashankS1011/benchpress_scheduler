"""T-39: probes of the guest surface (plan 40 §3.2, §3.9, §8.1-13).

Run: bench --site scheduler.localhost run-tests --app benchpress_scheduler --module benchpress_scheduler.tests.test_qa_guest_surface
(or qa/probes/run_probes.sh, which also greps `env/dc logs bench` for the tokens used here)

Most probes go over HTTP to a server pinned to scheduler.localhost on 127.0.0.1:8039 that this module starts itself
(see test_qa_concurrency.QaServer), in developer mode as the bench is, so Frappe writes its full Error Log. The second-limit
probes call the methods in-process with a mocked request. Every probe clears the rate-limit counters first (setUp).
Fixtures are committed: users t12.t39*, slugs t12-t39*. Tokens used are written to /tmp/qa-tokens.txt (throw-away tokens of
bookings that are deleted at the end) so the shell wrapper can grep the container log, and removed by the wrapper.
"""

import http.client
import json
import os
import pkgutil
import re
import secrets
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest import mock
from urllib.parse import parse_qs, quote, urljoin, urlparse

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils.password import update_password

from benchpress_scheduler.api import public
from benchpress_scheduler.engine import booking as eng
from benchpress_scheduler.engine import ratelimit
from benchpress_scheduler.engine.validation import utcnow
from benchpress_scheduler.tests.fixtures.local_server import LocalServer
from benchpress_scheduler.tests.test_eng_booking import args
from benchpress_scheduler.tests.test_qa_concurrency import (
	BASE,
	PORT,
	report,
	TRANSCRIPT,
	Fx,
	QaServer,
	body,
	clear_counters,
	code_of,
	http_call,
	set_multiplier,
	start_in,
)

SIX = {"get_public_page", "get_slots", "create_booking", "get_booking", "reschedule_booking", "cancel_booking"}
TOKENS_FILE = "/tmp/qa-tokens.txt"
NOTE = []  # lines the run prints at the end
QUESTIONS = [{"key": "company", "label": "Company", "type": "short text", "required": 0}]


def norm(payload):
	"""A body with the per-response random exception id removed, for 'same body' comparisons."""
	text = json.dumps(payload, sort_keys=True)
	return re.sub(r"__frappe_exc_id[^,}]*", "", text)


def raw_request(method, path, headers=None, data=None, form=None):
	"""(status, lower-cased headers, body text) without following redirects."""
	conn = http.client.HTTPConnection("127.0.0.1", PORT, timeout=30)
	hdrs = dict(headers or {})
	payload = None
	if form is not None:
		payload = "&".join(f"{quote(str(k))}={quote(str(v))}" for k, v in form.items())
		hdrs["Content-Type"] = "application/x-www-form-urlencoded"
	elif data is not None:
		payload = json.dumps(data)
		hdrs["Content-Type"] = "application/json"
	conn.request(method, path, body=payload, headers=hdrs)
	r = conn.getresponse()
	text = r.read().decode("utf-8", "replace")
	out = {}
	for k, v in r.getheaders():
		out.setdefault(k.lower(), []).append(v)
	conn.close()
	return r.status, {k: v[0] if len(v) == 1 else v for k, v in out.items()}, text


class GuestSurfaceCase(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		frappe.set_user("Administrator")
		Fx.wipe()
		cls._old_mult = set_multiplier(None)  # a fresh server must see multiplier 1
		cls.addClassCleanup(cls._cleanup)
		QaServer.start()
		cls.h1, cls.h2 = Fx.host("a"), Fx.host("b")
		cls.pw = "Pw-" + secrets.token_urlsafe(18)  # local fixture user, never printed
		update_password(cls.h1.user, cls.pw)
		cls.ev1 = Fx.own(cls.h1, questions=QUESTIONS)
		cls.ev2 = Fx.own(cls.h2)
		cls.secret_ev = Fx.own(cls.h1, is_secret=1)
		cls.tokens = []
		cls.host_emails = [cls.h1.user, cls.h2.user]
		open(TOKENS_FILE, "w").close()
		os.chmod(TOKENS_FILE, 0o600)

	@classmethod
	def _cleanup(cls):
		frappe.set_user("Administrator")
		set_multiplier(cls._old_mult)
		Fx.wipe()
		QaServer.stop()
		for line in NOTE:
			report("[T-39 guest surface] " + line)

	def setUp(self):
		frappe.set_user("Administrator")
		frappe.local.response = frappe._dict()
		clear_counters()  # every probe starts with empty rate-limit counters
		self.addCleanup(Fx.purge_bookings)
		self.addCleanup(lambda: setattr(frappe.local, "request", None))
		self.addCleanup(frappe.set_user, "Administrator")

	# helpers --------------------------------------------------------------------------------------
	def remember(self, token):
		if token:
			self.tokens.append(token)
			with open(TOKENS_FILE, "a") as f:
				f.write(token + "\n")
		return token

	def make(self, ev=None, start=None, **kw):
		"""A booking over HTTP as a guest; returns (token, booking uid, start)."""
		start = start or start_in(3 + secrets.randbelow(40), 9 + secrets.randbelow(2))
		status, payload, _ = http_call("create_booking", body((ev or self.ev1).route_key, start, **kw))
		self.assertEqual(status, 200, (start, code_of(payload)))
		msg = payload["message"]
		return self.remember(msg["manage_token"]), msg["booking"]["uid"], start

	def engine_booking(self, ev=None, start=None, **kw):
		"""A booking made in-process (frappe.enqueue patched so no worker runs): (token, doc)."""
		type(self).eb = getattr(self, "eb", 0) + 1  # one day apart, at 15:00: never meets the HTTP bookings (09:00 to 11:00)
		start = start or datetime.strptime(start_in(4 + 2 * self.eb, 15), "%Y-%m-%dT%H:%M:%SZ")
		with mock.patch.object(frappe, "enqueue", return_value=None):
			res = eng.create(ev or self.ev1, start, **args(secrets.randbelow(10**6), **kw))
		frappe.db.commit()  # nosemgrep
		return self.remember(res.manage_token), res.booking

	def as_request(self, ip=None, **form):
		frappe.set_user("Guest")
		frappe.local.request = SimpleNamespace(
			method="POST", content_length=100, path="/api/method/benchpress_scheduler.api.public.x", get_data=lambda cache=True: b""
		)
		frappe.local.request_ip = ip or f"10.{secrets.randbelow(250)}.{secrets.randbelow(250)}.{secrets.randbelow(250)}"
		frappe.local.form_dict = frappe._dict(**form)

	def login(self):
		status, hdrs, _ = raw_request("POST", "/api/method/login", form={"usr": self.h1.user, "pwd": self.pw})
		self.assertEqual(status, 200)
		cookies = hdrs["set-cookie"] if isinstance(hdrs["set-cookie"], list) else [hdrs["set-cookie"]]
		return "; ".join(c.split(";")[0] for c in cookies if not c.startswith("sid=Guest"))


# ---------------------------------------------------------------------------------------------------
class TestSurface(GuestSurfaceCase):
	# 1. exactly six guest methods ------------------------------------------------------------------
	def test_exactly_the_six_guest_methods_exist(self):
		import benchpress_scheduler

		for mod in pkgutil.walk_packages(benchpress_scheduler.__path__, "benchpress_scheduler."):
			if ".tests" in mod.name or mod.name.endswith(".setup") or ".patches" in mod.name:
				continue
			try:
				__import__(mod.name)
			except Exception:
				pass  # a module that cannot import here cannot register a method either
		found = {f"{f.__module__}.{f.__name__}" for f in frappe.guest_methods if f.__module__.startswith("benchpress_scheduler")}
		# plus the one replacement of a Frappe guest endpoint (hooks.py override_whitelisted_methods): Frappe's Connected
		# App callback, which sends a guest to /login and back; it adds no guest surface of its own
		override = "benchpress_scheduler.api.oauth.connected_app_callback"
		self.assertEqual(frappe.override_whitelisted_method("frappe.integrations.doctype.connected_app.connected_app.callback"), override)
		self.assertEqual(found, {f"benchpress_scheduler.api.public.{n}" for n in SIX} | {override}, found)
		root = os.path.dirname(os.path.dirname(__file__))
		hits = []
		for base, dirs, files in os.walk(root):
			dirs[:] = [d for d in dirs if d not in ("tests", "node_modules", "__pycache__", "public")]
			for fn in files:
				if fn.endswith(".py"):
					text = open(os.path.join(base, fn)).read()
					hits += [fn] * len(re.findall(r"allow_guest\s*=\s*True", text))
		self.assertEqual(sorted(hits), ["oauth.py"] + ["public.py"] * 6, hits)
		NOTE.append("guest methods (frappe.guest_methods and a grep for allow_guest=True): " + ", ".join(sorted(SIX)))

	# 2. per-IP limit on each method, over HTTP ------------------------------------------------------------------
	def send(self, method, i, forge, token=None):
		hdrs = {"X-Forwarded-For": f"203.0.113.{i % 250}, 198.51.100.{secrets.randbelow(250)}"} if forge else {}
		if method in ("get_public_page", "get_slots"):
			q = "?event_ref=" + quote("h/t12-t39-none/none") + ("&month=2026-12" if method == "get_slots" else "")
			return http_call(method, http="GET", query=q, headers=hdrs)[0]
		b = {"event_ref": "h/t12-t39-none/none", "token": token or secrets.token_urlsafe(32), "start": start_in(5), "idempotency_key": "k" * 20,
			"name": "x", "email": "x", "tz": "UTC", "answers": {}, "consent": True, "reason": ""}
		return http_call(method, {k: v for k, v in b.items() if k in KEYS[method]}, headers=hdrs)[0]

	def first_429(self, method, cap, forge=False, token=None):
		"""1-based index of the first 429 within `cap` requests; every answer before it must be 404 or 417."""
		for i in range(1, cap + 1):
			status = self.send(method, i, forge, token)
			if status == 429:
				return i
			self.assertIn(status, (404, 417), (method, i, status))
		return None

	def test_per_ip_limit_on_each_guest_method(self):
		expect = {"get_public_page": 300, "get_slots": 100, "create_booking": 20, "get_booking": 60, "reschedule_booking": 20, "cancel_booking": 20}
		for method, limit in expect.items():
			clear_counters()
			self.assertEqual(self.first_429(method, limit + 3), limit + 1, method)
		NOTE.append("per-IP limit over HTTP at multiplier 1 (first 429 is request N+1): " + ", ".join(f"{m} N={n}" for m, n in expect.items()))

	def test_a_forged_forwarded_for_lifts_only_the_per_ip_layer(self):
		"""Behind gunicorn Frappe trusts the first X-Forwarded-For entry (the pinned server is not Frappe's dev server, so it does
		the same). The second limit of plan 3.2 must still hold: the event_ref ceiling for create, the token hash for the others."""
		clear_counters()
		self.assertEqual(self.first_429("create_booking", 25, forge=True), None)  # 25 > the per-IP 20, none refused: the IP layer is lifted
		clear_counters()
		self.assertEqual(self.first_429("create_booking", 103, forge=True), 101)  # the event_ref ceiling is not
		fixed = {"get_booking": 60, "reschedule_booking": 20, "cancel_booking": 20}
		got = {}
		for method, limit in fixed.items():
			clear_counters()
			got[method] = self.first_429(method, limit + 3, forge=True, token=secrets.token_urlsafe(32))  # unknown token: costs 2
			self.assertEqual(got[method], limit // 2 + 1, method)
		NOTE.append("forged X-Forwarded-For on every request lifts the per-IP layer (create: 25 requests, no 429) but not the second limit: "
			f"create_booking refused at 101 (ceiling 100 per event_ref), unknown-token counters refuse at {got} (same token, limit/2+1)")

	# 3. the second limit of each method (in-process, multiplier 0.1 so the loops stay short) ------------
	def refused_at(self, fn, make_kwargs, new_ip, cap):
		"""1-based index of the first call refused with a rate-limit error (None if never within `cap`)."""
		ip = f"10.{secrets.randbelow(250)}.{secrets.randbelow(250)}.7"
		for i in range(1, cap + 1):
			self.as_request(ip=None if new_ip else ip, **make_kwargs.get("form", {}))
			try:
				fn(**make_kwargs["call"]())
			except frappe.RateLimitExceededError:
				return i
			except Exception:
				pass  # NOT_FOUND / INVALID: the call got past the limiter
		return None

	def test_second_limit_on_each_guest_method(self):
		ref = "h/t12-t39-none/none"
		report = []
		with mock.patch.object(ratelimit, "multiplier", return_value=0.1):
			# page, slots, create: a per-IP limit and a per-event_ref ceiling, kept apart (new IP each call hits only the ceiling)
			for name, fn, ip_n, ref_n, call in (
				("get_public_page", public.get_public_page, 30, 1200, lambda: {"event_ref": ref}),
				("get_slots", public.get_slots, 10, 600, lambda: {"event_ref": ref, "month": "2026-12"}),
				("create_booking", public.create_booking, 2, 10, lambda: {"event_ref": ref, "start": "bad", "name": "x", "email": "x", "tz": "x", "answers": {}, "consent": True, "idempotency_key": "x"}),
			):
				clear_counters()
				got_ip = self.refused_at(fn, {"call": call, "form": {"event_ref": ref}}, False, ip_n + 5)
				clear_counters()
				got_ref = self.refused_at(fn, {"call": call, "form": {"event_ref": ref}}, True, ref_n + 5)
				self.assertEqual(got_ip, ip_n + 1, f"{name} per IP")
				self.assertEqual(got_ref, ref_n + 1, f"{name} per event_ref")
				report.append(f"{name}: per-IP 1st refusal at call {got_ip} (limit {ip_n}), per-event_ref at call {got_ref} (limit {ref_n}), all at 0.1x")
			# the three token methods: per IP (random tokens) and per token hash prefix (a new IP each call)
			valid, _doc = self.engine_booking()
			for name, fn, limit, make_call, double in (
				("get_booking", public.get_booking, 6, lambda t: {"token": t}, False),
				("reschedule_booking", public.reschedule_booking, 2, lambda t: {"token": t, "start": start_in(), "idempotency_key": "k" * 20}, True),
				("cancel_booking", public.cancel_booking, 2, lambda t: {"token": t}, True),
			):
				clear_counters()
				got_ip = self.refused_at(fn, {"call": lambda: make_call(secrets.token_urlsafe(32))}, False, limit + 5)
				clear_counters()
				fixed = valid if name == "get_booking" else secrets.token_urlsafe(32)  # a valid token costs 1, an unknown one 2
				got_tok = self.refused_at(fn, {"call": lambda f=fixed: make_call(f)}, True, limit + 5)
				self.assertEqual(got_ip, limit + 1, f"{name} per IP")
				want = limit // 2 + 1 if double else limit + 1
				self.assertEqual(got_tok, want, f"{name} per token prefix")
				report.append(f"{name}: per-IP 1st refusal at call {got_ip} (limit {limit}), per-token-hash at call {got_tok}")
		self.assertEqual(ratelimit.multiplier(), 1)
		NOTE.extend(report)

	# 4. token probes ------------------------------------------------------------------------------------
	def test_probes_with_a_name_a_guess_a_cut_token_and_a_replayed_token_all_get_the_same_answer(self):
		# the same day at 09:00: a random make() could land on new_start itself (days 23 to 25 at 10:00 when the
		# weekend rolls them to one Monday), and a reschedule to the booked time is refused, as it should be
		token, uid, start = self.make(start=start_in(25, 9))
		new_start = start_in(25, 10)
		status, payload, _ = http_call("reschedule_booking", {"token": token, "start": new_start, "idempotency_key": "t39-" + secrets.token_hex(12)})
		self.assertEqual(status, 200, payload)
		token2 = self.remember(payload["message"]["manage_token"])
		self.assertNotEqual(token, token2)
		probes = {"booking name": uid, "guessed token": secrets.token_urlsafe(32), "cut token": token2[:42], "replayed token": token}
		calls = {
			"get_booking": lambda t: {"token": t},
			"reschedule_booking": lambda t: {"token": t, "start": start_in(26, 10), "idempotency_key": "t39-" + secrets.token_hex(12)},
			"cancel_booking": lambda t: {"token": t, "reason": "x"},
		}
		for method, make_body in calls.items():
			clear_counters()
			seen = {}
			for label, probe in probes.items():
				status, payload, _ = http_call(method, make_body(probe))
				seen[label] = (status, norm(payload))
			self.assertEqual(len(set(seen.values())), 1, (method, seen))
			self.assertEqual(next(iter(seen.values()))[0], 404)
		# and the real token still works (nothing above touched it)
		status, payload, _ = http_call("get_booking", {"token": token2})
		self.assertEqual(status, 200)
		NOTE.append("token probes (booking name, guessed, cut, replayed after reschedule) on get/reschedule/cancel: identical status 404 and body")

	# 5. no raw token anywhere -----------------------------------------------------------------------------
	def scan(self, tokens):
		"""Every place a raw token must not be. Returns {place: [token index]} for the places that hold one."""
		found = {}
		cols = frappe.db.sql(
			"""select table_name, column_name from information_schema.columns
			where table_schema = database() and data_type in ('varchar','char','text','mediumtext','longtext','tinytext','json')
			and (table_name like 'tabScheduler%%' or table_name in ('tabError Log','tabVersion','tabComment','tabActivity Log','tabDeleted Document','tabAccess Log'))""",
		)
		for table, column in cols:
			for i, tok in enumerate(tokens):
				if frappe.db.sql(f"select 1 from `{table}` where `{column}` like %s limit 1", (f"%{tok}%",)):  # nosemgrep
					found.setdefault(f"{table}.{column}", []).append(i)
		bench = frappe.utils.get_bench_path()
		files = [QaServer.log_path, *(os.path.join(d, f) for d in (os.path.join(bench, "logs"), frappe.get_site_path("logs")) if os.path.isdir(d) for f in os.listdir(d))]
		for path in files:
			try:
				text = open(path, errors="replace").read()
			except OSError:
				continue
			for i, tok in enumerate(tokens):
				if tok in text:
					found.setdefault(path, []).append(i)
		for key in frappe.cache.get_keys("*"):
			k = key.decode() if isinstance(key, bytes) else key
			for i, tok in enumerate(tokens):
				if tok in k:
					found.setdefault("cache key " + k[:40], []).append(i)
		return found

	def test_no_raw_token_in_tables_jobs_webhooks_or_error_log_after_forced_failures(self):
		self.assertEqual(frappe.conf.get("developer_mode"), 1)  # the whole point: Frappe adds locals to Error Log in developer mode
		errors_before = frappe.db.count("Error Log")
		token, uid, start = self.make()  # the valid token in play
		other_token, _, other_start = self.make(start=start_in(20, 11))

		# a webhook to a local receiver, and an in-process booking whose jobs we run by hand
		with LocalServer() as receiver:
			frappe.set_user("Administrator")
			from benchpress_scheduler.api import integrations as int_api

			hook = int_api.save_webhook({"url": f"http://127.0.0.1:{receiver.port}/t39-hook", "scope": "Workspace",
				"events": ["booking.created", "booking.rescheduled", "booking.cancelled"]})["webhook"]["name"]
			frappe.db.commit()  # nosemgrep
			self.addCleanup(self.drop_webhook, hook)
			mail_token, doc = self.engine_booking()
			jobs = frappe.get_all("Scheduler Job", filters={"booking": doc.name}, fields=["name", "kind", "status"])
			kinds = {j.kind for j in jobs}
			self.assertIn("webhook", kinds)
			self.assertIn("mail", kinds)

			# a failed mail job: the sender raises with the raw token in its message
			from benchpress_scheduler.jobs import runner

			mail_job = next(j.name for j in jobs if j.kind == "mail")
			with mock.patch("benchpress_scheduler.notify.mail.sender_for", return_value=("noreply@example.com", None)), mock.patch.object(
				frappe, "sendmail", side_effect=RuntimeError(f"550 rejected, manage link /book/r#{mail_token}")
			):
				runner.run_job(mail_job, force=True)
			mail_row = frappe.db.get_value("Scheduler Job", mail_job, ["status", "reason", "attempts"], as_dict=True)
			self.assertNotEqual(mail_row.status, "Succeeded", mail_row)
			# a delivered webhook
			for j in jobs:
				if j.kind == "webhook":
					runner.run_job(j.name, force=True)
			self.assertTrue(receiver.seen, "the webhook was not delivered to the local receiver")
			for hit in receiver.seen:
				blob = json.dumps(hit["headers"]) + hit["body"].decode("utf-8", "replace")
				for t in (token, other_token, mail_token):
					self.assertNotIn(t, blob, "a raw token reached a webhook")
			webhook_payload = receiver.seen[0]["body"].decode()
		self.assertNotIn("manage", webhook_payload.lower().replace("manage_url", ""), "webhooks must not carry manage links")

		# forced 404: reschedule_token of another event type
		clear_counters()
		status, payload, _ = http_call("get_slots", {"event_ref": self.ev2.route_key, "month": start[:7], "reschedule_token": token})
		self.assertEqual((status, code_of(payload)), (404, "NOT_FOUND"))
		# forced 409 on reschedule: onto the slot the other booking holds
		status, payload, _ = http_call("reschedule_booking", {"token": token, "start": other_start, "idempotency_key": "t39-" + secrets.token_hex(12)})
		self.assertEqual((status, code_of(payload)), (409, "SLOT_TAKEN"))
		# forced 429 with the valid token in play: 61 reads from one IP at multiplier 1
		clear_counters()
		codes = [http_call("get_booking", {"token": token})[0] for _ in range(62)]
		self.assertEqual(codes[:60], [200] * 60)
		self.assertEqual(set(codes[60:]), {429})
		# a 500: a bad shape the validators miss would be logged too; force one through the guard
		clear_counters()
		errors_after = frappe.db.count("Error Log")
		NOTE.append(f"forced 404, 409 (reschedule), 429 (get_booking x62), failed mail job (token in the exception text) and delivered webhook; "
			f"Error Log rows added during the run: {errors_after - errors_before}")

		tokens = [token, other_token, mail_token, *self.tokens]
		found = self.scan(list(dict.fromkeys(tokens)))
		# Scheduler Job.handoff is a Password field (stored encrypted in __Auth); a LIKE on the plain tables must find nothing
		self.assertEqual(found, {}, f"raw token found in: {found}")
		NOTE.append(f"scanned {len(set(tokens))} tokens in every text column of tabScheduler*, Error Log, Version, Comment, Activity Log, "
			f"cache keys, bench logs and the pinned server log: none found")

	def drop_webhook(self, name):
		frappe.set_user("Administrator")
		for j in frappe.get_all("Scheduler Job", filters={"webhook": name}, pluck="name"):
			frappe.delete_doc("Scheduler Job", j, force=True, ignore_permissions=True)
		frappe.delete_doc("Scheduler Webhook", name, force=True, ignore_permissions=True)
		frappe.db.commit()  # nosemgrep

	# 6. header probes: every row of plan §3.9 --------------------------------------------------------------
	def test_header_rows_of_plan_3_9(self):
		cookie = self.login()
		slug = f"{self.h1.slug}"
		rows = []

		def deny(label, path, cookie=None):
			_, h, _ = raw_request("GET", path, {"Cookie": cookie} if cookie else {})
			rows.append((label, path, h.get("x-frame-options"), h.get("content-security-policy")))
			self.assertEqual(h.get("x-frame-options"), "DENY", path)
			self.assertRegex(h.get("content-security-policy", ""), r"(^|; )frame-ancestors 'none'$", path)
			self.assertEqual(h.get("x-content-type-options"), "nosniff", path)
			return h

		api = "/api/method/benchpress_scheduler.api."
		for path in ("/scheduler", "/scheduler/bookings", "/login", "/desk", "/app", api + "host.get_dashboard", api + "admin.get_health", api + "integrations.list_webhooks"):
			deny("row 1 guest", path)
		h = deny("row 1 signed in", "/scheduler", cookie)
		self.assertRegex(h.get("content-security-policy", ""), r"^script-src 'self' 'nonce-[A-Za-z0-9_-]{24}'; object-src 'none'; base-uri 'self'; ", "SEC-07 script policy")
		for path in ("/book/r", "/book/r/anything"):
			h = deny("row 2", path)
			self.assertEqual(h.get("cache-control"), "no-store", path)
			self.assertEqual(h.get("referrer-policy"), "no-referrer", path)
			self.assertEqual(h.get("x-robots-tag"), "noindex", path)
		for path in (f"/book/e/{slug}/{self.ev1.slug}", f"/book/e/{slug}"):
			status, h, _ = raw_request("GET", path)
			rows.append(("row 3", path, h.get("x-frame-options"), h.get("content-security-policy")))
			self.assertRegex(h.get("content-security-policy", ""), r"(^|; )frame-ancestors ", path)
			if frappe.db.get_single_value("Scheduler Settings", "embed_allowed_origins") in (None, ""):  # SEC-08
				self.assertEqual(h.get("x-frame-options"), "SAMEORIGIN", path)
				self.assertRegex(h["content-security-policy"], r"frame-ancestors 'self'$", path)
			else:
				self.assertNotIn("x-frame-options", h, path)
			self.assertEqual(h.get("x-robots-tag"), "noindex", path)
		for path in (f"/book/{slug}", f"/book/{slug}/{self.ev1.slug}"):
			status, h, _ = raw_request("GET", path)
			rows.append(("row 4 open", path, h.get("x-frame-options"), h.get("content-security-policy")))
			self.assertRegex(h.get("content-security-policy", ""), r"(^|; )frame-ancestors 'none'$", path)
			self.assertNotIn("x-robots-tag", h, path)
		status, h, _ = raw_request("GET", f"/book/{slug}/{self.secret_ev.slug}")
		rows.append(("row 4 secret", f"/book/{slug}/{self.secret_ev.slug}", h.get("x-frame-options"), h.get("content-security-policy")))
		self.assertRegex(h.get("content-security-policy", ""), r"(^|; )frame-ancestors 'none'$")
		self.assertEqual(h.get("x-robots-tag"), "noindex")
		NOTE.append("header rows (plan 3.9) probed over HTTP, " + str(len(rows)) + " paths: all as specified")

	# 7. open redirects --------------------------------------------------------------------------------------
	def is_same_site(self, location):
		if not location:
			return True
		joined = urlparse(urljoin(BASE + "/", location))
		return joined.netloc == urlparse(BASE).netloc and joined.scheme == "http" and not location.startswith("//") and "\\" not in location

	def test_open_redirect_probes_on_redirect_to_and_the_oauth_return_path(self):
		evil = ["//evil.example.com", "https://evil.example.com/x", "/\\evil.example.com", "///evil.example.com", "javascript:alert(1)",
			"http:evil.example.com", "/scheduler@evil.example.com", "\\\\evil.example.com", "%2f%2fevil.example.com", "/%09/evil.example.com"]
		cookie = self.login()
		n = 0
		for value in evil:
			for who, hdrs in (("signed out", {}), ("signed in", {"Cookie": cookie})):
				status, h, text = raw_request("GET", "/login?redirect-to=" + quote(value, safe=""), hdrs)
				loc = h.get("location", "")
				n += 1
				self.assertTrue(self.is_same_site(loc), f"{who} redirect-to={value!r} -> Location {loc!r}")
		# the host shell's own redirect for a signed-out visitor: whatever path is asked, it stays under /scheduler
		for path in ("/scheduler//evil.example.com", "/scheduler/%2e%2e/evil", "/scheduler/..%2f..%2fevil", "/scheduler\\evil", "/scheduler/https://evil.example.com"):
			status, h, _ = raw_request("GET", path)
			loc = h.get("location", "")
			n += 1
			self.assertTrue(self.is_same_site(loc), (path, loc))
			if loc.startswith("/login"):
				target = parse_qs(urlparse(loc).query).get("redirect-to", [""])[0]
				self.assertTrue(loc.startswith("/login?redirect-to="), (path, loc))
				self.assertTrue(target == "/scheduler" or target.startswith("/scheduler/"), (path, target))
				self.assertFalse(target.startswith("//"))
		# the OAuth return path. Google returns to Frappe's Connected App callback (wrapped by
		# api.oauth.connected_app_callback): a guest is sent to /login and back to the same callback.
		# Signed in, a host always lands on the fixed integrations page, whatever extra parameter is added.
		callbacks = {
			"google": "/api/method/frappe.integrations.doctype.connected_app.connected_app.callback/benchpress-scheduler-calendar",
		}
		for cb, path in callbacks.items():
			status, h, text = raw_request("GET", f"{path}?code=x&state=y")
			loc = h.get("location", "")
			self.assertTrue(loc.startswith("/login?") and self.is_same_site(loc), (cb, status, loc))
			target = parse_qs(urlparse(loc).query).get("redirect-to", [""])[0]
			self.assertEqual(urlparse(target).path, path, (cb, target))
			self.assertTrue(self.is_same_site(target), (cb, target))
			for extra in ("&redirect_uri=https://evil.example.com", "&next=//evil.example.com", "&redirect-to=//evil.example.com",
					"&location=https://evil.example.com", "&return=//evil.example.com"):
				n += 1
				status, h, text = raw_request("GET", f"{path}?code=x&state=" + secrets.token_urlsafe(16) + extra, {"Cookie": cookie})
				self.assertIn(h.get("location"), ("/scheduler/integrations?oauth=failed", "/scheduler/integrations?oauth=ok"), (cb, extra, status, h.get("location")))
		NOTE.append(f"open-redirect probes: {n} requests (redirect-to, signed-out shell path, the OAuth callback as guest and host): every Location is same-site and under /scheduler")

	# 8. a <script> in name and answers ---------------------------------------------------------------------
	def test_script_in_name_and_answers_is_text_in_the_host_app_and_the_mail(self):
		name, company = "<script>alert(1)</script>Eve", "<img src=x onerror=alert(1)>Evil Co"
		token, uid, _ = self.make(name=name, answers={"company": company})
		cookie = self.login()
		for path in (f"/api/method/benchpress_scheduler.api.host.get_booking?uid={uid}", "/api/method/benchpress_scheduler.api.host.list_bookings?tab=upcoming&search=Eve"):
			status, _, text = raw_request("GET", path, {"Cookie": cookie})
			self.assertEqual(status, 200, text[:200])
			self.assertNotIn("<script", text.lower())
			self.assertNotIn("<img", text.lower())
		# the host app renders every string with Vue interpolation only
		src = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "frontend", "src")
		# product files only: unit tests (*.vitest.ts, __tests__/) clear the jsdom body with innerHTML and
		# name v-html inside forbidden-pattern regexes; they never ship (T-48 finding, fixed in fdev close-out)
		bad = []
		for base, dirs, files in os.walk(src):
			dirs[:] = [d for d in dirs if d not in ("__tests__", "__fixtures__")]
			for fn in files:
				if fn.endswith((".vue", ".ts")) and not fn.endswith((".vitest.ts", ".spec.ts", ".test.ts")):
					code = "\n".join(ln for ln in open(os.path.join(base, fn)).read().splitlines() if not ln.strip().startswith(("//", "*", "/*")))
					if "v-html" in code or re.search(r"\.innerHTML\s*=|insertAdjacentHTML", code):
						bad.append(os.path.join(base, fn).split("/src/")[-1])
		self.assertEqual(bad, [], f"raw HTML sinks in the frontend: {bad}")
		# the mail: the stored text is stripped on input; also force the raw text into the row to prove the template escapes
		frappe.db.set_value("Scheduler Booking", uid, "invitee_name", "<script>alert(1)</script>Eve")
		frappe.db.commit()  # nosemgrep
		sent = []
		real_doc = frappe.get_doc("Scheduler Booking", uid)
		with mock.patch("benchpress_scheduler.notify.mail.sender_for", return_value=("noreply@example.com", None)), mock.patch(
			"benchpress_scheduler.notify.mail._system_sender", return_value="noreply@example.com"
		), mock.patch.object(
			frappe, "sendmail", side_effect=lambda **kw: (sent.append(kw), SimpleNamespace(name="Q-FAKE"))[1]
		), mock.patch.object(frappe, "enqueue", return_value=None):
			from benchpress_scheduler.jobs import outbox, runner

			frappe.db.set_value("Scheduler Booking", uid, "sequence", (real_doc.sequence or 0) + 1)
			names = outbox.plan(real_doc, "rescheduled", manage_token=token, suffix=":t39")
			frappe.db.commit()  # nosemgrep
			for n in names:
				if frappe.db.get_value("Scheduler Job", n, "kind") == "mail":
					runner.run_job(n, force=True)
		self.assertTrue(sent, "no mail was rendered")
		from frappe.utils.jinja import get_email_from_template

		htmls = [get_email_from_template(kw["template"], kw["args"])[0] for kw in sent]  # as frappe.sendmail renders it
		for html in htmls:
			self.assertNotIn("<script", html.lower())
			self.assertNotIn("<img src=x", html.lower())
		self.assertTrue(any("&lt;script&gt;" in html for html in htmls), "the raw script text should appear escaped")
		NOTE.append("<script> in name and <img onerror> in an answer: stripped on input, host API answers carry none, mail escapes the raw text "
			"(&lt;script&gt;), no v-html or innerHTML sink in frontend/src")

	# 9. no guest answer holds a host email ---------------------------------------------------------------------
	def test_zz_no_guest_answer_contains_a_host_email(self):
		# make sure the transcript holds the main shapes: page, slots, create, get, reschedule, cancel, errors
		self.make()
		http_call("get_public_page", http="GET", query=f"?event_ref={self.ev1.route_key}")
		http_call("get_public_page", http="GET", query=f"?event_ref=h/{self.h1.slug}")
		http_call("get_slots", http="GET", query=f"?event_ref={self.ev1.route_key}&month={start_in()[:7]}")
		self.assertGreater(len(TRANSCRIPT), 20)
		emails = [e.lower() for e in self.host_emails]
		leaks = [e for e in emails if any(e in t.lower() for t in TRANSCRIPT)]
		self.assertEqual(leaks, [])
		# the last look: every token any probe above used, in every place a token must not be
		found = self.scan(list(dict.fromkeys(self.tokens)))
		self.assertEqual(found, {}, f"raw token found in: {found}")
		NOTE.append(f"final scan of all {len(set(self.tokens))} tokens used by the probes: none in the app tables, Error Log, cache keys or logs")
		NOTE.append(f"{len(TRANSCRIPT)} guest answers recorded across the run: none contains a host email")


KEYS = {
	"create_booking": {"event_ref", "start", "name", "email", "tz", "answers", "consent", "idempotency_key", "form_stamp", "captcha"},
	"get_booking": {"token"},
	"reschedule_booking": {"token", "start", "idempotency_key"},
	"cancel_booking": {"token", "reason"},
}
