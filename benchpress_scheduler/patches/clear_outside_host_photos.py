"""Security audit run-1 (X-8952cadd66): a host photo must be a file of this site. Scheduler Host used to accept any
https address, which every viewer of a booking page and every staff screen then loaded from another site. The save now
refuses one; this clears the ones already stored so staff screens stop loading them too."""

import frappe

from benchpress_scheduler.engine.validation import HOST_PHOTO_PREFIXES, is_site_file


def execute():
	for host in frappe.get_all("Scheduler Host", filters={"photo": ("is", "set")}, fields=["name", "photo"]):
		if not is_site_file(host.photo, HOST_PHOTO_PREFIXES):
			print(f"Scheduler Host {host.name}: cleared photo {host.photo!r}")
			frappe.db.set_value("Scheduler Host", host.name, "photo", "", update_modified=False)
