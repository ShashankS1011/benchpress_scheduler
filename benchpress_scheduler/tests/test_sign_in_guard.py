"""The lock-out guard on the server (sign_in_guard.py) and the sign-in settings' Frappe records.

Frappe refuses only one path (System Settings with password sign-in off and no enabled key, LDAP or email link). The
doc_events in hooks.py refuse every save or delete that leaves no way in: through Desk (doc.save / delete_doc) and
through REST (frappe.client.set_value / delete, which Settings › Sign-in uses). Also: who may read these records, and
the patch that turns off OAuth dynamic client registration.

Refused saves throw before System Settings' on_update, so no cache ever holds a value of these tests; a test that must
pass the System Settings check calls the hook directly instead of saving.

Run: bench --site scheduler.localhost run-tests --module benchpress_scheduler.tests.test_sign_in_guard
"""

import frappe
import frappe.client
from frappe.core.doctype.system_settings.system_settings import clear_system_settings_cache
from frappe.tests import IntegrationTestCase

from benchpress_scheduler import sign_in_guard
from benchpress_scheduler.patches import oauth_self_registration_off

ADMIN = "t.signin.admin@example.com"
HOST = "t.signin.host@example.com"


def key(provider="Google", label=None, enabled=1, secret="s3cret", base_url="https://www.googleapis.com", client_id="cid"):
	doc = frappe.new_doc("Social Login Key")
	doc.update(doc.get_social_login_provider(provider) if provider != "Custom" else {})
	doc.update(
		{
			"social_login_provider": provider,
			"provider_name": label or provider,
			"enable_social_login": enabled,
			"client_id": client_id,
			"client_secret": secret,
			"base_url": base_url,
		}
	)
	if provider == "Custom":
		doc.update(
			{
				"authorize_url": "/authorize",
				"access_token_url": "/token",
				"api_endpoint": "/userinfo",
				"custom_base_url": 1,
				"redirect_url": f"/api/method/frappe.integrations.oauth2_logins.custom/{frappe.scrub(label)}",
			}
		)
	return doc.insert()


def ways(password=True, email_link=False, ldap=False):
	frappe.db.set_single_value("System Settings", "disable_user_pass_login", 0 if password else 1)
	frappe.db.set_single_value("System Settings", "login_with_email_link", 1 if email_link else 0)
	frappe.db.set_single_value("LDAP Settings", "enabled", 1 if ldap else 0)


def user(email, roles):
	if not frappe.db.exists("User", email):
		frappe.get_doc(
			{"doctype": "User", "email": email, "first_name": "Sign-in", "send_welcome_email": 0, "roles": [{"role": r} for r in roles]}
		).insert(ignore_permissions=True)


class TestSignInGuard(IntegrationTestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		ways()
		for name in frappe.get_all("Social Login Key", pluck="name"):
			frappe.delete_doc("Social Login Key", name, force=True, ignore_permissions=True, delete_permanently=True)

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.db.rollback()
		clear_system_settings_cache()
		frappe.clear_document_cache("System Settings")
		frappe.clear_document_cache("LDAP Settings")

	# -- what counts -----------------------------------------------------------------------------------------------
	def test_only_complete_enabled_providers_count(self):
		key("Google")
		key("GitHub", secret="", enabled=0)
		key("Office 365", base_url="")
		key("Facebook", enabled=0)
		self.assertEqual(sign_in_guard.complete_providers(), {"google"})

	# -- System Settings ---------------------------------------------------------------------------------------------
	def test_password_off_with_no_other_way_is_refused_before_frappes_own_check(self):
		settings = frappe.get_doc("System Settings")
		settings.disable_user_pass_login = 1
		with self.assertRaises(sign_in_guard.LastWayInError) as caught:
			settings.save()
		self.assertIn("Password sign-in is the only way in now", str(caught.exception))

	def test_an_enabled_key_with_no_secret_does_not_count_though_frappe_counts_it(self):
		key("GitHub", secret="", enabled=0)
		frappe.db.set_value("Social Login Key", "github", "enable_social_login", 1)  # as an old Desk save could leave it
		settings = frappe.get_doc("System Settings")
		settings.disable_user_pass_login = 1
		with self.assertRaises(sign_in_guard.LastWayInError):
			settings.save()

	def test_password_off_passes_with_a_complete_provider_ldap_or_the_email_link(self):
		for setup in (lambda: key("Google"), lambda: ways(ldap=True), lambda: ways(email_link=True)):
			setup()
			settings = frappe.get_doc("System Settings")
			settings.disable_user_pass_login = 1
			sign_in_guard.check_system_settings(settings)  # no error (not saved: see the module docstring)
			frappe.db.rollback()
			self.setUp()

	def test_email_link_off_when_it_is_the_only_way_is_refused_over_rest(self):
		ways(password=False, email_link=True)
		with self.assertRaises(sign_in_guard.LastWayInError) as caught:
			frappe.client.set_value("System Settings", "System Settings", {"login_with_email_link": 0})
		self.assertIn("Sign-in link by email is the only way in now", str(caught.exception))

	def test_unrelated_system_settings_saves_are_left_alone(self):
		ways(password=False)  # a site already without a way in (only bench can make one) still saves other fields
		settings = frappe.get_doc("System Settings")
		settings._doc_before_save = frappe.get_doc("System Settings")
		settings.session_expiry = "170:00"
		sign_in_guard.check_system_settings(settings)

	# -- Social Login Key --------------------------------------------------------------------------------------------
	def test_turning_off_the_last_provider_is_refused_in_desk_and_over_rest(self):
		key("Google")
		ways(password=False)
		doc = frappe.get_doc("Social Login Key", "google")
		doc.enable_social_login = 0
		with self.assertRaises(sign_in_guard.LastWayInError) as caught:
			doc.save()
		self.assertIn("Google is the only way in now", str(caught.exception))
		with self.assertRaises(sign_in_guard.LastWayInError):
			frappe.client.set_value("Social Login Key", "google", {"enable_social_login": 0})

	def test_emptying_the_base_address_of_the_last_provider_is_refused(self):
		# Frappe itself refuses an empty client ID or secret on an enabled key, and an empty base address when the
		# addresses are paths; a provider with full addresses (Google) it lets through without a base address
		key("Google")
		ways(password=False)
		with self.assertRaises(sign_in_guard.LastWayInError):
			frappe.client.set_value("Social Login Key", "google", {"base_url": ""})

	def test_deleting_the_last_provider_is_refused_in_desk_and_over_rest(self):
		key("Google")
		ways(password=False)
		with self.assertRaises(sign_in_guard.LastWayInError):
			frappe.delete_doc("Social Login Key", "google")
		with self.assertRaises(sign_in_guard.LastWayInError):
			frappe.client.delete("Social Login Key", "google")
		self.assertTrue(frappe.db.exists("Social Login Key", "google"))

	def test_providers_change_freely_while_another_way_stays(self):
		key("Google")
		key("Custom", label="Company SSO", base_url="https://sso.example.com")
		ways(password=False)
		frappe.client.set_value("Social Login Key", "google", {"enable_social_login": 0})
		ways(password=True)
		frappe.client.delete("Social Login Key", "company_sso")
		frappe.client.set_value("Social Login Key", "google", {"enable_social_login": 1, "client_secret": "new"})
		self.assertEqual(sign_in_guard.complete_providers(), {"google"})

	def test_a_secret_left_out_of_the_save_is_kept(self):
		key("Google")
		ways(password=False)
		frappe.client.set_value("Social Login Key", "google", {"sign_ups": "Deny"})  # the dummy secret stays
		self.assertEqual(sign_in_guard.complete_providers(), {"google"})

	# -- LDAP Settings -----------------------------------------------------------------------------------------------
	def test_ldap_off_when_it_is_the_only_way_is_refused(self):
		ways(password=False, ldap=True)
		doc = frappe.get_doc("LDAP Settings")
		before = frappe.get_doc("LDAP Settings")
		doc._doc_before_save = before
		doc.enabled = 0
		with self.assertRaises(sign_in_guard.LastWayInError):
			sign_in_guard.check_ldap_settings(doc)
		ways(password=True, ldap=True)
		sign_in_guard.check_ldap_settings(doc)

	# -- who may read and change these records over REST --------------------------------------------------------------
	def test_only_system_managers_reach_the_records(self):
		user(ADMIN, ["Scheduler Admin"])
		user(HOST, ["Scheduler Host"])
		for person in (ADMIN, HOST):
			frappe.set_user(person)
			for doctype in ("Social Login Key", "OAuth Client"):
				with self.assertRaises(frappe.PermissionError, msg=f"{person} {doctype}"):
					frappe.client.get_list(doctype, fields=["name"])
			for doctype in ("System Settings", "LDAP Settings", "Google Settings", "OAuth Settings"):
				with self.assertRaises(frappe.PermissionError, msg=f"{person} {doctype}"):
					frappe.client.get_single_value(doctype, "modified")
			# Website Settings is Website Manager's alone (a System Manager without it cannot read it either): the screen
			# asks frappe.client.has_permission first and leaves the New accounts switch out
			with self.assertRaises(frappe.PermissionError):
				frappe.client.set_value("Website Settings", "Website Settings", {"disable_signup": 0})
		frappe.set_user("Administrator")
		self.assertIsNotNone(frappe.client.get_list("Social Login Key", fields=["name"]))

	def test_the_list_answers_a_stored_secret_masked_never_in_clear(self):
		key("Google", secret="plain-secret-value")
		row = frappe.client.get_list("Social Login Key", fields=["name", "client_secret"])[0]
		self.assertTrue(row["client_secret"])
		self.assertNotIn("plain", row["client_secret"])


class TestOAuthSelfRegistrationPatch(IntegrationTestCase):
	def tearDown(self):
		frappe.db.rollback()
		frappe.clear_document_cache("OAuth Settings")

	def value(self):
		return frappe.utils.cint(frappe.db.get_single_value("OAuth Settings", "enable_dynamic_client_registration"))

	def test_turns_it_off_once_and_leaves_an_off_switch_alone(self):
		frappe.db.set_single_value("OAuth Settings", "enable_dynamic_client_registration", 1)
		frappe.db.delete("OAuth Client", {"owner": "Guest"})
		oauth_self_registration_off.execute()
		self.assertEqual(self.value(), 0)
		self.assertFalse(frappe.get_cached_value("OAuth Settings", "OAuth Settings", "enable_dynamic_client_registration"))
		oauth_self_registration_off.execute()
		self.assertEqual(self.value(), 0)

	def test_a_site_where_an_app_registered_itself_keeps_it_on(self):
		frappe.db.set_single_value("OAuth Settings", "enable_dynamic_client_registration", 1)
		client = frappe.get_doc(
			{"doctype": "OAuth Client", "app_name": "Agent", "redirect_uris": "https://agent.example.com/cb", "default_redirect_uri": "https://agent.example.com/cb", "scopes": "all"}
		).insert(ignore_permissions=True)
		frappe.db.set_value("OAuth Client", client.name, "owner", "Guest", update_modified=False)
		oauth_self_registration_off.execute()
		self.assertEqual(self.value(), 1)
