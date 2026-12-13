"""Booking history on Frappe's Version records (`track_changes` on Scheduler Booking).

Every engine change saves the booking, so Frappe writes a Version with the field diff. What a diff cannot say goes
into the Version's `updater_reference`, set through `set_entry` before the save: the action, the old and new start as
raw UTC (a diff keeps datetimes formatted for display, in the user's date format) and the reason.

The Version's owner is the actor: Guest is the invitee, Administrator the system, any other user a host or an admin.
The "created" entry is read from the booking itself (`created_at_utc`, `created_by`, `owner`), so an insert writes
no Version. A booking migrated from the old history table keeps its own "created" Version."""

import json
from contextlib import contextmanager
from datetime import datetime

import frappe
from frappe.utils import get_datetime, get_system_timezone, now_datetime

from benchpress_scheduler.engine import tz as _tz

BOOKING = "Scheduler Booking"
ACTOR_USERS = {"invitee": "Guest", "system": "Administrator"}
STAMP = "%Y-%m-%d %H:%M:%S"


def set_entry(doc, action: str, actor: str | None = None, *, from_start=None, to_start=None, note: str = "") -> None:
	"""Describe the next save of `doc` in its Version. `actor="invitee"` or `"system"` writes the Version as Guest or
	Administrator whoever is signed in (a host who opens an invitee's link, a host who answers an expired request);
	anything else leaves it to the signed-in user. Save with `ignore_version=False`: Frappe skips Versions while tests
	run unless told otherwise, and here the Version is the history, not only an audit trail."""
	doc.flags.updater_reference = get_reference(action, from_start=from_start, to_start=to_start, note=note)
	doc.flags.history_user = ACTOR_USERS.get(actor)


def get_reference(action: str, *, from_start=None, to_start=None, note: str = "") -> dict:
	# `label` is what the desk timeline prints after the field changes ("... from Confirmed to Cancelled (cancelled)")
	return {"label": f"({action})", "action": action, "from": get_stamp(from_start), "to": get_stamp(to_start), "note": note or ""}


def get_version_data(action: str, *, changed=(), from_start=None, to_start=None, note: str = "") -> str:
	"""Version `data` in the shape Frappe's own diff has, for an entry written without a document save."""
	data = {
		"changed": [list(change) for change in changed],
		"added": [],
		"removed": [],
		"row_changed": [],
		"updater_reference": get_reference(action, from_start=from_start, to_start=to_start, note=note),
	}
	if not changed:
		data["comment"] = action  # the desk timeline shows a Version with no field change by its comment
	return json.dumps(data, separators=(",", ":"))


def add_entry(
	booking_name: str,
	action: str,
	*,
	user: str = "Administrator",
	at: datetime | None = None,
	changed=(),
	from_start=None,
	note: str = "",
) -> None:
	"""One Version for a change written without a document save (the 5-minute task, demo data). `at` is naive UTC,
	now when not given."""
	version = frappe.new_doc("Version")
	version.ref_doctype = BOOKING
	version.docname = booking_name
	version.data = get_version_data(action, changed=changed, from_start=from_start, note=note)
	version.creation = version.modified = get_system_time(at) if at else now_datetime()
	version.owner = version.modified_by = user
	version.db_insert()


@contextmanager
def acting_as(user: str | None):
	"""Run the block as `user` (only `frappe.session.user`, so the session, its cookies and form data stay)."""
	previous = frappe.session.user
	if not user or user == previous:
		yield
		return
	frappe.session.user = user
	try:
		yield
	finally:
		frappe.session.user = previous


def get_entries(booking) -> list[frappe._dict]:
	"""The history of a booking document, oldest first: dicts of `action`, `actor` (a user: Guest, Administrator or a
	host/admin), `at_utc`, `from_start_utc`, `to_start_utc` and `note`. One query, on Version's (ref_doctype, docname)
	index; a Version without an engine action (a System Manager's edit in the desk) is left out."""
	version = frappe.qb.DocType("Version")
	rows = (
		frappe.qb.from_(version)
		.select(version.owner, version.creation, version.data)
		.where(version.ref_doctype == BOOKING)
		.where(version.docname == str(booking.name))
		.orderby(version.creation)
	).run(as_dict=True)
	zone = _tz.zone(get_system_timezone())
	entries = [entry for row in rows if (entry := get_entry(row, zone))]
	if not any(entry.action == "created" for entry in entries):
		entries.insert(0, get_created_entry(booking, entries))
	return entries


def get_system_time(value: datetime) -> datetime:
	"""Naive UTC to the naive system-time-zone value Frappe keeps in `creation`."""
	return _tz.utc_to_local(value, _tz.zone(get_system_timezone())).replace(tzinfo=None)


def get_entry(row, zone) -> frappe._dict | None:
	try:
		reference = (json.loads(row.data or "{}") or {}).get("updater_reference") or {}
	except ValueError:
		return None
	if not isinstance(reference, dict) or not reference.get("action"):
		return None
	return frappe._dict(
		action=reference["action"],
		actor=row.owner,
		at_utc=_tz.local_to_utc_lenient(get_datetime(row.creation), zone),
		from_start_utc=parse_stamp(reference.get("from")),
		to_start_utc=parse_stamp(reference.get("to")),
		note=reference.get("note") or "",
	)


def get_created_entry(booking, entries) -> frappe._dict:
	moved = next((entry for entry in entries if entry.action == "rescheduled" and entry.from_start_utc), None)
	return frappe._dict(
		action="created",
		actor="Guest" if booking.created_by == "Invitee" else booking.owner,
		at_utc=get_datetime(booking.created_at_utc or booking.creation),
		from_start_utc=None,
		to_start_utc=moved.from_start_utc if moved else get_datetime(booking.start_utc),
		note="",
	)


def get_stamp(value) -> str:
	return get_datetime(value).strftime(STAMP) if value else ""


def parse_stamp(value) -> datetime | None:
	return datetime.strptime(value, STAMP) if value else None
