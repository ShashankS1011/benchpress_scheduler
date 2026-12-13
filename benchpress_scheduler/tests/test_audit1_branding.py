"""Security audit run-1, WP3: branding and the mail brand.

Run: bench --site scheduler.localhost run-tests --app benchpress_scheduler --module benchpress_scheduler.tests.test_audit1_branding

Rolled back after each test; nothing is committed.
"""

import os
from unittest import mock

import frappe
from frappe.tests import IntegrationTestCase

from benchpress_scheduler.notify import mail

BRANDING = "Scheduler Branding"


class BrandingCase(IntegrationTestCase):
	def setUp(self):
		super().setUp()
		frappe.set_user("Administrator")
		self.addCleanup(self.restore)

	def restore(self):
		frappe.db.rollback()
		for doctype in (BRANDING, "Website Settings"):
			frappe.clear_document_cache(doctype, doctype)
		frappe.clear_cache(doctype="Website Settings")

	def save_name(self, name: str):
		doc = frappe.get_doc(BRANDING)
		doc.organisation_name = name
		doc.short_name = ""
		doc.save(ignore_permissions=True)
		return doc

	def app_name(self) -> str:
		return frappe.db.get_single_value("Website Settings", "app_name")


class TestAppName(BrandingCase):
	def test_saving_the_branding_updates_app_name_in_the_same_save(self):
		for name in ("Audit One A", "Audit One B", "Audit One A"):
			self.save_name(name)
			self.assertEqual(self.app_name(), name)

	def test_organisation_name_drops_double_quotes_and_backticks(self):
		doc = self.save_name('Acme "Quoted" `Tick` O\'Brien & Sons')
		self.assertEqual(doc.organisation_name, "Acme Quoted Tick O'Brien & Sons")
		self.assertEqual(doc.short_name, "Acme Quoted Tick O'Brien")
		self.assertEqual(self.app_name(), "Acme Quoted Tick O'Brien & Sons")

	def test_the_sign_in_page_escapes_app_name(self):
		"""An upgrade guard: Frappe's templates must keep escaping the value (it passes on Frappe 16.62)."""
		raw = 'x" onfocus="y'
		frappe.db.set_single_value("Website Settings", "app_name", raw)
		frappe.clear_cache(doctype="Website Settings")
		from frappe.website.serve import get_response_content

		html = get_response_content("/login")
		self.assertNotIn(raw, html)


class TestEncodedParentPath(BrandingCase):
	def test_logo_size_refuses_an_encoded_parent_path(self):
		from PIL import Image

		outside = frappe.get_site_path("public", "t-audit1-outside.png")
		Image.new("RGB", (30, 10)).save(outside)
		self.addCleanup(os.remove, outside)
		self.assertIsNone(mail._logo_size("/files/%2e%2e/t-audit1-outside.png"))
		self.assertIsNone(mail._logo_size("/files/%2E%2E/t-audit1-outside.png"))
		with mock.patch("PIL.Image.open") as opened:
			self.assertIsNone(mail._logo_size("/files/%2e%2e/%2e%2e/x.png"))
		opened.assert_not_called()

	def test_branding_refuses_an_encoded_parent_path_as_logo(self):
		doc = frappe.get_doc(BRANDING)
		for value in ("/files/%2e%2e/x.png", "/files/%252e%252e/x.png", "/assets/%2e%2e/x.png"):
			doc.logo = value
			with self.assertRaises(frappe.ValidationError, msg=value):
				doc.save(ignore_permissions=True)
		doc = frappe.get_doc(BRANDING)
		doc.logo = "/files/ok.png"
		doc.save(ignore_permissions=True)
