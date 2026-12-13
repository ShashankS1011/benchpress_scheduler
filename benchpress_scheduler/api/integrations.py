"""Integration API (plan §3.5). STUB written by T-06 (fdev) with the final signatures; sdev fills the
bodies from T-18/T-22 and owns the file from then on.

Stub states are honest: every card is `not_configured` (plan §3.5), nothing ever says `connected`."""

import frappe
from frappe.query_builder import Order
from frappe.query_builder.functions import Count, Lower
from frappe.rate_limiter import rate_limit

from benchpress_scheduler.api._common import ADMIN_ROLE, HOST_ROLE, invalid, is_admin, is_system_manager, require_role, sched_error
from benchpress_scheduler.engine import ratelimit
from benchpress_scheduler.integrations import busy, gmail, google, state, store, webhooks, zoho_oauth
from benchpress_scheduler.integrations.base import ProviderError, redact_text
from benchpress_scheduler.jobs import outbox

PROVIDERS = ("google", "zoho")
SCOPES = ("host", "workspace")


def _check_provider_scope(provider: str, scope: str):
	if provider not in PROVIDERS:
		invalid(frappe._("Unknown provider."), ["provider"])
	if scope not in SCOPES:
		invalid(frappe._("Unknown scope."), ["scope"])
	if scope == "workspace":
		require_role(ADMIN_ROLE)


ZOHO_NOTE = "Not yet tested with a real Zoho account."
ZOHO_DC_NOTE = " The Calendar and Meeting addresses for this data centre are also unconfirmed."


def _verified_dcs(settings, fieldname: str) -> set[str]:
	return {p.strip().lower() for p in (settings.get(fieldname) or "").replace(",", "\n").splitlines() if p.strip()}


def zoho_note(scope: str, dc: str, settings) -> str:
	"""Honest line for the Zoho card (T-24, plan 41 review). Every data centre, .com included, says it is not
	verified live until a successful live test call for THAT data centre has set the flag; outside .com the
	Calendar and Meeting addresses are also unconfirmed. A host card is clear only when both Calendar and Meeting
	were verified for the data centre; the workspace (CRM) card has no live flag yet, so it keeps the line."""
	dc = (dc or "com").strip().lower()
	if scope == "host" and dc in _verified_dcs(settings, "zoho_calendar_verified_dcs") and dc in _verified_dcs(settings, "zoho_meeting_verified_dcs"):
		return ""
	return ZOHO_NOTE + (ZOHO_DC_NOTE if dc != "com" else "")


def _iso(value):
	return frappe.utils.get_datetime(value).strftime("%Y-%m-%dT%H:%M:%SZ") if value else None


def _calendar_rows(conn: dict | None) -> list[dict]:
	if not conn:
		return []
	return [
		{
			"id": r.calendar_id,
			"name": r.calendar_name or r.calendar_id,
			"check_conflicts": 1 if r.check_conflicts else 0,
			"is_destination": 1 if r.is_destination else 0,
		}
		for r in frappe.get_doc("Scheduler Connection", conn["name"]).calendars
	]


def zoho_card(scope: str = "workspace", user: str | None = None) -> dict:
	"""The Zoho card. State comes from ``state.connection_state``; no secret, token or id ever appears."""
	user = user or frappe.session.user
	st = state.connection_state("Zoho", "Workspace" if scope == "workspace" else "Host", user)
	settings = frappe.get_doc("Scheduler Integration Settings")
	card = {
		"provider": "zoho",
		"scope": scope,
		"parts": ["crm", "calendar", "meeting"],
		"state": st["state"],
		"account_label": st["account_label"],
		"verified_at": _iso(st["verified_at"]),
		"reason": st["reason"],
		# the redirect address and the client ID are for Benchpress staff, who register the client (SEC-01)
		"redirect_uris": [zoho_oauth.redirect_uri()] if scope == "workspace" and is_system_manager() else [],
		"dc": st["dc"] or settings.zoho_dc or "com",
		"notes": zoho_note(scope, st["dc"] or settings.zoho_dc or "com", settings),
	}
	if scope == "workspace" and is_system_manager():  # a public identifier, but only staff manage the client
		card["client_id"] = (settings.zoho_client_id or "").strip()
	if scope == "host":
		card["calendars"] = _calendar_rows(state.get_connection("Zoho", "Host", user))
	return card


GOOGLE_NOTE = "Not yet tested with a real Google account."


def google_card(scope: str = "host", user: str | None = None) -> dict:
	"""The Google card. Workspace scope is the client (and, for System Managers only, the client ID and the redirect
	addresses); host scope is the caller's own calendar. No secret, token or id ever appears."""
	user = user or frappe.session.user
	if scope == "workspace":
		configured = state.google_client_configured()
		staff = is_system_manager()
		return {
			"provider": "google",
			"scope": "workspace",
			"parts": ["calendar", "meet", "mail"],
			"state": "not_connected" if configured else "not_configured",
			"account_label": "",
			"verified_at": None,
			"reason": "Client saved. Each host connects their own calendar." if configured else "",
			"redirect_uris": google.redirect_uris() if staff else [],
			"dc": "",
			"notes": GOOGLE_NOTE,
			"client_id": (frappe.db.get_single_value("Google Settings", "client_id") or "").strip() if configured and staff else "",
		}
	st = state.connection_state("Google", "Host", user)
	conn = state.get_connection("Google", "Host", user)
	calendars = _calendar_rows(conn)
	return {
		"provider": "google",
		"scope": "host",
		"parts": ["calendar", "meet"],
		"state": st["state"],
		"account_label": st["account_label"],
		"verified_at": _iso(st["verified_at"]),
		"reason": st["reason"],
		"redirect_uris": [],
		"dc": "",
		"notes": GOOGLE_NOTE,
		"calendars": calendars,
	}


def _check_google_host():
	"""Host scope for Google: a host, or an admin who has a host profile (an admin without one gets INVALID, not 403)."""
	user = frappe.session.user
	if is_admin() and not frappe.db.exists("Scheduler Host", {"user": user}):
		invalid(frappe._("Set up your host profile first."), [])
	_check_host_profile("host")


def _google_connection():
	return state.get_connection("Google", "Host", frappe.session.user)


def _zoho_connection(scope: str):
	"""The caller's Zoho connection row as a dict (name, ...), or None."""
	return state.get_connection("Zoho", "Workspace" if scope == "workspace" else "Host", frappe.session.user)


def _check_host_profile(scope: str):
	if scope == "host":
		require_role(HOST_ROLE)
		if not frappe.db.exists("Scheduler Host", {"user": frappe.session.user}):
			invalid(frappe._("Set up your host profile first."), [])


WEBHOOK_FIELDS = ["name", "url", "scope", "team", "event_type", "is_active", "paused_reason", "failure_count"]


def _webhook_rows(filters: dict | None = None) -> list[dict]:
	"""Subscriptions for the admin list, oldest first, in two queries. Never the secret."""
	rows = frappe.get_all("Scheduler Webhook", filters=filters, fields=WEBHOOK_FIELDS, order_by="creation asc")
	events: dict[str, list[str]] = {row.name: [] for row in rows}
	for row in frappe.get_all(
		"Scheduler Webhook Event",
		filters={"parent": ("in", list(events) or [""]), "parenttype": "Scheduler Webhook"},
		fields=["parent", "event"],
		order_by="idx asc",
	):
		events[row.parent].append(row.event)
	return [
		{
			"name": row.name,
			"url": row.url,
			"scope": row.scope,
			"team": row.team or "",
			"event_type": row.event_type or "",
			"events": events[row.name],
			"is_active": 1 if row.is_active else 0,
			"paused_reason": row.paused_reason or "",
			"failure_count": row.failure_count or 0,
		}
		for row in rows
	]


def _get_webhook(name):
	if not isinstance(name, str) or not frappe.db.exists("Scheduler Webhook", name):
		sched_error("NOT_FOUND", frappe._("Webhook not found."))
	return frappe.get_doc("Scheduler Webhook", name)


def _parse_webhook(webhook) -> dict:
	"""Validate the shape of the `webhook` argument; the DocType validates the rest."""
	if not isinstance(webhook, dict):
		invalid(frappe._("The webhook is not valid."), ["webhook"])
	url = webhook.get("url")
	if not isinstance(url, str) or not url.strip():
		invalid(frappe._("Enter the web address to post to."), ["url"])
	scope = webhook.get("scope") or "Workspace"
	if scope not in webhooks.SCOPES:
		invalid(frappe._("Choose where this webhook applies."), ["scope"])
	events = webhook.get("events")
	if not isinstance(events, list) or not events or not all(isinstance(e, str) for e in events):
		invalid(frappe._("Choose at least one event."), ["events"])
	if any(e not in webhooks.EVENTS for e in events):
		invalid(frappe._("Unknown event."), ["events"])
	if len(set(events)) != len(events):
		invalid(frappe._("An event is listed twice."), ["events"])
	out = {"url": url.strip(), "scope": scope, "events": events, "is_active": webhook.get("is_active", 1)}
	for key, doctype in (("team", "Scheduler Team"), ("event_type", "Scheduler Event Type"), ("name", "Scheduler Webhook")):
		value = webhook.get(key)
		if value in (None, ""):
			continue
		if not isinstance(value, str) or not frappe.db.exists(doctype, value):
			invalid(frappe._("Not found."), [key])
		out[key] = value
	return out


def _check_webhook_url(url: str) -> None:
	try:
		webhooks.check_target(url)
	except ProviderError as e:
		invalid(e.message or frappe._("This address is not allowed."), ["url"])


JITSI_NOTE = "Needs no account. Each booking gets its own meeting room."


def jitsi_card() -> dict:
	"""Jitsi needs no keys: ``ready`` (its own value, never the word for a live account)."""
	return {
		"provider": "jitsi",
		"scope": "host" if not is_admin() else "workspace",
		"parts": ["meeting"],
		"state": "ready",
		"account_label": "",
		"verified_at": None,
		"reason": "",
		"redirect_uris": [],
		"dc": "",
		"notes": JITSI_NOTE,
	}


def webhooks_card() -> dict:
	"""Admin only. ``count`` is the number of subscriptions; the state is ``ready`` when one is active."""
	total = frappe.db.count("Scheduler Webhook")
	active = frappe.db.count("Scheduler Webhook", {"is_active": 1})
	return {
		"provider": "webhooks",
		"scope": "workspace",
		"parts": ["webhooks"],
		"state": "ready" if active else "not_configured",
		"account_label": "",
		"verified_at": None,
		"reason": "",
		"redirect_uris": [],
		"dc": "",
		"notes": "",
		"count": total,
		"active_count": active,
	}


@frappe.whitelist(methods=["GET"])
def get_cards():
	"""Every card, with a state computed here (plan 3.5). A host gets own host-scope cards; an admin also the workspace ones."""
	require_role()
	has_profile = bool(frappe.db.exists("Scheduler Host", {"user": frappe.session.user}))
	cards = []
	if is_admin():
		cards.append(google_card("workspace"))
	if not is_admin() or has_profile:
		cards.append(google_card("host"))
	cards.append(zoho_card("workspace" if is_admin() else "host"))
	if is_admin() and has_profile:
		cards.append(zoho_card("host"))
	cards.append(jitsi_card())
	if is_admin():
		cards.append(webhooks_card())
	result = {
		"cards": cards,
		"mail": gmail.mail_state(frappe.session.user),
	}
	if is_admin():
		result["crm_settings"] = crm_settings()
	return result


@frappe.whitelist(methods=["GET"])
def get_location_options():
	require_role()
	host = frappe.db.get_value("Scheduler Host", {"user": frappe.session.user}, "name")
	return state.location_options(host)


@frappe.whitelist(methods=["POST"])
@rate_limit(limit=ratelimit.scaled(20), seconds=60, ip_based=False, user_based=True)
def save_google_client(client_id: str, client_secret: str):
	"""Store the Google client in Frappe's Google Settings and the Gmail Connected App. Never returns the secret.
	System Manager only (Benchpress staff): a Scheduler Admin must not swap the client every host consents to."""
	require_role("System Manager")
	if not isinstance(client_id, str) or not client_id.strip() or len(client_id.strip()) > 200:
		invalid(frappe._("Enter the client ID."), ["client_id"])
	client_secret = client_secret.strip() if isinstance(client_secret, str) else ""
	if not client_secret or len(client_secret) > 500:
		invalid(frappe._("Enter the client secret."), ["client_secret"])
	google.save_client(client_id.strip(), client_secret)
	return google_card("workspace")


@frappe.whitelist(methods=["POST"])
@rate_limit(limit=ratelimit.scaled(20), seconds=60, ip_based=False, user_based=True)
def save_zoho_client(dc: str, client_id: str, client_secret: str):
	"""Store the Zoho client (data centre, id, secret). The answer is the card: it never holds the secret.
	System Manager only (Benchpress staff), like the Google client."""
	require_role("System Manager")
	if not isinstance(dc, str) or dc.strip().lower() not in zoho_oauth.DCS:
		invalid(frappe._("Choose a data centre."), ["dc"])
	if not isinstance(client_id, str) or not client_id.strip() or len(client_id.strip()) > 200:
		invalid(frappe._("Enter the client ID."), ["client_id"])
	client_secret = client_secret.strip() if isinstance(client_secret, str) else ""
	if not client_secret or len(client_secret) > 500:
		invalid(frappe._("Enter the client secret."), ["client_secret"])
	zoho_oauth.save_client(dc.strip().lower(), client_id.strip(), client_secret)
	return zoho_card("workspace")


CRM_SETTING_KEYS = ("crm_record_type", "crm_lead_source", "crm_trigger_workflows", "crm_cancel_action")


def crm_settings() -> dict:
	"""Current CRM settings (admins only; callers check the role)."""
	doc = frappe.get_doc("Scheduler Integration Settings")
	return {
		"crm_record_type": doc.crm_record_type or "Lead",
		"crm_lead_source": doc.crm_lead_source or "",
		"crm_trigger_workflows": 1 if doc.crm_trigger_workflows else 0,
		"crm_cancel_action": doc.crm_cancel_action or "Mark cancelled",
	}


@frappe.whitelist(methods=["POST"])
def save_crm_settings(settings: dict):
	"""Lead or Contact, lead source, whether Zoho workflows run, and what a cancel does."""
	require_role(ADMIN_ROLE)
	if not isinstance(settings, dict):
		invalid(frappe._("The settings are not valid."), ["settings"])
	doc = frappe.get_doc("Scheduler Integration Settings")
	if "crm_record_type" in settings:
		if settings["crm_record_type"] not in ("Lead", "Contact", "Contact and Account"):
			invalid(frappe._("Choose Lead, Contact, or Contact and Account."), ["crm_record_type"])
		doc.crm_record_type = settings["crm_record_type"]
	if "crm_lead_source" in settings:
		source = settings["crm_lead_source"]
		if not isinstance(source, str) or not source.strip() or len(source.strip()) > 80:
			invalid(frappe._("Enter a lead source of up to 80 characters."), ["crm_lead_source"])
		doc.crm_lead_source = source.strip()
	if "crm_trigger_workflows" in settings:
		doc.crm_trigger_workflows = 1 if settings["crm_trigger_workflows"] in (1, True, "1") else 0
	if "crm_cancel_action" in settings:
		if settings["crm_cancel_action"] not in ("Mark cancelled", "Do nothing"):
			invalid(frappe._("Choose what happens on a cancel."), ["crm_cancel_action"])
		doc.crm_cancel_action = settings["crm_cancel_action"]
	store.save_doc(doc)  # no role has DocType rights on this single; Scheduler Admin checked above
	return crm_settings()


@frappe.whitelist(methods=["POST"])
@rate_limit(limit=ratelimit.scaled(20), seconds=600, ip_based=False, user_based=True)
def begin_oauth(provider: str, scope: str):
	"""``{url}`` to send the browser to. Google: Frappe's Connected App flow, its state kept in the caller's Token Cache.
	Zoho: the state is 32 random bytes kept 10 minutes, single use, bound to the caller."""
	require_role()
	user = frappe.session.user
	_check_provider_scope(provider, scope)
	if provider == "google":
		if scope != "host":
			invalid(frappe._("Google connects per host."), ["scope"])
		if not state.google_client_configured():
			sched_error("NOT_CONFIGURED", frappe._("Google is not set up for this workspace yet. Ask an admin."))
		_check_google_host()
		return {"url": google.begin(user)}
	_check_host_profile(scope)
	if not state.zoho_client_configured():
		sched_error("NOT_CONFIGURED", frappe._("Zoho is not set up for this workspace yet. Ask an admin."))
	state_token = zoho_oauth.new_state(user, scope)
	return {"url": zoho_oauth.authorize_url(scope, state_token)}


@frappe.whitelist(methods=["POST"])
def test_connection(provider: str, scope: str):
	require_role()
	_check_provider_scope(provider, scope)
	if provider == "google":
		return _google_test(scope)
	_check_host_profile(scope)
	conn = _zoho_connection(scope)
	if conn and conn["has_refresh_token"]:
		try:
			zoho_oauth.test_connection(conn["name"])
		except ProviderError:
			pass  # the card shows the reason (status Error or Needs reauth); nothing is raised to the browser
		frappe.db.commit()  # nosemgrep
	return zoho_card(scope)


def _google_test(scope: str) -> dict:
	if scope != "host":
		return google_card("workspace")
	_check_google_host()
	conn = _google_connection()
	if conn and conn["has_refresh_token"]:
		try:
			google.test_connection(conn["name"])
		except ProviderError:
			pass  # the card shows the reason (status Error or Needs reauth)
		frappe.db.commit()  # nosemgrep
	return google_card("host")


@frappe.whitelist(methods=["POST"])
def disconnect(provider: str, scope: str):
	require_role()
	_check_provider_scope(provider, scope)
	if provider == "google":
		if scope != "host":
			return google_card("workspace")
		_check_google_host()
		conn = _google_connection()
		if conn:
			google.disconnect(conn["name"])
		return google_card("host")
	_check_host_profile(scope)
	conn = _zoho_connection(scope)
	if conn:
		zoho_oauth.disconnect(conn["name"])
	return zoho_card(scope)


MAX_CALENDARS = 50


@frappe.whitelist(methods=["POST"])
def set_calendar_selection(provider: str, calendars: list):
	"""Which of the caller's calendars block time, and which one receives bookings.

	``calendars`` is a list of ``{id, check_conflicts (default 1), is_destination}``; a bare id string means
	"blocks time". A calendar not in the list stops blocking. At most one is the destination; when none is
	named the current one stays. Ids must be calendars the connection already knows."""
	require_role()
	if provider not in PROVIDERS:
		invalid(frappe._("Unknown provider."), ["provider"])
	user = frappe.session.user
	if provider == "google":
		_check_google_host()
		conn = _google_connection()
	else:
		_check_host_profile("host")
		conn = _zoho_connection("host")
	if not conn or not conn["has_refresh_token"]:
		invalid(frappe._("Connect your calendar first."), ["provider"])
	if not isinstance(calendars, list) or len(calendars) > MAX_CALENDARS:
		invalid(frappe._("The calendar list is not valid."), ["calendars"])
	picked: dict[str, dict] = {}
	for item in calendars:
		if isinstance(item, str):
			item = {"id": item}
		if not isinstance(item, dict) or not isinstance(item.get("id"), str) or not item["id"] or len(item["id"]) > 300:
			invalid(frappe._("The calendar list is not valid."), ["calendars"])
		if item["id"] in picked:
			invalid(frappe._("A calendar is listed twice."), ["calendars"])
		picked[item["id"]] = {
			"check_conflicts": item.get("check_conflicts", 1) in (1, True, "1"),
			"is_destination": item.get("is_destination", 0) in (1, True, "1"),
		}
	doc = frappe.get_doc("Scheduler Connection", conn["name"])
	known = {r.calendar_id for r in doc.calendars}
	unknown = [i for i in picked if i not in known]
	if unknown:
		invalid(frappe._("This calendar is not on your account."), ["calendars"])
	destinations = [i for i, v in picked.items() if v["is_destination"]]
	if len(destinations) > 1:
		invalid(frappe._("Choose one calendar to receive bookings."), ["calendars"])
	keep = next((r.calendar_id for r in doc.calendars if r.is_destination and r.calendar_id in known), None)
	destination = destinations[0] if destinations else keep
	for row in doc.calendars:
		row.check_conflicts = 1 if picked.get(row.calendar_id, {}).get("check_conflicts") else 0
		row.is_destination = 1 if row.calendar_id == destination else 0
	store.save_doc(doc)  # the caller owns this connection (matched on their own user above)
	frappe.cache.delete_keys(busy.CACHE_PREFIX)  # the next slot list reads the new selection
	return google_card("host") if provider == "google" else zoho_card("host")


def _gmail_call(fn):
	try:
		return fn(frappe.session.user)
	except gmail.GmailError as e:
		if e.code == "NOT_CONFIGURED":
			sched_error("NOT_CONFIGURED", frappe._(e.message))
		invalid(frappe._(e.message))


@frappe.whitelist(methods=["GET"])
def get_mail_state():
	require_role()
	return gmail.mail_state(frappe.session.user)


@frappe.whitelist(methods=["POST"])
@rate_limit(limit=ratelimit.scaled(20), seconds=600, ip_based=False, user_based=True)
def begin_gmail_connect():
	require_role()
	return {"url": _gmail_call(gmail.begin)}


@frappe.whitelist(methods=["POST"])
@rate_limit(limit=ratelimit.scaled(20), seconds=600, ip_based=False, user_based=True)
def finish_gmail_connect():
	"""No input: the address comes from Gmail, never from the caller."""
	require_role()
	return _gmail_call(gmail.finish)


@frappe.whitelist(methods=["POST"])
def disconnect_mail():
	require_role()
	return _gmail_call(gmail.disconnect)


JOB_PAGE_SIZE = 25
JOB_STATUSES = ("Queued", "Running", "Sending", "Sent", "Skipped", "Failed", "Retrying", "Dead")
JOB_FIELDS = ["name", "kind", "provider", "action", "booking_uid", "status", "reason", "attempts", "response_code", "response_excerpt", "modified", "host"]
# The log screen sends lowercase provider words; job rows hold mixed case and an empty provider for mail.
JOB_PROVIDER_KINDS = {"email": "mail", "mail": "mail", "webhook": "webhook", "webhooks": "webhook"}


def _job_row(row) -> dict:
	"""One log row. Free text goes through the redactor again, so nothing secret can show even if it was stored.
	``audience`` says who a mail job wrote to: "host" (a host's mail carries the host, jobs/outbox.plan), "invitee",
	or "" for every other kind (T-53, asked by T-52 for 47 host 3 and 48 M7; the host id itself is not returned)."""
	return {
		"name": row["name"],
		"kind": row["kind"],
		"provider": row.get("provider") or "",
		"action": row.get("action") or "",
		"booking_uid": row.get("booking_uid") or "",
		"status": row["status"],
		"reason": redact_text(row.get("reason") or ""),
		"attempts": row.get("attempts") or 0,
		"response_code": row.get("response_code") or 0,
		"response_excerpt": redact_text(row.get("response_excerpt") or ""),
		"modified": _iso(row["modified"]),
		"audience": (("host" if row.get("host") else "invitee") if row["kind"] == "mail" else ""),
	}


@frappe.whitelist(methods=["GET"])
def list_jobs(booking_uid: str = "", provider: str = "", status: str = "", page: int = 1):
	"""The integration log, newest first, 25 a page. Admin only. Free text is redacted."""
	require_role(ADMIN_ROLE)
	for value, field in ((booking_uid, "booking_uid"), (provider, "provider"), (status, "status")):
		if not isinstance(value, str) or len(value) > 140:
			invalid(frappe._("The filter is not valid."), [field])
	try:
		page = int(page)
	except (TypeError, ValueError):
		invalid(frappe._("The page is not valid."), ["page"])
	if page < 1 or page > 10000:
		invalid(frappe._("The page is not valid."), ["page"])
	if status and status not in JOB_STATUSES:
		invalid(frappe._("Unknown status."), ["status"])
	job = frappe.qb.DocType("Scheduler Job")
	query = frappe.qb.from_(job)
	if booking_uid:
		query = query.where(job.booking_uid == booking_uid)
	if status:
		query = query.where(job.status == status)
	if provider:
		word = provider.strip().lower()
		if word in JOB_PROVIDER_KINDS:
			query = query.where(job.kind == JOB_PROVIDER_KINDS[word])
		else:
			query = query.where(Lower(job.provider) == word)
	total = query.select(Count("*")).run()[0][0]
	rows = (
		query.select(*[job[f] for f in JOB_FIELDS])
		.orderby(job.modified, order=Order.desc)
		.orderby(job.name, order=Order.desc)
		.limit(JOB_PAGE_SIZE)
		.offset((page - 1) * JOB_PAGE_SIZE)
		.run(as_dict=True)
	)
	return {"rows": [_job_row(r) for r in rows], "total": total}


@frappe.whitelist(methods=["POST"])
@rate_limit(limit=ratelimit.scaled(60), seconds=60, ip_based=False, user_based=True)
def retry_job(name: str):
	"""Put a Failed, Dead or Skipped job back in the queue; a worker runs it within a moment. Returns the row."""
	require_role(ADMIN_ROLE)
	if not isinstance(name, str) or not frappe.db.exists("Scheduler Job", name):
		sched_error("NOT_FOUND", frappe._("Job not found."))
	if not outbox.retry(name)["queued"]:
		invalid(frappe._("Only a failed, dead or skipped job can be retried."), ["name"])
	row = frappe.db.get_value("Scheduler Job", name, JOB_FIELDS, as_dict=True)
	return _job_row(row)


@frappe.whitelist(methods=["GET"])
def list_webhooks():
	require_role(ADMIN_ROLE)
	return _webhook_rows()


@frappe.whitelist(methods=["POST"])
def save_webhook(webhook: dict):
	"""Create or update a subscription. ``secret`` is in the answer only when the row is created."""
	require_role(ADMIN_ROLE)
	data = _parse_webhook(webhook)
	url = data["url"]
	_check_webhook_url(url)
	name = data.get("name")
	if name:
		doc = _get_webhook(name)
		was_paused = bool(doc.paused_reason) and not doc.is_active
	else:
		doc = frappe.new_doc("Scheduler Webhook")
		was_paused = False
	doc.url = url
	doc.scope = data["scope"]
	doc.team = data.get("team")
	doc.event_type = data.get("event_type")
	doc.is_active = 1 if data.get("is_active", 1) else 0
	doc.set("events", [{"event": e} for e in data["events"]])
	if doc.is_active and (was_paused or not name):
		doc.failure_count = 0
	secret = None
	if not name:
		secret = webhooks.new_secret()
		doc.secret = secret
	store.save_doc(doc, insert=not name)
	out = {"webhook": _webhook_rows({"name": doc.name})[0]}
	if secret:
		out["secret"] = secret
	return out


@frappe.whitelist(methods=["POST"])
def rotate_webhook_secret(name: str):
	require_role(ADMIN_ROLE)
	doc = _get_webhook(name)
	secret = webhooks.new_secret()
	doc.secret = secret
	store.save_doc(doc)
	return {"secret": secret}


@frappe.whitelist(methods=["POST"])
def delete_webhook(name: str):
	require_role(ADMIN_ROLE)
	_get_webhook(name)
	store.delete_webhook(name)


@frappe.whitelist(methods=["POST"])
@rate_limit(limit=ratelimit.scaled(20), seconds=60, ip_based=False, user_based=True)
def send_test_webhook(name: str):
	require_role(ADMIN_ROLE)
	_get_webhook(name)
	return webhooks.send_test(name)
