"""Owner, 12 Dec 2026: turn off Frappe's OAuth dynamic client registration (OAuth Settings
`enable_dynamic_client_registration`, on by default), which lets anyone create an OAuth Client while signed out.

Runs once: as a patch on an existing site, and from after_install (hooks.py) on a new one, where Frappe marks every
patch done without running it. A site where an app already registered itself (an OAuth Client owned by Guest, as
frappe.integrations.oauth2.register_client saves it) relies on the switch, so it stays on there; staff turn it off in
Settings › Sign-in for other apps. Turning it on again later is never undone, because this never runs a second time.
"""

import frappe

OAUTH_SETTINGS = "OAuth Settings"
FIELD = "enable_dynamic_client_registration"


def execute():
	if not frappe.db.table_exists("OAuth Client") or not frappe.get_meta(OAUTH_SETTINGS).has_field(FIELD):
		return
	if not frappe.utils.cint(frappe.db.get_single_value(OAUTH_SETTINGS, FIELD)):
		return
	if frappe.db.exists("OAuth Client", {"owner": "Guest"}):
		return
	frappe.db.set_single_value(OAUTH_SETTINGS, FIELD, 0)
