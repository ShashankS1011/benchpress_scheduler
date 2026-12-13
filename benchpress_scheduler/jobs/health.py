"""What is broken, for the dashboard warnings and the admin health (R-05, R-06, R-14). Read only, no network.

* failed booking mail: mail jobs that ended Failed or Dead in the last 7 days, except "Email is not set up" (that has
  its own warning and is re-sent once mail is set up);
* mail waiting: mail handed to the Email Queue more than an hour ago and still not sent (a stopped scheduler, a slow
  or refusing mail server);
* calendars to reconnect: hosts whose Google or Zoho calendar connection is no longer accepted;
* the Frappe scheduler: off (switched off) or paused (``pause_scheduler`` or maintenance mode, as during an update)
  means no reminders, no expiry of requests, no Completed, no recovery of lost jobs;
* scheduled jobs not running: switched on and not paused, but the every-minute sweep is due and has not run for a
  while, so no background worker is taking scheduled jobs or their queue is backed up. Same effect as above;
* the address in links: mail is written by a background job, which has no browser request to take the address
  from. Without `host_name` in the site config Frappe falls back to `http://<site name>:<port>`, so every link in
  a confirmation (the booking, reschedule, cancel) would point there.
"""

from __future__ import annotations

from datetime import timedelta

import frappe
from frappe.utils import add_to_date

from benchpress_scheduler.engine.validation import utcnow

JOB = "Scheduler Job"
FAILED_WINDOW = timedelta(days=7)
WAITING_AFTER = timedelta(hours=1)
NOT_SET_UP = "no_outgoing_email:%"
SWEEP_METHOD = "benchpress_scheduler.jobs.tasks.sweep"


def scheduler_enabled() -> bool:
	from frappe.utils.scheduler import is_scheduler_disabled

	return not is_scheduler_disabled(verbose=False)


def scheduler_paused() -> bool:
	"""Switched on, but held: ``pause_scheduler`` or ``maintenance_mode`` in the site config (Frappe sets both during
	``bench migrate``). Frappe runs no scheduled job then, just as when it is switched off."""
	from frappe.utils.scheduler import is_scheduler_disabled, is_scheduler_inactive

	return is_scheduler_inactive(verbose=False) and not is_scheduler_disabled(verbose=False)


def jobs_stalled() -> bool:
	"""True when the scheduler is running but the every-minute sweep is due and has not run for 30 scheduler ticks:
	no background worker takes scheduled jobs, or their queue is backed up. It is Frappe's own "oldest unscheduled
	job" check (System Health Report, ``fetch_scheduler``) for this one job: a worker stamps
	``Scheduled Job Type.last_execution`` (system time) when it runs the job, not when the scheduler queues it."""
	from frappe.utils.scheduler import get_scheduler_tick

	if scheduler_state() != "running":
		return False
	threshold = add_to_date(None, seconds=-30 * get_scheduler_tick(), as_datetime=True)
	name = frappe.db.get_value(
		"Scheduled Job Type", {"method": SWEEP_METHOD, "stopped": 0, "last_execution": ("<", threshold)}, "name"
	)
	return bool(name) and frappe.get_doc("Scheduled Job Type", name).is_event_due()


def scheduler_state() -> str:
	"""``running``, ``paused`` or ``off``."""
	if not scheduler_enabled():
		return "off"
	return "paused" if scheduler_paused() else "running"


def failed_mail(host: str | None = None, now=None) -> int:
	"""Failed booking mail of the last 7 days; with ``host``, only mail of bookings that host is on."""
	now = now or utcnow()
	J = frappe.qb.DocType(JOB)
	from frappe.query_builder.functions import Count

	query = (
		frappe.qb.from_(J)
		.select(Count(J.name).distinct())
		.where(J.kind == "mail")
		.where(J.status.isin(["Failed", "Dead"]))
		.where(J.modified >= now - FAILED_WINDOW)
		.where(J.reason.not_like(NOT_SET_UP))
	)
	if host:
		BH = frappe.qb.DocType("Scheduler Booking Host")
		query = query.join(BH).on((BH.parent == J.booking) & (BH.parenttype == "Scheduler Booking")).where(BH.host == host)
	return int(query.run()[0][0] or 0)


def waiting_mail(now=None) -> int:
	now = now or utcnow()
	return frappe.db.count(JOB, {"kind": "mail", "status": "Sending", "modified": ("<", now - WAITING_AFTER)})


def link_address() -> dict:
	"""``{host_name_set, link_base_url}``: whether the site config names its public address, and the address a
	background job puts in front of every link (what guests get in their mail)."""
	from frappe.utils import get_url

	return {
		"host_name_set": bool(frappe.conf.get("host_name") or frappe.conf.get("hostname")),
		"link_base_url": get_url(allow_header_override=False).rstrip("/"),
	}


BROKEN = ("Needs reauth", "Error")


def calendars_to_reconnect(host: str | None = None) -> list[dict]:
	"""``[{host, display_name, provider}]`` of hosts whose calendar connection (the one their bookings use) is broken.
	With ``host``, that host only."""
	from benchpress_scheduler.integrations import state

	filters = {"provider": ("in", ["Google", "Zoho"]), "scope": "Host", "status": ("in", list(BROKEN))}
	users = {c.user: c.provider for c in frappe.get_all("Scheduler Connection", filters=filters, fields=["user", "provider"])}
	if not users:
		return []
	host_filters = {"user": ("in", list(users)), "is_active": 1}
	if host:
		host_filters["name"] = host
	out = []
	for h in frappe.get_all("Scheduler Host", filters=host_filters, fields=["name", "display_name"], order_by="display_name asc"):
		conn = state.host_calendar_connection(h.name)  # Google first, then Zoho: the one the jobs and busy time use
		if conn and conn.get("status") in BROKEN:
			out.append({"host": h.name, "display_name": h.display_name or "", "provider": conn["provider"]})
	return out
