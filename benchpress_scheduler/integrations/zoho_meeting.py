"""Zoho Meeting adapter (plan R-ZHO-09, ticket T-24).

For a booking whose location is "Zoho Meeting" the organiser's own Zoho account creates a meeting and the
``joinLink`` of the answer becomes the booking's video link (``engine.set_join_url``, shown in the mail and
the .ics). Requests go through ``zoho_oauth.call(..., base="meeting")`` to ``meeting.zoho.<tld>/api/v2``.

NOT confirmed live (no Zoho account in this build, plan L1): the session body, the ``user.json`` answer that
gives the organisation id (``zsoid``) and user id (``zuid``), the delete path, and every address outside
``.com``. The tests pin the documented shapes with fixtures (``meeting_*.json``).

When the meeting cannot be created the booking stays Confirmed (nothing here touches ``status``):

* the event type's ``fallback_location`` is ``Jitsi``: the booking gets a Jitsi room instead;
* otherwise ``conference_state`` becomes ``Failed``, the confirmation mail goes without a link, and a later
  retry that succeeds adds the link with an updated invitation (sequence + 1).
"""

from __future__ import annotations

import re
from datetime import datetime

import frappe

from benchpress_scheduler.engine import booking as engine
from benchpress_scheduler.engine.validation import get_json_field
from benchpress_scheduler.integrations import jitsi, zoho_dc, zoho_oauth
from benchpress_scheduler.integrations.base import ProviderError
from benchpress_scheduler.integrations.zoho_calendar import _clean, _connection_doc, _json

CONNECTION = "Scheduler Connection"
BOOKING = "Scheduler Booking"
MEETING_VERIFIED = "zoho_meeting_verified_dcs"
KEY_EXTERNAL = "zoho_meeting_key"
_ID_RE = re.compile(r"^[A-Za-z0-9_.-]{1,100}$")
USER_TTL_SECONDS = 3600


def _first(*values):
	for v in values:
		if v not in (None, ""):
			return v
	return ""


def user_info(conn_name: str) -> dict:
	"""``{zsoid, zuid, label}`` of the connected Zoho Meeting user (cached an hour)."""
	key = f"sched_zoho_meeting_user:{conn_name}"
	if cached := frappe.cache.get_value(key):
		return cached
	body = _json(zoho_oauth.call(conn_name, "GET", "/user.json", base="meeting"))
	details = body.get("userDetails") if isinstance(body.get("userDetails"), dict) else body
	zsoid = str(_first(details.get("zsoid"), details.get("orgId")))
	zuid = str(_first(details.get("zuid"), details.get("userId")))
	if not _ID_RE.match(zsoid):
		raise ProviderError("bad_response", False, "Zoho Meeting did not return the organisation id.")
	label = str(_first(details.get("primaryEmailAddress"), details.get("email"), details.get("displayName")))[:140]
	info = {"zsoid": zsoid, "zuid": zuid if _ID_RE.match(zuid) else "", "label": label}
	frappe.cache.set_value(key, info, expires_in_sec=USER_TTL_SECONDS)
	return info


def live_check(conn_name: str) -> str | None:
	"""The live test for Meeting: read the Zoho Meeting user. On success records the data centre in
	``zoho_meeting_verified_dcs`` (this is what switches "Zoho Meeting" on in the event type editor) and returns the
	account label."""
	frappe.cache.delete_value(f"sched_zoho_meeting_user:{conn_name}")
	info = user_info(conn_name)
	dc = frappe.db.get_value(CONNECTION, conn_name, "dc") or zoho_dc.DEFAULT_DC
	zoho_oauth.record_verified_dc(MEETING_VERIFIED, dc)
	frappe.db.commit()  # nosemgrep
	return info["label"] or None


def start_text(value: datetime) -> str:
	"""Zoho Meeting's ``startTime`` text (``Dec 04, 2026 09:30 AM``), in the zone we send (UTC)."""
	return value.strftime("%b %d, %Y %I:%M %p")


class ZohoMeeting:
	"""MeetingAdapter over Zoho Meeting. ``conn`` is a Scheduler Connection document."""

	def create_meeting(self, conn, booking) -> dict:
		"""Create the meeting. Returns ``{url, meeting_id}``."""
		info = user_info(conn.name)
		title = frappe.db.get_value("Scheduler Event Type", booking.event_type, "title") or "Meeting"
		duration = max(1, int((booking.end_utc - booking.start_utc).total_seconds() // 60))
		session = {
			"topic": _clean(f"{title} with {booking.invitee_name}", 100),
			"agenda": _clean(f"Booked through Benchpress Scheduler by {booking.invitee_name}.", 500),
			"startTime": start_text(booking.start_utc),
			"timezone": "UTC",
			"duration": duration * 60 * 1000,
		}
		if info["zuid"]:
			session["presenter"] = info["zuid"]
		body = _json(zoho_oauth.call(conn.name, "POST", f"/{info['zsoid']}/sessions.json", base="meeting", json_body={"session": session}))
		made = body.get("session") if isinstance(body.get("session"), dict) else {}
		url = str(made.get("joinLink") or "").strip()
		key = str(made.get("meetingKey") or "").strip()
		if not re.match(r"^https://\S{4,480}$", url):
			raise ProviderError("meeting_failed", False, "Zoho Meeting did not return a join link.")
		return {"url": url, "meeting_id": key if _ID_RE.match(key) else ""}

	def delete_meeting(self, conn, meeting_id: str) -> None:
		if not _ID_RE.match(meeting_id or ""):
			return
		info = user_info(conn.name)
		try:
			zoho_oauth.call(conn.name, "DELETE", f"/{info['zsoid']}/sessions/{meeting_id}.json", base="meeting")
		except ProviderError as e:
			if e.code != "not_found":
				raise  # already gone counts as done


# --------------------------------------------------------------------------- job


def _active_mates(booking) -> list:
	return [m for m in engine.session_siblings(booking.session_key, exclude=booking.name)]


def _session_meeting(booking) -> tuple:
	"""(booking name, meeting id) kept on another seat of this group session, or (None, "")."""
	if booking.get("kind") != "Group" or not booking.get("session_key"):
		return None, ""
	for m in frappe.get_all(BOOKING, filters={"session_key": booking.session_key, "name": ["!=", booking.name]}, fields=["name", "external"]):
		key = get_json_field(m.get("external")).get(KEY_EXTERNAL, "")
		if key:
			return m.name, key
	return None, ""


def _wake_mails(booking_name: str) -> None:
	from benchpress_scheduler.integrations.google import _wake_mails as wake

	wake(booking_name)


def _publish_link(booking, url: str) -> None:
	"""Set the link. A confirmation mail that already went without it is followed by one updated invitation
	(sequence + 1); one still waiting is woken instead."""
	from benchpress_scheduler.jobs import outbox

	sent = frappe.db.exists(
		"Scheduler Job",
		{
			"booking": booking.name,
			"kind": "mail",
			"status": ["in", ["Sent", "Sending"]],  # Sending: already handed to the mail server (R-05)
			"idempotency_key": ["like", f"%:{int(booking.sequence or 0)}:created:mail:invitee"],
		},
	)
	engine.set_join_url(booking, url, "Ready")
	if not sent:
		_wake_mails(booking.name)
		return
	sequence = int(booking.sequence or 0) + 1
	frappe.db.set_value(BOOKING, booking.name, "sequence", sequence, update_modified=False)
	fresh = frappe.get_doc(BOOKING, booking.name)
	key = f"{fresh.booking_uid}:{sequence}:created:mail:invitee:link"
	names = [n for n in [outbox._insert(key, "mail", "Email", "created", fresh, payload={"recipient": "invitee", "link_update": True})] if n]
	outbox._after_commit(names)


def _settle_failure(booking) -> str:
	"""Meeting could not be made: Jitsi if the event type allows it, else ``Failed``. Commits. Returns what was done."""
	fallback = frappe.db.get_value("Scheduler Event Type", booking.event_type, "fallback_location")
	if fallback == "Jitsi":
		_publish_link(booking, jitsi.new_room_url())
		result = "jitsi"
	else:
		engine.set_join_url(booking, "", "Failed")
		_wake_mails(booking.name)
		result = "failed"
	frappe.db.commit()  # nosemgrep  (the runner rolls back on an error; the settled state must stay)
	return result


def run_job(job) -> dict:
	"""Handler for ``meeting`` jobs with provider Zoho."""
	if not job.booking or not frappe.db.exists(BOOKING, job.booking):
		return {"status": "Skipped", "reason": "The booking no longer exists."}
	booking = frappe.get_doc(BOOKING, job.booking)
	conn = _connection_doc(job.host)
	if conn is None:
		return {"status": "Skipped", "reason": "The host has no Zoho account connected."}
	if conn.status != "Active":
		raise ProviderError("needs_reauth", False, "Zoho needs to be connected again.")
	adapter = ZohoMeeting()
	key = get_json_field(booking.get("external")).get(KEY_EXTERNAL, "")
	if job.action == "cancelled":
		holder = None
		if not key:  # a group session's one meeting may be stored on another (cancelled) seat
			holder, key = _session_meeting(booking)
		if not key:
			return {"status": "Skipped", "reason": "No Zoho meeting was made for this booking."}
		if booking.get("kind") == "Group" and booking.get("session_key") and _active_mates(booking):
			return {"status": "Skipped", "reason": "The group session still has seats."}
		adapter.delete_meeting(conn, key)
		engine.set_external(holder or booking, KEY_EXTERNAL, "")
		return {"status": "Sent", "response_code": 200, "response_excerpt": "Meeting deleted"}
	if booking.status != "Confirmed":
		return {"status": "Skipped", "reason": "The booking is not confirmed."}
	if key or (booking.conference_state == "Ready" and booking.join_url):
		return {"status": "Skipped", "reason": "The booking already has a video link."}
	was_failed = booking.conference_state == "Failed"
	try:
		made = adapter.create_meeting(conn, booking)
	except ProviderError as e:
		if not was_failed:
			_settle_failure(booking)
		raise
	if made["meeting_id"]:
		engine.set_external(booking, KEY_EXTERNAL, made["meeting_id"])
	if was_failed:
		_publish_link(frappe.get_doc(BOOKING, booking.name), made["url"])  # the mail went without it: send an update
	else:
		engine.set_join_url(booking, made["url"], "Ready")
		_wake_mails(booking.name)
	frappe.db.commit()  # nosemgrep
	return {"status": "Sent", "response_code": 200, "response_excerpt": "Meeting link ready"}
