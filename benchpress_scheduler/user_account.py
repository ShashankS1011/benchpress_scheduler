"""The rules for a person changing their own User (Settings › Profile saves it through frappe.client).

Frappe lets every user write their own User at permission level 0: their password without the old one, `enabled`,
`username`, the sessions and IP rules, social logins and more. A host or a Scheduler Admin changes only their name,
photo and time zone here, so any other change is refused; a password goes through Frappe's `update_password`, which
asks for the old one. The check runs before Frappe's own `validate`, which clears `new_password` and fills derived
fields such as `full_name`.

Frappe checks that a first name is there only later and names no field, takes any time zone text, and takes any
address as the photo. Settings › Profile needs each wrong field named (`data.fields`), and a photo must be a file this
site holds, never an outside address that would load from another site whenever the avatar shows. The rules apply
only to the signed-in person's own record, so sign-up, social sign-in and an admin's changes run as before."""

import frappe
from frappe import _
from frappe.model import default_fields, no_value_fields, table_fields

from benchpress_scheduler.engine.validation import FieldErrors, known_zone

MAX_NAME = 140
ACCOUNT_FIELDS = frozenset({"first_name", "last_name", "user_image", "time_zone"})
SCHEDULER_ROLES = frozenset({"Scheduler Host", "Scheduler Admin"})


def check_own_account(user, method=None):
	# server code that saves with ignore_permissions (make_me_host adding a role) is not the person's own edit
	if frappe.session.user != user.name or user.is_new() or user.flags.ignore_permissions:
		return
	check_only_account_fields_changed(user)
	errors = FieldErrors()
	errors.run("first_name", check_first_name, user)
	errors.run("last_name", check_last_name, user)
	errors.run("time_zone", check_time_zone, user)
	errors.run("user_image", check_user_image, user)
	errors.raise_if_any(title=_("Check your account"))


def check_only_account_fields_changed(user):
	roles = set(frappe.get_roles())
	if "System Manager" in roles or not roles & SCHEDULER_ROLES:
		return
	before = user.get_doc_before_save()
	changed = [
		df.fieldname
		for df in user.meta.fields
		if df.fieldname not in ACCOUNT_FIELDS
		and df.fieldname not in default_fields
		and (df.fieldtype in table_fields or df.fieldtype not in no_value_fields)
		and get_compared_value(user, df) != get_compared_value(before, df)
	]
	if changed:
		frappe.throw(_("Only your name, photo and time zone can be changed here."), frappe.PermissionError)


def get_compared_value(doc, df):
	"""A field's value as a save changes it: a table by its rows' values, an empty value as None."""
	value = doc.get(df.fieldname)
	if df.fieldtype in table_fields:
		child_fields = [field.fieldname for field in frappe.get_meta(df.options).fields if field.fieldtype not in no_value_fields]
		return [tuple(row.get(field) or None for field in child_fields) for row in value or []]
	return value or None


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
