"""Owner, 12 Dec 2026: the Activity log keeps 7 days by default (was 90). A site still on the old default 90 moves to
7; a value someone chose is kept. Safe to run more than once.

The value is read and written in the Singles table: the field has since left Scheduler Settings (its value lives in
Frappe's Log Settings, patches/activity_log_in_log_settings.py)."""

import frappe
from frappe.utils import cint


def get_stored_retention_days() -> int:
	singles = frappe.qb.DocType("Singles")
	rows = (
		frappe.qb.from_(singles)
		.select(singles.value)
		.where(singles.doctype == "Scheduler Settings")
		.where(singles.field == "log_retention_days")
		.run()
	)
	return cint(rows[0][0]) if rows else 0


def execute():
	if get_stored_retention_days() != 90:
		return
	singles = frappe.qb.DocType("Singles")
	(
		frappe.qb.update(singles)
		.set(singles.value, "7")
		.where(singles.doctype == "Scheduler Settings")
		.where(singles.field == "log_retention_days")
	).run()
