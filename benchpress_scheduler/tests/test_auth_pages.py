"""The sign-in pages (auth_pages.py, www/login.py, www/update_password.py, www/welcome.py) and the product page at
the site address (landing/). Frappe's own page logic runs first; these tests check what the app adds.

Run: bench --site scheduler.localhost run-tests --module benchpress_scheduler.tests.test_auth_pages
"""

import os
import re
from unittest import mock

import frappe
from frappe.tests import IntegrationTestCase
from werkzeug.test import EnvironBuilder
from werkzeug.wrappers import Request, Response

from benchpress_scheduler import auth_pages, landing
from benchpress_scheduler.security import headers
from benchpress_scheduler.tests.test_int_headers import run as header_run

FRESH = "t.auth.fresh@example.com"
HOST = "t.auth.host@example.com"
PKG = os.path.dirname(os.path.dirname(__file__))


def request(path="/login", query="", host="scheduler.localhost:8020"):
	env = EnvironBuilder(path=path, query_string=query, base_url=f"http://{host}").get_environ()
	frappe.local.request = Request(env)
	frappe.local.form_dict = frappe._dict(frappe.local.request.args)
	return frappe.local.request


def user(email, roles=()):
	if not frappe.db.exists("User", email):
		frappe.get_doc(
			{"doctype": "User", "email": email, "first_name": "Auth", "send_welcome_email": 0, "user_type": "Website User",
				"roles": [{"role": r} for r in roles]}
		).insert(ignore_permissions=True)


class TestAuthPages(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		frappe.set_user("Administrator")
		user(FRESH)
		user(HOST, ["Scheduler Host"])
		frappe.db.commit()  # nosemgrep: each test rolls back; the two accounts stay until tearDownClass

	@classmethod
	def tearDownClass(cls):
		frappe.set_user("Administrator")
		for email in (FRESH, HOST):
			frappe.delete_doc("User", email, force=True, ignore_permissions=True)
		frappe.db.commit()  # nosemgrep
		super().tearDownClass()

	def setUp(self):
		frappe.set_user("Administrator")
		frappe.local.sched_csp_nonce = None
		request()

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.local.sched_csp_nonce = None
		frappe.flags.pop("sched_product_page_on", None)
		frappe.db.rollback()

	# -- redirect-to stays on this site -----------------------------------------------------------------------
	def test_same_site_path(self):
		ok = {
			"/scheduler/bookings": "/scheduler/bookings",
			"/book/h/x/y?a=1#t": "/book/h/x/y?a=1#t",
			"http://scheduler.localhost:8020/scheduler": "/scheduler",
		}
		for value, want in ok.items():
			self.assertEqual(auth_pages.same_site_path(value), want, value)
		for bad in ("", "//evil.example.com", "https://evil.example.com/x", "/\\evil.example.com", "javascript:alert(1)",
				"http:evil.example.com", "\\\\evil", "/x\ny", "ftp://scheduler.localhost:8020/x", "/login", "/update-password/",
				"scheduler"):
			self.assertEqual(auth_pages.same_site_path(bad), "", bad)

	# -- who lands where ------------------------------------------------------------------------------------------
	def test_a_fresh_account_has_welcome_as_home_and_a_host_keeps_scheduler(self):
		from benchpress_scheduler.desk_gate import home_page

		self.assertEqual(home_page(FRESH), "welcome")
		self.assertEqual(home_page(HOST), "scheduler")
		self.assertIsNone(home_page("Guest"))
		# a portal user of another app (any extra role) keeps Frappe's own choice
		self.assertIsNone(auth_pages.no_role_home_page(FRESH, {"All", "Guest", "Customer"}))
		self.assertEqual(auth_pages.no_role_home_page(FRESH, {"All", "Guest"}), "welcome")
		with mock.patch.object(frappe.db, "get_single_value", return_value="Customer"):
			self.assertEqual(auth_pages.no_role_home_page(FRESH, {"All", "Guest", "Customer"}), "welcome")  # the sign-up role

	def test_access_is_a_scheduler_role_or_system_manager(self):
		self.assertTrue(auth_pages.has_scheduler_access("Administrator"))
		self.assertTrue(auth_pages.has_scheduler_access(HOST))
		self.assertFalse(auth_pages.has_scheduler_access(FRESH))
		self.assertFalse(auth_pages.has_scheduler_access("Guest"))

	# -- /login ---------------------------------------------------------------------------------------------------
	def test_login_keeps_frappes_context_and_adds_the_auth_boot(self):
		from benchpress_scheduler.www import login

		frappe.set_user("Guest")
		request("/login", "redirect-to=/scheduler/bookings")
		ctx = login.get_context(frappe._dict())
		boot = ctx.boot["sched_boot"]
		self.assertEqual((boot["kind"], boot["page"], boot["user"]), ("auth", "login", "Guest"))
		self.assertEqual(boot["auth"]["redirect_to"], "/scheduler/bookings")
		self.assertEqual(boot["auth"]["signup"], not frappe.utils.cint(frappe.get_website_settings("disable_signup")))
		self.assertIn("provider_logins", ctx)  # Frappe's own page logic ran
		self.assertNotIn("csrf_token", ctx.boot)  # a Guest without a session token gets none
		self.assertEqual(ctx.csp_nonce, frappe.local.sched_csp_nonce)
		self.assertTrue(ctx.no_cache)
		for key in ("logo", "primary_color", "organisation_name"):
			self.assertIn(key, boot["branding"])

	def test_login_redirects_a_signed_in_user_as_frappe_does(self):
		from benchpress_scheduler.www import login

		frappe.set_user(HOST)
		frappe.local.session.data.user_type = "Website User"
		request("/login", "redirect-to=https://evil.example.com/x")
		with self.assertRaises(frappe.Redirect):
			login.get_context(frappe._dict())
		self.assertNotIn("evil.example.com", frappe.local.flags.redirect_location)

	def test_login_settings_from_the_context(self):
		ctx = frappe._dict(
			disable_signup=0,
			disable_user_pass_login=1,
			login_with_email_link=1,
			ldap_settings={"enabled": True, "method": "frappe.integrations.doctype.ldap_settings.ldap_settings.login"},
			provider_logins=[
				{"name": "google", "provider_name": "Google", "auth_url": "https://accounts.example.com/o?x=1", "icon": "<img>"},
				{"name": "acme_sso", "provider_name": "Custom", "auth_url": "https://sso.example.com/a"},
				{"name": "bad", "provider_name": "Bad", "auth_url": "javascript:alert(1)"},
			],
		)
		out = auth_pages.login_settings(ctx)
		self.assertEqual((out["signup"], out["password_login"], out["email_link"]), (True, False, True))
		self.assertEqual(out["ldap_method"], "frappe.integrations.doctype.ldap_settings.ldap_settings.login")
		self.assertEqual([p["label"] for p in out["providers"]], ["acme_sso", "Google"])  # A to Z by label
		self.assertTrue(all("<" not in str(v) for p in out["providers"] for v in p.values()))  # never HTML
		ctx.ldap_settings = {"enabled": True, "method": "import os; x"}
		self.assertEqual(auth_pages.login_settings(ctx)["ldap_method"], "")

	def test_providers_come_sorted_a_to_z_with_their_icons_from_one_query(self):
		google = frappe.new_doc("Social Login Key")
		google.update(google.get_social_login_provider("Google"))
		google.update({"social_login_provider": "Google", "client_id": "cid", "client_secret": "secret"})
		google.insert(ignore_permissions=True)
		ctx = frappe._dict(
			provider_logins=[
				{"name": "salesforce", "provider_name": "Salesforce", "auth_url": "https://login.example.com/s"},
				{"name": "google", "provider_name": "Google", "auth_url": "https://accounts.example.com/o"},
				{"name": "acme_sso", "provider_name": "acme SSO", "auth_url": "https://sso.example.com/a"},
			]
		)
		with mock.patch.object(frappe, "get_all", wraps=frappe.get_all) as get_all, mock.patch.object(
			frappe.db, "get_value", wraps=frappe.db.get_value
		) as get_value:
			providers = auth_pages.login_settings(ctx)["providers"]
		self.assertEqual([p["label"] for p in providers], ["acme SSO", "Google", "Salesforce"])
		self.assertEqual([c.args[0] for c in get_all.call_args_list], ["Social Login Key"])
		self.assertFalse([c for c in get_value.call_args_list if c.args and c.args[0] == "Social Login Key"])
		icons = {p["name"]: p["icon"] for p in providers}
		self.assertEqual(icons, {"acme_sso": "", "google": "/assets/frappe/icons/social/google.svg", "salesforce": ""})

	def test_the_boot_branding_comes_from_the_branding_module(self):
		from benchpress_scheduler import branding
		from benchpress_scheduler.www import login, scheduler

		self.assertFalse(hasattr(scheduler, "get_branding"))  # the alias for auth_pages is gone
		frappe.set_user("Guest")
		request("/login")
		with mock.patch.object(auth_pages, "get_public_branding", wraps=branding.get_public_branding) as public:
			ctx = login.get_context(frappe._dict())
		public.assert_called_once()
		self.assertNotIn("email_footer_text", ctx.boot["sched_boot"]["branding"])

	# -- /update-password and /welcome --------------------------------------------------------------------------
	def test_update_password_keeps_frappes_context(self):
		from benchpress_scheduler.www import update_password

		frappe.set_user("Guest")
		request("/update-password", "key=abc")
		ctx = update_password.get_context(frappe._dict())
		self.assertEqual(ctx.parents, [{"name": "me", "title": "My Account"}])  # Frappe's own get_context ran (every 16)
		self.assertEqual(ctx.boot["sched_boot"]["page"], "update-password")
		self.assertFalse(ctx.boot["sched_boot"]["auth"]["signed_in"])

	def test_welcome(self):
		from benchpress_scheduler.www import welcome

		frappe.set_user("Guest")
		request("/welcome")
		with self.assertRaises(frappe.Redirect):
			welcome.get_context(frappe._dict())
		self.assertEqual(frappe.local.flags.redirect_location, "/login?redirect-to=/welcome")

		frappe.set_user(HOST)
		request("/welcome", "redirect-to=/scheduler/bookings")
		with self.assertRaises(frappe.Redirect):
			welcome.get_context(frappe._dict())
		self.assertEqual(frappe.local.flags.redirect_location, "/scheduler/bookings")
		request("/welcome", "redirect-to=/book/x")  # only a /scheduler page, else /scheduler
		with self.assertRaises(frappe.Redirect):
			welcome.get_context(frappe._dict())
		self.assertEqual(frappe.local.flags.redirect_location, "/scheduler")

		frappe.set_user(FRESH)
		request("/welcome")
		ctx = welcome.get_context(frappe._dict())
		boot = ctx.boot["sched_boot"]
		self.assertEqual((boot["page"], boot["auth"]["email"]), ("welcome", FRESH))
		self.assertTrue(ctx.boot["csrf_token"])  # signed in: Sign out posts with it

	def test_the_generated_shells_put_the_nonce_on_every_script(self):
		for name in ("login.html", "update-password.html", "welcome.html"):
			path = os.path.join(PKG, "www", name)
			if not os.path.exists(path):  # written by yarn build; Frappe's own pages answer until then
				continue
			html = open(path).read()
			tags = re.findall(r"<script\b[^>]*>", html)
			self.assertGreaterEqual(len(tags), 3, name)
			for tag in tags:
				self.assertIn('nonce="{{ csp_nonce }}"', tag, name)
			self.assertNotRegex(html, r"\son[a-z]+=", name)
			self.assertNotIn('rel="manifest"', html, name)

	# -- headers ----------------------------------------------------------------------------------------------------
	def test_pages_outside_scheduler_and_book_get_the_script_policy_when_they_set_a_nonce(self):
		self.assertEqual(header_run("/update-password").get("Content-Security-Policy"), "frame-ancestors 'self'")
		nonce = headers.page_nonce()
		want = f"script-src 'self' 'nonce-{nonce}'; object-src 'none'; base-uri 'self'; frame-ancestors 'self'"
		for path in ("/update-password", "/welcome", "/"):
			self.assertEqual(header_run(path).get("Content-Security-Policy"), want, path)
		self.assertEqual(header_run("/login").get("Content-Security-Policy"), want.replace("frame-ancestors 'self'", "frame-ancestors 'none'"))
		own = Response("x", headers={"Content-Security-Policy": "script-src 'none'"})  # a page's own script rule stays
		self.assertEqual(header_run("/x", response=own).get("Content-Security-Policy"), "script-src 'none'; frame-ancestors 'self'")

	# -- the product page -------------------------------------------------------------------------------------------
	def test_product_page_only_when_on(self):
		page = landing.ProductPage("product")
		with mock.patch.object(landing, "is_on", return_value=False):
			self.assertFalse(page.can_render())
		with mock.patch.object(landing, "is_on", return_value=True):
			self.assertTrue(page.can_render())
			self.assertFalse(landing.ProductPage("login").can_render())
			response = page.render()
		html = response.get_data(as_text=True)
		self.assertEqual(response.status_code, 200)
		nonce = frappe.local.sched_csp_nonce
		self.assertTrue(nonce)
		self.assertNotIn(landing.NONCE_MARK, html)
		tags = re.findall(r"<script\b[^>]*>", html)
		self.assertEqual(len(tags), 2)
		for tag in tags:
			self.assertIn(f'nonce="{nonce}"', tag)
		self.assertNotIn("benchpress.example.com", html)
		self.assertNotRegex(html, r"""(?<=["'(])assets/""")  # every asset path is absolute
		self.assertIn('href="/login"', html)
		self.assertIn('href="/book/h/demo-host1/intro-call"', html)
		self.assertIn("github.com", html)
		for ref in set(re.findall(r"/assets/benchpress_scheduler/([\w./-]+\.(?:svg|webp|js|woff2))", html)):
			self.assertTrue(os.path.isfile(os.path.join(PKG, "public", ref)), ref)

	def _save_website_settings_as_website_manager(self, **values):
		"""As Settings > System does: Frappe's REST PUT, by someone who holds Frappe's Website Manager role."""
		from frappe.api.v1 import update_doc

		manager = "auth.pages.website.manager@example.com"
		if not frappe.db.exists("User", manager):
			frappe.get_doc({"doctype": "User", "email": manager, "first_name": "Manager", "send_welcome_email": 0,
							"roles": [{"role": "Website Manager"}]}).insert(ignore_permissions=True)
		frappe.set_user(manager)
		frappe.flags.mute_messages = True
		try:
			frappe.local.form_dict = frappe._dict(data=frappe.as_json(values))
			return update_doc("Website Settings", "Website Settings")
		finally:
			frappe.flags.mute_messages = False
			frappe.set_user("Administrator")
			frappe.local.form_dict = frappe._dict()

	def test_product_switch_is_website_settings_home_page(self):
		frappe.db.set_single_value("Website Settings", "home_page", "")
		frappe.flags.pop("sched_product_page_on", None)
		self.assertFalse(landing.is_on())
		self._save_website_settings_as_website_manager(home_page="product")
		frappe.flags.pop("sched_product_page_on", None)  # set by the save: read the stored value
		self.assertEqual(frappe.db.get_single_value("Website Settings", "home_page"), "product")
		self.assertTrue(landing.is_on())
		self._save_website_settings_as_website_manager(home_page="")
		self.assertEqual(frappe.db.get_single_value("Website Settings", "home_page"), "")
		self.assertFalse(landing.is_on())

	def test_signup_switch_is_website_settings_disable_signup(self):
		frappe.db.set_single_value("Website Settings", "disable_signup", 1)
		self._save_website_settings_as_website_manager(disable_signup=0)
		self.assertEqual(frappe.utils.cint(frappe.db.get_single_value("Website Settings", "disable_signup")), 0)
		self._save_website_settings_as_website_manager(disable_signup=1)
		self.assertEqual(frappe.utils.cint(frappe.db.get_single_value("Website Settings", "disable_signup")), 1)
