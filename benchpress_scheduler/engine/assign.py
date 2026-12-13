"""Who gets a round robin meeting: assignment rules, then the event type's own method (assignment rules plan §2, §4).

The method is copied from Frappe's Assignment Rule (frappe/automation/doctype/assignment_rule/assignment_rule.py,
Frappe 16): `get_user_round_robin` (the user after `last_user`, the first one when there is no pointer, the
pointer is the last one, or the pointer is no longer in the list), `get_user_load_balancing` (the fewest open
items, list order breaks ties: Python's sort is stable), `apply` (enabled rules by `priority desc`, a rule is
skipped on a day that is not one of its `assignment_days`, the first rule that assigns someone wins) and
`db_set("last_user", user)` after every assignment. Nothing from `frappe.automation` is imported: a scheduler
has to respect what Frappe's version does not know about, so the copy differs in exactly these points (plan §2):

1. Availability. Only hosts free at the time the invitee picked can get the meeting. Round robin walks the list
   from the one after the pointer and takes the first free host (a busy host is skipped and gets no catch-up
   turn: the pointer moves to whoever got the meeting); load balancing takes the free host with the fewest.
2. Open = upcoming. Load balancing counts a host's upcoming meetings (status Pending or Confirmed, start still
   ahead) over every event type where the host is the one the booking belongs to (role Assigned, or Organizer
   for one-on-one, group and collective). The seats of one group session are one meeting.
3. Days are the weekday of the meeting in the workspace time zone (Scheduler Settings default time zone).
4. Fallback. A rule that does not fit, or whose hosts are all busy, passes to the next rule; after the last
   rule the event type's own method (`assignment_method`) runs over its rotating hosts in table order.
5. Reschedule keeps the host when they are free at the new time (`keep`); the pointers do not move then.

Locking (engine/booking.py). Before the lock: `rules_for(event_type)` (plain read). Right after the
Scheduler Host lock and before any other read: `lock_pointers(event_type, rule_names)`, one `FOR UPDATE` on the
event type row and one on the rule rows in name order, so the order is always hosts -> event type -> rules ->
bookings and two bookings cannot deadlock or both take the same pointer step. `pick_host` then reads the
pointers `FOR UPDATE` again and writes them with `frappe.db.set_value` in the same transaction.

Public
- round_robin(order, free, pointer) -> host | None          pure
- load_balancing(order, free, counts) -> host | None        pure
- answer_matches(answer, values) -> bool                    pure
- rules_for(event_type) -> [rule name]
- lock_pointers(event_type, rule_names) -> None
- pick_host(ev, free_rotating, *, start_utc, answers, uid, now, keep=None, rule_names=None)
  -> (host, rule | None, method | None)
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime

import frappe
from frappe.utils import get_weekday, unique

from benchpress_scheduler.engine import tz as _tz

RULE = "Scheduler Assignment Rule"
RULE_EVENT_TYPE = "Scheduler Assignment Rule Event Type"
RULE_DAY = "Scheduler Assignment Rule Day"
RULE_HOST = "Scheduler Assignment Rule Host"
EVENT = "Scheduler Event Type"
BOOKING = "Scheduler Booking"
BOOKING_HOST = "Scheduler Booking Host"
ROUND_ROBIN, LOAD_BALANCING = "Round Robin", "Load Balancing"
METHODS = (ROUND_ROBIN, LOAD_BALANCING)
OPEN_STATUSES = ("Pending", "Confirmed")
OWNING_ROLES = ("Assigned", "Organizer")


# ------------------------------------------------------------------------------------------- pure parts
def round_robin(order: Iterable[str], free: Iterable[str], pointer: str | None) -> str | None:
	"""Frappe's get_user_round_robin over the free hosts: start at the host after `pointer` (wrapping), or at the
	first host when there is no pointer or it is not in `order`, and take the first host who is free."""
	order = unique(filter(None, order))
	free = set(free or ())
	if not order:
		return None
	start = (order.index(pointer) + 1) % len(order) if pointer in order else 0
	for i in range(len(order)):
		host = order[(start + i) % len(order)]
		if host in free:
			return host
	return None


def load_balancing(order: Iterable[str], free: Iterable[str], counts: dict[str, int]) -> str | None:
	"""Frappe's get_user_load_balancing over the free hosts: the fewest open meetings; a stable sort, so the host
	higher in `order` wins a tie."""
	free = set(free or ())
	candidates = [h for h in unique(filter(None, order)) if h in free]
	if not candidates:
		return None
	return sorted(candidates, key=lambda h: int(counts.get(h) or 0))[0]


def _norm(value) -> str:
	return " ".join(str(value).split()).casefold()


def answer_matches(answer, values: Iterable[str]) -> bool:
	"""True when the invitee's answer is one of `values`, ignoring case and extra spaces. For a checkboxes
	question (a list) any chosen value that matches counts. No answer never matches."""
	wanted = {_norm(v) for v in values or () if _norm(v)}
	if not wanted or answer is None:
		return False
	if isinstance(answer, bool):
		answer = "Yes" if answer else "No"
	picked = answer if isinstance(answer, (list, tuple, set)) else [answer]
	return any(_norm(a) in wanted for a in picked if a is not None and not isinstance(a, (dict, list)))


def answer_lines(value) -> list[str]:
	return [line.strip() for line in str(value or "").splitlines() if line.strip()]


def meeting_weekday(start_utc: datetime, zone_name: str | None) -> str:
	"""The weekday name of a meeting starting at `start_utc` (naive UTC) in the zone `zone_name` (UTC if unknown)."""
	try:
		zone = _tz.zone(zone_name or "UTC")
	except Exception:
		zone = _tz.zone("UTC")
	return get_weekday(_tz.utc_to_local(_tz.naive_utc(start_utc), zone))


# ------------------------------------------------------------------------------------------------ reads
def workspace_zone() -> str:
	return frappe.get_cached_doc("Scheduler Settings").default_timezone or "UTC"


def rules_for(event_type: str) -> list[str]:
	"""Names of the enabled rules that list `event_type`. A plain read: call it BEFORE the booking lock."""
	if not event_type:
		return []
	R, E = frappe.qb.DocType(RULE), frappe.qb.DocType(RULE_EVENT_TYPE)
	rows = (
		frappe.qb.from_(R)
		.join(E)
		.on((E.parent == R.name) & (E.parenttype == RULE) & (E.parentfield == "event_types"))
		.select(R.name)
		.distinct()
		.where(E.event_type == event_type)
		.where(R.disabled == 0)
		.run()
	)
	return sorted({r[0] for r in rows})


def lock_pointers(event_type: str, rule_names: Iterable[str] = ()) -> None:
	"""Locking reads of the event type row and the rule rows (name order). Call right after the Scheduler Host
	lock: hosts -> event type -> rules is the only order anything takes these locks in."""
	frappe.db.get_value(EVENT, event_type, "rr_last_host", for_update=True)
	names = sorted(set(rule_names or ()))
	if names:
		R = frappe.qb.DocType(RULE)
		frappe.qb.from_(R).select(R.name).where(R.name.isin(names)).orderby(R.name).for_update().run()


def _load_rules(event_type: str, names: list[str]) -> list[dict]:
	"""The rules among `names` that are still enabled and still list `event_type`, with their pointer read
	FOR UPDATE, in Frappe's order: priority high to low, then title A to Z."""
	if not names:
		return []
	R = frappe.qb.DocType(RULE)
	rows = (
		frappe.qb.from_(R)
		.select(R.name, R.title, R.disabled, R.priority, R.rule, R.question_key, R.answer_values, R.last_host)
		.where(R.name.isin(names))
		.orderby(R.name)
		.for_update()
		.run(as_dict=True)
	)
	if not rows:
		return []
	found = [r.name for r in rows]

	def child(doctype, field, parentfield):
		C = frappe.qb.DocType(doctype)
		out: dict[str, list] = {}
		for r in (
			frappe.qb.from_(C)
			.select(C.parent, C[field])
			.where(C.parent.isin(found))
			.where(C.parenttype == RULE)
			.where(C.parentfield == parentfield)
			.orderby(C.parent)
			.orderby(C.idx)
			.run()
		):
			out.setdefault(r[0], []).append(r[1])
		return out

	events = child(RULE_EVENT_TYPE, "event_type", "event_types")
	days = child(RULE_DAY, "day", "days")
	hosts = child(RULE_HOST, "host", "hosts")
	rules = []
	for r in rows:
		if r.disabled or event_type not in events.get(r.name, []):
			continue
		rules.append(
			{
				"name": r.name,
				"title": r.title or "",
				"priority": int(r.priority or 0),
				"rule": r.rule,
				"question_key": (r.question_key or "").strip().lower(),
				"answer_values": answer_lines(r.answer_values),
				"days": [d for d in days.get(r.name, []) if d],
				"hosts": unique(filter(None, hosts.get(r.name, []))),
				"last_host": r.last_host,
			}
		)
	rules.sort(key=lambda r: (-r["priority"], (r["title"] or "").casefold(), r["name"]))
	return rules


def open_meeting_counts(hosts: Iterable[str], now: datetime) -> dict[str, int]:
	"""Upcoming meetings per host over every event type: bookings Pending or Confirmed that start after `now`,
	where the host is the one the booking belongs to (Assigned or Organizer). A group session counts once."""
	hosts = unique(filter(None, hosts))
	counts = {h: 0 for h in hosts}
	if not hosts:
		return counts
	B, H = frappe.qb.DocType(BOOKING), frappe.qb.DocType(BOOKING_HOST)
	rows = (
		frappe.qb.from_(B)
		.join(H)
		.on((H.parent == B.name) & (H.parenttype == BOOKING))
		.select(H.host, B.name, B.kind, B.session_key)
		.where(H.host.isin(hosts))
		.where(H.role.isin(list(OWNING_ROLES)))
		.where(B.status.isin(list(OPEN_STATUSES)))
		# P1 (scale test): the host row's own start drives the (host, booking_start_utc) index, so the count reads
		# only these hosts' upcoming rows instead of every upcoming booking of the workspace
		.where(H.booking_start_utc > _tz.naive_utc(now))
		.where(B.start_utc > _tz.naive_utc(now))
		.run(as_dict=True)
	)
	seen: dict[str, set] = {h: set() for h in hosts}
	for r in rows:
		meeting = ("session", r.session_key) if r.kind == "Group" and r.session_key else ("booking", r.name)
		seen.setdefault(r.host, set()).add(meeting)
	return {h: len(seen.get(h, ())) for h in hosts}


# ------------------------------------------------------------------------------------------------- pick
def _choose(method: str, order: list[str], free: set[str], pointer: str | None, now: datetime) -> str | None:
	if method == LOAD_BALANCING:
		candidates = [h for h in order if h in free]
		return load_balancing(order, free, open_meeting_counts(candidates, now)) if candidates else None
	return round_robin(order, free, pointer)


def _rule_fits(rule: dict, weekday: str, answers: dict) -> bool:
	if rule["rule"] not in METHODS:
		return False
	if rule["days"] and weekday not in rule["days"]:
		return False
	if rule["question_key"]:
		by_key = {str(k).strip().lower(): v for k, v in (answers or {}).items()}
		return answer_matches(by_key.get(rule["question_key"]), rule["answer_values"])
	return True


def _rotating_order(ev) -> list[str]:
	return unique([r.host for r in ev.get("hosts") or [] if r.host and (r.role or "Fixed") == "Rotating"])


def pick_host(
	ev,
	free_rotating: list[str],
	*,
	start_utc: datetime,
	answers: dict | None,
	uid: str,
	now: datetime,
	keep: str | None = None,
	rule_names: list[str] | None = None,
) -> tuple[str | None, str | None, str | None]:
	"""(host, rule name or None, method or None) for a round robin booking of `ev` at `start_utc`.

	`free_rotating`: the event type's rotating hosts free at that time. Order: `keep` if free (nothing moves);
	the rules for `ev` by priority (enabled, the meeting's weekday in the workspace zone, the answer condition,
	at least one of its hosts free); the event type's own method over its rotating hosts. Moves the pointer of
	whatever assigned the host. Call inside the booking lock, after `lock_pointers`. `uid` is the booking uid
	(kept for the call's log line; the pick itself is deterministic). `method` is what picked the host: the rule's
	method, or the event type's at this moment; the booking stores it, so a later change of the event type's
	method does not relabel it. A kept host is (keep, None, None): nothing picked. (None, None, None) when nobody
	is free."""
	free = set(free_rotating or ())
	if keep and keep in free:
		return keep, None, None
	rotating = _rotating_order(ev)
	eligible = free & set(rotating)
	if not eligible:
		return None, None, None
	if rule_names is None:
		rule_names = rules_for(ev.name)
	rules = _load_rules(ev.name, list(rule_names))
	if rules:
		weekday = meeting_weekday(start_utc, workspace_zone())
		for rule in rules:
			if not _rule_fits(rule, weekday, answers or {}):
				continue
			# a rule only ever picks a host who still rotates on this event type (nothing re-checks a rule when
			# an event type changes); the turn order is the rule's whole list, so the pointer keeps its place
			host = _choose(rule["rule"], rule["hosts"], eligible & set(rule["hosts"]), rule["last_host"], now)
			if host:
				frappe.db.set_value(RULE, rule["name"], "last_host", host, update_modified=False)
				return host, rule["name"], rule["rule"]
	row = frappe.db.get_value(EVENT, ev.name, ["assignment_method", "rr_last_host"], as_dict=True, for_update=True) or {}
	method = row.get("assignment_method") if row.get("assignment_method") in METHODS else ROUND_ROBIN
	host = _choose(method, rotating, eligible, row.get("rr_last_host"), now)
	if host:
		frappe.db.set_value(EVENT, ev.name, "rr_last_host", host, update_modified=False)
		return host, None, method
	return None, None, None
