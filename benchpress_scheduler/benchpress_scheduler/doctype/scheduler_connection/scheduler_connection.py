import frappe
from frappe import _
from frappe.model.document import Document

from benchpress_scheduler.engine.validation import bad


def connection_key(provider: str, scope: str, user: str | None) -> str:
	"""One row per provider, scope and user (plan §2.3)."""
	return f"{provider}|{scope}|{(user or '').lower() if scope == 'Host' else '-'}"


class SchedulerConnection(Document):
	def validate(self):
		if self.scope == "Host" and not self.user:
			bad(_("A host connection needs a user."))
		if self.scope == "Workspace":
			self.user = None
		self.conn_key = connection_key(self.provider, self.scope, self.user)
		destinations = [c for c in self.calendars if c.is_destination]
		if len(destinations) > 1:
			bad(_("Choose only one calendar for new bookings."))
		seen = set()
		for c in self.calendars:
			if c.calendar_id in seen:
				bad(_("A calendar is listed twice."))
			seen.add(c.calendar_id)
		for field in ("status_reason", "last_error"):
			self.set(field, (self.get(field) or "")[:500])
