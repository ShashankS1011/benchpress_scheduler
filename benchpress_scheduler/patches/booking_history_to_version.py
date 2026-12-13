"""The booking history moves from the Scheduler Booking History child table to Version records (engine/history.py),
then the old table is dropped (Frappe's migrate removes the DocType record, whose files are gone, as an orphan).

Runs before the model sync, while the old table is still there. 5,000 rows per batch by primary key, one commit per
batch. Each Version is named after its history row, so a run that stopped half way inserts nothing twice."""

import frappe
from frappe.query_builder import Order
from frappe.utils import create_batch

from benchpress_scheduler.engine import history

OLD = "Scheduler Booking History"
BOOKING = "Scheduler Booking"
BATCH = 5000
VERSION_FIELDS = ("name", "creation", "modified", "owner", "modified_by", "docstatus", "idx", "ref_doctype", "docname", "data")
# the old literal actors of a host's or an admin's change; the booking's first host stands in for them
HOST_WORDS = ("host", "admin", "")


def execute():
	if not frappe.db.table_exists(OLD, cached=False):
		return
	copy_history()
	frappe.db.sql_ddl(f"drop table if exists `tab{OLD}`")


def copy_history() -> int:
	old = frappe.qb.DocType(OLD)
	last, copied = "", 0
	while True:
		rows = (
			frappe.qb.from_(old)
			.select(old.name, old.creation, old.parent, old.at_utc, old.actor, old.action, old.from_start_utc, old.to_start_utc, old.note)
			.where(old.parenttype == BOOKING)
			.where(old.name > last)
			.orderby(old.name)
			.limit(BATCH)
		).run(as_dict=True)
		if not rows:
			return copied
		host_users = get_first_host_users({row.parent for row in rows if (row.actor or "") in HOST_WORDS})
		values = [get_version_row(row, host_users) for row in rows]
		frappe.db.bulk_insert("Version", VERSION_FIELDS, values, ignore_duplicates=True)
		frappe.db.commit()  # nosemgrep: one batch per transaction at a million bookings
		copied += len(rows)
		last = rows[-1].name


def get_version_row(row, host_users: dict) -> tuple:
	actor = row.actor or ""
	if actor in history.ACTOR_USERS:
		user = history.ACTOR_USERS[actor]
	elif actor in HOST_WORDS:
		user = host_users.get(row.parent) or "Administrator"
	else:
		user = actor
	at = history.get_system_time(row.at_utc) if row.at_utc else row.creation
	data = history.get_version_data(row.action or "", from_start=row.from_start_utc, to_start=row.to_start_utc, note=row.note or "")
	return (f"bkh-{row.name}", at, at, user, user, 0, 0, BOOKING, row.parent, data)


def get_first_host_users(bookings: set) -> dict:
	"""Booking name to the user of its first host row, for the bookings given (IN lists of at most 1,000)."""
	booking_host, host = frappe.qb.DocType("Scheduler Booking Host"), frappe.qb.DocType("Scheduler Host")
	users = {}
	for chunk in create_batch(sorted(bookings), 1000):
		rows = (
			frappe.qb.from_(booking_host)
			.join(host)
			.on(booking_host.host == host.name)
			.select(booking_host.parent, host.user)
			.where(booking_host.parenttype == BOOKING)
			.where(booking_host.parent.isin(list(chunk)))
			.orderby(booking_host.idx, order=Order.desc)
		).run()
		users.update(dict(rows))  # descending idx: the first row is written last and wins
	return users
