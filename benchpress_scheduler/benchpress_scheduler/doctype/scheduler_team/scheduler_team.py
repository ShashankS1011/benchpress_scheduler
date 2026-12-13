"""A team of hosts. Checked here and nowhere else, so a save through REST names each wrong field (`data.fields`).

Only an admin changes who is in a team and who manages it (SEC-03): `members` is at permission level 1, which hosts
only read. A team manager edits the name, description and the team's event types; adding a host would publish that
host's calendar without consent. Frappe keeps the stored rows when a manager sends others, and refuses a write to a
member row itself (REST v2 on Scheduler Team Member) for want of write at that level."""

import frappe
from frappe import _
from frappe.model.document import Document

from benchpress_scheduler.engine.validation import FieldErrors, check_slug, plain, safe_file_url
from benchpress_scheduler.unique_fields import UniqueFieldErrors

MAX_MEMBERS = 200
NEEDS_HOSTS = ("Collective", "Round robin")


def get_locked_event_types(team: str, kinds: tuple | None = None) -> list:
	"""The team's event types with a locking read: an event type save that is adding a member's row has taken the team
	lock first, and a plain read here would not see its rows from this save's older snapshot."""
	event_type = frappe.qb.DocType("Scheduler Event Type")
	query = (
		frappe.qb.from_(event_type)
		.select(event_type.name, event_type.title, event_type.kind)
		.where((event_type.owner_kind == "Team") & (event_type.team == team))
	)
	if kinds:
		query = query.where(event_type.kind.isin(list(kinds)))
	return query.for_update().run(as_dict=True)


def get_locked_event_hosts(event_types: list) -> list:
	"""The host rows of those event types, with a locking read for the same reason as `get_locked_event_types`."""
	if not event_types:
		return []
	host = frappe.qb.DocType("Scheduler Event Host")
	return (
		frappe.qb.from_(host)
		.select(host.parent, host.host, host.role)
		.where((host.parenttype == "Scheduler Event Type") & host.parent.isin(event_types))
		.for_update()
		.run(as_dict=True)
	)


class SchedulerTeam(UniqueFieldErrors, Document):
	UNIQUE_FIELD_MESSAGES = {"slug": "This slug is already taken."}

	def validate(self):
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
		event_types = get_locked_event_types(self.name, NEEDS_HOSTS)
		hosts_by_event_type: dict[str, list] = {}
		for row in get_locked_event_hosts([event.name for event in event_types]):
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
		event_types = [event.name for event in get_locked_event_types(self.name)]
		if event_types:
			frappe.db.delete(
				"Scheduler Event Host",
				{"parent": ("in", event_types), "parenttype": "Scheduler Event Type", "host": ("in", list(removed))},
			)
		self.removed_hosts = set()
