"""Slot engine, read path (plan §2.6 "Slots"): which start times may an invitee pick?

No lock is taken here. The booking engine (T-13) calls `find_slot` again inside its lock with
`for_update=True` so the booking reads are locking reads.

Public functions
- get_month_slots(event_type, month, exclude_booking=None, now=None) -> [{start, seats_left?}]
- compute_slots(event_type, range_start, range_end, ...) -> [Slot dicts with free hosts]
- find_slot(event_type, start_utc, ...) -> Slot dict or None (one start, for the booking recheck)
All datetimes are naive UTC.
"""

from __future__ import annotations

import re
from bisect import bisect_right
from datetime import UTC, datetime, timedelta

import frappe

from benchpress_scheduler.engine import availability as _av
from benchpress_scheduler.engine import limits as _lim
from benchpress_scheduler.engine import tz as _tz

MAX_STEP_MINUTES = 30
MIN_STEP_MINUTES = 5
MONTH_MARGIN = timedelta(hours=14)  # so a month page is complete in every invitee zone (UTC-12..+14)
LOOKAROUND = timedelta(days=8)  # bookings that can matter to a weekly limit
MAX_BOOKING_SPAN = timedelta(days=2)  # no booking is longer (an event type lasts 12 hours at most)
MONTH_RE = re.compile(r"^(\d{4})-(0[1-9]|1[0-2])$")


class _Busy:
	"""Sorted, merged busy intervals with an overlap test."""

	def __init__(self, spans):
		merged: list[list[datetime]] = []
		for a, b in sorted(spans):
			if merged and a <= merged[-1][1]:
				merged[-1][1] = max(merged[-1][1], b)
			else:
				merged.append([a, b])
		self.starts = [m[0] for m in merged]
		self.ends = [m[1] for m in merged]

	def overlaps(self, lo: datetime, hi: datetime) -> bool:
		i = bisect_right(self.ends, lo)  # first interval ending after lo
		return i < len(self.starts) and self.starts[i] < hi


def utcnow() -> datetime:
	return datetime.now(UTC).replace(tzinfo=None)


def month_range(month: str) -> tuple[datetime, datetime]:
	"""'2027-03' to (first instant of March UTC - 14 h, first instant of April UTC + 14 h)."""
	m = MONTH_RE.match(month or "")
	if not m:
		raise ValueError("month must be YYYY-MM")
	year, mon = int(m.group(1)), int(m.group(2))
	first = datetime(year, mon, 1)
	nxt = datetime(year + (mon == 12), 1 if mon == 12 else mon + 1, 1)
	return first - MONTH_MARGIN, nxt + MONTH_MARGIN


def step_for(duration_minutes: int) -> timedelta:
	return timedelta(minutes=max(MIN_STEP_MINUTES, min(int(duration_minutes), MAX_STEP_MINUTES)))


# ---------------------------------------------------------------------------------------- loading
def _external_busy(hosts: list[str], lo: datetime, hi: datetime) -> dict:
	"""Busy blocks from connected calendars. Never raises; nothing connected means {}."""
	try:
		from benchpress_scheduler.integrations.busy import get_busy
	except Exception:  # module not built yet, or its imports failed
		return {}
	try:
		return get_busy(hosts, lo, hi) or {}
	except Exception as exc:
		try:
			from benchpress_scheduler.integrations.base import log_error_redacted

			log_error_redacted("Scheduler: external busy lookup failed", exc)
		except Exception:
			pass
		return {}


def _event_hosts(ev) -> list[tuple[str, str]]:
	"""[(host, 'fixed'|'rotating')] for the event type."""
	if ev.kind in ("One-on-one", "Group") or ev.owner_kind == "Host" and not ev.get("hosts"):
		return [(ev.host, "fixed")] if ev.host else []
	rows = []
	for r in ev.get("hosts") or []:
		rows.append((r.host, "rotating" if (r.role or "Fixed") == "Rotating" else "fixed"))
	if ev.kind == "Collective":
		rows = [(h, "fixed") for h, _ in rows]
	return rows


def signed_in_users(users) -> set:
	"""The users of `users` that are enabled. A host whose Frappe user is disabled takes no bookings (R-07)."""
	users = [u for u in users if u]
	return set(frappe.get_all("User", filters={"name": ("in", users), "enabled": 1}, pluck="name")) if users else set()


def load_schedules(names) -> dict[str, dict | None]:
	"""{schedule: schedule data} for many schedules in three queries: a round robin type asks for every rotating
	host's schedule on each slots request. A schedule that is gone maps to None: no hours, not an error."""
	names = sorted(set(names))
	if not names:
		return {}
	schedules: dict[str, dict | None] = dict.fromkeys(names)
	heads = frappe.get_all("Scheduler Schedule", filters={"name": ("in", names)}, fields=["name", "timezone"])
	if not heads:
		return schedules
	child_filters = {"parent": ("in", [head.name for head in heads]), "parenttype": "Scheduler Schedule"}
	hours: dict[str, list] = {}
	for row in frappe.get_all(
		"Scheduler Schedule Hours", filters=child_filters, fields=["parent", "weekday", "start_time", "end_time"], order_by="idx asc"
	):
		hours.setdefault(row.parent, []).append(row)
	overrides: dict[str, list] = {}
	for row in frappe.get_all(
		"Scheduler Date Override",
		filters=child_filters,
		fields=["parent", "date_from", "date_to", "is_unavailable", "start_time", "end_time"],
		order_by="idx asc",
	):
		overrides.setdefault(row.parent, []).append(row)
	for head in heads:
		schedules[head.name] = _av.schedule_data(
			{"timezone": head.timezone, "hours": hours.get(head.name, []), "overrides": overrides.get(head.name, [])}
		)
	return schedules


def _load_bookings(hosts, lo, hi, exclude, for_update):
	"""Active bookings of `hosts` that overlap [lo, hi).

	The host row carries the booking's start, so MariaDB reads only the window through the (host, start) index
	instead of every booking the host ever had (P-05). A host row without a start (written before that column
	existed and not yet filled by the patch) is always read: the booking's own times decide, as before."""
	B = frappe.qb.DocType("Scheduler Booking")
	H = frappe.qb.DocType("Scheduler Booking Host")
	q = (
		frappe.qb.from_(H)
		.join(B)
		.on((H.parent == B.name) & (H.parenttype == "Scheduler Booking"))
		.select(B.name, B.event_type, B.start_utc, B.end_utc, B.buffer_before_min, B.buffer_after_min, H.host)
		.where(H.host.isin(list(hosts)))
		.where(H.booking_start_utc.isnull() | ((H.booking_start_utc < hi) & (H.booking_start_utc > lo - MAX_BOOKING_SPAN)))
		.where(B.status.isin(list(_lim.ACTIVE)))
		.where(B.start_utc < hi)
		.where(B.end_utc > lo)
	)
	if exclude:
		q = q.where(B.name != exclude)
	if for_update:
		q = q.for_update()
	return q.run(as_dict=True)


class _Ctx:
	"""Everything one computation needs, loaded once."""

	def __init__(self, ev, range_start, range_end, exclude, now, for_update, use_external):
		self.ev = ev
		self.now = now
		self.duration = timedelta(minutes=int(ev.duration_minutes))
		self.step = step_for(ev.duration_minutes)
		self.bb = int(ev.buffer_before_min or 0)
		self.ba = int(ev.buffer_after_min or 0)
		self.is_group = ev.kind == "Group"
		settings = frappe.get_cached_doc("Scheduler Settings")
		self.week_start = settings.week_start or "Monday"
		self.default_window = int(settings.default_window_days or 30)
		self.hosts = _event_hosts(ev)
		names = [h for h, _r in self.hosts]
		rows = (
			frappe.get_all(
				"Scheduler Host",
				filters={"name": ("in", names)},
				fields=["name", "is_active", "timezone", "default_schedule", "user"],
			)
			if names
			else []
		)
		enabled = signed_in_users([r.user for r in rows])
		for r in rows:
			r.user_enabled = r.user in enabled  # R-07: a disabled Frappe user is a host who has left
		self.host_info = {r.name: r for r in rows}
		# R-08: a booking being moved keeps its own hosts even when an admin switched them off since
		self.keep = (
			set(frappe.get_all("Scheduler Booking Host", filters={"parent": exclude, "parenttype": "Scheduler Booking"}, pluck="host"))
			if exclude
			else set()
		)
		wanted = {ev.schedule or (self.host_info[host].default_schedule if host in self.host_info else None) for host in names}
		self.schedules: dict[str, dict | None] = load_schedules([schedule for schedule in wanted if schedule])
		lo, hi = range_start - LOOKAROUND, range_end + LOOKAROUND
		self.bookings: dict[str, list] = {h: [] for h in names}
		if names:
			for r in _load_bookings(names, lo, hi, exclude, for_update):
				self.bookings[r.host].append(r)
		self.external: dict[str, list] = {}
		if use_external and names:
			raw = _external_busy(names, range_start - timedelta(hours=4), range_end + timedelta(hours=4))
			for h, spans in raw.items():
				self.external[h] = [(_tz.to_dt(a), _tz.to_dt(b)) for a, b in spans or ()]

	def schedule_of(self, host: str):
		info = self.host_info.get(host)
		if not info or not info.user_enabled:
			return None
		if not info.is_active and host not in self.keep:
			return None
		return self.schedules.get(self.ev.schedule or info.default_schedule)


def _host_free(ctx: _Ctx, host: str, range_start: datetime, range_end: datetime) -> dict:
	"""{start: (end, seats_left|None)} for one host, all rules applied."""
	ev = ctx.ev
	sched = ctx.schedule_of(host)
	if not sched:
		return {}
	tz = _tz.zone(sched["timezone"])
	spans = list(ctx.external.get(host, ()))
	if ctx.is_group and spans:
		# a Group session's own calendar event (written by the first seat's calendar job) is not a conflict
		own = {(_tz.to_dt(b.start_utc), _tz.to_dt(b.end_utc)) for b in ctx.bookings.get(host, ()) if b.event_type == ev.name}
		spans = [sp for sp in spans if (sp[0], sp[1]) not in own]
	same: list[tuple[datetime, datetime, datetime]] = []  # (its start, lo, hi) of this type's bookings
	counter = _lim.LimitCounter(tz, ctx.week_start)
	seat_count: dict[datetime, int] = {}
	for b in ctx.bookings.get(host, ()):
		bs, be = _tz.to_dt(b.start_utc), _tz.to_dt(b.end_utc)
		if b.event_type == ev.name:
			# a type's own bookings follow the type's current buffers, never less than their own
			bb, ba = max(int(b.buffer_before_min or 0), ctx.bb), max(int(b.buffer_after_min or 0), ctx.ba)
			counter.add(bs, ("s", bs) if ctx.is_group else ("b", b.name))
			if ctx.is_group:
				seat_count[bs] = seat_count.get(bs, 0) + 1
				same.append((bs, bs - timedelta(minutes=bb), be + timedelta(minutes=ba)))
				continue
		else:
			bb, ba = int(b.buffer_before_min or 0), int(b.buffer_after_min or 0)
		spans.append((bs - timedelta(minutes=bb), be + timedelta(minutes=ba)))
	busy = _Busy(spans)

	first_day = _tz.local_date(range_start, tz) - timedelta(days=1)
	last_day = _tz.local_date(range_end, tz) + timedelta(days=1)
	window_days = ev.window_days if (ev.window_days or 0) > 0 else ctx.default_window
	last_ok = _lim.window_last_date(ctx.now, tz, window_days)
	earliest = _lim.earliest_start(ctx.now, ev.min_notice_minutes)
	max_day, max_week = int(ev.max_per_day or 0), int(ev.max_per_week or 0)
	bbd, bad = timedelta(minutes=ctx.bb), timedelta(minutes=ctx.ba)

	out: dict[datetime, tuple] = {}
	for start, end in _av.window_starts(sched, first_day, min(last_day, last_ok + timedelta(days=1)), ctx.duration, ctx.step):
		if start < range_start or start >= range_end or start < earliest:
			continue
		day = _tz.local_date(start, tz)
		if day > last_ok:
			continue
		lo, hi = start - bbd, end + bad
		seats_left = None
		if ctx.is_group:
			taken = seat_count.get(start, 0)
			seats_left = int(ev.seats or 1) - taken
			if seats_left <= 0:
				continue
			if any(s != start and slo < hi and shi > lo for s, slo, shi in same):
				continue
			if not counter.allows(day, max_day, max_week, joins_existing=("s", start) if taken else None):
				continue
		elif not counter.allows(day, max_day, max_week):
			continue
		if busy.overlaps(lo, hi):
			continue
		out[start] = (end, seats_left)
	return out


def compute_slots(
	event_type,
	range_start: datetime,
	range_end: datetime,
	*,
	exclude_booking: str | None = None,
	now: datetime | None = None,
	for_update: bool = False,
	use_external: bool = True,
) -> list[dict]:
	"""Free starts in [range_start, range_end): [{start, end, hosts, seats_left}] sorted by start.

	`hosts` lists the hosts free for that slot (one for one-on-one and group, all for collective,
	the fixed hosts plus the free rotating ones for round robin).

	`exclude_booking` means "slots to move this booking to": the event type may be turned off and the booking's own
	hosts may be switched off (R-08). A host whose Frappe user is disabled never gets a slot (R-07).
	"""
	ev = frappe.get_doc("Scheduler Event Type", event_type) if isinstance(event_type, str) else event_type
	if not ev.is_active and not exclude_booking:
		return []  # R-08: an event type turned off takes no new bookings, but its bookings can still be moved
	range_start, range_end = _tz.naive_utc(range_start), _tz.naive_utc(range_end)
	ctx = _Ctx(ev, range_start, range_end, exclude_booking, _tz.naive_utc(now) if now else utcnow(), for_update, use_external)
	if not ctx.hosts:
		return []
	free = {h: _host_free(ctx, h, range_start, range_end) for h, _r in ctx.hosts}
	fixed = [h for h, r in ctx.hosts if r == "fixed"]
	rotating = [h for h, r in ctx.hosts if r == "rotating"]

	starts: set | None = None
	for h in fixed:
		keys = set(free[h])
		starts = keys if starts is None else starts & keys
	if rotating:
		union: set = set()
		for h in rotating:
			union |= set(free[h])
		starts = union if starts is None else starts & union
	out = []
	for s in sorted(starts or ()):
		hosts = list(fixed) + [h for h in rotating if s in free[h]]
		first = free[hosts[0]][s]
		out.append({"start": s, "end": first[0], "hosts": hosts, "seats_left": first[1]})
	return out


def find_slot(event_type, start_utc: datetime, **kw) -> dict | None:
	"""The slot starting exactly at `start_utc`, or None when it is not (or no longer) offered."""
	start = _tz.naive_utc(start_utc)
	for s in compute_slots(event_type, start, start + timedelta(seconds=1), **kw):
		if s["start"] == start:
			return s
	return None


def get_month_slots(event_type, month: str, *, exclude_booking: str | None = None, now: datetime | None = None) -> list[dict]:
	"""[{start: '2027-03-28T09:30:00Z', seats_left?}] for the month plus 14 hours on each side.

	Nothing else leaves the engine: no host, no booking, no end time (G5).
	"""
	lo, hi = month_range(month)
	ev = frappe.get_doc("Scheduler Event Type", event_type) if isinstance(event_type, str) else event_type
	show = ev.kind == "Group" and ev.show_seats_left
	out = []
	for s in compute_slots(ev, lo, hi, exclude_booking=exclude_booking, now=now):
		item = {"start": _tz.iso_z(s["start"])}
		if show and s["seats_left"] is not None:
			item["seats_left"] = s["seats_left"]
		out.append(item)
	return out
