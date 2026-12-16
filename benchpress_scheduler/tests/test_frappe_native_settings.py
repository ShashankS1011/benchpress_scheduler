"""Settings > Email and Settings > System on Frappe's own endpoints (docs/ui-redesign/frappe-native-settings.md):
what the app adds on top of them, checked through the handlers the browser reaches, as staff and as a Scheduler Admin.
Every test is rolled back."""

from unittest import mock

import frappe
import frappe.client
from frappe.api import v1
from frappe.tests import IntegrationTestCase

from benchpress_scheduler import landing
from benchpress_scheduler.notify import email_account
from benchpress_scheduler.engine.validation import FieldErrors, get_last_message

STAFF = "native.staff@example.com"  # Benchpress staff: System Manager and Website Manager
ADMIN = "native.admin@example.com"  # Scheduler Admin: the client's admin
OTHER = "native.other@example.com"
SETTINGS = "Scheduler Settings"
SYSTEM_FIELDS = ("jitsi_base_url", "pending_expiry_hours", "turnstile_site_key", "turnstile_secret_key")


def _user(email, roles):
	if not frappe.db.exists("User", email):
		frappe.get_doc({"doctype": "User", "email": email, "first_name": email.split("@")[0].title(), "send_welcome_email": 0,
						"roles": [{"role": r} for r in roles]}).insert(ignore_permissions=True)


class TestFrappeNativeSettings(IntegrationTestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		_user(STAFF, ["System Manager", "Website Manager"])
		_user(ADMIN, ["Scheduler Admin"])
		frappe.flags.mute_messages = True

	def tearDown(self):
		frappe.flags.mute_messages = False
		frappe.set_user("Administrator")
		frappe.local.form_dict = frappe._dict()
		frappe.flags.pop("sched_product_page_on", None)
		frappe.db.rollback()

	def as_user(self, user, fn, *args, body=None, **kwargs):
		"""Call a Frappe handler as `user`; `body` is the JSON body of a REST call, as the browser sends it."""
		frappe.set_user(user)
		try:
			frappe.local.form_dict = frappe._dict({"data": frappe.as_json(body)} if body is not None else {})
			return fn(*args, **kwargs)
		finally:
			frappe.set_user("Administrator")
			frappe.local.form_dict = frappe._dict()

	# -- Scheduler Settings ---------------------------------------------------------------------------------
	def test_staff_saves_the_system_fields_and_the_secret_stays_hidden(self):
		body = {"jitsi_base_url": "https://meet.example.com/", "pending_expiry_hours": 24,
				"turnstile_site_key": "0x4AAAAFAKE_site", "turnstile_secret_key": "fake-secret-value"}
		out = self.as_user(STAFF, v1.update_doc, SETTINGS, SETTINGS, body=body).as_dict()
		self.assertEqual((out.jitsi_base_url, out.pending_expiry_hours, out.turnstile_site_key), ("https://meet.example.com", 24, "0x4AAAAFAKE_site"))
		self.assertNotIn("fake-secret-value", frappe.as_json(out))
		read = self.as_user(STAFF, v1.read_doc, SETTINGS, SETTINGS).as_dict()
		self.assertEqual(read.turnstile_secret_key, "*" * len("fake-secret-value"))  # masked: "a secret is stored"
		# leaving the secret out keeps it; an empty secret (Turn off) removes it
		self.as_user(STAFF, v1.update_doc, SETTINGS, SETTINGS, body={"turnstile_site_key": "0x4AAAAFAKE_two"})
		self.assertEqual(frappe.get_doc(SETTINGS).get_password("turnstile_secret_key"), "fake-secret-value")
		self.as_user(STAFF, v1.update_doc, SETTINGS, SETTINGS, body={"turnstile_site_key": "", "turnstile_secret_key": ""})
		doc = frappe.get_doc(SETTINGS)
		self.assertEqual((doc.turnstile_site_key, doc.get_password("turnstile_secret_key", raise_exception=False)), ("", None))

	def test_the_controller_names_every_bad_field_in_the_rest_answer(self):
		cases = (
			({"jitsi_base_url": "http://insecure.example.com"}, {"jitsi_base_url"}),
			({"jitsi_base_url": "https://meet.example.com/?room=1"}, {"jitsi_base_url"}),
			({"pending_expiry_hours": 0}, {"pending_expiry_hours"}),
			({"pending_expiry_hours": 721, "jitsi_base_url": "ftp://x"}, {"pending_expiry_hours", "jitsi_base_url"}),
			({"turnstile_site_key": "bad key!", "turnstile_secret_key": "x"}, {"turnstile_site_key"}),
			({"turnstile_site_key": "0x4AAAAFAKE_site", "turnstile_secret_key": ""}, {"turnstile_secret_key"}),
			({"turnstile_site_key": "", "turnstile_secret_key": "only-the-secret"}, {"turnstile_site_key"}),
			({"turnstile_site_key": "0x4AAAAFAKE_site", "turnstile_secret_key": "s" * 201}, {"turnstile_secret_key"}),
		)
		for body, fields in cases:
			frappe.local.response.pop("sched_error", None)
			with self.assertRaises(frappe.ValidationError, msg=body) as caught:
				self.as_user(STAFF, v1.update_doc, SETTINGS, SETTINGS, body=body)
			self.assertEqual(set(caught.exception.fields), fields, body)
			answer = frappe.local.response.pop("sched_error")
			self.assertEqual((answer["code"], set(answer["data"]["fields"])), ("INVALID", fields), body)
		self.assertIn("Jitsi server", caught.exception.fields.get("jitsi_base_url", "Jitsi server"))
		# a record with only one key stored still saves the other settings (the pair is asked only when a key changes)
		frappe.db.set_single_value(SETTINGS, {"turnstile_site_key": "0x4AAAAFAKE_site"})
		self.as_user(STAFF, v1.update_doc, SETTINGS, SETTINGS, body={"pending_expiry_hours": 12})
		self.assertEqual(frappe.db.get_single_value(SETTINGS, "pending_expiry_hours"), 12)

	def test_the_system_fields_are_level_1_for_system_manager_only(self):
		meta = frappe.get_meta(SETTINGS)
		for field in SYSTEM_FIELDS:
			self.assertEqual(meta.get_field(field).permlevel, 1, field)
		level1 = {(p.role, p.read, p.write) for p in meta.permissions if p.permlevel == 1}
		self.assertEqual(level1, {("System Manager", 1, 1)})
		# a Scheduler Admin reads Scheduler Settings without them, and cannot change them
		read = self.as_user(ADMIN, v1.read_doc, SETTINGS, SETTINGS).as_dict()
		for field in SYSTEM_FIELDS:
			self.assertFalse(read.get(field), field)  # Frappe blanks a field the reader has no level for
		before = frappe.db.get_single_value(SETTINGS, "jitsi_base_url")
		self.as_user(ADMIN, v1.update_doc, SETTINGS, SETTINGS, body={"jitsi_base_url": "https://meet.admin.example.com"})
		self.assertEqual(frappe.db.get_single_value(SETTINGS, "jitsi_base_url"), before)

	# -- Website Settings -------------------------------------------------------------------------------------
	def test_website_settings_stay_frappes_website_manager_and_the_product_page_stays_on(self):
		self.assertFalse(frappe.db.exists("Custom DocPerm", {"parent": "Website Settings"}))  # Frappe's own rules
		self.assertTrue(frappe.has_permission("Website Settings", "write", user=STAFF))
		self.assertFalse(frappe.has_permission("Website Settings", "write", user=ADMIN))
		frappe.db.set_single_value("Website Settings", {"home_page": "", "disable_signup": 1})
		self.as_user(STAFF, v1.update_doc, "Website Settings", "Website Settings", body={"home_page": "product"})
		frappe.flags.pop("sched_product_page_on", None)
		self.assertEqual(frappe.db.get_single_value("Website Settings", "home_page"), "product")
		self.assertTrue(landing.is_on())
		self.as_user(STAFF, v1.update_doc, "Website Settings", "Website Settings", body={"disable_signup": 0})
		self.assertEqual(frappe.db.get_single_value("Website Settings", "disable_signup"), 0)
		with self.assertRaises(frappe.PermissionError):
			self.as_user(ADMIN, v1.update_doc, "Website Settings", "Website Settings", body={"disable_signup": 1})

	# -- the shared field-error collector ---------------------------------------------------------------------
	def test_the_collector_keeps_each_fields_message_with_or_without_the_message_log(self):
		for muted in (True, False):
			frappe.flags.mute_messages = muted
			frappe.local.message_log = []
			errors = FieldErrors()
			errors.run("a", frappe.throw, "First problem.")
			errors.run("a", frappe.throw, "Second problem.")
			errors.run("b", frappe.throw, "<b>Bold</b> problem.")
			self.assertEqual(errors.fields, {"a": "First problem.", "b": "Bold problem."}, muted)
			self.assertEqual(frappe.local.message_log, [], muted)  # one field, one message: the log is not left behind
		self.assertEqual(get_last_message(0), "")
		frappe.local.response.pop("sched_error", None)
		with self.assertRaises(frappe.ValidationError) as caught:
			errors.raise_if_any()
		self.assertEqual((caught.exception.field, caught.exception.fields), ("a", errors.fields))
		self.assertEqual(frappe.local.response.pop("sched_error"), {"code": "INVALID", "data": {"fields": errors.fields}})

	# -- Email Account ----------------------------------------------------------------------------------------
	def _account(self, **values):
		doc = {"email_account_name": "Native Outbox", "email_id": "native.outbox@example.com", "enable_outgoing": 1,
			   "default_outgoing": 0, "enable_incoming": 0, "auth_method": "Basic", "service": "",
			   "smtp_server": "smtp.example.com", "smtp_port": "587", "use_tls": 1, "password": "fake-app-password"}
		doc.update(values)
		return self.as_user(STAFF, v1.create_doc, "Email Account", body=doc)

	def test_staff_creates_the_account_and_the_password_comes_back_masked(self):
		self._account()
		read = self.as_user(STAFF, v1.read_doc, "Email Account", "Native Outbox").as_dict()
		self.assertEqual(read.password, "*" * len("fake-app-password"))
		rows = self.as_user(STAFF, frappe.client.get_list, "Email Account", fields=["name", "password"], filters={"name": "Native Outbox"})
		self.assertEqual(rows[0]["password"], "*" * len("fake-app-password"))
		with self.assertRaises(frappe.PermissionError):
			self.as_user(ADMIN, v1.read_doc, "Email Account", "Native Outbox")
		with self.assertRaises(frappe.PermissionError):
			self._account_as_admin()

	def _account_as_admin(self):
		return self.as_user(ADMIN, v1.create_doc, "Email Account", body={"email_account_name": "Nope", "email_id": "nope@example.com"})

	def test_a_relay_without_sign_in_is_checked_like_a_password_account(self):
		doc = frappe.new_doc("Email Account")
		doc.update({"email_id": "relay@example.com", "enable_outgoing": 1, "no_smtp_authentication": 1, "auth_method": "Basic",
					"smtp_server": "relay.example.com", "smtp_port": "25"})
		with mock.patch.object(frappe, "in_test", False), mock.patch.object(type(doc), "validate_smtp_conn") as check:
			email_account.validate_relay(doc)
			self.assertEqual(check.call_count, 1)
			doc.password = "fake"  # Frappe checks this one itself
			email_account.validate_relay(doc)
			doc.password, doc.no_smtp_authentication = None, 0  # a sign-in account: Frappe's own rule
			email_account.validate_relay(doc)
			doc.no_smtp_authentication, doc.enable_outgoing = 1, 0
			email_account.validate_relay(doc)
			self.assertEqual(check.call_count, 1)
		# the refusal is Frappe's own: the save stops
		doc.enable_outgoing = 1
		with mock.patch.object(frappe, "in_test", False), self.assertRaises(frappe.ValidationError):
			with mock.patch("frappe.email.smtp.smtplib.SMTP", side_effect=ConnectionRefusedError(111, "Connection refused")):
				email_account.validate_relay(doc)

	def test_rename_keeps_the_sender_name_field_in_step(self):
		self._account()
		self.as_user(STAFF, frappe.client.rename_doc, "Email Account", "Native Outbox", "Acme Scheduling")
		self.assertEqual(frappe.db.get_value("Email Account", "Acme Scheduling", "email_account_name"), "Acme Scheduling")

	# -- the test email ---------------------------------------------------------------------------------------
	def test_the_test_email_is_frappes_own_make_for_staff_only(self):
		# what a request reaches: Frappe's make through hooks.py (compat.make, System Users only on every 16)
		make = frappe.get_attr(frappe.override_whitelisted_method("frappe.core.doctype.communication.email.make"))

		self._account(default_outgoing=1)
		frappe.set_user(STAFF)
		try:
			out = make(recipients="check@example.com", subject="Test email", content="<p>Your workspace can send email.</p>",
					   send_email=1, now=1, sender="Native Outbox <native.outbox@example.com>")
		finally:
			frappe.set_user("Administrator")
		queue = frappe.get_all("Email Queue", filters={"communication": out["name"]}, fields=["sender"])
		self.assertEqual(len(queue), 1)
		self.assertIn("native.outbox@example.com", queue[0].sender)
		frappe.set_user(ADMIN)
		try:
			with self.assertRaises(frappe.PermissionError):
				make(recipients="check@example.com", subject="x", content="x", send_email=1)
		finally:
			frappe.set_user("Administrator")

	# -- Scheduler admins -------------------------------------------------------------------------------------
	def _admins(self, user=STAFF):
		filters = [["Has Role", "role", "=", "Scheduler Admin"], ["enabled", "=", 1], ["name", "not in", ["Administrator", "Guest"]]]
		return {r["name"] for r in self.as_user(user, frappe.client.get_list, "User", fields=["name", "full_name", "last_login"], filters=filters, limit_page_length=0)}

	def test_staff_lists_adds_and_removes_scheduler_admins(self):
		# Frappe's paths, routed through compat.py by hooks.py (Frappe has them from 16.61)
		from benchpress_scheduler.compat import bulk_add_roles, bulk_remove_roles

		_user(OTHER, ["Scheduler Host"])
		self.assertIn(ADMIN, self._admins())
		self.assertNotIn("Administrator", self._admins())
		self.as_user(STAFF, bulk_add_roles, [OTHER], ["Scheduler Admin"])
		self.assertIn(OTHER, self._admins())
		self.as_user(STAFF, bulk_remove_roles, [OTHER], ["Scheduler Admin"])
		self.assertNotIn(OTHER, self._admins())
		self.assertIn("Scheduler Host", frappe.get_roles(OTHER))  # only the admin role goes
		# a Scheduler Admin can do none of it: another person's record is refused, and on their own record Frappe keeps
		# the roles as they were (User.roles is permission level 1, System Manager only)
		with self.assertRaises(frappe.PermissionError):
			self.as_user(ADMIN, bulk_add_roles, [OTHER], ["Scheduler Admin"])
		self.as_user(ADMIN, bulk_add_roles, [ADMIN], ["System Manager"])
		self.as_user(ADMIN, bulk_remove_roles, [ADMIN], ["Scheduler Admin"])
		self.assertEqual(set(frappe.get_roles(ADMIN)) & {"System Manager", "Scheduler Admin"}, {"Scheduler Admin"})

	def test_a_new_address_gets_a_website_account_and_the_welcome_mail(self):
		new = "native.new.admin@example.com"
		with mock.patch("frappe.core.doctype.user.user.User.send_welcome_mail_to_user") as welcome:
			self.as_user(STAFF, v1.create_doc, "User", body={"email": new, "first_name": "Nina Park", "enabled": 1,
															 "send_welcome_email": 1, "roles": [{"role": "Scheduler Admin"}]})
		self.assertEqual(welcome.call_count, 1)
		user = frappe.db.get_value("User", new, ["user_type", "full_name"], as_dict=True)
		self.assertEqual((user.user_type, user.full_name), ("Website User", "Nina Park"))  # no Desk (SEC-09)
		self.assertIn(new, self._admins())
		with self.assertRaises(frappe.PermissionError):
			self.as_user(ADMIN, v1.create_doc, "User", body={"email": "native.nope@example.com", "first_name": "Nope"})
