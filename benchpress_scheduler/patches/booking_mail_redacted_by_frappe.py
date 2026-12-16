"""Booking mail now relies on Frappe's `redact_message_after_send` instead of a 5-minute sweep (notify/redact.py). Of
the booking mail queued before that, only the copies that still carry a manage link change: an unsent or failed one
gets the flag (so Frappe, or notify/redact.py after the Error grace, deals with it), a sent one loses its body now. The
old sweep stopped working on Frappe 16.55, so sent copies of any age may still hold a live link. Host copies carry no
link and stay readable. Safe to run more than once: a flagged or already redacted copy is skipped, and only the
redaction itself moves `modified`. Before Frappe 16.28 Email Queue has no such flag and notify/redact.py keeps its
own sweep: nothing to do."""

import email
import re

import frappe
from frappe.utils import create_batch

from benchpress_scheduler.compat import MAIL_REDACTION, REDACTED_MESSAGE

BOOKING = "Scheduler Booking"
MANAGE_LINK = re.compile(r"/book/r#[A-Za-z0-9_-]+")
PAGE = 500


def execute():
	if not MAIL_REDACTION:
		return
	unsent = stored_with_manage_link(
		{"status": ("in", ["Not Sent", "Sending", "Partially Sent", "Error"]), "redact_message_after_send": 0}
	)
	for batch in create_batch(unsent, PAGE):
		frappe.db.set_value("Email Queue", {"name": ("in", batch)}, "redact_message_after_send", 1, update_modified=False)
	for name in stored_with_manage_link({"status": "Sent"}):
		frappe.get_doc("Email Queue", name).redact_message()


def stored_with_manage_link(filters: dict) -> list[str]:
	"""Booking mail matching `filters` whose stored copy still holds a manage link, read a page at a time."""
	filters = {**filters, "reference_doctype": BOOKING, "message": ("not like", f"%{REDACTED_MESSAGE}%")}
	names, start = [], 0
	while rows := frappe.get_all(
		"Email Queue", filters=filters, fields=["name", "message"], order_by="name asc", start=start, page_length=PAGE
	):
		names += [row.name for row in rows if has_manage_link(row.message)]
		start += PAGE
	return names


def has_manage_link(raw: str | None) -> bool:
	"""Searched in the decoded text parts: a quoted-printable soft line break can split the link in the raw message."""
	for part in email.message_from_string(raw or "").walk():
		if part.is_multipart() or part.get_content_maintype() != "text":
			continue
		body = (part.get_payload(decode=True) or b"").decode(part.get_content_charset() or "utf-8", "replace")
		if MANAGE_LINK.search(body):
			return True
	return False
