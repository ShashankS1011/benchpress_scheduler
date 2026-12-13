"""Zoho (CRM, Calendar, Meeting and its client keys) left the app. Existing sites keep no Zoho data that the app can
no longer read, and no record is left on an option the DocTypes no longer offer:

* Zoho connections are deleted with their stored tokens and calendar rows.
* Zoho and CRM jobs are deleted: no handler runs them any more, and a retry would only fail.
* Event types on "Zoho Meeting" move to Jitsi, which needs no account, so their booking pages keep working.
* Bookings on "Zoho Meeting" become "Custom link". The meeting link they already have stays and is copied into the
  location text; a link still pending will never come, so the booking stops waiting for it.
* A Zoho calendar event id on a booking's host row is cleared: a later reschedule or cancel cannot reach it.
* Scheduler Integration Settings held only the Zoho client and CRM settings. Its values, secret, history,
  workspace links and the DocType itself are removed. Frappe also reaps a DocType whose files are gone; doing it here
  removes the stored secret too and works the same whichever runs first."""

import frappe
from frappe.utils import create_batch

CONNECTION = "Scheduler Connection"
SETTINGS = "Scheduler Integration Settings"
ZOHO = "Zoho"
ZOHO_MEETING = "Zoho Meeting"
NAMES_PER_DELETE = 1000  # keeps the IN list of one statement short


def execute():
	remove_connections()
	remove_jobs()
	move_event_types()
	move_bookings()
	clear_calendar_events()
	remove_settings()


def remove_connections():
	if not frappe.db.table_exists(CONNECTION):
		return
	names = frappe.get_all(CONNECTION, filters={"provider": ZOHO}, pluck="name")
	for batch in create_batch(names, NAMES_PER_DELETE):
		frappe.db.delete("__Auth", {"doctype": CONNECTION, "name": ("in", batch)})
		frappe.db.delete("Scheduler Connection Calendar", {"parenttype": CONNECTION, "parent": ("in", batch)})
		frappe.db.delete(CONNECTION, {"name": ("in", batch)})


def remove_jobs():
	if not frappe.db.table_exists("Scheduler Job"):
		return
	job = frappe.qb.DocType("Scheduler Job")
	names = [name for (name,) in frappe.qb.from_(job).select(job.name).where((job.kind == "crm") | (job.provider == ZOHO)).run()]
	for batch in create_batch(names, NAMES_PER_DELETE):
		frappe.db.delete("__Auth", {"doctype": "Scheduler Job", "name": ("in", batch)})
		frappe.db.delete("Scheduler Job", {"name": ("in", batch)})


def move_event_types():
	if frappe.db.table_exists("Scheduler Event Type"):
		frappe.db.set_value("Scheduler Event Type", {"location_type": ZOHO_MEETING}, "location_type", "Jitsi", update_modified=False)


def move_bookings():
	if not frappe.db.table_exists("Scheduler Booking"):
		return
	booking = frappe.qb.DocType("Scheduler Booking")
	on_zoho = booking.location_type == ZOHO_MEETING
	no_text = booking.location_text.isnull() | (booking.location_text == "")
	has_link = booking.join_url.notnull() & (booking.join_url != "")
	frappe.qb.update(booking).set(booking.location_text, booking.join_url).where(on_zoho & no_text & has_link).run()
	frappe.qb.update(booking).set(booking.conference_state, "None").where(on_zoho & (booking.conference_state == "Pending")).run()
	frappe.qb.update(booking).set(booking.location_type, "Custom link").where(on_zoho).run()


def clear_calendar_events():
	if not frappe.db.table_exists("Scheduler Booking Host"):
		return
	booking_host = frappe.qb.DocType("Scheduler Booking Host")
	(
		frappe.qb.update(booking_host)
		.set(booking_host.calendar_provider, None)
		.set(booking_host.calendar_event_id, None)
		.where(booking_host.calendar_provider == ZOHO)
		.run()
	)


def remove_settings():
	frappe.db.delete("Singles", {"doctype": SETTINGS})
	frappe.db.delete("__Auth", {"doctype": SETTINGS})
	frappe.db.delete("Version", {"ref_doctype": SETTINGS})
	frappe.db.delete("Workspace Link", {"link_to": SETTINGS})
	frappe.db.delete("Workspace Shortcut", {"link_to": SETTINGS})
	frappe.db.delete("Property Setter", {"doc_type": SETTINGS})
	frappe.db.delete("Custom Field", {"dt": SETTINGS})
	frappe.delete_doc("DocType", SETTINGS, force=True, ignore_missing=True, ignore_permissions=True)
