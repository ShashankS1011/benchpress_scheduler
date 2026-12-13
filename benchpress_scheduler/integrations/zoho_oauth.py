"""Zoho OAuth: client settings, the web flow, token refresh, and the one authorised API call (plan 3.5, R-ZHO-01/02).

* The client (data centre, id, secret) lives in ``Scheduler Integration Settings``; the secret is a Password
  field and is read with ``get_password`` only here.
* The web flow, the token endpoint (``requests_oauthlib``), the connection row, its status and the 401 retry are
  shared with Google in ``oauth_connection``; Zoho keeps its tokens on the row because Frappe's Connected App has one
  fixed token address and does not follow Zoho's data centres or ``api_domain``.
* The data centre of a connection comes from the ``location`` Zoho sends back with the code (``in``, ``eu``,
  ``us``...). The code is exchanged at that data centre's accounts server and every later call goes to the
  ``api_domain`` of the token response, never to a hard-coded host.
* ``call`` refreshes the access token when it is about to expire, retries once after a 401, and turns
  ``invalid_grant`` into ``Needs reauth``. "Connected" needs ``verified_at_utc`` (set by a successful call).

Variables that hold a secret, code, state or token have ``token`` or ``secret`` in their name (rule 8.1-13).
"""

from __future__ import annotations

from collections.abc import Callable

import frappe
from frappe.utils import get_url

from benchpress_scheduler.integrations import oauth_connection, zoho_dc
from benchpress_scheduler.integrations.base import ProviderError, error_for_response, log_error_redacted, redact_text
from benchpress_scheduler.integrations.oauth_connection import mark_verified, set_status

SETTINGS = "Scheduler Integration Settings"
CONNECTION = "Scheduler Connection"
PROVIDER = "zoho"
LABEL = "Zoho"
CALLBACK_METHOD = "benchpress_scheduler.api.oauth.zoho_callback"
DCS = ("com", "in", "eu")  # offered in the settings (plan 2.2)

# Workspace connection = CRM. Host connection = Calendar and Meeting (T-24 confirms these live).
# SEC-10: each module gets only the operations the code uses, where Zoho documents that narrower scope; no CRM scope
# allows DELETE. Sources and the scopes kept wide are listed in docs/INTEGRATIONS.md ("Why these scopes").
CRM_SCOPES = (
	"ZohoCRM.modules.leads.CREATE",  # upsert by Email (the upsert page lists ALL, WRITE or CREATE)
	"ZohoCRM.modules.leads.UPDATE",  # upsert may update the Lead it finds
	"ZohoCRM.modules.contacts.READ",  # search by email
	"ZohoCRM.modules.contacts.CREATE",  # upsert by Email
	"ZohoCRM.modules.contacts.UPDATE",  # link an existing Contact to its Account
	"ZohoCRM.modules.accounts.READ",  # search by name
	"ZohoCRM.modules.accounts.CREATE",  # insert
	"ZohoSearch.securesearch.READ",
	"ZohoCRM.modules.events.CREATE",  # insert the booking's Event
	"ZohoCRM.modules.events.UPDATE",  # reschedule or mark it cancelled
	"ZohoCRM.settings.fields.READ",
	"ZohoCRM.settings.modules.READ",
	"ZohoCRM.users.READ",
)
HOST_SCOPES = (
	"ZohoCalendar.calendar.READ",  # list the host's calendars
	"ZohoCalendar.event.ALL",  # create, read, update and delete the booking's event: every operation is used
	"ZohoCalendar.freebusy.READ",  # busy time
	"ZohoMeeting.meeting.ALL",  # kept wide: Zoho does not document which scope its delete-session and user.json calls need
)
REFUSED_GRANT = ("invalid_grant", "invalid_code", "invalid_client_secret")
BUSY_ERRORS = ("access_denied", "Access Denied")


# --------------------------------------------------------------------------- client settings


def redirect_uri() -> str:
	return get_url(f"/api/method/{CALLBACK_METHOD}")


def get_client() -> dict:
	"""``{dc, client_id, client_secret}``. The secret is decrypted here and goes nowhere but the token call."""
	doc = frappe.get_doc(SETTINGS)
	client_secret = doc.get_password("zoho_client_secret", raise_exception=False) or ""
	dc = (doc.zoho_dc or zoho_dc.DEFAULT_DC).strip().lower()
	return {"dc": dc, "client_id": (doc.zoho_client_id or "").strip(), "client_secret": client_secret}


def save_client(dc: str, client_id: str, client_secret: str) -> None:
	"""Store the client. A change of client or data centre marks the workspace connection ``Needs reauth``."""
	doc = frappe.get_doc(SETTINGS)
	changed = (doc.zoho_dc != dc) or (doc.zoho_client_id != client_id)
	if client_secret != (doc.get_password("zoho_client_secret", raise_exception=False) or ""):
		changed = True
	doc.zoho_dc = dc
	doc.zoho_client_id = client_id
	doc.zoho_client_secret = client_secret
	doc.flags.ignore_permissions = True  # plan 8.2: no role has DocType rights on this single; the caller checked Scheduler Admin
	doc.save()
	if changed:
		oauth_connection.mark_provider_needs_reauth(LABEL, "The Zoho client settings changed. Connect again.")


# --------------------------------------------------------------------------- state


def new_state(user: str, scope: str) -> str:
	return oauth_connection.new_state(PROVIDER, user, scope)


def consume_state(state_token: str, user: str) -> dict | None:
	return oauth_connection.consume_state(PROVIDER, state_token, user)


def authorize_url(scope: str, state_token: str) -> str:
	client = get_client()
	scopes = CRM_SCOPES if scope == "workspace" else HOST_SCOPES
	session = oauth_connection.token_session(client["client_id"], redirect_uri=redirect_uri(), scope=",".join(scopes))
	url, _ = session.authorization_url(zoho_dc.auth_url(client["dc"]), state=state_token, access_type="offline", prompt="consent")
	return url


# --------------------------------------------------------------------------- token endpoint


def token_request(request: Callable[[], dict]) -> dict:
	"""Zoho answers some failures with HTTP 200 and ``{"error": ...}``; requests_oauthlib raises those too."""
	try:
		return request()
	except Exception as error:
		raise oauth_connection.token_error(error, LABEL, refused=REFUSED_GRANT, busy_errors=BUSY_ERRORS) from None


def exchange_code(oauth_code_token: str, location: str = "") -> dict:
	"""Swap the authorisation code for tokens at the accounts server of the user's data centre."""
	client = get_client()
	if not client["client_id"] or not client["client_secret"]:
		raise ProviderError("not_configured", False, "The Zoho client is not set up.")
	dc = zoho_dc.from_location(location) or client["dc"]
	body = token_request(lambda: oauth_connection.fetch_token(zoho_dc.token_url(dc), client, redirect_uri(), oauth_code_token))
	dc = zoho_dc.from_location(body.get("location")) or dc
	if not body.get("refresh_token") or not body.get("access_token"):
		raise ProviderError("no_refresh", False, "Zoho did not return a refresh token. Connect again and approve every permission.")
	return {
		"dc": dc,
		"api_domain": zoho_dc.validate_api_domain(body.get("api_domain")) or zoho_dc.crm_base(dc),
		"access_token": body["access_token"],
		"refresh_token": body["refresh_token"],
		"expires_at_utc": oauth_connection.expires_at(body),
	}


def refresh(row, refresh_token_value: str) -> dict:
	"""The row values after a refresh at the connection's own data centre."""
	client = get_client()
	if not client["client_id"]:
		raise ProviderError("not_connected", False, "Zoho is not connected.")
	body = token_request(lambda: oauth_connection.refresh_token(zoho_dc.token_url(row.dc or client["dc"]), client, refresh_token_value))
	if not body.get("access_token"):
		raise ProviderError("auth_error", False, "Zoho returned no access token.")
	values = {"access_token": body["access_token"], "expires_at_utc": oauth_connection.expires_at(body)}
	api_domain = zoho_dc.validate_api_domain(body.get("api_domain"))
	if api_domain:
		values["api_domain"] = api_domain
	return values


# --------------------------------------------------------------------------- connection rows


def save_connection(scope: str, user: str | None, tokens: dict) -> str:
	"""Create or update the one Zoho connection row of this scope and user. Returns its name."""
	return oauth_connection.save_connection(LABEL, scope, user, tokens)


def get_access_token(connection_name: str, force: bool = False) -> str:
	"""A valid access token for the connection, refreshed when it is about to expire (or ``force``)."""
	return oauth_connection.get_row_token(connection_name, LABEL, refresh, force)


# --------------------------------------------------------------------------- the authorised call


def base_url(conn: dict, base: str = "crm") -> str:
	dc = conn.get("dc") or zoho_dc.DEFAULT_DC
	if base == "calendar":
		return zoho_dc.calendar_base(dc)
	if base == "meeting":
		return zoho_dc.meeting_base(dc)
	return (conn.get("api_domain") or zoho_dc.crm_base(dc)).rstrip("/") + "/crm/v7"


def _record_message(response) -> str:
	"""The first record's code and message from a Zoho answer, or ''."""
	try:
		body = response.json()
	except ValueError:
		return ""
	if not isinstance(body, dict):
		return ""
	rows = body.get("data")
	row = rows[0] if isinstance(rows, list) and rows and isinstance(rows[0], dict) else body
	parts = [str(row.get("code") or ""), str(row.get("message") or "")]
	details = row.get("details")
	if isinstance(details, dict) and details.get("api_name"):
		parts.append(f"field {details['api_name']}")
	return redact_text(": ".join(p for p in parts if p))[:300]


def call(
	connection_name: str, method: str, path: str, *, base: str = "crm", params: dict | None = None, json_body=None, headers: dict | None = None
):
	"""One authorised Zoho call. Returns the response for 200/201/202/204/207 and for a 4xx that carries a
	record message (the caller reads per-record results). Raises ``ProviderError`` for everything else:
	429 and 5xx are retryable; 401 after a refresh marks the connection ``Needs reauth``."""
	conn = frappe.db.get_value(CONNECTION, connection_name, ["dc", "api_domain", "status"], as_dict=True)
	if not conn:
		raise ProviderError("not_connected", False, "Zoho is not connected.")
	url = base_url(conn, base) + path
	response = oauth_connection.authorised_request(
		connection_name, method, url, label=LABEL, get_access_token=get_access_token, scheme="Zoho-oauthtoken",
		headers=headers, params=params, json_body=json_body,
	)
	status = response.status_code
	if status in (200, 201, 202, 204, 207):
		mark_verified(connection_name)
		return response
	if status == 429 or status >= 500 or status == 408:
		raise error_for_response(response, method.upper(), url)
	message = _record_message(response)
	if message:
		raise ProviderError("record_failed", False, message)
	raise error_for_response(response, method.upper(), url)


# --------------------------------------------------------------------------- test and disconnect


def _account_label(connection_name: str) -> str | None:
	"""Best effort: the email of the connected Zoho user. A missing scope just leaves the label generic."""
	try:
		body = call(connection_name, "GET", "/users", params={"type": "CurrentUser"}).json()
		user = (body.get("users") or [{}])[0]
		return str(user.get("email") or user.get("full_name") or "")[:140] or None
	except (ProviderError, ValueError, AttributeError, IndexError):
		return None


def test_connection(connection_name: str) -> None:
	"""A live call to the account. Success sets ``verified_at_utc``; failure sets ``Needs reauth`` or ``Error``.
	Raises ``ProviderError`` so the caller can show the reason.

	A workspace connection reads the Leads module metadata (CRM). A host connection lists the Calendar
	calendars and reads the Zoho Meeting user: each success records the data centre in
	``zoho_calendar_verified_dcs`` / ``zoho_meeting_verified_dcs`` (T-24). Zoho Meeting is optional: a host
	without it stays connected for Calendar, and the data centre is simply not recorded for Meeting."""
	conn = frappe.db.get_value(CONNECTION, connection_name, ["scope", "dc"], as_dict=True)
	if conn.scope == "Host":
		return _test_host_connection(connection_name, conn.dc)
	try:
		call(connection_name, "GET", "/settings/modules/Leads")
	except ProviderError as e:
		if e.code != "needs_reauth":
			set_status(connection_name, "Error", e.message or e.code)
		raise
	label = _account_label(connection_name) or f"Zoho account (.{conn.dc})"
	mark_verified(connection_name, label)


def _test_host_connection(connection_name: str, dc: str) -> None:
	from benchpress_scheduler.integrations import zoho_calendar, zoho_meeting

	try:
		zoho_calendar.live_check(connection_name)
	except ProviderError as e:
		if e.code != "needs_reauth":
			set_status(connection_name, "Error", e.message or e.code)
		raise
	label = None
	try:
		label = zoho_meeting.live_check(connection_name)
	except ProviderError as e:
		if e.code == "needs_reauth":
			raise
	mark_verified(connection_name, label or f"Zoho account (.{dc})")


def record_verified_dc(fieldname: str, dc: str) -> None:
	"""Add a data centre to ``zoho_calendar_verified_dcs`` or ``zoho_meeting_verified_dcs`` after a live test.
	For T-24; these fields are written only from a successful call."""
	if fieldname not in ("zoho_calendar_verified_dcs", "zoho_meeting_verified_dcs"):
		raise ValueError(fieldname)
	current = frappe.db.get_single_value(SETTINGS, fieldname) or ""
	seen = [p.strip().lower() for p in current.replace(",", "\n").splitlines() if p.strip()]
	if dc not in seen:
		seen.append(dc)
		frappe.db.set_single_value(SETTINGS, fieldname, "\n".join(seen))


def disconnect(connection_name: str) -> None:
	"""Revoke the refresh token at Zoho (best effort), then delete the connection and its stored tokens."""
	dc = frappe.db.get_value(CONNECTION, connection_name, "dc") or zoho_dc.DEFAULT_DC
	oauth_connection.revoke(zoho_dc.revoke_url(dc), oauth_connection.stored_token(connection_name, "refresh_token"), in_query=True)
	oauth_connection.remove_connection(connection_name)


# --------------------------------------------------------------------------- the callback body


def complete_callback(oauth_code_token: str, state_token: str, location: str, user: str) -> bool:
	"""Everything the callback does after the role check. Returns True when the connection is stored and
	verified. Never raises: any failure is logged without the code and returns False."""
	from benchpress_scheduler.api._common import is_admin, is_host

	try:
		data = consume_state(state_token, user)
		if not data:
			return False
		scope = data["scope"]
		if scope == "workspace" and not is_admin(user):
			return False
		if scope == "host" and not is_host(user):
			return False
		tokens = exchange_code(oauth_code_token, location)
		connection_name = save_connection(scope, user, tokens)
		frappe.db.commit()  # nosemgrep
		try:
			test_connection(connection_name)
		except ProviderError:
			return False  # stored, but not verified: the card says why (Error or Needs reauth)
		return True
	except ProviderError as e:
		frappe.db.rollback()
		log_error_redacted(f"Zoho OAuth callback failed: {e.code}")
		return False
	except Exception:
		frappe.db.rollback()
		log_error_redacted("Zoho OAuth callback failed")
		return False
