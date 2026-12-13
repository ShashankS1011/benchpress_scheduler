"""A taken value of a `unique` field, refused by the database, named by its field.

Frappe's own refusal says "<label> must be unique" without the field (and on Postgres without the label), so a form
cannot put the message by the field. A controller lists its words per unique field in `UNIQUE_FIELD_MESSAGES`; the
refusal then carries `data.fields` like every other check, at no cost to a save that succeeds."""

import re

import frappe
from frappe import _

from benchpress_scheduler.engine.validation import FieldErrors

POSTGRES_KEY = re.compile(r"Key \(([a-z0-9_]+)\)=")


class UniqueFieldErrors:
	UNIQUE_FIELD_MESSAGES: dict[str, str] = {}

	def show_unique_validation_message(self, e):
		fieldname = self.get_unique_fieldname(e)
		message = self.UNIQUE_FIELD_MESSAGES.get(fieldname)
		if not message:
			return super().show_unique_validation_message(e)
		errors = FieldErrors()
		errors.add(fieldname, _(message))
		errors.raise_if_any(frappe.UniqueValidationError)

	def get_unique_fieldname(self, e) -> str:
		if frappe.db.db_type == "mariadb":
			key_name = str(e).split("'")[-2]
			try:
				return self.get_field_name_by_key_name(key_name)
			except IndexError:
				return key_name
		found = POSTGRES_KEY.search(str(e))
		return found.group(1) if found else ""
