"""Zoho Calendar adapter (plan R-ZHO-03, ticket T-24).

A host connects their own Zoho account (scopes ``ZohoCalendar.event.ALL``, ``ZohoCalendar.freebusy.ALL``,
``ZohoMeeting.meeting.ALL``). This module makes, moves and deletes the event of a booking in the host's
destination calendar and reads free/busy for the slot engine. Every request goes through
``zoho_oauth.call(..., base="calendar")``, which refreshes the token, retries a 401 once and marks
``Needs reauth``; the data centre comes from the connection (``calendar.zoho.<tld>``).

What is confirmed and what is not (docs/INTEGRATIONS.md "needs live check"):

* NOT confirmed live (no Zoho account in this build, plan L1): the exact field names of the event
  ``eventdata`` JSON, the ``conference`` value ``zmeeting`` and the shape of its answer, the free/busy
  parameters and answer, and every address outside ``.com``. The tests pin the documented shapes with
  fixtures; a live account may need a small change here.
* The event has no ``attendees``: Zoho would send its own invitation next to ours. The invitee gets the
  Benchpress mail with the .ics; the invitee's name and email are in the event description.
* ``calendar_event_id`` on the booking host row holds ``<calendar uid>:<event uid>``.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from urllib.parse import quote

import frappe

from benchpress_scheduler.engine import booking as engine
from benchpress_scheduler.engine.validation import get_json_field
from benchpress_scheduler.integrations import locks, state, zoho_dc, zoho_oauth
from benchpress_scheduler.integrations.base import ProviderError

CONNECTION = "Scheduler Connection"
BOOKING = "Scheduler Booking"
CALENDAR_VERIFIED = "zoho_calendar_verified_dcs"
_UID_RE = re.compile(r"^[A-Za-z0-9_.@-]{1,200}$")
_STAMP = "%Y%m%dT%H%M%SZ"
_GONE_WORDS = ("not found", "no such", "does not exist", "invalid event")


def to_stamp(value: datetime) -> str:
	"""Zoho's compact UTC stamp ``20261204T093000Z`` from a naive UTC datetime."""
	return value.strftime(_STAMP)


def from_stamp(text) -> datetime:
	"""A naive UTC datetime from ``20261204T093000Z``, an ISO string with an offset, or ``20261204T093000+0000``."""
	raw = str(text or "").strip()
	for fmt in (_STAMP, "%Y%m%dT%H%M%S%z", "%Y%m%dT%H%M%S"):
		try:
			parsed = datetime.strptime(raw, fmt)
			break
		except ValueError:
			parsed = None
	if parsed is None:
		parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
	if parsed.tzinfo is not None:
		parsed = parsed.astimezone(timezone.utc).replace(tzinfo=None)
	return parsed


def _json(response) -> dict:
	try:
		body = response.json()
	except ValueError:
		return {}
	return body if isinstance(body, dict) else {}


def _q(value: str) -> str:
	return quote(value, safe="")


def pack_ref(calendar_uid: str, event_uid: str) -> str:
	return f"{calendar_uid}:{event_uid}"


def unpack_ref(ref: str) -> tuple[str, str]:
	calendar_uid, _, event_uid = (ref or "").partition(":")
	if not _UID_RE.match(calendar_uid) or not _UID_RE.match(event_uid):
		raise ProviderError("bad_reference", False, "The saved Zoho event reference is not valid.")
	return calendar_uid, event_uid


def _gone(error: ProviderError) -> bool:
	if error.code == "not_found":
		return True
	return error.code == "record_failed" and any(w in error.message.lower() for w in _GONE_WORDS)


# --------------------------------------------------------------------------- calendars


def list_calendars(conn_name: str) -> list[dict]:
	"""``[{uid, name, default}]`` of the host's calendars."""
	body = _json(zoho_oauth.call(conn_name, "GET", "/calendars", base="calendar"))
	out = []
	for item in body.get("calendars") or []:
		if isinstance(item, dict) and _UID_RE.match(str(item.get("uid") or "")):
			out.append({"uid": str(item["uid"]), "name": str(item.get("name") or item["uid"])[:140], "default": bool(item.get("isdefault"))})
	return out


def live_check(conn_name: str) -> None:
	"""The live test for Calendar: list the calendars. On success this records the data centre in
	``zoho_calendar_verified_dcs`` (the only way the Zoho card stops saying "not verified") and fills the
	calendar rows of a new connection (default calendar: blocks time and receives bookings)."""
	calendars = list_calendars(conn_name)
	if not calendars:
		raise ProviderError("no_calendar", False, "Zoho Calendar returned no calendar for this account.")
	dc = frappe.db.get_value(CONNECTION, conn_name, "dc") or zoho_dc.DEFAULT_DC
	doc = frappe.get_doc(CONNECTION, conn_name)
	if not doc.get("calendars"):
		default = next((c for c in calendars if c["default"]), calendars[0])
		for c in calendars:
			doc.append(
				"calendars",
				{"calendar_id": c["uid"], "calendar_name": c["name"], "check_conflicts": 1 if c is default else 0, "is_destination": 1 if c is default else 0},
			)
		doc.flags.ignore_permissions = True  # plan 8.2: no role has DocType rights on Scheduler Connection
		doc.save()
	zoho_oauth.record_verified_dc(CALENDAR_VERIFIED, dc)
	frappe.db.commit()  # nosemgrep


def _destination(conn) -> str:
	for row in conn.get("calendars") or []:
		if row.is_destination and row.calendar_id:
			return row.calendar_id
	for c in list_calendars(conn.name):
		if c["default"]:
			return c["uid"]
	raise ProviderError("no_calendar", False, "No Zoho calendar is chosen to receive bookings.")


# --------------------------------------------------------------------------- adapter


def _clean(value, limit: int) -> str:
	return " ".join(str(value or "").split())[:limit]


def _title(booking) -> str:
	title = frappe.db.get_value("Scheduler Event Type", booking.event_type, "title") or "Meeting"
	return _clean(f"{title} with {booking.invitee_name}", 250)


def _description(booking) -> str:
	lines = [f"Booked through Benchpress Scheduler by {_clean(booking.invitee_name, 100)} ({_clean(booking.invitee_email, 200)})."]
	if booking.get("join_url"):
		lines.append(f"Join: {booking.join_url}")
	for key, value in list(get_json_field(booking.get("answers")).items())[:20]:
		lines.append(f"{_clean(key, 60)}: {_clean(value, 300)}")
	return "\n".join(lines)[:4000]


def event_data(booking, *, conference: str = "") -> dict:
	data = {
		"dateandtime": {"timezone": "UTC", "start": to_stamp(booking.start_utc), "end": to_stamp(booking.end_utc)},
		"title": _title(booking),
		"description": _description(booking),
		"isprivate": True,
	}
	place = (booking.get("join_url") or booking.get("location_text") or "").strip()
	if place:
		data["location"] = _clean(place, 500)
	if conference:
		data["conference"] = conference
	return data


def link_from(event: dict) -> str:
	"""The video link in a created event (when ``conference=zmeeting`` was asked), or ''."""
	conf = event.get("conference")
	candidates = []
	if isinstance(conf, dict):
		candidates = [conf.get(k) for k in ("joinLink", "join_url", "url", "link", "meetingurl")]
	elif isinstance(conf, str):
		candidates = [conf]
	candidates.append(event.get("conference_url"))
	for c in candidates:
		if isinstance(c, str) and re.match(r"^https://\S{4,490}$", c.strip()):
			return c.strip()
	return ""


class ZohoCalendar:
	"""CalendarAdapter over Zoho Calendar. ``conn`` is a Scheduler Connection document."""

	def freebusy(self, conn, start: datetime, end: datetime) -> list:
		"""Busy blocks (naive UTC) of the account in ``[start, end)``. NEEDS A LIVE CHECK: the parameters and the
		answer shape follow Zoho's free/busy documentation and are not confirmed against a real account."""
		if not (conn.get("calendars") and any(r.check_conflicts for r in conn.calendars)):
			return []
		email = (conn.get("account_label") or "").strip()
		if "@" not in email:
			raise ProviderError("freebusy_error", False, "Zoho free/busy needs the account email. Test the connection first.")
		params = {"uemail": email, "sdate": to_stamp(start), "edate": to_stamp(end), "ftype": "eventbased", "timezone": "UTC"}
		body = _json(zoho_oauth.call(conn.name, "GET", "/calendars/freebusy", base="calendar", params=params))
		rows = body.get("freebusy")
		if rows is None:
			rows = body.get("data") or []
		blocks = []
		for item in rows if isinstance(rows, list) else []:
			if not isinstance(item, dict):
				continue
			if str(item.get("fbtype") or item.get("type") or "busy").lower() not in ("busy", "busy-tentative", "busytentative"):
				continue
			try:
				blocks.append((from_stamp(item.get("startTime") or item.get("start")), from_stamp(item.get("endTime") or item.get("end"))))
			except (ValueError, TypeError):
				continue
		return sorted(blocks)

	def create_event(self, conn, booking, host: str = "", *, conference: str = "") -> dict:
		"""Insert the event in the destination calendar. ``conference="zmeeting"`` asks Zoho to add a Zoho Meeting
		link. Returns ``{event_id (the stored reference), link}``."""
		calendar_uid = _destination(conn)
		params = {"eventdata": json.dumps(event_data(booking, conference=conference), separators=(",", ":"))}
		body = _json(zoho_oauth.call(conn.name, "POST", f"/calendars/{_q(calendar_uid)}/events", base="calendar", params=params))
		events = body.get("events") or []
		event = events[0] if events and isinstance(events[0], dict) else {}
		event_uid = str(event.get("uid") or "")
		if not _UID_RE.match(event_uid):
			raise ProviderError("bad_response", False, "Zoho Calendar did not return the new event's id.")
		return {"event_id": pack_ref(calendar_uid, event_uid), "link": link_from(event)}

	def _etag(self, conn_name: str, calendar_uid: str, event_uid: str) -> str:
		body = _json(zoho_oauth.call(conn_name, "GET", f"/calendars/{_q(calendar_uid)}/events/{_q(event_uid)}", base="calendar"))
		events = body.get("events") or []
		return str(events[0].get("etag") or "") if events and isinstance(events[0], dict) else ""

	def update_event(self, conn, external_id: str, booking, host: str = "") -> None:
		calendar_uid, event_uid = unpack_ref(external_id)
		data = event_data(booking)
		data["etag"] = self._etag(conn.name, calendar_uid, event_uid)
		zoho_oauth.call(
			conn.name, "PUT", f"/calendars/{_q(calendar_uid)}/events/{_q(event_uid)}", base="calendar",
			params={"eventdata": json.dumps(data, separators=(",", ":"))},
		)

	def cancel_event(self, conn, external_id: str) -> None:
		calendar_uid, event_uid = unpack_ref(external_id)
		try:
			etag = self._etag(conn.name, calendar_uid, event_uid)
			zoho_oauth.call(
				conn.name, "DELETE", f"/calendars/{_q(calendar_uid)}/events/{_q(event_uid)}", base="calendar",
				headers={"etag": etag} if etag else None,
			)
		except ProviderError as e:
			if not _gone(e):
				raise  # already deleted in Zoho counts as done; anything else is reported


# --------------------------------------------------------------------------- job


def _connection_doc(host: str):
	user = state.host_user(host)
	conn = state.get_connection("Zoho", "Host", user) if user else None
	if not conn or not conn["has_refresh_token"]:
		return None
	return frappe.get_doc(CONNECTION, conn["name"])


def run_job(job) -> dict:
	"""Handler for ``calendar`` jobs of a host whose calendar is Zoho. One job per booking and host at a time (R-04):
	the lock comes first, then the booking and its stored event id are read from a fresh snapshot."""
	if not job.booking or not frappe.db.exists(BOOKING, job.booking):
		return {"status": "Skipped", "reason": "The booking no longer exists."}
	with locks.booking_lock(job.booking, f"calendar:{job.host}"):
		return _run_locked(job)


def _run_locked(job) -> dict:
	if not frappe.db.exists(BOOKING, job.booking):
		return {"status": "Skipped", "reason": "The booking no longer exists."}
	booking = frappe.get_doc(BOOKING, job.booking)
	conn = _connection_doc(job.host)
	if conn is None:
		return {"status": "Skipped", "reason": "The host has no Zoho account connected."}
	if conn.status != "Active":
		raise ProviderError("needs_reauth", False, "Zoho needs to be connected again.")
	row = next((r for r in booking.get("hosts") or [] if r.host == job.host), None)
	if row is None:
		gone = engine.dropped_event_id(booking, job.host, "Zoho") if job.action == "cancelled" else ""
		if not gone:
			return {"status": "Skipped", "reason": "The host is not on this booking."}
		ZohoCalendar().cancel_event(conn, gone)  # the booking moved to another host
		return {"status": "Sent", "response_code": 200, "response_excerpt": "Event deleted"}
	event_id = row.calendar_event_id if row.calendar_provider == "Zoho" else ""
	adapter = ZohoCalendar()
	action = job.action
	if action == "cancelled":
		if not event_id:
			return {"status": "Skipped", "reason": "Nothing was sent to Zoho Calendar for this booking."}
		adapter.cancel_event(conn, event_id)
		return {"status": "Sent", "response_code": 200, "response_excerpt": "Event deleted"}
	if booking.status != "Confirmed":
		return {"status": "Skipped", "reason": "The booking is not confirmed."}
	if action == "rescheduled" and event_id:
		adapter.update_event(conn, event_id, booking, job.host)
		return {"status": "Sent", "response_code": 200, "response_excerpt": "Event updated"}
	if action in ("created", "rescheduled"):
		if event_id:
			return {"status": "Skipped", "reason": "Already in Zoho Calendar.", "response_code": 200}
		# booking_lock holds every other job of this booking and host back; keep the id even if a later step fails.
		info = adapter.create_event(conn, booking, job.host)
		frappe.db.commit()  # nosemgrep  (a fresh snapshot for the write; the provider call took time)
		engine.set_calendar_event(booking, job.host, "Zoho", info["event_id"])
		frappe.db.commit()  # nosemgrep
		return {"status": "Sent", "response_code": 201, "response_excerpt": "Event created"}
	return {"status": "Skipped", "reason": f"Nothing to send to Zoho Calendar for '{action}'."}
