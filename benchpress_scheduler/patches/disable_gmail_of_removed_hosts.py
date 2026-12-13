"""Security audit run-1 (X-7df4cfd20a): the Gmail connection (Email Account and Token Cache) of a host who was disabled or
lost every Scheduler role before `integrations.gmail.remove_gmail_of_removed_user` existed is removed, the same way the
hook removes it, so the host can connect Gmail again later."""

import frappe

from benchpress_scheduler.integrations import gmail, google


def execute():
	app = frappe.db.get_value(gmail.CONNECTED_APP, {"provider_name": google.CONNECTED_APP_PROVIDER_NAME}, "name")
	if not app:
		return
	accounts = frappe.get_all(
		"Email Account",
		filters={"connected_app": app, "auth_method": "OAuth"},
		fields=["name", "connected_app", "connected_user", "auth_method"],
	)
	for account in accounts:
		if gmail.is_for_removed_host(account):
			gmail.disconnect(account.connected_user)
