"""What is connected, and what a host may pick (plan §3.5, §3.8). Read-only, no network, no secrets.

The five card states are computed here so every screen and every job agrees:
not_configured, not_connected, connected, needs_reauth, error. "connected" needs a stored refresh token
AND a successful call in the last 24 hours (``verified_at_utc``); nothing else may print "Connected".
"""

from __future__ import annotations

from datetime import timedelta

import frappe
from frappe.utils import get_datetime

from benchpress_scheduler.engine.validation import utcnow

VERIFIED_WINDOW = timedelta(hours=24)
GOOGLE_CALENDAR_APP = "benchpress-scheduler-calendar"  # fixed, so its callback URL is known before anyone connects
CONNECTION_FIELDS = [
	"name", "provider", "scope", "user", "account_label", "status", "status_reason", "verified_at_utc", "last_error",
]
CREDENTIAL_FREE = ("Jitsi", "Custom link", "Phone", "In person")


def has_password(doctype: str, name: str, fieldname: str) -> bool:
	"""Whether a Password field has a stored value. Never decrypts it."""
	auth = frappe.qb.DocType("__Auth")
	row = (
		frappe.qb.from_(auth)
		.select(auth.name)
		.where((auth.doctype == doctype) & (auth.name == name) & (auth.fieldname == fieldname))
		.limit(1)
		.run()
	)
	return bool(row)


def google_client_configured() -> bool:
	try:
		if not frappe.db.get_single_value("Google Settings", "enable"):
			return False
		if not frappe.db.get_single_value("Google Settings", "client_id"):
			return False
		return has_password("Google Settings", "Google Settings", "client_secret")
	except Exception:
		return False


def get_connection(provider: str, scope: str, user: str | None = None) -> dict | None:
	"""The connection row as a plain dict, plus ``has_refresh_token``. None when there is no row."""
	filters = {"provider": provider, "scope": scope}
	if scope == "Host":
		if not user:
			return None
		filters["user"] = user
	row = frappe.db.get_value("Scheduler Connection", filters, CONNECTION_FIELDS, as_dict=True)
	if not row:
		return None
	row["has_refresh_token"] = row.name in names_with_refresh_token([row])
	return row


def connection_state(provider: str, scope: str, user: str | None = None, now=None) -> dict:
	"""``{state, account_label, verified_at, reason}`` for a card (plan §3.5)."""
	now = now or utcnow()
	out = {"state": "not_configured", "account_label": "", "verified_at": None, "reason": ""}
	if not google_client_configured():
		return out
	conn = get_connection(provider, scope, user)
	if not conn or not conn["has_refresh_token"]:
		out["state"] = "not_connected"
		return out
	out.update(
		account_label=conn.get("account_label") or "",
		verified_at=conn.get("verified_at_utc"),
		reason=conn.get("status_reason") or "",
	)
	if conn["status"] == "Needs reauth":
		out["state"] = "needs_reauth"
	elif conn["status"] == "Error":
		out["state"] = "error"
	elif conn.get("verified_at_utc") and now - get_datetime(conn["verified_at_utc"]) <= VERIFIED_WINDOW:
		out["state"] = "connected"
	else:
		# A token is stored but no call has confirmed it lately: do not call it connected.
		out["state"] = "not_connected"
		out["reason"] = out["reason"] or "Not checked in the last 24 hours. Test the connection."
	return out


def host_user(host: str) -> str | None:
	return frappe.db.get_value("Scheduler Host", host, "user") if host else None


def host_calendar_connection(host: str) -> dict | None:
	"""The host's Google Calendar connection, with a refresh token. Else None."""
	user = host_user(host)
	if not user:
		return None
	conn = get_connection("Google", "Host", user)
	return conn if conn and conn["has_refresh_token"] else None


def token_cache_name(connected_app: str, user: str) -> str:
	"""The name Frappe gives a user's Token Cache, for reading many at once."""
	return f"{connected_app}-{user}"


def names_with_refresh_token(rows) -> set[str]:
	"""Which connection rows hold a refresh token, in one query. Never decrypts it.

	Google keeps it in the user's Token Cache of the calendar Connected App. A row marked ``Needs reauth`` counts as
	well: Frappe deletes the Token Cache after a refused grant, and the host must still see "reconnect" while the
	calendar jobs wait for it."""
	owners = {token_cache_name(GOOGLE_CALENDAR_APP, row.user): row.name for row in rows if row.provider == "Google"}
	if not owners:
		return set()
	auth = frappe.qb.DocType("__Auth")
	stored = (
		frappe.qb.from_(auth)
		.select(auth.name)
		.where(auth.fieldname == "refresh_token")
		.where(auth.doctype == "Token Cache")
		.where(auth.name.isin(sorted(owners)))
		.run()
	)
	found = {owners[name] for (name,) in stored if name in owners}
	return found | {row.name for row in rows if row.provider == "Google" and row.status == "Needs reauth"}


def host_calendar_connections(hosts) -> dict[str, dict]:
	"""`host_calendar_connection` for many hosts in three queries: the newest Google row of each, with a refresh token.
	Hosts without one are left out."""
	hosts = [host for host in dict.fromkeys(hosts or ()) if host]
	if not hosts:
		return {}
	users = {
		host: user
		for host, user in frappe.get_all("Scheduler Host", filters={"name": ("in", hosts)}, fields=["name", "user"], as_list=True)
		if user
	}
	if not users:
		return {}
	newest: dict[tuple, dict] = {}
	for row in frappe.get_all(
		"Scheduler Connection",
		filters={"scope": "Host", "provider": "Google", "user": ("in", sorted(set(users.values())))},
		fields=CONNECTION_FIELDS,
		order_by="creation desc",
	):
		newest.setdefault(row.user, row)
	with_token = names_with_refresh_token(list(newest.values()))
	connections = {}
	for host, user in users.items():
		row = newest.get(user)
		if row is not None and row.name in with_token:
			connections[host] = dict(row, has_refresh_token=True)
	return connections


def location_options(host: str | None = None) -> list[dict]:
	"""Which location types this host may pick: ``[{type, selectable, reason}]``.

	The four credential-free types are always on. Google Meet needs that host's own connection; the reason says what
	is missing, so the editor can explain a greyed option.
	"""
	options = [{"type": t, "selectable": True, "reason": "", "message": ""} for t in CREDENTIAL_FREE]
	user = host_user(host) if host else None

	def entry(type_, ok, reason, message=""):
		# `reason` is a stable code for the screen (connect_first, not_configured, reconnect);
		# `message` is the sentence a tooltip may show.
		return {"type": type_, "selectable": bool(ok), "reason": "" if ok else reason, "message": "" if ok else message}

	g_ok, g_reason, g_msg = False, "connect_first", "Connect your Google Calendar first."
	if not google_client_configured():
		g_reason, g_msg = "not_configured", "Google is not set up for this workspace yet. Ask an admin."
	else:
		conn = get_connection("Google", "Host", user) if user else None
		if conn and conn["has_refresh_token"]:
			g_ok = conn["status"] == "Active"
			g_reason, g_msg = "reconnect", "Reconnect your Google Calendar."
	options.append(entry("Google Meet", g_ok, g_reason, g_msg))
	return options
