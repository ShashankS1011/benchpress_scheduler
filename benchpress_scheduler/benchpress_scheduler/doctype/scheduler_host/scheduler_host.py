"""A person who can be booked. This row is also the lock row for bookings (plan §2.6).

Checked here and nowhere else, so a save through REST names each wrong field (`data.fields`). Whether the host takes
bookings (`is_active`, `is_demo`) is at permission level 1: hosts read it, only an admin changes it. Who the host is
(`user`, their email address) is at level 2: only an admin reads it and only a System Manager changes it, so a host
never sees another host's address."""

import frappe
from frappe import _
from frappe.model.document import Document

from benchpress_scheduler.engine.validation import (
	HOST_PHOTO_PREFIXES,
	FieldErrors,
	check_slug,
	check_timezone,
	is_site_file,
	plain,
	safe_file_url,
)
from benchpress_scheduler.unique_fields import UniqueFieldErrors

TIME_FORMATS = {"12h": "12 h", "24h": "24 h"}


class SchedulerHost(UniqueFieldErrors, Document):
	UNIQUE_FIELD_MESSAGES = {
		"slug": "This slug is already taken.",
		"user": "This user already has a host profile.",
	}

	def validate(self):
		self.collect_field_errors().raise_if_any(title=_("Check the profile"))

	def on_update(self):
		if not self.is_new() and self.has_value_changed("slug"):
			from benchpress_scheduler.benchpress_scheduler.doctype.scheduler_event_type.scheduler_event_type import (
				refresh_route_keys,
			)

			refresh_route_keys({"host": self.name})

	def get_field_errors(self) -> dict:
		"""Clean the values in place and return {fieldname: message} for every value that is wrong."""
		return dict(self.collect_field_errors().fields)

	def collect_field_errors(self) -> FieldErrors:
		errors = FieldErrors()
		errors.run("slug", self.check_slug)
		errors.run("display_name", self.check_display_name)
		errors.run("bio", self.check_bio)
		errors.run("photo", self.check_photo)
		errors.run("timezone", self.check_timezone)
		self.time_format = TIME_FORMATS.get(self.time_format, self.time_format)
		errors.run("default_schedule", self.check_default_schedule)
		return errors

	def check_slug(self):
		self.slug = check_slug(self.slug, "Slug", reserved=True)

	def check_display_name(self):
		self.display_name = plain(self.display_name, 140, "Display name", required=True)

	def check_bio(self):
		self.bio = plain(self.bio, 2000, "Bio", multiline=True)

	def check_photo(self):
		self.photo = safe_file_url(self.photo, "Photo")
		# a link to another site would be loaded by every viewer; a value that is already stored is kept, as in Branding
		if self.photo and self.has_value_changed("photo") and not is_site_file(self.photo, HOST_PHOTO_PREFIXES):
			frappe.throw(_("Photo must be a file you uploaded."))

	def check_timezone(self):
		self.timezone = check_timezone(self.timezone, "Time zone")

	def check_default_schedule(self):
		if self.default_schedule and frappe.db.get_value("Scheduler Schedule", self.default_schedule, "host") != self.name:
			frappe.throw(_("The default schedule must belong to this host."))
