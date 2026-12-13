"""Install and migrate entry points (hooks.py). Everything is idempotent: it runs on install-app
and again on every migrate. Roles and defaults are created in code, never as fixtures."""

import frappe
from frappe.utils import create_batch

from benchpress_scheduler.api._common import ADMIN_ROLE, HOST_ROLE
from benchpress_scheduler.notify.brand import DEFAULT_ACCENT, DEFAULT_PRIMARY

ROLES = (HOST_ROLE, ADMIN_ROLE)
USER_BATCH = 500


def after_install():
	_run()


def after_migrate():
	_run()


def _run():
	site_zone = frappe.db.get_single_value("System Settings", "time_zone")  # before it gets its own default below
	ensure_roles()
	ensure_system_defaults()
	ensure_singles(site_zone)
	move_untouched_default_accent()
	from benchpress_scheduler.notify.account_mail import sync_app_name

	sync_app_name()  # Frappe's account email subjects read Website Settings app_name ("Frappe" on a new site)
	# sync_host_starts() runs only from patches/booking_indexes.py: as an UPDATE it locks every booking host row. The
	# composite indexes come from each DocType's on_doctype_update and the patches, not from every migrate.
	frappe.db.commit()  # nosemgrep: install hook must persist before migrate continues


def ensure_roles():
	"""The two app roles exist, are enabled and have no Desk access (SEC-09): a user who has only these is a Website
	User. Frappe decides the user type from the roles each time a user is saved."""
	for name in ROLES:
		if frappe.db.exists("Role", name):
			doc = frappe.get_doc("Role", name)
			changed = False
			for field, value in (("desk_access", 0), ("disabled", 0)):
				if doc.get(field) != value:
					doc.set(field, value)
					changed = True
			if changed:
				doc.save(ignore_permissions=True)
		else:
			frappe.get_doc(
				{"doctype": "Role", "role_name": name, "desk_access": 0, "is_custom": 1}
			).insert(ignore_permissions=True)


def refresh_user_types() -> int:
	"""Move System Users whose roles give no Desk access (hosts, Scheduler Admins) to Website User. Returns how many."""
	holders = frappe.get_all("Has Role", filters={"parenttype": "User", "role": ("in", ROLES)}, pluck="parent", distinct=True)
	desk_roles = frappe.get_all("Role", filters={"desk_access": 1}, pluck="name")
	moved = 0
	for batch in create_batch(holders, USER_BATCH):
		system_users = frappe.get_all(
			"User",
			filters=[["name", "in", batch], ["name", "not in", ("Administrator", "Guest")], ["user_type", "=", "System User"]],
			pluck="name",
		)
		has_desk = set(
			frappe.get_all(
				"Has Role",
				filters={"parenttype": "User", "parent": ("in", system_users), "role": ("in", desk_roles)},
				pluck="parent",
				distinct=True,
			)
			if system_users and desk_roles
			else ()
		)
		for name in system_users:
			if name in has_desk:
				continue
			frappe.db.set_value("User", name, "user_type", "Website User", update_modified=False)
			frappe.clear_cache(user=name)
			moved += 1
	return moved


def ensure_system_defaults():
	"""Fill System Settings language and time zone only when they are empty."""
	current = frappe.db.get_single_value("System Settings", "language")
	zone = frappe.db.get_single_value("System Settings", "time_zone")
	if current and zone:
		return
	settings = frappe.get_doc("System Settings")
	if not current:
		settings.language = "en"
	if not zone:
		settings.time_zone = "UTC"
	settings.flags.ignore_mandatory = True
	settings.save(ignore_permissions=True)


SETTINGS_DEFAULTS = {
	"week_start": "Monday",
	"time_format": "12 h",
	"default_min_notice_minutes": 60,
	"default_window_days": 30,
	"pending_expiry_hours": 48,
	"jitsi_base_url": "https://meet.jit.si",
	"show_powered_by": 1,
}

# Plan §2.2 and docs/45-design-notes.md §8. The colours come from design/brand-defaults.json (plan 40 D-18).
BRANDING_DEFAULTS = {
	"organisation_name": "Benchpress Scheduler",
	"short_name": "Scheduler",
	"primary_color": DEFAULT_PRIMARY,
	"accent_color": DEFAULT_ACCENT,
}

# The install defaults before the redesign (plan 40 D-18), which are also the field defaults of
# scheduler_branding.json that Frappe's init_singles stores on a fresh install (D-22 keeps them there).
# This is the one place the old colour is named: `move_untouched_default_accent` compares against it.
OLD_DEFAULTS = {
	"organisation_name": "Benchpress Scheduler",
	"short_name": "Scheduler",
	"primary_color": "#0F766E",
	"accent_color": "#3D9C94",
}
_LOGO_FIELDS = ("logo", "logo_dark", "favicon")

# Search indexes of plan §2.5 that Frappe cannot express in the DocType JSON (composite). Single-column ones are
# `search_index` on the field. Applied by each DocType's `on_doctype_update` (add_indexes_of) and by the patches.
COMPOSITE_INDEXES = (
	("Scheduler Booking", ["event_type", "start_utc"]),
	("Scheduler Booking", ["event_type", "created_at_utc"]),
	("Scheduler Job", ["status", "next_try_at_utc"]),
	("Scheduler Job", ["status", "modified"]),  # R-11: the daily purge
	("Scheduler Job", ["modified", "name"]),  # the Activity log, newest first
	("Scheduler Booking Reminder", ["sent_at_utc", "due_at_utc"]),  # R-11: the 5-minute reminder scan
	# the 5-minute expiry and completion scans
	("Scheduler Booking", ["status", "end_utc"]),
	("Scheduler Booking", ["status", "expires_at_utc"]),
	# within one status, the Bookings list order; and every column the dashboard counts and the reports read, so
	# those scans never leave the index (api/booking_reads.py). Replaces (status, start_utc).
	("Scheduler Booking", ["status", "start_utc", "end_utc", "no_show", "event_type"]),
	("Scheduler Booking", ["event_type", "invitee_email"]),  # one invitee's bookings of an event type
	("Scheduler Booking Host", ["host", "booking_start_utc"]),  # a host's bookings in a window
	("Scheduler Booking Host", ["parent", "host"]),  # the per-host report reaches a booking's hosts from the index
)
# Indexes a later one replaced (dropped by patches/scale_read_indexes.py once the replacement exists). The single
# `status` and `start_utc` indexes go with their `search_index` flag (Frappe drops those on the model sync).
REPLACED_INDEXES = (("Scheduler Booking", "status_start_utc_index", "status_start_utc_end_utc_no_show_event_type_index"),)


# The workspace time zone of a new site whose System Settings has no zone yet (the setup wizard never ran).
FALLBACK_ZONE = "Asia/Kolkata"
# Fields where an empty stored value means "never set": Frappe writes an empty row for them at install (I-03).
BLANK_IS_MISSING = {"default_timezone"}


def _single_has(doctype: str, field: str) -> bool:
	S = frappe.qb.DocType("Singles")
	rows = frappe.qb.from_(S).select(S.value).where(S.doctype == doctype).where(S.field == field).limit(1).run()
	if not rows:
		return False
	return field not in BLANK_IS_MISSING or rows[0][0] not in (None, "")


def _ensure_single(doctype: str, defaults: dict):
	"""Write a default for every field that has no stored value yet. A value an admin saved
	(even a blank one) is never overwritten."""
	if not frappe.db.exists("DocType", doctype):
		return
	missing = {k: v for k, v in defaults.items() if not _single_has(doctype, k)}
	if not missing:
		return
	doc = frappe.get_doc(doctype)
	doc.update(missing)
	doc.flags.ignore_permissions = True
	doc.save()


_UNSET = object()


def ensure_singles(site_zone=_UNSET):
	"""Scheduler Settings and Scheduler Branding exist after install with the plan defaults. The workspace time zone
	is the site's zone (System Settings); a site that has none yet gets FALLBACK_ZONE (I-03). `site_zone` is the
	site's zone as it was before this install gave System Settings its own default."""
	if site_zone is _UNSET:
		site_zone = frappe.db.get_single_value("System Settings", "time_zone")
	_ensure_single("Scheduler Settings", {**SETTINGS_DEFAULTS, "default_timezone": site_zone or FALLBACK_ZONE})
	_ensure_single("Scheduler Branding", BRANDING_DEFAULTS)


def branding_untouched(row: dict) -> bool:
	"""True when nobody has changed the Branding record: the name, short name and both colours are exactly the old
	install defaults and no logo (light or dark) or favicon is set. Colours compare without case."""
	for key, old in OLD_DEFAULTS.items():
		value = str(row.get(key) or "").strip()
		if key.endswith("_color"):
			value, old = value.upper(), old.upper()
		if value != old:
			return False
	return not any(str(row.get(key) or "").strip() for key in _LOGO_FIELDS)


def move_untouched_default_accent() -> bool:
	"""Give an untouched Branding record the new default colours of design/brand-defaults.json (plan 40 D-18).

	Runs from the `default_accent_untouched` patch (existing sites) and from `_run()` (after_install and
	after_migrate), because on a fresh install Frappe stores the DocType JSON defaults before after_install and
	patches do not run there. A record anybody named, recoloured or gave a logo is left as it is, so a tenant keeps
	the colour they saved. Safe to run any number of times. Returns True when it moved the record."""
	if not frappe.db.exists("DocType", "Scheduler Branding"):
		return False
	row = frappe.db.get_singles_dict("Scheduler Branding") or {}
	if not branding_untouched(row):
		return False
	frappe.db.set_single_value(
		"Scheduler Branding", {"primary_color": DEFAULT_PRIMARY, "accent_color": DEFAULT_ACCENT}
	)
	frappe.clear_document_cache("Scheduler Branding", "Scheduler Branding")
	return True


def add_indexes_of(doctype: str) -> None:
	"""Add the composite indexes of one DocType that are missing (its controller's `on_doctype_update`). `add_index`
	skips an index that exists; a column that is not there yet is left for the next run."""
	if not frappe.db.table_exists(doctype):
		return
	for dt, fields in COMPOSITE_INDEXES:
		if dt == doctype and all(frappe.db.has_column(doctype, f) for f in fields):
			frappe.db.add_index(doctype, fields)


def ensure_indexes():
	"""Every composite index of every DocType (the patches, for sites that exist). Safe to run any number of times."""
	for doctype in dict.fromkeys(dt for dt, _f in COMPOSITE_INDEXES):
		add_indexes_of(doctype)


def drop_replaced_indexes() -> list[str]:
	"""Drop an index another one replaced, once the replacement exists. Returns what it dropped."""
	dropped = []
	for doctype, old, new in REPLACED_INDEXES:
		table = f"tab{doctype}"
		if not (frappe.db.table_exists(doctype) and frappe.db.has_index(table, new) and frappe.db.has_index(table, old)):
			continue
		if frappe.db.db_type == "mariadb":
			frappe.db.sql_ddl(f"alter table `{table}` drop index `{old}`")
		else:
			frappe.db.sql_ddl(f'drop index if exists "{old}"')
		dropped.append(old)
	return dropped


def sync_host_starts() -> None:
	"""Every host row of a booking carries the booking's start (the slot engine reads a host's bookings in a
	window through the (host, start) index). The booking document writes it on every save. This fills the rows
	that have none (written before the column existed) and corrects any that differ, in one statement that
	touches only those rows. Runs from the patch only."""
	if not frappe.db.table_exists("Scheduler Booking Host") or not frappe.db.has_column("Scheduler Booking Host", "booking_start_utc"):
		return
	H, B = frappe.qb.DocType("Scheduler Booking Host"), frappe.qb.DocType("Scheduler Booking")
	(
		frappe.qb.update(H)
		.join(B)
		.on(B.name == H.parent)
		.set(H.booking_start_utc, B.start_utc)
		.where(H.parenttype == "Scheduler Booking")
		.where(H.booking_start_utc.isnull() | (H.booking_start_utc != B.start_utc))
	).run()


def after_uninstall():
	"""I-05: uninstall-app removes the DocTypes; this removes what it leaves behind, so nothing points at a module
	that is gone: the two roles (and the rows that give them to users) and the three scheduled job types."""
	for name in frappe.get_all("Scheduled Job Type", filters={"method": ("like", "benchpress_scheduler.%")}, pluck="name"):
		frappe.delete_doc("Scheduled Job Type", name, ignore_permissions=True, force=True)
	frappe.db.delete("Has Role", {"role": ("in", ROLES)})
	for name in ROLES:
		if frappe.db.exists("Role", name):
			frappe.delete_doc("Role", name, ignore_permissions=True, force=True)
	frappe.db.commit()  # nosemgrep: the uninstall command does not commit after this hook
	frappe.clear_cache()
