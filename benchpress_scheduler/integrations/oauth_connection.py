"""The OAuth plumbing Google Calendar and Zoho share (plan 3.5): one Scheduler Connection row per provider, scope
and user, its status, the authorised call with one retry after a 401, the revoke, and the token endpoint.

* Google Calendar keeps its tokens in Frappe's Token Cache through a Connected App, like Gmail does.
  ``TimedConnectedApp`` adds what Frappe's refresh lacks: a timeout inside the free/busy budget, an expiry margin,
  and telling a refused grant (``None`` from Frappe, "Needs reauth") from a slow or failing token endpoint (retried).
* Zoho keeps its tokens on the row: Connected App has one fixed token address, while a Zoho account's data centre
  and ``api_domain`` only arrive with the code. The token endpoint is reached through ``requests_oauthlib``.
* Frappe never calls ``revocation_uri``; ``revoke`` does, before a connection is removed.

Variables that hold a secret, code, state or token carry ``token`` or ``secret`` in the name (rule 8.1-13).
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import secrets
from collections.abc import Callable
from datetime import timedelta

import frappe
import requests
from frappe.integrations.doctype.connected_app.connected_app import ConnectedApp
from frappe.integrations.doctype.token_cache.token_cache import TokenCache
from oauthlib.oauth2 import InvalidGrantError
from requests_oauthlib import OAuth2Session

from benchpress_scheduler.engine.validation import utcnow
from benchpress_scheduler.integrations import busy
from benchpress_scheduler.integrations.base import ProviderError, error_for_response, log_error_redacted, redact_text

CONNECTION = "Scheduler Connection"
STATE_TTL_SECONDS = 600
REFRESH_MARGIN_SECONDS = 90
VERIFIED_WRITE_EVERY = timedelta(seconds=60)
TIMEOUT = (5.0, 10.0)
SPENT_BUDGET_SECONDS = 0.05
_STATE_RE = re.compile(r"^[A-Za-z0-9_\-]{43}$")  # token_urlsafe(32)


# --------------------------------------------------------------------------- time budget


def request_timeout() -> tuple[float, float]:
	"""Inside a free/busy budget the HTTP timeouts shrink to what is left of it."""
	left = busy.remaining_seconds()
	if left is None:
		return TIMEOUT
	if left <= SPENT_BUDGET_SECONDS:
		raise ProviderError("timeout", True, "The free/busy time budget is spent.")
	return (min(TIMEOUT[0], left), min(TIMEOUT[1], left))


def request_options() -> dict:
	"""Extra ``http_request`` arguments: inside a budget a short timeout and no retry, else the defaults."""
	if busy.remaining_seconds() is None:
		return {}
	return {"timeout": request_timeout(), "max_retries": 0}


def http(method: str, url: str, **kwargs):
	from benchpress_scheduler.jobs import runner

	return runner.http(method, url, **kwargs)


# --------------------------------------------------------------------------- state of the web flow


def state_key(provider: str, state_token: str) -> bytes:
	return frappe.cache.make_key(f"sched_{provider}_oauth_state:" + hashlib.sha256(state_token.encode()).hexdigest())


def new_state(provider: str, user: str, scope: str) -> str:
	"""32 random bytes, kept 10 minutes with the user and scope. Returned once, never stored in clear."""
	state_token = secrets.token_urlsafe(32)
	frappe.cache.set(  # nosemgrep: frappe-cache-breaks-multitenancy (key is made with make_key)
		state_key(provider, state_token),
		json.dumps({"user": user, "provider": provider, "scope": scope}),
		ex=STATE_TTL_SECONDS,
	)
	return state_token


def consume_state(provider: str, state_token: str, user: str) -> dict | None:
	"""The stored ``{user, provider, scope}`` if the state is known, unused, unexpired and bound to ``user``.
	The state is deleted by the read (GETDEL), so a replay or another user's try finds nothing."""
	if not isinstance(state_token, str) or not _STATE_RE.match(state_token):
		return None
	raw = frappe.cache.getdel(state_key(provider, state_token))
	if not raw:
		return None
	try:
		data = json.loads(raw)
	except ValueError:
		return None
	if not isinstance(data, dict) or data.get("provider") != provider or data.get("user") != user:
		return None
	if data.get("scope") not in ("host", "workspace"):
		return None
	return data


# --------------------------------------------------------------------------- token endpoint


def refused_grant(error: BaseException | None, refused: tuple[str, ...] = ("invalid_grant",)) -> bool:
	"""The provider no longer accepts the grant: the host must connect again."""
	if isinstance(error, InvalidGrantError):
		return True
	return getattr(error, "error", None) in refused or str(error) in refused


def token_error(
	error: BaseException, label: str, refused: tuple[str, ...] = ("invalid_grant",), busy_errors: tuple[str, ...] = ()
) -> ProviderError:
	"""The ProviderError for a failed code exchange or refresh."""
	if isinstance(error, ProviderError):
		return error
	if isinstance(error, requests.Timeout):
		return ProviderError("timeout", True, f"{label} did not answer the token request in time.")
	if isinstance(error, requests.RequestException):
		return ProviderError("network_error", True, f"{label} could not be reached for a token.")
	if refused_grant(error, refused):
		return ProviderError("invalid_grant", False, f"{label} refused the grant.")
	code = getattr(error, "error", "") or type(error).__name__
	if code in busy_errors:
		return ProviderError("rate_limited", True, f"{label} refused the request for now. It will be retried.")
	if code in ("invalid_client", "unauthorized_client"):
		# A wrong client id or secret is the workspace's setup, not this host's grant: an Error with the provider's words.
		detail = redact_text(str(getattr(error, "description", "") or ""))[:200]
		return ProviderError("invalid_client", False, f"{label} refused the client: {detail or code}")
	return ProviderError("auth_error", False, f"{label} token error: {code}")


def check_token_response(response):
	"""A token answer that failed without an OAuth ``error`` field (a 5xx page, a proxy) is an HTTP error."""
	try:
		body = response.json()
	except ValueError:
		body = None
	if response.status_code >= 400 and not (isinstance(body, dict) and "error" in body):
		raise error_for_response(response, "POST", response.url)
	return response


def token_session(client_id: str, redirect_uri: str | None = None, scope: str | None = None) -> OAuth2Session:
	session = OAuth2Session(client_id, redirect_uri=redirect_uri, scope=scope)
	session.register_compliance_hook("access_token_response", check_token_response)
	session.register_compliance_hook("refresh_token_response", check_token_response)
	return session


def fetch_token(token_url: str, client: dict, redirect_uri: str, oauth_code_token: str) -> dict:
	"""Swap an authorisation code for tokens. Raises what ``token_error`` makes of a failure."""
	session = token_session(client["client_id"], redirect_uri=redirect_uri)
	return session.fetch_token(
		token_url,
		code=oauth_code_token,
		client_secret=client["client_secret"],
		include_client_id=True,
		timeout=request_timeout(),
	)


def refresh_token(token_url: str, client: dict, refresh_token_value: str) -> dict:
	"""A new access token for a stored refresh token. The refresh token is kept when none comes back."""
	session = token_session(client["client_id"])
	return session.refresh_token(
		token_url,
		refresh_token=refresh_token_value,
		client_id=client["client_id"],
		client_secret=client["client_secret"],
		timeout=request_timeout(),
	)


def expires_at(body: dict):
	try:
		seconds = int(body.get("expires_in") or 3600)
	except (TypeError, ValueError):
		seconds = 3600
	return utcnow() + timedelta(seconds=max(60, min(seconds, 86400)))


# --------------------------------------------------------------------------- Connected App (Google Calendar)


class MarginTokenCache(TokenCache):
	"""Frappe's Token Cache, expired ``expiry_margin`` seconds early so a call never starts with a dying token."""

	expiry_margin: float = REFRESH_MARGIN_SECONDS

	def is_expired(self):
		return self.get_expires_in() < self.expiry_margin


class TimedConnectedApp(ConnectedApp):
	"""Frappe's Connected App with a refresh timeout, an expiry margin and a refresh failure it can tell apart.

	``get_active_token`` returns ``None`` when there is no token or the grant was refused (Frappe then deletes the
	Token Cache), and raises a retryable ``ProviderError`` when the token endpoint was slow or failed. Inside the
	free/busy budget it never refreshes: Frappe's refresh waits up to 30 s for its file lock."""

	label = "Google"
	refresh_job = "benchpress_scheduler.integrations.google.refresh_access_token"
	expiry_margin: float = REFRESH_MARGIN_SECONDS
	refresh_error: BaseException | None = None
	token_cache_found = False

	def get_token_cache(self, user):
		name = f"{self.name}-{user}"
		self.token_cache_found = bool(frappe.db.exists("Token Cache", name))
		if not self.token_cache_found:
			return None
		token_cache = MarginTokenCache("Token Cache", name)
		token_cache.expiry_margin = self.expiry_margin
		return token_cache

	def get_oauth2_session(self, user=None, init=False):
		session = super().get_oauth2_session(user, init)
		refresh = session.refresh_token

		def refresh_in_time(*args, **kwargs):
			kwargs.setdefault("timeout", request_timeout())
			try:
				return refresh(*args, **kwargs)
			except Exception as error:
				self.refresh_error = error
				raise

		session.refresh_token = refresh_in_time
		return session

	def get_active_token(self, user=None):
		user = user or frappe.session.user
		if busy.remaining_seconds() is not None:
			return self.get_token_in_budget(user)
		self.refresh_error = None
		token_cache = super().get_active_token(user)
		if token_cache is None and self.token_cache_found and not refused_grant(self.refresh_error):
			error = self.refresh_error or ProviderError("auth_error", True, f"{self.label} could not refresh the connection.")
			raise token_error(error, self.label)
		return token_cache

	def get_token_in_budget(self, user: str):
		"""A token due for a refresh is refreshed by a job; the call goes on while the old one still has the budget
		left to live, else it is skipped (free/busy then serves its last answer)."""
		token_cache = self.get_token_cache(user)
		if token_cache is None or not token_cache.is_expired():
			return token_cache
		forced = math.isinf(self.expiry_margin)
		frappe.enqueue(
			self.refresh_job, queue="short", job_id=f"token_refresh:{token_cache.name}", deduplicate=True, user=user, force=forced
		)
		if not forced and token_cache.get_expires_in() > busy.BUDGET_SECONDS:
			return token_cache
		raise ProviderError("timeout", True, f"The {self.label} token is being refreshed. The last answer is used.")

	def log_error(self, title=None, message=None, **kwargs):
		# Frappe logs the failed refresh with every frame's locals in developer mode; the request body holds the tokens.
		log_error_redacted(title or "Token Refresh Error")


def get_connected_app(name: str, force_refresh: bool = False) -> TimedConnectedApp:
	"""The Connected App from the document cache; ``force_refresh`` refreshes even a fresh token (after a 401)."""
	app = TimedConnectedApp(frappe.get_cached_doc("Connected App", name).as_dict())
	app.expiry_margin = math.inf if force_refresh else REFRESH_MARGIN_SECONDS
	return app


def revoke_token_cache(app: ConnectedApp, user: str) -> None:
	"""Revoke the user's refresh token at the provider (best effort), then delete the Token Cache."""
	token_cache = app.get_token_cache(user)
	if not token_cache:
		return
	if app.revocation_uri:
		revoke(app.revocation_uri, token_cache.get_password("refresh_token", raise_exception=False))
	frappe.delete_doc("Token Cache", token_cache.name, force=True, ignore_permissions=True)  # plan 8.2: the user's own token


def flow_state_matches(app_name: str, user: str, state_token) -> bool:
	"""The callback's state is the one this user's flow stored in the Token Cache, at most 10 minutes ago. Frappe's own
	check (``state != token_cache.state``) lets a missing state through once a flow has finished (None == None)."""
	if not isinstance(state_token, str) or not state_token:
		return False
	row = frappe.db.get_value("Token Cache", f"{app_name}-{user}", ["state", "modified"], as_dict=True)
	if not row or not row.state:
		return False
	if frappe.utils.now_datetime() - frappe.utils.get_datetime(row.modified) > timedelta(seconds=STATE_TTL_SECONDS):
		return False
	return secrets.compare_digest(state_token, row.state)


def clear_flow_state(app_name: str, user: str) -> None:
	"""A failed or refused consent uses its state up; the tokens of an earlier grant stay."""
	frappe.db.set_value("Token Cache", {"name": f"{app_name}-{user}"}, "state", None)


# --------------------------------------------------------------------------- connection rows


def save_connection(provider: str, scope: str, user: str | None, values: dict | None = None) -> str:
	"""Create or update the one row of this provider, scope and user: Active, not yet verified. Returns its name."""
	scope_value = "Workspace" if scope == "workspace" else "Host"
	filters = {"provider": provider, "scope": scope_value}
	if scope_value == "Host":
		filters["user"] = user
	name = frappe.db.get_value(CONNECTION, filters, "name")
	doc = frappe.get_doc(CONNECTION, name) if name else frappe.new_doc(CONNECTION)
	doc.update({"provider": provider, "scope": scope_value, "user": user if scope_value == "Host" else None, **(values or {})})
	doc.update({"status": "Active", "status_reason": "", "last_error": "", "verified_at_utc": None})
	if provider == "Google" and not doc.get("calendars"):
		doc.append("calendars", {"calendar_id": "primary", "calendar_name": "Primary calendar", "check_conflicts": 1, "is_destination": 1})
	doc.flags.ignore_permissions = True  # plan 8.2: no role has DocType rights on Scheduler Connection
	doc.save() if name else doc.insert()
	if scope_value == "Host":
		after_reconnect(doc.name)
	return doc.name


def after_reconnect(connection_name: str) -> None:
	"""R-06: calendar jobs that failed while the connection was broken run again once this save is committed."""
	try:
		frappe.enqueue("benchpress_scheduler.notify.connection.restored", queue="short", enqueue_after_commit=True, name=connection_name)
	except Exception:
		log_error_redacted("Scheduler: could not queue the re-send after a reconnect")


def set_status(connection_name: str, status: str, reason: str = "") -> None:
	"""Needs reauth / Error / Active, with a redacted reason. Commits: a failing job rolls back afterwards."""
	values = {"status": status, "status_reason": redact_text(reason)[:500]}
	if status != "Active":
		values["last_error"] = values["status_reason"]
	frappe.db.set_value(CONNECTION, connection_name, values)
	frappe.db.commit()  # nosemgrep
	if status != "Active":
		from benchpress_scheduler.notify import connection

		connection.queue_check()  # R-06: tell the host once


def mark_verified(connection_name: str, account_label: str | None = None) -> None:
	"""A call succeeded: the connection is verified now (state.py: ``connected`` needs this within 24 h)."""
	row = frappe.db.get_value(CONNECTION, connection_name, ["verified_at_utc", "status"], as_dict=True)
	if not row:
		return
	now = utcnow()
	if account_label is None and row.status == "Active" and row.verified_at_utc and now - row.verified_at_utc < VERIFIED_WRITE_EVERY:
		return
	values = {"verified_at_utc": now, "status": "Active", "status_reason": "", "last_error": ""}
	if account_label:
		values["account_label"] = account_label[:140]
	frappe.db.set_value(CONNECTION, connection_name, values)
	frappe.db.commit()  # nosemgrep


def mark_provider_needs_reauth(provider: str, reason: str) -> None:
	"""The client changed: every connection of the provider must be made again; each host is told once."""
	frappe.db.set_value(CONNECTION, {"provider": provider}, {"status": "Needs reauth", "status_reason": reason})
	from benchpress_scheduler.notify import connection

	frappe.db.after_commit.add(connection.queue_check)  # R-06


def revoke(url: str, refresh_token_value: str | None, in_query: bool = False) -> None:
	"""Best effort: a provider that is down must not keep a host from disconnecting."""
	if not refresh_token_value:
		return
	form = {"token": refresh_token_value}
	try:
		http("POST", url, params=form if in_query else None, data=None if in_query else form, raise_for_status=False, max_retries=0)
	except ProviderError:
		pass


def remove_connection(connection_name: str) -> None:
	frappe.delete_doc(CONNECTION, connection_name, ignore_permissions=True, force=True)  # plan 8.2: the caller matched the owner


# --------------------------------------------------------------------------- tokens kept on the row (Zoho)


def get_row_token(connection_name: str, label: str, refresh: Callable[[dict, str], dict], force: bool = False) -> str:
	"""A valid access token from the row, refreshed under a row lock when about to expire (or ``force``).

	``refresh(row, refresh_token)`` returns the row values to store: ``access_token``, ``expires_at_utc`` and any
	provider extra. A refused grant marks the row ``Needs reauth``."""
	row = frappe.db.get_value(CONNECTION, connection_name, ["expires_at_utc", "status"], as_dict=True)
	if not row:
		raise ProviderError("not_connected", False, f"{label} is not connected.")
	if row.status == "Needs reauth":
		raise ProviderError("needs_reauth", False, f"{label} needs to be connected again.")
	if not force and fresh(row):
		access_token = stored_token(connection_name, "access_token")
		if access_token:
			return access_token
	frappe.db.get_value(CONNECTION, connection_name, "name", for_update=True)  # one refresh at a time
	row = frappe.db.get_value(CONNECTION, connection_name, ["expires_at_utc", "dc", "api_domain"], as_dict=True)
	if not force and fresh(row) and (access_token := stored_token(connection_name, "access_token")):
		frappe.db.commit()  # nosemgrep  (releases the lock)
		return access_token
	refresh_token_value = stored_token(connection_name, "refresh_token")
	if not refresh_token_value:
		frappe.db.commit()  # nosemgrep
		raise ProviderError("not_connected", False, f"{label} is not connected.")
	try:
		values = refresh(row, refresh_token_value)
	except ProviderError as error:
		frappe.db.rollback()
		if error.code == "invalid_grant":
			set_status(connection_name, "Needs reauth", f"{label} no longer accepts the saved connection. Connect again.")
			raise ProviderError("needs_reauth", False, f"{label} needs to be connected again.") from None
		frappe.db.commit()  # nosemgrep
		raise
	doc = frappe.get_doc(CONNECTION, connection_name)
	doc.update(values)
	doc.flags.ignore_permissions = True  # plan 8.2: no role has DocType rights on Scheduler Connection
	doc.save()
	frappe.db.commit()  # nosemgrep
	return values["access_token"]


def fresh(row) -> bool:
	return bool(row.expires_at_utc) and (row.expires_at_utc - utcnow()).total_seconds() > REFRESH_MARGIN_SECONDS


def stored_token(connection_name: str, fieldname: str) -> str:
	from frappe.utils.password import get_decrypted_password

	return get_decrypted_password(CONNECTION, connection_name, fieldname, raise_exception=False) or ""


# --------------------------------------------------------------------------- the authorised call


def authorised_request(
	connection_name: str,
	method: str,
	url: str,
	*,
	label: str,
	get_access_token: Callable[..., str],
	scheme: str = "Bearer",
	headers: dict | None = None,
	params: dict | None = None,
	json_body=None,
):
	"""One request with the connection's access token; after a 401 the token is refreshed and the request sent once
	more. A second 401 marks the connection ``Needs reauth``. Returns the response for every other status."""
	response = None
	for attempt in (0, 1):
		access_token = get_access_token(connection_name, force=bool(attempt))
		send = {"Authorization": f"{scheme} {access_token}", "Content-Type": "application/json; charset=UTF-8", **(headers or {})}
		response = http(method, url, headers=send, params=params, json=json_body, raise_for_status=False, **request_options())
		if response.status_code != 401:
			return response
	set_status(connection_name, "Needs reauth", f"{label} rejected the saved connection. Connect again.")
	raise ProviderError("needs_reauth", False, f"{label} needs to be connected again.")
