"""Booking mail: confirmation, request received, rescheduled, cancelled, reminder (plan §3.8, T-19).

``run_job(job)`` is the handler of every ``kind == "mail"`` Scheduler Job. One job is one message to one
person: the invitee, or one host. It renders ``templates/emails/bp_scheduler_<kind>.html`` in the recipient's time
zone and the site language, attaches the invitation ``.ics`` for the invitee (confirmation, rescheduled, cancelled),
and hands it to ``frappe.sendmail`` (``add_unsubscribe_link=0``, a pass-through wrapper, so Frappe adds no footer;
``compat.whole_html`` before Frappe 16.50).
Frappe renders ``template`` with ``args``: the ``.html`` as the HTML part and the written ``.txt`` twin as the text part
(plan 40 §3.5, D-28). The Email Queue
row is written in the job's transaction and sent by ``_send_after_commit`` as soon as the job commits, not at
Frappe's next queue flush (every 4 minutes by default). The job reads ``Sending`` until that row is sent or fails
(``notify/delivery.py``); a mail the server does not take at once stays in the queue for Frappe's own retries.

Sender rule: an enabled outgoing Email Account whose address is the host's gives ``From`` = host. Otherwise
``From`` is the default account's address with the host's display name, and ``Reply-To`` is the host. With
no outgoing account the job fails with "Email is not set up" and the booking stays Confirmed.

Nothing here logs or copies the manage token: it is read from the job's hand-off field into a local named
``manage_token`` (the traceback sanitizer hides such names) and only ever lands in the mail body. A mail that carries it
is queued with ``redact_message_after_send``: Frappe drops the stored body once the server took it (SEC-05,
``notify/redact.py`` covers mail that failed for good, and does it all on a Frappe before 16.28).
"""

from __future__ import annotations

import os
import re
from datetime import timedelta
from email.utils import formataddr

import frappe
from frappe.utils import format_date, get_url

from benchpress_scheduler.compat import MAIL_REDACTION, print_language, whole_html
from benchpress_scheduler.engine import history
from benchpress_scheduler.engine import tz as _tz
from benchpress_scheduler.engine.validation import plural, utcnow
from benchpress_scheduler.integrations.base import ProviderError, log_error_redacted
from benchpress_scheduler.notify import ics
from benchpress_scheduler.notify.brand import mail_brand
from benchpress_scheduler.notify.hosts import get_booking_hosts, get_organizer
from benchpress_scheduler.notify.tokens import mail_tokens

# Frappe finds "templates/emails/<name>.html" and ".txt" in every app (frappe/utils/jinja.py get_email_from_template);
# the bp_scheduler_ prefix keeps the names apart from other apps' templates. The layout and partials sit in
# templates/emails/bp_scheduler/ and are loaded through the app-prefixed path.
TEMPLATE_PREFIX = "bp_scheduler_"
TEMPLATE_DIR = "benchpress_scheduler/templates/emails"
LAYOUT_DIR = TEMPLATE_DIR + "/bp_scheduler"
WRAPPER = LAYOUT_DIR + "/wrapper.html"
KIND_BY_ACTION = {
	"created": "confirmation",
	"pending": "request_received",
	"rescheduled": "rescheduled",
	"cancelled": "cancelled",
	"reminder": "reminder",
}
INVITATION_KINDS = ("confirmation", "rescheduled")
# R-01: the booking status a mail still makes sense for when its job runs. A late or retried "Confirmed" mail of a
# cancelled booking would put the meeting back in the invitee's calendar. "request_received" carries the only manage
# link of a request, so it still goes when the host accepted before the job ran.
SEND_WHEN = {
	"confirmation": ("Confirmed",),
	"rescheduled": ("Confirmed", "Pending"),
	"request_received": ("Pending", "Confirmed"),
	"reminder": ("Confirmed",),
}
# SEC-04: booking mail a guest can trigger to any address they type. At most this many per address in 24 hours; past
# it the job is Skipped with the reason, the booking itself stands.
GUEST_TRIGGERED_KINDS = ("confirmation", "request_received", "rescheduled")
RECIPIENT_MAILS_PER_DAY = 10
_CTRL = re.compile(r"[\x00-\x1f\x7f  ]")
_NAME_UNSAFE = re.compile(r"[\"<>\\,;:@()\[\]]")
BOOKING = "Scheduler Booking"


# --------------------------------------------------------------------------- small text helpers


def clean_text(value, limit: int = 150) -> str:
	"""One line of plain text: control characters (CR, LF included) become spaces, runs collapse."""
	return " ".join(_CTRL.sub(" ", str(value or "")).split())[:limit]


def display_name(value, limit: int = 60) -> str:
	"""A name safe inside a From header: no quotes, brackets, separators, '@' or control characters."""
	return " ".join(_NAME_UNSAFE.sub(" ", clean_text(value, 200)).split())[:limit]


def site_language() -> str:
	return frappe.get_system_settings("language") or "en"


def redact_after_send(carries_manage_link: bool) -> dict:
	"""Frappe drops the stored body of such a mail once sent (16.28); before that notify/redact.py does it."""
	return {"redact_message_after_send": carries_manage_link} if MAIL_REDACTION else {}


def mail_language():
	"""Render in the site language. A background job settles its own language (the queuing user's) on its first
	translation; print_language settles that first, so it cannot undo the switch mid-mail."""
	return print_language(site_language())


# --------------------------------------------------------------------------- times

# Babel patterns (frappe.utils.format_date): day and month names in the language being rendered.
LONG_DATE = "EEEE d MMMM yyyy"
SHORT_DATE = "EEE d MMM"


def _fmt_time(dt, hour12: bool) -> str:
	if hour12:
		return f"{dt.hour % 12 or 12}:{dt:%M} {'am' if dt.hour < 12 else 'pm'}"
	return f"{dt:%H:%M}"


def gmt_offset(dt) -> str:
	"""'GMT+5:30', 'GMT-5', 'GMT': the offset as the booking page writes it. Letter abbreviations are not used:
	IST alone can mean India, Ireland or Israel."""
	minutes = int(dt.utcoffset().total_seconds() // 60) if dt.utcoffset() is not None else 0
	if not minutes:
		return "GMT"
	sign = "+" if minutes > 0 else "-"
	h, m = divmod(abs(minutes), 60)
	return f"GMT{sign}{h}" + (f":{m:02d}" if m else "")


def _zone_label(dt, zone) -> str:
	name = _tz.canonical(getattr(zone, "key", None) or "UTC")
	if name in ("UTC", "Etc/UTC"):
		return "UTC"
	return f"{name}, {gmt_offset(dt)}"


def when_text(start, end, tz_name: str, hour12: bool) -> str:
	"""'Tuesday 8 December 2026, 10:30 to 11:00 (Asia/Kolkata, GMT+5:30)' in the recipient's zone."""
	zone = _tz.zone(tz_name)
	s, e = _tz.utc_to_local(start, zone), _tz.utc_to_local(end, zone)
	day = format_date(s, LONG_DATE)
	if s.date() == e.date():
		span = f"{_fmt_time(s, hour12)} to {_fmt_time(e, hour12)}"
		return f"{day}, {span} ({_zone_label(s, zone)})"
	return f"{day}, {_fmt_time(s, hour12)} to {format_date(e, LONG_DATE)}, {_fmt_time(e, hour12)} ({_zone_label(s, zone)})"


def when_parts(start, end, tz_name: str, hour12: bool) -> dict:
	"""The time well's lines in the recipient's zone: day_text "Thursday 17 December 2026", time_text "9:00 to 9:30
	(Asia/Kolkata, GMT+5:30)", start_text "9:00". A meeting that crosses midnight is one line: day_text is the whole
	when_text and time_text is empty."""
	zone = _tz.zone(tz_name)
	s, e = _tz.utc_to_local(start, zone), _tz.utc_to_local(end, zone)
	start_text = _fmt_time(s, hour12)
	if s.date() != e.date():
		return {"day_text": when_text(start, end, tz_name, hour12), "time_text": "", "start_text": start_text}
	return {
		"day_text": format_date(s, LONG_DATE),
		"time_text": f"{start_text} to {_fmt_time(e, hour12)} ({_zone_label(s, zone)})",
		"start_text": start_text,
	}


# The Where row when the booking has no place text of its own (ux spec §8.2 `{where}`).
WHERE_LABEL = {
	"Jitsi": "Jitsi video",
	"Google Meet": "Google Meet",
	"Custom link": "Video meeting",
	"Phone": "Phone",
	"In person": "In person",
}
LATE_LINK_TYPES = ("Google Meet",)


def where_text(view: dict) -> str:
	"""The place in words. A custom link that is the join link itself is not repeated: the button carries it."""
	kind = view.get("location_type") or ""
	text = clean_text(view.get("location_text"), 300)
	if text and kind == "Custom link" and re.match(r"^https?://", text):
		text = ""
	return text or WHERE_LABEL.get(kind, "")


def short_date(start, tz_name: str) -> str:
	return format_date(_tz.utc_to_local(start, _tz.zone(tz_name)), SHORT_DATE)


def relative_text(start, now, tz_name: str) -> str:
	"""'in 30 minutes', 'in about 3 hours', 'tomorrow', 'in 3 days': chosen from the time left."""
	minutes = int((start - now).total_seconds() // 60)
	if minutes < 60:
		n = max(minutes, 1)
		return plural(n, "in {0} minute", "in {0} minutes")
	if minutes < 24 * 60:
		n = round(minutes / 60)
		return plural(n, "in about {0} hour", "in about {0} hours")
	zone = _tz.zone(tz_name)
	days = (_tz.utc_to_local(start, zone).date() - _tz.utc_to_local(now, zone).date()).days
	return "tomorrow" if days <= 1 else plural(days, "in {0} day", "in {0} days")


# --------------------------------------------------------------------------- context


def _settings() -> dict:
	settings = frappe.get_cached_doc("Scheduler Settings")
	return {"time_format": settings.time_format or "24 h", "show_powered_by": settings.show_powered_by}


def _logo_size(path: str):
	"""(width, height) in px of a logo the site serves from /files/, or None when it cannot be read."""
	file = _served_path(path) if path.startswith("/files/") else None
	if not file:
		return None
	try:
		from PIL import Image

		with Image.open(file) as image:
			return image.size
	except Exception:
		return None


# The logo on its plate, as one image (finding email 1, T-53). A client that forces dark mode (Gmail and Outlook apps,
# Chromium's auto dark) darkens a plate drawn in HTML along with the card, and a dark logo on it is lost; it leaves
# image pixels alone. So the plate is drawn into a copy of the logo: paper-2, 8 px around it, 8 px corners, at twice
# the size shown. The copy is made once per logo file and plate colour, under the site's public files.
PLATE_DIR = "bp-mail"
PLATE_PAD = 8
PLATE_RADIUS = 8
PLATE_SCALE = 2
PLATE_VERSION = b"plate-1"


def _served_path(path: str) -> str | None:
	"""The file behind a logo the site serves itself (/files/... public files, /assets/... app assets), else None."""
	from urllib.parse import unquote

	clean = unquote((path or "").split("?")[0])
	if ".." in clean:
		return None
	if clean.startswith("/files/"):
		return frappe.get_site_path("public", clean.lstrip("/"))
	if clean.startswith("/assets/"):
		return os.path.join(frappe.local.sites_path, clean.lstrip("/"))
	return None


def plated_logo(path: str) -> tuple[str, tuple[int, int]] | None:
	"""("/files/bp-mail/logo-<hash>.png", (width, height) shown) for a logo the site serves, drawn on its light plate;
	None for a logo elsewhere or a file PIL cannot read (an SVG): the mail then draws the plate in HTML."""
	src = _served_path(path)
	if not src:
		return None
	try:
		import hashlib
		import io

		from PIL import Image, ImageDraw

		from benchpress_scheduler.notify.brand import logo_box

		with open(src, "rb") as fh:
			raw = fh.read()
		plate = mail_tokens()["paper-2"]
		name = "logo-" + hashlib.sha1(raw + plate.encode() + PLATE_VERSION).hexdigest()[:16] + ".png"
		with Image.open(io.BytesIO(raw)) as image:
			logo = image.convert("RGBA")
		w, h = logo_box(*logo.size)
		shown = (w + 2 * PLATE_PAD, h + 2 * PLATE_PAD)
		folder = frappe.get_site_path("public", "files", PLATE_DIR)
		out = os.path.join(folder, name)
		if not os.path.exists(out):
			s = PLATE_SCALE
			canvas = Image.new("RGBA", (shown[0] * s, shown[1] * s), (0, 0, 0, 0))
			fill = tuple(int(plate[i : i + 2], 16) for i in (1, 3, 5)) + (255,)
			ImageDraw.Draw(canvas).rounded_rectangle((0, 0, canvas.width - 1, canvas.height - 1), radius=PLATE_RADIUS * s, fill=fill)
			canvas.alpha_composite(logo.resize((w * s, h * s), Image.LANCZOS), (PLATE_PAD * s, PLATE_PAD * s))
			os.makedirs(folder, exist_ok=True)
			tmp = f"{out}.{os.getpid()}.tmp"
			canvas.save(tmp, "PNG", optimize=True)
			os.replace(tmp, out)  # two workers may draw the same logo: the last whole file wins
		return f"/files/{PLATE_DIR}/{name}", shown
	except Exception:
		log_error_redacted("Scheduler: drawing the mail logo plate failed")
		return None


def _brand(settings: dict) -> dict:
	from benchpress_scheduler.branding import get_branding

	b = get_branding()
	logo = b.get("logo") or ""
	logo_dark = b.get("logo_dark") or ""
	plated = plated_logo(logo) if logo.startswith("/") else None
	return mail_brand(
		{
			"name": b.get("organisation_name"),
			"logo_url": get_url(plated[0]) if plated else (get_url(logo) if logo.startswith("/") else logo),
			"logo_plated": bool(plated),
			"logo_dark_url": get_url(logo_dark) if logo_dark.startswith("/") else logo_dark,
			# width and height attributes for classic Outlook (T-22): the plated image's, or the logo file's
			"logo_size": plated[1] if plated else _logo_size(logo),
			"primary_color": b.get("primary_color"),
			"footer_text": b.get("email_footer_text"),
			"show_powered_by": settings.get("show_powered_by") not in (0, "0", None, False),
		}
	)


def _answers(booking) -> list[dict]:
	raw = frappe.parse_json(booking.answers or "{}")
	if not isinstance(raw, dict):
		return []
	labels = {
		q.key: q.label
		for q in (frappe.get_all("Scheduler Event Question", filters={"parent": booking.event_type}, fields=["key", "label"]))
	}
	out = []
	for key, value in raw.items():
		if isinstance(value, (list, tuple)):
			value = ", ".join(str(v) for v in value)
		text = str(value if value is not None else "").strip()
		if text:
			out.append({"label": clean_text(labels.get(key) or key, 80), "value": text[:2000]})
	return out


def _book_again_url(booking) -> str:
	row = frappe.db.get_value("Scheduler Event Type", booking.event_type, ["route_key", "is_active"], as_dict=True)
	if not row or not row.is_active or not row.route_key:
		return ""
	kind, _, rest = row.route_key.partition("/")
	return get_url("/book/" + ("team/" + rest if kind == "t" else rest))


def _who_cancelled(booking, hosts) -> str:
	"""The invitee (Guest) by name; a host or admin as the organizer's public name; the system as "The host"."""
	actor = next((h.actor for h in reversed(history.get_entries(booking)) if h.action in ("cancelled", "declined", "expired")), "")
	if actor == "Guest":
		return clean_text(booking.invitee_name, 100)
	org = get_organizer(hosts)
	return clean_text(org["display_name"], 100) if org and actor != "Administrator" else "The host"


def _old_when(booking, tz_name, hour12) -> str:
	for h in reversed(history.get_entries(booking)):
		if h.action == "rescheduled" and h.from_start_utc:
			length = booking.end_utc - booking.start_utc
			return when_text(h.from_start_utc, h.from_start_utc + length, tz_name, hour12)
	return ""


# Send each booking mail as soon as its job commits. Tests that follow a mail the server has not answered yet turn
# it off: under tests Frappe marks a queue row Sent the moment it is "sent", without a mail server.
SEND_AT_ONCE = True


def _send_after_commit(queue_name: str, job_name: str) -> None:
	"""Send one queued booking mail now, then copy the answer onto its job (after-commit hook of the job).

	One hook, in this order, on purpose: ``EmailQueue.send`` commits when it starts, and a separate status hook would
	run on that commit, before the mail left. A mail the server did not take stays in the queue for Frappe's retries
	and the minute sweep; nothing here raises."""
	from benchpress_scheduler.notify.delivery import sync_mail_job

	try:
		frappe.get_doc("Email Queue", queue_name).send()
	except Exception:
		frappe.db.rollback()
		log_error_redacted("Scheduler: sending a booking mail at once failed")  # Frappe's queue flush retries it
	try:
		sync_mail_job(job_name)
	except Exception:
		frappe.db.rollback()
		log_error_redacted("Scheduler: mail status update failed")  # the minute sweep sets it instead


def build_context(
	booking, kind: str, audience: str, *, host: dict | None, manage_token: str, now=None, hosts: list[dict] | None = None
) -> dict:
	"""Everything the template needs (plan §3.8 plus the README variables). Strings are plain text; the
	templates escape them. ``hosts`` is ``get_booking_hosts(booking)`` when the caller already has it."""
	from benchpress_scheduler.engine.booking import public_view

	now = now or utcnow()
	settings = _settings()
	hosts = get_booking_hosts(booking) if hosts is None else hosts
	is_host = audience == "host"
	tz_name = (host or {}).get("timezone") if is_host else booking.invitee_timezone
	tz_name = _tz.canonical(tz_name or "UTC")
	if is_host:
		fmt = (host or {}).get("time_format") or settings["time_format"]
	else:
		fmt = settings["time_format"]
	hour12 = fmt == "12 h"
	view = public_view(booking)
	view["event_title"] = clean_text(view.get("event_title"), 140)
	ctx = {
		"audience": audience,
		"lang": frappe.local.lang or "en",
		"tok": mail_tokens(),
		"brand": _brand(settings),
		"booking": view,
		"when_text": when_text(booking.start_utc, booking.end_utc, tz_name, hour12),
		**when_parts(booking.start_utc, booking.end_utc, tz_name, hour12),
		"where_text": where_text(view),
		# a Google Meet link not made yet: the Where row says it follows
		"link_to_follow": view.get("location_type") in LATE_LINK_TYPES and not view.get("join_url") and kind != "cancelled",
		"host_names": ", ".join(clean_text(h["display_name"], 80) for h in hosts if h["display_name"]),
		"short_date": short_date(booking.start_utc, tz_name),
		"ics_attached": (not is_host) and attaches_ics(kind, booking),
		"pending": booking.status == "Pending",
		"kind": kind,
	}
	if is_host:
		ctx["invitee"] = {"name": clean_text(booking.invitee_name, 100), "email": clean_text(booking.invitee_email, 254)}
		ctx["answers"] = _answers(booking)
		ctx["booking_url"] = get_url(f"/scheduler/bookings/{booking.booking_uid}")
	else:
		ctx["invitee"] = None
		ctx["invitee_first_name"] = clean_text(booking.invitee_name, 100).split(" ")[0] if booking.invitee_name else ""
		if manage_token and kind != "cancelled":
			ctx["manage_token_url"] = get_url(f"/book/r#{manage_token}")
	if kind == "rescheduled":
		ctx["old_when_text"] = _old_when(booking, tz_name, hour12)
	if kind == "cancelled":
		ctx["reason"] = clean_text(booking.cancel_reason, 500)
		if is_host:
			ctx["who_cancelled"] = _who_cancelled(booking, hosts)
		else:
			ctx["book_again_url"] = _book_again_url(booking)
	if kind == "reminder":
		ctx["relative"] = relative_text(booking.start_utc, now, tz_name)
		ctx["short_time"] = _fmt_time(_tz.utc_to_local(booking.start_utc, _tz.zone(tz_name)), hour12)
	return ctx


def attaches_ics(kind: str, booking) -> bool:
	"""The invitee's mail carries the calendar invitation only for a confirmed meeting, or to cancel one. A Pending
	request that moved gets mail only (R-02): no invitation and no join link until the host accepts."""
	if kind == "cancelled":
		return True
	return kind in INVITATION_KINDS and booking.status == "Confirmed"


def subject_for(kind: str, audience: str, ctx: dict) -> str:
	title = ctx["booking"]["event_title"]
	date = ctx["short_date"]
	hosts = ctx["host_names"]
	who = (ctx.get("invitee") or {}).get("name") or "Someone"
	host = audience == "host"
	if ctx.get("link_update"):
		text = f"Updated: {title} with {hosts} on {date}, video link added"
	elif kind == "confirmation":
		text = f"New booking: {who}, {title}, {date}" if host else f"Confirmed: {title} with {hosts} on {date}"
	elif kind == "request_received":
		text = f"Please answer: {who} asked for {title}" if host else f"Request received: {title} on {date}"
	elif kind == "rescheduled":
		moved = "Request moved" if ctx.get("pending") else "Moved"
		text = f"{moved}: {who} changed {title} to {date}" if host else f"{moved}: {title} is now {date}"
	elif kind == "cancelled":
		text = f"Cancelled: {who}, {title}, {date}" if host else f"Cancelled: {title} on {date}"
	else:
		rel = ctx.get("relative") or ""
		text = (
			f"Reminder: {title} with {who} {rel}"
			if host
			else f"Reminder: {title} {rel}, {ctx.get('short_time') or ''}"
		)
	return clean_text(text, 200)


def template_name(kind: str) -> str:
	"""The name frappe.sendmail(template=...) takes: templates/emails/<name>.html and its .txt twin."""
	return TEMPLATE_PREFIX + kind


def render(kind: str, ctx: dict) -> str:
	"""The HTML part as frappe.sendmail renders it from `template` and `args` (tests and the QA renderer use it)."""
	return frappe.render_template(f"{TEMPLATE_DIR}/{template_name(kind)}.html", ctx)


def render_text(kind: str, ctx: dict) -> str:
	"""The written text twin, as Frappe renders it for the text part (tests and the QA renderer use it)."""
	return frappe.render_template(f"{TEMPLATE_DIR}/{template_name(kind)}.txt", ctx)


# --------------------------------------------------------------------------- sender


def sender_for(host: dict | None, *, outgoing=None) -> tuple[str, str | None]:
	"""(From, Reply-To) for mail sent in the host's name. Raises ProviderError("Email is not set up") when
	the site has no outgoing account to use."""
	from frappe.email.doctype.email_account.email_account import EmailAccount

	from benchpress_scheduler.integrations.gmail import is_for_removed_host

	host_email = ics.clean_address((host or {}).get("email"))
	account = outgoing or EmailAccount.find_outgoing(match_by_email=host_email or None)
	if account and is_for_removed_host(account):  # the Gmail of a host who was disabled or lost the role
		account = EmailAccount.find_outgoing()
		if account and is_for_removed_host(account):
			account = None
	if not account or not account.email_id:
		raise ProviderError("no_outgoing_email", False, "Email is not set up")
	name = display_name((host or {}).get("display_name")) or display_name(frappe.db.get_default("site_name") or "")
	if host_email and account.email_id.strip().lower() == host_email.lower():
		return formataddr((name, host_email)) if name else host_email, None
	address = ics.clean_address(account.email_id)
	if not address:
		raise ProviderError("no_outgoing_email", False, "Email is not set up")
	return (formataddr((name, address)) if name else address), (host_email or None)


def _system_sender(account=None) -> str:
	"""From for mail to a host (their booking copies, the reconnect mail): the workspace's brand name
	(Branding organisation_name, else "Benchpress Scheduler") at the outgoing account's address. Never the
	Email Account's own name (`default_sender`): that is an admin's label (plan 8.1 rule 7, fix round 1 D4)."""
	from frappe.email.doctype.email_account.email_account import EmailAccount

	from benchpress_scheduler.branding import get_branding

	account = account or EmailAccount.find_outgoing()
	address = ics.clean_address(account.email_id) if account and account.email_id else ""
	if not address:
		raise ProviderError("no_outgoing_email", False, "Email is not set up")
	name = display_name(get_branding().get("organisation_name")) or "Benchpress Scheduler"
	return formataddr((name, address))


# --------------------------------------------------------------------------- the handler


def _skip(reason: str) -> dict:
	return {"status": "Skipped", "reason": reason}


def recipient_mails_today(address: str) -> int:
	"""Booking mails queued to `address` in the last 24 hours (Email Queue rows that reference a booking)."""
	Q, R = frappe.qb.DocType("Email Queue"), frappe.qb.DocType("Email Queue Recipient")
	rows = (
		frappe.qb.from_(R)
		.join(Q)
		.on(R.parent == Q.name)
		.select(Q.name)
		.distinct()
		.where(R.recipient == address)
		.where(Q.reference_doctype == BOOKING)
		.where(Q.creation > frappe.utils.add_to_date(frappe.utils.now_datetime(), days=-1))
		.run()
	)
	return len(rows)


MEET_WAIT = timedelta(minutes=2)


def _wait_for_meet(booking, job) -> None:
	"""A Google Meet link is made by the meeting job. While that job is still working, the confirmation waits
	(retryable, no sleeping), so the invitee gets one mail with the link. After MEET_WAIT it goes without."""
	if booking.location_type not in LATE_LINK_TYPES or booking.conference_state != "Pending":
		return
	meeting = frappe.db.get_value(
		"Scheduler Job", {"booking": booking.name, "kind": "meeting", "action": "created", "idempotency_key": ["like", "%:meeting"]}, ["status", "creation"], as_dict=True
	)
	if not meeting or meeting.status not in ("Queued", "Running", "Retrying"):
		return
	if frappe.utils.now_datetime() - frappe.utils.get_datetime(meeting.creation) >= MEET_WAIT:
		return
	raise ProviderError("waiting_for_meeting", True, f"Waiting for the {booking.location_type} link.", retry_after=15)


def run_job(job):
	"""Handler for ``kind == "mail"`` (runner contract: dict or None, ProviderError on failure)."""
	with mail_language():
		return send_booking_mail(job)


def send_booking_mail(job):
	from benchpress_scheduler.jobs import runner

	kind = KIND_BY_ACTION.get(job.action)
	if not kind:
		return _skip("No email is sent for this change.")
	if not job.booking or not frappe.db.exists(BOOKING, job.booking):
		return _skip("The booking no longer exists.")
	booking = frappe.get_doc(BOOKING, job.booking)
	payload = frappe.parse_json(job.payload or "{}")
	audience = "host" if payload.get("recipient") == "host" else "invitee"
	now = utcnow()

	if kind in SEND_WHEN and booking.status not in SEND_WHEN[kind]:
		if kind == "request_received":
			return _skip("The request was already answered or withdrawn.")
		return _skip("The booking is not confirmed.")
	if kind == "reminder" and booking.start_utc <= now:
		return _skip("The meeting has already started.")

	host = None
	hosts = get_booking_hosts(booking)
	if audience == "host":
		host = next((h for h in hosts if h["name"] == job.host), None)
		if not host or not ics.clean_address(host["email"]):
			return _skip("The host has no email address.")
		to = host["email"]
	else:
		to = ics.clean_address(booking.invitee_email)
		if not to:
			return _skip("The invitee's email address is not valid.")
		host = get_organizer(hosts)
		if kind in GUEST_TRIGGERED_KINDS and recipient_mails_today(to) >= RECIPIENT_MAILS_PER_DAY:
			return _skip(f"Recipient limit reached: {RECIPIENT_MAILS_PER_DAY} booking emails to this address in 24 hours.")

	link_update = bool(payload.get("link_update"))
	if kind == "confirmation" and not link_update:
		_wait_for_meet(booking, job)
	manage_token = runner.handoff_token(job) if audience == "invitee" else ""
	ctx = build_context(
		booking, kind, audience, host=host if audience == "host" else None, manage_token=manage_token, now=now, hosts=hosts
	)
	subject = subject_for(kind, audience, {**ctx, "link_update": True} if link_update else ctx)
	ctx["subject"] = subject  # the <title> of the HTML part

	if audience == "invitee":
		sender, reply_to = sender_for(host)
	else:
		sender, reply_to = _system_sender(), None

	attachments = None
	if audience == "invitee" and attaches_ics(kind, booking):
		attachments = [
			{
				"fname": "invite.ics",
				"fcontent": ics.for_invitee(booking, cancel=(kind == "cancelled"), hosts=hosts),
				"content_type": "text/calendar",
			}
		]

	queue = frappe.sendmail(
		recipients=[to],
		sender=sender,
		reply_to=reply_to,
		subject=subject,
		template=template_name(kind),
		args=ctx,
		attachments=attachments,
		reference_doctype=BOOKING,
		reference_name=booking.name,
		add_unsubscribe_link=0,
		**whole_html(WRAPPER, lambda: render(kind, ctx)),  # the mail is a whole HTML document: no Frappe footer
		add_css=False,
		delayed=True,
		**redact_after_send("manage_token_url" in ctx),
	)
	if not queue:
		raise ProviderError("not_queued", False, "The mail could not be queued.")
	if SEND_AT_ONCE:
		# Sent right after this job commits (a rollback drops it with the queue row), then the job reads Sent
		frappe.db.after_commit.add(lambda q=queue.name, name=job.name: _send_after_commit(q, name))
	# R-05: Sent only once the Email Queue row is sent; notify/delivery.py follows it
	from benchpress_scheduler.notify.delivery import queue_ref

	return {"status": "Sending", "reason": "Waiting for the email server.", "response_excerpt": queue_ref(queue.name)}
