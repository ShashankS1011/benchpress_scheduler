"""T-14: the six guest methods against the engine (api/public.py).

Run: bench --site scheduler.localhost run-tests --app benchpress_scheduler --module benchpress_scheduler.tests.test_api_public

Fixtures are committed (the engine commits) and removed in tearDownClass: users t12.t14*, slugs t12-t14*.
frappe.enqueue is patched, so no worker runs. Calls are made as Guest. The rate limiter only counts when a
request object exists, so the limit tests set `frappe.local.request` and a fresh `request_ip`.
"""

import json
import secrets
from datetime import timedelta
from types import SimpleNamespace
from unittest import mock

import frappe
from frappe.tests import IntegrationTestCase

from benchpress_scheduler.api import public
from benchpress_scheduler.engine import ratelimit
from benchpress_scheduler.engine.validation import utcnow
from benchpress_scheduler.tests.test_eng_slots import make_event, make_host, make_schedule

HOST_EMAIL = "t12.t14a@example.com"
FORBIDDEN_KEYS = {"busy", "email", "user", "host_id", "host_email", "owner"}
NOT_A_TOKEN = ("", "short", "x" * 44, "!" * 43, "a" * 42)


def keys_of(obj, out=None):
	out = set() if out is None else out
	if isinstance(obj, dict):
		for k, v in obj.items():
			out.add(k)
			keys_of(v, out)
	elif isinstance(obj, list):
		for v in obj:
			keys_of(v, out)
	return out


def sched_code():
	return (frappe.local.response or {}).get("sched_error", {}).get("code")


def uniq_email():
	return f"demo.t14.{secrets.token_hex(4)}@example.com"


def idem():
	return "t14-" + secrets.token_hex(12)


def next_weekday(days: int) -> int:
	"""`days` moved forward to a Monday to Friday (the test host's hours are weekdays only)."""
	while (utcnow() + timedelta(days=days)).weekday() >= 5:
		days += 1
	return days


def start_in(days=None, hour=10):
	"""`hour`:00 UTC, `days` from today; with no `days`, the first weekday at least three days out.

	A fixed three days lands on a Saturday or a Sunday when the tests run on a Wednesday or a Thursday,
	and the test host offers no slot then."""
	days = next_weekday(3) if days is None else days
	d = (utcnow() + timedelta(days=days)).replace(hour=hour, minute=0, second=0, microsecond=0)
	return d.strftime("%Y-%m-%dT%H:%M:%SZ")


class GuestCase(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		frappe.set_user("Administrator")
		cls.wipe()
		cls.host = make_host("t14a")
		cls.sched = make_schedule(cls.host.name)
		frappe.db.set_value("Scheduler Host", cls.host.name, "default_schedule", cls.sched.name)
		frappe.db.set_value("Scheduler Host", cls.host.name, "bio", "Demo host for tests.")
		cls.ev = make_event(
			host=cls.host.name,
			questions=[
				{"key": "company", "label": "Company", "type": "short text", "required": 0},
				{"key": "plan", "label": "Plan", "type": "dropdown", "required": 0, "options": "Basic\nPro"},
			],
		)
		cls.ref = cls.ev.route_key
		frappe.db.commit()  # nosemgrep

	@classmethod
	def purge_bookings(cls):
		frappe.db.rollback()
		hosts = frappe.get_all("Scheduler Host", filters={"slug": ("like", "t12-t14%")}, pluck="name")
		names = frappe.get_all("Scheduler Booking Host", filters={"host": ("in", hosts or ["~none~"])}, pluck="parent")
		for n in set(names):
			for j in frappe.get_all("Scheduler Job", filters={"booking": n}, pluck="name"):
				frappe.delete_doc("Scheduler Job", j, force=True, ignore_permissions=True)
			frappe.delete_doc("Scheduler Booking", n, force=True, ignore_permissions=True)
		frappe.db.commit()  # nosemgrep

	@classmethod
	def wipe(cls):
		cls.purge_bookings()
		hosts = frappe.get_all("Scheduler Host", filters={"slug": ("like", "t12-t14%")}, pluck="name")
		for n in frappe.get_all("Scheduler Event Type", filters={"host": ("in", hosts or ["~none~"])}, pluck="name"):
			frappe.delete_doc("Scheduler Event Type", n, force=True, ignore_permissions=True)
		for n in hosts:
			frappe.db.set_value("Scheduler Host", n, "default_schedule", None)
		for n in frappe.get_all("Scheduler Schedule", filters={"host": ("in", hosts or ["~none~"])}, pluck="name"):
			frappe.delete_doc("Scheduler Schedule", n, force=True, ignore_permissions=True)
		for n in hosts:
			frappe.delete_doc("Scheduler Host", n, force=True, ignore_permissions=True)
		for u in frappe.get_all("User", filters={"email": ("like", "t12.t14%")}, pluck="name"):
			frappe.delete_doc("User", u, force=True, ignore_permissions=True)
		frappe.db.commit()  # nosemgrep
		from benchpress_scheduler.tests import factory

		factory.purge_mail("t12.")

	@classmethod
	def tearDownClass(cls):
		frappe.set_user("Administrator")
		cls.wipe()
		super().tearDownClass()

	def setUp(self):
		frappe.set_user("Guest")
		frappe.local.response = frappe._dict()
		p = mock.patch.object(frappe, "enqueue", return_value=None)
		p.start()
		self.addCleanup(p.stop)
		self.addCleanup(self.purge_bookings)
		self.addCleanup(lambda: setattr(frappe.local, "request", None))
		self.addCleanup(frappe.set_user, "Administrator")
		self.outputs = []

	# helpers ------------------------------------------------------------------------------------
	def create(self, ref=None, **kw):
		args = dict(
			event_ref=ref or self.ref,
			start=start_in(),
			name="Demo Invitee",
			email=uniq_email(),
			tz="Europe/Berlin",
			answers={},
			consent=True,
			idempotency_key=idem(),
		)
		args.update(kw)
		out = public.create_booking(**args)
		self.outputs.append(out)
		return out

	def fails(self, code, fn, **kw):
		with self.assertRaises(frappe.ValidationError if code not in ("NOT_FOUND", "RATE_LIMITED") else Exception) as ctx:
			fn(**kw)
		self.assertEqual(sched_code(), code, str(ctx.exception))
		return ctx.exception

	def as_request(self, method="POST", ip=None, size=100):
		frappe.local.request = SimpleNamespace(
			method=method, content_length=size, path="/api/method/benchpress_scheduler.api.public.x", get_data=lambda cache=True: b""
		)
		frappe.local.request_ip = ip or f"10.{secrets.randbelow(250)}.{secrets.randbelow(250)}.{secrets.randbelow(250)}"
		frappe.local.form_dict = frappe._dict(event_ref=self.ref)

class TestGuestApi(GuestCase):
	"""The six guest methods (plan section 3.2)."""

	# 1. end to end -----------------------------------------------------------------------------------
	def test_six_methods_end_to_end(self):
		page = public.get_public_page(event_ref=f"h/{self.host.slug}")
		self.assertIn(self.ev.slug, [e["slug"] for e in page["events"]])
		page = public.get_public_page(event_ref=self.ref)
		self.assertEqual(page["event"]["title"], self.ev.title)
		self.assertEqual([q["key"] for q in page["event"]["questions"]], ["company", "plan"])
		self.assertEqual(page["event"]["questions"][1]["options"], ["Basic", "Pro"])
		month = start_in()[:7]
		self.assertTrue(page["event"]["first_month"] <= month <= page["event"]["last_month"])
		slots = public.get_slots(event_ref=self.ref, month=month)
		self.assertEqual(slots["duration_minutes"], 30)
		start = start_in()
		self.assertIn(start, [s["start"] for s in slots["slots"]])

		made = self.create(start=start, answers={"company": "Demo Co", "plan": "Pro"})
		token = made["manage_token"]
		self.assertEqual(len(token), 43)
		self.assertFalse(made["replayed"])
		self.assertEqual(made["booking"]["status"], "Confirmed")
		after = public.get_slots(event_ref=self.ref, month=month)
		self.assertNotIn(start, [s["start"] for s in after["slots"]])

		got = public.get_booking(token=token)
		self.outputs.append(got)
		self.assertEqual(got["answers"], {"company": "Demo Co", "plan": "Pro"})
		self.assertEqual(got["event_ref"], self.ref)
		self.assertEqual(got["booking"]["uid"], made["booking"]["uid"])
		self.assertEqual(got["booking"]["invitee_name"], "Demo Invitee")

		new_start = start_in(hour=11)
		moved = public.reschedule_booking(token=token, start=new_start, idempotency_key=idem())
		self.outputs.append(moved)
		self.assertEqual(moved["booking"]["start"], new_start)
		self.assertEqual(len(moved["manage_token"]), 43)
		self.assertNotEqual(moved["manage_token"], token)
		self.fails("NOT_FOUND", public.get_booking, token=token)

		gone = public.cancel_booking(token=moved["manage_token"], reason="Demo reason")
		self.assertEqual(gone["booking"], {"uid": made["booking"]["uid"], "status": "Cancelled"})
		again = public.get_slots(event_ref=self.ref, month=month)
		self.assertIn(start, [s["start"] for s in again["slots"]])
		self.assertIn(new_start, [s["start"] for s in again["slots"]])

	# 2. validation ------------------------------------------------------------------------------------
	def test_bad_inputs_give_invalid_with_the_field_name(self):
		cases = [
			({"start": "2030-01-01 10:00"}, "start"),
			({"start": "2030-13-45T10:00:00Z"}, "start"),
			({"name": ""}, "name"),
			({"name": "x" * 101}, "name"),
			({"name": "Bad\x00Name"}, "name"),
			({"email": "not-an-email"}, "email"),
			({"email": "a@b.com, c@d.com"}, "email"),
			({"email": "a" * 250 + "@example.com"}, "email"),
			({"tz": "Mars/Base"}, "tz"),
			({"tz": ""}, "tz"),
			({"answers": {"unknown": "x"}}, "answers.unknown"),
			({"answers": {"plan": "Gold"}}, "answers.plan"),
			({"answers": {"company": "x" * 1001}}, "answers.company"),
			({"answers": {"company": "x" * 9000}}, "answers"),
			({"answers": {f"k{i}": "x" for i in range(60)}}, "answers"),
			({"idempotency_key": "short"}, "idempotency_key"),
			({"idempotency_key": "has space " * 3}, "idempotency_key"),
		]
		for override, field in cases:
			frappe.local.response = frappe._dict()
			with self.assertRaises(frappe.ValidationError, msg=str(override)):
				self.create(**override)
			self.assertEqual(sched_code(), "INVALID", str(override))
			self.assertIn(field, frappe.local.response["sched_error"]["data"]["fields"], str(override))
		self.assertEqual(frappe.db.count("Scheduler Booking", {"event_type": self.ev.name}), 0)

	def test_other_methods_validate_too(self):
		token = secrets.token_urlsafe(32)
		for bad in ("2030-01-01", "2030-01-01T10:00:00+00:00", ""):
			self.fails("INVALID", public.reschedule_booking, token=token, start=bad, idempotency_key=idem())
			self.assertIn("start", frappe.local.response["sched_error"]["data"]["fields"])
		self.fails("INVALID", public.reschedule_booking, token=token, start=start_in(), idempotency_key="x")
		self.assertIn("idempotency_key", frappe.local.response["sched_error"]["data"]["fields"])
		self.fails("INVALID", public.cancel_booking, token=token, reason="x" * 501)
		self.assertIn("reason", frappe.local.response["sched_error"]["data"]["fields"])
		for bad in ("2026-13", "26-12", "2026-1", "x"):
			self.fails("INVALID", public.get_slots, event_ref=self.ref, month=bad)
			self.assertEqual(frappe.local.response["sched_error"]["data"]["fields"], ["month"])
		self.fails("INVALID", public.get_slots, event_ref=self.ref, month="2019-01")
		self.fails("INVALID", public.get_slots, event_ref=self.ref, month="2099-01")

	# 3. schema ---------------------------------------------------------------------------------------
	def test_answers_hold_no_at_sign_and_no_forbidden_key(self):
		page_h = public.get_public_page(event_ref=f"h/{self.host.slug}")
		page_e = public.get_public_page(event_ref=self.ref)
		slots = public.get_slots(event_ref=self.ref, month=start_in()[:7])
		made = self.create(answers={"company": "Demo Co"})
		for name, out in (("host page", page_h), ("event page", page_e), ("slots", slots)):
			self.assertNotIn("@", json.dumps(out), name)
			self.assertFalse(keys_of(out) & FORBIDDEN_KEYS, name)
		self.assertEqual(set(slots), {"month", "duration_minutes", "slots"})
		self.assertEqual(keys_of(slots["slots"]), {"start"})
		# the invitee's own address appears only in get_booking; the host's address nowhere
		got = public.get_booking(token=made["manage_token"])
		self.outputs.append(got)
		moved = public.reschedule_booking(token=made["manage_token"], start=start_in(hour=11), idempotency_key=idem())
		self.outputs.append(moved)
		public.cancel_booking(token=moved["manage_token"])
		for out in self.outputs + [page_h, page_e, slots]:
			self.assertNotIn(HOST_EMAIL, json.dumps(out))
		self.assertNotIn("@", json.dumps(made))
		self.assertNotIn("@", json.dumps(moved))
		self.assertEqual(
			set(made["booking"]),
			{
				"uid", "status", "event_title", "kind", "color", "start", "end", "duration_minutes", "invitee_tz", "hosts",
				"location_type", "location_text", "join_url", "conference_state", "can_reschedule", "can_cancel",
			},
		)

	# 4. one not-found --------------------------------------------------------------------------------
	def test_unknown_inactive_event_and_inactive_host_give_the_same_not_found(self):
		other = make_host("t14b")
		other_sched = make_schedule(other.name)
		frappe.db.set_value("Scheduler Host", other.name, "default_schedule", other_sched.name)
		off_event = make_event(host=self.host.name, is_active=0)
		on_event = make_event(host=other.name)
		frappe.db.set_value("Scheduler Host", other.name, "is_active", 0)
		frappe.db.commit()  # nosemgrep
		refs = {
			"unknown slug": "h/t12-nobody-here/nothing",
			"unknown host page": "h/t12-nobody-here",
			"inactive event type": off_event.route_key,
			"inactive host": on_event.route_key,
			"inactive host page": f"h/{other.slug}",
			"malformed": "H/../etc/passwd",
		}
		seen = {}
		for label, ref in refs.items():
			for name, kw in (
				("get_public_page", {}),
				("get_slots", {"month": start_in()[:7]}),
				("create_booking", {"start": start_in(), "name": "Demo", "email": uniq_email(), "tz": "UTC", "answers": {}, "consent": True, "idempotency_key": idem()}),
			):
				if label.endswith("page") and name != "get_public_page":
					continue
				frappe.local.response = frappe._dict()
				with self.assertRaises(frappe.DoesNotExistError) as ctx:
					getattr(public, name)(event_ref=ref, **kw)
				seen.setdefault(name, set()).add((str(ctx.exception), json.dumps(frappe.local.response["sched_error"], sort_keys=True), ctx.exception.http_status_code))
		for name, bodies in seen.items():
			self.assertEqual(len(bodies), 1, f"{name}: {bodies}")
		self.assertEqual(next(iter(seen["get_public_page"]))[2], 404)
		self.assertEqual(frappe.db.count("Scheduler Booking", {"event_type": ["in", [off_event.name, on_event.name]]}), 0)
		frappe.db.set_value("Scheduler Host", other.name, "is_active", 1)  # let wipe() find it as before

	def test_owner_previews_an_event_that_is_off_but_nobody_else_does(self):
		"""V-10: preview=1 works for get_public_page AND get_slots, for the signed-in owner only; booking stays closed."""
		off = make_event(host=self.host.name, is_active=0)
		frappe.db.commit()  # nosemgrep
		month = start_in()[:7]
		frappe.set_user(HOST_EMAIL)
		page = public.get_public_page(event_ref=off.route_key, preview=1)
		self.assertEqual(page["event"]["title"], off.title)
		self.assertTrue(public.get_slots(event_ref=off.route_key, month=month, preview=1)["slots"])
		with self.assertRaises(frappe.DoesNotExistError):
			public.get_slots(event_ref=off.route_key, month=month)  # no preview flag: still not found
		frappe.set_user("Guest")
		with self.assertRaises(frappe.DoesNotExistError):
			public.get_slots(event_ref=off.route_key, month=month, preview=1)
		self.assertFalse(frappe.db.get_value("Scheduler Event Type", off.name, "is_active"))  # never saved as on

	def test_secret_event_is_reachable_but_noindex_and_not_listed(self):
		secret = make_event(host=self.host.name, is_secret=1)
		frappe.db.commit()  # nosemgrep
		slugs = [e["slug"] for e in public.get_public_page(event_ref=f"h/{self.host.slug}")["events"]]
		self.assertNotIn(secret.slug, slugs)
		self.assertTrue(public.get_public_page(event_ref=secret.route_key)["event"]["noindex"])
		self.assertFalse(public.get_public_page(event_ref=self.ref)["event"]["noindex"])

	# 5. honeypot -------------------------------------------------------------------------------------
	def test_filled_honeypot_gets_a_success_shaped_answer_and_creates_nothing(self):
		jobs = frappe.db.count("Scheduler Job")
		fake = self.create(website="http://spam.example/")
		real = self.create()
		self.assertEqual(set(fake), set(real))
		self.assertEqual(set(fake["booking"]), set(real["booking"]))
		self.assertEqual(fake["booking"]["status"], "Confirmed")
		self.assertEqual(len(fake["manage_token"]), 43)
		self.assertEqual(frappe.db.count("Scheduler Booking", {"event_type": self.ev.name}), 1)
		self.assertFalse(frappe.db.exists("Scheduler Booking", fake["booking"]["uid"]))
		self.assertEqual(frappe.db.count("Scheduler Job"), jobs + frappe.db.count("Scheduler Job", {"booking": real["booking"]["uid"]}))
		self.fails("NOT_FOUND", public.get_booking, token=fake["manage_token"])
		# a bad ref still gets the plain not-found, and a honeypot with junk fields does not leak INVALID
		self.create(website="x", name="", email="nope", start="bad")

	# 6. limits ---------------------------------------------------------------------------------------
	def test_per_ip_and_per_event_ref_counters_are_separate(self):
		def multiplier(value):
			return mock.patch.object(ratelimit, "multiplier", return_value=value)

		ip1, ip2 = (f"10.9.{secrets.randbelow(250)}.{i}" for i in (1, 2))
		with multiplier(1):
			self.as_request("GET", ip=ip1)
			# request 1..100 from one IP pass, 101 is refused (the method itself answers NOT_FOUND)
			for i in range(100):
				with self.assertRaises(frappe.DoesNotExistError):
					public.get_slots(event_ref="h/t12-nobody/none", month="2026-12")
			with self.assertRaises(frappe.RateLimitExceededError):
				public.get_slots(event_ref="h/t12-nobody/none", month="2026-12")
			# another IP has its own counter, and so does a different event_ref from the first IP's point of view
			self.as_request("GET", ip=ip2)
			frappe.local.form_dict = frappe._dict(event_ref="h/t12-nobody/none")
			with self.assertRaises(frappe.DoesNotExistError):
				public.get_slots(event_ref="h/t12-nobody/none", month="2026-12")
			self.as_request("GET", ip=ip1)
			with self.assertRaises(frappe.RateLimitExceededError):
				public.get_slots(event_ref="h/t12-other/none", month="2026-12")
			# the other methods keep their own counters: get_public_page from the blocked IP still answers
			frappe.local.form_dict = frappe._dict(event_ref=self.ref)
			self.assertEqual(public.get_public_page(event_ref=self.ref)["event"]["title"], self.ev.title)

	def test_per_event_ref_ceilings_and_multiplier_key(self):
		def layers(name):
			fn, out = getattr(public, name), []
			while fn is not None:
				code = getattr(fn, "__code__", None)
				if code and "rate_limit.<locals>" in code.co_qualname:
					import inspect

					out.append(inspect.getclosurevars(fn).nonlocals)
				fn = getattr(fn, "__wrapped__", None)
			return out

		for name, ip, ref in (("get_public_page", 300, 12000), ("get_slots", 100, 6000), ("create_booking", 20, 100)):
			with mock.patch.object(ratelimit, "multiplier", return_value=1):
				got = {layer["ip_based"]: layer["limit"]() for layer in layers(name)}
			self.assertEqual(got, {True: ip, False: ref}, name)
		with mock.patch.object(frappe, "conf", frappe._dict(scheduler_rl_multiplier=3)):
			self.assertEqual(ratelimit.multiplier(), 3)
		with mock.patch.object(frappe, "conf", frappe._dict(scheduler_rl_multiplier=0)):
			self.assertEqual(ratelimit.multiplier(), 1)

	def test_email_attempts_are_capped_at_five_an_hour(self):
		email = uniq_email()
		with mock.patch.object(ratelimit, "multiplier", return_value=1):
			# three different weekdays (the test host works Monday to Friday; a Saturday start is never offered)
			days = [d for d in range(3, 14) if (utcnow() + timedelta(days=d)).weekday() < 5][:5]
			for i in range(5):
				self.create(email=email, start=start_in(days=days[i]), idempotency_key=idem()) if i < 3 else self.fails_any(email, days[i])
			with self.assertRaises(frappe.RateLimitExceededError):
				self.create(email=email)
			self.assertEqual(sched_code(), "RATE_LIMITED")

	def fails_any(self, email, day):
		"""attempts 4 and 5 hit the active-booking cap (3) but still count as attempts."""
		with self.assertRaises(frappe.ValidationError):
			self.create(email=email, start=start_in(days=day))
		self.assertEqual(sched_code(), "EMAIL_CAP")

	def test_token_counters_use_a_hash_prefix_and_never_the_raw_token(self):
		made = self.create()
		token = made["manage_token"]
		self.as_request("POST")
		with mock.patch.object(ratelimit, "multiplier", return_value=1):
			public.get_booking(token=token)
			self.fails("NOT_FOUND", public.get_booking, token=secrets.token_urlsafe(32))
		keys = [k.decode() if isinstance(k, bytes) else k for k in frappe.cache.get_keys("*sched_rl*")]
		self.assertTrue(any(ratelimit.hash_prefix(token) in k for k in keys))
		self.assertFalse(any(token in k for k in keys))
		# 21st reschedule try on one token prefix is refused although each IP is fresh
		bad = secrets.token_urlsafe(32)
		with mock.patch.object(ratelimit, "multiplier", return_value=1):
			outcomes = []
			for i in range(30):
				self.as_request("POST")
				try:
					public.reschedule_booking(token=bad, start=start_in(), idempotency_key=idem())
				except frappe.DoesNotExistError:
					outcomes.append("nf")
				except frappe.RateLimitExceededError:
					outcomes.append("429")
		# unknown tokens count double: 10 tries use up 20
		self.assertEqual(outcomes[:10], ["nf"] * 10)
		self.assertEqual(outcomes[10], "429")

	# 7. token shape and body size ----------------------------------------------------------------------
	def test_a_token_that_is_not_43_urlsafe_chars_never_reaches_the_database(self):
		def boom(*a, **k):
			raise AssertionError("database call")

		for bad in NOT_A_TOKEN:
			for name, extra in (
				("get_booking", {}),
				("reschedule_booking", {"start": start_in(), "idempotency_key": idem()}),
				("cancel_booking", {}),
			):
				frappe.local.response = frappe._dict()
				with mock.patch.object(frappe.db, "get_value", boom), mock.patch.object(frappe.db, "sql", boom), mock.patch.object(
					frappe.db, "exists", boom
				):
					with self.assertRaises(frappe.DoesNotExistError, msg=f"{name} {bad!r}"):
						getattr(public, name)(token=bad, **extra)
				self.assertEqual(sched_code(), "NOT_FOUND")
		with mock.patch.object(frappe.db, "get_value", boom), mock.patch.object(frappe.db, "sql", boom):
			with self.assertRaises(frappe.DoesNotExistError):
				public.get_slots(event_ref=self.ref, month=start_in()[:7], reschedule_token="short")

	def test_a_body_over_32_kb_is_refused(self):
		calls = [
			("get_public_page", {"event_ref": self.ref}),
			("get_slots", {"event_ref": self.ref, "month": start_in()[:7]}),
			("create_booking", {"event_ref": self.ref, "start": start_in(), "name": "D", "email": uniq_email(), "tz": "UTC", "answers": {}, "consent": True, "idempotency_key": idem()}),
			("get_booking", {"token": secrets.token_urlsafe(32)}),
			("reschedule_booking", {"token": secrets.token_urlsafe(32), "start": start_in(), "idempotency_key": idem()}),
			("cancel_booking", {"token": secrets.token_urlsafe(32)}),
		]
		for name, kw in calls:
			self.as_request("POST", size=32 * 1024 + 1)
			self.fails("INVALID", getattr(public, name), **kw)
			self.assertEqual(frappe.local.response["sched_error"]["data"]["fields"], ["body"])
			self.as_request("POST", size=32 * 1024)  # exactly the limit passes the size check
			try:
				getattr(public, name)(**kw)
			except frappe.ValidationError:
				self.assertNotEqual(frappe.local.response.get("sched_error", {}).get("data", {}).get("fields"), ["body"])
			except frappe.DoesNotExistError:
				pass
			frappe.local.response = frappe._dict()
		# the before_request hook refuses it before any method runs
		frappe.local.request = SimpleNamespace(method="POST", content_length=40000, path="/api/method/benchpress_scheduler.api.public.create_booking", get_data=lambda cache=True: b"")
		self.fails("INVALID", public.before_request)
		frappe.local.request = SimpleNamespace(method="POST", content_length=40000, path="/api/method/frappe.ping", get_data=lambda cache=True: b"")
		public.before_request()

	# 8. SLOT_TAKEN ---------------------------------------------------------------------------------------
	def test_slot_taken_carries_the_refreshed_slots_of_that_month(self):
		start = start_in()
		self.create(start=start)
		with self.assertRaises(frappe.ValidationError) as ctx:
			self.create(start=start)
		self.assertEqual(ctx.exception.http_status_code, 409)
		err = frappe.local.response["sched_error"]
		self.assertEqual(err["code"], "SLOT_TAKEN")
		self.assertEqual(err["data"]["month"], start[:7])
		listed = [s["start"] for s in err["data"]["slots"]]
		self.assertTrue(listed)
		self.assertNotIn(start, listed)
		self.assertEqual(listed, [s["start"] for s in public.get_slots(event_ref=self.ref, month=start[:7])["slots"]])
		self.assertNotIn("@", json.dumps(err))

	def test_reschedule_slot_taken_carries_slots_and_own_slot_is_free(self):
		a = self.create(start=start_in(hour=10))
		self.create(start=start_in(hour=11))
		with self.assertRaises(frappe.ValidationError):
			public.reschedule_booking(token=a["manage_token"], start=start_in(hour=11), idempotency_key=idem())
		err = frappe.local.response["sched_error"]
		self.assertEqual(err["code"], "SLOT_TAKEN")
		listed = [s["start"] for s in err["data"]["slots"]]
		self.assertIn(start_in(hour=10), listed)  # the booking's own slot counts as free for it
		self.assertNotIn(start_in(hour=11), listed)

	# 9. exceptions are logged without the token --------------------------------------------------------------
	def test_an_exception_inside_a_guest_method_is_logged_without_the_token(self):
		token = secrets.token_urlsafe(32)
		for name, extra in (("cancel_booking", {}), ("get_booking", {}), ("reschedule_booking", {"start": start_in(), "idempotency_key": idem()})):
			target = {"cancel_booking": "cancel_by_token", "get_booking": "get_by_token", "reschedule_booking": "reschedule_by_token"}[name]
			with mock.patch.object(public.engine, target, side_effect=RuntimeError(f"db exploded for {token}")):
				with self.assertRaises(public.GuestFailure) as ctx:
					getattr(public, name)(token=token, **extra)
			self.assertEqual(ctx.exception.http_status_code, 500)
			self.assertNotIn(token, str(ctx.exception))
			self.assertIsNone(ctx.exception.__cause__)
		rows = frappe.get_all("Error Log", filters={"method": "Guest API failure"}, fields=["method", "error"], order_by="creation desc", limit=3)
		self.assertEqual(len(rows), 3)
		for row in rows:
			self.assertNotIn(token, row.error)
			self.assertIn("RuntimeError", row.error)
		whole = frappe.db.sql("select count(*) from `tabError Log` where error like %s or method like %s", (f"%{token}%", f"%{token}%"))[0][0]
		self.assertEqual(whole, 0)

	# 10. get_slots and the reschedule token ------------------------------------------------------------------
	def test_get_slots_refuses_a_get_with_a_token_and_accepts_it_by_post(self):
		made = self.create(start=start_in(hour=10))
		token = made["manage_token"]
		month = start_in()[:7]

		def boom(*a, **k):
			raise AssertionError("lookup")

		self.as_request("GET")
		with mock.patch.object(public.engine, "get_by_token", boom), mock.patch.object(frappe.db, "get_value", boom):
			self.fails("INVALID", public.get_slots, event_ref=self.ref, month=month, reschedule_token=token)
		self.assertEqual(frappe.local.response["sched_error"]["data"]["fields"], ["reschedule_token"])
		self.as_request("POST")
		out = public.get_slots(event_ref=self.ref, month=month, reschedule_token=token)
		self.assertIn(start_in(hour=10), [s["start"] for s in out["slots"]])  # own slot is free for its owner
		plain = public.get_slots(event_ref=self.ref, month=month)
		self.assertNotIn(start_in(hour=10), [s["start"] for s in plain["slots"]])
		self.fails("NOT_FOUND", public.get_slots, event_ref=self.ref, month=month, reschedule_token=secrets.token_urlsafe(32))

	# 11. .ics --------------------------------------------------------------------------------------------------
	def test_ics_is_publish_without_addresses_and_parses(self):
		import vobject

		made = self.create()
		token = made["manage_token"]
		got = public.get_booking(token=token)
		moved = public.reschedule_booking(token=token, start=start_in(hour=11), idempotency_key=idem())
		for out in (made, got, moved):
			ics = out["ics"]
			self.assertIn("METHOD:PUBLISH", ics)
			self.assertNotIn("ORGANIZER", ics)
			self.assertNotIn("ATTENDEE", ics)
			self.assertNotIn("@", ics)
			self.assertNotIn("\r\n\r\n", ics)
			self.assertTrue(all(len(line.encode()) <= 75 for line in ics.split("\r\n")))
			event = vobject.readOne(ics).vevent
			self.assertEqual(event.summary.value, self.ev.title)
		self.assertEqual(vobject.readOne(moved["ics"]).vevent.sequence.value, "1")
		self.assertEqual(vobject.readOne(made["ics"]).vevent.uid.value, vobject.readOne(moved["ics"]).vevent.uid.value)

	def test_pending_booking_has_no_ics(self):
		ev = make_event(host=self.host.name, requires_confirmation=1)
		frappe.db.commit()  # nosemgrep
		made = self.create(ref=ev.route_key)
		self.assertEqual(made["booking"]["status"], "Pending")
		self.assertEqual(made["ics"], "")
		self.assertEqual(made["booking"]["join_url"], "")

	# 12. replay ----------------------------------------------------------------------------------------------------
	def test_a_replayed_create_answers_with_replayed_true_and_an_empty_token(self):
		key, email, start = idem(), uniq_email(), start_in()
		first = self.create(idempotency_key=key, email=email, start=start)
		again = self.create(idempotency_key=key, email=email, start=start)
		self.assertFalse(first["replayed"])
		self.assertTrue(again["replayed"])
		self.assertEqual(again["manage_token"], "")
		self.assertEqual(again["booking"]["uid"], first["booking"]["uid"])
		self.assertEqual(frappe.db.count("Scheduler Booking", {"event_type": self.ev.name}), 1)
		self.fails("INVALID", public.create_booking, event_ref=self.ref, start=start_in(hour=11), name="D", email=email, tz="UTC", answers={}, consent=True, idempotency_key=key)

	# 13. the surface ----------------------------------------------------------------------------------------------------
	def test_exactly_six_guest_methods_in_this_module(self):
		mine = {n for n, f in vars(public).items() if callable(f) and f in frappe.guest_methods and getattr(f, "__module__", "") == public.__name__}
		self.assertEqual(mine, {"get_public_page", "get_slots", "create_booking", "get_booking", "reschedule_booking", "cancel_booking"})


def weekday_start(days: int, hour: int = 10) -> str:
	"""start_in() moved forward to a Monday to Friday (the test host's hours are weekdays only)."""
	return start_in(days=next_weekday(days), hour=hour)


class TestSpamChecks(GuestCase):
	"""SEC-04: form stamp, minimum fill time, the no-stamp per-IP limit, the per-owner limit, Turnstile, the lower
	event-link ceiling. SEC-11: the seat answer that does not reveal whether an email holds a seat."""

	def stamp(self, age: float, ref=None):
		from benchpress_scheduler.engine import antispam

		import time

		return antispam.make_stamp(ref or self.ref, now=time.time() - age)

	def test_the_page_hands_out_a_signed_stamp_bound_to_the_link(self):
		from benchpress_scheduler.engine import antispam

		page = public.get_public_page(event_ref=self.ref)["event"]
		self.assertEqual(page["min_fill_seconds"], antispam.MIN_FILL_SECONDS)
		self.assertEqual(page["captcha_site_key"], "")
		age = antispam.stamp_age(page["form_stamp"], self.ref)
		self.assertIsNotNone(age)
		self.assertLess(age, 5)
		self.assertIsNone(antispam.stamp_age(page["form_stamp"], "h/t12-t14a/other"))  # another link
		ts, sig = page["form_stamp"].split(".")
		self.assertIsNone(antispam.stamp_age(f"{int(ts) - 100}.{sig}", self.ref))  # a changed time
		self.assertIsNone(antispam.stamp_age(self.stamp(2 * 86400), self.ref))  # older than a day
		self.assertIsNone(antispam.stamp_age("", self.ref))

	def test_a_booking_sooner_than_the_minimum_fill_time_is_refused(self):
		self.fails("INVALID", public.create_booking, **self.args(form_stamp=self.stamp(0.5)))
		self.assertEqual(frappe.db.count("Scheduler Booking", {"event_type": self.ev.name}), 0)
		out = self.create(form_stamp=self.stamp(3))
		self.assertEqual(out["booking"]["status"], "Confirmed")

	def args(self, **kw):
		a = dict(event_ref=self.ref, start=weekday_start(4), name="Demo Invitee", email=uniq_email(), tz="Europe/Berlin",
			answers={}, consent=True, idempotency_key=idem())
		a.update(kw)
		return a

	def test_without_a_valid_stamp_a_request_counts_on_a_tighter_per_ip_limit(self):
		self.as_request("POST", ip="10.77.0.1")
		seen = []
		real = ratelimit.hit

		def spy(scope, subject_token, limit, *a, **k):
			seen.append((scope, subject_token, limit))
			return real(scope, subject_token, limit, *a, **k)

		with mock.patch.object(ratelimit, "hit", side_effect=spy), mock.patch.object(ratelimit, "multiplier", return_value=1):
			self.create(start=weekday_start(5, 10))
			self.assertIn(("create_booking.no_stamp_ip", "10.77.0.1", 10), seen)
			seen.clear()
			self.create(start=weekday_start(5, 11), form_stamp=self.stamp(10))
			self.assertNotIn("create_booking.no_stamp_ip", [s[0] for s in seen])
			self.assertIn("create_booking.email", [s[0] for s in seen])

	def test_one_email_books_one_owner_at_most_five_times_a_day(self):
		from benchpress_scheduler.engine import antispam

		email = uniq_email()
		self.create(email=email, start=weekday_start(4))
		self.create(email=email, start=weekday_start(4, 14))
		self.assertEqual(antispam.bookings_with_owner_today(self.ev, email.upper()), 2)
		self.assertEqual(antispam.bookings_with_owner_today(self.ev, uniq_email()), 0)
		with mock.patch.object(antispam, "bookings_with_owner_today", return_value=5), mock.patch.object(ratelimit, "multiplier", return_value=1):
			self.fails("RATE_LIMITED", public.create_booking, **self.args(email=email, start=weekday_start(5)))

	def test_the_event_link_ceiling_is_100_an_hour(self):
		self.assertEqual(public.CREATE_PER_EVENT_REF, 100)

	def turnstile(self, site_key="1x00000000000000000000AA", secret="1x0000000000000000000000000000000AA"):
		frappe.set_user("Administrator")
		doc = frappe.get_doc("Scheduler Settings")
		doc.turnstile_site_key = site_key
		doc.turnstile_secret_key = secret
		doc.save(ignore_permissions=True)

		def off():
			frappe.set_user("Administrator")
			d = frappe.get_doc("Scheduler Settings")
			d.turnstile_site_key, d.turnstile_secret_key = "", ""
			d.save(ignore_permissions=True)
			frappe.db.commit()  # nosemgrep

		self.addCleanup(off)
		frappe.db.commit()  # nosemgrep
		frappe.set_user("Guest")

	def test_turnstile_when_its_keys_are_set(self):
		import responses

		from benchpress_scheduler.engine import antispam

		self.turnstile()
		self.assertEqual(public.get_public_page(event_ref=self.ref)["event"]["captcha_site_key"], "1x00000000000000000000AA")
		with responses.RequestsMock() as rs:
			# no answer: refused before any counter, nothing stored, Cloudflare not asked
			self.fails("INVALID", public.create_booking, **self.args())
			self.assertEqual(frappe.local.response["sched_error"]["data"]["fields"], ["captcha"])
			rs.add(responses.POST, antispam.TURNSTILE_VERIFY_URL, json={"success": False, "error-codes": ["invalid-input-response"]})
			self.fails("INVALID", public.create_booking, **self.args(captcha="FAKE-BAD-ANSWER"))
			rs.replace(responses.POST, antispam.TURNSTILE_VERIFY_URL, json={"success": True})
			out = self.create(captcha="XXXX.DUMMY.TOKEN.XXXX", start=weekday_start(7))
			self.assertEqual(out["booking"]["status"], "Confirmed")
			sent = rs.calls[-1].request.body
			self.assertIn("secret=1x0000000000000000000000000000000AA", sent)
			self.assertIn("response=XXXX.DUMMY.TOKEN.XXXX", sent)
			rs.replace(responses.POST, antispam.TURNSTILE_VERIFY_URL, status=500, body="down")
			self.fails("INVALID", public.create_booking, **self.args(captcha="XXXX.DUMMY.TOKEN.XXXX"))  # fail closed
		self.assertEqual(frappe.db.count("Scheduler Booking", {"event_type": self.ev.name}), 1)
		# a site key without a secret leaves the check off. The Scheduler Settings controller no longer saves that pair
		# (findings.md 1.3), so it is written the way it can still be there: stored before, or in the database
		from frappe.utils.password import remove_encrypted_password

		remove_encrypted_password("Scheduler Settings", "Scheduler Settings", "turnstile_secret_key")
		frappe.db.set_single_value("Scheduler Settings", {"turnstile_site_key": "1x00000000000000000000AA", "turnstile_secret_key": ""})
		frappe.clear_document_cache("Scheduler Settings", "Scheduler Settings")
		self.assertEqual(antispam.captcha_site_key(), "")

	def test_an_email_that_holds_a_seat_gets_the_same_answer_as_a_new_booking(self):
		"""SEC-11: no "you already have a seat" for a guest; the answer has the shape of a new booking."""
		frappe.set_user("Administrator")
		group = make_event(host=self.host.name, kind="Group", seats=5)
		frappe.db.commit()  # nosemgrep
		frappe.set_user("Guest")
		ref, start, email = group.route_key, weekday_start(8), uniq_email()
		first = self.create(ref=ref, start=start, email=email)
		other = self.create(ref=ref, start=start)  # a new seat for another email
		again = self.create(ref=ref, start=start, email=email.upper(), tz="Asia/Kolkata")
		self.assertEqual(keys_of(again), keys_of(other))
		self.assertEqual((again["replayed"], again["booking"]["status"]), (False, "Confirmed"))
		self.assertEqual(again["booking"]["invitee_tz"], "Asia/Kolkata")
		self.assertNotIn(again["booking"]["uid"], (first["booking"]["uid"], other["booking"]["uid"]))
		self.assertEqual(len(again["manage_token"]), 43)
		self.assertTrue(again["ics"].startswith("BEGIN:VCALENDAR"))
		self.assertNotIn(first["booking"]["uid"], again["ics"])
		self.assertEqual(frappe.db.count("Scheduler Booking", {"event_type": group.name}), 2)
		self.fails("NOT_FOUND", public.get_booking, token=again["manage_token"])
		self.assertEqual(public.get_booking(token=first["manage_token"])["booking"]["uid"], first["booking"]["uid"])
		# the same request repeated with its own key is still a replay
		key = idem()
		self.create(ref=ref, start=weekday_start(8, 14), email=email, idempotency_key=key)
		replay = self.create(ref=ref, start=weekday_start(8, 14), email=email, idempotency_key=key)
		self.assertTrue(replay["replayed"])
