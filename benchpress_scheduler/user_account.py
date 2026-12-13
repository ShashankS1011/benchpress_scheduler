"""The rules for a person changing their own User (Settings › Profile saves it through frappe.client).

Frappe checks that a first name is there only after this runs and names no field, takes any time zone text, and takes
any address as the photo. Settings › Profile needs each wrong field named (`data.fields`), and a photo must be a file
this site holds, never an outside address that would load from another site whenever the avatar shows. The rules
apply only to the signed-in person's own record, so sign-up, social sign-in and an admin's changes run as before."""

import frappe
from frappe import _

from benchpress_scheduler.engine.validation import FieldErrors, known_zone

MAX_NAME = 140


def check_own_account(user, method=None):
	if frappe.session.user != user.name or user.is_new():
		return
	errors = FieldErrors()
	errors.run("first_name", check_first_name, user)
	errors.run("last_name", check_last_name, user)
	errors.run("time_zone", check_time_zone, user)
	errors.run("user_image", check_user_image, user)
	errors.raise_if_any(title=_("Check your account"))


def check_first_name(user):
	user.first_name = (user.first_name or "").strip()
	if not user.first_name:
		frappe.throw(_("Enter a first name."))
	if len(user.first_name) > MAX_NAME:
		frappe.throw(_("Shorten the first name to {0} characters or fewer.").format(MAX_NAME))


def check_last_name(user):
	user.last_name = (user.last_name or "").strip()
	if len(user.last_name) > MAX_NAME:
		frappe.throw(_("Shorten the last name to {0} characters or fewer.").format(MAX_NAME))


def check_time_zone(user):
	if user.time_zone and not known_zone(user.time_zone):
		frappe.throw(_("Pick a time zone from the list."))


def check_user_image(user):
	image = (user.user_image or "").strip()
	if not image or not user.has_value_changed("user_image"):
		return
	if not image.startswith(("/files/", "/private/files/")):
		frappe.throw(_("Upload the photo from your device. A link to another site is not used."))
	if not frappe.db.exists("File", {"file_url": image}):
		frappe.throw(_("That photo is not on this site any more. Upload it again."))
