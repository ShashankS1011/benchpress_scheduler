"""Frappe's Log Settings clean-up now removes old Scheduler Jobs (hooks.py default_log_clearing_doctypes): its Scheduler
Job row takes the site's "Keep the activity log for" value. Safe to run more than once."""

from benchpress_scheduler.benchpress_scheduler.doctype.scheduler_job.scheduler_job import set_log_retention
from benchpress_scheduler.patches.activity_log_seven_days import get_stored_retention_days


def execute():
	set_log_retention(get_stored_retention_days())
