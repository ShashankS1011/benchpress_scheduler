"""T-21: Google client card, host calendar OAuth on Frappe's Connected App, free/busy, events, Meet.

Run: bench --site scheduler.localhost run-tests --app benchpress_scheduler --module benchpress_scheduler.tests.test_int_google

No network: every Google answer comes from tests/fixtures/google/*.json through the `responses` package.
Every secret in the fixtures is an obvious placeholder (FAKE...).
"""

import json
import time
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlsplit

import frappe
import requests
import responses

from benchpress_scheduler.api import integrations as api
from benchpress_scheduler.api import oauth
from benchpress_scheduler.engine.validation import utcnow
from benchpress_scheduler.integrations import busy, google, oauth_connection, state
from benchpress_scheduler.integrations.base import ProviderError
from benchpress_scheduler.jobs import outbox, runner
from benchpress_scheduler.notify import mail
from benchpress_scheduler.tests import test_int_jobs as base
from benchpress_scheduler.tests.test_doctypes import make_user

FIXTURES = Path(__file__).parent / "fixtures" / "google"
ADMIN = "t21.admin@example.com"
STAFF = "t21.staff@example.com"  # System Manager: Benchpress staff, the only role that saves the client (SEC-01)
HOST_USER = base.USER
HOST_USER2 = base.USER2
CLIENT_ID = "FAKE-GOOGLE-CLIENT-ID.apps.example.com"
CLIENT_SECRET_VALUE = "FAKE-GOOGLE-CLIENT-SECRET-VALUE"
SECRET_MARKERS = ("FAKE-ACCESS", "FAKE-REFRESH", "FAKE-GOOGLE-CLIENT-SECRET")
TOKEN_URL = "https://oauth2.googleapis.com/token"
API = "https://www.googleapis.com/calendar/v3"
MEET_URL = "https://meet.google.com/fake-abcd-efg"
APP_PROVIDER_NAMES = (google.CONNECTED_APP_PROVIDER_NAME, google.CALENDAR_APP_PROVIDER_NAME)
CALLBACK_PATH = "/api/method/frappe.integrations.doctype.connected_app.connected_app.callback/"


def fx(name: str) -> dict:
	return json.loads((FIXTURES / f"{name}.json").read_text())


def query(url: str) -> dict:
	return {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}


def token_cache_name(user: str) -> str:
	return f"{google.CALENDAR_APP_NAME}-{user}"


def store_calendar_token(user: str, body: dict, expires_in: int = 3599) -> None:
	"""What Frappe's callback stores after consent."""
	token_cache = google.calendar_app().get_token_cache(user) or frappe.get_doc(
		{"doctype": "Token Cache", "user": user, "connected_app": google.CALENDAR_APP_NAME}
	)
	token_cache.update_data({**body, "expires_in": expires_in})


class GoogleCase(base.JobCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		for email, role in ((ADMIN, "Scheduler Admin"), (STAFF, "System Manager")):
			if not frappe.db.exists("User", email):
				make_user(email, [role])
		frappe.db.commit()  # nosemgrep

	@classmethod
	def tearDownClass(cls):
		frappe.set_user("Administrator")
		cls.wipe_google()
		for email in (ADMIN, STAFF):
			if frappe.db.exists("User", email):
				frappe.delete_doc("User", email, force=True, ignore_permissions=True)
		frappe.db.commit()  # nosemgrep
		super().tearDownClass()

	@staticmethod
	def wipe_google():
		frappe.db.rollback()
		frappe.local.request = None
		for n in frappe.get_all("Scheduler Connection", filters={"provider": "Google"}, pluck="name"):
			frappe.delete_doc("Scheduler Connection", n, force=True, ignore_permissions=True)
		apps = frappe.get_all("Connected App", filters={"provider_name": ("in", APP_PROVIDER_NAMES)}, pluck="name")
		for n in frappe.get_all("Token Cache", filters={"connected_app": ("in", apps or [""])}, pluck="name"):
			frappe.delete_doc("Token Cache", n, force=True, ignore_permissions=True)
		for n in apps:
			frappe.delete_doc("Connected App", n, force=True, ignore_permissions=True)
		doc = frappe.get_doc("Google Settings")
		doc.enable, doc.client_id, doc.client_secret = 0, "", ""
		doc.flags.ignore_permissions = True
		doc.save()
		frappe.db.delete("__Auth", {"doctype": "Google Settings", "fieldname": "client_secret"})
		frappe.db.commit()  # nosemgrep

	def setUp(self):
		super().setUp()
		self.t0 = frappe.utils.add_to_date(frappe.utils.now_datetime(), seconds=-1)
		self.slept = []
		patcher = mock.patch.object(google, "_sleep", side_effect=self.slept.append)
		patcher.start()
		self.addCleanup(patcher.stop)

	def reset(self):
		frappe.set_user("Administrator")
		frappe.db.rollback()
		super().reset()
		self.wipe_google()
		frappe.db.set_value("Scheduler Booking", self.booking.name, {"external": None, "location_type": "Jitsi", "join_url": "", "conference_state": "None", "sequence": 0})
		frappe.db.set_value("Scheduler Booking Host", {"parent": self.booking.name}, {"calendar_event_id": "", "calendar_provider": ""})
		frappe.db.commit()  # nosemgrep
		frappe.cache.delete_keys(busy.CACHE_PREFIX)

	# helpers ---------------------------------------------------------------
	def set_client(self):
		google.save_client(CLIENT_ID, CLIENT_SECRET_VALUE)
		frappe.db.commit()  # nosemgrep

	def connect(self, user=HOST_USER, tokens="token_code", verified=True, expires=None):
		"""A connection as the callback leaves it: the tokens in the user's Token Cache, the row Active.
		``expires`` in the past stores a token that is already due for a refresh."""
		self.set_client()
		expires_in = 3599 if expires is None else max(0, int((expires - utcnow()).total_seconds()))
		store_calendar_token(user, fx(tokens), expires_in)
		name = oauth_connection.save_connection("Google", "host", user)
		frappe.db.commit()  # nosemgrep
		if verified:
			google.mark_verified(name, "demo.host1@example.com")
		return name

	def callback(self, user, code="FAKE-CODE", state_token="", error=None, app=None):
		"""Google sending the browser back to Frappe's callback path, as ``user``."""
		frappe.set_user(user)
		frappe.utils.set_request(method="GET", path=CALLBACK_PATH + (app or google.CALENDAR_APP_NAME))
		frappe.local.response.pop("location", None)
		try:
			oauth.connected_app_callback(code=code, state=state_token, error=error)
		finally:
			frappe.local.request = None
		return frappe.local.response.get("location")

	def begin(self, user=HOST_USER):
		self.as_user(user)
		return query(api.begin_oauth("google", "host")["url"])["state"]

	def as_user(self, user):
		frappe.set_user(user)
		self.addCleanup(frappe.set_user, "Administrator")

	def set_meet(self):
		frappe.db.set_value("Scheduler Booking", self.booking.name, {"location_type": "Google Meet", "conference_state": "Pending", "join_url": ""})
		frappe.db.commit()  # nosemgrep

	def doc(self):
		return frappe.get_doc("Scheduler Booking", self.booking.name)

	def stored_token(self, user, fieldname):
		from frappe.utils.password import get_decrypted_password

		return get_decrypted_password("Token Cache", token_cache_name(user), fieldname, raise_exception=False)

	def assert_no_secrets_logged(self):
		rows = frappe.get_all("Error Log", filters={"creation": (">=", self.t0)}, fields=["error", "method"], limit=50)
		text = "\n".join(f"{r.method}\n{r.error}" for r in rows)
		for marker in SECRET_MARKERS:
			self.assertNotIn(marker, text)


class TestSaveClient(GoogleCase):
	def test_staff_saves_google_settings_and_both_connected_apps_and_no_secret_comes_back(self):
		self.as_user(STAFF)
		out = api.save_google_client(" " + CLIENT_ID + " ", CLIENT_SECRET_VALUE)
		self.assertNotIn(CLIENT_SECRET_VALUE, json.dumps(out))
		self.assertEqual(out["provider"], "google")
		self.assertEqual(out["state"], "not_connected")
		frappe.set_user("Administrator")
		gs = frappe.get_doc("Google Settings")
		self.assertEqual(gs.enable, 1)
		self.assertEqual(gs.client_id, CLIENT_ID)
		self.assertEqual(gs.get_password("client_secret"), CLIENT_SECRET_VALUE)
		gmail_app = frappe.get_doc("Connected App", {"provider_name": "Benchpress Scheduler Gmail"})
		calendar_app = frappe.get_doc("Connected App", google.CALENDAR_APP_NAME)
		for app in (gmail_app, calendar_app):
			self.assertEqual(app.client_id, CLIENT_ID)
			self.assertEqual(app.get_password("client_secret"), CLIENT_SECRET_VALUE)
			self.assertEqual(app.revocation_uri, google.REVOKE_URL)
			self.assertEqual({p.key: p.value for p in app.query_parameters}, {"access_type": "offline", "prompt": "consent"})
		self.assertEqual([s.scope for s in gmail_app.scopes], ["https://mail.google.com/"])
		self.assertEqual(
			[s.scope for s in calendar_app.scopes],
			["https://www.googleapis.com/auth/calendar.events", "https://www.googleapis.com/auth/calendar.freebusy"],
		)
		self.assertEqual(out["redirect_uris"], [calendar_app.redirect_uri, gmail_app.redirect_uri])
		self.assertTrue(out["redirect_uris"][0].endswith(CALLBACK_PATH + "benchpress-scheduler-calendar"))
		self.assertIn("connected_app.callback/" + gmail_app.name, out["redirect_uris"][1])
		# a second save updates, it does not create other apps
		self.as_user(STAFF)
		api.save_google_client(CLIENT_ID, "FAKE-GOOGLE-CLIENT-SECRET-TWO")
		frappe.set_user("Administrator")
		self.assertEqual(frappe.db.count("Connected App", {"provider_name": ("in", APP_PROVIDER_NAMES)}), 2)

	def test_a_host_gets_403_and_nothing_is_stored(self):
		self.as_user(HOST_USER)
		with self.assertRaises(frappe.PermissionError):
			api.save_google_client(CLIENT_ID, CLIENT_SECRET_VALUE)
		frappe.set_user("Administrator")
		self.assertFalse(state.google_client_configured())
		self.assertEqual(frappe.db.count("Connected App", {"provider_name": ("in", APP_PROVIDER_NAMES)}), 0)

	def test_a_scheduler_admin_gets_403_and_sees_no_client_id_or_redirect_address(self):
		"""SEC-01: the client admin may not write Google Settings or the Connected Apps."""
		self.set_client()
		self.as_user(ADMIN)
		with self.assertRaises(frappe.PermissionError):
			api.save_google_client("FAKE-OTHER-CLIENT.apps.example.com", "FAKE-GOOGLE-CLIENT-SECRET-OTHER")
		card = api.google_card("workspace")
		self.assertEqual((card["state"], card["client_id"], card["redirect_uris"]), ("not_connected", "", []))
		listed = [c for c in api.get_cards()["cards"] if c["provider"] == "google"]
		self.assertEqual([(c["client_id"], c["redirect_uris"]) for c in listed], [("", [])])
		frappe.set_user("Administrator")
		self.assertEqual(frappe.db.get_single_value("Google Settings", "client_id"), CLIENT_ID)

	def test_guest_is_refused_and_bad_input_names_the_field(self):
		frappe.set_user("Guest")
		with self.assertRaises(frappe.PermissionError):
			api.save_google_client(CLIENT_ID, CLIENT_SECRET_VALUE)
		self.as_user(STAFF)
		for args, field in (((" ", "s"), "client_id"), ((CLIENT_ID, "  "), "client_secret")):
			with self.assertRaises(frappe.ValidationError):
				api.save_google_client(*args)
			self.assertEqual(frappe.local.response["sched_error"]["data"]["fields"], [field])

	def test_with_google_off_the_card_is_not_configured_and_lists_the_redirect_uris(self):
		self.as_user(STAFF)
		card = api.google_card("workspace")
		self.assertEqual(card["state"], "not_configured")
		self.assertEqual(len(card["redirect_uris"]), 2)
		self.assertTrue(card["redirect_uris"][0].endswith("connected_app.callback/benchpress-scheduler-calendar"))
		self.assertTrue(card["redirect_uris"][1].endswith("connected_app.callback/benchpress-scheduler-gmail"))
		cards = api.get_cards()["cards"]
		self.assertEqual([c["scope"] for c in cards if c["provider"] == "google"], ["workspace"])

	def test_changing_the_client_asks_for_a_new_connection(self):
		name = self.connect()
		self.assertEqual(state.connection_state("Google", "Host", HOST_USER)["state"], "connected")
		self.as_user(STAFF)
		api.save_google_client(CLIENT_ID, "FAKE-GOOGLE-CLIENT-SECRET-CHANGED")
		frappe.set_user("Administrator")
		self.assertEqual(frappe.db.get_value("Scheduler Connection", name, "status"), "Needs reauth")
		self.assertEqual(state.connection_state("Google", "Host", HOST_USER)["state"], "needs_reauth")

	def test_a_fresh_site_has_no_google_records_and_connecting_adds_no_event(self):
		self.assertEqual(frappe.db.count("Connected App", {"provider_name": ("in", APP_PROVIDER_NAMES)}), 0)
		self.assertEqual(frappe.db.count("Scheduler Connection", {"provider": "Google"}), 0)
		self.assertFalse(frappe.db.get_single_value("Google Settings", "enable"))
		before = (frappe.db.count("Event"), frappe.db.count("Google Calendar"))
		self.connect()
		self.set_meet()
		with responses.RequestsMock(assert_all_requests_are_fired=False) as rs:
			rs.add(responses.POST, f"{API}/calendars/primary/events", json=fx("event_meet_success"))
			names = self.plan_committed()
			for n in names:
				runner.run_job(n)
		self.assertEqual((frappe.db.count("Event"), frappe.db.count("Google Calendar")), before)
		# no install file creates any of them either
		app_dir = Path(google.__file__).resolve().parents[1]
		for p in list((app_dir / "setup").rglob("*.py")) + [app_dir / "hooks.py"]:
			text = p.read_text()
			self.assertNotIn("Connected App", text, p.name)
			self.assertNotIn("Google Calendar", text, p.name)


SIGN_IN_ID = "FAKE-SIGN-IN-CLIENT-ID.apps.example.com"
SIGN_IN_SECRET = "FAKE-GOOGLE-CLIENT-SECRET-SIGN-IN"


class TestSignInClient(GoogleCase):
	"""#45: a site that already has "Sign in with Google" offers that client for Calendar, Meet and Gmail."""

	def sign_in_key(self, label, provider="Google", client_id=SIGN_IN_ID, secret=SIGN_IN_SECRET, enabled=1):
		doc = frappe.get_doc(
			{
				"doctype": "Social Login Key",
				"provider_name": label,
				"social_login_provider": provider,
				"enable_social_login": enabled,
				"client_id": client_id,
				"client_secret": secret,
				"base_url": "https://www.googleapis.com",
				"authorize_url": "https://accounts.google.com/o/oauth2/auth",
				"access_token_url": "https://accounts.google.com/o/oauth2/token",
				"redirect_url": "/api/method/frappe.integrations.oauth2_logins.login_via_google",
			}
		)
		doc.insert(ignore_permissions=True)
		frappe.db.commit()  # nosemgrep
		self.addCleanup(self.drop_key, doc.name)
		return doc.name

	@staticmethod
	def drop_key(name):
		frappe.set_user("Administrator")
		frappe.db.delete("Social Login Key", {"name": name})
		frappe.db.delete("__Auth", {"doctype": "Social Login Key", "name": name})
		frappe.db.commit()  # nosemgrep

	def test_staff_is_offered_the_sign_in_client_and_uses_it_without_the_secret_in_any_answer(self):
		self.sign_in_key("T45 Google")
		self.as_user(STAFF)
		card = api.google_card("workspace")
		self.assertEqual((card["state"], card["sign_in_keys"], card["sign_in_client_id"]), ("not_configured", True, SIGN_IN_ID))
		self.assertNotIn(SIGN_IN_SECRET, json.dumps(api.get_cards()))
		out = api.use_sign_in_google_client()
		self.assertNotIn(SIGN_IN_SECRET, json.dumps(out))
		self.assertEqual((out["state"], out["client_id"], out["sign_in_keys"]), ("not_connected", SIGN_IN_ID, False))
		self.assertEqual(len(out["redirect_uris"]), 2)
		frappe.set_user("Administrator")
		gs = frappe.get_doc("Google Settings")
		self.assertEqual((gs.enable, gs.client_id, gs.get_password("client_secret")), (1, SIGN_IN_ID, SIGN_IN_SECRET))
		for provider_name in APP_PROVIDER_NAMES:
			app = frappe.get_doc("Connected App", {"provider_name": provider_name})
			self.assertEqual((app.client_id, app.get_password("client_secret")), (SIGN_IN_ID, SIGN_IN_SECRET))

	def test_a_scheduler_admin_learns_the_keys_exist_but_not_the_client_and_cannot_use_them(self):
		self.sign_in_key("T45 Google")
		self.as_user(ADMIN)
		card = api.google_card("workspace")
		self.assertEqual((card["sign_in_keys"], card["sign_in_client_id"], card["redirect_uris"]), (True, "", []))
		for user in (ADMIN, HOST_USER):
			self.as_user(user)
			with self.assertRaises(frappe.PermissionError):
				api.use_sign_in_google_client()
		frappe.set_user("Guest")
		with self.assertRaises(frappe.PermissionError):
			api.use_sign_in_google_client()
		frappe.set_user("Administrator")
		self.assertFalse(state.google_client_configured())

	def test_a_key_without_a_secret_or_of_another_provider_is_not_offered(self):
		self.sign_in_key("T45 Google No Secret", secret="", enabled=0)
		self.sign_in_key("T45 GitHub", provider="GitHub")
		self.as_user(STAFF)
		card = api.google_card("workspace")
		self.assertEqual((card["sign_in_keys"], card["sign_in_client_id"]), (False, ""))
		with self.assertRaises(frappe.ValidationError):
			api.use_sign_in_google_client()
		self.assertEqual(frappe.local.response["sched_error"]["code"], "INVALID")
		frappe.set_user("Administrator")
		self.assertFalse(state.google_client_configured())

	def test_the_enabled_sign_in_key_wins_over_a_newer_disabled_one(self):
		self.sign_in_key("T45 Google On", client_id="FAKE-ENABLED.apps.example.com")
		self.sign_in_key("T45 Google Off", client_id="FAKE-DISABLED.apps.example.com", enabled=0)
		self.as_user(STAFF)
		self.assertEqual(api.google_card("workspace")["sign_in_client_id"], "FAKE-ENABLED.apps.example.com")

	def test_once_google_has_its_own_client_nothing_is_offered(self):
		self.set_client()
		self.sign_in_key("T45 Google")
		self.as_user(STAFF)
		card = api.google_card("workspace")
		self.assertEqual((card["state"], card["client_id"], card["sign_in_keys"], card["sign_in_client_id"]), ("not_connected", CLIENT_ID, False, ""))


class TestBeginOauth(GoogleCase):
	def test_the_url_is_the_calendar_apps_with_exactly_events_and_freebusy(self):
		self.set_client()
		self.as_user(HOST_USER)
		url = api.begin_oauth("google", "host")["url"]
		self.assertTrue(url.startswith("https://accounts.google.com/o/oauth2/v2/auth?"), url)
		q = query(url)
		self.assertEqual(
			q["scope"].split(" "),
			["https://www.googleapis.com/auth/calendar.events", "https://www.googleapis.com/auth/calendar.freebusy"],
		)
		self.assertEqual((q["access_type"], q["prompt"], q["response_type"]), ("offline", "consent", "code"))
		self.assertEqual(q["client_id"], CLIENT_ID)
		self.assertTrue(q["redirect_uri"].endswith(CALLBACK_PATH + "benchpress-scheduler-calendar"))
		self.assertNotIn(CLIENT_SECRET_VALUE, url)
		frappe.set_user("Administrator")
		self.assertEqual(frappe.db.get_value("Token Cache", token_cache_name(HOST_USER), "state"), q["state"])

	def test_not_configured_workspace_scope_and_wrong_roles(self):
		self.as_user(HOST_USER)
		with self.assertRaises(frappe.ValidationError):
			api.begin_oauth("google", "host")  # no client yet
		self.assertEqual(frappe.local.response["sched_error"]["code"], "NOT_CONFIGURED")
		with self.assertRaises(frappe.PermissionError):
			api.begin_oauth("google", "workspace")  # a host may not ask for workspace scope
		frappe.set_user("Guest")
		with self.assertRaises(frappe.PermissionError):
			api.begin_oauth("google", "host")

	def test_two_hosts_at_the_same_time_keep_separate_states_and_tokens(self):
		self.set_client()
		state_a = self.begin(HOST_USER)
		state_b = self.begin(HOST_USER2)
		self.assertNotEqual(state_a, state_b)
		with responses.RequestsMock(assert_all_requests_are_fired=False) as rs:
			bodies = iter([fx("token_code_b"), fx("token_code")])  # B's code is exchanged first
			rs.add_callback(responses.POST, TOKEN_URL, callback=lambda r: (200, {}, json.dumps(next(bodies))), content_type="application/json")
			rs.add(responses.GET, f"{API}/calendars/primary/events", json=fx("events_list"))
			# A cannot use B's state
			self.assertTrue(self.callback(HOST_USER, "code-x", state_b).endswith("oauth=failed"))
			self.assertTrue(self.callback(HOST_USER2, "code-b", state_b).endswith("oauth=ok"))
			# A's own state was used up by the failed try: A starts again and connects
			state_a = self.begin(HOST_USER)
			self.assertTrue(self.callback(HOST_USER, "code-a", state_a).endswith("oauth=ok"))
			self.assertTrue(self.callback(HOST_USER, "code-a", state_a).endswith("oauth=failed"))  # a replay
		frappe.set_user("Administrator")
		conn_a = state.get_connection("Google", "Host", HOST_USER)
		conn_b = state.get_connection("Google", "Host", HOST_USER2)
		self.assertNotEqual(conn_a["name"], conn_b["name"])
		self.assertEqual(self.stored_token(HOST_USER2, "refresh_token"), "FAKE-REFRESH-G2")
		self.assertEqual(self.stored_token(HOST_USER, "refresh_token"), "FAKE-REFRESH-G1")
		self.assertEqual(state.connection_state("Google", "Host", HOST_USER)["state"], "connected")
		self.assertEqual(conn_a["account_label"], "demo.host1@example.com")


class TestCallback(GoogleCase):
	def test_a_signed_out_browser_is_sent_to_login_and_back_and_nothing_is_stored(self):
		self.set_client()
		self.assertIn(oauth.connected_app_callback, frappe.guest_methods)  # as Frappe's own callback
		self.callback("Guest", "code", "s" * 43)
		frappe.set_user("Administrator")
		location = frappe.local.response["location"]
		self.assertTrue(location.startswith("/login?"), location)
		self.assertIn("connected_app.callback%2Fbenchpress-scheduler-calendar", location)
		self.assertEqual(frappe.db.count("Scheduler Connection", {"provider": "Google"}), 0)

	def test_a_code_without_the_state_is_refused_once_a_flow_has_finished(self):
		"""Frappe compares state to the Token Cache's, and None equals None after a finished flow: a host must not be
		handed another account's code that way."""
		self.connect()
		with responses.RequestsMock() as rs:  # no token call is made at all
			for state_token in (None, "", "x" * 43):
				self.assertTrue(self.callback(HOST_USER, "FAKE-ATTACKER-CODE", state_token).endswith("oauth=failed"))
			self.assertEqual(len(rs.calls), 0)
		frappe.set_user("Administrator")
		self.assertEqual(self.stored_token(HOST_USER, "refresh_token"), "FAKE-REFRESH-G1")
		self.assertEqual(state.connection_state("Google", "Host", HOST_USER)["state"], "connected")

	def test_the_gmail_app_refuses_a_code_without_the_state_too(self):
		self.set_client()
		gmail_cache = frappe.get_doc({"doctype": "Token Cache", "user": HOST_USER, "connected_app": google.CONNECTED_APP_NAME})
		gmail_cache.update_data(fx("token_code"))  # a finished Gmail flow: state is None
		with responses.RequestsMock() as rs:
			self.assertTrue(self.callback(HOST_USER, "FAKE-ATTACKER-CODE", None, app=google.CONNECTED_APP_NAME).endswith("oauth=failed"))
			self.assertEqual(len(rs.calls), 0)
		frappe.set_user("Administrator")
		self.assertEqual(frappe.get_doc("Token Cache", gmail_cache.name).get_password("refresh_token"), "FAKE-REFRESH-G1")

	def test_a_state_older_than_ten_minutes_is_refused(self):
		self.set_client()
		state_token = self.begin()
		frappe.set_user("Administrator")
		frappe.db.set_value("Token Cache", token_cache_name(HOST_USER), "modified", frappe.utils.add_to_date(None, minutes=-11), update_modified=False)
		frappe.db.commit()  # nosemgrep
		with responses.RequestsMock() as rs:
			self.assertTrue(self.callback(HOST_USER, "c", state_token).endswith("oauth=failed"))
			self.assertEqual(len(rs.calls), 0)

	def test_frappes_callback_is_replaced_by_the_wrapper(self):
		self.assertEqual(
			frappe.override_whitelisted_method("frappe.integrations.doctype.connected_app.connected_app.callback"),
			"benchpress_scheduler.api.oauth.connected_app_callback",
		)

	def test_callback_never_raises_and_redirects_failed(self):
		self.set_client()
		state_token = self.begin()
		for code, state_token_sent in (("", ""), ("c", "short"), ("c", "x" * 43)):
			self.assertTrue(self.callback(HOST_USER, code, state_token_sent).endswith("oauth=failed"))
		state_token = self.begin()
		with responses.RequestsMock() as rs:
			rs.add(responses.POST, TOKEN_URL, json=fx("token_invalid_grant"), status=400)
			self.assertTrue(self.callback(HOST_USER, "bad-code", state_token).endswith("oauth=failed"))
		state_token = self.begin()
		with mock.patch.object(google, "finish", side_effect=RuntimeError("boom")), responses.RequestsMock() as rs:
			rs.add(responses.POST, TOKEN_URL, json=fx("token_code"))
			self.assertTrue(self.callback(HOST_USER, "c", state_token).endswith("oauth=failed"))
		self.assertEqual(frappe.db.count("Scheduler Connection", {"provider": "Google"}), 0)
		self.assertEqual(frappe.local.message_log, [])
		self.assert_no_secrets_logged()

	def test_a_refused_consent_uses_the_state_up(self):
		self.set_client()
		state_token = self.begin()
		self.assertTrue(self.callback(HOST_USER, "", state_token, error="access_denied").endswith("oauth=failed"))
		frappe.set_user("Administrator")
		self.assertIsNone(frappe.db.get_value("Token Cache", token_cache_name(HOST_USER), "state"))
		with responses.RequestsMock() as rs:  # the state no longer matches: no token call
			self.assertTrue(self.callback(HOST_USER, "c", state_token).endswith("oauth=failed"))
			self.assertEqual(len(rs.calls), 0)

	def test_one_scope_only_is_refused_and_its_tokens_dropped(self):
		self.set_client()
		state_token = self.begin()
		with responses.RequestsMock() as rs:
			rs.add(responses.POST, TOKEN_URL, json=fx("token_code_one_scope"))
			self.assertTrue(self.callback(HOST_USER, "c", state_token).endswith("oauth=failed"))
		frappe.set_user("Administrator")
		self.assertEqual(frappe.db.count("Scheduler Connection", {"provider": "Google"}), 0)
		self.assertFalse(frappe.db.exists("Token Cache", token_cache_name(HOST_USER)))

	def test_a_reconnect_with_one_scope_leaves_the_old_row_needing_reauth(self):
		name = self.connect()
		state_token = self.begin()
		with responses.RequestsMock() as rs:
			rs.add(responses.POST, TOKEN_URL, json=fx("token_code_one_scope"))
			self.assertTrue(self.callback(HOST_USER, "c", state_token).endswith("oauth=failed"))
		frappe.set_user("Administrator")
		self.assertEqual(state.connection_state("Google", "Host", HOST_USER)["state"], "needs_reauth")
		self.assertEqual(frappe.db.get_value("Scheduler Connection", name, "status"), "Needs reauth")

	def other_app_callback(self, user, state_token):
		"""Another Connected App on the site, for a Desk user with no Scheduler role. Frappe's callback is faked."""
		frappe.set_user(user)
		with mock.patch.object(oauth, "frappe_connected_app_callback", return_value="frappe") as frappe_callback:
			frappe.utils.set_request(method="GET", path=CALLBACK_PATH + "someone-elses-app")
			try:
				return oauth.connected_app_callback(code="c", state=state_token), frappe_callback
			finally:
				frappe.local.request = None
				frappe.set_user("Administrator")

	def test_another_connected_app_keeps_frappes_callback_with_no_scheduler_role(self):
		desk_user = "t21.desk@example.com"
		if not frappe.db.exists("User", desk_user):
			make_user(desk_user, ["Desk User"])
		self.addCleanup(frappe.delete_doc, "User", desk_user, force=True, ignore_permissions=True)
		token_cache = frappe.get_doc({"doctype": "Token Cache", "user": desk_user, "connected_app": "someone-elses-app", "state": "S" * 30})
		token_cache.flags.ignore_links = True
		token_cache.insert(ignore_permissions=True)
		self.addCleanup(frappe.delete_doc, "Token Cache", token_cache.name, force=True, ignore_permissions=True)
		answer, frappe_callback = self.other_app_callback(desk_user, "S" * 30)
		self.assertEqual(answer, "frappe")
		frappe_callback.assert_called_once_with(code="c", state="S" * 30)
		# the same user without the state: refused before Frappe's callback
		with self.assertRaises(frappe.ValidationError):
			self.other_app_callback(desk_user, None)
		# a guest is handed to Frappe, which sends it to /login
		answer, frappe_callback = self.other_app_callback("Guest", None)
		frappe_callback.assert_called_once_with(code="c", state=None)


class TestFreeBusy(GoogleCase):
	WINDOW = (datetime(2026, 12, 7, 0, 0), datetime(2026, 12, 8, 0, 0))

	def test_busy_blocks_come_back_as_naive_utc(self):
		name = self.connect()
		with responses.RequestsMock() as rs:
			rs.add(responses.POST, f"{API}/freeBusy", json=fx("freebusy"))
			blocks = google.GoogleCalendar().freebusy(frappe.get_doc("Scheduler Connection", name), *self.WINDOW)
			sent = json.loads(rs.calls[0].request.body)
			self.assertEqual(rs.calls[0].request.headers["Authorization"], "Bearer FAKE-ACCESS-G1")
		self.assertEqual(blocks, [(datetime(2026, 12, 7, 10), datetime(2026, 12, 7, 11)), (datetime(2026, 12, 7, 13, 30), datetime(2026, 12, 7, 14))])
		self.assertEqual(sent["items"], [{"id": "primary"}])
		self.assertEqual(sent["timeZone"], "UTC")

	def test_get_busy_caches_five_minutes_and_slots_lose_the_busy_time(self):
		self.connect()
		with responses.RequestsMock() as rs:
			rs.add(responses.POST, f"{API}/freeBusy", json=fx("freebusy"))
			first = busy.get_busy([self.host.name], *self.WINDOW)
			second = busy.get_busy([self.host.name], *self.WINDOW)  # served from the cache: a second call would fail the mock
			self.assertEqual(len(rs.calls), 1)
		self.assertEqual(first, second)
		self.assertEqual(first[self.host.name][0], (datetime(2026, 12, 7, 10), datetime(2026, 12, 7, 11)))
		self.assertEqual(busy.CACHE_SECONDS, 300)

	def test_calendar_not_found_is_an_error_not_free_time(self):
		name = self.connect()
		with responses.RequestsMock() as rs:
			rs.add(responses.POST, f"{API}/freeBusy", json=fx("freebusy_not_found"))
			with self.assertRaises(ProviderError):
				google.GoogleCalendar().freebusy(frappe.get_doc("Scheduler Connection", name), *self.WINDOW)

	def test_a_slow_answer_uses_the_last_good_answer_else_own_bookings(self):
		self.connect()
		key_window = self.WINDOW

		def slow(_request):
			raise requests.Timeout("slow")

		with responses.RequestsMock() as rs:
			rs.add_callback(responses.POST, f"{API}/freeBusy", callback=slow)
			self.assertEqual(busy.get_busy([self.host.name], *key_window), {})
		frappe.cache.delete_keys(busy.CACHE_PREFIX)
		with responses.RequestsMock() as rs:
			rs.add(responses.POST, f"{API}/freeBusy", json=fx("freebusy"))
			good = busy.get_busy([self.host.name], *key_window)
		key = busy._key(self.host.name, "Google", *key_window)
		frappe.cache.delete_value(key)
		with responses.RequestsMock() as rs:
			rs.add_callback(responses.POST, f"{API}/freeBusy", callback=slow)
			self.assertEqual(busy.get_busy([self.host.name], *key_window), good)

	def test_the_http_timeout_is_cut_to_the_three_second_budget(self):
		self.connect()
		seen = {}

		def fake_http(method, url, **kw):
			seen.update(kw)
			response = requests.Response()
			response.status_code = 200
			response._content = json.dumps(fx("freebusy")).encode()
			return response

		with mock.patch.object(oauth_connection, "http", side_effect=fake_http):
			busy.get_busy([self.host.name], *self.WINDOW)
		self.assertTrue(seen["timeout"][1] <= busy.BUDGET_SECONDS)
		self.assertEqual(seen["max_retries"], 0)

	def queued_refreshes(self):
		return [c.kwargs for c in frappe.enqueue.call_args_list if c.args and c.args[0] == google.CALENDAR_REFRESH_JOB]

	def test_inside_the_budget_an_expired_token_is_refreshed_by_a_job_not_inline(self):
		"""Frappe's refresh can wait 30 s for its file lock: the guest slot path never refreshes."""
		self.connect(expires=utcnow() - timedelta(minutes=5))
		with responses.RequestsMock() as rs:
			self.assertEqual(busy.get_busy([self.host.name], *self.WINDOW), {})
			self.assertEqual(len(rs.calls), 0)
		queued = self.queued_refreshes()
		self.assertEqual(len(queued), 1)
		self.assertEqual(
			(queued[0]["job_id"], queued[0]["deduplicate"], queued[0]["user"], queued[0]["force"]),
			(f"token_refresh:{token_cache_name(HOST_USER)}", True, HOST_USER, False),
		)
		self.assertEqual(state.get_connection("Google", "Host", HOST_USER)["status"], "Active")

	def test_the_refresh_job_runs_with_a_timeout_and_a_hang_is_not_reauth(self):
		self.connect(expires=utcnow() - timedelta(minutes=5))
		seen = {}

		def hang(request, **kwargs):
			seen["timeout"] = kwargs.get("timeout")
			raise requests.ReadTimeout("hung")

		with mock.patch("requests.adapters.HTTPAdapter.send", side_effect=hang):
			google.refresh_access_token(HOST_USER)
		self.assertEqual(tuple(seen["timeout"]), oauth_connection.TIMEOUT)
		self.assertEqual(state.get_connection("Google", "Host", HOST_USER)["status"], "Active")
		self.assertTrue(frappe.db.exists("Token Cache", token_cache_name(HOST_USER)))
		self.assert_no_secrets_logged()

	def test_a_spent_budget_asks_nothing(self):
		name = self.connect()
		frappe.local.flags.sched_deadline = time.monotonic()
		self.addCleanup(setattr, frappe.local.flags, "sched_deadline", None)
		with responses.RequestsMock() as rs:
			with self.assertRaises(ProviderError) as ctx:
				google.call(name, "POST", "/freeBusy", json_body={})
			self.assertEqual(len(rs.calls), 0)
		self.assertTrue(ctx.exception.retryable)

	def test_a_token_inside_the_margin_is_used_while_a_job_refreshes_it(self):
		self.connect(expires=utcnow() + timedelta(seconds=oauth_connection.REFRESH_MARGIN_SECONDS - 30))
		with responses.RequestsMock() as rs:
			rs.add(responses.POST, f"{API}/freeBusy", json=fx("freebusy"))
			self.assertTrue(busy.get_busy([self.host.name], *self.WINDOW))
			self.assertEqual(rs.calls[0].request.headers["Authorization"], "Bearer FAKE-ACCESS-G1")
		self.assertEqual(len(self.queued_refreshes()), 1)
		with responses.RequestsMock() as rs:  # the job, outside the budget
			rs.add(responses.POST, TOKEN_URL, json=fx("token_refresh"))
			google.refresh_access_token(HOST_USER)
		self.assertEqual(self.stored_token(HOST_USER, "access_token"), "FAKE-ACCESS-NEW")
		self.assertEqual(self.stored_token(HOST_USER, "refresh_token"), "FAKE-REFRESH-G1")  # kept

	def test_outside_a_budget_a_token_inside_the_margin_is_refreshed_before_use(self):
		name = self.connect(expires=utcnow() + timedelta(seconds=oauth_connection.REFRESH_MARGIN_SECONDS - 30))
		with responses.RequestsMock() as rs:
			rs.add(responses.POST, TOKEN_URL, json=fx("token_refresh"))
			self.assertEqual(google.get_access_token(name), "FAKE-ACCESS-NEW")

	def test_a_token_outside_the_margin_is_used_as_is(self):
		self.connect(expires=utcnow() + timedelta(seconds=oauth_connection.REFRESH_MARGIN_SECONDS + 120))
		with responses.RequestsMock() as rs:
			rs.add(responses.POST, f"{API}/freeBusy", json=fx("freebusy"))
			busy.get_busy([self.host.name], *self.WINDOW)
			self.assertEqual(len(rs.calls), 1)
		self.assertEqual(self.queued_refreshes(), [])

	def test_invalid_grant_gives_needs_reauth_tells_the_host_and_own_bookings(self):
		name = self.connect(expires=utcnow() - timedelta(minutes=5))
		self.assertEqual(busy.get_busy([self.host.name], *self.WINDOW), {})
		with mock.patch("benchpress_scheduler.notify.connection.queue_check") as queue_check, responses.RequestsMock() as rs:
			rs.add(responses.POST, TOKEN_URL, json=fx("token_invalid_grant"), status=400)
			google.refresh_access_token(HOST_USER)  # the queued job
		queue_check.assert_called_once()  # R-06: the host is told once
		self.assertEqual(frappe.db.get_value("Scheduler Connection", name, "status"), "Needs reauth")
		self.assertEqual(state.connection_state("Google", "Host", HOST_USER)["state"], "needs_reauth")
		# Frappe deletes the Token Cache in a job: the row still says reconnect afterwards
		from frappe.integrations.doctype.connected_app import connected_app

		if hasattr(connected_app, "delete_token_cache"):  # Frappe 16.54+ deletes it in a job
			queued = [c.args[0] for c in frappe.enqueue.call_args_list if c.args]
			self.assertIn("frappe.integrations.doctype.connected_app.connected_app.delete_token_cache", queued)
		frappe.delete_doc("Token Cache", token_cache_name(HOST_USER), force=True, ignore_permissions=True)
		self.assertEqual(state.connection_state("Google", "Host", HOST_USER)["state"], "needs_reauth")
		self.assertTrue(state.host_calendar_connection(self.host.name))
		with responses.RequestsMock() as rs:  # now it is not even asked
			self.assertEqual(busy.get_busy([self.host.name], datetime(2026, 12, 9), datetime(2026, 12, 10)), {})
			self.assertEqual(len(rs.calls), 0)
		self.assert_no_secrets_logged()

	def test_a_missing_token_cache_gives_needs_reauth(self):
		name = self.connect()
		frappe.delete_doc("Token Cache", token_cache_name(HOST_USER), force=True, ignore_permissions=True)
		with self.assertRaises(ProviderError) as ctx:
			google.get_access_token(name)
		self.assertEqual(ctx.exception.code, "needs_reauth")
		self.assertEqual(frappe.db.get_value("Scheduler Connection", name, "status"), "Needs reauth")

	def test_a_401_inside_the_budget_queues_a_forced_refresh(self):
		name = self.connect()
		with responses.RequestsMock() as rs:
			rs.add(responses.POST, f"{API}/freeBusy", json=fx("error_401"), status=401)
			self.assertEqual(busy.get_busy([self.host.name], *self.WINDOW), {})
			self.assertEqual(len(rs.calls), 1)
		self.assertEqual([q["force"] for q in self.queued_refreshes()], [True])
		self.assertEqual(frappe.db.get_value("Scheduler Connection", name, "status"), "Active")

	def test_a_401_after_the_refresh_gives_needs_reauth(self):
		name = self.connect()
		doc = frappe.get_doc("Scheduler Connection", name)
		with responses.RequestsMock() as rs:  # outside a budget, as in a job
			rs.add(responses.POST, f"{API}/freeBusy", json=fx("error_401"), status=401)
			rs.add(responses.POST, TOKEN_URL, json=fx("token_refresh"))
			rs.add(responses.POST, f"{API}/freeBusy", json=fx("error_401"), status=401)
			with self.assertRaises(ProviderError):
				google.GoogleCalendar().freebusy(doc, *self.WINDOW)
		self.assertEqual(frappe.db.get_value("Scheduler Connection", name, "status"), "Needs reauth")
		self.assertEqual(self.stored_token(HOST_USER, "access_token"), "FAKE-ACCESS-NEW")  # the forced refresh did store it

	def test_expired_token_is_refreshed_once(self):
		name = self.connect(expires=utcnow() - timedelta(minutes=5))
		with responses.RequestsMock() as rs:
			rs.add(responses.POST, TOKEN_URL, json=fx("token_refresh"))
			rs.add(responses.POST, f"{API}/freeBusy", json=fx("freebusy"))
			google.GoogleCalendar().freebusy(frappe.get_doc("Scheduler Connection", name), *self.WINDOW)
			form = parse_qs(rs.calls[0].request.body)
			self.assertEqual(form["grant_type"], ["refresh_token"])
			self.assertEqual(form["refresh_token"], ["FAKE-REFRESH-G1"])
			self.assertEqual(rs.calls[1].request.headers["Authorization"], "Bearer FAKE-ACCESS-NEW")


class TestDisconnect(GoogleCase):
	def test_revokes_at_google_and_removes_the_token_cache_and_the_row(self):
		name = self.connect()
		with responses.RequestsMock() as rs:
			rs.add(responses.POST, google.REVOKE_URL, json={})
			google.disconnect(name)
			self.assertEqual(parse_qs(rs.calls[0].request.body)["token"], ["FAKE-REFRESH-G1"])
		self.assertFalse(frappe.db.exists("Scheduler Connection", name))
		self.assertFalse(frappe.db.exists("Token Cache", token_cache_name(HOST_USER)))
		self.assertEqual(frappe.db.count("__Auth", {"doctype": "Token Cache", "name": token_cache_name(HOST_USER)}), 0)

	def test_google_being_down_does_not_keep_the_host_connected(self):
		name = self.connect()
		with responses.RequestsMock() as rs:
			rs.add(responses.POST, google.REVOKE_URL, body=requests.ConnectionError("down"))
			google.disconnect(name)
		self.assertFalse(frappe.db.exists("Scheduler Connection", name))
		self.assertFalse(frappe.db.exists("Token Cache", token_cache_name(HOST_USER)))


class TestEvents(GoogleCase):
	def conn(self):
		return frappe.get_doc("Scheduler Connection", self.connect())

	def test_insert_is_silent_and_a_meet_booking_carries_a_create_request(self):
		conn = self.conn()
		self.set_meet()
		with responses.RequestsMock() as rs:
			rs.add(responses.POST, f"{API}/calendars/primary/events", json=fx("event_meet_pending"))
			info = google.GoogleCalendar().create_event(conn, self.doc(), self.host.name, meet=True)
			req = rs.calls[0].request
			body = json.loads(req.body)
		q = query(req.url)
		self.assertEqual(q["sendUpdates"], "none")
		self.assertEqual(q["conferenceDataVersion"], "1")
		cr = body["conferenceData"]["createRequest"]
		self.assertEqual(cr["requestId"], self.booking.booking_uid)
		self.assertEqual(cr["conferenceSolutionKey"], {"type": "hangoutsMeet"})
		self.assertEqual(body["attendees"][0]["email"], "demo.invitee@example.com")
		self.assertEqual(body["id"], google.event_id_for(self.booking.booking_uid, self.host.name))
		self.assertEqual(info["meet_state"], "pending")

	def test_a_non_meet_booking_has_no_create_request(self):
		conn = self.conn()
		with responses.RequestsMock() as rs:
			rs.add(responses.POST, f"{API}/calendars/primary/events", json=fx("event_plain"))
			google.GoogleCalendar().create_event(conn, self.doc(), self.host.name, meet=False)
			body = json.loads(rs.calls[0].request.body)
			self.assertEqual(query(rs.calls[0].request.url)["sendUpdates"], "none")
		self.assertNotIn("conferenceData", body)

	def test_a_duplicate_id_finds_the_existing_event(self):
		conn = self.conn()
		with responses.RequestsMock() as rs:
			rs.add(responses.POST, f"{API}/calendars/primary/events", json=fx("error_409"), status=409)
			rs.add(responses.GET, f"{API}/calendars/primary/events/{google.event_id_for(self.booking.booking_uid, self.host.name)}", json=fx("event_plain"))
			info = google.GoogleCalendar().create_event(conn, self.doc(), self.host.name)
		self.assertEqual(info["event_id"], "bpFAKE")

	def test_jobs_create_patch_and_delete_with_the_stored_id(self):
		self.connect()
		with responses.RequestsMock() as rs:
			rs.add(responses.POST, f"{API}/calendars/primary/events", json=fx("event_plain"))
			n = self.make_job("calendar", provider="Google")
			self.assertEqual(runner.run_job(n), "ran")
			self.assertEqual(base.job_status(n), "Sent")
		row = frappe.db.get_value("Scheduler Booking Host", {"parent": self.booking.name}, ["calendar_event_id", "calendar_provider"], as_dict=True)
		self.assertEqual((row.calendar_event_id, row.calendar_provider), ("bpFAKE", "Google"))
		# reschedule: PATCH of the stored id, still silent
		frappe.db.set_value("Scheduler Booking", self.booking.name, "start_utc", datetime(2026, 12, 8, 10))
		frappe.db.set_value("Scheduler Booking", self.booking.name, "end_utc", datetime(2026, 12, 8, 10, 30))
		with responses.RequestsMock() as rs:
			rs.add(responses.PATCH, f"{API}/calendars/primary/events/bpFAKE", json=fx("event_plain"))
			n = self.make_job("calendar", provider="Google", action="rescheduled")
			runner.run_job(n)
			self.assertEqual(base.job_status(n), "Sent")
			self.assertEqual(query(rs.calls[0].request.url)["sendUpdates"], "none")
			self.assertEqual(json.loads(rs.calls[0].request.body)["start"]["dateTime"], "2026-12-08T10:00:00Z")
		# cancel: DELETE
		with responses.RequestsMock() as rs:
			rs.add(responses.DELETE, f"{API}/calendars/primary/events/bpFAKE", status=204)
			n = self.make_job("calendar", provider="Google", action="cancelled")
			runner.run_job(n)
			self.assertEqual(base.job_status(n), "Sent")
			self.assertEqual(query(rs.calls[0].request.url)["sendUpdates"], "none")

	def test_cancel_with_nothing_sent_is_skipped_and_gone_events_are_fine(self):
		self.connect()
		n = self.make_job("calendar", provider="Google", action="cancelled")
		runner.run_job(n)
		self.assertEqual(base.job_status(n), "Skipped")
		frappe.db.set_value("Scheduler Booking Host", {"parent": self.booking.name}, {"calendar_event_id": "gone1", "calendar_provider": "Google"})
		with responses.RequestsMock() as rs:
			rs.add(responses.DELETE, f"{API}/calendars/primary/events/gone1", status=410)
			n = self.make_job("calendar", provider="Google", action="cancelled")
			runner.run_job(n)
		self.assertEqual(base.job_status(n), "Sent")

	def test_rate_limit_is_retryable_and_a_401_needs_reauth(self):
		self.connect()
		with responses.RequestsMock() as rs:
			rs.add(responses.POST, f"{API}/calendars/primary/events", json=fx("error_403_rate"), status=403)
			n = self.make_job("calendar", provider="Google")
			runner.run_job(n)
		self.assertEqual(base.job_status(n), "Retrying")
		with responses.RequestsMock() as rs:
			rs.add(responses.POST, f"{API}/calendars/primary/events", json=fx("error_401"), status=401)
			rs.add(responses.POST, TOKEN_URL, json=fx("token_refresh"))
			rs.add(responses.POST, f"{API}/calendars/primary/events", json=fx("error_401"), status=401)
			runner.run_job(n, force=True)
		self.assertEqual(base.job_status(n), "Failed")
		self.assertEqual(state.connection_state("Google", "Host", HOST_USER)["state"], "needs_reauth")
		self.assert_no_secrets_logged()

	def test_a_host_without_a_connection_is_skipped_honestly(self):
		n = self.make_job("calendar", provider="Google")
		runner.run_job(n)
		self.assertEqual(base.job_status(n), "Skipped")


class TestMeet(GoogleCase):
	"""Pending then success gives one confirmation mail with the link; the timeout gives a mail without it and then
	an updated REQUEST with sequence + 1."""

	def setUp(self):
		super().setUp()
		base.fake_outgoing_account(self)
		self.sent = []
		self.addCleanup(self.drop_late_jobs)

		def fake_sendmail(**kw):
			# the HTML part Frappe renders from template and args
			self.sent.append({**kw, "message": mail.render(kw["template"].removeprefix(mail.TEMPLATE_PREFIX), kw["args"])})
			return frappe._dict(name=f"EQ-{len(self.sent)}")

		patcher = mock.patch.object(frappe, "sendmail", side_effect=fake_sendmail)
		patcher.start()
		self.addCleanup(patcher.stop)
		self.connect()
		self.set_meet()

	def drop_late_jobs(self):
		pass

	def jobs(self, kind):
		return frappe.get_all("Scheduler Job", filters={"booking": self.booking.name, "kind": kind}, fields=["name", "status", "idempotency_key", "payload", "reason"], order_by="creation asc")

	def invitee_mails(self):
		return [m for m in self.sent if "demo.invitee@example.com" in m["recipients"]]

	def plan(self):
		names = self.plan_committed(token="RAW-MANAGE-TOKEN-0123456789abcdef")
		self.mail_job = next(j.name for j in self.jobs("mail") if json.loads(j.payload).get("recipient") == "invitee")
		self.meeting_job = self.jobs("meeting")[0].name
		return names

	def test_pending_then_success_gives_exactly_one_mail_with_the_link(self):
		self.plan()
		self.assertEqual(self.jobs("meeting")[0].idempotency_key.endswith(":meeting"), True)
		# the mail is ready first and waits for the Meet link
		runner.run_job(self.mail_job)
		self.assertEqual(base.job_status(self.mail_job), "Retrying")
		self.assertEqual(self.invitee_mails(), [])
		with responses.RequestsMock() as rs:
			rs.add(responses.POST, f"{API}/calendars/primary/events", json=fx("event_meet_pending"))
			rs.add(responses.GET, f"{API}/calendars/primary/events/bpFAKE", json=fx("event_meet_pending"))
			rs.add(responses.GET, f"{API}/calendars/primary/events/bpFAKE", json=fx("event_meet_success"))
			runner.run_job(self.meeting_job)
		self.assertEqual(base.job_status(self.meeting_job), "Sent")
		self.assertEqual(self.slept, [1.0])  # polled once, a second later; never more than the 5 s budget
		booking = self.doc()
		self.assertEqual((booking.join_url, booking.conference_state), (MEET_URL, "Ready"))
		self.assertIn(self.mail_job, self.enqueued)  # woken at once, not by the sweeper
		runner.run_job(self.mail_job)
		runner.run_job(self.mail_job)  # a second run changes nothing
		mails = self.invitee_mails()
		self.assertEqual(len(mails), 1)
		self.assertIn(MEET_URL, mails[0]["message"])
		self.assertEqual(base.job_status(self.mail_job), "Sending")  # R-05: in the Email Queue
		# the calendar job finds the event the meeting job made and does not insert a second one
		cal = next(j.name for j in self.jobs("calendar"))
		runner.run_job(cal)
		self.assertEqual(base.job_status(cal), "Skipped")

	def test_calendar_job_first_still_makes_one_event_with_the_meet_request(self):
		self.plan()
		cal = next(j.name for j in self.jobs("calendar"))
		with responses.RequestsMock() as rs:
			rs.add(responses.POST, f"{API}/calendars/primary/events", json=fx("event_meet_pending"))
			rs.add(responses.GET, f"{API}/calendars/primary/events/bpFAKE", json=fx("event_meet_success"))
			runner.run_job(cal)
			self.assertEqual(json.loads(rs.calls[0].request.body)["conferenceData"]["createRequest"]["requestId"], self.booking.booking_uid)
			runner.run_job(self.meeting_job)  # reads the link, inserts nothing
			self.assertEqual(len([c for c in rs.calls if c.request.method == "POST"]), 1)
		self.assertEqual(self.doc().join_url, MEET_URL)

	def test_timeout_mails_without_the_link_then_sends_an_updated_request(self):
		self.plan()
		frappe.db.set_value("Scheduler Job", self.meeting_job, "creation", frappe.utils.add_to_date(frappe.utils.now_datetime(), minutes=-3))
		frappe.db.commit()  # nosemgrep
		with responses.RequestsMock() as rs:
			rs.add(responses.POST, f"{API}/calendars/primary/events", json=fx("event_meet_pending"))
			rs.add(responses.GET, f"{API}/calendars/primary/events/bpFAKE", json=fx("event_meet_pending"))
			runner.run_job(self.meeting_job)
		self.assertEqual(base.job_status(self.meeting_job), "Sent")
		self.assertIn("not ready", frappe.db.get_value("Scheduler Job", self.meeting_job, "reason"))
		late = [j for j in self.jobs("meeting") if j.name != self.meeting_job]
		self.assertEqual(len(late), 1)
		self.assertEqual(self.doc().join_url, "")
		# the confirmation goes out without the link
		runner.run_job(self.mail_job)
		first = self.invitee_mails()
		self.assertEqual(len(first), 1, frappe.db.get_value("Scheduler Job", self.mail_job, ["status", "reason"]))
		self.assertNotIn("meet.google.com", first[0]["message"])
		self.assertIn("SEQUENCE:0", first[0]["attachments"][0]["fcontent"])
		# later the link exists: sequence + 1 and an updated REQUEST that carries it
		with responses.RequestsMock() as rs:
			rs.add(responses.GET, f"{API}/calendars/primary/events/bpFAKE", json=fx("event_meet_success"))
			runner.run_job(late[0].name)
		self.assertEqual(base.job_status(late[0].name), "Sent")
		self.assertEqual(self.doc().sequence, 1)
		update = next(j for j in self.jobs("mail") if json.loads(j.payload).get("link_update"))
		runner.run_job(update.name)
		mails = self.invitee_mails()
		self.assertEqual(len(mails), 2)
		ics_text = mails[1]["attachments"][0]["fcontent"]
		self.assertIn("SEQUENCE:1", ics_text)
		self.assertIn("METHOD:REQUEST", ics_text)
		self.assertIn(MEET_URL, ics_text.replace("\r\n ", ""))
		self.assertIn(MEET_URL, mails[1]["message"])
		self.assertIn("video link added", mails[1]["subject"])

	def test_a_failed_meet_request_leaves_the_booking_confirmed_and_mail_goes_without_link(self):
		self.plan()
		with responses.RequestsMock() as rs:
			rs.add(responses.POST, f"{API}/calendars/primary/events", json=fx("event_meet_failure"))
			runner.run_job(self.meeting_job)
		self.assertEqual(base.job_status(self.meeting_job), "Failed")
		booking = self.doc()
		self.assertEqual((booking.status, booking.conference_state), ("Confirmed", "Failed"))
		runner.run_job(self.mail_job)
		self.assertEqual(len(self.invitee_mails()), 1)

	def test_the_mail_does_not_wait_forever_for_a_stuck_meeting_job(self):
		self.plan()
		frappe.db.set_value("Scheduler Job", self.meeting_job, "creation", frappe.utils.add_to_date(frappe.utils.now_datetime(), minutes=-5))
		runner.run_job(self.mail_job)
		self.assertEqual(len(self.invitee_mails()), 1)
