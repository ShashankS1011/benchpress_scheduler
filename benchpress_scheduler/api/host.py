"""Host API (plan §3.3). Every method needs Scheduler Host or Scheduler Admin.

Only reads that join several doctypes in one round trip, and the booking actions of the engine, live here. A
profile, schedule, event type or team is read and saved through Frappe's REST (`frappe.client`); the controllers
check every field and the permission hooks (permissions.py) keep a host to their own rows. The role check is the
first statement of every method (plan §8.1-1); the object check ("own", "team") follows it."""

import json
import re
from datetime import date, datetime, timedelta

import frappe
from frappe.query_builder.functions import Count

from benchpress_scheduler.api import booking_reads as reads
from benchpress_scheduler.api._common import email_ready, invalid, is_admin, require_role, sched_error
from benchpress_scheduler.engine import booking as engine
from benchpress_scheduler.engine import history
from benchpress_scheduler.engine import slots as slots_engine
from benchpress_scheduler.engine import tz as _tz
from benchpress_scheduler.engine.validation import HOST_PHOTO_PREFIXES, is_site_file, utcnow
from benchpress_scheduler.integrations import state as integration_state
from benchpress_scheduler.jobs import outbox
from benchpress_scheduler.permissions import _my_teams, booking_reach


# get_dashboard lives with the booking section below (T-17)


# -- helpers (T-16) ---------------------------------------------------------------------------------

EVENT_SCALARS = (
	"title", "slug", "description", "kind", "duration_minutes", "color", "is_active", "is_secret",
	"requires_confirmation", "schedule", "buffer_before_min", "buffer_after_min", "min_notice_minutes",
	"window_days", "max_per_day", "max_per_week", "per_email_active_cap", "seats", "show_seats_left",
	"location_type", "location_value", "fallback_location",
	"assignment_method",  # Round Robin / Load Balancing: how a round robin type picks a host (assignment rules A-03)
)
ASSIGNMENT_METHODS = ("Round Robin", "Load Balancing")
EVENT_LIST_FIELDS = [
	"name", "title", "slug", "route_key", "kind", "duration_minutes", "color", "is_active",
	"owner_kind", "host", "team",
]
FUTURE_STATUSES = ("Pending", "Confirmed")
LIST_CAP = reads.LIST_CAP


def _my_host() -> str | None:
	return frappe.db.get_value("Scheduler Host", {"user": frappe.session.user}, "name")


def _host_display_names(hosts) -> dict:
	hosts = [h for h in set(hosts) if h]
	if not hosts:
		return {}
	rows = frappe.db.get_values(
		"Scheduler Host", {"name": ("in", hosts)}, ["name", "display_name"], as_dict=True
	)
	return {row.name: row.display_name for row in rows}


def _host_photos(hosts) -> dict:
	"""{host: photo} for the hosts that have one of this site's files (the rule a save applies); an outside link stored
	before that rule is not handed to the staff screens."""
	hosts = [h for h in set(hosts) if h]
	if not hosts:
		return {}
	rows = frappe.db.get_values("Scheduler Host", {"name": ("in", hosts)}, ["name", "photo"], as_dict=True)
	return {row.name: row.photo for row in rows if row.photo and is_site_file(row.photo, HOST_PHOTO_PREFIXES)}


# -- event types --------------------------------------------------------------------------------------


def _owner_labels(rows) -> dict:
	hosts = _host_display_names(r.get("host") for r in rows)
	team_ids = [r.get("team") for r in rows if r.get("team")]
	teams = {}
	if team_ids:
		teams = {
			t.name: t.title
			for t in frappe.db.get_values("Scheduler Team", {"name": ("in", team_ids)}, ["name", "title"], as_dict=True)
		}
	return {"hosts": hosts, "teams": teams}


def _event_row(r, labels) -> dict:
	return {
		"name": r.name,
		"title": r.title,
		"slug": r.slug,
		"route_key": r.route_key,
		"url": f"/book/{r.route_key}",
		"kind": r.kind,
		"duration_minutes": r.duration_minutes,
		"color": r.color,
		"is_active": 1 if r.is_active else 0,
		"owner_kind": r.owner_kind,
		"owner_label": labels["hosts"].get(r.host, "") if r.owner_kind == "Host" else labels["teams"].get(r.team, ""),
	}


@frappe.whitelist(methods=["GET"])
def list_event_types(scope: str = "mine"):
	require_role()
	if scope not in ("mine", "team", "all"):
		invalid(frappe._("Choose mine, team or all."), ["scope"])
	filters = {}
	if scope == "mine":
		host = _my_host()
		if not host:
			return []
		filters = {"owner_kind": "Host", "host": host}
	elif scope == "team":
		filters = {"owner_kind": "Team"}
	rows = frappe.get_list(
		"Scheduler Event Type",
		filters=filters,
		fields=EVENT_LIST_FIELDS,
		order_by="title asc",
		limit=LIST_CAP,
	)
	labels = _owner_labels(rows)
	upcoming = upcoming_by_event([r.name for r in rows])
	return [{**_event_row(r, labels), "upcoming": upcoming.get(r.name, 0)} for r in rows]


def upcoming_by_event(names: list[str]) -> dict[str, int]:
	"""Pending or confirmed bookings that have not ended, per event type (R-08), within what the caller may see
	(`booking_reach`): a team member's own bookings on a team event type, not the team's total."""
	if not names:
		return {}
	filters = reads.Filters(statuses=FUTURE_STATUSES, ended_after=utcnow(), event_types=tuple(names))
	rows = reads.aggregate(
		booking_reach(), None, filters, lambda booking: [Count("*").as_("bookings")], group=lambda booking: [booking.event_type]
	)
	counts: dict[str, int] = {}
	for row in rows:  # the branches never overlap: add up the rows of one event type
		counts[row.event_type] = counts.get(row.event_type, 0) + int(row.bookings)
	return counts


def _event_full(doc) -> dict:
	labels = _owner_labels([doc.as_dict()])
	out = _event_row(doc, labels)
	out.update(
		{field: doc.get(field) for field in EVENT_SCALARS if field not in out}
		| {"team": doc.team or "", "host": doc.host or ""}
	)
	names = _host_display_names(h.host for h in doc.hosts or [])
	photos = _host_photos(h.host for h in doc.hosts or [])  # DR1-08: the Team tab shows each host's picture
	out["hosts"] = [
		{"host": h.host, "display_name": names.get(h.host, ""), "role": h.role, "photo": photos.get(h.host, "")}
		for h in doc.hosts or []
	]
	out["questions"] = [
		{"key": q.key, "label": q.label, "type": q.type, "required": 1 if q.required else 0, "options": q.options or ""}
		for q in doc.questions or []
	]
	out["reminders"] = [{"minutes_before": r.minutes_before, "recipient": r.recipient} for r in doc.reminders or []]
	return out


@frappe.whitelist(methods=["GET"])
def get_event_defaults():
	"""Workspace defaults a new event type starts from (R-WS-02)."""
	require_role()
	from benchpress_scheduler.benchpress_scheduler.doctype.scheduler_event_type.scheduler_event_type import (
		get_workspace_defaults,
	)

	notice, window = get_workspace_defaults()
	return {"min_notice_minutes": notice, "window_days": window}


@frappe.whitelist(methods=["GET"])
def get_event_type(name: str):
	require_role()
	doc = frappe.get_doc("Scheduler Event Type", name)
	doc.check_permission("read")
	return _event_full(doc)


# -- bookings and dashboard (T-17) ---------------------------------------------------------------------

BOOKING = "Scheduler Booking"
TABS = ("upcoming", "pending", "past", "cancelled")
ROW_FIELDS = ["name", "status", "start_utc", "end_utc", "event_type", "kind", "invitee_name", "invitee_email", "location_type", "no_show"]
PAST_STATUSES = ("Confirmed", "Completed", "No-show")
CLOSED_STATUSES = ("Cancelled", "Declined", "Expired")
MAX_PAGE = 100


def _viewer_zone():
	"""The time zone that decides what "today" and a date filter mean: the caller's host zone, else the
	workspace default, else UTC."""
	host = _my_host()
	name = frappe.db.get_value("Scheduler Host", host, "timezone") if host else None
	name = name or frappe.db.get_single_value("Scheduler Settings", "default_timezone")
	return _tz.zone(name or "UTC")


def _local_day(value, label: str):
	text = str(value or "").strip()
	try:
		return date.fromisoformat(text)
	except ValueError:
		invalid(frappe._("{0} must look like 2026-12-31.").format(frappe._(label)), [label])


def _tab_filters(tab: str, now, **conditions) -> reads.Filters:
	"""What a tab lists. Upcoming and Pending run oldest first, Past and Cancelled newest first (NEWEST_FIRST)."""
	if tab == "upcoming":
		return reads.Filters(statuses=("Confirmed",), ended_after=now, **conditions)
	if tab == "pending":
		return reads.Filters(statuses=("Pending",), **conditions)
	if tab == "past":
		return reads.Filters(statuses=PAST_STATUSES, ended_by=now, **conditions)
	return reads.Filters(statuses=CLOSED_STATUSES, **conditions)


NEWEST_FIRST = {"upcoming": False, "pending": False, "past": True, "cancelled": True}


def _booking_filters(tab, event_type="", host="", day_from="", day_to="", search="", now=None) -> tuple[reads.Filters, str]:
	"""(filters, host) of a list request. The host filter is not a column condition: it picks the index the list
	walks (reads.branches)."""
	now = now or utcnow()
	zone = _viewer_zone()
	start_from = start_before = None
	if day_from:
		start_from = _tz.day_bounds_utc(_local_day(day_from, "date_from"), zone)[0]
	if day_to:
		start_before = _tz.day_bounds_utc(_local_day(day_to, "date_to"), zone)[1]
	if start_from and start_before and start_from >= start_before:
		invalid(frappe._("The end date is before the start date."), ["date_to"])
	term = " ".join(str(search or "").replace("%", " ").split())[:100]
	filters = _tab_filters(
		tab,
		now,
		start_from=start_from,
		start_before=start_before,
		event_type=str(event_type)[:140] if event_type else None,
		search=term or None,
	)
	return filters, (str(host)[:140] if host else "")


def booking_rows(names: list[str]) -> list:
	"""The list fields of these bookings, in the order given."""
	if not names:
		return []
	booking = frappe.qb.DocType(BOOKING)
	found = {
		row.name: row
		for row in frappe.qb.from_(booking)
		.select(*[booking[field] for field in ROW_FIELDS])
		.where(booking.name.isin(names))
		.run(as_dict=True)
	}
	return [found[name] for name in names if name in found]


def bookings_page(reach, host, filters: reads.Filters, newest_first: bool, offset: int, length: int) -> list[dict]:
	names = reads.page_names(reach, host, filters, newest_first=newest_first, offset=offset, length=length)
	return _row_dicts(booking_rows(names))


def _row_dicts(rows) -> list[dict]:
	"""BookingRow dicts for `rows` (get_list output), same order."""
	if not rows:
		return []
	names = [r.name for r in rows]
	events = {
		e.name: e
		for e in frappe.db.get_values(
			"Scheduler Event Type",
			{"name": ("in", list({r.event_type for r in rows}))},
			["name", "title", "color"],
			as_dict=True,
		)
	}
	by_booking: dict[str, list] = {}
	for h in frappe.db.get_values(
		"Scheduler Booking Host",
		{"parent": ("in", names), "parenttype": BOOKING},
		["parent", "host", "role"],
		as_dict=True,
		order_by="idx asc",
	):
		by_booking.setdefault(h.parent, []).append(h.host)
	labels = _host_display_names(h for hs in by_booking.values() for h in hs)
	out = []
	for r in rows:
		ev = events.get(r.event_type)
		out.append(
			{
				"uid": r.name,
				"status": r.status,
				"event_title": ev.title if ev else "",
				"color": (ev.color if ev else "") or "",
				"kind": r.kind or "",
				"start": _tz.iso_z(r.start_utc),
				"end": _tz.iso_z(r.end_utc),
				"invitee_name": r.invitee_name or "",
				"invitee_email": r.invitee_email or "",
				"hosts": [labels.get(h, "") for h in by_booking.get(r.name, []) if labels.get(h)],
				"location_type": r.location_type or "",
				"no_show": bool(r.no_show),
			}
		)
	return out


@frappe.whitelist(methods=["GET"])
def list_bookings(
	tab: str,
	event_type: str = "",
	host: str = "",
	date_from: str = "",
	date_to: str = "",
	search: str = "",
	page: int = 1,
	page_size: int = 20,
):
	"""One page of a Bookings tab and the number of bookings in it. The number is capped like Frappe's list view
	count: at reads.COUNT_CAP rows `total_capped` is true and the screen says "10,000+". Pages go that deep at
	most; older bookings are found with the dates."""
	require_role()
	if tab not in TABS:
		invalid(frappe._("Choose upcoming, pending, past or cancelled."), ["tab"])
	page = max(page, 1)
	page_size = min(max(page_size, 1), MAX_PAGE)
	offset = (page - 1) * page_size
	if offset >= reads.MAX_OFFSET:
		invalid(
			frappe._("Only the first {0} bookings of a list can be paged through. Narrow the dates to see older ones.").format(
				f"{reads.MAX_OFFSET:,}"
			),
			["page"],
		)
	filters, host = _booking_filters(tab, event_type, host, date_from, date_to, search)
	reach = booking_reach()
	newest_first = NEWEST_FIRST[tab]
	if not filters.search:
		total, capped = reads.count(reach, host, filters)
		rows = bookings_page(reach, host, filters, newest_first, offset, page_size)
		return {"rows": rows, "total": total, "total_capped": capped}
	# a substring search cannot use an index, so both reads have a deadline
	names = reads.within_time(
		reads.SEARCH_SECONDS, reads.page_names, reach, host, filters, newest_first=newest_first, offset=offset, length=page_size
	)
	if names is None:
		invalid(frappe._("This search took too long. Narrow the dates, or search for more of the name or email."), ["search"])
	counted = reads.within_time(reads.COUNT_SECONDS, reads.count, reach, host, filters)
	if counted is None:  # at least the rows found, and one more page when this one is full
		counted = (offset + len(names) + (1 if len(names) == page_size else 0), True)
	return {"rows": _row_dicts(booking_rows(names)), "total": counted[0], "total_capped": counted[1]}


def _load_booking(uid: str):
	"""The booking if the caller may read it (own, attended, team manager, admin). 404 if it does not exist,
	403 if it exists and is not theirs."""
	uid = str(uid or "").strip()
	if not uid or len(uid) > 140 or not frappe.db.exists(BOOKING, uid):
		sched_error("NOT_FOUND", frappe._("Not found."))
	doc = frappe.get_doc(BOOKING, uid)
	if not doc.has_permission("read"):
		sched_error("FORBIDDEN", frappe._("You do not have access to this."))
	return doc


def _row_of(name: str) -> dict:
	rows = frappe.get_list(BOOKING, filters={"name": name}, fields=ROW_FIELDS, limit=1)
	if not rows:  # the caller could read it a moment ago: it was just moved out of their scope
		rows = frappe.db.get_values(BOOKING, {"name": name}, ROW_FIELDS, as_dict=True)
	return _row_dicts(rows)[0]


def get_actor_names(users: set[str], invitee_name: str) -> dict[str, str]:
	"""History actors (Version owners) to display names: Guest is the invitee, Administrator the system, another user
	their full name. A host never sees an admin's name (D-30): someone else's admin action reads "Admin"."""
	viewer_is_admin = is_admin()
	people = sorted(users - {"Guest", "Administrator"})
	full_names = {}
	if people:
		full_names = dict(frappe.db.get_values("User", {"name": ("in", people)}, ["name", "full_name"]))
	names = {"Guest": invitee_name or frappe._("Invitee"), "Administrator": frappe._("System")}
	for user in people:
		hidden = not viewer_is_admin and user != frappe.session.user and is_admin(user)
		names[user] = frappe._("Admin") if hidden else (full_names.get(user) or user)
	return names


def _answers(doc) -> dict:
	try:
		data = json.loads(doc.answers) if doc.answers else {}
	except ValueError:
		data = {}
	return data if isinstance(data, dict) else {}


def _answer_rows(doc, data: dict) -> list[dict]:
	"""The answers in question order, each with the label exactly as the host wrote it. An answer to a question
	that was removed since keeps an empty label (the screen shows its key)."""
	questions = frappe.db.get_values(
		"Scheduler Event Question",
		{"parent": doc.event_type, "parenttype": "Scheduler Event Type"},
		["key", "label"],
		order_by="idx asc",
		as_dict=True,
	)
	rows = [{"key": q.key, "label": q.label or "", "value": data[q.key]} for q in questions if q.key in data]
	known = {q.key for q in questions}
	rows += [{"key": k, "label": "", "value": v} for k, v in data.items() if k not in known]
	return rows


def _assigned_by(doc) -> dict | None:
	"""Who picked the host of a round robin booking (44-ux §6), for hosts and admins only (never on a guest
	page): `{"rule": title}` for a rule; `{"rule": title, "deleted": True}` for a rule deleted since (its
	title is kept on the booking; `rule` is "" if it was never known); `{"method": "Round Robin" | "Load
	Balancing"}` when the event type's own method picked, as stored on the booking at pick time (a later change
	of the event type's method does not relabel it). None for the other kinds, and for a round robin booking
	with nothing stored (made before 0.3.0 by the old pick, or seeded demo history)."""
	if doc.kind != "Round robin":
		return None
	if doc.assignment_rule:
		title = frappe.db.get_value("Scheduler Assignment Rule", doc.assignment_rule, "title")
		if title:
			return {"rule": title}
		return {"rule": doc.assignment_rule_title or "", "deleted": True}
	if doc.assignment_rule_title:
		return {"rule": doc.assignment_rule_title, "deleted": True}
	method = doc.get("assignment_method")
	return {"method": method} if method in ASSIGNMENT_METHODS else None


@frappe.whitelist(methods=["GET"])
def get_booking(uid: str):
	require_role()
	doc = _load_booking(uid)
	answers = _answers(doc)
	booking = {
		**_row_of(doc.name),
		"answers": answers,
		"answer_rows": _answer_rows(doc, answers),
		"location": {"type": doc.location_type or "", "text": doc.location_text or ""},
		"join_url": doc.join_url or "",
		"invitee_timezone": doc.invitee_timezone or "",
		"cancel_reason": doc.cancel_reason or "",
		"no_show_at": _tz.iso_z(doc.no_show_at_utc) if doc.no_show_at_utc else "",
		"created_by": doc.created_by or "",
		"expires_at": _tz.iso_z(doc.expires_at_utc) if doc.expires_at_utc else "",
		"assigned_by": _assigned_by(doc),
	}
	entries = history.get_entries(doc)
	actors = get_actor_names({entry.actor for entry in entries}, doc.invitee_name)
	history_rows = [
		{
			"action": entry.action,
			"at": _tz.iso_z(entry.at_utc),
			"by": actors[entry.actor],
			"from": _tz.iso_z(entry.from_start_utc) if entry.from_start_utc else "",
			"to": _tz.iso_z(entry.to_start_utc) if entry.to_start_utc else "",
			"note": entry.note,
		}
		for entry in entries
	]
	integrations = [
		{**i, "at": _tz.iso_z(i["at"]) if isinstance(i.get("at"), datetime) else i.get("at")}
		for i in outbox.status_for(doc.name, with_audience=True)
	]
	return {"booking": booking, "history": history_rows, "integrations": integrations}


@frappe.whitelist(methods=["POST"])
def cancel_booking(uid: str, reason: str = ""):
	require_role()
	doc = _load_booking(uid)
	engine.cancel(doc.name, reason, actor=frappe.session.user)
	return _row_of(doc.name)


@frappe.whitelist(methods=["POST"])
def reschedule_booking(uid: str, start: str):
	require_role()
	doc = _load_booking(uid)
	try:
		when = _tz.to_dt(start)
	except (TypeError, ValueError):
		invalid(frappe._("Pick a valid start time."), ["start"])
	engine.reschedule(doc.name, when, actor=frappe.session.user)
	return _row_of(doc.name)


@frappe.whitelist(methods=["POST"])
def accept_booking(uid: str):
	require_role()
	doc = _load_booking(uid)
	engine.accept(doc.name, actor=frappe.session.user)
	return _row_of(doc.name)


@frappe.whitelist(methods=["POST"])
def decline_booking(uid: str, reason: str = ""):
	require_role()
	doc = _load_booking(uid)
	engine.decline(doc.name, reason, actor=frappe.session.user)
	return _row_of(doc.name)


@frappe.whitelist(methods=["GET"])
def get_reschedule_slots(uid: str, month: str):
	require_role()
	doc = _load_booking(uid)
	if not isinstance(month, str) or not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", month):
		invalid(frappe._("Month must look like 2026-12."), ["month"])
	ev = frappe.get_doc("Scheduler Event Type", doc.event_type)
	return {
		"month": month,
		"duration_minutes": int((doc.end_utc - doc.start_utc).total_seconds() // 60),
		"slots": slots_engine.get_month_slots(ev, month, exclude_booking=doc.name),
	}


# -- dashboard ----------------------------------------------------------------------------------------


def _checklist(host) -> list[dict]:
	"""First-run steps. A user without a host profile (an admin only) has none. "Connect your Google Calendar" is a
	step only once an admin has saved the Google client: before that the host has nothing to connect."""
	if not host:
		return []
	row = frappe.db.get_value(
		"Scheduler Host", host, ["display_name", "timezone", "slug", "default_schedule"], as_dict=True
	)
	has_hours = bool(
		row.default_schedule
		and frappe.db.exists("Scheduler Schedule Hours", {"parent": row.default_schedule, "parenttype": "Scheduler Schedule"})
	)
	has_event = bool(frappe.db.exists("Scheduler Event Type", {"owner_kind": "Host", "host": host}))
	has_booking = bool(frappe.db.exists("Scheduler Booking Host", {"host": host, "parenttype": BOOKING}))
	steps = [
		{"key": "profile", "done": bool(row.display_name and row.timezone and row.slug)},
		{"key": "availability", "done": has_hours},
	]
	if integration_state.google_client_configured():
		steps.append({"key": "calendar", "done": bool(integration_state.host_calendar_connection(host))})
	steps += [
		{"key": "event_type", "done": has_event},
		{"key": "share", "done": has_booking},
	]
	return steps


def period_counts(reach, now=None) -> dict:
	"""`counts` of the dashboard. d7 and d30 are the meetings held in the last 7 and 30 local days, today
	included: the same rule and number as the "Meetings held" tile of Reports for those days (Confirmed or
	Completed, already ended, not marked as a no-show). Exact counts over a bounded window."""
	now = now or utcnow()
	zone = _viewer_zone()
	today = _tz.local_date(now, zone)
	counts = {}
	for key, days in (("d7", 7), ("d30", 30)):
		filters = reads.Filters(
			statuses=("Confirmed", "Completed"),
			start_from=_tz.day_bounds_utc(today - timedelta(days=days - 1), zone)[0],
			start_before=_tz.day_bounds_utc(today, zone)[1],
			ended_by=now,
			not_no_show=True,
		)
		counts[key] = reads.count(reach, None, filters, cap=None)[0]
	return counts


@frappe.whitelist(methods=["GET"])
def get_dashboard():
	require_role()
	now = utcnow()
	zone = _viewer_zone()
	day_start, day_end = _tz.day_bounds_utc(_tz.local_date(now, zone), zone)
	host = _my_host()
	reach = booking_reach()
	upcoming = _tab_filters("upcoming", now)
	today = _tab_filters("upcoming", now, start_from=day_start, start_before=day_end)
	pending = _tab_filters("pending", now)
	events = frappe.get_list(
		"Scheduler Event Type",
		filters={"is_active": 1},
		fields=["name", "title", "color", "route_key"],
		order_by="title asc",
		limit=20,
	)
	return {
		"checklist": _checklist(host),
		"today": bookings_page(reach, None, today, False, 0, 50),
		"upcoming": bookings_page(reach, None, upcoming, False, 0, 10),
		"pending": bookings_page(reach, None, pending, False, 0, 20),
		"counts": period_counts(reach, now),
		"event_types": [
			{"name": e.name, "title": e.title, "color": e.color or "", "url": f"/book/{e.route_key}"} for e in events
		],
		**_warnings(host),
	}


def _warnings(host) -> dict:
	"""Dashboard warnings, most urgent first (R-05, R-06, R-14), and the numbers behind them in ``alerts``.

	Everyone: email not set up, their own calendar to reconnect, booking mail that failed (a host: their bookings
	only). Admins also: the Frappe scheduler is off or paused or its jobs do not run, other hosts' calendars to reconnect, all failed mail."""
	from benchpress_scheduler.jobs import health

	admin = is_admin()
	warnings, alerts = [], {}
	if not email_ready():
		warnings.append("email_not_set_up")
	if admin:
		state = health.scheduler_state()
		if state != "running":
			warnings.append("scheduler_off" if state == "off" else "scheduler_paused")
		elif health.jobs_stalled():
			warnings.append("jobs_stalled")
	mine = health.calendars_to_reconnect(host) if host else []
	if mine:
		warnings.append("calendar_needs_reconnect")
		alerts["calendar_provider"] = mine[0]["provider"]
	if admin:
		others = [c for c in health.calendars_to_reconnect() if c["host"] != host]
		if others:
			warnings.append("calendars_need_reconnect")
			alerts["calendars_to_reconnect"] = [{"display_name": c["display_name"], "provider": c["provider"]} for c in others]
	failed = health.failed_mail(None if admin else host) if (admin or host) else 0
	if failed:
		warnings.append("mail_failed")
		alerts["mail_failed"] = failed
	return {"warnings": warnings, "alerts": alerts}


# -- teams --------------------------------------------------------------------------------------------


def _managed_teams(host) -> set:
	return set(_my_teams(host, managers_only=True))


@frappe.whitelist(methods=["GET"])
def list_teams():
	require_role()
	teams = frappe.get_list(
		"Scheduler Team",
		fields=["name", "title", "slug", "is_active"],
		order_by="title asc",
		limit=LIST_CAP,
	)
	managed = _managed_teams(_my_host())
	admin = is_admin()
	member = frappe.qb.DocType("Scheduler Team Member")
	sizes = dict(
		frappe.qb.from_(member)
		.select(member.parent, Count("*"))
		.where(member.parenttype == "Scheduler Team")
		.where(member.parent.isin([team.name for team in teams] or [""]))
		.groupby(member.parent)
		.run()
	)
	return [
		{
			"name": t.name,
			"title": t.title,
			"slug": t.slug,
			"is_active": 1 if t.is_active else 0,
			"member_count": int(sizes.get(t.name, 0)),
			"can_manage": bool(admin or t.name in managed),
		}
		for t in teams
	]


# Words of docs/assignment-rules/44-ux.md §3 (assignment rules plan §4, engine/assign.py). The frontend keeps the
# same words as its fallback. No admin is named in any of them.
RULE_TEXT = (
	"Who gets the meeting: assignment rules are checked first, highest priority first. A rule fits by event type, "
	"the day of the meeting and the invitee's answer, and picks one of its own hosts who is free at that time. "
	"If no rule fits, the event type picks from its own rotating hosts: Round robin takes turns in list order, "
	"Load balancing picks the free host with the fewest upcoming meetings."
)
# RULE_TEXTS: words of 53-design-review §2 (ux ruling, replaces 44-ux §3). The Team tab's order note already says the
# turn order, so each line adds only the one new fact (DR1-02).
RULE_TEXTS = {
	"Round Robin": "A host who is busy at the time the invitee picks is skipped, and the turn goes to the next free host.",
	"Load Balancing": "Upcoming meetings are counted across all of a host's event types.",
}
RULES_TEXT = "Assignment rules are checked first. A rule can send the booking to other hosts by the invitee's answer or the day."
RR_COUNTED = ("Pending", "Confirmed", "Completed", "No-show")


@frappe.whitelist(methods=["GET"])
def get_team_counts(name: str, days: int = 30):
	"""Count per rotating host of the team's round-robin event types: bookings assigned to the host (role
	Assigned) in a counted status whose `created_at_utc` is within `days` days. Rows: host, display_name,
	confirmed (event-host priority and weight are no longer read: owner decision D-2). Also the words of
	44-ux §3: `rule_text` (general), `rule_texts` (by assignment method) and `rules_text`."""
	require_role()
	days = min(max(days, 1), 365)
	team = frappe.get_doc("Scheduler Team", str(name or ""))
	team.check_permission("read")
	events = frappe.get_list(
		"Scheduler Event Type",
		filters={"owner_kind": "Team", "team": team.name, "kind": "Round robin"},
		fields=["name"],
		order_by="name asc",
		limit=500,
	)
	events = [e.name for e in events]
	members: dict[str, None] = {}
	for h in frappe.db.get_values(
		"Scheduler Event Host",
		{"parent": ("in", events or [""]), "parenttype": "Scheduler Event Type", "role": "Rotating"},
		["parent", "host"],
		as_dict=True,
		order_by="parent asc, idx asc",
	):
		members.setdefault(h.host, None)
	for m in team.members or []:  # a member who rotates nowhere yet is still listed
		members.setdefault(m.host, None)
	counts = {h: 0 for h in members}
	if events:
		B, H = frappe.qb.DocType(BOOKING), frappe.qb.DocType("Scheduler Booking Host")
		found = (
			frappe.qb.from_(B)
			.join(H)
			.on((H.parent == B.name) & (H.parenttype == BOOKING))
			.select(H.host, B.name)
			.where(B.event_type.isin(events))
			.where(H.role == "Assigned")
			.where(B.status.isin(list(RR_COUNTED)))
			.where(B.created_at_utc >= utcnow() - timedelta(days=days))
			.run(as_dict=True)
		)
		for r in found:
			if r.host in counts:
				counts[r.host] += 1
	labels = _host_display_names(members)
	rows = [{"host": h, "display_name": labels.get(h, ""), "confirmed": counts[h]} for h in members]
	rows.sort(key=lambda r: (r["display_name"] or "", r["host"]))
	return {"rule_text": RULE_TEXT, "rule_texts": dict(RULE_TEXTS), "rules_text": RULES_TEXT, "rows": rows}


# -- admin-first setup state (plan §3.1; T-06 contract, T-18 computes it) --------------------------------


@frappe.whitelist(methods=["GET"])
def get_setup_state():
	"""Which admin steps are done and what this caller is waiting on. Read-only. `workspace` is None for a host;
	no admin is named or counted to anyone (plan §1 D-30)."""
	require_role()
	from benchpress_scheduler.api import _setup

	return _setup.setup_state()
