import json
import secrets

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import get_datetime

from benchpress_scheduler.engine.slots import MAX_BOOKING_SPAN
from benchpress_scheduler.engine.validation import bad, plain, utcnow

ACTIVE = ("Pending", "Confirmed")
# Plan §2.6: the only allowed status moves.
MOVES = {
	"Pending": {"Confirmed", "Declined", "Expired", "Cancelled"},
	"Confirmed": {"Cancelled", "Completed"},
	"Completed": {"No-show"},
}
HISTORY_FIELDS = ("at_utc", "actor", "action", "from_start_utc", "to_start_utc", "note", "idx")
MAX_ANSWERS_BYTES = 8 * 1024


class SchedulerBooking(Document):
	"""Written only by engine/booking.py (hosts and admins have read-only DocType rights, plan §2.4).
	The rules below hold for every writer: status moves, append-only history, the lock key backstop."""

	def autoname(self):
		if not self.booking_uid:
			self.booking_uid = "bk_" + secrets.token_hex(12)
		self.name = self.booking_uid

	def before_insert(self):
		if not self.created_at_utc:
			self.created_at_utc = utcnow()
		if not self.ics_uid:
			self.ics_uid = f"{self.booking_uid}@{frappe.local.site}"

	def validate(self):
		self._check_status()
		self._check_times()
		self._check_invitee()
		self._check_text_fields()
		self._check_history_append_only()
		self._fill_kind_and_session()
		self._set_lock_keys()

	# -- rules
	def _check_status(self):
		if self.is_new():
			if self.status not in ACTIVE and not self.is_demo:
				bad(_("A new booking starts as Pending or Confirmed."))
			return
		before = self.get_doc_before_save()
		old = before.status if before else None
		if old and old != self.status and self.status not in MOVES.get(old, set()):
			bad(_("A booking cannot move from {0} to {1}.").format(_(old), _(self.status)))

	def _check_times(self):
		if not self.start_utc or not self.end_utc:
			bad(_("Start and end are required."))
		if get_datetime(self.end_utc) <= get_datetime(self.start_utc):
			bad(_("The end must be after the start."))
		if get_datetime(self.end_utc) - get_datetime(self.start_utc) > MAX_BOOKING_SPAN:
			# the booking reads turn "ended after" into a start range on this bound (api/booking_reads.start_range)
			bad(_("A booking cannot last longer than {0} hours.").format(int(MAX_BOOKING_SPAN.total_seconds() // 3600)))
		self.sequence = max(int(self.sequence or 0), 0)

	def _check_invitee(self):
		self.invitee_name = plain(self.invitee_name, 100, "Invitee name", required=True)
		self.invitee_email = (self.invitee_email or "").strip().lower()
		if not self.invitee_email:
			bad(_("Enter a valid email address."))

	def _check_text_fields(self):
		self.cancel_reason = plain(self.cancel_reason, 500, "Cancel reason", multiline=True)
		self.consent_text = plain(self.consent_text, 1000, "Consent text", multiline=True)
		for field in ("answers", "external"):
			value = self.get(field)
			if value in (None, ""):
				continue
			text = value if isinstance(value, str) else json.dumps(value)
			if len(text.encode()) > MAX_ANSWERS_BYTES:
				bad(_("The answers are too long."))
			try:
				json.loads(text)
			except ValueError:
				bad(_("The answers are not valid."))
		seen = set()
		for row in self.hosts or []:
			if row.host in seen:
				bad(_("A host is listed twice."))  # the lists and reports count a booking once per host row
			seen.add(row.host)

	def _check_history_append_only(self):
		"""A saved history row cannot be edited, removed or reordered (plan §4.3, R-AUD-01)."""
		before = self.get_doc_before_save()
		if not before:
			return
		saved = {row.name: row for row in before.history or []}
		current = {r.name: r for r in (self.history or []) if r.name in saved}
		if set(saved) - set(current):
			bad(_("Booking history cannot be deleted."))
		for name, old in saved.items():
			new = current[name]
			for field in HISTORY_FIELDS:
				if _norm(old.get(field)) != _norm(new.get(field)):
					bad(_("Booking history cannot be changed."))

	def _fill_kind_and_session(self):
		if not self.kind and self.event_type:
			self.kind = frappe.db.get_value("Scheduler Event Type", self.event_type, "kind")
		if self.kind == "Group" and not self.session_key:
			self.session_key = f"{self.event_type}|{_stamp(self.start_utc)}"

	def _set_lock_keys(self):
		"""`lock_key` = "<host>|<start_utc>" on each host row of an active, non-group booking, else NULL
		(plan §2.5). A backstop: two active bookings of one host at one start cannot coexist.

		Every host row also carries the booking's start (`booking_start_utc`), so the slot engine reads a host's bookings
		in a window by index (P-05)."""
		active = self.status in ACTIVE and self.kind != "Group"
		stamp = _stamp(self.start_utc)
		for row in self.hosts or []:
			row.lock_key = f"{row.host}|{stamp}" if active else None
			row.booking_start_utc = self.start_utc


def _stamp(value) -> str:
	return get_datetime(value).strftime("%Y-%m-%d %H:%M:%S")


def _norm(value):
	if value in (None, ""):
		return ""
	if hasattr(value, "year") and hasattr(value, "hour"):
		return _stamp(value)
	return str(value)


def on_doctype_update():
	"""Composite indexes (setup/install.py COMPOSITE_INDEXES); Frappe runs this when the DocType is installed or changes."""
	from benchpress_scheduler.setup.install import add_indexes_of

	add_indexes_of("Scheduler Booking")
