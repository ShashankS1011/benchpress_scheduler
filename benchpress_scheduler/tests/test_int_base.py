import http.server
import json
import threading
import time
import unittest

import requests
import responses

from benchpress_scheduler.integrations import base
from benchpress_scheduler.integrations.base import (
	CalendarAdapter,
	MeetingAdapter,
	ProviderError,
	WebhookSink,
	http_request,
	redact,
)

FAKE_TOKEN = "FAKE-ACCESS-TOKEN-0123456789"


class TestInterfaces(unittest.TestCase):
	def test_methods_of_plan_3_6(self):
		for proto, names in (
			(CalendarAdapter, ("freebusy", "create_event", "update_event", "cancel_event")),
			(MeetingAdapter, ("create_meeting", "delete_meeting")),
			(WebhookSink, ("deliver",)),
		):
			for n in names:
				self.assertTrue(callable(getattr(proto, n)), f"{proto.__name__}.{n}")

	def test_a_conforming_class_matches(self):
		class Sink:
			def deliver(self, webhook, event, payload):
				return {}

		self.assertIsInstance(Sink(), WebhookSink)
		self.assertNotIsInstance(object(), WebhookSink)

	def test_provider_error_fields_and_redaction(self):
		e = ProviderError("auth_failed", False, f"bad Authorization: Bearer {FAKE_TOKEN}")
		self.assertEqual((e.code, e.retryable), ("auth_failed", False))
		self.assertNotIn(FAKE_TOKEN, e.message)
		self.assertNotIn(FAKE_TOKEN, str(e))
		self.assertIsInstance(e, Exception)


class TestRedact(unittest.TestCase):
	def test_dict_keys(self):
		data = {
			"Authorization": f"Bearer {FAKE_TOKEN}",
			"access_token": FAKE_TOKEN,
			"refresh_token": "FAKE-REFRESH-TOKEN",
			"client_secret": "FAKE-SECRET",
			"code": "FAKE-CODE",
			"state": "FAKE-STATE",
			"keep": "visible",
			"nested": {"X-Api-Key": "FAKE-KEY", "list": [{"refresh_token": "FAKE-R2"}], "name": "Demo Co"},
			"status_code": 404,
		}
		out = redact(data)
		blob = json.dumps(out)
		for secret in (FAKE_TOKEN, "FAKE-REFRESH-TOKEN", "FAKE-SECRET", "FAKE-CODE", "FAKE-STATE", "FAKE-KEY", "FAKE-R2"):
			self.assertNotIn(secret, blob)
		self.assertEqual(out["keep"], "visible")
		self.assertEqual(out["nested"]["name"], "Demo Co")
		self.assertEqual(out["status_code"], 404)
		self.assertEqual(data["access_token"], FAKE_TOKEN, "input is not mutated")

	def test_text_forms(self):
		samples = [
			f"Authorization: Bearer {FAKE_TOKEN}",
			f"authorization=Basic {FAKE_TOKEN}",
			f"GET /cb?code={FAKE_TOKEN}&state=abc",
			f'{{"access_token": "{FAKE_TOKEN}", "expires_in": 3600}}',
			f"refresh_token={FAKE_TOKEN}",
			f"client_secret: {FAKE_TOKEN}",
			f"error for Bearer {FAKE_TOKEN} sent",
			f"manage_token_url=https://x.example.com/book/r#{FAKE_TOKEN}",
			f"https://user:{FAKE_TOKEN}@example.com/",
			f"{{'state': '{FAKE_TOKEN}'}}",
		]
		for s in samples:
			with self.subTest(s=s):
				self.assertNotIn(FAKE_TOKEN, redact(s))

	def test_shapes_without_a_key(self):
		for s in ("ya29.A0ARrdaM-FAKEFAKEFAKE", "1//0gFAKEFAKEFAKEFAKEFAKEFAKE"):
			self.assertNotIn(s, redact(f"failed with {s} today"))

	def test_ordinary_text_unchanged(self):
		for s in ("Slot is taken. Status code 409. State your name.", "The code is in the box", "Demo Co meeting at 10:00"):
			self.assertEqual(redact(s), s)

	def test_scalars_and_containers(self):
		self.assertEqual(redact(5), 5)
		self.assertIsNone(redact(None))
		self.assertEqual(redact(["a", {"token": "x"}]), ["a", {"token": "[redacted]"}])


class TestHttpRequest(unittest.TestCase):
	URL = "https://api.example.com/v1/things"

	@responses.activate
	def test_timeouts_applied(self):
		responses.add(responses.GET, self.URL, json={"ok": True})
		seen = {}
		orig = requests.Session.request

		def spy(self, method, url, **kw):
			seen.update(kw)
			return orig(self, method, url, **kw)

		requests.Session.request = spy
		try:
			r = http_request("GET", self.URL)
		finally:
			requests.Session.request = orig
		self.assertEqual(r.json(), {"ok": True})
		self.assertEqual(seen["timeout"], (5, 10))
		self.assertFalse(seen["allow_redirects"])

	@responses.activate
	def test_a_capped_request_stops_reading_at_the_limit(self):
		responses.add(responses.POST, self.URL, body=b"x" * 100_000, status=500)
		response = http_request("POST", self.URL, max_response_bytes=1000, raise_for_status=False)
		self.assertEqual((response.status_code, len(response.content), len(response.text)), (500, 1000, 1000))

	def test_a_capped_request_that_trickles_past_the_deadline_is_a_timeout(self):
		"""A real socket: one byte at a time under a Content-Length, so a blocking read of a full chunk never returns."""
		stop = threading.Event()

		class Trickle(http.server.BaseHTTPRequestHandler):
			def do_POST(self):
				self.send_response(200)
				self.send_header("Content-Length", "100000")
				self.end_headers()
				try:
					while not stop.is_set():
						self.wfile.write(b"x")
						self.wfile.flush()
						time.sleep(0.1)
				except OSError:
					pass

			def log_message(self, *args):
				pass

		server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Trickle)
		server.daemon_threads = True
		threading.Thread(target=server.serve_forever, daemon=True).start()
		self.addCleanup(server.server_close)
		self.addCleanup(server.shutdown)
		self.addCleanup(stop.set)
		started = time.monotonic()
		with self.assertRaises(ProviderError) as caught:
			http_request(
				"POST", f"http://127.0.0.1:{server.server_port}/", max_response_bytes=10_000_000, timeout=(1, 1.5), max_retries=0
			)
		elapsed = time.monotonic() - started
		self.assertEqual(caught.exception.code, "timeout")
		self.assertLess(elapsed, 4)

	@responses.activate
	def test_an_uncapped_request_reads_the_whole_body(self):
		responses.add(responses.GET, self.URL, body=b"y" * 100_000)
		self.assertEqual(len(http_request("GET", self.URL).content), 100_000)

	@responses.activate
	def test_429_honours_retry_after_then_succeeds(self):
		responses.add(responses.GET, self.URL, status=429, headers={"Retry-After": "7"})
		responses.add(responses.GET, self.URL, json={"ok": True})
		sleeps = []
		r = http_request("GET", self.URL, sleep=sleeps.append)
		self.assertEqual(r.status_code, 200)
		self.assertEqual(sleeps, [7.0])
		self.assertEqual(len(responses.calls), 2)

	@responses.activate
	def test_429_backs_off_without_header_and_caps_wait(self):
		for _ in range(4):
			responses.add(responses.GET, self.URL, status=429)
		sleeps = []
		with self.assertRaises(ProviderError) as ctx:
			http_request("GET", self.URL, sleep=sleeps.append, max_retries=3)
		self.assertEqual(sleeps, [1.0, 2.0, 4.0])
		self.assertEqual((ctx.exception.code, ctx.exception.retryable), ("rate_limited", True))
		self.assertEqual(len(responses.calls), 4)

	@responses.activate
	def test_retry_after_is_capped(self):
		responses.add(responses.GET, self.URL, status=429, headers={"Retry-After": "3600"})
		responses.add(responses.GET, self.URL, json={})
		sleeps = []
		http_request("GET", self.URL, sleep=sleeps.append)
		self.assertEqual(sleeps, [30.0])

	@responses.activate
	def test_status_mapping_and_redacted_message(self):
		cases = {401: ("auth_failed", False), 403: ("forbidden", False), 404: ("not_found", False), 400: ("bad_request", False), 500: ("server_error", True), 503: ("server_error", True)}
		for status, (code, retryable) in cases.items():
			with self.subTest(status=status):
				responses.reset()
				responses.add(responses.GET, self.URL, status=status, body=f'{{"access_token": "{FAKE_TOKEN}"}}')
				with self.assertRaises(ProviderError) as ctx:
					http_request("GET", self.URL, sleep=lambda s: None)
				self.assertEqual((ctx.exception.code, ctx.exception.retryable), (code, retryable))
				self.assertNotIn(FAKE_TOKEN, str(ctx.exception))

	@responses.activate
	def test_url_query_not_in_message(self):
		responses.add(responses.GET, self.URL, status=400, body="bad")
		with self.assertRaises(ProviderError) as ctx:
			http_request("GET", self.URL, params={"code": FAKE_TOKEN})
		self.assertNotIn(FAKE_TOKEN, str(ctx.exception))

	@responses.activate
	def test_raise_for_status_false_returns_response(self):
		responses.add(responses.POST, self.URL, status=207, json={"data": []})
		responses.add(responses.POST, self.URL + "2", status=400, json={"e": 1})
		self.assertEqual(http_request("POST", self.URL, json={}).status_code, 207)
		self.assertEqual(http_request("POST", self.URL + "2", raise_for_status=False).status_code, 400)

	@responses.activate
	def test_network_errors_become_provider_errors(self):
		responses.add(responses.GET, self.URL, body=requests.ConnectionError(f"boom {FAKE_TOKEN}"))
		with self.assertRaises(ProviderError) as ctx:
			http_request("GET", self.URL)
		self.assertEqual((ctx.exception.code, ctx.exception.retryable), ("network_error", True))
		responses.reset()
		responses.add(responses.GET, self.URL, body=requests.Timeout("slow"))
		with self.assertRaises(ProviderError) as ctx:
			http_request("GET", self.URL)
		self.assertEqual(ctx.exception.code, "timeout")

	@responses.activate
	def test_redirect_not_followed(self):
		responses.add(responses.GET, self.URL, status=302, headers={"Location": "https://evil.example.com/"})
		r = http_request("GET", self.URL, raise_for_status=False)
		self.assertEqual(r.status_code, 302)
		self.assertEqual(len(responses.calls), 1)


try:
	from frappe.tests import IntegrationTestCase
except ImportError:  # pragma: no cover
	IntegrationTestCase = None

if IntegrationTestCase is not None:

	class TestLogErrorRedacted(IntegrationTestCase):
		def test_row_has_no_token_even_from_locals_or_message(self):
			import frappe

			title = "T-05 redaction probe"
			frappe.db.delete("Error Log", {"method": title})
			manage_token_leak = "LEAKME-LOCAL-VARIABLE-9f8e7d6c"
			try:
				secret_in_local = manage_token_leak  # noqa: F841
				raise RuntimeError(f"upstream said access_token={FAKE_TOKEN} for Bearer {FAKE_TOKEN}")
			except RuntimeError:
				base.log_error_redacted(title)

			rows = frappe.get_all("Error Log", filters={"method": title}, fields=["name", "error"], limit=5)
			self.assertEqual(len(rows), 1)
			text = rows[0].error
			self.assertIn("RuntimeError", text)
			self.assertIn("Traceback", text)
			self.assertNotIn(FAKE_TOKEN, text)
			self.assertNotIn(manage_token_leak, text)
			self.assertIn("[redacted]", text)
			frappe.db.delete("Error Log", {"method": title})

		def test_frappes_error_hooks_never_see_the_raw_exception(self):
			"""Frappe's log_error gives the handled exception to its Sentry hook (telemetry), and Frappe 16.0 prints its
			traceback to frappe.log when that hook fails outside a request or job."""
			import sys
			import traceback
			from unittest import mock

			import frappe

			seen = []

			def spy(*args, **kwargs):
				exc = sys.exc_info()[1]
				seen.append((exc, "".join(traceback.format_exception(exc)) if exc else ""))

			with mock.patch.object(frappe, "log_error", side_effect=spy):
				try:
					raise RuntimeError(f"550 rejected, manage link /book/r#{FAKE_TOKEN}")
				except RuntimeError:
					base.log_error_redacted("Scheduler: mail failed")
			self.assertEqual(len(seen), 1)
			exc, printed = seen[0]
			self.assertIsInstance(exc, base.RedactedError)
			self.assertTrue(exc.__suppress_context__)
			self.assertNotIn(FAKE_TOKEN, printed)
			self.assertNotIn("550 rejected", printed)
