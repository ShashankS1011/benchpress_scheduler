"""One writer per booking and provider (R-04, R-13).

A provider job that creates something outside (a calendar event, a CRM record) must not run twice at the same time
for one booking: two workers would both see "no event yet" and both create one, and the first is orphaned.

``booking_lock(booking, scope)`` takes a Redis lock (``frappe.cache.lock``, the frappe/crm booking pattern) for the
booking and scope, then commits, so every read after it starts from a fresh snapshot that includes whatever the
previous holder wrote. The handler reads the stored provider id only after that, creates when it is empty, and stores
the id. On a normal exit the lock commits before it is released, so the next holder sees the id. On an error nothing
is committed (the runner rolls back) and the lock is released.

A lock outside the database is used, not a row lock: a row lock on the booking would make a guest's cancel or
reschedule wait for a slow provider call. It works the same on MariaDB and Postgres.

A Redis lock expires on its own. It must outlive the longest holder. RQ raises JobTimeoutException at
``outbox.JOB_TIMEOUT``, but that is an ordinary exception a handler may catch, and its signal only lands once a
blocking C call (a socket read) returns; RQ's hard kill comes ``JOB_TIMEOUT + 60`` seconds after the start. So the lock
holds ``JOB_TIMEOUT + 60 + 30`` seconds. A holder that still outlives it (a stuck call) cannot write: every
``engine.set_*`` that stores a provider id, and the final commit here, first check that the lock is still ours
(``check_lock_held``) and raise a retryable error if not.

Trade-off: a worker that is killed hard (SIGKILL, out of memory) drops no lock, so the next job of that booking and
scope waits up to ``HOLD_SECONDS``. Each retry in that window ends "busy" and uses one of the job's attempts (the
runner backs off 1, 5, 30 minutes, so at most two are spent).
"""

from __future__ import annotations

from contextlib import contextmanager

import frappe
from redis.exceptions import LockError

from benchpress_scheduler.integrations.base import ProviderError
from benchpress_scheduler.jobs.outbox import JOB_TIMEOUT

WAIT_SECONDS = 10
RQ_KILL_AFTER_TIMEOUT_SECONDS = 60
HOLD_SECONDS = JOB_TIMEOUT + RQ_KILL_AFTER_TIMEOUT_SECONDS + 30
RETRY_AFTER_SECONDS = 30


def lock_name(booking: str, scope: str) -> str:
	"""The Redis key; ``make_key`` puts the site's database name in front, so two sites on one Redis stay apart."""
	return frappe.cache.make_key(f"bps:{scope}|{booking}")


def check_lock_held() -> None:
	"""Raise a retryable ProviderError when a booking lock this job took has run out: another worker may hold it now,
	so this one must not store a provider id or commit."""
	for lock in getattr(frappe.local, "sched_booking_locks", None) or ():
		if not lock.owned():
			raise ProviderError(
				"lock_lost", True, "The booking lock ran out before the provider answered. Will try again.",
				retry_after=RETRY_AFTER_SECONDS,
			)


@contextmanager
def booking_lock(booking: str, scope: str, wait: float = WAIT_SECONDS):
	"""Hold the lock for ``booking`` and ``scope`` and start a fresh snapshot. Raises a retryable ProviderError when
	another worker keeps it longer than ``wait`` seconds."""
	lock = frappe.cache.lock(lock_name(booking, scope), timeout=HOLD_SECONDS, blocking_timeout=wait)
	if not lock.acquire():
		raise ProviderError("busy", True, "Another worker is updating this booking. Will try again.", retry_after=RETRY_AFTER_SECONDS)
	held = getattr(frappe.local, "sched_booking_locks", None)
	if held is None:
		held = frappe.local.sched_booking_locks = []
	held.append(lock)
	try:
		frappe.db.commit()  # nosemgrep: end the old snapshot, the reads below see the previous holder's writes
		yield
		check_lock_held()
		frappe.db.commit()  # nosemgrep: the stored id must be visible before the next holder reads it
	finally:
		held.remove(lock)
		try:
			lock.release()
		except LockError:
			pass  # it already expired; nothing is left to release
