"""Store current IANA names: rows saved before engine.tz.canonical() may hold old aliases (Asia/Calcutta, which
Chrome reports). Hosts, schedules, bookings and the workspace default get the current name (Asia/Kolkata)."""

import frappe
from frappe.query_builder import Case

from benchpress_scheduler.engine.tz import LEGACY_ZONES, canonical

FIELDS = (
	("Scheduler Host", "timezone"),
	("Scheduler Schedule", "timezone"),
	("Scheduler Booking", "invitee_timezone"),
)


def renames() -> dict[str, str]:
	return {old: canonical(old) for old in LEGACY_ZONES if canonical(old) != old}


def _case(column, pairs: dict):
	"""`case column when old1 then new1 ... else column end`, for one UPDATE that renames every alias."""
	case = Case()
	for old, new in pairs.items():
		case = case.when(column == old, new)
	return case.else_(column)


def execute():
	"""One UPDATE per table (R-12): a single scan, however many aliases there are."""
	pairs = renames()
	if not pairs:
		return
	olds = list(pairs)
	for doctype, field in FIELDS:
		if frappe.db.table_exists(doctype):
			table = frappe.qb.DocType(doctype)
			frappe.qb.update(table).set(table[field], _case(table[field], pairs)).where(table[field].isin(olds)).run()
	singles = frappe.qb.DocType("Singles")
	(
		frappe.qb.update(singles)
		.set(singles.value, _case(singles.value, pairs))
		.where(singles.doctype == "Scheduler Settings")
		.where(singles.field == "default_timezone")
		.where(singles.value.isin(olds))
	).run()
	frappe.clear_cache(doctype="Scheduler Settings")
