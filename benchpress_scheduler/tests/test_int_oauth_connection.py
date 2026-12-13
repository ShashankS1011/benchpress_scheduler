"""1.1: the shared OAuth module and the move of Google Calendar tokens into Frappe's Token Cache.

Run: bench --site scheduler.localhost run-tests --app benchpress_scheduler --module benchpress_scheduler.tests.test_int_oauth_connection

No network: Google answers come from tests/fixtures/google through the `responses` package. Placeholders only (FAKE...).
"""

import time
from datetime import timedelta
from unittest import mock

import frappe
import requests
import responses
from frappe.utils.password import set_encrypted_password
from oauthlib.oauth2 import InvalidClientError, InvalidGrantError
from oauthlib.oauth2.rfc6749.errors import CustomOAuth2Error

from benchpress_scheduler.engine.validation import utcnow
from benchpress_scheduler.integrations import busy, google, oauth_connection, state
from benchpress_scheduler.integrations.base import ProviderError
from benchpress_scheduler.patches import google_tokens_to_token_cache
from benchpress_scheduler.tests import test_int_google as g

HOST = g.HOST_USER
HOST2 = g.HOST_USER2


def old_style_row(user, refresh_token="FAKE-REFRESH-OLD", expires_in_minutes=30, status="Active"):
	"""A Google connection as it was stored before 1.1: the tokens on the row. The token fields have left the DocType,
	so they are written the way the old fields stored them: the secrets in __Auth, the expiry in its kept column."""
	doc = frappe.get_doc({"doctype": "Scheduler Connection", "provider": "Google", "scope": "Host", "user": user, "status": status})
	doc.append("calendars", {"calendar_id": "primary", "calendar_name": "Primary calendar", "check_conflicts": 1, "is_destination": 1})
	doc.insert(ignore_permissions=True)
	set_encrypted_password("Scheduler Connection", doc.name, "FAKE-ACCESS-OLD", "access_token")
	if refresh_token:
		set_encrypted_password("Scheduler Connection", doc.name, refresh_token, "refresh_token")
	connection = frappe.qb.DocType("Scheduler Connection")
	expires = utcnow() + timedelta(minutes=expires_in_minutes)
	frappe.qb.update(connection).set(connection.expires_at_utc, expires).where(connection.name == doc.name).run()
	return doc.name


class TestTokensMoveToTokenCache(g.GoogleCase):
	def setUp(self):
		if not frappe.db.has_column("Scheduler Connection", "expires_at_utc"):
			self.skipTest("This site was installed after the token fields left Scheduler Connection: nothing to move.")
		super().setUp()
		self.set_client()
		frappe.delete_doc("Connected App", google.CALENDAR_APP_NAME, force=True, ignore_permissions=True)  # a site from before 1.1
		frappe.db.commit()  # nosemgrep

	def test_a_row_with_tokens_moves_them_and_keeps_working(self):
		name = old_style_row(HOST)
		google_tokens_to_token_cache.execute()
		token_cache = frappe.get_doc("Token Cache", g.token_cache_name(HOST))
		self.assertEqual((token_cache.connected_app, token_cache.user, token_cache.token_type), (google.CALENDAR_APP_NAME, HOST, "Bearer"))
		self.assertEqual(token_cache.get_password("refresh_token"), "FAKE-REFRESH-OLD")
		self.assertEqual(token_cache.get_password("access_token"), "FAKE-ACCESS-OLD")
		self.assertTrue(28 * 60 <= token_cache.get_expires_in() <= 30 * 60, token_cache.get_expires_in())
		self.assertEqual([s.scope for s in token_cache.scopes], list(google.SCOPES))
		# nothing secret is left on the row, and the row keeps its calendars and status
		self.assertEqual(frappe.db.count("__Auth", {"doctype": "Scheduler Connection", "name": name}), 0)
		connection = frappe.qb.DocType("Scheduler Connection")
		row = frappe.qb.from_(connection).select(connection.status, connection.expires_at_utc).where(connection.name == name).run(as_dict=True)[0]
		self.assertEqual((row.status, row.expires_at_utc), ("Active", None))
		self.assertEqual(len(frappe.get_doc("Scheduler Connection", name).calendars), 1)
		self.assertTrue(state.get_connection("Google", "Host", HOST)["has_refresh_token"])
		with responses.RequestsMock() as rs:  # the moved token is used as it is
			rs.add(responses.POST, f"{g.API}/freeBusy", json=g.fx("freebusy"))
			google.GoogleCalendar().freebusy(frappe.get_doc("Scheduler Connection", name), *g.TestFreeBusy.WINDOW)
			self.assertEqual(rs.calls[0].request.headers["Authorization"], "Bearer FAKE-ACCESS-OLD")

	def test_an_expired_moved_token_is_refreshed_with_its_refresh_token(self):
		name = old_style_row(HOST, expires_in_minutes=-10)
		google_tokens_to_token_cache.execute()
		with responses.RequestsMock() as rs:
			rs.add(responses.POST, g.TOKEN_URL, json=g.fx("token_refresh"))
			self.assertEqual(google.get_access_token(name), "FAKE-ACCESS-NEW")
			self.assertIn("refresh_token=FAKE-REFRESH-OLD", rs.calls[0].request.body)

	def test_a_row_without_a_refresh_token_needs_reauth(self):
		name = old_style_row(HOST, refresh_token=None)
		google_tokens_to_token_cache.execute()
		self.assertFalse(frappe.db.exists("Token Cache", g.token_cache_name(HOST)))
		self.assertEqual(frappe.db.get_value("Scheduler Connection", name, "status"), "Needs reauth")
		self.assertEqual(state.connection_state("Google", "Host", HOST)["state"], "needs_reauth")

	def test_without_a_google_client_every_row_needs_reauth_and_no_token_stays(self):
		names = [old_style_row(HOST), old_style_row(HOST2)]
		frappe.db.set_single_value("Google Settings", "enable", 0)
		google_tokens_to_token_cache.execute()
		self.assertEqual({frappe.db.get_value("Scheduler Connection", n, "status") for n in names}, {"Needs reauth"})
		self.assertEqual(frappe.db.count("__Auth", {"doctype": "Scheduler Connection", "name": ("in", names)}), 0)
		self.assertFalse(frappe.db.exists("Connected App", google.CALENDAR_APP_NAME))

	def test_a_second_run_changes_nothing(self):
		name = old_style_row(HOST)
		google_tokens_to_token_cache.execute()
		google_tokens_to_token_cache.execute()
		self.assertEqual(frappe.get_doc("Token Cache", g.token_cache_name(HOST)).get_password("refresh_token"), "FAKE-REFRESH-OLD")
		self.assertEqual(frappe.db.get_value("Scheduler Connection", name, "status"), "Active")
		self.assertEqual(state.connection_state("Google", "Host", HOST)["state"], "not_connected")  # Active, not yet re-verified

	def test_an_unreadable_token_strands_only_its_own_row(self):
		broken, good = old_style_row(HOST), old_style_row(HOST2)
		auth = frappe.qb.DocType("__Auth")
		frappe.qb.update(auth).set(auth.password, "not-a-fernet-value").where(
			(auth.doctype == "Scheduler Connection") & (auth.name == broken) & (auth.fieldname == "refresh_token")
		).run()
		google_tokens_to_token_cache.execute()
		self.assertEqual(frappe.db.get_value("Scheduler Connection", broken, "status"), "Needs reauth")
		self.assertEqual(frappe.db.get_value("Scheduler Connection", good, "status"), "Active")
		self.assertEqual(frappe.get_doc("Token Cache", g.token_cache_name(HOST2)).get_password("refresh_token"), "FAKE-REFRESH-OLD")

	def test_a_row_without_an_access_token_moves_as_already_expired(self):
		name = old_style_row(HOST, expires_in_minutes=45)
		frappe.db.delete("__Auth", {"doctype": "Scheduler Connection", "name": name, "fieldname": "access_token"})
		google_tokens_to_token_cache.execute()
		self.assertEqual(frappe.db.get_value("Token Cache", g.token_cache_name(HOST), "expires_in"), 0)


class TestTokenErrors(g.GoogleCase):
	def test_each_failure_becomes_the_right_provider_error(self):
		cases = (
			(InvalidGrantError(), "invalid_grant", False),
			(CustomOAuth2Error("invalid_code"), "auth_error", False),
			(InvalidClientError(description="The OAuth client was not found."), "invalid_client", False),
			(requests.ReadTimeout(), "timeout", True),
			(requests.ConnectionError(), "network_error", True),
		)
		for error, code, retryable in cases:
			made = oauth_connection.token_error(error, "Google")
			self.assertEqual((made.code, made.retryable), (code, retryable), error)
		self.assertIn("not found", oauth_connection.token_error(cases[2][0], "Google").message)

	def test_a_failure_after_a_good_refresh_answer_is_retried_not_reauth(self):
		"""Frappe answers None for any failure in its refresh; only a refused grant may become "Needs reauth"."""
		name = self.connect(expires=utcnow() - timedelta(minutes=5))
		with responses.RequestsMock() as rs, mock.patch.object(
			oauth_connection.MarginTokenCache, "update_data", side_effect=RuntimeError("lock wait timeout")
		):
			rs.add(responses.POST, g.TOKEN_URL, json=g.fx("token_refresh"))
			with self.assertRaises(ProviderError) as ctx:
				google.get_access_token(name)
		self.assertTrue(ctx.exception.retryable)
		self.assertEqual(frappe.db.get_value("Scheduler Connection", name, "status"), "Active")
		self.assertTrue(frappe.db.exists("Token Cache", g.token_cache_name(HOST)))

	def test_the_timeout_is_the_default_outside_a_budget_and_what_is_left_inside_one(self):
		self.assertIsNone(busy.remaining_seconds())
		self.assertEqual(oauth_connection.request_timeout(), oauth_connection.TIMEOUT)
		frappe.local.flags.sched_deadline = time.monotonic() + 1.5
		self.addCleanup(setattr, frappe.local.flags, "sched_deadline", None)
		self.assertTrue(all(part <= 1.5 for part in oauth_connection.request_timeout()))
