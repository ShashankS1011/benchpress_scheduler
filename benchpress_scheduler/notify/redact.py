"""No working manage link stays in the stored copy of a booking mail (SEC-05).

The invitee mail must carry the secret reschedule and cancel link (``/book/r#<token>``), but Frappe keeps every queued
mail in ``Email Queue`` for weeks. A working token there would let anyone who can read that table, or a backup, cancel
or reschedule the booking.

* Sent: ``notify/mail.py`` queues such a mail with ``redact_message_after_send``, so Frappe drops the stored body the
  moment the server takes it. Frappe commits Sent before it redacts and only logs a failed redaction, and a worker can
  die in between: this sweep redacts what it left, with the same ``EmailQueue.redact_message``.
* Error: Frappe never redacts a mail that failed for good. A System Manager may retry it from Desk for ``ERROR_GRACE``,
  so it keeps its link until then; after that the row is deleted, not redacted, because a retried redacted row would
  send the invitee an empty mail. The Failed mail job keeps its hand-off token, so the app's own Retry writes a fresh
  mail.
* Not sent yet: left alone, it still has to go out with a working link.

Before Frappe 16.28 there is no ``redact_message_after_send``: every 5 minutes ``redact_sent_booking_mail`` takes the
token out of the manage link in the stored copy of each sent booking mail, and of one in Error once ``ERROR_GRACE`` is
over. A watermark in the cache (the newest ``modified`` handled, with a 10 minute overlap) keeps each run short;
without one it looks back 31 days, past Frappe's queue retention. The message is parsed as MIME, so a token split by a
quoted-printable soft line break is still found.
"""

from __future__ import annotations

import email
import re
from datetime import timedelta
from email import policy
from email.charset import QP, Charset

import frappe
from frappe.utils import add_to_date, get_datetime, now_datetime

from benchpress_scheduler.compat import MAIL_REDACTION, REDACTED_MESSAGE

BOOKING = "Scheduler Booking"
ERROR_GRACE = timedelta(days=3)
BATCH = 500
# before Frappe 16.28 (redact_sent_booking_mail)
MANAGE_LINK_RE = re.compile(r"/book/r#[A-Za-z0-9_-]+")
REDACTED = "/book/r"
LOOKBACK = timedelta(days=31)
OVERLAP = timedelta(minutes=10)
WATERMARK_KEY = "benchpress_scheduler:redact_mail_mark"


def redact_booking_mail(now=None) -> int:
	"""Redact sent booking mail Frappe left readable; delete booking mail that failed more than ERROR_GRACE ago.
	Returns how many rows changed. Before Frappe 16.28, the app's own sweep instead."""
	if not MAIL_REDACTION:
		return redact_sent_booking_mail(now)
	now = get_datetime(now) if now else now_datetime()
	filters = {"reference_doctype": BOOKING, "redact_message_after_send": 1}
	sent = frappe.get_all(
		"Email Queue",
		filters={**filters, "status": "Sent", "message": ("not like", f"%{REDACTED_MESSAGE}%")},
		pluck="name",
		limit=BATCH,
	)
	for name in sent:
		frappe.get_doc("Email Queue", name).redact_message()
	failed = frappe.get_all(
		"Email Queue",
		filters={**filters, "status": "Error", "modified": ("<", add_to_date(now, seconds=-ERROR_GRACE.total_seconds()))},
		pluck="name",
		limit=BATCH,
	)
	if failed:
		frappe.db.delete("Email Queue Recipient", {"parent": ("in", failed)})
		frappe.db.delete("Email Queue", {"name": ("in", failed)})
		frappe.db.commit()  # nosemgrep: a scheduled task commits its own work
	return len(sent) + len(failed)


# Before Frappe 16.28 ----------------------------------------------------------------------------------------------
def utf8_charset() -> Charset:
	"""UTF-8 with quoted-printable bodies, as Frappe writes its mail. Built here: Frappe 16.55 removed
	``frappe.email.email_body.get_utf8_charset``, and importing it failed this whole task on such a site."""
	charset = Charset("utf-8")
	charset.header_encoding = QP
	charset.body_encoding = QP
	return charset


def redact_message(raw: str) -> str:
	"""`raw` with every manage link token removed from its text parts. Returns `raw` itself when there is none."""
	if not raw:
		return raw
	msg = email.message_from_string(raw)
	changed = False
	for part in msg.walk():
		if part.is_multipart() or part.get_content_maintype() != "text":
			continue
		body = part.get_payload(decode=True)
		if body is None:
			continue
		text = body.decode(part.get_content_charset() or "utf-8", "replace")
		clean = MANAGE_LINK_RE.sub(REDACTED, text)
		if clean == text:
			continue
		del part["Content-Transfer-Encoding"]
		part.set_payload(clean, charset=utf8_charset())
		changed = True
	return msg.as_string(policy=policy.SMTP) if changed else raw


def has_manage_link(raw: str) -> bool:
	"""True when any text part of the mail holds a manage link with its token."""
	if not raw:
		return False
	for part in email.message_from_string(raw).walk():
		if part.is_multipart() or part.get_content_maintype() != "text":
			continue
		body = part.get_payload(decode=True) or b""
		if MANAGE_LINK_RE.search(body.decode(part.get_content_charset() or "utf-8", "replace")):
			return True
	return False


def _clean(rows) -> int:
	done = 0
	for row in rows:
		new = redact_message(row.message or "")
		if new != (row.message or ""):
			frappe.db.set_value("Email Queue", row.name, "message", new, update_modified=False)
			done += 1
	return done


def redact_sent_booking_mail(now=None) -> int:
	"""Clean the stored copies of sent booking mails. Returns how many rows were changed."""
	now = get_datetime(now) if now else now_datetime()
	mark = frappe.cache.get_value(WATERMARK_KEY)
	since = (get_datetime(mark) - OVERLAP) if mark else (now - LOOKBACK)
	fields = ["name", "message", "modified"]
	sent = frappe.get_all(
		"Email Queue",
		filters={"reference_doctype": BOOKING, "status": "Sent", "modified": (">", since)},
		fields=fields,
		order_by="modified asc",
		limit=BATCH,
	)
	done = _clean(sent)
	errored = frappe.get_all(
		"Email Queue",
		filters={"reference_doctype": BOOKING, "status": "Error", "modified": ("between", [now - LOOKBACK, now - ERROR_GRACE])},
		fields=fields,
		order_by="modified asc",
		limit=BATCH,
	)
	done += _clean(errored)
	frappe.db.commit()  # nosemgrep: a scheduled task commits its own work
	# a full batch means more rows wait: resume after the last one; else everything up to now is handled
	frappe.cache.set_value(WATERMARK_KEY, str(sent[-1].modified if len(sent) == BATCH else now))
	return done
