"""An event type: what an invitee books.

Checked here and nowhere else, so a save through REST names each wrong field (`data.fields`). Who owns it
(`owner_kind`, `host`, `team`), `route_key` and `is_demo` are at permission level 1: a host sets the owner when they
create the event type, never after. `rr_last_host`, the Round Robin pointer, is at level 2 with no write: only the
engine moves it (frappe.db.set_value inside the booking lock)."""

import re

import frappe
from frappe import _
from frappe.model.document import Document

from benchpress_scheduler.engine.validation import (
	FieldErrors,
	check_color,
	check_location,
	check_slug,
	int_in,
	plain,
	plural,
	utcnow,
)
from benchpress_scheduler.unique_fields import UniqueFieldErrors

KINDS = ("One-on-one", "Group", "Collective", "Round robin")
ALWAYS_SELECTABLE = ("Jitsi", "Custom link", "Phone", "In person")
CHOICE_TYPES = ("dropdown", "radio", "checkboxes")
KEY_RE = re.compile(r"^[a-z][a-z0-9_]{0,39}$")
MAX_QUESTIONS = 20
MAX_OPTIONS = 50
MAX_REMINDERS = 5
MAX_HOSTS = 50  # owner, 12 Dec 2026: 50 hosts, the same as an assignment rule
OWNER_FIELDS = ("owner_kind", "host", "team")
FUTURE_STATUSES = ("Pending", "Confirmed")
# fieldname, lowest, highest, label, default
LIMITS = (
	("duration_minutes", 5, 720, "Duration", None),
	("max_per_day", 0, 1000, "Most bookings per day", 0),
	("max_per_week", 0, 5000, "Most bookings per week", 0),
	("seats", 1, 500, "Seats", 10),
	("per_email_active_cap", 1, 50, "Active bookings per email", 3),
)


class SchedulerEventType(UniqueFieldErrors, Document):
	UNIQUE_FIELD_MESSAGES = {"route_key": "This link is already used by another event type."}

	def before_insert(self):
		# the create permission hook has already checked the owner is the caller or a team they manage
		self.flags.ignore_permlevel_for_fields = OWNER_FIELDS

	def validate(self):
		self.collect_field_errors().raise_if_any(title=_("Check the event type"))

	def on_trash(self):
		"""Refuse while bookings point at it; an assignment rule no longer covers it (its row goes, the rule stays)."""
		if not self.flags.force_delete:
			self.check_no_upcoming_bookings()
			self.check_no_bookings()
		frappe.db.delete(
			"Scheduler Assignment Rule Event Type",
			{"parenttype": "Scheduler Assignment Rule", "event_type": self.name},
		)

	def get_field_errors(self) -> dict:
		"""Clean the values in place and return {fieldname: message} for every value that is wrong."""
		return dict(self.collect_field_errors().fields)

	def collect_field_errors(self) -> FieldErrors:
		errors = FieldErrors()
		errors.run("title", self.check_title)
		errors.run("description", self.check_description)
		owner_field = "team" if self.owner_kind == "Team" else "host"
		errors.run(owner_field, self.check_owner)
		errors.run("slug", self.check_slug)
		if not {owner_field, "slug"} & set(errors.fields):
			self.route_key = self.get_route_key()
		errors.run("color", self.check_color)
		errors.run("kind", self.check_kind)
		for fieldname, low, high, label, default in LIMITS:
			errors.run(fieldname, self.check_whole_number, fieldname, low, high, label, default)
		errors.run("buffer_before_min", self.check_buffer, "buffer_before_min", "Buffer before")
		errors.run("buffer_after_min", self.check_buffer, "buffer_after_min", "Buffer after")
		errors.run("min_notice_minutes", self.check_min_notice)
		errors.run("window_days", self.check_window)
		errors.run("schedule", self.check_schedule)
		errors.run("location_type", self.check_location_type)
		errors.run("location_value", self.check_location_value)
		self.fallback_location = self.fallback_location or "None"
		errors.run("hosts", self.check_hosts)
		self.assignment_method = self.assignment_method or "Round Robin"
		errors.run("questions", self.check_questions)
		errors.run("reminders", self.check_reminders)
		return errors

	def check_title(self):
		self.title = plain(self.title, 140, "Title", required=True)

	def check_description(self):
		self.description = plain(self.description, 4000, "Description", multiline=True)

	def check_owner(self):
		if self.owner_kind == "Host":
			if not self.host:
				frappe.throw(_("Choose the host this event type belongs to."))
			self.team = None
		elif self.owner_kind == "Team":
			if not self.team:
				frappe.throw(_("Choose the team this event type belongs to."))
			self.host = None

	def check_slug(self):
		slug = (self.slug or "").strip().lower()
		if not slug:
			slug = self.get_free_slug()
		self.slug = check_slug(slug, "Slug")
		if self.is_slug_taken(self.slug):
			frappe.throw(_("You already have an event type with this slug."))

	def get_free_slug(self) -> str:
		base = re.sub(r"[^a-z0-9]+", "-", (self.title or "").lower()).strip("-")[:40] or "event"
		if len(base) < 3:
			base = (base + "-event")[:40]
		slug, number = base, 2
		while self.is_slug_taken(slug):
			slug = f"{base[:44]}-{number}"
			number += 1
		return slug

	def is_slug_taken(self, slug: str) -> bool:
		owner = {"host": self.host} if self.owner_kind == "Host" else {"team": self.team}
		return bool(frappe.db.exists("Scheduler Event Type", {**owner, "slug": slug, "name": ("!=", self.name)}))

	def get_route_key(self) -> str:
		"""`h/<host-slug>/<slug>` or `t/<team-slug>/<slug>`; always computed here."""
		if self.owner_kind == "Host":
			return f"h/{frappe.db.get_value('Scheduler Host', self.host, 'slug')}/{self.slug}"
		return f"t/{frappe.db.get_value('Scheduler Team', self.team, 'slug')}/{self.slug}"

	def check_color(self):
		self.color = check_color(self.color or "#4361EE", "Colour")

	def check_kind(self):
		if self.owner_kind == "Team" and self.kind in ("One-on-one", "Group"):
			frappe.throw(_("A team event type must be Round robin or Collective. One-on-one and Group belong to a person."))

	def check_whole_number(self, fieldname, low, high, label, default):
		self.set(fieldname, int_in(self.get(fieldname), low, high, label, default=default))

	def check_buffer(self, fieldname: str, label: str):
		number = int_in(self.get(fieldname), 0, 120, label, default=0)
		if number % 5:
			frappe.throw(_("{0} must be a multiple of 5 minutes.").format(_(label)))
		self.set(fieldname, number)

	def check_min_notice(self):
		self.min_notice_minutes = int_in(
			self.min_notice_minutes, 0, 525600, "Minimum notice", default=get_workspace_defaults()[0]
		)

	def check_window(self):
		self.window_days = int_in(self.window_days, 1, 730, "Booking window", default=get_workspace_defaults()[1])

	def check_schedule(self):
		if not self.schedule:
			return
		if self.owner_kind != "Host":
			self.schedule = None
			return
		if frappe.db.get_value("Scheduler Schedule", self.schedule, "host") != self.host:
			frappe.throw(_("Choose one of your own schedules."))

	def check_location_type(self):
		if not self.location_type:
			frappe.throw(_("Choose a location."))
		changed = self.is_new() or self.has_value_changed("location_type")
		if changed and self.location_type not in ALWAYS_SELECTABLE:
			if self.location_type not in get_selectable_locations(self.get_acting_host()):
				frappe.throw(_("This location is not available. Connect the account first."))

	def check_location_value(self):
		self.location_value = check_location(self.location_type, self.location_value)

	def get_acting_host(self):
		if self.owner_kind == "Host":
			return self.host
		return frappe.db.get_value("Scheduler Host", {"user": frappe.session.user}, "name")

	def get_locked_team_members(self) -> set:
		"""The team's members, read after its row lock (the lock a team save takes first) and with a locking read, so a
		team save that is removing a member finishes before this one reads and a plain read of an older snapshot
		cannot list the removed host. The wait can end in a lock timeout or deadlock error: the save is then refused."""
		frappe.db.get_value("Scheduler Team", self.team, "name", for_update=True)
		member = frappe.qb.DocType("Scheduler Team Member")
		rows = (
			frappe.qb.from_(member)
			.select(member.host)
			.where((member.parent == self.team) & (member.parenttype == "Scheduler Team"))
			.for_update()
			.run()
		)
		return {host for (host,) in rows}

	def check_hosts(self):
		rows = self.hosts or []
		if len(rows) > MAX_HOSTS:
			frappe.throw(_("An event type can have at most {0} hosts.").format(MAX_HOSTS))
		if self.owner_kind != "Team":
			if rows:
				frappe.throw(_("Only team event types have a host list."))
			return
		members = self.get_locked_team_members()
		# priority and weight are no longer read or written (D-2); a host keeps its stored values for a rollback
		before = self.get_doc_before_save()
		kept = {row.host: row for row in (before.hosts if before else [])}
		seen = set()
		for row in rows:
			if row.host in seen:
				frappe.throw(_("Row {0}: this host is already listed.").format(row.idx))
			seen.add(row.host)
			if not row.role:
				frappe.throw(_("Row {0}: choose Fixed or Rotating.").format(row.idx))
			if row.host not in members:
				frappe.throw(_("Row {0}: this host is not in the team.").format(row.idx))
			if row.host in kept:
				row.priority, row.weight = kept[row.host].priority, kept[row.host].weight
			row.weight = int_in(row.weight, 1, 1000, "Weight", default=100)
			row.priority = row.priority or "Medium"
		if self.kind in ("Collective", "Round robin") and not rows:
			frappe.throw(_("Add at least one host."))
		if self.kind == "Round robin" and not any(row.role == "Rotating" for row in rows):
			frappe.throw(_("A round robin event type needs at least one rotating host."))

	def check_questions(self):
		rows = self.questions or []
		if len(rows) > MAX_QUESTIONS:
			frappe.throw(_("An event type can have at most {0} questions.").format(MAX_QUESTIONS))
		keys = set()
		for row in rows:
			row.key = (row.key or "").strip().lower()
			if not KEY_RE.match(row.key):
				frappe.throw(
					_("Row {0}: the key must start with a letter and use lower-case letters, digits and underscores.").format(row.idx)
				)
			if row.key in keys:
				frappe.throw(_("Row {0}: this key is used twice.").format(row.idx))
			keys.add(row.key)
			row.label = plain(row.label, 140, "Question", required=True)
			if not row.type:
				frappe.throw(_("Row {0}: choose a question type.").format(row.idx))
			row.options = get_options(row) if row.type in CHOICE_TYPES else ""

	def check_reminders(self):
		rows = self.reminders or []
		if len(rows) > MAX_REMINDERS:
			frappe.throw(_("An event type can have at most {0} reminders.").format(MAX_REMINDERS))
		seen = set()
		for row in rows:
			row.minutes_before = int_in(row.minutes_before, 5, 10080, "Minutes before")
			if not row.recipient:
				frappe.throw(_("Row {0}: choose who gets the reminder.").format(row.idx))
			pair = (row.minutes_before, row.recipient)
			if pair in seen:
				frappe.throw(_("Row {0}: this reminder is listed twice.").format(row.idx))
			seen.add(pair)

	def check_no_upcoming_bookings(self):
		count = frappe.db.count(
			"Scheduler Booking",
			{"event_type": self.name, "status": ("in", FUTURE_STATUSES), "end_utc": (">", utcnow())},
		)
		if count:
			frappe.throw(
				plural(
					count,
					"This event type has {0} upcoming booking. Cancel it first, or turn the event type off.",
					"This event type has {0} upcoming bookings. Cancel them first, or turn the event type off.",
				)
			)

	def check_no_bookings(self):
		if frappe.db.exists("Scheduler Booking", {"event_type": self.name}):
			frappe.throw(_("This event type has past bookings and cannot be deleted. Turn it off instead."), frappe.LinkExistsError)


def get_options(row) -> str:
	options = [plain(option, 100, "Option") for option in (row.options or "").split("\n")]
	options = [option for option in options if option]
	if not options:
		frappe.throw(_("Row {0}: add at least one option.").format(row.idx))
	if len(options) > MAX_OPTIONS:
		frappe.throw(_("Row {0}: at most {1} options.").format(row.idx, MAX_OPTIONS))
	if len(set(options)) != len(options):
		frappe.throw(_("Row {0}: options must be different.").format(row.idx))
	return "\n".join(options)


def get_workspace_defaults() -> tuple[int, int]:
	"""Workspace default minimum notice (minutes) and booking window (days) for event types that leave them empty (R-WS-02)."""
	settings = frappe.get_cached_doc("Scheduler Settings")

	def pick(key, low, high, fallback):
		try:
			number = int(settings.get(key))
		except (TypeError, ValueError):
			return fallback
		return number if low <= number <= high else fallback

	return pick("default_min_notice_minutes", 0, 525600, 60), pick("default_window_days", 1, 730, 30)


def get_selectable_locations(host) -> set[str]:
	"""Location types `host` may pick (integrations.state, plan §3.8)."""
	from benchpress_scheduler.integrations import state

	options = state.location_options(host)
	return {option.get("type") for option in options or [] if option.get("selectable")} | set(ALWAYS_SELECTABLE)


def refresh_route_keys(filters: dict):
	"""Recompute `route_key` after a host or team slug changed."""
	rows = frappe.get_all("Scheduler Event Type", filters=filters, fields=["name", "owner_kind", "host", "team", "slug"])
	host_slugs = dict(
		frappe.get_all("Scheduler Host", filters={"name": ("in", {row.host for row in rows if row.host} or {""})}, fields=["name", "slug"], as_list=True)
	)
	team_slugs = dict(
		frappe.get_all("Scheduler Team", filters={"name": ("in", {row.team for row in rows if row.team} or {""})}, fields=["name", "slug"], as_list=True)
	)
	for row in rows:
		prefix = f"h/{host_slugs.get(row.host)}" if row.owner_kind == "Host" else f"t/{team_slugs.get(row.team)}"
		frappe.db.set_value("Scheduler Event Type", row.name, "route_key", f"{prefix}/{row.slug}", update_modified=False)
