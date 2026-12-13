"""T-22: integration cards, honest state, test, disconnect, job log, retry, calendar selection.

Run: bench --site scheduler.localhost run-tests --app benchpress_scheduler --module benchpress_scheduler.tests.test_int_api

No network: provider answers come from `responses` and the T-20/T-21 fixtures. Placeholders only (FAKE...).
"""

import json
import re
from datetime import timedelta

import frappe
import responses

from benchpress_scheduler.api import integrations as api
from benchpress_scheduler.engine.validation import utcnow
from benchpress_scheduler.integrations import busy, google, state, zoho_oauth
from benchpress_scheduler.jobs import runner
from benchpress_scheduler.tests import test_int_google as g
from benchpress_scheduler.tests import test_int_zoho_oauth as z
from benchpress_scheduler.tests.fixtures.local_server import LocalServer
from benchpress_scheduler.tests.test_doctypes import make_user

HOST = g.HOST_USER
HOST2 = g.HOST_USER2
ADMIN = g.ADMIN
FORBIDDEN_KEY = re.compile(r"secret|token|refresh", re.I)
ZOHO_LEADS = "https://www.zohoapis.com/crm/v7/settings/modules/Leads"
ZOHO_TOKEN = "https://accounts.zoho.com/oauth/v2/token"


def keys(obj, path=""):
	"""Every dict key anywhere in an answer."""
	if isinstance(obj, dict):
		for k, v in obj.items():
			yield f"{path}.{k}"
			yield from keys(v, f"{path}.{k}")
	elif isinstance(obj, (list, tuple)):
		for i in obj:
			yield from keys(i, path)


def texts(obj):
	if isinstance(obj, dict):
		for v in obj.values():
			yield from texts(v)
	elif isinstance(obj, (list, tuple)):
		for v in obj:
			yield from texts(v)
	elif isinstance(obj, str):
		yield obj


class Case(g.GoogleCase):
	"""Google helpers from T-21 plus the Zoho ones from T-20, one clean slate per test."""

	def reset(self):
		z.ZohoCase.wipe_zoho()
		super().reset()

	def zoho_connect(self, scope="workspace", user=None, verified=True):
		zoho_oauth.save_client("com", z.CLIENT_ID, z.CLIENT_SECRET_VALUE)
		body = z.fx("token_code_com")
		name = zoho_oauth.save_connection(
			scope, user,
			{"dc": "com", "api_domain": body["api_domain"], "access_token": body["access_token"],
			 "refresh_token": body["refresh_token"], "expires_at_utc": utcnow() + timedelta(hours=1)},
		)
		frappe.db.commit()  # nosemgrep
		if verified:
			zoho_oauth.mark_verified(name, "Demo Zoho User")
		return name

	def card(self, provider, scope):
		for c in api.get_cards()["cards"]:
			if c["provider"] == provider and c.get("scope") == scope:
				return c
		self.fail(f"no {provider}/{scope} card")


class TestGetCards(Case):
	def test_without_credentials_google_and_zoho_are_not_configured_jitsi_ready_and_connected_appears_nowhere(self):
		self.as_user(ADMIN)
		out = api.get_cards()
		by = {(c["provider"], c.get("scope")): c for c in out["cards"]}
		self.assertEqual(by[("google", "workspace")]["state"], "not_configured")
		self.assertEqual(by[("zoho", "workspace")]["state"], "not_configured")
		self.assertEqual(by[("jitsi", "workspace")]["state"], "ready")
		self.assertEqual(by[("webhooks", "workspace")]["count"], frappe.db.count("Scheduler Webhook"))
		blob = json.dumps(out)
		# `not_connected` is a state value of its own; the word on its own must not appear
		self.assertIsNone(re.search(r"(?<![A-Za-z_])[Cc]onnected(?![A-Za-z_])", blob), blob)
		self.assertNotIn("connected", {c["state"] for c in out["cards"]})

	def test_host_gets_own_cards_and_no_webhooks_card(self):
		self.as_user(HOST)
		providers = [(c["provider"], c.get("scope")) for c in api.get_cards()["cards"]]
		self.assertEqual(sorted(providers), [("google", "host"), ("jitsi", "host"), ("zoho", "host")])

	def test_guest_and_unrelated_user_are_refused(self):
		frappe.set_user("Guest")
		self.addCleanup(frappe.set_user, "Administrator")
		with self.assertRaises(frappe.PermissionError):
			api.get_cards()

	def test_webhooks_card_counts_subscriptions(self):
		self.as_user(ADMIN)
		before = self.card("webhooks", "workspace")["count"]
		frappe.set_user("Administrator")
		doc = frappe.get_doc({
			"doctype": "Scheduler Webhook", "url": "https://hooks.example.com/t22-count", "scope": "Workspace",
			"is_active": 1, "events": [{"event": "booking.created"}],
		})
		doc.secret = "FAKE-WEBHOOK-SECRET-0123456789"
		doc.flags.ignore_permissions = True
		doc.insert()
		self.addCleanup(lambda: (frappe.set_user("Administrator"), frappe.delete_doc("Scheduler Webhook", doc.name, force=True, ignore_permissions=True), frappe.db.commit()))
		self.as_user(ADMIN)
		card = self.card("webhooks", "workspace")
		self.assertEqual(card["count"], before + 1)
		self.assertEqual(card["state"], "ready")


class TestStates(Case):
	"""One test per state of plan 3.5, computed on the server."""

	def test_not_configured(self):
		self.assertEqual(state.connection_state("Google", "Host", HOST)["state"], "not_configured")
		self.assertEqual(state.connection_state("Zoho", "Workspace")["state"], "not_configured")

	def test_not_connected_client_but_no_tokens(self):
		self.set_client()
		self.assertEqual(state.connection_state("Google", "Host", HOST)["state"], "not_connected")

	def test_connected_needs_a_token_and_a_fresh_verification(self):
		name = self.connect()
		st = state.connection_state("Google", "Host", HOST)
		self.assertEqual((st["state"], st["account_label"]), ("connected", "demo.host1@example.com"))
		frappe.db.set_value("Scheduler Connection", name, "verified_at_utc", utcnow() - timedelta(hours=25))
		self.assertEqual(state.connection_state("Google", "Host", HOST)["state"], "not_connected")
		frappe.db.set_value("Scheduler Connection", name, "verified_at_utc", None)
		self.assertEqual(state.connection_state("Google", "Host", HOST)["state"], "not_connected")

	def test_needs_reauth(self):
		name = self.connect()
		google.set_status(name, "Needs reauth", "Reconnect")
		self.assertEqual(state.connection_state("Google", "Host", HOST)["state"], "needs_reauth")

	def test_error(self):
		name = self.connect()
		google.set_status(name, "Error", "Google said no")
		st = state.connection_state("Google", "Host", HOST)
		self.assertEqual((st["state"], st["reason"]), ("error", "Google said no"))

	def test_a_token_row_without_a_stored_refresh_token_is_not_connected(self):
		self.connect()
		frappe.db.delete("__Auth", {"doctype": "Token Cache", "name": g.token_cache_name(HOST), "fieldname": "refresh_token"})
		self.assertEqual(state.connection_state("Google", "Host", HOST)["state"], "not_connected")

	def test_state_reaches_the_card(self):
		self.connect()
		self.as_user(HOST)
		self.assertEqual(self.card("google", "host")["state"], "connected")


class TestMailLine(Case):
	def test_cards_and_mail_state_give_the_same_line(self):
		from benchpress_scheduler.integrations import gmail

		self.as_user(HOST)
		self.assertEqual(api.get_cards()["mail"], gmail.mail_state(HOST))
		self.assertEqual(api.get_mail_state(), gmail.mail_state(HOST))


class TestTestConnection(Case):
	@responses.activate
	def test_google_wrong_secret_is_an_error_with_the_providers_message(self):
		name = self.connect(expires=utcnow() - timedelta(minutes=5))
		responses.add(responses.POST, g.TOKEN_URL, status=401, json={"error": "invalid_client", "error_description": "The OAuth client was not found."})
		self.as_user(HOST)
		card = api.test_connection("google", "host")
		self.assertEqual(card["state"], "error")
		self.assertIn("OAuth client was not found", card["reason"])
		self.assertNotEqual(card["state"], "connected")
		self.assertEqual(frappe.db.get_value("Scheduler Connection", name, "status"), "Error")
		self.assertNotIn("FAKE-GOOGLE-CLIENT-SECRET", json.dumps(card))

	@responses.activate
	def test_zoho_wrong_secret_is_an_error_with_the_providers_message(self):
		name = self.zoho_connect(verified=False)
		frappe.db.set_value("Scheduler Connection", name, "expires_at_utc", utcnow() - timedelta(minutes=5))
		frappe.db.commit()  # nosemgrep
		responses.add(responses.POST, ZOHO_TOKEN, status=400, json={"error": "invalid_client", "error_description": "client secret is wrong"})
		self.as_user(ADMIN)
		card = api.test_connection("zoho", "workspace")
		self.assertEqual(card["state"], "error")
		self.assertTrue(card["reason"])
		self.assertNotEqual(card["state"], "connected")

	@responses.activate
	def test_google_good_answer_is_connected(self):
		self.connect(verified=False)
		responses.add(responses.GET, g.API + "/calendars/primary/events", json=g.fx("events_list"))
		self.as_user(HOST)
		self.assertEqual(api.test_connection("google", "host")["state"], "connected")

	def test_the_workspace_scope_needs_an_admin(self):
		self.as_user(HOST)
		for provider in ("google", "zoho"):
			with self.assertRaises(frappe.PermissionError):
				api.test_connection(provider, "workspace")


class TestDisconnect(Case):
	@responses.activate
	def test_google_disconnect_deletes_every_token_and_makes_no_later_call(self):
		name = self.connect()
		token_cache = g.token_cache_name(HOST)
		self.assertTrue(frappe.db.count("__Auth", {"doctype": "Token Cache", "name": token_cache}))
		responses.add(responses.POST, google.REVOKE_URL, json={})
		self.as_user(HOST)
		card = api.disconnect("google", "host")
		self.assertEqual(card["state"], "not_connected")
		self.assertEqual(frappe.db.count("__Auth", {"doctype": "Token Cache", "name": token_cache}), 0)
		self.assertFalse(frappe.db.exists("Token Cache", token_cache))
		self.assertFalse(frappe.db.exists("Scheduler Connection", name))
		calls = len(responses.calls)
		# nothing calls Google any more: test, busy time and a second disconnect all stay offline
		self.assertEqual(api.test_connection("google", "host")["state"], "not_connected")
		frappe.cache.delete_keys(busy.CACHE_PREFIX)
		self.assertEqual(busy.get_busy([self.host.name], utcnow(), utcnow() + timedelta(days=1)), {})
		api.disconnect("google", "host")
		self.assertEqual(len(responses.calls), calls)

	@responses.activate
	def test_zoho_disconnect_deletes_every_token(self):
		name = self.zoho_connect()
		responses.add(responses.POST, "https://accounts.zoho.com/oauth/v2/token/revoke", json={"status": "success"})
		self.as_user(ADMIN)
		self.assertEqual(api.disconnect("zoho", "workspace")["state"], "not_connected")
		self.assertEqual(frappe.db.count("__Auth", {"doctype": "Scheduler Connection", "name": name}), 0)
		calls = len(responses.calls)
		api.test_connection("zoho", "workspace")
		self.assertEqual(len(responses.calls), calls)


class TestLocationOptions(Case):
	def options(self, user):
		self.as_user(user)
		return {o["type"]: o for o in api.get_location_options()}

	def test_meet_and_zoho_meeting_say_connect_first_until_connected(self):
		self.set_client()
		zoho_oauth.save_client("com", z.CLIENT_ID, z.CLIENT_SECRET_VALUE)
		frappe.db.commit()  # nosemgrep
		opts = self.options(HOST)
		for t in ("Google Meet", "Zoho Meeting"):
			self.assertEqual((opts[t]["selectable"], opts[t]["reason"]), (False, "connect_first"), t)
		for t in ("Jitsi", "Custom link", "Phone", "In person"):
			self.assertTrue(opts[t]["selectable"])

	def test_google_meet_opens_for_that_host_only(self):
		self.connect(user=HOST)
		self.assertTrue(self.options(HOST)["Google Meet"]["selectable"])
		other = self.options(HOST2)["Google Meet"]
		self.assertEqual((other["selectable"], other["reason"]), (False, "connect_first"))

	def test_a_broken_connection_says_reconnect(self):
		name = self.connect(user=HOST)
		google.set_status(name, "Needs reauth", "x")
		opt = self.options(HOST)["Google Meet"]
		self.assertEqual((opt["selectable"], opt["reason"]), (False, "reconnect"))


class TestCalendarSelection(Case):
	def two_calendars(self):
		name = self.connect(user=HOST)
		doc = frappe.get_doc("Scheduler Connection", name)
		doc.set("calendars", [
			{"calendar_id": "primary", "calendar_name": "Primary", "check_conflicts": 1, "is_destination": 1},
			{"calendar_id": "team@example.com", "calendar_name": "Team", "check_conflicts": 1, "is_destination": 0},
		])
		doc.flags.ignore_permissions = True
		doc.save()
		frappe.db.commit()  # nosemgrep
		return name

	def rows(self, name):
		return {r.calendar_id: (r.check_conflicts, r.is_destination) for r in frappe.get_doc("Scheduler Connection", name).calendars}

	def test_stores_which_block_and_which_receives(self):
		name = self.two_calendars()
		self.as_user(HOST)
		card = api.set_calendar_selection("google", [
			{"id": "team@example.com", "check_conflicts": 1, "is_destination": 1},
			{"id": "primary", "check_conflicts": 0},
		])
		self.assertEqual(self.rows(name), {"primary": (0, 0), "team@example.com": (1, 1)})
		self.assertEqual({c["id"]: (c["check_conflicts"], c["is_destination"]) for c in card["calendars"]}, self.rows(name))

	def test_a_calendar_left_out_stops_blocking_and_the_destination_stays(self):
		name = self.two_calendars()
		self.as_user(HOST)
		api.set_calendar_selection("google", ["team@example.com"])
		self.assertEqual(self.rows(name), {"primary": (0, 1), "team@example.com": (1, 0)})

	@responses.activate
	def test_an_unselected_calendar_does_not_block(self):
		name = self.two_calendars()
		responses.add(responses.POST, g.API + "/freeBusy", json=g.fx("freebusy"))
		doc = frappe.get_doc("Scheduler Connection", name)
		start, end = utcnow(), utcnow() + timedelta(days=2)
		google.GoogleCalendar().freebusy(doc, start, end)
		asked = json.loads(responses.calls[0].request.body)
		self.assertEqual({i["id"] for i in asked["items"]}, {"primary", "team@example.com"})
		self.as_user(HOST)
		api.set_calendar_selection("google", ["team@example.com"])
		frappe.set_user("Administrator")
		doc = frappe.get_doc("Scheduler Connection", name)
		google.GoogleCalendar().freebusy(doc, start, end)
		asked = json.loads(responses.calls[1].request.body)
		self.assertEqual([i["id"] for i in asked["items"]], ["team@example.com"])
		# nothing selected: no question is asked at all
		self.as_user(HOST)
		api.set_calendar_selection("google", [])
		frappe.set_user("Administrator")
		doc = frappe.get_doc("Scheduler Connection", name)
		self.assertEqual(google.GoogleCalendar().freebusy(doc, start, end), [])
		self.assertEqual(len(responses.calls), 2)

	def test_bad_input_and_foreign_calendars_are_refused(self):
		name = self.two_calendars()
		self.as_user(HOST)
		for bad in ([1], [{"id": ""}], ["nope@example.com"], ["primary", "primary"],
				[{"id": "primary", "is_destination": 1}, {"id": "team@example.com", "is_destination": 1}]):
			with self.assertRaises(frappe.ValidationError):
				api.set_calendar_selection("google", bad)
		self.assertEqual(self.rows(name), {"primary": (1, 1), "team@example.com": (1, 0)})

	def test_only_the_owner_changes_their_own_calendars(self):
		name = self.two_calendars()
		self.as_user(HOST2)
		with self.assertRaises(frappe.ValidationError):  # HOST2 has no connection: nothing of HOST's is reachable
			api.set_calendar_selection("google", [{"id": "primary", "check_conflicts": 0}])
		self.assertEqual(self.rows(name), {"primary": (1, 1), "team@example.com": (1, 0)})
		self.as_user("Guest")
		with self.assertRaises(frappe.PermissionError):
			api.set_calendar_selection("google", [])

	def test_unknown_provider(self):
		self.as_user(HOST)
		with self.assertRaises(frappe.ValidationError):
			api.set_calendar_selection("outlook", [])


class JobsCase(Case):
	def make_job(self, **kw):
		doc = frappe.get_doc({
			"doctype": "Scheduler Job", "kind": "webhook", "provider": "Webhook", "action": "created", "status": "Failed",
			"booking": self.booking.name, "booking_uid": self.booking.booking_uid, "host": self.host.name,
			"idempotency_key": f"t22-{frappe.generate_hash(length=10)}", "reason": "", **kw,
		})
		doc.flags.ignore_permissions = True
		doc.insert()
		frappe.db.commit()  # nosemgrep
		return doc


class TestJobLog(JobsCase):
	def test_admin_only(self):
		for user in (HOST, "Guest"):
			self.as_user(user)
			for fn, args in ((api.list_jobs, ()), (api.retry_job, ("x",))):
				with self.assertRaises(frappe.PermissionError):
					fn(*args)
			frappe.set_user("Administrator")

	def test_rows_are_redacted_filtered_and_paged(self):
		job = self.make_job(
			reason="http_error: refresh_token: FAKEREFRESH123456 failed",
			response_excerpt='{"access_token": "FAKEACCESS987654", "error": "bad"}', response_code=401,
		)
		host_mail = self.make_job(status="Sent", kind="mail", provider="", action="pending")
		invitee_mail = self.make_job(status="Sent", kind="mail", provider="", action="pending", host=None)
		self.as_user(ADMIN)
		out = api.list_jobs(booking_uid=self.booking.booking_uid)
		self.assertGreaterEqual(out["total"], 2)
		row = next(r for r in out["rows"] if r["name"] == job.name)
		self.assertEqual(set(row), {"name", "kind", "provider", "action", "booking_uid", "status", "reason", "attempts", "response_code", "response_excerpt", "modified", "audience"})
		blob = json.dumps(out)
		for marker in ("FAKEREFRESH123456", "FAKEACCESS987654"):
			self.assertNotIn(marker, blob)
		self.assertTrue(row["modified"].endswith("Z"))
		# the log screen's lowercase provider words, case-insensitive
		webhooks = api.list_jobs(booking_uid=self.booking.booking_uid, provider="webhook")["rows"]
		self.assertTrue(webhooks and all(r["kind"] == "webhook" for r in webhooks))
		mails = api.list_jobs(booking_uid=self.booking.booking_uid, provider="email")["rows"]
		self.assertTrue(mails and all(r["kind"] == "mail" for r in mails))
		# who each mail went to (T-53): a mail job without a host is the invitee's; other kinds say nothing
		self.assertEqual({r["name"]: r["audience"] for r in mails if r["name"] in (host_mail.name, invitee_mail.name)},
			{host_mail.name: "host", invitee_mail.name: "invitee"})
		self.assertEqual(row["audience"], "")
		self.assertNotIn("host", row)
		self.assertEqual({r["status"] for r in api.list_jobs(booking_uid=self.booking.booking_uid, status="Sent")["rows"]}, {"Sent"})
		self.assertEqual(api.list_jobs(booking_uid="bk_none")["total"], 0)
		self.assertEqual(api.list_jobs(page=999)["rows"], [])
		for bad in ({"status": "Weird"}, {"page": 0}, {"page": 10001}):
			with self.assertRaises(frappe.ValidationError):
				api.list_jobs(**bad)

	def test_retry_turns_a_failed_row_into_sent_once_the_provider_answers(self):
		"""G14: a webhook the receiver rejected is retried by the admin and lands once the receiver answers 200."""
		with LocalServer(responses=[(400, {})]) as server:  # first answer 400, then 200
			frappe.set_user(ADMIN)
			out = api.save_webhook({"url": f"http://127.0.0.1:{server.port}/t22-retry", "events": ["booking.created"]})
			frappe.set_user("Administrator")
			frappe.db.commit()  # nosemgrep
			wh = out["webhook"]["name"]
			self.addCleanup(lambda: (frappe.set_user("Administrator"), frappe.db.set_value("Scheduler Job", {"webhook": wh}, "webhook", None), frappe.delete_doc("Scheduler Webhook", wh, force=True, ignore_permissions=True), frappe.db.commit()))
			job = self.make_job(webhook=wh, status="Queued", payload=json.dumps({"delivery_id": "evt_t22"}))
			self.assertEqual(runner.run_job(job.name), "ran")
			failed = frappe.db.get_value("Scheduler Job", job.name, ["status", "reason"], as_dict=True)
			self.assertEqual(failed.status, "Failed")
			self.assertIn("rejected", failed.reason)
			self.as_user(ADMIN)
			row = api.retry_job(job.name)
			self.assertEqual((row["status"], row["attempts"], row["reason"]), ("Queued", 0, ""))
			frappe.db.commit()  # nosemgrep  (the request would commit here; a worker then runs the job)
			frappe.set_user("Administrator")
			self.assertEqual(runner.run_job(job.name), "ran")
			after = frappe.db.get_value("Scheduler Job", job.name, ["status", "response_code", "attempts"], as_dict=True)
			self.assertEqual((after.status, after.response_code, after.attempts), ("Sent", 200, 1))
			self.assertEqual(len(server.seen), 2)

	def test_retry_refuses_sent_jobs_and_unknown_names(self):
		sent = self.make_job(status="Sent")
		self.as_user(ADMIN)
		with self.assertRaises(frappe.ValidationError):
			api.retry_job(sent.name)
		with self.assertRaises(frappe.DoesNotExistError):
			api.retry_job("no-such-job")
		self.assertEqual(frappe.db.get_value("Scheduler Job", sent.name, "status"), "Sent")


class TestNoSecretsAnywhere(Case):
	"""G16: no answer of any method in api/integrations.py has a key containing secret, token or refresh."""

	def calls(self):
		return [
			("get_cards", {}), ("get_location_options", {}), ("get_mail_state", {}),
			("list_jobs", {}), ("list_webhooks", {}),
			("save_crm_settings", {"settings": {"crm_lead_source": "Benchpress Scheduler"}}),
			("test_connection", {"provider": "google", "scope": "host"}),
			("test_connection", {"provider": "zoho", "scope": "workspace"}),
			("disconnect", {"provider": "zoho", "scope": "workspace"}),
			("set_calendar_selection", {"provider": "google", "calendars": ["primary"]}),
		]

	@responses.activate
	def test_no_key_and_no_value_holds_a_secret(self):
		self.connect(user=HOST)
		self.zoho_connect()
		responses.add(responses.GET, g.API + "/calendars/primary/events", json=g.fx("events_list"))
		responses.add(responses.GET, ZOHO_LEADS, json=z.fx("module_leads"))
		responses.add(responses.GET, "https://www.zohoapis.com/crm/v7/users", json=z.fx("users_current"))
		responses.add(responses.POST, "https://accounts.zoho.com/oauth/v2/token/revoke", json={})
		seen = 0
		for user in (ADMIN, HOST, "Administrator"):
			frappe.set_user(user)
			for name, args in self.calls():
				fn = getattr(api, name)
				try:
					out = fn(**args)
				except (frappe.PermissionError, frappe.ValidationError):
					continue
				seen += 1
				for key in keys(out):
					self.assertIsNone(FORBIDDEN_KEY.search(key.rsplit(".", 1)[-1]), f"{user} {name}: {key}")
				blob = json.dumps(out, default=str)
				for marker in ("FAKE-ACCESS", "FAKE-REFRESH", "FAKEACCESS", "FAKEREFRESH", "FAKE-GOOGLE-CLIENT-SECRET", "FAKE-CLIENT-SECRET"):
					self.assertNotIn(marker, blob, f"{user} {name}")
		self.assertGreater(seen, 8)
		frappe.set_user("Administrator")

	def test_client_saves_and_webhook_secret_rule(self):
		"""The save methods answer with a card (no secret). Only a new webhook shows its secret, once, under `secret`.
		The client keys are saved by a System Manager (SEC-01); the webhook by the admin."""
		self.as_user(g.STAFF)
		for out in (
			api.save_google_client(g.CLIENT_ID, g.CLIENT_SECRET_VALUE),
			api.save_zoho_client("com", z.CLIENT_ID, z.CLIENT_SECRET_VALUE),
		):
			for key in keys(out):
				self.assertIsNone(FORBIDDEN_KEY.search(key.rsplit(".", 1)[-1]), key)
			blob = json.dumps(out)
			# the public client_id may appear on a card; no secret value or token marker may
			for secret in (g.CLIENT_SECRET_VALUE, z.CLIENT_SECRET_VALUE, "FAKE-ACCESS", "FAKE-REFRESH", "FAKE-GOOGLE-CLIENT-SECRET", "FAKE-CLIENT-SECRET"):
				self.assertNotIn(secret, blob)
		self.as_user(ADMIN)
		with LocalServer() as server:
			created = api.save_webhook({"url": f"http://127.0.0.1:{server.port}/t22-keys", "events": ["booking.created"]})
		self.addCleanup(lambda: (frappe.set_user("Administrator"), frappe.delete_doc("Scheduler Webhook", created["webhook"]["name"], force=True, ignore_permissions=True), frappe.db.commit()))
		self.assertEqual(set(created), {"webhook", "secret"})
		self.assertEqual(list(keys(created["webhook"])).count(".secret"), 0)
		self.assertNotIn(created["secret"], json.dumps(api.list_webhooks()))
