"""Reports API (R-APP-10): KPI tiles, bookings over time, by event type, by host, busiest times, CSV export and
no-show marking.

Who sees what is the one booking rule, `permissions.booking_reach`: Scheduler Admin and System Manager the whole
workspace, a team manager the bookings of the teams they manage plus their own, any other host only their own. The
client never narrows or widens it. Every section is a frappe.qb aggregate over the period, read through
`booking_reads`; only the chart buckets are folded into local days in Python, from at most one row per 15 minutes.

The period is at most two years. A period longer than LONG_DAYS is computed by one request at a time on the site,
within LONG_REPORT_SECONDS, and kept LONG_TTL_SECONDS per reach and filters, as Frappe's Prepared Report keeps a
heavy result (docs/qa/scale-perf-design.md)."""

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

import frappe
from frappe.query_builder import Case, CustomFunction
from frappe.query_builder.functions import Coalesce, Count, Floor, Sum
from frappe.utils import create_batch
from frappe.utils.csvutils import to_csv

from benchpress_scheduler.api import booking_reads as reads
from benchpress_scheduler.api import report_cache
from benchpress_scheduler.api._common import invalid, is_admin, require_role
from benchpress_scheduler.api.host import _host_display_names, _load_booking, _managed_teams, _my_host, _viewer_zone
from benchpress_scheduler.compat import escape_formula
from benchpress_scheduler.engine import history
from benchpress_scheduler.engine import tz as _tz
from benchpress_scheduler.engine.validation import utcnow
from benchpress_scheduler.permissions import booking_reach

BOOKING = "Scheduler Booking"
PRESETS = ("this_month", "last_month", "last_30", "last_90", "this_year", "custom")
MAX_DAYS = 732
WEEK_GRAIN_AFTER = 62
EXPORT_LIMIT = 10000
EXPORT_CHUNK = 1000
STATUSES = ("Pending", "Confirmed", "Cancelled", "Declined", "Expired", "Completed", "No-show")
LONG_DAYS = 92
LONG_TTL_SECONDS = 600
LONG_REPORT_SECONDS = 60  # every statement of one long report together; report_cache.HEAVY_HOLD_SECONDS is longer
ToSeconds = CustomFunction("TO_SECONDS", ["value"])


# -- who and what ---------------------------------------------------------------------------------------


def _role() -> str:
	"""'admin', 'manager' or 'host'. Raises 403 for a guest and for a user without a Scheduler role."""
	require_role()
	if is_admin():
		return "admin"
	return "manager" if _managed_teams(_my_host()) else "host"


def _local_day(value, label: str) -> date:
	try:
		return date.fromisoformat(str(value or "").strip())
	except ValueError:
		invalid(frappe._("{0} must look like 2026-12-31.").format(frappe._(label)), [label])


def resolve_period(preset: str, date_from: str = "", date_to: str = "", now: datetime | None = None) -> dict:
	"""The period as local days (inclusive) and as UTC bounds [lo, hi), plus the previous period.

	"This month" is the whole calendar month, today and the days still to come included, so a booking made for later
	this month counts at once (meetings held only ever count meetings that have ended); its previous period is the
	whole previous month. Every other preset is compared with the period of equal length just before it. "This year"
	runs to today."""
	now = now or utcnow()
	zone = _viewer_zone()
	today = _tz.local_date(now, zone)
	if preset == "this_month":
		first = today.replace(day=1)
		last = (first + timedelta(days=32)).replace(day=1) - timedelta(days=1)
	elif preset == "last_month":
		last = today.replace(day=1) - timedelta(days=1)
		first = last.replace(day=1)
	elif preset == "last_30":
		first, last = today - timedelta(days=29), today
	elif preset == "last_90":
		first, last = today - timedelta(days=89), today
	elif preset == "this_year":
		first, last = today.replace(month=1, day=1), today
	elif preset == "custom":
		first, last = _local_day(date_from, "date_from"), _local_day(date_to, "date_to")
		if last < first:
			invalid(frappe._("The end date is before the start date."), ["date_to"])
	else:
		invalid(frappe._("Choose a period from the list."), ["period"])
	days = (last - first).days + 1
	if days > MAX_DAYS:
		invalid(frappe._("Choose a period of two years or less."), ["date_to"])
	prev_first = (first - timedelta(days=1)).replace(day=1) if preset == "this_month" else first - timedelta(days=days)
	return {
		"zone": zone,
		"now": now,
		"first": first,
		"last": last,
		"days": days,
		"lo": _tz.day_bounds_utc(first, zone)[0],
		"hi": _tz.day_bounds_utc(last, zone)[1],
		"prev_lo": _tz.day_bounds_utc(prev_first, zone)[0],
		"prev_first": prev_first,
		"prev_last": first - timedelta(days=1),
	}


@dataclass(frozen=True)
class ReportQuery:
	"""Who asks and for what, worked out once per request: the reach, the host filter (an admin or a manager only;
	a plain host has only their own bookings anyway), the event type or the team's event types, and the period."""

	role: str
	reach: dict | None
	host: str
	event_type: str | None
	event_types: tuple | None
	window: dict

	@classmethod
	def build(cls, role: str, window: dict, event_type: str = "", team: str = "", host: str = ""):
		event_types = None
		if team:
			event_types = tuple(frappe.get_all("Scheduler Event Type", filters={"team": str(team)[:140]}, pluck="name"))
		return cls(
			role=role,
			reach=booking_reach(),
			host=str(host)[:140] if host and role in ("admin", "manager") else "",
			event_type=str(event_type)[:140] if event_type else None,
			event_types=event_types,
			window=window,
		)

	def filters(self, previous: bool = False) -> reads.Filters:
		"""Every booking whose start is in the period (or the period before it)."""
		window = self.window
		return reads.Filters(
			statuses=STATUSES,
			start_from=window["prev_lo"] if previous else window["lo"],
			start_before=window["lo"] if previous else window["hi"],
			event_type=self.event_type,
			event_types=self.event_types,
		)


# -- filter options ---------------------------------------------------------------------------------------


@frappe.whitelist(methods=["GET"])
def get_report_filters():
	"""Options of the three filters and the caller's reach: `scope` is admin, manager or host."""
	role = _role()
	events = frappe.get_list(
		"Scheduler Event Type", fields=["name", "title"], order_by="title asc", limit=reads.LIST_CAP
	)
	teams = frappe.get_list("Scheduler Team", fields=["name", "title"], order_by="title asc", limit=reads.LIST_CAP)
	hosts = []
	if role == "manager":
		managed = _managed_teams(_my_host())
		teams = [t for t in teams if t.name in managed]
	if role in ("admin", "manager"):
		filters = {"is_active": 1}
		if role == "manager":
			names = frappe.get_all(
				"Scheduler Team Member", filters={"parent": ("in", list(managed)), "parenttype": "Scheduler Team"}, pluck="host"
			)
			filters["name"] = ("in", list(set(names) | {_my_host()}))
		hosts = frappe.get_all("Scheduler Host", filters=filters, fields=["name", "display_name"], order_by="display_name asc", limit=reads.LIST_CAP)
	return {
		"scope": role,
		"event_types": [{"value": e.name, "label": e.title} for e in events],
		"teams": [{"value": t.name, "label": t.title} for t in teams],
		"hosts": [{"value": h.name, "label": h.display_name} for h in hosts],
	}


# -- the report -------------------------------------------------------------------------------------------

COUNTS = ("total", "cancelled", "pending", "declined", "held", "no_show")
# TO_SECONDS does not depend on the session time zone; seconds from year 0 to 1970-01-01
_EPOCH_SECONDS = 62167219200
BUCKET = 900  # chart buckets are 15 minutes, so every zone offset (even +5:45) lands on a bucket edge


def status_sums(now):
	"""The COUNTS of a set of bookings as qb terms. Held: a confirmed or completed booking that has ended and is not
	marked as a no-show (the dashboard's d7 and d30 count the same way)."""

	def flag(condition, alias):
		return Coalesce(Sum(Case().when(condition, 1).else_(0)), 0).as_(alias)

	def terms(booking):
		no_show = Coalesce(booking.no_show, 0)
		held = booking.status.isin(["Confirmed", "Completed"]) & (booking.end_utc <= now) & (no_show == 0)
		return [
			Count("*").as_("total"),
			flag(booking.status == "Cancelled", "cancelled"),
			flag(booking.status == "Pending", "pending"),
			flag(booking.status.isin(["Declined", "Expired"]), "declined"),
			flag(held, "held"),
			flag((no_show == 1) | (booking.status == "No-show"), "no_show"),
		]

	return terms


def start_bucket(booking):
	return Floor(ToSeconds(booking.start_utc) / BUCKET).as_("bucket")


def _main_rows(query: ReportQuery) -> tuple[list, list]:
	"""(rows per 15-minute bucket, rows per event type) of the period: two small GROUP BYs over one index range
	rather than one GROUP BY with a group per booking."""
	sums, filters = status_sums(query.window["now"]), query.filters()
	by_bucket = reads.aggregate(query.reach, query.host, filters, sums, group=lambda booking: [start_bucket(booking)])
	by_event = reads.aggregate(query.reach, query.host, filters, sums, group=lambda booking: [booking.event_type])
	return by_bucket, by_event


def _previous_counts(query: ReportQuery) -> dict:
	counts = dict.fromkeys(COUNTS, 0)
	for row in reads.aggregate(query.reach, query.host, query.filters(previous=True), status_sums(query.window["now"])):
		for key in COUNTS:
			counts[key] += int(row[key] or 0)
	return counts


def _rate(d: dict, key: str) -> float:
	base = d["total"] if key == "cancelled" else d["held"] + d["no_show"]
	return round(d[key] / base, 4) if base else 0.0


def _kpis(cur: dict, prev: dict) -> dict:
	out = {k: {"value": cur[k], "previous": prev[k]} for k in COUNTS}
	out["cancel_rate"] = {"value": _rate(cur, "cancelled"), "previous": _rate(prev, "cancelled")}
	out["no_show_rate"] = {"value": _rate(cur, "no_show"), "previous": _rate(prev, "no_show")}
	return out


def _share(rows, key="total"):
	top = max([r[key] for r in rows] or [0])
	for r in rows:
		r["share"] = round(r[key] / top, 4) if top else 0
	return rows


def _fold(rows, window):
	"""Fold the bucket rows and the event type rows into KPI sums, local days or weeks, a weekday x hour grid and
	per event type sums."""
	bucket_rows, event_rows = rows
	zone = window["zone"]
	grain = "week" if window["days"] > WEEK_GRAIN_AFTER else "day"
	step = timedelta(days=7 if grain == "week" else 1)
	cursor = window["first"] - timedelta(days=window["first"].weekday()) if grain == "week" else window["first"]
	series = {}
	while cursor <= window["last"]:
		series[cursor] = {"count": 0, "cancelled": 0}
		cursor += step
	grid = [[0] * 24 for _ in range(7)]
	for row in bucket_rows:
		utc = datetime.fromtimestamp(int(row.bucket) * BUCKET - _EPOCH_SECONDS, UTC).replace(tzinfo=None)
		local = _tz.utc_to_local(utc, zone)
		day = local.date()
		key = day - timedelta(days=day.weekday()) if grain == "week" else day
		total = int(row.total)
		if key in series:
			series[key]["count"] += total
			series[key]["cancelled"] += int(row.cancelled)
		active = total - int(row.cancelled) - int(row.declined)
		if active:
			grid[local.weekday()][local.hour] += active
	current = dict.fromkeys(COUNTS, 0)
	by_event: dict[str, dict] = {}
	for row in event_rows:
		sums = by_event.setdefault(row.event_type, dict.fromkeys(COUNTS, 0))
		for key in COUNTS:
			current[key] += int(row[key] or 0)
			sums[key] += int(row[key] or 0)
	days = [{"date": day.isoformat(), "count": value["count"], "cancelled": value["cancelled"]} for day, value in series.items()]
	return current, days, grid, grain, by_event


def _by_event_type(by_event: dict) -> list[dict]:
	meta = {
		e.name: e
		for e in frappe.db.get_values(
			"Scheduler Event Type", {"name": ("in", list(by_event) or [""])}, ["name", "title", "color"], as_dict=True
		)
	}
	rows = [
		{
			"event_type": name,
			"title": meta[name].title if name in meta else name,
			"color": (meta[name].color if name in meta else "") or "",
			**{k: v[k] for k in ("total", "held", "cancelled", "no_show")},
		}
		for name, v in by_event.items()
	]
	rows.sort(key=lambda r: (-r["total"], r["title"]))
	return _share(rows[:200])


def _by_host(query: ReportQuery) -> list[dict]:
	"""Bookings per host row (a collective booking counts for each of its hosts). A manager sees only the hosts
	of the teams they manage and themselves."""
	per_host: dict[str, dict] = {}
	rows = reads.aggregate_by_host(query.reach, query.host, query.filters(), status_sums(query.window["now"]))
	for row in rows:
		sums = per_host.setdefault(row.host, dict.fromkeys(("total", "held", "cancelled", "no_show"), 0))
		for key in sums:
			sums[key] += int(row[key] or 0)
	if query.role == "manager":
		me = _my_host()
		members = frappe.get_all(
			"Scheduler Team Member",
			filters={"parent": ("in", list(_managed_teams(me))), "parenttype": "Scheduler Team"},
			pluck="host",
		)
		allowed = set(members) | {me}
		per_host = {host: sums for host, sums in per_host.items() if host in allowed}
	top = sorted(per_host.items(), key=lambda item: (-item[1]["total"], item[0]))[:500]
	labels = _host_display_names(host for host, _sums in top)
	return _share([{"host": host, "display_name": labels.get(host, host), **sums} for host, sums in top])


@frappe.whitelist(methods=["GET"])
def get_report(period: str = "this_month", date_from: str = "", date_to: str = "", event_type: str = "", team: str = "", host: str = ""):
	"""Everything the Reports page shows, for one period and one set of filters. The result is kept for 60
	seconds per user, reach and filters, and dropped as soon as a booking changes (report_cache)."""
	role = _role()
	window = resolve_period(period, date_from, date_to)
	query = ReportQuery.build(role, window, event_type, team, host)
	zone = getattr(window["zone"], "key", str(window["zone"]))
	parts = (period, window["first"], window["last"], zone, event_type, team, host)
	if window["days"] > LONG_DAYS:
		return long_report(period, query, report_cache.long_key(role, query.reach, *parts))
	key = report_cache.key_for(frappe.session.user, role, query.reach, *parts)
	report = report_cache.get(key)
	if report is None:
		report = build_report(period, query)
		report_cache.put(key, report)
	return report


def long_report(period: str, query: ReportQuery, key: str) -> dict:
	"""A period of more than LONG_DAYS. One such report is computed at a time on the site, so a burst of year reports
	cannot pile scans onto the database; a request that cannot start within report_cache.HEAVY_WAIT_SECONDS gets 429
	and one that runs past LONG_REPORT_SECONDS gets 417, both before the web worker's own timeout."""
	report = report_cache.get(key)
	if report is not None:
		return report
	with report_cache.heavy_lock():
		report = report_cache.get(key)  # computed by the request this one waited for
		if report is None:
			report = reads.within_time(LONG_REPORT_SECONDS, build_report, period, query)
			if report is None:
				invalid(frappe._("This report took too long. Choose a shorter period."), ["period"])
			report_cache.put(key, report, ttl=LONG_TTL_SECONDS)
	return report


def build_report(period: str, query: ReportQuery) -> dict:
	"""The report, computed from the database (no cache)."""
	window = query.window
	current, series, grid, grain, by_event = _fold(_main_rows(query), window)
	return {
		"scope": query.role,
		"period": {
			"preset": period,
			"from": window["first"].isoformat(),
			"to": window["last"].isoformat(),
			"days": window["days"],
			"previous_from": window["prev_first"].isoformat(),
			"previous_to": window["prev_last"].isoformat(),
			"zone": getattr(window["zone"], "key", str(window["zone"])),
		},
		"kpis": _kpis(current, _previous_counts(query)),
		"grain": grain,
		"series": series,
		"by_event_type": _by_event_type(by_event),
		"by_host": _by_host(query) if query.role in ("admin", "manager") else [],
		"heatmap": grid,
		"export_limit": EXPORT_LIMIT,
	}


# -- CSV export -------------------------------------------------------------------------------------------

CSV_COLUMNS = (
	"Booking ID",
	"Event type",
	"Host(s)",
	"Invitee name",
	"Invitee email",
	"Start (UTC)",
	"Start (viewer zone)",
	"Status",
	"No-show",
	"Created at (UTC)",
	"Cancel reason",
)


@frappe.whitelist(methods=["GET"])
def export_csv(period: str = "this_month", date_from: str = "", date_to: str = "", event_type: str = "", team: str = "", host: str = ""):
	"""The bookings of the period and filters as a CSV download, same permission rules as `get_report`."""
	role = _role()
	window = resolve_period(period, date_from, date_to)
	query = ReportQuery.build(role, window, event_type, team, host)
	names = reads.page_names(query.reach, query.host, query.filters(), newest_first=False, offset=0, length=EXPORT_LIMIT)
	booking = frappe.qb.DocType(BOOKING)
	found, hosts = {}, {}
	for chunk in create_batch(names, EXPORT_CHUNK):
		for row in (
			frappe.qb.from_(booking)
			.select(
				booking.name, booking.event_type, booking.invitee_name, booking.invitee_email, booking.start_utc,
				booking.status, Coalesce(booking.no_show, 0).as_("no_show"), booking.created_at_utc, booking.cancel_reason,
			)
			.where(booking.name.isin(chunk))
			.run(as_dict=True)
		):  # fmt: skip
			found[row.name] = row
		for host_row in frappe.db.get_values(
			"Scheduler Booking Host", {"parent": ("in", chunk), "parenttype": BOOKING}, ["parent", "host"], as_dict=True, order_by="idx asc"
		):
			hosts.setdefault(host_row.parent, []).append(host_row.host)
	rows = [found[name] for name in names if name in found]
	labels = _host_display_names(host for row_hosts in hosts.values() for host in row_hosts)
	titles = {
		event.name: event.title
		for event in frappe.db.get_values(
			"Scheduler Event Type", {"name": ("in", list({row.event_type for row in rows}) or [""])}, ["name", "title"], as_dict=True
		)
	}
	zone = window["zone"]
	lines = [CSV_COLUMNS]
	for row in rows:
		local = _tz.utc_to_local(row.start_utc, zone)
		lines.append(
			(
				row.name,
				titles.get(row.event_type, row.event_type),
				"; ".join(labels.get(host, host) for host in hosts.get(row.name, [])),
				row.invitee_name,
				row.invitee_email,
				_tz.iso_z(row.start_utc),
				local.strftime("%Y-%m-%d %H:%M ") + getattr(zone, "key", str(zone)),
				row.status,
				"Yes" if row.no_show or row.status == "No-show" else "No",
				_tz.iso_z(row.created_at_utc) if row.created_at_utc else "",
				row.cancel_reason or "",
			)
		)
	frappe.response["type"] = "download"
	frappe.response["filename"] = f"bookings-{window['first'].isoformat()}-to-{window['last'].isoformat()}.csv"
	# Frappe's build_csv_response writes no byte order mark, and without one Excel reads UTF-8 names as mojibake
	# a cell that starts with = + - @ is escaped: Frappe's CSV writer does it from 16.32 (compat.escape_formula)
	lines = [[escape_formula(cell) for cell in line] for line in lines]
	frappe.response["filecontent"] = ("\ufeff" + to_csv(lines)).encode("utf-8")
	frappe.response["content_type"] = "text/csv; charset=utf-8"


# -- no-show ----------------------------------------------------------------------------------------------


def _no_show_state(doc) -> dict:
	return {
		"uid": doc.name,
		"no_show": bool(doc.no_show),
		"no_show_at": _tz.iso_z(doc.no_show_at_utc) if doc.no_show_at_utc else "",
		"no_show_by": doc.no_show_marked_by or "",
	}


@frappe.whitelist(methods=["POST"])
def set_no_show(uid: str, no_show: bool = True):
	"""Mark a past Confirmed (or Completed) booking as a no-show, or undo it. The caller needs read access to the
	booking: its host, the manager of its team, or an admin."""
	require_role()
	doc = _load_booking(uid)
	want = frappe.parse_json(no_show) if isinstance(no_show, str) else no_show
	want = bool(int(want)) if isinstance(want, (int, str)) else bool(want)
	now = utcnow()
	if bool(doc.no_show) == want:
		return _no_show_state(doc)
	if want:
		if doc.status not in ("Confirmed", "Completed"):
			invalid(frappe._("Only a confirmed meeting can be marked as a no-show."), ["status"])
		if doc.end_utc > now:
			invalid(frappe._("This meeting has not ended yet, so it cannot be marked as a no-show."), ["end"])
		doc.no_show = 1
		doc.no_show_marked_by = frappe.session.user
		doc.no_show_at_utc = now
		history.set_entry(doc, "no_show_marked", from_start=doc.start_utc)
	else:
		doc.no_show = 0
		doc.no_show_marked_by = None
		doc.no_show_at_utc = None
		history.set_entry(doc, "no_show_cleared", from_start=doc.start_utc)
	doc.flags.ignore_permissions = True  # hosts have read-only DocType rights (plan 2.4); `_load_booking` checked read
	doc.save(ignore_version=False)
	return _no_show_state(doc)

