"""Scheduler tasks owned by fdev (plan §9.3): the 5-minute task.

Each step runs on its own and never raises, so a failure in one cannot stop the others. Every booking is
handled in its own transaction (commit or rollback), so one bad row cannot undo the rest."""

from __future__ import annotations

from datetime import datetime, timedelta

import frappe

from benchpress_scheduler.engine import booking as engine
from benchpress_scheduler.engine.validation import utcnow
from benchpress_scheduler.integrations.base import log_error_redacted
from benchpress_scheduler.jobs import outbox

BOOKING = "Scheduler Booking"
BATCH = 200
REMINDER_LOOKBACK = timedelta(days=1)


def every_five_minutes(now: datetime | None = None) -> dict:
	"""Expire Pending requests, send due reminders, mark finished meetings Completed, remove manage links that Frappe's
	own redaction left in Email Queue (SEC-05), tell hosts about a broken calendar connection (R-06). Returns the
	counts."""
	now = now or utcnow()
	out = {"expired": 0, "reminders": 0, "completed": 0, "redacted": 0, "connections": 0}
	steps = (
		("expired", expire_pending),
		("reminders", send_reminders),
		("completed", complete_finished),
		("redacted", redact_mail),
		("connections", check_connections),
	)
	for key, step in steps:
		try:
			out[key] = step(now)
		except Exception as exc:
			frappe.db.rollback()
			log_error_redacted(f"Scheduler: 5-minute task step {key} failed", exc)
	return out


def check_connections(now: datetime) -> int:
	"""R-06: mail a host once when their calendar connection broke; re-queue their calendar jobs once it works."""
	from benchpress_scheduler.notify.connection import check_connections as check

	return check()["mailed"]


def redact_mail(now: datetime) -> int:
	from benchpress_scheduler.notify.redact import redact_booking_mail

	return redact_booking_mail()


def expire_pending(now: datetime) -> int:
	return engine.expire_pending(now=now, limit=BATCH)


def _due_reminders(now: datetime, limit: int) -> list[dict]:
	"""Unsent reminder rows that are due, of Confirmed bookings that have not started."""
	B, R = frappe.qb.DocType(BOOKING), frappe.qb.DocType("Scheduler Booking Reminder")
	return (
		frappe.qb.from_(R)
		.join(B)
		.on((R.parent == B.name) & (R.parenttype == BOOKING))
		.select(R.name, R.parent, R.recipient, R.due_at_utc)
		.where(R.sent_at_utc.isnull())
		# P2 (scale test): only reminders due in the last day. Rows of cancelled, declined or expired bookings stay
		# unsent for ever; without this bound every run walked all of them. A reminder more than a day late is skipped.
		.where(R.due_at_utc > now - REMINDER_LOOKBACK)
		.where(R.due_at_utc <= now)
		.where(B.status == "Confirmed")
		.where(B.start_utc > now)
		.orderby(R.due_at_utc)
		.limit(limit)
		.run(as_dict=True)
	)


def _claim(row_name: str, now: datetime) -> bool:
	"""Mark one reminder row as sent with a conditional UPDATE. True only for the caller whose UPDATE changed
	the row: two workers (or two overlapping runs) can never both send it."""
	reminder = frappe.qb.DocType("Scheduler Booking Reminder")
	(
		frappe.qb.update(reminder)
		.set(reminder.sent_at_utc, now)
		.where(reminder.name == row_name)
		.where(reminder.sent_at_utc.isnull())
	).run()
	return bool(frappe.db._cursor.rowcount)


def send_reminders(now: datetime) -> int:
	"""Plan one reminder mail job per due row. The claim and the job rows share one transaction, so a crash
	between them leaves the reminder unclaimed (it is retried) and never half sent."""
	sent = 0
	for row in _due_reminders(now, BATCH):
		try:
			if not _claim(row.name, now):
				frappe.db.rollback()
				continue
			doc = frappe.get_doc(BOOKING, row.parent)
			if doc.status != "Confirmed" or doc.start_utc <= now:
				frappe.db.commit()  # nosemgrep: keep the claim, the booking changed meanwhile
				continue
			outbox.plan(doc, "reminder", recipient=row.recipient, suffix=f":{row.name}")
			frappe.db.commit()  # nosemgrep: the job rows and the claim land together
			sent += 1
		except Exception as exc:
			frappe.db.rollback()
			log_error_redacted("Scheduler: reminder failed", exc)
	return sent


def complete_finished(now: datetime) -> int:
	"""Confirmed bookings whose meeting has ended become Completed (history row by "system")."""
	return engine.complete_finished(now=now, limit=BATCH)
