"""Assignment rules (plan §3, A-01): every round robin event type made before `assignment_method` existed
takes turns in order (Round Robin), which is how it is explained to hosts from now on.

Idempotent: only rows whose method is empty or not one of the two methods change, so a type that was
already set to Load Balancing keeps it when the patch runs again.
"""

import frappe

METHODS = ("Round Robin", "Load Balancing")


def execute():
	if not frappe.db.has_column("Scheduler Event Type", "assignment_method"):
		return
	event_type = frappe.qb.DocType("Scheduler Event Type")
	(
		frappe.qb.update(event_type)
		.set(event_type.assignment_method, "Round Robin")
		.where(event_type.kind == "Round robin")
		.where(event_type.assignment_method.isnull() | event_type.assignment_method.notin(METHODS))
	).run()
