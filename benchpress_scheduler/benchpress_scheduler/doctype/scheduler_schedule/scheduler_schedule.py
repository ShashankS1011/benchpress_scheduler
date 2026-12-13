"""Weekly hours and date overrides in one time zone.

Checked here and nowhere else, so a save through REST names each wrong field (`data.fields`). A time is stored as
HH:MM:SS; the end of the day is written 24:00 and stored as 23:59:59."""

import re
from datetime import timedelta

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import getdate

from benchpress_scheduler.engine.validation import FieldErrors, check_timezone, parse_time, plain, plural

MAX_HOURS_ROWS = 70
MAX_OVERRIDE_ROWS = 200
MAX_OVERRIDE_DAYS = 366
END_OF_DAY = "23:59:59"
TIME_INPUT = re.compile(r"([01]?\d|2[0-3]):[0-5]\d(:[0-5]\d)?")


def event_types_on_default(host: str) -> list[str]:
	"""Active event types that book `host` on the host's default schedule (they name no schedule of their own)."""
	ET, EH = frappe.qb.DocType("Scheduler Event Type"), frappe.qb.DocType("Scheduler Event Host")
	own = (
		frappe.qb.from_(ET)
		.select(ET.name)
		.where(ET.host == host)
		.where(ET.is_active == 1)
		.where(ET.schedule.isnull() | (ET.schedule == ""))
		.run(pluck=True)
	)
	member = (
		frappe.qb.from_(ET)
		.join(EH)
		.on((EH.parent == ET.name) & (EH.parenttype == "Scheduler Event Type"))
		.select(ET.name)
		.where(EH.host == host)
		.where(ET.is_active == 1)
		.where(ET.schedule.isnull() | (ET.schedule == ""))
		.run(pluck=True)
	)
	return sorted(set(own) | set(member))


def get_stored_time(value, label: str):
	"""'HH:MM', 'HH:MM:SS' or '24:00' as the Time field stores it. A stored value (timedelta, time) passes as it is."""
	if not isinstance(value, str):
		return value
	text = value.strip()
	if text in ("24:00", "24:00:00"):
		return END_OF_DAY
	if not TIME_INPUT.fullmatch(text):
		frappe.throw(_("{0} is not a valid time. Use 09:00 or 17:30.").format(label))
	hours, minutes, *seconds = text.split(":")
	return f"{int(hours):02d}:{minutes}:{seconds[0] if seconds else '00'}"


class SchedulerSchedule(Document):
	def validate(self):
		self.collect_field_errors().raise_if_any(title=_("Check the schedule"))
		self.set_default()

	def on_update(self):
		if self.is_default:
			others = frappe.get_all(
				"Scheduler Schedule",
				filters={"host": self.host, "is_default": 1, "name": ("!=", self.name)},
				pluck="name",
			)
			if others:
				frappe.db.set_value("Scheduler Schedule", {"name": ("in", others)}, "is_default", 0, update_modified=False)
			frappe.db.set_value("Scheduler Host", self.host, "default_schedule", self.name, update_modified=False)

	def on_trash(self):
		"""Refuse while event types use it, then hand the default over before the link check of the host row (plan §2.3)."""
		self.check_not_in_use()
		self.check_not_last_in_use()
		if frappe.db.get_value("Scheduler Host", self.host, "default_schedule") != self.name:
			return
		replacement = frappe.db.get_value(
			"Scheduler Schedule",
			{"host": self.host, "name": ("!=", self.name)},
			"name",
			order_by="creation asc",
		)
		frappe.db.set_value("Scheduler Host", self.host, "default_schedule", replacement, update_modified=False)
		if replacement:
			frappe.db.set_value("Scheduler Schedule", replacement, "is_default", 1, update_modified=False)

	def get_field_errors(self) -> dict:
		"""Clean the values in place and return {fieldname: message} for every value that is wrong."""
		return dict(self.collect_field_errors().fields)

	def collect_field_errors(self) -> FieldErrors:
		errors = FieldErrors()
		errors.run("title", self.check_title)
		errors.run("timezone", self.check_timezone)
		errors.run("hours", self.check_hours)
		errors.run("overrides", self.check_overrides)
		return errors

	def check_title(self):
		self.title = plain(self.title, 140, "Title", required=True)

	def check_timezone(self):
		self.timezone = check_timezone(self.timezone, "Time zone")

	def check_not_in_use(self):
		count = frappe.db.count("Scheduler Event Type", {"schedule": self.name})
		if count:
			frappe.throw(
				plural(
					count,
					"This schedule is used by {0} event type. Choose another schedule for it first.",
					"This schedule is used by {0} event types. Choose another schedule for them first.",
				)
			)

	def check_not_last_in_use(self):
		"""R-08: the host's only schedule cannot go while an active event type books on it; every booking link of that
		type would show no times, with no warning anywhere."""
		if frappe.db.exists("Scheduler Schedule", {"host": self.host, "name": ("!=", self.name)}):
			return
		count = len(event_types_on_default(self.host))
		if count:
			frappe.throw(
				plural(
					count,
					"This is the only schedule, and {0} active event type uses it. Without it, nobody can book that event type. Add another schedule first, or turn the event type off.",
					"This is the only schedule, and {0} active event types use it. Without it, nobody can book those event types. Add another schedule first, or turn the event types off.",
				)
			)

	def check_hours(self):
		if len(self.hours or []) > MAX_HOURS_ROWS:
			frappe.throw(_("A schedule can have at most {0} weekly time ranges.").format(MAX_HOURS_ROWS))
		by_day: dict[str, list] = {}
		for row in self.hours or []:
			day = _(row.weekday or "Day")
			row.start_time = get_stored_time(row.start_time, _("{0}: start").format(day))
			row.end_time = get_stored_time(row.end_time, _("{0}: end").format(day))
			start = parse_time(row.start_time, "Start")
			end = parse_time(row.end_time, "End")
			if start >= end:
				frappe.throw(_("{0}: the end must be after the start (row {1}).").format(day, row.idx))
			by_day.setdefault(row.weekday, []).append((start, end, row.idx))
		for day, ranges in by_day.items():
			ranges.sort()
			for previous, following in zip(ranges, ranges[1:], strict=False):
				if following[0] < previous[1]:
					frappe.throw(_("{0}: the times in rows {1} and {2} overlap.").format(_(day), previous[2], following[2]))

	def check_overrides(self):
		rows = self.overrides or []
		if len(rows) > MAX_OVERRIDE_ROWS:
			frappe.throw(_("A schedule can have at most {0} date overrides.").format(MAX_OVERRIDE_ROWS))
		open_ranges = []
		for row in rows:
			if not row.date_from:
				frappe.throw(_("Row {0}: choose a date.").format(row.idx))
			first = getdate(row.date_from)
			last = getdate(row.date_to) if row.date_to else first
			if last < first:
				frappe.throw(_("Row {0}: the last date is before the first.").format(row.idx))
			if (last - first) > timedelta(days=MAX_OVERRIDE_DAYS):
				frappe.throw(_("Row {0}: an override can cover at most {1} days.").format(row.idx, MAX_OVERRIDE_DAYS))
			row.date_to = last
			if row.is_unavailable:
				row.start_time = None
				row.end_time = None
				continue
			row.start_time = get_stored_time(row.start_time, _("{0}: start").format(first))
			row.end_time = get_stored_time(row.end_time, _("{0}: end").format(first))
			start = parse_time(row.start_time, "Start")
			end = parse_time(row.end_time, "End")
			if start >= end:
				frappe.throw(_("{0}: the end must be after the start (row {1}).").format(first, row.idx))
			for other_first, other_last, other_start, other_end, other_idx in open_ranges:
				if first <= other_last and other_first <= last and start < other_end and other_start < end:
					frappe.throw(_("{0}: the times in rows {1} and {2} overlap.").format(first, other_idx, row.idx))
			open_ranges.append((first, last, start, end, row.idx))

	def set_default(self):
		"""Every host with a schedule has exactly one default."""
		others_default = frappe.db.exists(
			"Scheduler Schedule", {"host": self.host, "is_default": 1, "name": ("!=", self.name)}
		)
		if not self.is_default and not others_default:
			self.is_default = 1
