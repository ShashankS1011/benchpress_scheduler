"""T-20: Zoho settings, data-centre OAuth, token refresh, honest state.

Run: bench --site scheduler.localhost run-tests --app benchpress_scheduler --module benchpress_scheduler.tests.test_int_zoho_oauth

No network: every Zoho answer comes from tests/fixtures/zoho/*.json through the `responses` package.
Every secret in the fixtures is an obvious placeholder (FAKE...).
"""

import json
import re
from datetime import timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import frappe
import responses

from benchpress_scheduler.api import integrations as api
from benchpress_scheduler.api import oauth
from benchpress_scheduler.engine.validation import utcnow
from benchpress_scheduler.integrations import oauth_connection, state, zoho_oauth
from benchpress_scheduler.tests import test_int_jobs as base
from benchpress_scheduler.tests.test_doctypes import make_user

FIXTURES = Path(__file__).parent / "fixtures" / "zoho"
ADMIN = "t20.admin@example.com"
STAFF = "t20.staff@example.com"  # System Manager: Benchpress staff, the only role that saves the client (SEC-01)
HOST_USER = base.USER  # t11.host@example.com, has a Scheduler Host profile
CLIENT_ID = "FAKE-CLIENT-ID"
CLIENT_SECRET_VALUE = "FAKE-CLIENT-SECRET-VALUE"
SECRET_MARKERS = ("FAKEACCESS", "FAKEREFRESH", "FAKE-CLIENT-SECRET", "FAKE-ACCESS", "FAKE-REFRESH")


def fx(name: str) -> dict:
	return json.loads((FIXTURES / f"{name}.json").read_text())


def fx_text(name: str) -> str:
	return (FIXTURES / f"{name}.json").read_text()


class ZohoCase(base.JobCase):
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
		cls.wipe_zoho()
		for email in (ADMIN, STAFF):
			if frappe.db.exists("User", email):
				frappe.delete_doc("User", email, force=True, ignore_permissions=True)
		frappe.db.commit()  # nosemgrep
		super().tearDownClass()

	@staticmethod
	def wipe_zoho():
		frappe.db.rollback()
		for n in frappe.get_all("Scheduler Connection", filters={"provider": "Zoho"}, pluck="name"):
			frappe.delete_doc("Scheduler Connection", n, force=True, ignore_permissions=True)
		doc = frappe.get_doc("Scheduler Integration Settings")
		doc.zoho_dc, doc.zoho_client_id, doc.zoho_client_secret = "com", "", ""
		doc.crm_record_type, doc.crm_lead_source = "Lead", "Benchpress Scheduler"
		doc.crm_trigger_workflows, doc.crm_cancel_action = 0, "Mark cancelled"
		doc.flags.ignore_permissions = True
		doc.save()
		frappe.db.delete("__Auth", {"doctype": "Scheduler Integration Settings", "fieldname": "zoho_client_secret"})
		frappe.db.commit()  # nosemgrep
		frappe.cache.delete_keys("sched_zoho_fields")

	def setUp(self):
		super().setUp()
		self.t0 = frappe.utils.add_to_date(frappe.utils.now_datetime(), seconds=-1)

	def reset(self):
		frappe.set_user("Administrator")
		self.wipe_zoho()
		frappe.db.set_value("Scheduler Booking", self.booking.name, "external", None)
		frappe.db.commit()  # nosemgrep
		super().reset()

	# helpers ---------------------------------------------------------------
	def set_client(self, dc="com"):
		zoho_oauth.save_client(dc, CLIENT_ID, CLIENT_SECRET_VALUE)
		frappe.db.commit()  # nosemgrep

	def connect(self, tokens="token_code_com", dc="com", scope="workspace", user=None, verified=True):
		"""A stored connection built from a fixture, as the callback would leave it."""
		self.set_client(dc)
		body = fx(tokens)
		name = zoho_oauth.save_connection(
			scope,
			user,
			{
				"dc": dc,
				"api_domain": body["api_domain"],
				"access_token": body["access_token"],
				"refresh_token": body["refresh_token"],
				"expires_at_utc": utcnow() + timedelta(hours=1),
			},
		)
		frappe.db.commit()  # nosemgrep
		if verified:
			zoho_oauth.mark_verified(name, "Demo Zoho User")
		return name

	def as_user(self, user):
		frappe.set_user(user)
		self.addCleanup(frappe.set_user, "Administrator")

	def error_log_text(self):
		rows = frappe.get_all("Error Log", filters={"creation": (">=", self.t0)}, fields=["error", "method"], order_by="creation desc", limit=50)
		return "\n".join(f"{r.method}\n{r.error}" for r in rows)

	def assert_no_secrets_logged(self):
		text = self.error_log_text()
		for marker in SECRET_MARKERS:
			self.assertNotIn(marker, text)


def query(url: str) -> dict:
	return {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}


class TestSaveClient(ZohoCase):
	def test_staff_saves_and_the_answer_holds_no_secret(self):
		self.as_user(STAFF)
		out = api.save_zoho_client("in", " " + CLIENT_ID + " ", CLIENT_SECRET_VALUE)
		self.assertNotIn(CLIENT_SECRET_VALUE, json.dumps(out))
		self.assertEqual(out["provider"], "zoho")
		self.assertEqual(out["dc"], "in")
		self.assertEqual(out["state"], "not_connected")  # a client now exists, no connection yet
		frappe.set_user("Administrator")
		doc = frappe.get_doc("Scheduler Integration Settings")
		self.assertEqual(doc.zoho_dc, "in")
		self.assertEqual(doc.zoho_client_id, CLIENT_ID)
		self.assertEqual(doc.get_password("zoho_client_secret"), CLIENT_SECRET_VALUE)
		self.assertNotEqual(frappe.db.get_single_value("Scheduler Integration Settings", "zoho_client_secret"), CLIENT_SECRET_VALUE)
		self.assertTrue(state.zoho_client_configured())

	def test_a_host_gets_403_and_nothing_is_stored(self):
		self.as_user(HOST_USER)
		with self.assertRaises(frappe.PermissionError):
			api.save_zoho_client("com", CLIENT_ID, CLIENT_SECRET_VALUE)
		frappe.set_user("Administrator")
		self.assertFalse(state.zoho_client_configured())

	def test_a_scheduler_admin_gets_403_and_sees_no_client_id_or_redirect_address(self):
		"""SEC-01: the client admin may not swap the Zoho client; the card holds no client ID or redirect address."""
		self.set_client("in")
		self.as_user(ADMIN)
		with self.assertRaises(frappe.PermissionError):
			api.save_zoho_client("com", "1000.FAKEOTHER", "FAKE-CLIENT-SECRET-OTHER")
		card = api.zoho_card("workspace")
		self.assertEqual((card.get("client_id"), card["redirect_uris"], card["state"]), (None, [], "not_connected"))
		frappe.set_user("Administrator")
		doc = frappe.get_doc("Scheduler Integration Settings")
		self.assertEqual((doc.zoho_dc, doc.zoho_client_id), ("in", CLIENT_ID))

	def test_guest_is_refused(self):
		frappe.set_user("Guest")
		self.addCleanup(frappe.set_user, "Administrator")
		with self.assertRaises(frappe.PermissionError):
			api.save_zoho_client("com", CLIENT_ID, CLIENT_SECRET_VALUE)

	def test_bad_input_names_the_field(self):
		self.as_user(STAFF)
		for args, field in (
			(("mars", CLIENT_ID, "s"), "dc"),
			(("com", "", "s"), "client_id"),
			(("com", CLIENT_ID, "  "), "client_secret"),
		):
			with self.assertRaises(frappe.ValidationError):
				api.save_zoho_client(*args)
			self.assertEqual(frappe.local.response["sched_error"]["data"]["fields"], [field])

	def test_changing_the_client_asks_for_a_new_connection(self):
		name = self.connect()
		self.assertEqual(state.connection_state("Zoho", "Workspace")["state"], "connected")
		self.as_user(STAFF)
		api.save_zoho_client("com", CLIENT_ID, "FAKE-CLIENT-SECRET-CHANGED")
		frappe.set_user("Administrator")
		self.assertEqual(frappe.db.get_value("Scheduler Connection", name, "status"), "Needs reauth")
		self.assertEqual(state.connection_state("Zoho", "Workspace")["state"], "needs_reauth")

	def test_crm_settings_are_validated(self):
		self.as_user(ADMIN)
		out = api.save_crm_settings({"crm_record_type": "Contact", "crm_cancel_action": "Do nothing", "crm_trigger_workflows": 1})
		self.assertEqual(out["crm_record_type"], "Contact")
		self.assertEqual(out["crm_trigger_workflows"], 1)
		with self.assertRaises(frappe.ValidationError):
			api.save_crm_settings({"crm_record_type": "Deal"})
		self.as_user(HOST_USER)
		with self.assertRaises(frappe.PermissionError):
			api.save_crm_settings({"crm_record_type": "Lead"})


class TestBeginOauth(ZohoCase):
	def test_url_carries_offline_consent_and_a_32_byte_state_kept_10_minutes(self):
		self.set_client("eu")
		self.as_user(ADMIN)
		url = api.begin_oauth("zoho", "workspace")["url"]
		self.assertTrue(url.startswith("https://accounts.zoho.eu/oauth/v2/auth?"), url)
		q = query(url)
		self.assertEqual(q["access_type"], "offline")
		self.assertEqual(q["prompt"], "consent")
		self.assertEqual(q["response_type"], "code")
		self.assertEqual(q["client_id"], CLIENT_ID)
		scopes = q["scope"].split(",")
		self.assertIn("ZohoCRM.modules.events.CREATE", scopes)
		# SEC-10: no CRM scope can delete or do everything to a module
		crm = [x for x in scopes if x.startswith("ZohoCRM.modules.")]
		self.assertEqual([x for x in crm if x.endswith((".ALL", ".DELETE", ".WRITE"))], [])
		self.assertEqual(
			sorted(crm),
			sorted(
				[
					"ZohoCRM.modules.accounts.CREATE", "ZohoCRM.modules.accounts.READ",
					"ZohoCRM.modules.contacts.CREATE", "ZohoCRM.modules.contacts.READ", "ZohoCRM.modules.contacts.UPDATE",
					"ZohoCRM.modules.events.CREATE", "ZohoCRM.modules.events.UPDATE",
					"ZohoCRM.modules.leads.CREATE", "ZohoCRM.modules.leads.UPDATE",
				]
			),
		)
		self.assertTrue(q["redirect_uri"].endswith("/api/method/benchpress_scheduler.api.oauth.zoho_callback"))
		self.assertRegex(q["state"], r"^[A-Za-z0-9_\-]{43}$")  # token_urlsafe(32) is 43 characters
		self.assertNotIn(CLIENT_SECRET_VALUE, url)
		ttl = frappe.cache.ttl(oauth_connection.state_key("zoho", q["state"]))
		self.assertTrue(540 < ttl <= 600, ttl)
		# the raw state is not the cache key
		self.assertNotIn(q["state"], oauth_connection.state_key("zoho", q["state"]).decode())

	def test_state_is_single_use_and_bound_to_the_user(self):
		state_token = zoho_oauth.new_state(ADMIN, "workspace")
		self.assertIsNone(zoho_oauth.consume_state(state_token, HOST_USER))  # wrong user, and now spent
		self.assertIsNone(zoho_oauth.consume_state(state_token, ADMIN))
		state_token = zoho_oauth.new_state(ADMIN, "workspace")
		self.assertEqual(zoho_oauth.consume_state(state_token, ADMIN)["scope"], "workspace")
		self.assertIsNone(zoho_oauth.consume_state(state_token, ADMIN))
		for junk in ("", "x", None, "A" * 43, 5):
			self.assertIsNone(zoho_oauth.consume_state(junk, ADMIN))

	def test_roles_and_scope(self):
		self.set_client()
		self.as_user(HOST_USER)
		with self.assertRaises(frappe.PermissionError):
			api.begin_oauth("zoho", "workspace")
		self.assertIn("ZohoCalendar", query(api.begin_oauth("zoho", "host")["url"])["scope"])
		self.as_user(ADMIN)  # an admin with no host profile cannot start a host connection
		with self.assertRaises(frappe.PermissionError):
			api.begin_oauth("zoho", "host")
		frappe.set_user("Guest")
		with self.assertRaises(frappe.PermissionError):
			api.begin_oauth("zoho", "workspace")

	def test_not_configured_is_refused(self):
		self.as_user(ADMIN)
		with self.assertRaises(frappe.ValidationError):
			api.begin_oauth("zoho", "workspace")
		self.assertEqual(frappe.local.response["sched_error"]["code"], "NOT_CONFIGURED")


class TestCallback(ZohoCase):
	def setUp(self):
		super().setUp()
		self.set_client()

	def begin(self, user=ADMIN, scope="workspace"):
		self.as_user(user)
		return query(api.begin_oauth("zoho", scope)["url"])["state"]

	def callback(self, **kw):
		frappe.local.response.pop("location", None)
		oauth.zoho_callback(**kw)
		return frappe.local.response.get("location")

	def conn_count(self):
		return frappe.db.count("Scheduler Connection", {"provider": "Zoho"})

	def test_a_signed_out_browser_gets_403_and_nothing_is_stored(self):
		self.set_client()
		frappe.set_user("Guest")
		self.addCleanup(frappe.set_user, "Administrator")
		# Frappe checks the whitelist before our code runs: no allow_guest, so Guest is refused.
		with self.assertRaises(frappe.PermissionError):
			frappe.is_whitelisted(oauth.zoho_callback)
		with self.assertRaises(frappe.PermissionError):
			oauth.zoho_callback(code="x", state="y")
		self.assertEqual(self.conn_count(), 0)
		self.assertNotIn(oauth.zoho_callback, frappe.guest_methods)

	@responses.activate
	def test_success_stores_the_tokens_and_redirects_to_the_integrations_page(self):
		state_token = self.begin()
		responses.add(responses.POST, "https://accounts.zoho.com/oauth/v2/token", json=fx("token_code_com"))
		responses.add(responses.GET, "https://www.zohoapis.com/crm/v7/settings/modules/Leads", json=fx("module_leads"))
		responses.add(responses.GET, "https://www.zohoapis.com/crm/v7/users", json=fx("users_current"))
		self.assertEqual(self.callback(code="FAKE-CODE", state=state_token), "/scheduler/integrations?oauth=ok")
		frappe.set_user("Administrator")
		conn = state.get_connection("Zoho", "Workspace")
		self.assertTrue(conn["has_refresh_token"])
		self.assertEqual(conn["dc"], "com")
		self.assertEqual(conn["api_domain"], "https://www.zohoapis.com")
		self.assertEqual(conn["status"], "Active")
		self.assertIsNotNone(conn["verified_at_utc"])
		self.assertEqual(conn["account_label"], "demo.zoho@example.com")
		self.assertEqual(state.connection_state("Zoho", "Workspace")["state"], "connected")
		# the code exchange carried the code, the secret and the redirect URI
		form = parse_qs(responses.calls[0].request.body)
		self.assertEqual(form["grant_type"], ["authorization_code"])
		self.assertEqual(form["code"], ["FAKE-CODE"])
		self.assertEqual(form["client_secret"], [CLIENT_SECRET_VALUE])
		self.assertEqual(
			frappe.get_doc("Scheduler Connection", conn["name"]).get_password("refresh_token"), fx("token_code_com")["refresh_token"]
		)

	@responses.activate
	def test_wrong_state_stores_nothing_and_redirects_failed(self):
		self.begin()
		bogus = "B" * 43
		self.assertEqual(self.callback(code="FAKE-CODE", state=bogus), "/scheduler/integrations?oauth=failed")
		self.assertEqual(self.callback(code="FAKE-CODE", state="not a state"), "/scheduler/integrations?oauth=failed")
		self.assertEqual(self.callback(code="", state=""), "/scheduler/integrations?oauth=failed")
		self.assertEqual(len(responses.calls), 0)  # no token call was made
		self.assertEqual(self.conn_count(), 0)

	@responses.activate
	def test_replayed_state_changes_nothing(self):
		state_token = self.begin()
		responses.add(responses.POST, "https://accounts.zoho.com/oauth/v2/token", json=fx("token_code_com"))
		responses.add(responses.GET, "https://www.zohoapis.com/crm/v7/settings/modules/Leads", json=fx("module_leads"))
		responses.add(responses.GET, "https://www.zohoapis.com/crm/v7/users", json=fx("users_current"))
		self.assertTrue(self.callback(code="FAKE-CODE", state=state_token).endswith("oauth=ok"))
		calls = len(responses.calls)
		frappe.set_user("Administrator")
		before = frappe.db.get_value("Scheduler Connection", {"provider": "Zoho"}, "modified")
		self.as_user(ADMIN)
		self.assertEqual(self.callback(code="FAKE-OTHER-CODE", state=state_token), "/scheduler/integrations?oauth=failed")
		self.assertEqual(len(responses.calls), calls)
		frappe.set_user("Administrator")
		self.assertEqual(frappe.db.get_value("Scheduler Connection", {"provider": "Zoho"}, "modified"), before)

	@responses.activate
	def test_another_users_state_is_refused(self):
		state_token = self.begin(ADMIN)
		self.as_user(HOST_USER)
		self.assertEqual(self.callback(code="FAKE-CODE", state=state_token), "/scheduler/integrations?oauth=failed")
		self.assertEqual(len(responses.calls), 0)
		self.assertEqual(self.conn_count(), 0)

	@responses.activate
	def test_provider_errors_never_raise_and_log_no_secret(self):
		state_token = self.begin()
		responses.add(responses.POST, "https://accounts.zoho.com/oauth/v2/token", body="boom", status=500)
		self.assertEqual(self.callback(code="FAKE-CODE-TOKEN-VALUE", state=state_token), "/scheduler/integrations?oauth=failed")
		self.assertEqual(self.conn_count(), 0)
		self.assert_no_secrets_logged()
		self.assertNotIn("FAKE-CODE-TOKEN-VALUE", self.error_log_text())
		# the user refused consent: Zoho sends ?error=access_denied
		state_token = self.begin()
		self.assertEqual(self.callback(error="access_denied", state=state_token), "/scheduler/integrations?oauth=failed")
		self.assertIsNone(zoho_oauth.consume_state(state_token, ADMIN))  # used up

	@responses.activate
	def test_no_refresh_token_is_not_connected(self):
		state_token = self.begin()
		responses.add(responses.POST, "https://accounts.zoho.com/oauth/v2/token", json=fx("token_code_no_refresh"))
		self.assertEqual(self.callback(code="FAKE-CODE", state=state_token), "/scheduler/integrations?oauth=failed")
		self.assertEqual(self.conn_count(), 0)

	@responses.activate
	def test_a_stored_token_without_a_successful_call_is_not_connected(self):
		state_token = self.begin()
		responses.add(responses.POST, "https://accounts.zoho.com/oauth/v2/token", json=fx("token_code_com"))
		responses.add(responses.GET, "https://www.zohoapis.com/crm/v7/settings/modules/Leads", status=500, body="down")
		self.assertEqual(self.callback(code="FAKE-CODE", state=state_token), "/scheduler/integrations?oauth=failed")
		frappe.set_user("Administrator")
		st = state.connection_state("Zoho", "Workspace")
		self.assertEqual(st["state"], "error")  # never "connected"
		conn = state.get_connection("Zoho", "Workspace")
		self.assertIsNone(conn["verified_at_utc"])
		self.assertEqual(conn["status"], "Error")
		self.assert_no_secrets_logged()


class TestDataCentres(ZohoCase):
	def run_callback(self, location, tokens, accounts_host, api_host):
		self.set_client("com")
		self.as_user(ADMIN)
		state_token = query(api.begin_oauth("zoho", "workspace")["url"])["state"]
		with responses.RequestsMock() as rsps:
			# only the matching data centre is registered: any call to another host fails the test
			rsps.add(responses.POST, f"https://{accounts_host}/oauth/v2/token", json=fx(tokens))
			rsps.add(responses.GET, f"https://{api_host}/crm/v7/settings/modules/Leads", json=fx("module_leads"))
			rsps.add(responses.GET, f"https://{api_host}/crm/v7/users", json=fx("users_current"))
			frappe.local.response.pop("location", None)
			oauth.zoho_callback(code="FAKE-CODE", state=state_token, location=location)
		self.assertEqual(frappe.local.response["location"], "/scheduler/integrations?oauth=ok")
		frappe.set_user("Administrator")
		return state.get_connection("Zoho", "Workspace")

	def test_india_token_routes_calls_to_the_in_api_domain(self):
		conn = self.run_callback("in", "token_code_in", "accounts.zoho.in", "www.zohoapis.in")
		self.assertEqual(conn["dc"], "in")
		self.assertEqual(conn["api_domain"], "https://www.zohoapis.in")
		# a later call (a refresh, then CRM) uses the .in hosts as well
		frappe.db.set_value("Scheduler Connection", conn["name"], "expires_at_utc", utcnow() - timedelta(minutes=1))
		with responses.RequestsMock() as rsps:
			rsps.add(responses.POST, "https://accounts.zoho.in/oauth/v2/token", json={**fx("token_refresh"), "api_domain": "https://www.zohoapis.in"})
			rsps.add(responses.GET, "https://www.zohoapis.in/crm/v7/Contacts/search", status=204)
			self.assertEqual(zoho_oauth.call(conn["name"], "GET", "/Contacts/search", params={"email": "a@example.com"}).status_code, 204)

	def test_eu_token_calls_the_eu_host(self):
		conn = self.run_callback("eu", "token_code_eu", "accounts.zoho.eu", "www.zohoapis.eu")
		self.assertEqual(conn["dc"], "eu")
		with responses.RequestsMock() as rsps:
			rsps.add(responses.GET, "https://www.zohoapis.eu/crm/v7/Contacts/search", status=204)
			zoho_oauth.call(conn["name"], "GET", "/Contacts/search", params={"email": "a@example.com"})

	def test_us_location_means_com(self):
		conn = self.run_callback("us", "token_code_com", "accounts.zoho.com", "www.zohoapis.com")
		self.assertEqual(conn["dc"], "com")

	def test_an_api_domain_outside_zoho_is_not_followed(self):
		self.set_client("com")
		self.as_user(ADMIN)
		state_token = query(api.begin_oauth("zoho", "workspace")["url"])["state"]
		with responses.RequestsMock() as rsps:
			rsps.add(responses.POST, "https://accounts.zoho.com/oauth/v2/token", json=fx("token_code_evil_domain"))
			rsps.add(responses.GET, "https://www.zohoapis.com/crm/v7/settings/modules/Leads", json=fx("module_leads"))
			rsps.add(responses.GET, "https://www.zohoapis.com/crm/v7/users", json=fx("users_current"))
			oauth.zoho_callback(code="FAKE-CODE", state=state_token)
		frappe.set_user("Administrator")
		self.assertEqual(state.get_connection("Zoho", "Workspace")["api_domain"], "https://www.zohoapis.com")


class TestRefresh(ZohoCase):
	@responses.activate
	def test_an_expired_token_is_refreshed_and_the_new_one_is_used(self):
		name = self.connect()
		frappe.db.set_value("Scheduler Connection", name, "expires_at_utc", utcnow() - timedelta(minutes=5))
		responses.add(responses.POST, "https://accounts.zoho.com/oauth/v2/token", json=fx("token_refresh"))
		responses.add(responses.GET, "https://www.zohoapis.com/crm/v7/settings/modules/Leads", json=fx("module_leads"))
		zoho_oauth.call(name, "GET", "/settings/modules/Leads")
		form = parse_qs(responses.calls[0].request.body)
		self.assertEqual(form["grant_type"], ["refresh_token"])
		self.assertEqual(form["refresh_token"], [fx("token_code_com")["refresh_token"]])
		self.assertEqual(responses.calls[1].request.headers["Authorization"], "Zoho-oauthtoken " + fx("token_refresh")["access_token"])
		doc = frappe.get_doc("Scheduler Connection", name)
		self.assertEqual(doc.get_password("access_token"), fx("token_refresh")["access_token"])
		self.assertEqual(doc.get_password("refresh_token"), fx("token_code_com")["refresh_token"])  # kept
		self.assertGreater(doc.expires_at_utc, utcnow() + timedelta(minutes=30))

	@responses.activate
	def test_a_fresh_token_is_not_refreshed(self):
		name = self.connect()
		responses.add(responses.GET, "https://www.zohoapis.com/crm/v7/settings/modules/Leads", json=fx("module_leads"))
		zoho_oauth.call(name, "GET", "/settings/modules/Leads")
		self.assertEqual(len(responses.calls), 1)

	def check_invalid_grant(self, **resp):
		name = self.connect()
		frappe.db.set_value("Scheduler Connection", name, "expires_at_utc", utcnow() - timedelta(minutes=5))
		responses.add(responses.POST, "https://accounts.zoho.com/oauth/v2/token", **resp)
		with self.assertRaises(zoho_oauth.ProviderError) as ctx:
			zoho_oauth.call(name, "GET", "/settings/modules/Leads")
		self.assertEqual(ctx.exception.code, "needs_reauth")
		self.assertFalse(ctx.exception.retryable)
		self.assertEqual(frappe.db.get_value("Scheduler Connection", name, "status"), "Needs reauth")
		st = state.connection_state("Zoho", "Workspace")
		self.assertEqual(st["state"], "needs_reauth")
		self.assertTrue(st["reason"])
		self.assert_no_secrets_logged()

	@responses.activate
	def test_invalid_grant_http_400_gives_needs_reauth(self):
		self.check_invalid_grant(json=fx("token_invalid_grant"), status=400)

	@responses.activate
	def test_zoho_style_http_200_error_gives_needs_reauth(self):
		self.check_invalid_grant(json=fx("token_invalid_code_200"))

	@responses.activate
	def test_a_401_after_a_refresh_gives_needs_reauth(self):
		name = self.connect()
		responses.add(responses.GET, "https://www.zohoapis.com/crm/v7/settings/modules/Leads", status=401, json={"code": "INVALID_TOKEN"})
		responses.add(responses.POST, "https://accounts.zoho.com/oauth/v2/token", json=fx("token_refresh"))
		with self.assertRaises(zoho_oauth.ProviderError) as ctx:
			zoho_oauth.call(name, "GET", "/settings/modules/Leads")
		self.assertEqual(ctx.exception.code, "needs_reauth")
		self.assertEqual(state.connection_state("Zoho", "Workspace")["state"], "needs_reauth")


class TestTestConnectionAndDisconnect(ZohoCase):
	@responses.activate
	def test_test_connection_verifies_and_failure_is_an_honest_error(self):
		name = self.connect(verified=False)
		self.assertEqual(state.connection_state("Zoho", "Workspace")["state"], "not_connected")  # no call yet
		responses.add(responses.GET, "https://www.zohoapis.com/crm/v7/settings/modules/Leads", json=fx("module_leads"))
		responses.add(responses.GET, "https://www.zohoapis.com/crm/v7/users", json=fx("users_current"))
		self.as_user(ADMIN)
		card = api.test_connection("zoho", "workspace")
		self.assertEqual(card["state"], "connected")
		self.assertEqual(card["account_label"], "demo.zoho@example.com")
		self.assertTrue(card["verified_at"].endswith("Z"))
		# the public client_id may appear on a card; no secret may
		blob = json.dumps(card)
		for secret in (CLIENT_SECRET_VALUE,) + SECRET_MARKERS:
			self.assertNotIn(secret, blob)
		# an older verification no longer counts
		frappe.db.set_value("Scheduler Connection", name, "verified_at_utc", utcnow() - timedelta(hours=25))
		self.assertEqual(state.connection_state("Zoho", "Workspace")["state"], "not_connected")
		responses.replace(responses.GET, "https://www.zohoapis.com/crm/v7/settings/modules/Leads", status=500, body="down")
		card = api.test_connection("zoho", "workspace")
		self.assertEqual(card["state"], "error")
		self.assertTrue(card["reason"])

	@responses.activate
	def test_disconnect_revokes_and_removes_the_connection(self):
		name = self.connect()
		responses.add(responses.POST, "https://accounts.zoho.com/oauth/v2/token/revoke", json={"status": "success"})
		self.as_user(ADMIN)
		card = api.disconnect("zoho", "workspace")
		self.assertEqual(card["state"], "not_connected")
		self.assertFalse(frappe.db.exists("Scheduler Connection", name))
		self.assertEqual(len(responses.calls), 1)
		self.assertEqual(parse_qs(urlsplit(responses.calls[0].request.url).query)["token"], [fx("token_code_com")["refresh_token"]])

	def test_a_host_cannot_test_or_disconnect_the_workspace_connection(self):
		self.connect()
		self.as_user(HOST_USER)
		for fn in (api.test_connection, api.disconnect):
			with self.assertRaises(frappe.PermissionError):
				fn("zoho", "workspace")
		frappe.set_user("Administrator")
		self.assertEqual(state.connection_state("Zoho", "Workspace")["state"], "connected")

	def test_cards_never_say_connected_without_a_connection(self):
		self.as_user(STAFF)
		card = api.get_cards()["cards"][1]
		self.assertEqual((card["provider"], card["state"]), ("zoho", "not_configured"))
		self.assertIn("Not yet tested with a real Zoho account", card["notes"])
		self.assertEqual(len(card["redirect_uris"]), 1)
		self.assertTrue(re.search(r"/api/method/benchpress_scheduler\.api\.oauth\.zoho_callback$", card["redirect_uris"][0]))
