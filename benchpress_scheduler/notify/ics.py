"""iCalendar (RFC 5545 / RFC 5546) for booking mail and the browser download, written with vobject (a Frappe
dependency). Three flavours:

* ``METHOD:REQUEST``  the mailed invitation for an invitee: ORGANIZER and that invitee's ATTENDEE line.
  Same UID for the life of a booking, SEQUENCE rising on every change.
* ``METHOD:CANCEL``   the same UID, ``STATUS:CANCELLED``, a SEQUENCE higher than the invitation.
* ``METHOD:PUBLISH``  the browser download of the guest API (plan §3.2, V-03): no ORGANIZER, no ATTENDEE,
  no '@' anywhere (not even in the UID), so a guest cannot harvest host emails.

No flavour ever carries the manage link (reschedule and cancel). DTSTART and DTEND are UTC, so there is no
VTIMEZONE. Control characters (CR, LF included) are stripped from every value before vobject escapes it, so an
invitee name can never add a line.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime

import vobject
from vobject.icalendar import utc as vobject_utc

PRODID = "-//Benchpress//Benchpress Scheduler//EN"
UID_SUFFIX = "@benchpress-scheduler"
_CTRL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f\u2028\u2029]")
_NEWLINES = re.compile(r"\r\n|\r|\n")
_ADDR = re.compile(r"^[^\s<>\"',;:\\()\[\]]+@[^\s<>\"',;:\\()\[\]]+$")
METHODS = ("REQUEST", "CANCEL", "PUBLISH")
# vobject folds by characters, not octets (vobject 0.9.10 base.foldOneLine): it writes every line unfolded and
# fold() cuts it at 75 octets, as RFC 5545 §3.1 asks.
UNFOLDED = 1 << 20


def plain_text(value) -> str:
	"""A TEXT value before escaping: newlines kept as LF, every other control character dropped."""
	return _CTRL.sub("", _NEWLINES.sub("\n", str(value if value is not None else "")))


def parameter_text(value) -> str:
	"""A parameter value (CN): one line, no double quote (vobject refuses one), at most 100 characters."""
	text = _CTRL.sub("", _NEWLINES.sub(" ", str(value or ""))).replace('"', "'").replace("\\", "")
	return " ".join(text.split())[:100]


def clean_address(value) -> str:
	"""A bare mailbox or ''. Anything with a space, quote, comma or control character is refused."""
	addr = str(value or "").strip()
	return addr if len(addr) <= 254 and _ADDR.match(addr) else ""


def fold(line: str) -> str:
	"""Fold one content line at 75 octets (UTF-8), never inside a character; continuation lines start with
	one space. Returns the folded text without the final CRLF."""
	raw = line.encode("utf-8")
	if len(raw) <= 75:
		return line
	parts = []
	limit = 75
	while raw:
		cut = min(limit, len(raw))
		while cut < len(raw) and (raw[cut] & 0xC0) == 0x80:  # do not split a multi-byte character
			cut -= 1
		parts.append(raw[:cut].decode("utf-8"))
		raw = raw[cut:]
		limit = 74
	return "\r\n ".join(parts)


def as_utc(value) -> datetime:
	"""A naive UTC, aware or ISO text datetime as an aware UTC one vobject writes with a Z."""
	if isinstance(value, str):
		value = datetime.fromisoformat(value.replace("Z", "+00:00"))
	if value.tzinfo is None:
		value = value.replace(tzinfo=UTC)
	return value.astimezone(vobject_utc)


def safe_url(value) -> str:
	value = str(value or "").strip()
	return value if re.match(r"^https?://[^\s<>\"]+$", value) and len(value) <= 500 else ""


def add_person(event, name: str, address: str, display_name: str, **params) -> None:
	"""An ORGANIZER or ATTENDEE line, left out when the address is not a bare mailbox."""
	address = clean_address(address)
	if not address:
		return
	line = event.add(name)
	line.value = f"mailto:{address}"
	line.params["CN"] = [parameter_text(display_name) or address]
	for key, value in params.items():
		line.params[key] = [value]


def build(
	*,
	method: str,
	uid: str,
	sequence: int,
	start,
	end,
	summary: str,
	description: str = "",
	location: str = "",
	url: str = "",
	organizer_email: str = "",
	organizer_name: str = "",
	attendee_email: str = "",
	attendee_name: str = "",
	status: str | None = None,
	now=None,
) -> str:
	"""Return one VCALENDAR as text with CRLF line ends. ``start``, ``end`` and ``now`` are naive UTC
	datetimes (or aware ones, converted). PUBLISH ignores every address."""
	if method not in METHODS:
		raise ValueError("method")
	cancel = method == "CANCEL"
	uid = escape_uid(plain_text(uid)) or "unknown" + UID_SUFFIX
	if method == "PUBLISH":
		uid = uid.replace("@", "-")  # V-03: the guest file carries no '@' at all, whatever the UID was
	calendar = vobject.iCalendar()
	calendar.add("prodid").value = PRODID
	calendar.add("calscale").value = "GREGORIAN"
	calendar.add("method").value = method
	event = calendar.add("vevent")
	values = {
		"uid": uid,
		"dtstamp": as_utc(now or datetime.now(UTC)),
		"sequence": str(max(int(sequence or 0), 0)),
		"dtstart": as_utc(start),
		"dtend": as_utc(end),
		"summary": plain_text(summary),
		"description": plain_text(description),
		"location": plain_text(location),
		"url": safe_url(url),
	}
	for key, value in values.items():
		if value or key == "summary":
			event.add(key).value = value
	if method != "PUBLISH":
		add_person(event, "organizer", organizer_email, organizer_name)
		add_person(
			event, "attendee", attendee_email, attendee_name, CUTYPE="INDIVIDUAL", ROLE="REQ-PARTICIPANT",
			PARTSTAT="DECLINED" if cancel else "NEEDS-ACTION", RSVP="FALSE" if cancel else "TRUE",
		)
	event.add("status").value = "CANCELLED" if cancel else (status or "CONFIRMED")
	event.add("transp").value = "TRANSPARENT" if cancel else "OPAQUE"
	lines = calendar.serialize(lineLength=UNFOLDED).split("\r\n")
	return "".join(fold(line) + "\r\n" for line in lines if line)


def escape_uid(uid: str) -> str:
	"""UID is TEXT but we keep it readable: only separators that would end the line or value are removed."""
	return re.sub(r"[\s;,\\]", "", uid)


# --------------------------------------------------------------------------- from a booking


def _booking(booking):
	import frappe

	return frappe.get_doc("Scheduler Booking", booking) if isinstance(booking, str) else booking


def _parts(booking, hosts: list[dict] | None = None):
	"""Plain facts of a booking for the writer. Imports Frappe lazily so ``build`` stays pure. ``hosts`` is
	``notify.hosts.get_booking_hosts(booking)`` when the caller already has it."""
	import frappe

	from benchpress_scheduler.notify.hosts import get_booking_hosts, get_organizer

	doc = _booking(booking)
	event = frappe.db.get_value(
		"Scheduler Event Type", doc.event_type, ["title", "location_value"], as_dict=True
	) or {}
	hosts = get_booking_hosts(doc) if hosts is None else hosts
	organizer = get_organizer(hosts) or {}
	title = event.get("title") or "Meeting"
	names = [host["display_name"] for host in hosts if host["display_name"]]
	location = doc.location_text or ""
	if not location and doc.location_type in ("Phone", "In person"):
		location = event.get("location_value") or ""
	if not location and doc.join_url:
		location = doc.join_url
	description = ""
	if doc.join_url:
		description = "Join: " + doc.join_url
	return {
		"doc": doc,
		"uid": doc.ics_uid or ((doc.booking_uid or doc.name) + UID_SUFFIX),
		"summary": f"{title} with {', '.join(names)}" if names else title,
		"location": location,
		"description": description,
		"url": doc.join_url or "",
		"organizer_name": organizer.get("display_name") or "",
		"organizer_email": organizer.get("email") or "",
	}


def _drop_join_link(p: dict, doc) -> None:
	if doc.join_url and p["location"] == doc.join_url:
		p["location"] = ""
	p["description"] = p["url"] = ""


def for_invitee(booking, *, cancel: bool = False, now=None, hosts: list[dict] | None = None) -> str:
	"""The mailed invitation: METHOD:REQUEST (or CANCEL) with the organiser and this booking's invitee only.

	Every booking has exactly one invitee, so a group session gives each invitee an .ics with the organiser
	and themselves, never the other attendees. No manage link."""
	p = _parts(booking, hosts)
	doc = p["doc"]
	if doc.status != "Confirmed":  # R-02: the join link is not the invitee's until the host accepts
		_drop_join_link(p, doc)
	return build(
		method="CANCEL" if cancel else "REQUEST",
		uid=p["uid"],
		sequence=doc.sequence,
		start=doc.start_utc,
		end=doc.end_utc,
		summary=p["summary"],
		description=p["description"],
		location=p["location"],
		url=p["url"],
		organizer_email=p["organizer_email"],
		organizer_name=p["organizer_name"],
		attendee_email=doc.invitee_email,
		attendee_name=doc.invitee_name,
		status="CONFIRMED",
		now=now,
	)


def format_guest_text(value) -> str:
	"""A value of the guest file: one line, and no '@', so it never carries an address (V-03)."""
	return str(value or "").replace("@", "").replace("\r", " ").replace("\n", " ")


def for_browser(booking, view: dict) -> str:
	"""The text the guest API returns for the browser download (plan §3.2, PM-22, V-03): METHOD:PUBLISH, no
	ORGANIZER, no ATTENDEE, no '@' anywhere (so no email and no manage link). Only a Confirmed booking has one; any
	other status gives "". ``view`` is the booking's ``engine.public_view``. The UID is the booking's ``ics_uid``, whose
	'@' ``build`` turns into '-' (a UID only has to be globally unique), so the file still updates itself when it is added
	again after a reschedule. DTSTAMP is the booking's creation, so the same booking always gives the same text."""
	if booking.status != "Confirmed":
		return ""
	location = (view.get("location_text") or "").strip()
	join = (view.get("join_url") or "").strip()
	if join and "@" not in join:
		location = f"{location} {join}" if location else join
	return build(
		method="PUBLISH",
		uid=booking.ics_uid or booking.booking_uid,
		sequence=booking.sequence,
		start=booking.start_utc,
		end=booking.end_utc,
		summary=format_guest_text(view.get("event_title")),
		location=format_guest_text(location),
		now=booking.created_at_utc or booking.start_utc,
	)
