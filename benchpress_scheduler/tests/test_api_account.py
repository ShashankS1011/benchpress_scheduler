"""Settings › Profile (owner, 12 Dec 2026): every signed-in person reads and saves their own User (name, photo, time
zone) through Frappe's REST (`frappe.client`, findings 1.2). user_account.check_own_account names each wrong field; it
applies only to a person's own record, so sign-up, social sign-in and an admin's changes run as Frappe has them.
Rolled back."""

import frappe
from frappe.tests import IntegrationTestCase

from benchpress_scheduler.tests import rest

ACCOUNT_FIELDS = ["email", "first_name", "last_name", "full_name", "user_image", "time_zone"]
HOST = "t-account-host@example.com"
OTHER = "t-account-other@example.com"


def make_user(email: str, roles: list[str]) -> str:
	if not frappe.db.exists("User", email):
		frappe.get_doc(
			{"doctype": "User", "email": email, "first_name": "Test", "send_welcome_email": 0, "roles": [{"role": r} for r in roles]}
		).insert(ignore_permissions=True)
	return email


class TestOwnAccount(IntegrationTestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		make_user(HOST, ["Scheduler Host"])

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.local.response.pop("sched_error", None)
		frappe.db.rollback()

	def save(self, values, user=HOST):
		return rest.call_as(user, rest.set_value, "User", user, values)

	def errors_of(self, values, user=HOST) -> dict[str, str]:
		return rest.fields_of(self, user, rest.set_value, "User", user, values)

	def test_a_person_reads_their_own_account(self):
		out = rest.call_as(HOST, rest.get_value, "User", ACCOUNT_FIELDS, {"name": HOST})
		self.assertEqual((out["email"], out["first_name"]), (HOST, "Test"))
		make_user(OTHER, ["Scheduler Host"])
		with self.assertRaises(frappe.PermissionError):  # another person's account
			rest.call_as(HOST, rest.get, "User", OTHER)

	def test_a_host_saves_their_own_name_photo_and_zone_through_frappes_permission_check(self):
		# fix round 1, D2: no ignore_permissions; the user's own write share lets the save through
		out = self.save({"first_name": " Renamed ", "last_name": "Host", "time_zone": "Europe/London"})
		self.assertEqual((out["first_name"], out["last_name"], out["time_zone"]), ("Renamed", "Host", "Europe/London"))
		self.assertEqual(frappe.db.get_value("User", HOST, "full_name"), "Renamed Host")

	def test_each_field_gets_its_own_message_that_says_what_to_do(self):
		# fix round 1, D3: no shared "Please check the highlighted fields.", no "please"
		cases = (
			({"first_name": "   "}, "first_name", "Enter a first name."),
			({"first_name": "A" * 141}, "first_name", "Shorten the first name to 140 characters or fewer."),
			({"first_name": "A", "last_name": "B" * 141}, "last_name", "Shorten the last name to 140 characters or fewer."),
			({"first_name": "A", "time_zone": "Mars/Base"}, "time_zone", "Pick a time zone from the list."),
			({"user_image": "https://evil.example.com/x.png"}, "user_image", "Upload the photo from your device. A link to another site is not used."),
			({"user_image": "/files/not-on-this-site.png"}, "user_image", "That photo is not on this site any more. Upload it again."),
		)
		for values, field, message in cases:
			self.assertEqual(self.errors_of(values), {field: message}, values)
			self.assertNotIn("please", message.lower())
		errors = self.errors_of({"first_name": "", "time_zone": "Mars/Base"})
		self.assertEqual(list(errors), ["first_name", "time_zone"])
		self.assertEqual(frappe.db.get_value("User", HOST, "first_name"), "Test")

	def test_a_photo_this_site_holds_is_taken(self):
		frappe.get_doc(
			{"doctype": "File", "file_name": "t-account.png", "file_url": "/files/t-account.png", "is_private": 0}
		).db_insert()
		self.assertEqual(self.save({"user_image": "/files/t-account.png"})["user_image"], "/files/t-account.png")

	def test_the_photo_the_account_already_has_is_kept_on_save(self):
		# fix round 1 (found re-checking D3 as demo.host1): a demo avatar under /assets/ is not a new outside address
		frappe.db.set_value("User", HOST, "user_image", "/assets/benchpress_scheduler/demo/demo-avatar-2.png")
		out = self.save({"first_name": "Kept", "user_image": "/assets/benchpress_scheduler/demo/demo-avatar-2.png"})
		self.assertEqual((out["first_name"], out["user_image"]), ("Kept", "/assets/benchpress_scheduler/demo/demo-avatar-2.png"))
		# changing it to another outside address is still refused
		self.assertEqual(list(self.errors_of({"user_image": "/assets/other.png"})), ["user_image"])

	def test_the_save_is_refused_when_frappe_says_no(self):
		# proves Frappe's permission check runs: with the self share gone, the host's own save is refused
		frappe.db.delete("DocShare", {"share_doctype": "User", "share_name": HOST, "user": HOST})
		with self.assertRaises(frappe.PermissionError):
			self.save({"first_name": "Nope"})
		self.assertEqual(frappe.db.get_value("User", HOST, "first_name"), "Test")

	def test_guest_is_refused(self):
		with self.assertRaises(frappe.PermissionError):
			rest.call_as("Guest", rest.get_value, "User", ACCOUNT_FIELDS, {"name": HOST})
		with self.assertRaises(frappe.PermissionError):
			rest.call_as("Guest", rest.set_value, "User", HOST, "first_name", "X")

	def test_other_records_and_sign_up_keep_frappes_rules(self):
		# a new user (sign-up, social sign-in) may carry an outside picture; an admin's change of another user is theirs
		user = frappe.get_doc(
			{"doctype": "User", "email": OTHER, "first_name": "Other", "send_welcome_email": 0,
			 "user_image": "https://lh3.example.com/photo.png"}
		).insert(ignore_permissions=True)
		self.assertEqual(user.user_image, "https://lh3.example.com/photo.png")
		frappe.db.set_value("User", HOST, "user_image", None)
		doc = frappe.get_doc("User", HOST)
		doc.user_image = "https://lh3.example.com/other.png"
		doc.time_zone = "Asia/Kolkata"
		doc.save()  # Administrator changing another person's record
		self.assertEqual(frappe.db.get_value("User", HOST, "user_image"), "https://lh3.example.com/other.png")

	def test_a_host_changes_nothing_else_on_their_own_user(self):
		"""Frappe lets a user write their own User at permission level 0; a host may change only name, photo and zone.
		A password goes through Frappe's update_password, which asks for the old one."""
		stored = frappe.db.get_value("User", HOST, ["enabled", "username", "simultaneous_sessions"], as_dict=True)
		for values in (
			{"new_password": "Another-Strong-Passw0rd!"},
			{"enabled": 0},
			{"username": "t-account-renamed"},
			{"simultaneous_sessions": 50},
			{"redirect_url": "https://evil.example.com"},
			{"last_password_reset_date": "2020-01-01"},
			{"first_name": "Allowed", "enabled": 0},  # an allowed field does not carry a refused one through
			{"social_logins": [{"provider": "google", "userid": "fake-id"}]},
		):
			frappe.db.savepoint("account_guard")
			with self.assertRaises(frappe.PermissionError, msg=str(values)):
				self.save(values)
			frappe.db.rollback(save_point="account_guard")
		after = frappe.db.get_value("User", HOST, ["enabled", "username", "simultaneous_sessions"], as_dict=True)
		self.assertEqual(after, stored)
		self.assertEqual(frappe.db.get_value("User", HOST, "first_name"), "Test")

	def test_a_system_manager_keeps_frappes_rules_on_their_own_user(self):
		staff = make_user("t-account-staff@example.com", ["System Manager"])
		out = rest.call_as(staff, rest.set_value, "User", staff, {"simultaneous_sessions": 3})
		self.assertEqual(out["simultaneous_sessions"], 3)

	def test_a_user_without_a_scheduler_role_cannot_set_a_password_on_their_own_user(self):
		plain = make_user("t-account-plain@example.com", [])
		for values in ({"new_password": "Another-Strong-Passw0rd!"}, {"enabled": 0}, {"username": "t-account-plain-renamed"}):
			frappe.db.savepoint("account_guard")
			with self.assertRaises(frappe.PermissionError, msg=str(values)):
				self.save(values, user=plain)
			frappe.db.rollback(save_point="account_guard")

	def test_a_user_without_a_scheduler_role_can_still_change_their_name(self):
		plain = make_user("t-account-plain@example.com", [])
		out = self.save({"first_name": "Renamed", "time_zone": "Europe/London"}, user=plain)
		self.assertEqual((out["first_name"], out["time_zone"]), ("Renamed", "Europe/London"))

	def test_a_system_manager_is_not_locked(self):
		staff = make_user("t-account-staff@example.com", ["System Manager"])
		out = rest.call_as(staff, rest.set_value, "User", staff, {"username": "t-account-staff-name"})
		self.assertEqual(out["username"], "t-account-staff-name")
