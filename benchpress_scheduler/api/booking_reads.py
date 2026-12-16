"""Booking reads for the host and admin screens, in frappe.qb, sized for a million bookings
(docs/qa/scale-perf-design.md).

Who may read which booking is `permissions.booking_reach`. MariaDB cannot use an index for its "on this host OR of
these event types", so the reach is read as branches that never overlap, each one indexed query: lists merge the
branches, counts and sums add them up. A list reads in index order and stops after one page; pages go at most
MAX_OFFSET rows deep and counts stop at COUNT_CAP, as Frappe's list view stops at 1,000 ("1,000+"). Frappe's User
Permissions on the booking's link fields are applied to every branch, as `get_list` applies them."""

from __future__ import annotations

import heapq
import time
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import datetime

import frappe
from frappe.query_builder import Order
from frappe.query_builder.functions import Coalesce, Count
from pypika.terms import ExistsCriterion

from benchpress_scheduler.compat import execution_timeout
from benchpress_scheduler.engine.slots import MAX_BOOKING_SPAN

BOOKING = "Scheduler Booking"
BOOKING_HOST = "Scheduler Booking Host"
# setup/install.py COMPOSITE_INDEXES. Within one status, the list order; and every column the dashboard counts and the
# reports read, so those scans never leave the index.
STATUS_INDEX = "status_start_utc_end_utc_no_show_event_type_index"
EVENT_INDEX = "event_type_start_utc_index"
HOST_INDEX = "host_booking_start_utc_index"
COUNT_CAP = 10_000
MAX_OFFSET = COUNT_CAP
SEARCH_SECONDS = 5  # a substring search walks rows one by one
COUNT_SECONDS = 1  # as Frappe's list view count (`max_statement_time=1`)
LIST_CAP = 5000  # host and event type lists return every row up to this many (the target is 1,000 and 2,000)
SHORT_LIST = 50  # up to this many event types or hosts, their own index ranges beat one scan of the status index
INDEX_CHECK_SECONDS = 300
MISSING_INDEX_ERROR = 1176  # ER_KEY_DOES_NOT_EXITS: a FORCE INDEX that names an index that is gone


@dataclass(frozen=True)
class Branch:
	"""One indexed slice of the caller's reach. `host`: walk this host's rows (else the booking table);
	`also_hosts`: the booking must also have a row for each of these hosts; `events_in` / `events_not_in`: event
	types the booking must (not) be of; `limits`: User Permissions, as (field, allowed values, strict)."""

	host: str | None = None
	also_hosts: tuple = ()
	events_in: tuple = ()
	events_not_in: tuple = ()
	limits: tuple = ()


@dataclass(frozen=True)
class Filters:
	"""What a list, count or sum asks for. Times are naive UTC; `start_before` is exclusive, `ended_by` inclusive.
	`event_types` None means any; an empty tuple means none."""

	statuses: tuple = ()
	start_from: datetime | None = None
	start_before: datetime | None = None
	ended_after: datetime | None = None
	ended_by: datetime | None = None
	event_type: str | None = None
	event_types: tuple | None = None
	search: str | None = None
	not_no_show: bool = False


# -- reach ----------------------------------------------------------------------------------------------------


def branches(reach: dict | None, host: str | None = None, user: str | None = None) -> list[Branch]:
	"""The reach (`permissions.booking_reach`), narrowed to the bookings `host` is on when given, as branches that never
	overlap. Each carries the user's User Permissions."""
	host = host or None
	limits = user_permission_limits(user)
	if reach is None:
		return [Branch(host=host, limits=limits)]
	me, events = reach["me"], tuple(reach["events"] or ())
	if not me:
		return []
	if host in (None, me):
		own = Branch(host=me, events_not_in=events, limits=limits)
	else:
		own = Branch(host=host, also_hosts=(me,), events_not_in=events, limits=limits)
	if not events:
		return [own]
	return [own, Branch(host=host, events_in=events, limits=limits)]


def user_permission_limits(user: str | None = None) -> tuple:
	"""Frappe's User Permissions on the booking's link fields, the rule `get_list` applies: ((field, allowed, strict)).
	Empty for a user who has none."""
	user = user or frappe.session.user
	if user == "Administrator":
		return ()
	from frappe.core.doctype.user_permission.user_permission import get_user_permissions

	granted = get_user_permissions(user)
	if not granted:
		return ()
	strict = bool(frappe.get_system_settings("apply_strict_user_permissions"))
	limits = []
	for field in frappe.get_meta(BOOKING).get_link_fields():
		if field.ignore_user_permissions or field.options not in granted:
			continue
		allowed = tuple(
			sorted(
				grant.get("doc")
				for grant in granted[field.options]
				if not grant.get("applicable_for") or grant.get("applicable_for") == BOOKING
			)
		)
		if allowed:
			limits.append((field.fieldname, allowed, strict))
	return tuple(limits)


# -- index hints ----------------------------------------------------------------------------------------------

_index_seen: dict = {}


def index_exists(doctype: str, index: str) -> bool:
	"""Whether a hint may name this index: MariaDB only, checked again every INDEX_CHECK_SECONDS."""
	if frappe.db.db_type != "mariadb":
		return False
	key = (frappe.local.site, doctype, index)
	seen = _index_seen.get(key)
	if seen is None or time.monotonic() - seen[1] > INDEX_CHECK_SECONDS:
		seen = (bool(frappe.db.has_index(f"tab{doctype}", index)), time.monotonic())
		_index_seen[key] = seen
	return seen[0]


def forget_indexes() -> None:
	_index_seen.clear()


def pick_index(branch: Branch, filters: Filters, statuses: tuple) -> tuple[str, str] | None:
	"""(doctype, index) a piece reads through, or None to let MariaDB choose.

	A host's branch walks the host rows in time order. One event type, or a short list of them, reads its own
	(event_type, start) ranges. Otherwise one status reads one range of the status index."""
	if branch.host:
		return BOOKING_HOST, HOST_INDEX
	if filters.event_type or (filters.event_types is not None and len(filters.event_types) <= SHORT_LIST):
		return BOOKING, EVENT_INDEX
	if statuses:
		return BOOKING, STATUS_INDEX
	return None


def tables():
	return frappe.qb.DocType(BOOKING), frappe.qb.DocType(BOOKING_HOST)


def source(branch: Branch, filters: Filters, statuses: tuple, hints: bool):
	"""(query, booking table, host row table) of one piece, filtered, without a select."""
	booking, booking_host = tables()
	index = pick_index(branch, filters, statuses) if hints else None
	driver = booking_host if branch.host else booking

	query = frappe.qb.from_(driver)
	if index and index_exists(*index):
		query = query.force_index(index[1])
	if branch.host:
		query = query.join(booking).on(booking.name == booking_host.parent)
	return where(query, branch, filters, booking, booking_host, statuses), booking, booking_host


def run(build, **run_args):
	"""Build a query with index hints and run it; if a hinted index has gone (dropped since it was checked), forget
	what is known and run it again without hints. Every statement keeps to the deadline of `within_time`."""
	try:
		return run_in_time(build(True), run_args)
	except Exception as error:
		if not (getattr(error, "args", None) and error.args[0] == MISSING_INDEX_ERROR):
			raise
		forget_indexes()
		return run_in_time(build(False), run_args)


def run_in_time(query, run_args: dict):
	"""Run a query; under a deadline, with only the time left (`SET STATEMENT ... FOR`, as Frappe's list count)."""
	deadline = frappe.local.flags.get("booking_read_deadline")
	if not deadline:
		return query.run(**run_args)
	remaining = deadline - time.monotonic()
	if remaining <= 0:
		raise frappe.QueryTimeoutError("booking read deadline passed")
	if frappe.db.db_type != "mariadb":
		with execution_timeout(remaining):
			return query.run(**run_args)
	sql, params = query.walk()
	return frappe.db.sql(f"SET STATEMENT max_statement_time={remaining:.3f} FOR {sql}", params, **run_args)


@contextmanager
def deadline_in(seconds: float):
	"""Every booking read inside gets only the time left of `seconds` in all (the pattern of integrations/busy.py)."""
	flags = frappe.local.flags
	previous = flags.get("booking_read_deadline")
	mine = time.monotonic() + seconds
	flags.booking_read_deadline = min(previous, mine) if previous else mine
	try:
		yield
	finally:
		flags.booking_read_deadline = previous


def within_time(seconds: float, function, *args, **kwargs):
	"""Run `function` with a deadline of `seconds` for all its booking reads together. None when the deadline cut it
	off (a statement timeout, as `frappe.desk.reportview.get_count` tells it from a real error)."""
	try:
		with deadline_in(seconds):
			return function(*args, **kwargs)
	except Exception as error:
		if isinstance(error, frappe.QueryTimeoutError) or frappe.db.is_statement_timeout(error):
			return None
		raise


# -- conditions -----------------------------------------------------------------------------------------------


def start_range(filters: Filters) -> tuple[datetime | None, datetime | None]:
	"""The start range the filters imply. A booking ends after it starts and lasts at most MAX_BOOKING_SPAN (the
	booking enforces both), so "ended after x" means "started after x minus the span" and "ended by x" means "started
	before x": an index range either way."""
	start_from, start_before = filters.start_from, filters.start_before
	if filters.ended_after is not None:
		earliest = filters.ended_after - MAX_BOOKING_SPAN
		start_from = earliest if start_from is None else max(start_from, earliest)
	if filters.ended_by is not None:
		start_before = filters.ended_by if start_before is None else min(start_before, filters.ended_by)
	return start_from, start_before


def host_rows_in_window(query, booking_host, start_from, start_before):
	if start_from is not None:
		query = query.where(booking_host.booking_start_utc >= start_from)
	if start_before is not None:
		query = query.where(booking_host.booking_start_utc < start_before)
	return query


def has_host_row(booking, host: str, alias: str):
	other = frappe.qb.DocType(BOOKING_HOST).as_(alias)
	return ExistsCriterion(
		frappe.qb.from_(other)
		.select(other.name)
		.where(other.parent == booking.name)
		.where(other.parenttype == BOOKING)
		.where(other.host == host)
	)


def where(query, branch: Branch, filters: Filters, booking, booking_host, statuses: tuple):
	start_from, start_before = start_range(filters)
	if branch.host:
		query = query.where(booking_host.host == branch.host).where(booking_host.parenttype == BOOKING)
		query = host_rows_in_window(query, booking_host, start_from, start_before)
	for position, other in enumerate(branch.also_hosts):
		query = query.where(has_host_row(booking, other, f"also_host_{position}"))
	if branch.events_in:
		query = query.where(booking.event_type.isin(list(branch.events_in)))
	if branch.events_not_in:
		query = query.where(booking.event_type.notin(list(branch.events_not_in)))
	for field, allowed, strict in branch.limits:
		column = booking[field]
		allowed_rows = column.isin(list(allowed))
		query = query.where(allowed_rows if strict else (allowed_rows | column.isnull() | (column == "")))
	if statuses:
		query = query.where(booking.status == statuses[0]) if len(statuses) == 1 else query.where(booking.status.isin(list(statuses)))
	if start_from is not None:
		query = query.where(booking.start_utc >= start_from)
	if start_before is not None:
		query = query.where(booking.start_utc < start_before)
	if filters.ended_after is not None:
		query = query.where(booking.end_utc > filters.ended_after)
	if filters.ended_by is not None:
		query = query.where(booking.end_utc <= filters.ended_by)
	if filters.event_type:
		query = query.where(booking.event_type == filters.event_type)
	if filters.event_types is not None:
		query = query.where(booking.event_type.isin(list(filters.event_types) or [""]))
	if filters.not_no_show:
		query = query.where(Coalesce(booking.no_show, 0) != 1)
	if filters.search:
		pattern = f"%{filters.search}%"
		query = query.where(booking.invitee_name.like(pattern) | booking.invitee_email.like(pattern))
	return query


def pieces(branch: Branch, filters: Filters) -> list[tuple[Branch, tuple]]:
	"""The (branch, statuses) queries of one branch. Over the whole workspace each status is its own ordered range of
	the status index; a host's branch or one event type reads its own index and checks the status per row."""
	statuses = tuple(filters.statuses)
	if branch.host or filters.event_type or not statuses:
		return [(branch, statuses)]
	return [(branch, (status,)) for status in statuses]


def for_pending(branch: Branch, filters: Filters) -> Branch:
	"""Pending is a small, short-lived set: walk it from the status index and check the host rows, rather than walk
	every row a host ever had."""
	if branch.host and tuple(filters.statuses) == ("Pending",):
		return replace(branch, host=None, also_hosts=(branch.host, *branch.also_hosts))
	return branch


# -- lists ----------------------------------------------------------------------------------------------------


def ordered(branch: Branch, filters: Filters, statuses: tuple, newest_first: bool, limit: int) -> list[tuple]:
	"""(start_utc, name) of one piece, in list order, at most `limit` rows. The order is the index order, so MariaDB
	stops after `limit` rows instead of sorting the range."""
	order = Order.desc if newest_first else Order.asc

	def build(hints: bool):
		query, booking, booking_host = source(branch, filters, statuses, hints)
		query = query.select(booking.start_utc, booking.name)
		if branch.host:
			columns = (booking_host.booking_start_utc, booking_host.name)
		elif filters.event_type or len(statuses) != 1:
			columns = (booking.start_utc, booking.name)
		else:
			columns = (booking.start_utc, booking.end_utc, booking.no_show, booking.event_type, booking.name)
		for column in columns:
			query = query.orderby(column, order=order)
		return query.limit(limit)

	return [tuple(row) for row in run(build)]


def page_names(reach, host, filters: Filters, *, newest_first: bool, offset: int, length: int) -> list[str]:
	"""Booking names of one page of a list, in list order (start time, then a fixed order within one start)."""
	wanted = offset + length
	streams = []
	for branch in branches(reach, host):
		branch = for_pending(branch, filters)
		for piece, statuses in pieces(branch, filters):
			streams.append(ordered(piece, filters, statuses, newest_first, wanted))
	merged = heapq.merge(*streams, key=lambda row: row[0], reverse=newest_first)
	names = []
	for position, (_start, name) in enumerate(merged):
		if position >= wanted:
			break
		if position >= offset:
			names.append(name)
	return names


_CAP = object()


def count(reach, host, filters: Filters, cap=_CAP) -> tuple[int, bool]:
	"""(bookings, capped). With a cap (COUNT_CAP unless given) each piece counts at most cap + 1 rows, a LIMIT
	subquery as Frappe's list view count, and the answer is (cap, True) when there are more. `cap=None` counts
	exactly: for bounded periods only."""
	cap = COUNT_CAP if cap is _CAP else cap
	total = 0
	for branch in branches(reach, host):
		branch = for_pending(branch, filters)
		for piece, statuses in pieces(branch, filters):

			def build(hints: bool, piece=piece, statuses=statuses, left=None if cap is None else cap + 1 - min(total, cap)):
				query, booking, _booking_host = source(piece, filters, statuses, hints)
				if left is None:
					return query.select(Count("*"))
				return frappe.qb.from_(query.select(booking.name).limit(left)).select(Count("*"))

			total += int(run(build)[0][0] or 0)
			if cap is not None and total > cap:
				return cap, True
	return total, False


# -- sums (reports, dashboard, upcoming counts) ---------------------------------------------------------------


def aggregate(reach, host, filters: Filters, select, group=None) -> list:
	"""`select(booking)` (qb terms) over every branch, grouped by `group(booking)` when given. Branches never
	overlap, so the caller adds rows of the same group up. Over the whole workspace it reads the status index only;
	with an event type, or `filters.event_types` of up to SHORT_LIST, their own (event_type, start) ranges."""
	rows = []
	statuses = tuple(filters.statuses)
	for branch in branches(reach, host):

		def build(hints: bool, branch=branch):
			query, booking, _booking_host = source(branch, filters, statuses, hints)
			grouping = list(group(booking) if group else [])
			query = query.select(*grouping, *select(booking))
			return query.groupby(*grouping) if grouping else query

		rows.extend(run(build, as_dict=True))
	return rows


def aggregate_by_host(reach, host, filters: Filters, select, hosts: tuple | None = None) -> list:
	"""`select(booking)` per host row of the bookings of every branch, grouped by that host: a collective booking
	counts for each of its hosts (a host is on a booking once: the booking validates it). The host rows are reached
	through the (parent, host) index.

	`hosts` (the whole workspace only): just these hosts' rows, through their own (host, start) index, cheaper than
	walking every booking of the period when the list is short."""
	statuses = tuple(filters.statuses)
	if hosts is not None:

		def build_for_hosts(hints: bool):
			booking, booking_host = tables()
			query = frappe.qb.from_(booking_host)
			if hints and index_exists(BOOKING_HOST, HOST_INDEX):
				query = query.force_index(HOST_INDEX)
			query = query.join(booking).on(booking.name == booking_host.parent)
			query = query.where(booking_host.host.isin(list(hosts) or [""])).where(booking_host.parenttype == BOOKING)
			query = host_rows_in_window(query, booking_host, *start_range(filters))
			query = where(query, Branch(limits=user_permission_limits()), filters, booking, booking_host, statuses)
			return query.select(booking_host.host.as_("host"), *select(booking)).groupby(booking_host.host)

		return run(build_for_hosts, as_dict=True)
	rows = []
	for branch in branches(reach, host):

		def build(hints: bool, branch=branch):
			query, booking, _booking_host = source(branch, filters, statuses, hints)
			host_row = frappe.qb.DocType(BOOKING_HOST).as_("host_row")
			query = query.join(host_row).on(host_row.parent == booking.name)
			return query.select(host_row.host.as_("host"), *select(booking)).groupby(host_row.host)

		rows.extend(run(build, as_dict=True))
	return rows
