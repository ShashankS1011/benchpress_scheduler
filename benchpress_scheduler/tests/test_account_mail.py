"""Account emails in the Scheduler look (notify/account_mail.py; owner, 12 Dec 2026: the welcome email said
"Welcome to Frappe" with the Frappe logo). Rendered, not sent; rolled back."""

import inspect
import re
import unittest

import frappe
from frappe.email.email_body import get_formatted_html
from frappe.tests import IntegrationTestCase

from benchpress_scheduler.notify import account_mail


def _text(html: str) -> str:
	html = re.sub(r"(?s)<!--.*?-->|<style.*?</style>", "", html)
	return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))


# Frappe sends account mail in templates/emails/auth_email.html (which the app overrides) from 16.50; before, in its
# standard frame, and get_formatted_html takes no wrapper.
@unittest.skipUnless("wrapper" in inspect.signature(get_formatted_html).parameters, "Frappe 16.50+ account mail frame")
class TestAccountMail(IntegrationTestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		self.org = account_mail._org_name()

	def tearDown(self):
		frappe.db.rollback()

	def _wrapped(self, template: str, args: dict, subject: str) -> str:
		from frappe.email.email_body import get_formatted_html

		part = frappe.render_template(f"templates/emails/{template}.html", args)
		return get_formatted_html(subject, part, with_container=True, wrapper="templates/emails/auth_email.html")

	def _check(self, html: str):
		text = _text(html)
		self.assertNotIn("Frappe", text)
		self.assertNotIn("frappe-wordmark", html)
		self.assertIn(f"Sent by {self.org}.", text)
		self.assertIn("bp-card", html)  # the Scheduler card, not Frappe's email-card

	def test_welcome(self):
		html = self._wrapped("new_user", {"first_name": "Nina", "user": "nina@example.com", "link": "https://x.example.com/update-password?key=K", "site_url": "https://x.example.com"}, "s")
		self._check(html)
		text = _text(html)
		self.assertIn("Your account is ready", text)
		self.assertIn("Set your password", text)
		self.assertIn("nina@example.com", text)

	def test_password_reset(self):
		html = self._wrapped("password_reset", {"link": "https://x.example.com/update-password?key=K", "expiry_minutes": 20}, "s")
		self._check(html)
		self.assertIn("The link works for 20 minutes.", _text(html))

	def test_sign_in_link(self):
		html = self._wrapped("login_with_email_link", {"link": "https://x.example.com/login?k=K", "minutes": 10, "app_name": "x"}, "s")
		self._check(html)
		self.assertIn(f"Sign in to {self.org}", _text(html))

	def test_names_are_escaped(self):
		html = self._wrapped("new_user", {"first_name": "<b>x</b>", "user": "a@example.com", "link": "https://x.example.com/k", "site_url": ""}, "s")
		self.assertNotIn("<b>x</b>", html)

	def test_subject_and_app_name_follow_the_workspace(self):
		self.assertEqual(account_mail.welcome_subject(), f"Your {self.org} account is ready")
		frappe.db.set_single_value("Website Settings", "app_name", "Frappe")
		account_mail.sync_app_name()
		self.assertEqual(frappe.db.get_single_value("Website Settings", "app_name"), self.org)
