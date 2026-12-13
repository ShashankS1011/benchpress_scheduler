"""Scheduler Assignment Rule (assignment rules plan §3, ticket A-01).

A rule sends the bookings of some round robin event types to its own ordered list of hosts, by Round Robin
(take turns in order) or Load Balancing (fewest upcoming meetings). It may be limited to an answer of one
booking question and to some weekdays of the meeting. The method is copied from Frappe's Assignment Rule
(priority, assignment days, `last_user` pointer); the engine (engine/assign.py) applies it, never this file.

Errors. Validation collects one message per field, in the words of docs/assignment-rules/44-ux.md §2.2.
`field_errors()` cleans the values and returns `{key: message}` without raising; a key is a fieldname, or
`hosts.<i>` for one host row (`i` counts from 0, as the dialog's rows). `validate` raises `RuleError`
(a frappe.ValidationError, HTTP 417) carrying the same dict in `.fields` and the first key in `.field`; only
the first message goes to the message log. Note: on insert Frappe checks links before `validate`, so an
unknown event type or host is reported by `field_errors()` but by Frappe's LinkValidationError on insert:
the admin API calls `field_errors()` first.

`last_host` is the Round Robin pointer, at permission level 1 with no write: only the engine moves it
(frappe.db.set_value in the booking lock). A save keeps the stored value, whatever the client sent.

Switching a rule off always saves, even when the rule no longer passes its checks (for example its event type is no
longer round robin); switching it on, or any other change, needs a rule that passes them.

Delete works while bookings point at the rule (44-ux §4): `on_trash` copies the title into the bookings'
`assignment_rule_title` and clears their `assignment_rule`, so the booking sheet can still say
"Rule: {title} (deleted)" and Frappe's link check has nothing to refuse.
"""

import frappe
from frappe import _
from frappe.model.document import Document

from benchpress_scheduler.engine.validation import FieldErrors, plain
from benchpress_scheduler.unique_fields import UniqueFieldErrors

METHODS = ("Round Robin", "Load Balancing")
WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
CHOICE_TYPES = ("dropdown", "radio", "checkboxes")
MAX_EVENT_TYPES = 50
MAX_HOSTS = 50
MAX_ANSWERS = 50
PRIORITY_MIN, PRIORITY_MAX = 0, 999


class RuleError(frappe.ValidationError):
	"""A rule that cannot be saved. `.fields` = {key: message}; `.field` = the first key."""

	field: str = ""
	fields: dict | None = None


class _FieldError(frappe.ValidationError):
	"""Internal: one field's message, raised by `_fail` and never logged."""

	def __init__(self, field: str, message: str):
		super().__init__(message)
		self.field = field


class SchedulerAssignmentRule(UniqueFieldErrors, Document):
	UNIQUE_FIELD_MESSAGES = {"title": "Another rule has this name. Choose another."}

	def validate(self):
		self.field_errors()
		if self.is_switched_off():
			return
		self._errors.raise_if_any(RuleError, title=_("Check the rule"))

	def is_switched_off(self) -> bool:
		return bool(self.disabled) and not self.is_new() and self.has_value_changed("disabled")

	def on_trash(self):
		"""Bookings this rule assigned keep their host and remember the rule's title."""
		frappe.db.set_value(
			"Scheduler Booking",
			{"assignment_rule": self.name},
			{"assignment_rule_title": self.title, "assignment_rule": None},
			update_modified=False,
		)

	# -- checks -----------------------------------------------------------------------------------------
	def field_errors(self) -> dict:
		"""Clean the values in place and return {key: message} for every field that is wrong."""
		self._errors = FieldErrors()
		self._run("title", self._check_title)
		self._run("priority", self._check_priority)
		self.disabled = 1 if self.disabled else 0
		event_types = self._run("event_types", self._check_event_types) or []
		self._run("question_key", self._check_condition, event_types)
		self._run("days", self._check_days)
		self._run("hosts", self._check_hosts, event_types)
		return dict(self._errors.fields)

	def _run(self, field, check, *args):
		return self._errors.run(field, check, *args)  # a _FieldError names its own field

	def _fail(self, field: str, message: str):
		raise _FieldError(field, message)

	def _check_title(self):
		self.title = plain(self.title, 140, "Title")
		if not self.title:
			self._fail("title", _("Give the rule a name."))

	def _check_priority(self):
		value = self.priority
		if value in (None, ""):
			self.priority = 0
			return
		try:
			number = int(value)
			ok = number == float(value) and PRIORITY_MIN <= number <= PRIORITY_MAX
		except (TypeError, ValueError):
			ok = False
		if not ok:
			self._fail("priority", _("Enter a whole number from {0} to {1}.").format(PRIORITY_MIN, PRIORITY_MAX))
		self.priority = number

	def _check_event_types(self) -> list[str]:
		rows = self.event_types or []
		names = list(dict.fromkeys(r.event_type for r in rows if r.event_type))
		if not names:
			self._fail("event_types", _("Choose at least one event type."))
		if len(names) != len(rows):
			self._fail("event_types", _("Each event type can be chosen once."))
		if len(names) > MAX_EVENT_TYPES:
			self._fail("event_types", _("A rule can have at most {0} event types.").format(MAX_EVENT_TYPES))
		found = {
			r.name: r
			for r in frappe.get_all(
				"Scheduler Event Type", filters={"name": ("in", names)}, fields=["name", "title", "kind"]
			)
		}
		for name in names:
			ev = found.get(name)
			if not ev:
				self._fail("event_types", _("One of the chosen event types no longer exists. Remove it."))
			if ev.kind != "Round robin":
				self._fail("event_types", _("{0} is not a round robin event type any more. Remove it.").format(ev.title))
		return names

	def _check_condition(self, event_types: list[str]):
		key = (self.question_key or "").strip().lower()
		self.question_key = key or None
		values = _answer_lines(self.answer_values)
		self.answer_values = "\n".join(values) or None
		if not key:
			if values:
				self._fail("question_key", _("Choose the question these answers belong to."))
			return
		if not event_types:
			return  # the event type message already says what to fix
		questions = frappe.get_all(
			"Scheduler Event Question",
			filters={"parenttype": "Scheduler Event Type", "parent": ("in", event_types), "key": key},
			fields=["parent", "type"],
		)
		if {q.parent for q in questions} != set(event_types):
			self._fail("question_key", _("This question is not on every chosen event type."))
		if not values:
			if any(q.type in CHOICE_TYPES for q in questions):
				self._fail("answer_values", _("Choose at least one answer."))
			self._fail("answer_values", _("Enter at least one answer."))
		if len(values) > MAX_ANSWERS:
			self._fail("answer_values", _("A rule can have at most {0} answers.").format(MAX_ANSWERS))
		# A value that is not (or no longer) one of a choice question's options is kept: it never matches, and
		# the dialog shows it as "(no longer a choice)" so the admin can remove it (44-ux §2.2 row 4).

	def _check_days(self):
		days = [row.day for row in self.days or [] if row.day]
		repeated = sorted({d for d in days if days.count(d) > 1}, key=lambda day: WEEKDAYS.index(day) if day in WEEKDAYS else 7)
		if repeated:
			# Frappe's validate_assignment_days: "The following Assignment Days have been repeated"
			self._fail("days", _("These days are chosen twice: {0}.").format(", ".join(_(d) for d in repeated)))

	def _check_hosts(self, event_types: list[str]):
		rows = self.hosts or []
		if not rows:
			self._fail("hosts", _("Add at least one host."))
		if len(rows) > MAX_HOSTS:
			self._fail("hosts", _("A rule can have at most {0} hosts.").format(MAX_HOSTS))
		rotating = set()
		if event_types:
			rotating = set(
				frappe.get_all(
					"Scheduler Event Host",
					filters={"parenttype": "Scheduler Event Type", "parent": ("in", event_types), "role": "Rotating"},
					pluck="host",
				)
			)
		names = dict(
			frappe.get_all(
				"Scheduler Host",
				filters={"name": ("in", [r.host for r in rows if r.host] or ["~"])},
				fields=["name", "display_name"],
				as_list=True,
			)
		)
		seen = set()
		for i, row in enumerate(rows):
			key = f"hosts.{i}"
			if not row.host or row.host not in names:
				self._errors.add(key, _("This host no longer exists. Remove them."))
			elif row.host in seen:
				self._errors.add(key, _("{0} is already in the list.").format(names[row.host] or row.host))
			elif event_types and row.host not in rotating:
				self._errors.add(
					key,
					_("{0} is not a rotating host on the chosen event types. Remove them, or choose an event type they rotate on.").format(
						names[row.host] or row.host
					),
				)
			seen.add(row.host)


def _answer_lines(value) -> list[str]:
	"""One answer per line, trimmed, plain text, no empty lines, no repeats (case does not matter)."""
	out, seen = [], set()
	for line in str(value or "").replace("\r", "\n").split("\n"):
		text = plain(line, 140, "Answer")
		if text and text.lower() not in seen:
			seen.add(text.lower())
			out.append(text)
	return out

