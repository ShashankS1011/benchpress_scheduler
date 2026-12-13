"""T-48: the Desk workspace is for System Managers only."""
import frappe
from frappe.desk.desktop import Workspace
from frappe.tests import IntegrationTestCase

NAME = "Benchpress Scheduler"


def _visible_for(user):
	frappe.set_user(user)
	try:
		page = frappe.db.get_value(
			"Workspace", NAME, ["name", "title", "public", "module"], as_dict=True
		)
		return bool(Workspace(page, True).is_permitted())
	finally:
		frappe.set_user("Administrator")


class TestWorkspace(IntegrationTestCase):
	def test_created_from_files(self):
		ws = frappe.get_doc("Workspace", NAME)
		shortcuts = {s.link_to for s in ws.shortcuts}
		self.assertEqual(
			shortcuts,
			{"Scheduler Job", "Scheduler Booking", "Scheduler Settings", "Email Queue"},
		)
		self.assertEqual([r.role for r in ws.roles], ["System Manager"])

	def test_visibility(self):
		self.assertTrue(_visible_for("Administrator"))
		roles_users = {}
		for role in ("Scheduler Admin", "Scheduler Host"):
			users = frappe.get_all(
				"Has Role", filters={"role": role, "parenttype": "User"}, pluck="parent"
			)
			users = [u for u in users if not frappe.get_all(
				"Has Role", filters={"parent": u, "role": "System Manager"})]
			roles_users[role] = users[:1]
		for role, users in roles_users.items():
			for u in users:
				self.assertFalse(_visible_for(u), f"{role} {u} sees the workspace")
