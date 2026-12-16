"""Guest booking API (plan §3.2): the ONLY allow_guest methods in the app.

Rules every method here follows (plan §8, ARCH §4.2, §4.4, §4.5):
- Limits. Every decorator passes seconds=3600. Methods with an event_ref get a per-IP limit and a second,
  IP-independent limit keyed on `event_ref` (separate `endpoint=` so the counters differ). The three token
  methods count on the hashed token through `engine.ratelimit.hit_token` instead of the decorator, because the
  decorator would write the raw token into a cache key name. Only the site config key `scheduler_rl_multiplier`
  scales the limits.
- Not found. An unknown slug, an inactive event type, an inactive host or team, a wrong token and a malformed
  token all give the same NOT_FOUND body. A token that is not 43 URL-safe characters never reaches the database.
- Input. Everything is validated here before the engine runs; INVALID names every bad field. The request body is
  capped at 32 KB (`check_body_size`, also a before_request hook).
- Output. Only what an invitee may see: free slots (never other people's events), the public host card, the
  invitee's own booking. No host email, no key named busy/email/user/host id. The `ics` is METHOD:PUBLISH
  without addresses.
- Failure. An unexpected exception is logged without locals or the token and answered with a generic 500.
"""

import functools
import json
import re
import secrets
import traceback
from datetime import datetime, timedelta, timezone

import frappe
from frappe.utils import validate_email_address

from benchpress_scheduler.api._common import SlotTakenError, invalid, sched_error
from benchpress_scheduler.compat import rate_limit
from benchpress_scheduler.engine import antispam
from benchpress_scheduler.engine import booking as engine
from benchpress_scheduler.engine import ratelimit
from benchpress_scheduler.engine import slots as _slots
from benchpress_scheduler.engine import tz as _tz
from benchpress_scheduler.engine.validation import get_json_field, known_zone, site_photo, utcnow
from benchpress_scheduler.notify import ics
from benchpress_scheduler.permissions import _my_host, _my_teams

_MOD = "benchpress_scheduler.api.public"
_EVENT_REF = re.compile(r"^(?:h/[a-z0-9-]{1,80}(?:/[a-z0-9-]{1,80})?|t/[a-z0-9-]{1,80}/[a-z0-9-]{1,80})$")
_MONTH = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
_START = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
_IDEMPOTENCY = re.compile(r"^[A-Za-z0-9_-]{16,64}$")
_EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,189}\.[^@\s]{2,}$")
_ANSWER_KEY = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

MAX_BODY_BYTES = 32 * 1024
MAX_ANSWERS_BYTES = 8 * 1024
MAX_ANSWER_KEYS = 50
EMAIL_ATTEMPTS_PER_HOUR = 5
# Booking attempts per hour on one event link, from everyone (SEC-04: was 300). Reaching it closes the link until the
# hour ends, so it is a flood ceiling; the per-IP, per-email, per-owner and form-stamp limits do the everyday work.
CREATE_PER_EVENT_REF = 100

EVENT = "Scheduler Event Type"
HOST = "Scheduler Host"
TEAM = "Scheduler Team"

_L = ratelimit.scaled


class GuestFailure(frappe.ValidationError):
	"""Generic answer to an unexpected exception: 500, no detail."""

	http_status_code = 500


# ------------------------------------------------------------------------------------------ plumbing
def check_body_size() -> None:
	"""Refuse a request body over 32 KB (INVALID, field `body`). Runs as a before_request hook for the guest
	methods, so it is cheap and happens before the rate limiter and any database work; the methods call it too."""
	request = getattr(frappe.local, "request", None)
	if request is None:
		return
	size = request.content_length
	if size is None:
		size = len(request.get_data(cache=True) or b"")
	if size > MAX_BODY_BYTES:
		invalid(frappe._("The request is too large."), ["body"])


def before_request() -> None:
	"""hooks.before_request: size check for the six guest methods."""
	request = getattr(frappe.local, "request", None)
	if request is not None and request.method == "POST" and f"{_MOD}." in (request.path or ""):
		check_body_size()


def _not_found():
	sched_error("NOT_FOUND", frappe._("Not found."))


def _guard(fn):
	"""Size check, then run; an unexpected exception is logged as type + call sites only (no locals, no message:
	either could hold the token) and answered with a generic 500."""

	@functools.wraps(fn)
	def wrapper(*args, **kwargs):
		check_body_size()
		try:
			return fn(*args, **kwargs)
		except (frappe.ValidationError, frappe.DoesNotExistError, frappe.PermissionError, frappe.RateLimitExceededError):
			raise
		except Exception as exc:
			sites = "; ".join(
				f"{f.filename.rsplit('/', 1)[-1]}:{f.lineno} {f.name}" for f in traceback.extract_tb(exc.__traceback__)[-6:]
			)
			frappe.log_error(title="Guest API failure", message=f"{fn.__name__}: {type(exc).__name__} at {sites}")
			frappe.local.response["sched_error"] = {"code": "INVALID", "data": {"fields": []}}
			raise GuestFailure(frappe._("Something went wrong. Please try again.")) from None

	return wrapper


def _check_event_ref(event_ref: str):
	if not isinstance(event_ref, str) or len(event_ref) > 200 or not _EVENT_REF.match(event_ref):
		_not_found()


def _check_start(start: str) -> list[str]:
	if not isinstance(start, str) or not _START.match(start):
		return ["start"]
	try:
		datetime.strptime(start, "%Y-%m-%dT%H:%M:%SZ")
	except ValueError:
		return ["start"]
	return []


def _check_idempotency(idempotency_key: str) -> list[str]:
	if not isinstance(idempotency_key, str) or not _IDEMPOTENCY.match(idempotency_key):
		return ["idempotency_key"]
	return []


def _token_gate(scope: str, token: str, limit: int) -> None:
	"""Count on the hashed token; a malformed token is a generic not-found with no database call."""
	ratelimit.hit_token(scope, token, limit)
	if not ratelimit.looks_like_token(token):
		_not_found()


def _unknown_token(scope: str, token: str, limit: int) -> None:
	"""A well-shaped token that opened nothing counts one more (unknown tokens count double)."""
	ratelimit.hit_unknown_token(scope, token, limit)
	# the engine's own not-found already queued a message; drop it so a guessed token answers with the same body
	# as a malformed one (one message, not two). Found by the T-39 token probe.
	frappe.clear_last_message()
	_not_found()


def _host_card(row) -> dict:
	return {"display_name": row.display_name or "", "photo": site_photo(row.photo)}


# --------------------------------------------------------------------------------------- resolution
def _owner_of(ev):
	"""(kind, row) of the event type's owner when it is active, else None. Hosts: {display_name, photo, bio};
	teams: {title, logo}."""
	if ev.owner_kind == "Team":
		row = frappe.db.get_value(TEAM, ev.team, ["title", "logo", "is_active"], as_dict=True) if ev.team else None
		return ("team", row) if row and row.is_active else None
	row = (
		frappe.db.get_value(HOST, ev.host, ["display_name", "photo", "bio", "is_active", "user"], as_dict=True)
		if ev.host
		else None
	)
	return ("host", row) if row and row.is_active and _signed_in(row.user) else None


def _signed_in(user) -> bool:
	"""R-07: a host whose Frappe user is disabled has left; their pages answer "not found" like a switched-off host."""
	return bool(user and frappe.db.get_value("User", user, "enabled"))


def _can_preview(ev, owner) -> bool:
	"""preview=1 shows an inactive event to its signed-in owner or an admin."""
	from benchpress_scheduler.api._common import is_admin

	user = frappe.session.user
	if not user or user == "Guest":
		return False
	if is_admin(user):
		return True
	if ev.owner_kind == "Host" and ev.host:
		return frappe.db.get_value(HOST, ev.host, "user") == user
	if ev.owner_kind == "Team" and ev.team:
		# the owner of a team type is its manager (plan §2.4)
		return ev.team in _my_teams(_my_host(user), managers_only=True)
	return False


def _resolve_event(event_ref: str, preview: bool = False):
	"""(event doc, (kind, owner row)) for an event ref, or NOT_FOUND. One body for every reason."""
	ev = engine.resolve_event_ref(event_ref)
	if not ev and preview:
		name = frappe.db.get_value(EVENT, {"route_key": event_ref}, "name") if _EVENT_REF.match(event_ref) else None
		ev = frappe.get_doc(EVENT, name) if name else None
		if ev:
			if _can_preview(ev, None):
				if ev.owner_kind == "Team":
					row = frappe.db.get_value(TEAM, ev.team, ["title", "logo", "is_active"], as_dict=True)
					return ev, ("team", row) if row else _not_found()
				row = frappe.db.get_value(HOST, ev.host, ["display_name", "photo", "bio", "is_active", "user"], as_dict=True)
				return ev, ("host", row) if row else _not_found()
			ev = None
	if not ev:
		_not_found()
	owner = _owner_of(ev)
	if not owner:
		_not_found()
	return ev, owner


def _window(ev, now: datetime | None = None) -> tuple[str, str]:
	"""(first_month, last_month) as YYYY-MM, in UTC."""
	now = now or utcnow()
	days = int(ev.window_days or 0)
	if days <= 0:
		days = int(frappe.get_cached_doc("Scheduler Settings").default_window_days or 30)
	return now.strftime("%Y-%m"), (now + timedelta(days=days)).strftime("%Y-%m")


def _next_month(month: str) -> str:
	y, m = int(month[:4]), int(month[5:7])
	return f"{y + (m == 12)}-{1 if m == 12 else m + 1:02d}"


def _questions(ev) -> list[dict]:
	return [
		{
			"key": q.key,
			"label": q.label or "",
			"type": q.type or "short text",
			"required": 1 if q.required else 0,
			"options": [o.strip() for o in (q.options or "").split("\n") if o.strip()],
		}
		for q in ev.get("questions") or []
	]


# --------------------------------------------------------------------------------------------- page
@frappe.whitelist(allow_guest=True, methods=["GET"])
@rate_limit(limit=_L(300), seconds=3600, ip_based=True, endpoint=f"{_MOD}.get_public_page")
@rate_limit(
	key="event_ref", limit=_L(12000), seconds=3600, ip_based=False, endpoint=f"{_MOD}.get_public_page.event_ref"
)
@_guard
def get_public_page(event_ref: str, preview: int = 0):
	_check_event_ref(event_ref)
	parts = event_ref.split("/")
	if parts[0] == "h" and len(parts) == 2:
		row = frappe.db.get_value(HOST, {"slug": parts[1], "is_active": 1}, ["name", "display_name", "photo", "bio", "user"], as_dict=True)
		if not row or not _signed_in(row.user):
			_not_found()
		events = frappe.get_all(  # guest page by design (plan §8): only active, non-secret types of this host
			EVENT,
			filters={"host": row.name, "owner_kind": "Host", "is_active": 1, "is_secret": 0},
			fields=["slug", "title", "duration_minutes", "color", "kind", "location_type"],
			order_by="title asc, name asc",
			limit_page_length=100,
		)
		return {
			"host": {**_host_card(row), "bio": (row.bio or "")[:1000]},
			"events": [
				{
					"slug": e.slug,
					"title": e.title,
					"duration_minutes": int(e.duration_minutes),
					"color": e.color or "",
					"kind": e.kind,
					"location_type": e.location_type or "",
				}
				for e in events
			],
		}
	ev, (kind, owner) = _resolve_event(event_ref, preview=bool(preview))
	first, last = _window(ev)
	if kind == "host":
		who = {"host": {**_host_card(owner), "bio": (owner.bio or "")[:1000]}}
	else:
		who = {"team": {"display_name": owner.title or "", "title": owner.title or "", "logo": site_photo(owner.logo)}}
	return {
		**who,
		"event": {
			"title": ev.title,
			"description": ev.description or "",
			"duration_minutes": int(ev.duration_minutes),
			"color": ev.color or "",
			"kind": ev.kind,
			"location_type": ev.location_type or "",
			"questions": _questions(ev),
			"show_seats_left": bool(ev.kind == "Group" and ev.show_seats_left),
			"requires_confirmation": bool(ev.requires_confirmation),
			"first_month": first,
			"last_month": last,
			"noindex": bool(ev.is_secret),
			# SEC-04: the booking page sends this back; a booking needs at least MIN_FILL_SECONDS after it
			"form_stamp": antispam.make_stamp(event_ref),
			"min_fill_seconds": antispam.MIN_FILL_SECONDS,
			"captcha_site_key": antispam.captcha_site_key(),
		},
	}


# --------------------------------------------------------------------------------------------- slots
def _month_slots(ev, month: str, exclude_booking: str | None = None) -> list[dict]:
	return _slots.get_month_slots(ev, month, exclude_booking=exclude_booking)


@frappe.whitelist(allow_guest=True, methods=["GET", "POST"])
@rate_limit(limit=_L(100), seconds=3600, ip_based=True, endpoint=f"{_MOD}.get_slots")
@rate_limit(key="event_ref", limit=_L(6000), seconds=3600, ip_based=False, endpoint=f"{_MOD}.get_slots.event_ref")
@_guard
def get_slots(event_ref: str, month: str, reschedule_token: str = "", preview: int = 0):
	# A token never sits in a query string (V-02): refuse before any lookup.
	if reschedule_token and getattr(frappe.request, "method", "POST") == "GET":
		invalid(frappe._("Send the reschedule token with POST."), ["reschedule_token"])
	_check_event_ref(event_ref)
	if not isinstance(month, str) or not _MONTH.match(month):
		invalid(frappe._("Month must look like 2026-12."), ["month"])
	exclude = None
	if reschedule_token:
		_token_gate("public.get_slots", reschedule_token, 60)
		# R-08: a booking can be moved even after its event type or host was switched off, so the event comes from
		# the booking, not from the public page (which answers "not found" for those)
		own = engine.get_by_token(reschedule_token)
		if own and not (own.status in engine.ACTIVE and own.end_utc > utcnow()):
			own = None  # a cancelled or ended booking cannot be moved, so its token lists no times (as can_reschedule)
		ev = frappe.get_doc(EVENT, own.event_type) if own else None
		if not ev or ev.route_key != event_ref:
			_unknown_token("public.get_slots", reschedule_token, 60)
		exclude = own.name
	else:
		ev, _owner = _resolve_event(event_ref, preview=bool(preview))
		if not ev.is_active:
			# Only reachable through _resolve_event's preview path (signed-in owner or admin). The flag is flipped on
			# this in-memory copy so the owner sees the times; the document is never saved and create_booking stays
			# closed.
			ev.is_active = 1
	first, last = _window(ev)
	if not first <= month <= _next_month(last):
		invalid(frappe._("That month is outside the booking window."), ["month"])
	return {
		"month": month,
		"duration_minutes": int(ev.duration_minutes),
		"slots": _month_slots(ev, month, exclude),
	}


def _slot_taken_with_slots(exc: SlotTakenError, ev, start: str, exclude: str | None):
	"""SLOT_TAKEN carries the refreshed slots of the month that was asked for."""
	month = start[:7] if isinstance(start, str) and _MONTH.match(start[:7]) else utcnow().strftime("%Y-%m")
	try:
		slots = _month_slots(ev, month, exclude)
	except Exception:
		slots = []
	err = frappe.local.response.get("sched_error") or {"code": "SLOT_TAKEN", "data": {}}
	err["data"] = {**(err.get("data") or {}), "month": month, "slots": slots}
	frappe.local.response["sched_error"] = err


# ----------------------------------------------------------------------------------------- bookings
def _booking_answer(result, doc=None) -> dict:
	booking = doc or result.booking
	view = engine.public_view(booking)
	return {
		"booking": view,
		"manage_token": result.manage_token or "",
		"ics": ics.for_browser(booking, view),
		"replayed": bool(result.replayed),
	}


def _fake_success(ev, owner, start: str, tz: str, name: str) -> dict:
	"""The honeypot answer: the shape of a real success, nothing stored (and no real token)."""
	try:
		begin = datetime.strptime(start, "%Y-%m-%dT%H:%M:%SZ")
	except (ValueError, TypeError):
		begin = utcnow() + timedelta(days=1)
	end = begin + timedelta(minutes=int(ev.duration_minutes))
	status = "Pending" if ev.requires_confirmation else "Confirmed"
	kind, row = owner
	return {
		"booking": {
			"uid": "bk_" + frappe.generate_hash(length=24),
			"status": status,
			"event_title": ev.title,
			"kind": ev.kind,
			"color": ev.color or "",
			"start": _tz.iso_z(begin),
			"end": _tz.iso_z(end),
			"duration_minutes": int(ev.duration_minutes),
			"invitee_tz": tz if known_zone(tz) else "UTC",
			"hosts": [_host_card(row)] if kind == "host" else [],
			"location_type": ev.location_type or "",
			"location_text": "",
			"join_url": "",
			"conference_state": "None",
			"can_reschedule": status == "Confirmed",
			"can_cancel": status == "Confirmed",
		},
		"manage_token": secrets.token_urlsafe(32),
		"ics": "",
		"replayed": False,
	}


def _existing_seat(ev, start, email) -> str | None:
	"""The active seat this email already holds in this group session, if any. None when the session is full, so a
	full session answers SLOT_TAKEN to a seat holder as it does to anybody else."""
	if ev.kind != "Group":
		return None
	try:
		begin = datetime.strptime(start, "%Y-%m-%dT%H:%M:%SZ")
	except (TypeError, ValueError):
		return None
	seat = frappe.db.get_value(
		"Scheduler Booking",
		{
			"event_type": ev.name,
			"invitee_email": str(email or "").strip().lower(),
			"start_utc": begin,
			"status": ("in", ["Pending", "Confirmed"]),
			"end_utc": (">", utcnow()),
		},
		"name",
	)
	if not seat:
		return None
	taken = frappe.db.count(
		"Scheduler Booking", {"session_key": engine.session_key_for(ev.name, begin), "status": ("in", list(engine.ACTIVE))}
	)
	return seat if taken < int(ev.seats or 0) else None


def _seat_answer(ev, seat: str, tz: str) -> dict:
	"""SEC-11: the answer to "book a seat" for an email that already holds one. It is what a new booking of this event
	would get (status from the event's approval rule, the session's shared link only when a new seat would be confirmed,
	one seat fewer left), with a fresh uid and token and an .ics, so the caller cannot tell whether that email is
	registered or learn the holder's status. Nothing is stored and no mail is sent; the seat holder keeps their own
	link. The token opens nothing, which still tells a seat holder from a new address (residual risk, THREAT-MODEL)."""
	doc = frappe.get_doc("Scheduler Booking", seat)
	uid = "bk_" + frappe.generate_hash(length=24)
	status = "Pending" if ev.requires_confirmation else "Confirmed"
	view = {**engine.public_view(doc), "uid": uid, "invitee_tz": tz if known_zone(tz) else "UTC", "status": status}
	if status == "Pending":
		view["join_url"] = ""
	if "seats_left" in view:
		view["seats_left"] = max(view["seats_left"] - 1, 0)
	stand_in = frappe._dict(
		status=status, start_utc=doc.start_utc, end_utc=doc.end_utc, ics_uid=uid, booking_uid=uid, created_at_utc=utcnow(), sequence=0
	)
	return {"booking": view, "manage_token": secrets.token_urlsafe(32), "ics": ics.for_browser(stand_in, view), "replayed": False}


def _validate_create(start, name, email, tz, answers, consent, idempotency_key, ev) -> None:
	bad = _check_start(start)
	if not isinstance(name, str) or not 1 <= len(name.strip()) <= 100 or _CONTROL.search(name):
		bad.append("name")
	if not isinstance(email, str) or len(email) > 254 or not _EMAIL.match(email.strip()) or not validate_email_address(email.strip()):
		bad.append("email")
	if not known_zone(tz):
		bad.append("tz")
	if not isinstance(answers, dict):
		bad.append("answers")
	else:
		qtypes = {q.key: q.type for q in ev.get("questions") or []}
		keys = set(qtypes)
		if len(answers) > MAX_ANSWER_KEYS:
			bad.append("answers")
		else:
			for k, v in answers.items():
				if k not in keys:
					bad.append(f"answers.{k}" if isinstance(k, str) and _ANSWER_KEY.match(k) else "answers")
				elif isinstance(v, str) and len(v) > (2000 if qtypes[k] == "long text" else 1000):
					bad.append(f"answers.{k}")
		try:
			if len(json.dumps(answers, default=str).encode("utf-8")) > MAX_ANSWERS_BYTES:
				bad.append("answers")
		except (TypeError, ValueError):
			bad.append("answers")
	if consent not in (True, False, 0, 1, None):
		bad.append("consent")
	bad += _check_idempotency(idempotency_key)
	if bad:
		invalid(frappe._("Please check the highlighted fields."), list(dict.fromkeys(bad)))


def _spam_checks(ev, event_ref: str, email: str, form_stamp, captcha) -> None:
	"""SEC-04, after the fields are valid and before anything is stored. Cheap checks first; the Turnstile call comes
	before any counter, so with Turnstile configured nobody can use up a stranger's per-email allowance without
	passing it. Without keys (development) anybody can, and the email is never verified: production must run
	Turnstile (THREAT-MODEL, residual risks)."""
	age = antispam.stamp_age(form_stamp, event_ref)
	if age is not None and age < antispam.MIN_FILL_SECONDS:
		invalid(frappe._("That was very quick. Please check your details and book again."), [])
	request = getattr(frappe.local, "request", None)
	ip = getattr(frappe.local, "request_ip", None) if request is not None else None
	if not antispam.verify_captcha(captcha, ip):
		invalid(frappe._("Please complete the check, then confirm again."), ["captcha"])
	if age is None and ip:  # no booking page in front of this request: a tighter per-IP limit
		ratelimit.hit("create_booking.no_stamp_ip", ip, antispam.NO_STAMP_PER_IP)
	ratelimit.hit("create_booking.email", email.strip().lower(), EMAIL_ATTEMPTS_PER_HOUR)
	if antispam.bookings_with_owner_today(ev, email) >= max(1, int(antispam.PER_EMAIL_OWNER_PER_DAY * ratelimit.multiplier())):
		sched_error("RATE_LIMITED", frappe._("Too many requests. Please try again later."))


@frappe.whitelist(allow_guest=True, methods=["POST"])
@rate_limit(limit=_L(20), seconds=3600, ip_based=True, endpoint=f"{_MOD}.create_booking")
@rate_limit(key="event_ref", limit=_L(CREATE_PER_EVENT_REF), seconds=3600, ip_based=False, endpoint=f"{_MOD}.create_booking.event_ref")
@_guard
def create_booking(
	event_ref: str,
	start: str,
	name: str,
	email: str,
	tz: str,
	answers: dict,
	consent: bool,
	idempotency_key: str,
	website: str = "",
	form_stamp: str = "",
	captcha: str = "",
):
	_check_event_ref(event_ref)
	ev, owner = _resolve_event(event_ref)
	if website:  # honeypot: looks like success, creates nothing
		return _fake_success(ev, owner, start, tz, name)
	_validate_create(start, name, email, tz, answers, consent, idempotency_key, ev)
	_spam_checks(ev, event_ref, email, form_stamp, captcha)
	seat = _existing_seat(ev, start, email)
	if seat and not frappe.db.exists("Scheduler Booking", {"idempotency_key": idempotency_key}):  # a retry replays
		return _seat_answer(ev, seat, tz)
	try:
		result = engine.create(
			ev,
			start,
			name=name,
			email=email,
			tz=tz,
			answers=answers,
			consent=bool(consent),
			idempotency_key=idempotency_key,
			created_by="Invitee",
		)
	except SlotTakenError as exc:
		_slot_taken_with_slots(exc, ev, start, None)
		raise
	except frappe.ValidationError:
		seat = _existing_seat(ev, start, email)  # a seat taken by a parallel request with the same email
		if not seat:
			raise
		frappe.clear_last_message()
		frappe.local.response.pop("sched_error", None)
		return _seat_answer(ev, seat, tz)
	return _booking_answer(result)


@frappe.whitelist(allow_guest=True, methods=["POST"])
@rate_limit(limit=_L(60), seconds=3600, ip_based=True, endpoint=f"{_MOD}.get_booking")
@_guard
def get_booking(token: str):
	_token_gate("public.get_booking", token, 60)
	doc = engine.get_by_token(token)
	if not doc:
		_unknown_token("public.get_booking", token, 60)
	view = engine.public_view(doc)
	return {
		"booking": {**view, "invitee_name": doc.invitee_name or ""},
		"invitee_email": doc.invitee_email or "",
		"answers": get_json_field(doc.answers),
		"event_ref": frappe.db.get_value(EVENT, doc.event_type, "route_key") or "",
		"ics": ics.for_browser(doc, view),
	}


@frappe.whitelist(allow_guest=True, methods=["POST"])
@rate_limit(limit=_L(20), seconds=3600, ip_based=True, endpoint=f"{_MOD}.reschedule_booking")
@_guard
def reschedule_booking(token: str, start: str, idempotency_key: str):
	_token_gate("public.reschedule_booking", token, 20)
	bad = _check_start(start) + _check_idempotency(idempotency_key)
	if bad:
		invalid(frappe._("Please check the highlighted fields."), bad)
	try:
		result = engine.reschedule_by_token(token, start, idempotency_key)
	except SlotTakenError as exc:
		own = engine.get_by_token(token)
		if own:
			_slot_taken_with_slots(exc, frappe.get_doc(EVENT, own.event_type), start, own.name)
		raise
	except frappe.DoesNotExistError:
		_unknown_token("public.reschedule_booking", token, 20)
	return _booking_answer(result)


@frappe.whitelist(allow_guest=True, methods=["POST"])
@rate_limit(limit=_L(20), seconds=3600, ip_based=True, endpoint=f"{_MOD}.cancel_booking")
@_guard
def cancel_booking(token: str, reason: str = ""):
	_token_gate("public.cancel_booking", token, 20)
	if not isinstance(reason, str) or len(reason) > 500:
		invalid(frappe._("Reason is too long."), ["reason"])
	try:
		doc = engine.cancel_by_token(token, reason)
	except frappe.DoesNotExistError:
		_unknown_token("public.cancel_booking", token, 20)
	return {"booking": {"uid": doc.booking_uid, "status": doc.status}}
