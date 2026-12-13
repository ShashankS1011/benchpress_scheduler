"""Booking engine, write path (plan §2.6 "Create", "Replay rule", "Lifecycle", §2.7).

One set of functions serves guests (through api/public.py, T-14), hosts (api/host.py, T-17) and the
background tasks. Nothing here checks roles: the API layer does that first.

Public functions
- create(event_type, start, *, name, email, tz, answers, consent, idempotency_key, ...) -> BookingResult
- reschedule_by_token(token, start, idempotency_key) / reschedule(name, start, ...) -> BookingResult
- cancel_by_token(token, reason) / cancel(name, reason, actor) -> Scheduler Booking
- accept(name, actor) / decline(name, reason, actor) / expire_pending() for the Pending flow
- get_by_token(token) -> Scheduler Booking | None
- public_view(booking) -> PublicBooking dict (plan §3.2)
- set_join_url / set_external / set_calendar_event: the only way a job writes back to a booking
- resolve_event_ref(event_ref) -> Scheduler Event Type | None
- who gets a round robin meeting: engine/assign.py (assignment rules plan §4), called by `_pick`

Locking order (never changes, so two creates cannot deadlock each other): the Scheduler Host rows of the
event type, sorted by name, in ONE `ORDER BY name FOR UPDATE`; for round robin then the event type row and
its assignment rule rows (engine/assign.lock_pointers: the pointers); then the booking rows. Between the lock and
the commit no provider is called: only `jobs.outbox.plan` (database rows) and `integrations.jitsi.new_room_url`
(no HTTP). External free/busy is read BEFORE the lock.

All datetimes are naive UTC.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime, timedelta

import frappe
from frappe.query_builder.functions import Coalesce, Max
from frappe.utils import validate_email_address

from benchpress_scheduler.api._common import invalid, sched_error
from benchpress_scheduler.engine import assign as _assign
from benchpress_scheduler.engine import slots as _slots
from benchpress_scheduler.engine import tokens as _tokens
from benchpress_scheduler.engine import tz as _tz
from benchpress_scheduler.engine.limits import ACTIVE, window_last_date
from benchpress_scheduler.engine.validation import get_json_field, known_zone, plain, strip_markup, utcnow
from benchpress_scheduler.integrations import jitsi
from benchpress_scheduler.integrations.base import log_error_redacted
from benchpress_scheduler.integrations.locks import check_lock_held
from benchpress_scheduler.jobs import outbox

BOOKING = "Scheduler Booking"
EVENT = "Scheduler Event Type"
HOST = "Scheduler Host"
LOCK_WAIT_SECONDS = 5
DEFAULT_PENDING_HOURS = 48
_KEY_RE = re.compile(r"^[A-Za-z0-9_-]{16,64}$")
_EVENT_REF = re.compile(r"^(?:h/([a-z0-9-]{1,80})/([a-z0-9-]{1,80})|t/([a-z0-9-]{1,80})/([a-z0-9-]{1,80}))$")
_ANSWER_MAX = 1000


@dataclass
class BookingResult:
	"""`booking` is the saved document. `manage_token` is the raw token, set only on the call that
	created or rotated it; a replay returns "" (the raw token is not stored). """

	booking: object
	manage_token: str = ""
	replayed: bool = False


class _Conflict(Exception):
	"""A deadlock or lock timeout: someone else holds the slot."""


# ------------------------------------------------------------------------------------------ helpers
def _now(now) -> datetime:
	return _tz.naive_utc(now) if now else utcnow()


def _load_event(event_type) -> object:
	if not isinstance(event_type, str):
		return event_type
	if not frappe.db.exists(EVENT, event_type):
		sched_error("NOT_FOUND", frappe._("Not found."))
	return frappe.get_doc(EVENT, event_type)


def resolve_event_ref(event_ref: str):
	"""The active Scheduler Event Type named by `h/<host>/<event>` or `t/<team>/<event>`, else None.

	A bare `h/<host>` is a host page, not an event. A guest never sends a document name."""
	m = _EVENT_REF.match(event_ref or "")
	if not m:
		return None
	name = frappe.db.get_value(EVENT, {"route_key": event_ref, "is_active": 1}, "name")
	return frappe.get_doc(EVENT, name) if name else None


def _clean_name(value) -> str:
	"""Tags and every stray `<` or `>` removed (validation.strip_markup), line breaks to spaces, runs collapsed."""
	return " ".join(strip_markup(value).replace("\r", " ").replace("\n", " ").split())


def _clean_email(value) -> str:
	return str(value or "").strip().lower()


def _validate_invitee(name, email, tz_name):
	bad = []
	name = _clean_name(name)
	if not 1 <= len(name) <= 100:
		bad.append("name")
	email = _clean_email(email)
	if not email or len(email) > 254 or not validate_email_address(email):
		bad.append("email")
	if not known_zone(tz_name):
		bad.append("tz")
	if bad:
		invalid(frappe._("Please check the highlighted fields."), bad)
	return name, email, _tz.canonical(tz_name)


def _check_key(key):
	if not isinstance(key, str) or not _KEY_RE.match(key):
		invalid(frappe._("Invalid request key."), ["idempotency_key"])


def _is_yes(raw) -> bool:
	"""Only a real yes counts as a ticked checkbox: True, 1, 'Yes', 'true', '1', 'on'. 'No' and '0' do not."""
	if isinstance(raw, bool):
		return raw
	if isinstance(raw, (int, float)):
		return raw == 1
	return str(raw or "").strip().lower() in ("yes", "true", "1", "on", "y")


def clean_answers(ev, answers) -> dict:
	"""Keep only the answers to this event type's questions, as plain text; required ones must be there."""
	if answers is None:
		answers = {}
	if not isinstance(answers, dict):
		invalid(frappe._("Please check the highlighted fields."), ["answers"])
	out: dict = {}
	bad: list[str] = []
	for q in ev.get("questions") or []:
		key, qtype = q.key, q.type or "short text"
		raw = answers.get(key)
		opts = [o.strip() for o in (q.options or "").split("\n") if o.strip()]
		value = None
		if qtype == "checkbox":
			value = _is_yes(raw)
			if value is False:
				value = None if not q.required else False
		elif qtype == "checkboxes":
			picked = [str(x) for x in raw] if isinstance(raw, (list, tuple)) else []
			value = [x for x in picked if x in opts] if opts else picked[:20]
			if picked and opts and len(value) != len(picked):
				bad.append(f"answers.{key}")
		else:
			text = plain(raw, _ANSWER_MAX, q.label or key, multiline=qtype == "long text") if raw not in (None, "") else ""
			if qtype in ("dropdown", "radio") and text and opts and text not in opts:
				bad.append(f"answers.{key}")
				text = ""
			if qtype == "email" and text and not validate_email_address(text):
				bad.append(f"answers.{key}")
				text = ""
			value = text or None
		if q.required and (value in (None, "", [], False)):
			bad.append(f"answers.{key}")
		elif value not in (None, "", []):
			out[key] = value
	if bad:
		invalid(frappe._("Please check the highlighted fields."), sorted(set(bad)))
	if len(json.dumps(out).encode()) > 8 * 1024:
		invalid(frappe._("The answers are too long."), ["answers"])
	return out


def _event_host_roles(ev) -> list[tuple[str, str]]:
	return _slots._event_hosts(ev)


def _external_conflicts(ev, hosts, start, end, ignore: tuple | None = None) -> set[str]:
	"""Hosts whose connected calendar is busy over the candidate (buffers included). Runs BEFORE the lock."""
	lo = start - timedelta(minutes=int(ev.buffer_before_min or 0))
	hi = end + timedelta(minutes=int(ev.buffer_after_min or 0))
	raw = _slots._external_busy(list(hosts), lo, hi) or {}
	busy: set[str] = set()
	own_session: set[str] = set()
	if ev.kind == "Group" and raw:
		# seats already booked in this exact session: their calendar event is the session, not a conflict
		own_session = {
			r.host
			for r in _slots._load_bookings(list(hosts), start, end, None, False)
			if r.event_type == ev.name and _tz.to_dt(r.start_utc) == start and _tz.to_dt(r.end_utc) == end
		}
	for host, spans in raw.items():
		for a, b in spans or ():
			a, b = _tz.to_dt(a), _tz.to_dt(b)
			if host in own_session and (a, b) == (start, end):
				continue
			if ignore and (a, b) == ignore:
				continue  # the booking's own event in the calendar must not block its own move
			if a < hi and b > lo:
				busy.add(host)
				break
	return busy


def _schedule_zone(ev, host_name):
	sched = ev.schedule or frappe.db.get_value(HOST, host_name, "default_schedule")
	zone = frappe.db.get_value("Scheduler Schedule", sched, "timezone") if sched else None
	return _tz.zone(zone or frappe.db.get_value(HOST, host_name, "timezone") or "UTC")


def _not_offered(ev, hosts, start, now):
	"""Why a start is not offered: outside notice/window, or simply taken."""
	from benchpress_scheduler.engine.limits import earliest_start

	if start < earliest_start(now, ev.min_notice_minutes):
		sched_error("OUTSIDE_WINDOW", frappe._("That time is too soon to book."))
	if hosts:
		default_days = frappe.get_cached_doc("Scheduler Settings").default_window_days or 30
		days = ev.window_days if (ev.window_days or 0) > 0 else int(default_days)
		zone = _schedule_zone(ev, hosts[0])
		if _tz.local_date(start, zone) > window_last_date(now, zone, days):
			sched_error("OUTSIDE_WINDOW", frappe._("That time is too far ahead to book."))
	sched_error("SLOT_TAKEN", frappe._("That time is no longer available. Please pick another."))


def _lock_hosts(names) -> None:
	"""One `ORDER BY name FOR UPDATE` over the sorted Scheduler Host rows (plan §2.6 step 3)."""
	names = sorted(set(names))
	if not names:
		return
	H = frappe.qb.DocType(HOST)
	rows = frappe.qb.from_(H).select(H.name).where(H.name.isin(names)).orderby(H.name).for_update().run()
	if len(rows) != len(names):
		sched_error("SLOT_TAKEN", frappe._("That time is no longer available. Please pick another."))


# Frappe has no API for how long a statement waits for a row lock, so this is the one place with database-specific
# SQL: MariaDB's `innodb_lock_wait_timeout` (seconds) and Postgres's `lock_timeout` (text such as '5s'). Both are set
# for the session and put back afterwards, because the expiry tasks run many transactions under one setting.
def _get_wait() -> int | str | None:
	try:
		if frappe.db.db_type == "mariadb":
			return int(frappe.db.sql("SELECT @@SESSION.innodb_lock_wait_timeout")[0][0])
		if frappe.db.db_type == "postgres":
			return str(frappe.db.sql("SHOW lock_timeout")[0][0])
	except Exception:
		return None
	return None


def _set_wait(wait: int | str | None) -> None:
	if wait is None:
		return
	try:
		if frappe.db.db_type == "mariadb":
			frappe.db.sql("SET SESSION innodb_lock_wait_timeout = %s", (int(wait),))
		elif frappe.db.db_type == "postgres":
			frappe.db.sql("SET lock_timeout = %s", (f"{wait}s" if isinstance(wait, int) else wait,))
	except Exception:
		pass


def _transaction(work, set_wait: bool = True):
	"""Run `work()` with a 5 s lock wait, commit explicitly, and turn a deadlock or lock timeout into
	_Conflict. Any other error rolls back and propagates. A caller that runs many of these in a row sets the
	lock wait once itself and passes `set_wait=False`.

	The reads before the lock opened a transaction whose snapshot predates whatever a concurrent
	request committed while this one waited for the lock. With snapshot isolation (the MariaDB 11.8
	default) a locking read of such a row fails as a deadlock, so the waiter would get SLOT_TAKEN
	instead of finding the winner or a free seat. End that transaction first: `work()` starts a fresh one."""
	frappe.db.commit()  # nosemgrep
	previous = _get_wait() if set_wait else None
	if set_wait:
		_set_wait(LOCK_WAIT_SECONDS)
	try:
		try:
			out = work()
			frappe.db.commit()  # nosemgrep
			return out
		except (frappe.QueryDeadlockError, frappe.QueryTimeoutError) as exc:
			frappe.db.rollback()
			raise _Conflict from exc
		except BaseException:
			frappe.db.rollback()
			raise
	finally:
		if set_wait:
			_set_wait(previous)


def _history(doc, action, actor, now, *, from_start=None, to_start=None, note=""):
	doc.append(
		"history",
		{"at_utc": now, "actor": (actor or "system")[:140], "action": action, "from_start_utc": from_start, "to_start_utc": to_start, "note": note or ""},
	)


def _reminder_rows(ev, start, now) -> list[dict]:
	rows = []
	for r in ev.get("reminders") or []:
		due = start - timedelta(minutes=int(r.minutes_before or 0))
		if due <= now:
			continue
		for who in ("Invitee", "Host") if r.recipient == "Both" else (r.recipient or "Invitee",):
			rows.append({"recipient": who, "due_at_utc": due})
	return rows


def _location(ev) -> dict:
	kind = ev.location_type or "Jitsi"
	value = (ev.location_value or "").strip()
	out = {"location_type": kind, "location_text": "", "join_url": "", "conference_state": "None"}
	if kind == "Jitsi":
		out.update(join_url=jitsi.new_room_url(), conference_state="Ready")  # no HTTP (plan §2.6 step 6)
	elif kind == "Custom link":
		out.update(location_text=value, join_url=value if re.match(r"^https?://", value) and len(value) <= 500 else "")
	elif kind in ("Phone", "In person"):
		out.update(location_text=value)
	elif kind in ("Google Meet", "Zoho Meeting"):
		out.update(conference_state="Pending")  # the meeting job fills join_url
	return out


def session_key_for(ev_name: str, start: datetime) -> str:
	return f"{ev_name}|{start:%Y-%m-%d %H:%M:%S}"


def session_siblings(session_key: str, exclude: str | None = None, for_update: bool = False) -> list:
	"""Other active bookings of one group session, oldest first (they share one video link)."""
	B = frappe.qb.DocType(BOOKING)
	q = (
		frappe.qb.from_(B)
		.select(B.name, B.join_url, B.conference_state)
		.where((B.session_key == session_key) & B.status.isin(list(ACTIVE)))
		.orderby(B.creation)
	)
	if exclude:
		q = q.where(B.name != exclude)
	if for_update:
		q = q.for_update()
	return q.run(as_dict=True)


def _shared_location(loc: dict, siblings: list) -> dict:
	"""A seat in a running group session reuses the session's video link (and its pending/ready state)."""
	if loc.get("location_type") not in ("Jitsi", "Google Meet", "Zoho Meeting"):
		return loc
	for sib in siblings:
		if sib.join_url or sib.conference_state in ("Pending", "Ready"):
			return {**loc, "join_url": sib.join_url or "", "conference_state": sib.conference_state or loc["conference_state"]}
	return loc


def _pending_expiry(start, now) -> datetime:
	hours = int(frappe.get_cached_doc("Scheduler Settings").pending_expiry_hours or DEFAULT_PENDING_HOURS)
	return min(now + timedelta(hours=hours), start)


# ---------------------------------------------------------------------------------- round robin pick
def _pick(ev, usable, *, start, answers, uid, now, rule_names, keep=None) -> tuple[str, str | None, str | None]:
	"""Assignment rules plan §4: engine/assign.pick_host over the free rotating hosts: (host, rule, method).
	Inside the lock, after assign.lock_pointers. Nobody free (cannot happen for a slot find_slot accepted) is
	SLOT_TAKEN."""
	roles = dict(_event_host_roles(ev))
	rotating = [h for h in usable if roles.get(h) == "rotating"]
	host, rule, method = _assign.pick_host(
		ev, rotating, start_utc=start, answers=answers, uid=uid, now=now, keep=keep, rule_names=rule_names
	)
	if not host:
		sched_error("SLOT_TAKEN", frappe._("That time is no longer available. Please pick another."))
	return host, rule, method


def _stored_answers(doc) -> dict:
	"""The booking's saved answers (clean_answers output) for a new pick on reschedule; {} if unreadable."""
	return get_json_field(doc.get("answers"))


def _host_rows(ev, slot_hosts: list[str], assigned: str | None) -> list[dict]:
	roles = dict(_event_host_roles(ev))
	if ev.kind == "Round robin":
		rows = [{"host": h, "role": "Fixed"} for h in slot_hosts if roles.get(h) == "fixed"]
		rows.append({"host": assigned, "role": "Assigned"})
		return rows
	if ev.kind == "Collective":
		return [{"host": h, "role": "Organizer" if i == 0 else "Fixed"} for i, h in enumerate(slot_hosts)]
	return [{"host": slot_hosts[0], "role": "Organizer"}]


def _usable_hosts(ev, slot, busy_hosts: set[str]) -> list[str] | None:
	"""The slot's hosts minus externally busy ones, or None when a required host is busy / no rotating host is left."""
	roles = dict(_event_host_roles(ev))
	hosts = list(slot["hosts"])
	if any(roles.get(h) == "fixed" and h in busy_hosts for h in hosts):
		return None
	left = [h for h in hosts if h not in busy_hosts]
	if any(roles.get(h) == "rotating" for h in hosts) and not any(roles.get(h) == "rotating" for h in left):
		return None
	return left or None


# -------------------------------------------------------------------------------------------- create
def _active_bookings_of(event_type: str, email: str, now: datetime) -> list:
	"""This invitee's active bookings of the event type that have not ended, with a locking read. Only the per-email
	cap and the "one seat per session" rule need it, so `create` asks only for those (P-07); the
	(event_type, invitee_email) index keeps the read, and what it locks, to this invitee's rows."""
	B = frappe.qb.DocType(BOOKING)
	return (
		frappe.qb.from_(B)
		.select(B.name, B.start_utc, B.session_key)
		.where((B.event_type == event_type) & (B.invitee_email == email) & B.status.isin(list(ACTIVE)) & (B.end_utc > now))
		.for_update()
		.run(as_dict=True)
	)


def _same_booking(row, ev_name, start, email):
	if row.event_type != ev_name or row.start_utc != start or (row.invitee_email or "").lower() != email:
		invalid(frappe._("This request key was already used for a different booking."), ["idempotency_key"])


def _replay_result(name) -> BookingResult:
	return BookingResult(frappe.get_doc(BOOKING, name), "", True)


def _key_row(key, for_update=False):
	return frappe.db.get_value(
		BOOKING, {"idempotency_key": key}, ["name", "event_type", "start_utc", "invitee_email"], as_dict=True, for_update=for_update
	)


def create(
	event_type,
	start,
	*,
	name: str,
	email: str,
	tz: str,
	answers=None,
	consent: bool = False,
	idempotency_key: str | None = None,
	created_by: str = "Invitee",
	actor: str | None = None,
	now: datetime | None = None,
) -> BookingResult:
	"""Create a booking for `event_type` (name or doc) starting at `start` (naive UTC or ISO Z).

	Raises SLOT_TAKEN, EMAIL_CAP, OUTSIDE_WINDOW, INVALID or NOT_FOUND through api._common.sched_error.
	A repeated `idempotency_key` with the same event, start and email returns the first booking with
	`replayed=True` and an empty token; with anything different it is INVALID."""
	ev = _load_event(event_type)
	if not ev.is_active:
		sched_error("NOT_FOUND", frappe._("Not found."))
	now = _now(now)
	start = _tz.naive_utc(_tz.to_dt(start))
	name, email, tz = _validate_invitee(name, email, tz)
	if idempotency_key is not None:
		_check_key(idempotency_key)
	settings = frappe.get_cached_doc("Scheduler Settings")
	if created_by == "Invitee" and (settings.consent_text or "").strip() and not consent:
		invalid(frappe._("Please accept to continue."), ["consent"])
	answers = clean_answers(ev, answers)

	# 1. replay, unlocked
	if idempotency_key:
		row = _key_row(idempotency_key)
		if row:
			_same_booking(row, ev.name, start, email)
			return _replay_result(row.name)

	end = start + timedelta(minutes=int(ev.duration_minutes))
	hosts = [h for h, _r in _event_host_roles(ev)]
	if not hosts:
		sched_error("SLOT_TAKEN", frappe._("That time is no longer available. Please pick another."))
	# 2. external free/busy, BEFORE the lock
	busy_hosts = _external_conflicts(ev, hosts, start, end)
	rule_names = _assign.rules_for(ev.name) if ev.kind == "Round robin" else []

	token = _tokens.new_token()

	def work():
		# 3. lock the Scheduler Host rows (sorted), 5 s wait; round robin: then the pointers
		_lock_hosts(hosts)
		if ev.kind == "Round robin":
			_assign.lock_pointers(ev.name, rule_names)
		# 4a. the key, with a locking read: a duplicate submit that waited for the lock finds the winner
		if idempotency_key:
			won = _key_row(idempotency_key, for_update=True)
			if won:
				_same_booking(won, ev.name, start, email)
				return ("replay", won.name)
		# 4b. every slot rule, with locking reads
		slot = _slots.find_slot(ev, start, for_update=True, use_external=False, now=now)
		if not slot:
			_not_offered(ev, hosts, start, now)
		usable = _usable_hosts(ev, slot, busy_hosts)
		if not usable:
			sched_error("SLOT_TAKEN", frappe._("That time is no longer available. Please pick another."))
		cap = int(ev.per_email_active_cap or 0)
		mine = _active_bookings_of(ev.name, email, now) if cap or ev.kind == "Group" else []
		if ev.kind == "Group" and any(r.start_utc == start for r in mine):
			invalid(frappe._("You already have a seat in this session."), ["email"])
		if cap and len(mine) >= cap:
			sched_error("EMAIL_CAP", frappe._("You already have the most bookings allowed for this meeting type."))
		# 5. round robin pick (assignment rules, then the event type's method), inside the lock
		doc = frappe.new_doc(BOOKING)
		doc.booking_uid = "bk_" + frappe.generate_hash(length=24)
		assigned = None
		if ev.kind == "Round robin":
			assigned, rule, method = _pick(ev, usable, start=start, answers=answers, uid=doc.booking_uid, now=now, rule_names=rule_names)
			doc.assignment_rule, doc.assignment_method = rule, method  # what picked the host, kept as it was (V-01)
		# 6. insert
		pending = bool(ev.requires_confirmation) and created_by == "Invitee"
		loc = _location(ev)
		if ev.kind == "Group":
			loc = _shared_location(loc, session_siblings(session_key_for(ev.name, start), for_update=True))
		doc.update(
			{
				"event_type": ev.name,
				"kind": ev.kind,
				"status": "Pending" if pending else "Confirmed",
				"start_utc": start,
				"end_utc": end,
				"invitee_name": name,
				"invitee_email": email,
				"invitee_timezone": tz,
				"answers": answers,
				"sequence": 0,
				"manage_token_hash": _tokens.hash_token(token),
				"token_expires_utc": _tokens.expiry_for(end),
				"idempotency_key": idempotency_key or None,
				"created_at_utc": now,
				"created_by": created_by if created_by in ("Invitee", "Host") else "Invitee",
				"expires_at_utc": _pending_expiry(start, now) if pending else None,
				"buffer_before_min": int(ev.buffer_before_min or 0),
				"buffer_after_min": int(ev.buffer_after_min or 0),
				"consent_at_utc": now if consent else None,
				"consent_text": (settings.consent_text or "") if consent else "",
				**loc,
			}
		)
		for r in _host_rows(ev, usable, assigned):
			doc.append("hosts", r)
		for r in _reminder_rows(ev, start, now):
			doc.append("reminders", r)
		_history(doc, "created", actor or ("invitee" if created_by == "Invitee" else "host"), now, to_start=start)
		doc.insert(ignore_permissions=True)
		# 6b. job rows in the same transaction (no HTTP)
		outbox.plan(doc, "pending" if pending else "created", token)
		return ("created", doc.name)

	try:
		try:
			kind, booking_name = _transaction(work)
		except (frappe.UniqueValidationError, frappe.DuplicateEntryError):
			# a duplicate the lock did not cover (for example two event types): read the winner
			frappe.db.rollback()
			won = _key_row(idempotency_key, for_update=True) if idempotency_key else None
			frappe.db.rollback()
			if not won:
				raise _Conflict from None
			_same_booking(won, ev.name, start, email)
			return _replay_result(won.name)
	except _Conflict:
		sched_error("SLOT_TAKEN", frappe._("That time is no longer available. Please pick another."))
	if kind == "replay":
		return _replay_result(booking_name)
	return BookingResult(frappe.get_doc(BOOKING, booking_name), token, False)


# ------------------------------------------------------------------------------------------ reschedule
def _remember_dropped_events(doc, dropped) -> None:
	"""A round-robin reschedule moved the booking to another host: the first host's calendar event is deleted.
	The event ids go into `external.dropped_calendar_events` (the provider handlers read them, because the host
	no longer has a row) and one `cancelled` calendar job per old host is queued."""
	data = get_json_field(doc.get("external"))
	gone = data.setdefault("dropped_calendar_events", {})
	for host, provider, event_id in dropped:
		gone[host] = {"provider": provider, "event_id": event_id}
	doc.db_set("external", json.dumps(data), update_modified=False)
	outbox.plan_dropped_calendar_cancel(doc, [(h, p) for h, p, _e in dropped])


def dropped_event_id(booking, host: str, provider: str) -> str:
	"""The calendar event id left behind by a host that was replaced on this booking ('' when none)."""
	row = (get_json_field(booking.get("external")).get("dropped_calendar_events") or {}).get(host)
	return str(row.get("event_id") or "") if isinstance(row, dict) and row.get("provider") == provider else ""


def get_by_token(token: str, *, now: datetime | None = None):
	"""The booking a current, unexpired token opens, else None."""
	name = _tokens.find_current(token, now=_now(now))
	return frappe.get_doc(BOOKING, name) if name else None


def reschedule_by_token(token: str, start, idempotency_key: str, *, now: datetime | None = None) -> BookingResult:
	"""Guest reschedule. Rotates the token. A retry with the old token and the same key within 10 minutes
	returns the booking with replayed=True; the old token with another key, or later, is NOT_FOUND."""
	now = _now(now)
	_check_key(idempotency_key)
	start = _tz.naive_utc(_tz.to_dt(start))
	for _attempt in (1, 2):
		name = _tokens.find_current(token, now=now)
		if not name:
			prev = _tokens.find_previous(token, idempotency_key, now=now)
			if prev:
				return _replay_result(prev)
			sched_error("NOT_FOUND", frappe._("Not found."))
		row = frappe.db.get_value(BOOKING, name, ["reschedule_key", "start_utc"], as_dict=True)
		if row.reschedule_key == idempotency_key and row.start_utc == start:
			return _replay_result(name)  # retried with the NEW token and the same key
		try:
			return _reschedule(name, start, idempotency_key, "invitee", now, expected_hash=_tokens.hash_token(token))
		except _TokenRotated:
			continue  # a concurrent request with the same key rotated it first: the next pass replays
	sched_error("NOT_FOUND", frappe._("Not found."))


def reschedule(name: str, start, *, actor: str = "host", idempotency_key: str | None = None, now: datetime | None = None) -> BookingResult:
	"""Host or admin reschedule by booking name. Rotates the token (the mail job carries the new one)."""
	start = _tz.naive_utc(_tz.to_dt(start))
	if idempotency_key:
		_check_key(idempotency_key)
	return _reschedule(name, start, idempotency_key, actor, _now(now), expected_hash=None)


class _TokenRotated(Exception):
	pass


def _reschedule(name, start, key, actor, now, expected_hash) -> BookingResult:
	if not frappe.db.exists(BOOKING, name):
		sched_error("NOT_FOUND", frappe._("Not found."))
	pre = frappe.get_doc(BOOKING, name)
	ev = _load_event(pre.event_type)
	hosts = sorted({h for h, _r in _event_host_roles(ev)} | {r.host for r in pre.hosts})
	end = start + (pre.end_utc - pre.start_utc)  # keeps the booked length even if the type changed
	ignore = (pre.start_utc, pre.end_utc)
	busy_hosts = _external_conflicts(ev, hosts, start, end, ignore=ignore)
	rule_names = _assign.rules_for(ev.name) if ev.kind == "Round robin" else []
	token = _tokens.new_token()

	def work():
		_lock_hosts(hosts)
		if ev.kind == "Round robin":
			_assign.lock_pointers(ev.name, rule_names)
		doc = frappe.get_doc(BOOKING, name, for_update=True)
		if expected_hash and not _tokens.matches_hash(expected_hash, doc.manage_token_hash):
			raise _TokenRotated
		if doc.status not in ACTIVE:
			invalid(frappe._("This booking can no longer be changed."), [])
		if doc.end_utc <= now:
			invalid(frappe._("This meeting is already over."), [])
		if doc.start_utc == start:
			invalid(frappe._("Pick a different time."), ["start"])
		slot = _slots.find_slot(ev, start, exclude_booking=name, for_update=True, use_external=False, now=now)
		if not slot:
			_not_offered(ev, hosts, start, now)
		usable = _usable_hosts(ev, slot, busy_hosts)
		if not usable:
			sched_error("SLOT_TAKEN", frappe._("That time is no longer available. Please pick another."))
		old = doc.start_utc
		dropped: list[tuple[str, str, str]] = []
		old_key = doc.session_key
		keep = next((r.host for r in doc.hosts if r.role == "Assigned"), None)
		if ev.kind == "Round robin":
			answers = _stored_answers(doc)
			assigned, rule, method = _pick(ev, usable, start=start, answers=answers, uid=doc.booking_uid, now=now, rule_names=rule_names, keep=keep)
			if assigned != keep:  # picked again: remember what picked the new host; a kept host keeps its line
				doc.assignment_rule, doc.assignment_rule_title, doc.assignment_method = rule, None, method
			before = {r.host: (r.calendar_provider or "", r.calendar_event_id or "") for r in doc.hosts}
			doc.set("hosts", [])
			for r in _host_rows(ev, usable, assigned):
				provider, event_id = before.get(r["host"], ("", ""))
				doc.append("hosts", {**r, "calendar_provider": provider, "calendar_event_id": event_id})  # a kept host keeps its calendar event
			dropped = [(h, p, e) for h, (p, e) in before.items() if e and h not in {r.host for r in doc.hosts}]
		elif ev.kind != "Group":
			have = [r.host for r in doc.hosts]
			if set(have) - set(usable):
				sched_error("SLOT_TAKEN", frappe._("That time is no longer available. Please pick another."))
		doc.prev_token_hash = doc.manage_token_hash
		doc.prev_token_until_utc = now + _tokens.RESCHEDULE_GRACE
		doc.reschedule_key = key
		doc.manage_token_hash = _tokens.hash_token(token)
		doc.token_expires_utc = _tokens.expiry_for(end)
		doc.start_utc, doc.end_utc = start, end
		doc.sequence = int(doc.sequence or 0) + 1
		if ev.kind == "Group":
			doc.session_key = session_key_for(ev.name, start)
			sibs = session_siblings(doc.session_key, exclude=doc.name, for_update=True)
			if sibs:
				shared = _shared_location({"location_type": doc.location_type, "join_url": doc.join_url, "conference_state": doc.conference_state}, sibs)
				doc.join_url, doc.conference_state = shared["join_url"], shared["conference_state"]
			elif doc.location_type == "Jitsi" and old_key and session_siblings(old_key, exclude=doc.name):
				doc.join_url = jitsi.new_room_url()  # left a running session: a session of its own gets its own room
		if doc.status == "Pending":
			doc.expires_at_utc = _pending_expiry(start, now)
		doc.set("reminders", [])
		for r in _reminder_rows(ev, start, now):
			doc.append("reminders", r)
		_history(doc, "rescheduled", actor, now, from_start=old, to_start=start)
		doc.save(ignore_permissions=True)
		outbox.plan(doc, "rescheduled", token)
		if dropped:
			_remember_dropped_events(doc, dropped)
		return doc.name

	previous = _get_wait()
	try:
		try:
			booking_name = _transaction(work)
		except _Conflict:
			sched_error("SLOT_TAKEN", frappe._("That time is no longer available. Please pick another."))
		except (frappe.UniqueValidationError, frappe.DuplicateEntryError):
			sched_error("SLOT_TAKEN", frappe._("That time is no longer available. Please pick another."))
	finally:
		_set_wait(previous)
	return BookingResult(frappe.get_doc(BOOKING, booking_name), token, False)


# --------------------------------------------------------------------------------------- cancel etc.
def cancel_by_token(token: str, reason: str = "", *, now: datetime | None = None):
	"""Guest cancel with the current token. Only the current token works."""
	now = _now(now)
	name = _tokens.find_current(token, now=now)
	if not name:
		sched_error("NOT_FOUND", frappe._("Not found."))
	return cancel(name, reason, actor="invitee", now=now, expected_hash=_tokens.hash_token(token))


def cancel(name: str, reason: str = "", actor: str = "host", *, now: datetime | None = None, expected_hash: str | None = None):
	"""Cancel an active booking: clears the lock keys (the validate hook does it), raises the sequence so the
	cancel invitation supersedes the old one, writes history, plans the CANCEL jobs. Cancelling an already
	cancelled booking changes nothing."""
	now = _now(now)
	reason = plain(str(reason or "")[:500], 500, "Reason", multiline=True)

	def work():
		doc = _locked_booking(name)
		if expected_hash and not _tokens.matches_hash(expected_hash, doc.manage_token_hash):
			sched_error("NOT_FOUND", frappe._("Not found."))
		if doc.status == "Cancelled":
			return doc.name
		if doc.status not in ACTIVE:
			invalid(frappe._("This booking can no longer be changed."), [])
		if doc.end_utc <= now:
			invalid(frappe._("This meeting is already over."), [])
		doc.status = "Cancelled"
		doc.cancel_reason = reason
		doc.sequence = int(doc.sequence or 0) + 1
		_history(doc, "cancelled", actor, now, from_start=doc.start_utc, note=reason)
		doc.save(ignore_permissions=True)
		outbox.plan(doc, "cancelled")
		return doc.name

	return _run_simple(work)


def _locked_booking(name):
	if not frappe.db.exists(BOOKING, name):
		sched_error("NOT_FOUND", frappe._("Not found."))
	return frappe.get_doc(BOOKING, name, for_update=True)


def _run_simple(work):
	try:
		booking_name = _transaction(work)
	except _Conflict:
		invalid(frappe._("Please try again in a moment."), [])
	return frappe.get_doc(BOOKING, booking_name)


def _decide(name, new_status, reason, actor, now):
	now = _now(now)
	state = {"expired": False}

	def work():
		doc = _locked_booking(name)
		if doc.status == new_status:
			return doc.name  # a double click
		if doc.status != "Pending":
			invalid(frappe._("This booking is not waiting for an answer."), [])
		if new_status == "Confirmed" and doc.expires_at_utc and doc.expires_at_utc <= now:
			state["expired"] = True
			new, action = "Expired", "expired"
		else:
			new, action = new_status, {"Confirmed": "accepted", "Declined": "declined", "Expired": "expired"}[new_status]
		doc.status = new
		if new == "Declined":
			doc.cancel_reason = reason
		if new == "Confirmed":
			# R-10: a reminder that fell due while the request waited is dropped, not sent next to the confirmation
			doc.set("reminders", [r for r in doc.reminders or [] if r.sent_at_utc or (r.due_at_utc and r.due_at_utc > now)])
		_history(doc, action, "system" if new == "Expired" else actor, now, from_start=doc.start_utc, note=reason if new == "Declined" else "")
		doc.save(ignore_permissions=True)
		outbox.plan(doc, "created" if new == "Confirmed" else "cancelled")
		return doc.name

	doc = _run_simple(work)
	if state["expired"]:
		invalid(frappe._("This request has expired."), [])
	return doc


def accept(name: str, actor: str = "host", *, now: datetime | None = None):
	"""Pending to Confirmed. Plans the `created` jobs (calendar, CRM, meeting, webhook). The invitee's raw
	token is not available here, so the mail carries no manage link (the request mail already did)."""
	return _decide(name, "Confirmed", "", actor, now)


def decline(name: str, reason: str = "", actor: str = "host", *, now: datetime | None = None):
	"""Pending to Declined: frees the slot, tells the invitee through the `cancelled` jobs."""
	return _decide(name, "Declined", plain(str(reason or "")[:500], 500, "Reason", multiline=True), actor, now)


SYSTEM_BUDGET_SECONDS = 45  # one run of a 5-minute step works through its backlog for at most this long


def _system_move(name: str, expect: str, new: str, action: str, due_field: str, now: datetime) -> bool:
	"""`expect` to `new` for a booking whose `due_field` has passed, written by the 5-minute task (P-03).

	It does what the document save does for these two moves (Pending to Expired, Confirmed to Completed) and
	nothing else: the status, the host rows' lock keys (the booking is no longer active, so its slot is free),
	one history row by "system". That is 5 statements instead of a full load and save of the document and its
	three child tables. The row lock and the status check make it safe against a guest or host who changes the
	booking at the same moment. Returns False when the booking is no longer in that state."""
	row = frappe.db.get_value(BOOKING, name, ["status", "start_utc", due_field], as_dict=True, for_update=True)
	if not row or row.status != expect or not row.get(due_field) or row[due_field] > now:
		return False
	frappe.db.set_value(BOOKING, name, "status", new)
	booking_host = frappe.qb.DocType("Scheduler Booking Host")
	(
		frappe.qb.update(booking_host)
		.set(booking_host.lock_key, None)
		.where(booking_host.parent == name)
		.where(booking_host.parenttype == BOOKING)
		.where(booking_host.lock_key.isnotnull())
	).run()
	history = frappe.qb.DocType("Scheduler Booking History")
	last = (
		frappe.qb.from_(history)
		.select(Coalesce(Max(history.idx), 0))
		.where(history.parent == name)
		.where(history.parenttype == BOOKING)
		.where(history.parentfield == "history")
	).run()[0][0]
	frappe.get_doc(
		{
			"doctype": "Scheduler Booking History",
			"parent": name,
			"parenttype": BOOKING,
			"parentfield": "history",
			"idx": int(last) + 1,
			"at_utc": now,
			"actor": "system",
			"action": action,
			"from_start_utc": row.start_utc,
			"to_start_utc": None,
			"note": "",
		}
	).db_insert()
	changed()
	return True


def _system_sweep(filters: dict, order_by: str, one, now: datetime, limit: int, names, budget: float) -> int:
	"""Run `one(name)` for every booking that matches, oldest first, in batches of `limit`, each booking in its own
	transaction. Stops when nothing is left, when a whole batch could not be handled, or after `budget` seconds
	(the next run goes on). Returns how many were handled."""
	import time

	if names is not None:
		filters = {**filters, "name": ("in", list(names) or [""])}
	started = time.monotonic()
	done = 0
	previous = _get_wait()
	_set_wait(LOCK_WAIT_SECONDS)
	try:
		while True:
			batch = frappe.get_all(BOOKING, filters=filters, pluck="name", order_by=order_by, limit=limit)
			handled = 0
			with outbox.batch():
				for name in batch:
					try:
						if _transaction(lambda name=name: one(name), set_wait=False):
							handled += 1
					except _Conflict:
						frappe.db.rollback()  # someone holds the booking right now: the next run takes it
					except Exception as exc:
						frappe.db.rollback()
						log_error_redacted("Scheduler: a booking could not be expired or completed", exc)
			done += handled
			if len(batch) < limit or not handled or time.monotonic() - started > budget:
				return done
	finally:
		_set_wait(previous)


def expire_pending(
	now: datetime | None = None, limit: int = 200, names: list[str] | None = None, budget: float = SYSTEM_BUDGET_SECONDS
) -> int:
	"""Pending bookings past `expires_at_utc` become Expired and free their slot. Returns how many.

	Works in batches of `limit` until none is left or `budget` seconds have passed (P-03), so a backlog (after a
	scheduler outage, say) drains in one run instead of 200 per 5 minutes. `names` restricts the sweep to those
	bookings (tests use it so they never touch other data)."""
	now = _now(now)

	def one(name):
		if not _system_move(name, "Pending", "Expired", "expired", "expires_at_utc", now):
			return False
		outbox.plan(frappe.get_doc(BOOKING, name), "cancelled")
		return True

	return _system_sweep({"status": "Pending", "expires_at_utc": ("<=", now)}, "expires_at_utc asc", one, now, limit, names, budget)


def complete_finished(
	now: datetime | None = None, limit: int = 200, names: list[str] | None = None, budget: float = SYSTEM_BUDGET_SECONDS
) -> int:
	"""Confirmed bookings whose meeting has ended become Completed (history row by "system"). Returns how many."""
	now = _now(now)
	return _system_sweep(
		{"status": "Confirmed", "end_utc": ("<=", now)},
		"end_utc asc",
		lambda name: _system_move(name, "Confirmed", "Completed", "completed", "end_utc", now),
		now,
		limit,
		names,
		budget,
	)


def changed() -> None:
	"""A booking was written: cached report results are out of date (api.reports, P-09)."""
	from benchpress_scheduler.api import report_cache

	report_cache.clear()


# --------------------------------------------------------------------------------- views and write-back
def public_view(booking, *, now: datetime | None = None) -> dict:
	"""PublicBooking of plan §3.2: only what the invitee may see."""
	doc = frappe.get_doc(BOOKING, booking) if isinstance(booking, str) else booking
	ev = frappe.db.get_value(EVENT, doc.event_type, ["title", "color", "seats", "show_seats_left"], as_dict=True) or {}
	now = _now(now)
	names = [row.host for row in doc.hosts]
	cards = {name: {"display_name": "", "photo": ""} for name in names}
	if names:
		for row in frappe.get_all(HOST, filters={"name": ("in", names)}, fields=["name", "display_name", "photo"]):
			cards[row.name] = {"display_name": row.display_name or "", "photo": row.photo or ""}
	hosts = [cards[name] for name in names]
	active = doc.status in ACTIVE and doc.end_utc > now
	view = {
		"uid": doc.booking_uid,
		"status": doc.status,
		"event_title": ev.get("title") or "",
		"kind": doc.kind,
		"color": ev.get("color") or "",
		"start": _tz.iso_z(doc.start_utc),
		"end": _tz.iso_z(doc.end_utc),
		"duration_minutes": int((doc.end_utc - doc.start_utc).total_seconds() // 60),
		"invitee_tz": doc.invitee_timezone or "UTC",
		"hosts": hosts,
		"location_type": doc.location_type or "",
		"location_text": doc.location_text or "",
		"join_url": (doc.join_url or "") if doc.status == "Confirmed" else "",
		"conference_state": doc.conference_state or "None",
		"can_reschedule": bool(active),
		"can_cancel": bool(active),
	}
	if doc.kind == "Group" and ev.get("show_seats_left"):
		taken = frappe.db.count(BOOKING, {"session_key": doc.session_key, "status": ("in", list(ACTIVE))})
		view["seats_left"] = max(int(ev.get("seats") or 0) - taken, 0)
	return view


def set_join_url(booking, url: str, state: str = "Ready") -> None:
	"""A meeting job reports the join link (or a failure). No history, no new jobs."""
	check_lock_held()
	name = booking if isinstance(booking, str) else booking.name
	if state not in ("None", "Ready", "Pending", "Failed"):
		raise ValueError("state")
	url = (url or "").strip()
	if url and not (re.match(r"^https?://", url) and len(url) <= 500):
		raise ValueError("url")
	frappe.db.set_value(BOOKING, name, {"join_url": url, "conference_state": state}, update_modified=False)
	key = frappe.db.get_value(BOOKING, name, "session_key")
	if key and state in ("Ready", "Failed"):  # every seat of a group session shares the one meeting
		for sib in session_siblings(key, exclude=name, for_update=True):
			if sib.conference_state == "Pending" or (state == "Ready" and not sib.join_url):
				frappe.db.set_value(BOOKING, sib.name, {"join_url": url, "conference_state": state}, update_modified=False)


def set_external(booking, key: str, value) -> None:
	"""Record an external id (for example the CRM record) in the booking's `external` JSON."""
	check_lock_held()
	name = booking if isinstance(booking, str) else booking.name
	row = frappe.db.get_value(BOOKING, name, "external", for_update=True)
	data = get_json_field(row)
	data[str(key)[:60]] = value
	frappe.db.set_value(BOOKING, name, "external", json.dumps(data), update_modified=False)


def set_calendar_event(booking, host: str, provider: str, event_id: str) -> None:
	"""Remember the provider's event id on the booking's host row, so a reschedule or cancel can find it."""
	check_lock_held()
	name = booking if isinstance(booking, str) else booking.name
	row = frappe.db.get_value("Scheduler Booking Host", {"parent": name, "parenttype": BOOKING, "host": host}, "name")
	if not row:
		raise ValueError("host")
	frappe.db.set_value(
		"Scheduler Booking Host", row, {"calendar_provider": provider or "", "calendar_event_id": event_id or ""}, update_modified=False
	)
