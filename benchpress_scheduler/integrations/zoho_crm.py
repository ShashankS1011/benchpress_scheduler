"""Zoho CRM v7: push a booking as a Lead or Contact plus a CRM Event (R-ZHO-04 to R-ZHO-06, R-ZHO-08).

Run by the job runner as the ``crm`` / ``Zoho`` handler (``run_job``).

* created: look for a Contact with the invitee's email. A Contact means no Lead. Otherwise upsert a Lead (or a
  Contact, by setting) with ``duplicate_check_fields ["Email"]``. ``Last_Name`` is always set. Then create the
  Event. Each record id is written to the booking (``external``) and committed at once, so a retry after a
  failure in a later step does not start over.
* Mode "Contact and Account": the Account is found by exact name (Search Records, criteria ``equals`` behaves like
  "contains" in Zoho, so rows are filtered to an exact, case-insensitive match here) or created; the Contact is
  upserted by Email with ``Account_Name: {"id": ...}``. The name is the booking's company answer, else the email
  domain unless it is a free-mail domain (then there is no Account). The Event gets ``What_Id`` and
  ``$se_module: "Accounts"``. Sources and unconfirmed points: app/docs/INTEGRATIONS.md.
* rescheduled: update the Event (create it when none was ever made).
* cancelled: "Mark cancelled" prefixes the Event title and adds a note; "Do nothing" skips. A booking that never
  reached Zoho (a Pending one that was declined) is Skipped.
* Field names are read from ``settings/fields?module=...`` (cached one hour). A name Zoho does not know fails
  the job and names the field. Event field names are not documented in the sources, so this check is the
  safety net (UNVERIFIED against a live account, plan L1).
* A 207 answer or a record error is Failed with Zoho's message; 429 and 5xx are retryable (runner back-off).
"""

from __future__ import annotations

import json

import frappe

from benchpress_scheduler.engine import booking as engine
from benchpress_scheduler.engine.validation import get_json_field
from benchpress_scheduler.integrations import locks, state, zoho_oauth
from benchpress_scheduler.integrations.base import ProviderError, redact_text

SETTINGS = "Scheduler Integration Settings"
FIELDS_TTL_SECONDS = 3600
CANCELLED_PREFIX = "Cancelled: "

EVENT_FIELDS = {
	"title": "Event_Title",
	"start": "Start_DateTime",
	"end": "End_DateTime",
	"description": "Description",
	"venue": "Venue",
	"who": "Who_Id",
	"participants": "Participants",
	"what": "What_Id",
}
SE_MODULE = "$se_module"  # a request key, not a field of the module: never checked against settings/fields
RECORD_TYPES = ("Lead", "Contact", "Contact and Account")
FREE_MAIL_DOMAINS = frozenset({
	"gmail.com", "googlemail.com", "outlook.com", "hotmail.com", "live.com", "yahoo.com", "icloud.com", "me.com",
	"aol.com", "proton.me", "protonmail.com", "zoho.com", "zohomail.com", "gmx.com", "yandex.com", "rediffmail.com",
})
PERSON_FIELDS = {"first": "First_Name", "last": "Last_Name", "email": "Email", "phone": "Phone", "company": "Company",
	"source": "Lead_Source", "description": "Description"}


# --------------------------------------------------------------------------- helpers


def _settings() -> dict:
	doc = frappe.get_doc(SETTINGS)
	return {
		"record_type": doc.crm_record_type if doc.crm_record_type in RECORD_TYPES else "Lead",
		"lead_source": (doc.crm_lead_source or "Benchpress Scheduler").strip(),
		"trigger": bool(doc.crm_trigger_workflows),
		"cancel_action": doc.crm_cancel_action or "Mark cancelled",
	}


def split_name(full_name: str) -> tuple[str, str]:
	"""``(first, last)``. ``Last_Name`` is mandatory in Zoho, so a single word goes to the last name and an
	empty name becomes a placeholder."""
	parts = (full_name or "").split()
	if not parts:
		return "", "Unknown"
	if len(parts) == 1:
		return "", parts[0][:80]
	return " ".join(parts[:-1])[:40], parts[-1][:80]


def _answer(answers: dict, *keys: str) -> str:
	for k, v in answers.items():
		if str(k).lower() in keys and isinstance(v, (str, int, float)) and str(v).strip():
			return str(v).strip()[:120]
	return ""


def _dt(value) -> str:
	"""ISO 8601 with offset, as Zoho expects for DateTime fields."""
	return frappe.utils.get_datetime(value).strftime("%Y-%m-%dT%H:%M:%S+00:00")


def _trigger(settings: dict) -> list:
	return ["workflow"] if settings["trigger"] else []


def _results(response) -> list[dict]:
	"""Per-record results. Raises ``ProviderError`` with the record's own message for a 207 or any record
	whose code is not SUCCESS."""
	try:
		body = response.json()
	except ValueError:
		body = {}
	rows = body.get("data") if isinstance(body, dict) else None
	if not isinstance(rows, list) or not rows:
		raise ProviderError("bad_response", False, "Zoho answered without a record result.")
	for row in rows:
		if not isinstance(row, dict):
			continue
		code = str(row.get("code") or "").upper()
		if code and code != "SUCCESS":
			details = row.get("details") if isinstance(row.get("details"), dict) else {}
			extra = f" (field {details['api_name']})" if details.get("api_name") else ""
			raise ProviderError("record_failed", False, f"Zoho refused the record: {code}: {row.get('message') or ''}{extra}".strip())
	return [r for r in rows if isinstance(r, dict)]


def _record_id(row: dict) -> str:
	details = row.get("details") if isinstance(row.get("details"), dict) else {}
	record_id = str(details.get("id") or "")
	if not record_id:
		raise ProviderError("bad_response", False, "Zoho answered without a record id.")
	return record_id


# --------------------------------------------------------------------------- adapter


class ZohoCrm:
	"""CrmAdapter (plan 3.6) for one workspace connection."""

	def __init__(self, conn_name: str):
		self.conn = conn_name

	# metadata ---------------------------------------------------------------
	def field_names(self, module: str, refresh: bool = False) -> list[str]:
		key = f"sched_zoho_fields:{self.conn}:{module}"
		if not refresh and (cached := frappe.cache.get_value(key)):
			return cached
		body = zoho_oauth.call(self.conn, "GET", "/settings/fields", params={"module": module}).json()
		names = [f.get("api_name") for f in (body.get("fields") or []) if isinstance(f, dict) and f.get("api_name")]
		if not names:
			raise ProviderError("bad_response", False, f"Zoho returned no fields for {module}.")
		frappe.cache.set_value(key, names, expires_in_sec=FIELDS_TTL_SECONDS)
		return names

	def require_fields(self, module: str, wanted: list[str]) -> None:
		"""Fail loudly, naming the first field Zoho does not have for ``module``."""
		known = self.field_names(module)
		for name in wanted:
			if name not in known:
				known = self.field_names(module, refresh=True)  # the account may have changed since the cache
				if name not in known:
					raise ProviderError("missing_field", False, f"Zoho {module} has no field '{name}'. Check the field mapping.")

	# records ------------------------------------------------------------------
	def find_contact(self, email: str) -> str:
		"""The id of the Contact with this email, or ''. Zoho answers 204 when there is none."""
		return str(self.find_contact_row(email).get("id") or "")

	def find_contact_row(self, email: str) -> dict:
		"""The Contact row with this email (``{}`` when none). Zoho answers 204 when there is none."""
		response = zoho_oauth.call(self.conn, "GET", "/Contacts/search", params={"email": email})
		if response.status_code == 204:
			return {}
		rows = (response.json() or {}).get("data") or []
		return rows[0] if rows and isinstance(rows[0], dict) and rows[0].get("id") else {}

	def find_account(self, name: str) -> str:
		"""The id of the Account named exactly ``name`` (case-insensitive), or ''. 204 means none."""
		escaped = name.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)").replace(",", "\\,")
		response = zoho_oauth.call(self.conn, "GET", "/Accounts/search", params={"criteria": f"(Account_Name:equals:{escaped})"})
		if response.status_code == 204:
			return ""
		for row in (response.json() or {}).get("data") or []:
			if isinstance(row, dict) and row.get("id") and str(row.get("Account_Name") or "").strip().lower() == name.lower():
				return str(row["id"])
		return ""

	def upsert(self, module: str, records: list, duplicate_fields: list, trigger: list | None = None) -> list:
		body = {"data": records, "duplicate_check_fields": duplicate_fields, "trigger": trigger or []}
		return _results(zoho_oauth.call(self.conn, "POST", f"/{module}/upsert", json_body=body))

	def insert(self, module: str, records: list, trigger: list | None = None) -> list:
		return _results(zoho_oauth.call(self.conn, "POST", f"/{module}", json_body={"data": records, "trigger": trigger or []}))

	def update(self, module: str, record_id: str, record: dict, trigger: list | None = None) -> list:
		return _results(
			zoho_oauth.call(self.conn, "PUT", f"/{module}/{record_id}", json_body={"data": [record], "trigger": trigger or []})
		)


# --------------------------------------------------------------------------- booking to records


def _person_record(booking, settings: dict, module: str, account_id: str = "") -> dict:
	first, last = split_name(booking.invitee_name)
	answers = get_json_field(booking.get("answers"))
	record = {PERSON_FIELDS["last"]: last, PERSON_FIELDS["email"]: (booking.invitee_email or "").strip().lower()}
	if first:
		record[PERSON_FIELDS["first"]] = first
	phone = _answer(answers, "phone", "phone_number", "mobile")
	if phone:
		record[PERSON_FIELDS["phone"]] = phone
	company = _answer(answers, "company", "company_name", "organisation", "organization")
	if company and module == "Leads":
		record[PERSON_FIELDS["company"]] = company
	if module == "Leads":
		record[PERSON_FIELDS["source"]] = settings["lead_source"]
	if module == "Contacts" and account_id:
		record["Account_Name"] = {"id": account_id}
	return record


def account_name_for(booking) -> str:
	"""The Account name: the company answer, else the email domain unless it is free-mail, else ''."""
	company = _answer(get_json_field(booking.get("answers")), "company", "company_name", "organisation", "organization")
	if company:
		return company
	email = (booking.invitee_email or "").strip().lower()
	domain = email.rsplit("@", 1)[-1] if "@" in email else ""
	if not domain or domain in FREE_MAIL_DOMAINS:
		return ""
	return domain[:120]


def _event_description(booking, title: str, extra: str = "") -> str:
	lines = [f"Booked with Benchpress Scheduler: {title}", f"Invitee: {booking.invitee_name} ({booking.invitee_email})"]
	if booking.get("invitee_timezone"):
		lines.append(f"Invitee time zone: {booking.invitee_timezone}")
	if booking.get("join_url"):
		lines.append(f"Join: {booking.join_url}")
	for key, value in get_json_field(booking.get("answers")).items():
		if isinstance(value, (str, int, float)) and str(value).strip():
			lines.append(f"{str(key)[:40]}: {str(value)[:300]}")
	if extra:
		lines.append(extra)
	return redact_text("\n".join(lines))[:3000]


def _event_title(booking) -> str:
	return frappe.db.get_value("Scheduler Event Type", booking.event_type, "title") or "Meeting"


def _event_record(booking, who: dict, description: str) -> dict:
	record = {
		EVENT_FIELDS["title"]: f"{_event_title(booking)} with {booking.invitee_name}"[:250],
		EVENT_FIELDS["start"]: _dt(booking.start_utc),
		EVENT_FIELDS["end"]: _dt(booking.end_utc),
		EVENT_FIELDS["description"]: description,
	}
	venue = (booking.get("join_url") or booking.get("location_text") or "")[:250]
	if venue:
		record[EVENT_FIELDS["venue"]] = venue
	if who.get("contact"):
		record[EVENT_FIELDS["who"]] = {"id": who["contact"]}
		if who.get("account"):
			record[EVENT_FIELDS["what"]] = {"id": who["account"]}
			record[SE_MODULE] = "Accounts"
	elif who.get("lead"):
		record[EVENT_FIELDS["participants"]] = [{"type": "lead", "participant": who["lead"]}]
	return record


def _store(booking, key: str, value: str) -> None:
	frappe.db.commit()  # nosemgrep  (a fresh snapshot: the provider call took time, the booking row may have moved on)
	engine.set_external(booking, key, value)
	frappe.db.commit()  # nosemgrep  (keep the id even if a later step fails and the runner rolls back)
	booking.external = json.dumps({**get_json_field(booking.get("external")), key: value})


def _ensure_account(zoho: ZohoCrm, booking, ext: dict) -> str:
	"""The Account id for this booking in mode "Contact and Account", or '' (free-mail, no company). Finds by
	exact name, creates only when none exists, and stores the id on the booking."""
	if ext.get("zoho_account_id"):
		return ext["zoho_account_id"]
	name = account_name_for(booking)
	if not name:
		return ""
	account_id = zoho.find_account(name)
	if not account_id:
		record = {"Account_Name": name}
		zoho.require_fields("Accounts", list(record))
		account_id = _record_id(zoho.insert("Accounts", [record], [])[0])
	_store(booking, "zoho_account_id", account_id)
	return account_id


def _ensure_person(zoho: ZohoCrm, booking, settings: dict) -> dict:
	"""``{"contact": id[, "account": id]}`` or ``{"lead": id}``; creates nothing when the booking already has one."""
	ext = get_json_field(booking.get("external"))
	with_account = settings["record_type"] == "Contact and Account"
	if ext.get("zoho_contact_id"):
		who = {"contact": ext["zoho_contact_id"]}
		if ext.get("zoho_account_id"):
			who["account"] = ext["zoho_account_id"]
		return who
	if ext.get("zoho_lead_id"):
		return {"lead": ext["zoho_lead_id"]}
	email = (booking.invitee_email or "").strip().lower()
	account_id = _ensure_account(zoho, booking, ext) if with_account else ""
	row = zoho.find_contact_row(email)
	if row:
		contact = str(row["id"])
		if account_id and not row.get("Account_Name"):
			zoho.require_fields("Contacts", ["Account_Name"])
			zoho.update("Contacts", contact, {"Account_Name": {"id": account_id}}, _trigger(settings))
		_store(booking, "zoho_contact_id", contact)
		return {"contact": contact, **({"account": account_id} if account_id else {})}
	module = "Leads" if settings["record_type"] == "Lead" else "Contacts"
	record = _person_record(booking, settings, module, account_id)
	zoho.require_fields(module, list(record))
	row = zoho.upsert(module, [record], ["Email"], _trigger(settings))[0]
	record_id = _record_id(row)
	if module == "Contacts":
		_store(booking, "zoho_contact_id", record_id)
		return {"contact": record_id, **({"account": account_id} if account_id else {})}
	_store(booking, "zoho_lead_id", record_id)
	return {"lead": record_id}


# --------------------------------------------------------------------------- the job


def run_job(job) -> dict:
	"""Handler for ``crm`` jobs. See the module doc."""
	conn = state.workspace_zoho_connection()
	if not conn:
		return {"status": "Skipped", "reason": "Zoho is not connected."}
	if conn.get("status") != "Active":
		raise ProviderError("needs_reauth", False, "Zoho needs to be connected again.")
	if not job.booking or not frappe.db.exists("Scheduler Booking", job.booking):
		return {"status": "Skipped", "reason": "The booking no longer exists."}
	# R-04: one CRM job per booking at a time. The booking and its stored ids are read after the lock, from a fresh
	# snapshot, so a second job sees the Event the first one made instead of inserting another.
	with locks.booking_lock(job.booking, "crm"):
		return _run_locked(job, conn)


def _run_locked(job, conn) -> dict:
	booking = frappe.get_doc("Scheduler Booking", job.booking)
	settings = _settings()
	zoho = ZohoCrm(conn["name"])
	ext = get_json_field(booking.get("external"))
	action = job.action

	if action == "cancelled":
		return _cancel(zoho, booking, settings, ext)
	if action in ("created", "rescheduled") and booking.status != "Confirmed":
		# R-03: a late or retried job of a booking that was cancelled (or is still a request) sends nothing
		return {"status": "Skipped", "reason": "The booking is not confirmed."}
	if action == "rescheduled" and ext.get("zoho_event_id"):
		return _update(zoho, booking, settings, ext)
	if action in ("created", "rescheduled"):
		return _create(zoho, booking, settings, ext)
	return {"status": "Skipped", "reason": f"Nothing to send to Zoho for '{action}'."}


def _create(zoho: ZohoCrm, booking, settings: dict, ext: dict) -> dict:
	if ext.get("zoho_event_id"):
		return {"status": "Skipped", "reason": "Already in Zoho.", "response_code": 200}
	who = _ensure_person(zoho, booking, settings)
	record = _event_record(booking, who, _event_description(booking, _event_title(booking)))
	zoho.require_fields("Events", [k for k in record if k != SE_MODULE])
	row = zoho.insert("Events", [record], _trigger(settings))[0]
	event_id = _record_id(row)
	_store(booking, "zoho_event_id", event_id)
	label = "Contact" if who.get("contact") else "Lead"
	if who.get("account"):
		label = f"Account {who['account']}, Contact"
	return {"status": "Sent", "response_code": 201, "response_excerpt": f"{label} {who.get('contact') or who.get('lead')}, Event {event_id}"}


def _update(zoho: ZohoCrm, booking, settings: dict, ext: dict) -> dict:
	who = {"contact": ext.get("zoho_contact_id")} if ext.get("zoho_contact_id") else {"lead": ext.get("zoho_lead_id")}
	record = _event_record(booking, who, _event_description(booking, _event_title(booking), "Rescheduled."))
	# The links were made on create; an update sends only what moved.
	for key in ("who", "participants", "what"):
		record.pop(EVENT_FIELDS[key], None)
	record.pop(SE_MODULE, None)
	zoho.require_fields("Events", list(record))
	zoho.update("Events", ext["zoho_event_id"], record, _trigger(settings))
	return {"status": "Sent", "response_code": 200, "response_excerpt": f"Event {ext['zoho_event_id']} updated"}


def _cancel(zoho: ZohoCrm, booking, settings: dict, ext: dict) -> dict:
	event_id = ext.get("zoho_event_id")
	if not event_id:
		return {"status": "Skipped", "reason": "Nothing was sent to Zoho for this booking."}
	if settings["cancel_action"] != "Mark cancelled":
		return {"status": "Skipped", "reason": "The CRM setting says to do nothing on cancel."}
	title = f"{CANCELLED_PREFIX}{_event_title(booking)} with {booking.invitee_name}"[:250]
	reason = (booking.get("cancel_reason") or "").strip()
	record = {
		EVENT_FIELDS["title"]: title,
		EVENT_FIELDS["description"]: _event_description(booking, _event_title(booking), "Cancelled." + (f" {reason[:300]}" if reason else "")),
	}
	zoho.require_fields("Events", list(record))
	zoho.update("Events", event_id, record, _trigger(settings))
	return {"status": "Sent", "response_code": 200, "response_excerpt": f"Event {event_id} marked cancelled"}
