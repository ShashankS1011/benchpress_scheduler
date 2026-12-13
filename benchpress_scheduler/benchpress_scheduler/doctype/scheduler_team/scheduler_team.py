"""A team of hosts. Checked here and nowhere else, so a save through REST names each wrong field (`data.fields`)."""

import frappe
from frappe import _
from frappe.model.document import Document

from benchpress_scheduler.engine.validation import FieldErrors, check_slug, is_privileged, plain, safe_file_url
from benchpress_scheduler.unique_fields import UniqueFieldErrors

MAX_MEMBERS = 200
NEEDS_HOSTS = ("Collective", "Round robin")


class SchedulerTeam(UniqueFieldErrors, Document):
	UNIQUE_FIELD_MESSAGES = {"slug": "This slug is already taken."}

	def validate(self):
		self.check_members_unchanged()
		self.removed_hosts = self.get_removed_hosts()
		self.collect_field_errors().raise_if_any(title=_("Check the team"))

	def on_update(self):
		self.remove_event_hosts()
		if not self.is_new() and self.has_value_changed("slug"):
			from benchpress_scheduler.benchpress_scheduler.doctype.scheduler_event_type.scheduler_event_type import (
				refresh_route_keys,
			)

			refresh_route_keys({"team": self.name})

	def get_field_errors(self) -> dict:
		"""Clean the values in place and return {fieldname: message} for every value that is wrong."""
		return dict(self.collect_field_errors().fields)

	def collect_field_errors(self) -> FieldErrors:
		errors = FieldErrors()
		errors.run("title", self.check_title)
		errors.run("slug", self.check_slug)
		errors.run("description", self.check_description)
		errors.run("logo", self.check_logo)
		errors.run("members", self.check_members)
		errors.run("members", self.check_removal_keeps_event_types_valid)
		return errors

	def check_title(self):
		self.title = plain(self.title, 140, "Title", required=True)

	def check_slug(self):
		self.slug = check_slug(self.slug, "Slug", reserved=True)

	def check_description(self):
		self.description = plain(self.description, 2000, "Description", multiline=True)

	def check_logo(self):
		self.logo = safe_file_url(self.logo, "Logo")

	def check_members(self):
		rows = self.members or []
		if len(rows) > MAX_MEMBERS:
			frappe.throw(_("A team can have at most {0} members.").format(MAX_MEMBERS))
		seen = set()
		for row in rows:
			if not row.host:
				frappe.throw(_("Row {0}: choose a host.").format(row.idx))
			if row.host in seen:
				frappe.throw(_("Row {0}: this host is already in the team.").format(row.idx))
			seen.add(row.host)

	def check_members_unchanged(self):
		"""Only an admin changes who is in a team and who manages it (SEC-03). A team manager edits the name,
		description and the team's event types; adding a host would publish that host's calendar without consent."""
		before = self.get_doc_before_save()
		if not before or is_privileged():
			return
		saved = [(row.host, int(row.is_manager or 0)) for row in before.members or []]
		current = [(row.host, int(row.is_manager or 0)) for row in self.members or []]
		if sorted(saved) != sorted(current):
			frappe.throw(_("Only an admin can change the members of a team."), frappe.PermissionError)

	def get_removed_hosts(self) -> set:
		before = self.get_doc_before_save()
		if not before:
			return set()
		return {row.host for row in before.members or []} - {row.host for row in self.members or []}

	def check_removal_keeps_event_types_valid(self):
		"""Dropping a member also drops their rows in the team's event types; refuse when that would leave
		a Collective or Round robin type with no host (or no rotating host) and name those types."""
		if not self.removed_hosts:
			return
		event_types = frappe.get_all(
			"Scheduler Event Type",
			filters={"owner_kind": "Team", "team": self.name, "kind": ("in", NEEDS_HOSTS)},
			fields=["name", "title", "kind"],
		)
		hosts_by_event_type: dict[str, list] = {}
		for row in frappe.get_all(
			"Scheduler Event Host",
			filters={"parenttype": "Scheduler Event Type", "parent": ("in", [event.name for event in event_types] or [""])},
			fields=["parent", "host", "role"],
		):
			hosts_by_event_type.setdefault(row.parent, []).append(row)
		broken = []
		for event in event_types:
			rows = hosts_by_event_type.get(event.name, [])
			kept = [row for row in rows if row.host not in self.removed_hosts]
			if len(kept) == len(rows):
				continue
			if not kept or (event.kind == "Round robin" and not any(row.role == "Rotating" for row in kept)):
				broken.append(event.title or event.name)
		if broken:
			frappe.throw(
				_("This host cannot be removed: it is the last {0} of: {1}. Change those event types first.").format(
					_("host"), ", ".join(broken)
				)
			)

	def remove_event_hosts(self):
		removed = getattr(self, "removed_hosts", None)
		if not removed:
			return
		event_types = frappe.get_all("Scheduler Event Type", filters={"owner_kind": "Team", "team": self.name}, pluck="name")
		if event_types:
			frappe.db.delete(
				"Scheduler Event Host",
				{"parent": ("in", event_types), "parenttype": "Scheduler Event Type", "host": ("in", list(removed))},
			)
		self.removed_hosts = set()
