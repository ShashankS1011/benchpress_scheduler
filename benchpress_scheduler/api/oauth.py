"""OAuth callbacks (plan §3.5).

`zoho_callback` is GET and NOT allow_guest: a signed-out browser gets Frappe's 403 and nothing is stored. The callbacks
never raise for this app's providers: any failure redirects to `/scheduler/integrations?oauth=failed` (plan §3.5). The
`code` argument is copied into a variable named `oauth_code_token` first so Frappe's traceback sanitizer would hide it
(§8.1-13).

Google returns to Frappe's own Connected App callback; `connected_app_callback` replaces it through
`override_whitelisted_methods` (hooks.py) for every Connected App on the site, so it stays guest-allowed like Frappe's
(a guest is sent to /login and back). It adds one check for every app: the state must be present, equal to the one in
the user's Token Cache and at most 10 minutes old. Frappe compares `state != token_cache.state`, which a missing state
passes once a flow has finished (both None), so a host could be handed someone else's code. For this app's two Google
apps it also redirects instead of raising and lets the calendar app finish the connection."""

import frappe
from frappe.integrations.doctype.connected_app.connected_app import callback as frappe_connected_app_callback
from frappe.rate_limiter import rate_limit

from benchpress_scheduler.api._common import require_role
from benchpress_scheduler.engine import ratelimit
from benchpress_scheduler.integrations import google, oauth_connection, zoho_oauth
from benchpress_scheduler.integrations.base import log_error_redacted

FAILED_PATH = "/scheduler/integrations?oauth=failed"
OK_PATH = "/scheduler/integrations?oauth=ok"


def _redirect(path: str):
	frappe.local.response["type"] = "redirect"
	frappe.local.response["location"] = path


# Frappe's callback is guest-allowed: a provider returns a signed-out browser here and it is sent to /login and back.
@frappe.whitelist(methods=["GET"], allow_guest=True)  # nosemgrep: guest-whitelisted-method
@rate_limit(limit=ratelimit.scaled(30), seconds=600, user_based=True)
def connected_app_callback(code: str | None = None, state: str | None = None, error: str | None = None):
	"""Google sends the browser back here (`.../connected_app.callback/<app>`) with ``code`` and ``state``.

	Frappe's callback stores the tokens; the calendar app then gets its connection row and a test call. Never raises
	for this app's Connected Apps; always redirects. Any other Connected App gets Frappe's callback after the state
	check, with no Scheduler role needed."""
	app_name = connected_app_name()
	user = frappe.session.user
	if user == "Guest":
		return frappe_connected_app_callback(code=code, state=state)
	if app_name not in google.APPS:
		if not oauth_connection.flow_state_matches(app_name, user, state):
			frappe.throw(frappe._("Invalid token state! Check if the token has been created by the OAuth user."))
		return frappe_connected_app_callback(code=code, state=state)
	require_role()
	oauth_code_token = code if isinstance(code, str) else ""
	if error or not oauth_code_token or not oauth_connection.flow_state_matches(app_name, user, state):
		return fail_connected_app(app_name, user)
	try:
		frappe_connected_app_callback(code=oauth_code_token, state=state)
		if app_name == google.CALENDAR_APP_NAME:
			google.finish(user)
			_redirect(OK_PATH)
	except Exception:
		log_error_redacted("Google OAuth callback failed")
		fail_connected_app(app_name, user)


def fail_connected_app(app_name: str, user: str):
	frappe.db.rollback()
	frappe.clear_messages()
	oauth_connection.clear_flow_state(app_name, user)  # a refused or failed consent still uses the state up
	frappe.db.commit()  # nosemgrep
	_redirect(FAILED_PATH)


def connected_app_name() -> str:
	"""The Connected App named by the path, read and refused as Frappe's callback does."""
	request = getattr(frappe.local, "request", None)
	path = request.path[1:].split("/") if request else []
	if len(path) != 4 or not path[3]:
		frappe.throw(frappe._("Invalid Parameters."))
	return path[3]


@frappe.whitelist(methods=["GET"])
def zoho_callback(code: str = "", state: str = "", location: str = "", error: str = ""):
	"""Zoho sends the browser back here with ``code``, ``state`` and ``location`` (the data centre).

	Not allow_guest: a signed-out browser gets Frappe's 403 before this runs and nothing is stored. Signed in,
	the state must be known, unused, unexpired and bound to this user. The redirect target is always
	/scheduler/integrations; the page re-reads the connection state from the server (no claim in the URL)."""
	require_role()
	user = frappe.session.user
	oauth_code_token = code if isinstance(code, str) else ""
	oauth_state_token = state if isinstance(state, str) else ""
	zoho_location = location if isinstance(location, str) else ""
	try:
		if error or not oauth_code_token or not oauth_state_token:
			if oauth_state_token:
				zoho_oauth.consume_state(oauth_state_token, user)  # a refused consent still uses the state up
			return _redirect(FAILED_PATH)
		ok = zoho_oauth.complete_callback(oauth_code_token, oauth_state_token, zoho_location[:20], user)
	except Exception:
		ok = False
	_redirect(OK_PATH if ok else FAILED_PATH)
