"""One record drives the host app, the booking pages and the mail (R-BRD-01).

Checked here and nowhere else, so a save through REST names each wrong field (`data.fields`). branding.py reads it
through Frappe's document cache, which a save clears after commit."""

import re

import frappe
from frappe import _
from frappe.model.document import Document

from benchpress_scheduler.engine.validation import FieldErrors, check_color, is_site_file, plain, safe_file_url

IMAGE = re.compile(r"\.(png|jpe?g|gif|webp|svg|ico)$", re.I)
IMAGE_FIELDS = (("logo", "Logo"), ("logo_dark", "Logo for dark mode"), ("favicon", "Favicon"))


class SchedulerBranding(Document):
	def validate(self):
		self.collect_field_errors().raise_if_any(title=_("Check the branding"))

	def on_update(self):
		from benchpress_scheduler.notify.account_mail import sync_app_name

		sync_app_name(self.organisation_name)  # Frappe's own email subjects ("Login To {0}") use Website Settings app_name

	def get_field_errors(self) -> dict:
		"""Clean the values in place and return {fieldname: message} for every value that is wrong."""
		return dict(self.collect_field_errors().fields)

	def collect_field_errors(self) -> FieldErrors:
		errors = FieldErrors()
		errors.run("organisation_name", self.check_organisation_name)
		errors.run("short_name", self.check_short_name)
		for fieldname, label in IMAGE_FIELDS:
			errors.run(fieldname, self.check_image, fieldname, label)
		errors.run("primary_color", self.check_color, "primary_color", "Primary colour")
		errors.run("accent_color", self.check_color, "accent_color", "Accent colour")
		errors.run("email_footer_text", self.check_email_footer_text)
		return errors

	def check_organisation_name(self):
		# names end up in page titles and mail subjects: no angle brackets, and no quotes that could close an attribute
		self.organisation_name = remove_markup_characters(plain(self.organisation_name, 80, "Organisation name", required=True))
		if not self.organisation_name:
			frappe.throw(_("Organisation name is required."))

	def check_short_name(self):
		short_name = remove_markup_characters(plain(self.short_name, 24, "Short name"))
		self.short_name = short_name or (self.organisation_name or "")[:24]

	def check_image(self, fieldname: str, label: str):
		"""An image this site serves: one the standard uploader stored (/files/...) or one of the app's own. A value that
		is already stored is kept as it is."""
		value = safe_file_url(self.get(fieldname), label)
		if value and self.has_value_changed(fieldname) and not is_site_image(value):
			frappe.throw(_("{0} must be an image you uploaded.").format(_(label)))
		self.set(fieldname, value)

	def check_color(self, fieldname: str, label: str):
		self.set(fieldname, check_color(self.get(fieldname), label))

	def check_email_footer_text(self):
		self.email_footer_text = plain(self.email_footer_text, 500, "Email footer text", multiline=True)


def is_site_image(url: str) -> bool:
	return is_site_file(url, ("/files/", "/assets/")) and bool(IMAGE.search(url.split("?")[0]))


def remove_markup_characters(text: str) -> str:
	return " ".join(text.translate(str.maketrans("", "", "<>\"`")).split())
