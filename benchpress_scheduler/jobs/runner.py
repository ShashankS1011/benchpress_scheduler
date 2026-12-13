"""Runs one Scheduler Job (plan §3.8, rule §8.1-13).

Contract for handlers (mail, webhook, calendar, meeting): ``handler(job) -> dict | None`` where ``job``
is the Scheduler Job document. Return ``None`` or ``{"status": "Sent"|"Skipped"|"Sending", "reason": str,
"response_code": int, "response_excerpt": str}`` (``Sending``: the mail waits in the Email Queue, see
``notify/delivery.py``). Raise ``ProviderError(code, retryable, message)`` for a
failure: retryable ones go to Retrying (1 min, 5 min, 30 min, 2 h, 6 h, 24 h, then Dead), the others to
Failed. A handler needing HTTP calls ``runner.http(...)`` (or passes ``sleep=runner.bounded_sleep``) so a
job never sleeps more than 5 seconds in total. A handler writes back to a booking only through fdev's
``engine.booking`` functions.

The runner catches every exception of a job, so nothing reaches RQ's failure handler (which in developer
mode logs local variables). It logs only through ``log_error_redacted``.
"""

from __future__ import annotations

import time
from datetime import timedelta

import frappe

from benchpress_scheduler.engine.validation import utcnow
from benchpress_scheduler.integrations import state
from benchpress_scheduler.integrations.base import ProviderError, http_request, log_error_redacted, redact_text

SLEEP_BUDGET_SECONDS = 5.0
BACKOFF_SECONDS = (60, 300, 1800, 7200, 21600, 86400)
MAX_ATTEMPTS = len(BACKOFF_SECONDS) + 1
STALE_RUNNING = timedelta(minutes=15)
FINISHED = ("Sent", "Skipped", "Dead")
RUNNABLE = ("Queued", "Retrying")

# (kind, provider or None) -> dotted path of the handler, for frappe.get_attr
HANDLERS = {
	("mail", None): "benchpress_scheduler.notify.mail.run_job",
	("webhook", None): "benchpress_scheduler.integrations.webhooks.run_job",
	("calendar", "Google"): "benchpress_scheduler.integrations.google.run_calendar_job",
	("meeting", "Google"): "benchpress_scheduler.integrations.google.run_meeting_job",
}
_overrides: dict = {}


def register(kind: str, provider: str | None, fn) -> None:
	"""Replace a handler (tests). ``fn=None`` removes the override."""
	if fn is None:
		_overrides.pop((kind, provider), None)
	else:
		_overrides[(kind, provider)] = fn


# --------------------------------------------------------------------------- sleep budget


def _slept() -> float:
	return getattr(frappe.local.flags, "sched_job_slept", 0.0) or 0.0


def bounded_sleep(seconds: float) -> None:
	"""``time.sleep`` with a per-job budget of 5 s. If the wait does not fit, raise a retryable error that
	carries the wait as ``retry_after``, so the job is rescheduled instead of blocking a worker."""
	seconds = max(0.0, float(seconds))
	if _slept() + seconds > SLEEP_BUDGET_SECONDS:
		raise ProviderError("rate_limited", True, "The provider asked us to wait; will retry later.", retry_after=seconds)
	time.sleep(seconds)
	frappe.local.flags.sched_job_slept = _slept() + seconds


def http(method: str, url: str, **kwargs):
	"""``base.http_request`` with the job's sleep budget."""
	kwargs.setdefault("sleep", bounded_sleep)
	return http_request(method, url, **kwargs)


def handoff_token(job) -> str:
	"""The raw manage token of a mail job, or ''. Only the mail handler reads it."""
	return job.get_password("handoff", raise_exception=False) or ""


# --------------------------------------------------------------------------- dispatch


def _resolve(kind: str, provider: str | None):
	for key in ((kind, provider), (kind, None)):
		if key in _overrides:
			return _overrides[key]
	for key in ((kind, provider), (kind, None)):
		if key in HANDLERS:
			return frappe.get_attr(HANDLERS[key])
	return None


def _precheck(job) -> dict | None:
	"""Honest skips: nothing is connected, so there is nothing to do and nothing to retry."""
	if job.kind == "calendar" and not state.host_calendar_connection(job.host):
		return {"status": "Skipped", "reason": "The host has no calendar connected."}
	if job.kind == "meeting":
		conn = state.get_connection(job.provider, "Host", state.host_user(job.host)) if job.provider else None
		if not conn or not conn["has_refresh_token"]:
			return {"status": "Skipped", "reason": f"The host has no {job.provider or 'meeting'} account connected."}
	return None


def _execute(job) -> dict:
	skip = _precheck(job)
	if skip:
		return skip
	provider = job.provider or None
	if job.kind == "calendar" and not provider:
		provider = (state.host_calendar_connection(job.host) or {}).get("provider")
	handler = _resolve(job.kind, provider)
	if handler is None:
		raise ProviderError("not_available", False, "This integration is not available in this build.")
	result = handler(job)
	return result if isinstance(result, dict) else {}


def _next_try(attempts: int, retry_after) -> timedelta:
	if retry_after and retry_after > 0:
		seconds = retry_after
	else:
		seconds = BACKOFF_SECONDS[min(max(attempts, 1), len(BACKOFF_SECONDS)) - 1]
	return timedelta(seconds=min(seconds, BACKOFF_SECONDS[-1]))


def _drop_handoff(name: str) -> None:
	from frappe.utils.password import remove_encrypted_password

	remove_encrypted_password("Scheduler Job", name, "handoff")
	frappe.db.set_value("Scheduler Job", name, "handoff", None, update_modified=False)


def _finish(job, attempts: int, status: str, values: dict) -> None:
	update = {
		"status": status,
		"reason": redact_text(str(values.get("reason") or ""))[:500],
		"response_code": int(values.get("response_code") or 0),
		"response_excerpt": redact_text(str(values.get("response_excerpt") or ""))[:500],
		"next_try_at_utc": values.get("next_try_at_utc"),
	}
	if not job.provider and values.get("provider"):
		update["provider"] = values["provider"]
	frappe.db.set_value("Scheduler Job", job.name, update)
	if status in FINISHED:
		_drop_handoff(job.name)
	frappe.db.commit()


def run_job(name: str, force: bool = False) -> str:
	"""Run one job. Returns what happened: ran, ignored, not_due or missing. Never raises."""
	try:
		return _run(name, force)
	except Exception:
		try:
			frappe.db.rollback()
			log_error_redacted("Scheduler job runner failed")
			if frappe.db.get_value("Scheduler Job", name, "status") == "Running":
				frappe.db.set_value("Scheduler Job", name, {"status": "Failed", "reason": "Unexpected error. See the Error Log."})
				frappe.db.commit()
		except Exception:
			pass
		return "error"


def _run(name: str, force: bool) -> str:
	row = frappe.db.get_value(
		"Scheduler Job", name, ["status", "attempts", "next_try_at_utc"], as_dict=True, for_update=True
	)
	if not row:
		return "missing"
	if row.status not in RUNNABLE:
		frappe.db.commit()  # nothing changed; this only releases the row lock
		return "ignored"
	if row.status == "Retrying" and row.next_try_at_utc and row.next_try_at_utc > utcnow() and not force:
		frappe.db.commit()
		return "not_due"
	attempts = (row.attempts or 0) + 1
	frappe.db.set_value("Scheduler Job", name, {"status": "Running", "attempts": attempts})
	frappe.db.commit()  # visible to the sweeper and to a second worker before any provider call

	frappe.local.flags.sched_job_slept = 0.0
	job = frappe.get_doc("Scheduler Job", name)
	try:
		result = _execute(job)
		status = result.get("status") if result.get("status") in ("Sent", "Skipped", "Sending") else "Sent"
		_finish(job, attempts, status, {**result, "next_try_at_utc": None})
	except ProviderError as e:
		frappe.db.rollback()
		reason = f"{e.code}: {e.message}"
		if e.retryable and attempts < MAX_ATTEMPTS:
			_finish(job, attempts, "Retrying", {"reason": reason, "next_try_at_utc": utcnow() + _next_try(attempts, e.retry_after)})
		elif e.retryable:
			_finish(job, attempts, "Dead", {"reason": reason, "next_try_at_utc": None})
		else:
			_finish(job, attempts, "Failed", {"reason": reason, "next_try_at_utc": None})
	except Exception:
		frappe.db.rollback()
		log_error_redacted("Scheduler job failed")
		_finish(job, attempts, "Failed", {"reason": "Unexpected error. See the Error Log.", "next_try_at_utc": None})
	finally:
		frappe.local.flags.sched_job_slept = 0.0
	return "ran"
