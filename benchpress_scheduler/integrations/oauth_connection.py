"""The OAuth plumbing of Google Calendar (plan 3.5): one Scheduler Connection row per provider, scope and user, its
status, the authorised call with one retry after a 401, and the revoke.

* Google Calendar keeps its tokens in Frappe's Token Cache through a Connected App, like Gmail does.
  ``TimedConnectedApp`` adds what Frappe's refresh lacks: a timeout inside the free/busy budget, an expiry margin,
  and telling a refused grant (``None`` from Frappe, "Needs reauth") from a slow or failing token endpoint (retried).
* Frappe never calls ``revocation_uri``; ``revoke`` does, before a connection is removed.

Variables that hold a secret, code, state or token carry ``token`` or ``secret`` in the name (rule 8.1-13).
"""

from __future__ import annotations

import math
import secrets
from collections.abc import Callable
from datetime import timedelta

import frappe
import requests
from frappe.integrations.doctype.connected_app.connected_app import ConnectedApp
from frappe.integrations.doctype.token_cache.token_cache import TokenCache
from oauthlib.oauth2 import InvalidGrantError

from benchpress_scheduler.engine.validation import utcnow
from benchpress_scheduler.integrations import busy
from benchpress_scheduler.integrations.base import ProviderError, log_error_redacted, redact_text

CONNECTION = "Scheduler Connection"
STATE_TTL_SECONDS = 600
REFRESH_MARGIN_SECONDS = 90
VERIFIED_WRITE_EVERY = timedelta(seconds=60)
TIMEOUT = (5.0, 10.0)
SPENT_BUDGET_SECONDS = 0.05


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


# --------------------------------------------------------------------------- token errors


def refused_grant(error: BaseException | None) -> bool:
	"""The provider no longer accepts the grant: the host must connect again."""
	if isinstance(error, InvalidGrantError):
		return True
	return getattr(error, "error", None) == "invalid_grant" or str(error) == "invalid_grant"


def token_error(error: BaseException, label: str) -> ProviderError:
	"""The ProviderError for a failed refresh."""
	if isinstance(error, ProviderError):
		return error
	if isinstance(error, requests.Timeout):
		return ProviderError("timeout", True, f"{label} did not answer the token request in time.")
	if isinstance(error, requests.RequestException):
		return ProviderError("network_error", True, f"{label} could not be reached for a token.")
	if refused_grant(error):
		return ProviderError("invalid_grant", False, f"{label} refused the grant.")
	code = getattr(error, "error", "") or type(error).__name__
	if code in ("invalid_client", "unauthorized_client"):
		# A wrong client id or secret is the workspace's setup, not this host's grant: an Error with the provider's words.
		detail = redact_text(str(getattr(error, "description", "") or ""))[:200]
		return ProviderError("invalid_client", False, f"{label} refused the client: {detail or code}")
	return ProviderError("auth_error", False, f"{label} token error: {code}")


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
		try:
			token_cache = super().get_active_token(user)
		except Exception:
			# A failure after a good refresh answer (saving the new token): later Frappe 16 logs it and answers None,
			# an older one lets it through. Both become a retry below, never "Needs reauth".
			self.log_error("Token Refresh Error")
			token_cache = None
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


def revoke(url: str, refresh_token_value: str | None) -> None:
	"""Best effort: a provider that is down must not keep a host from disconnecting."""
	if not refresh_token_value:
		return
	try:
		http("POST", url, data={"token": refresh_token_value}, raise_for_status=False, max_retries=0)
	except ProviderError:
		pass


def remove_connection(connection_name: str) -> None:
	frappe.delete_doc(CONNECTION, connection_name, ignore_permissions=True, force=True)  # plan 8.2: the caller matched the owner


# --------------------------------------------------------------------------- the authorised call


def authorised_request(
	connection_name: str,
	method: str,
	url: str,
	*,
	label: str,
	get_access_token: Callable[..., str],
	headers: dict | None = None,
	params: dict | None = None,
	json_body=None,
):
	"""One request with the connection's access token; after a 401 the token is refreshed and the request sent once
	more. A second 401 marks the connection ``Needs reauth``. Returns the response for every other status."""
	response = None
	for attempt in (0, 1):
		access_token = get_access_token(connection_name, force=bool(attempt))
		send = {"Authorization": f"Bearer {access_token}", "Content-Type": "application/json; charset=UTF-8", **(headers or {})}
		response = http(method, url, headers=send, params=params, json=json_body, raise_for_status=False, **request_options())
		if response.status_code != 401:
			return response
	set_status(connection_name, "Needs reauth", f"{label} rejected the saved connection. Connect again.")
	raise ProviderError("needs_reauth", False, f"{label} needs to be connected again.")
