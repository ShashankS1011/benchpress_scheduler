"""Plans the Scheduler Job rows of a booking event (plan §3.8).

``plan`` runs inside the caller's transaction and makes no HTTP call. It inserts one row per effect, and
registers an after-commit callback that enqueues them; a rollback discards both. A lost enqueue (worker
down, Redis flushed) is picked up by ``tasks.sweep``.

Effects per event:

======================  ======================================================================
created                 mail (invitee, each host), meeting (Google Meet only), calendar (each host),
                        webhook (each matching subscription)
rescheduled, cancelled  mail, calendar, webhook; cancelled also deletes a provider meeting
pending                 mail only (nothing leaves the building before the host accepts)
rescheduled (Pending)   mail only, for the same reason (R-02): the request moved, nothing outside knows of it
reminder                mail for ``recipient`` (Invitee, Host or Both)
======================  ======================================================================

Rows for things that are not connected are still written and end as Skipped with an honest reason: the
job list is the integration log (R-INT-04).
"""

from __future__ import annotations

from contextlib import contextmanager

import frappe

from benchpress_scheduler.engine.validation import utcnow
from benchpress_scheduler.integrations import state
from benchpress_scheduler.integrations.base import log_error_redacted

EVENTS = ("created", "rescheduled", "cancelled", "pending", "reminder")
WEBHOOK_EVENT = {"created": "booking.created", "rescheduled": "booking.rescheduled", "cancelled": "booking.cancelled"}
MEETING_PROVIDERS = {"Google Meet": "Google"}
QUEUE = "short"
JOB_TIMEOUT = 120


def _booking_doc(booking):
	return frappe.get_doc("Scheduler Booking", booking) if isinstance(booking, str) else booking


@contextmanager
def batch():
	"""While a task plans the jobs of many bookings in a row (the 5-minute expiry, P-03), look up each host's
	calendar connection and each event type's webhooks once, not once per booking. The memo lives only inside the
	`with` block, so nothing outlives the run."""
	outer = getattr(frappe.local, "sched_plan_memo", None)
	frappe.local.sched_plan_memo = {} if outer is None else outer
	try:
		yield
	finally:
		frappe.local.sched_plan_memo = outer


def _memo(key, make):
	memo = getattr(frappe.local, "sched_plan_memo", None)
	if memo is None:
		return make()
	if key not in memo:
		memo[key] = make()
	return memo[key]


def _matching_webhooks(event_type: str, wh_event: str) -> list[str]:
	return _memo(("webhooks", event_type, wh_event), lambda: _find_webhooks(event_type, wh_event))


def _find_webhooks(event_type: str, wh_event: str) -> list[str]:
	team = frappe.db.get_value("Scheduler Event Type", event_type, "team")
	rows = frappe.get_all(
		"Scheduler Webhook",
		filters=[["is_active", "=", 1], ["Scheduler Webhook Event", "event", "=", wh_event]],
		fields=["name", "scope", "team", "event_type"],
		order_by="name asc",
		distinct=True,
	)
	return [row.name for row in rows if webhook_in_scope(row, team, event_type)]


def webhook_in_scope(webhook, team: str | None, event_type: str) -> bool:
	if webhook.scope == "Team":
		return bool(team) and webhook.team == team
	if webhook.scope == "Event Type":
		return webhook.event_type == event_type
	return True


def _insert(key: str, kind: str, provider: str, event: str, booking, *, host=None, webhook=None, payload=None, handoff=None):
	"""Insert one job unless one with this key already exists. Returns its name or None when it already existed."""
	if frappe.db.exists("Scheduler Job", {"idempotency_key": key}):
		return None
	doc = frappe.get_doc(
		{
			"doctype": "Scheduler Job",
			"kind": kind,
			"provider": provider,
			"action": event,
			"status": "Queued",
			"booking": booking.name,
			"booking_uid": booking.get("booking_uid") or booking.name,
			"host": host,
			"webhook": webhook,
			"idempotency_key": key,
			"attempts": 0,
			"next_try_at_utc": utcnow(),
			"payload": payload or {},
		}
	)
	if handoff:
		doc.handoff = handoff
	doc.insert(ignore_permissions=True)
	return doc.name


def plan(booking, event: str, manage_token: str | None = None, *, recipient: str | None = None, suffix: str = "") -> list[str]:
	"""Insert the jobs for ``event`` on ``booking``; return the names of the new rows.

	``manage_token`` is the raw token for the invitee's mail; it is stored only in that job's Password
	field and removed when the job ends. ``recipient`` (Invitee, Host, Both) and ``suffix`` serve
	reminders; the suffix keeps each reminder's idempotency key unique.
	"""
	if event not in EVENTS:
		raise ValueError(f"unknown event {event!r}")
	if frappe.flags.get("in_demo_load"):
		return []  # the demo loader (T-38) queues no mail or webhook job
	bk = _booking_doc(booking)
	uid = bk.get("booking_uid") or bk.name
	base = f"{uid}:{int(bk.get('sequence') or 0)}:{event}"
	hosts = [h.host for h in (bk.get("hosts") or []) if h.host]
	organizer = next((h.host for h in bk.hosts if h.role in ("Organizer", "Assigned")), hosts[0] if hosts else None)
	created: list[str] = []

	def add(name):
		if name:
			created.append(name)

	# mail
	to_invitee = event != "reminder" or recipient in ("Invitee", "Both", None)
	to_hosts = event != "reminder" or recipient in ("Host", "Both")
	if to_invitee:
		add(_insert(f"{base}:mail:invitee{suffix}", "mail", "Email", event, bk, payload={"recipient": "invitee"}, handoff=manage_token))
	if to_hosts:
		for h in hosts:
			add(_insert(f"{base}:mail:host:{h}{suffix}", "mail", "Email", event, bk, host=h, payload={"recipient": "host"}))
	if event in ("pending", "reminder") or (event == "rescheduled" and bk.get("status") == "Pending"):
		return _after_commit(created)

	# meeting, calendar, webhook
	provider = MEETING_PROVIDERS.get(bk.get("location_type") or "")
	if provider and event in ("created", "cancelled") and not _shared_session_meeting(bk, event):
		add(_insert(f"{base}:meeting", "meeting", provider, event, bk, host=organizer))
	for h in hosts:
		conn = _memo(("calendar", h), lambda h=h: state.host_calendar_connection(h))
		add(_insert(f"{base}:calendar:{h}", "calendar", (conn or {}).get("provider") or "", event, bk, host=h))
	for wh in _matching_webhooks(bk.event_type, WEBHOOK_EVENT[event]):
		add(_insert(f"{base}:webhook:{wh}", "webhook", "Webhook", event, bk, webhook=wh, payload={"delivery_id": "evt_" + frappe.generate_hash(length=20)}))
	return _after_commit(created)


def plan_dropped_calendar_cancel(booking, dropped: list[tuple[str, str]]) -> list[str]:
	"""Calendar `cancelled` jobs for hosts that were replaced on a booking (round-robin reschedule)."""
	if frappe.flags.get("in_demo_load"):
		return []
	bk = _booking_doc(booking)
	uid = bk.get("booking_uid") or bk.name
	created = []
	for host, provider in dropped:
		name = _insert(f"{uid}:{int(bk.get('sequence') or 0)}:rescheduled:calendar-dropped:{host}", "calendar", provider, "cancelled", bk, host=host)
		if name:
			created.append(name)
	return _after_commit(created)


def _shared_session_meeting(bk, event: str) -> bool:
	"""Group sessions have ONE meeting: later seats do not create one, and a cancelled seat does not delete it
	while other seats remain."""
	if bk.get("kind") != "Group" or not bk.get("session_key"):
		return False
	from benchpress_scheduler.engine import booking as _booking

	others = _booking.session_siblings(bk.session_key, exclude=bk.name)
	if event == "cancelled":
		return bool(others)
	return any(o.join_url or o.conference_state in ("Pending", "Ready") for o in others)


def _after_commit(names: list[str]) -> list[str]:
	if names:
		frappe.db.after_commit.add(lambda names=tuple(names): enqueue_jobs(names))
	return names


def enqueue_jobs(names) -> None:
	"""Hand jobs to a background worker. Never raises: the sweeper covers anything that fails here."""
	for name in names:
		try:
			frappe.enqueue(
				"benchpress_scheduler.jobs.runner.run_job",
				queue=QUEUE,
				timeout=JOB_TIMEOUT,
				job_id=f"sched-job-{name}",
				deduplicate=True,
				name=name,
			)
		except Exception:
			log_error_redacted("Scheduler: could not enqueue a job")


def retry(name: str) -> dict:
	"""Put a Failed, Dead or Skipped job back in the queue (the admin's Retry button). The caller checked the role.

	A Failed mail job still holds its hand-off token, so the retry sends the link. Dead and Skipped ones no
	longer do."""
	row = frappe.db.get_value("Scheduler Job", name, ["status"], as_dict=True, for_update=True)
	if not row or row.status not in ("Failed", "Dead", "Skipped"):
		return {"name": name, "queued": False}
	frappe.db.set_value(
		"Scheduler Job", name, {"status": "Queued", "attempts": 0, "reason": "", "next_try_at_utc": utcnow()}
	)
	_after_commit([name])
	return {"name": name, "queued": True}


def status_for(booking_name: str, with_audience: bool = False) -> list[dict]:
	"""What happened to each effect of a booking: ``[{kind, provider, status, reason, at}]``.

	``with_audience`` adds ``audience`` to each row: ``"host"`` or ``"invitee"`` for a mail job (a host's mail
	carries the host, see ``plan``), ``""`` for every other kind. The booking sheet uses it to say who an email is
	for (T-50, 48-ceo-review M5).
	"""
	rows = frappe.get_all(
		"Scheduler Job",
		filters={"booking": booking_name},
		fields=["kind", "provider", "status", "reason", "modified", "host"],
		order_by="creation asc, name asc",
	)
	out = []
	for r in rows:
		row = {"kind": r.kind, "provider": r.provider or "", "status": r.status, "reason": r.reason or "", "at": r.modified}
		if with_audience:
			row["audience"] = ("host" if r.host else "invitee") if r.kind == "mail" else ""
		out.append(row)
	return out
