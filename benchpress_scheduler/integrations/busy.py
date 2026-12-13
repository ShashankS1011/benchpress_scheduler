"""External busy time for the slot engine and booking create step 2 (plan §2.6, §3.8).

``get_busy(hosts, start_utc, end_utc)`` returns ``{host: [(start, end), ...]}`` with naive UTC datetimes.
It never raises and returns ``{}`` when nothing is connected, so slots fall back to the host's own
bookings. It never talks to a provider inside a lock (callers do this before step 3).

* Results are cached 5 minutes per host and window; a failure is cached 1 minute so a provider that is
  down is not asked again on every slot request.
* The whole call has a 3 second budget. Providers are called one after another; a host that would
  start after the budget is spent is left out. ``frappe.local.flags.sched_deadline`` (a
  ``time.monotonic()`` value) tells an adapter how long it may take; adapters should use it to shorten
  their HTTP timeouts.
"""

from __future__ import annotations

import time
from datetime import datetime

import frappe
from frappe.utils import sha256_hash

from benchpress_scheduler.integrations import state
from benchpress_scheduler.integrations.base import ProviderError, log_error_redacted

BUDGET_SECONDS = 3.0
CACHE_SECONDS = 300
FAILURE_CACHE_SECONDS = 60
STALE_SECONDS = 3600  # the last good answer, used when the provider is slow or down
CACHE_PREFIX = "benchpress_scheduler:busy:"

# provider -> dotted path of its CalendarAdapter class, for frappe.get_attr
ADAPTERS = {
	"Google": "benchpress_scheduler.integrations.google.GoogleCalendar",
	"Zoho": "benchpress_scheduler.integrations.zoho_calendar.ZohoCalendar",
}


def remaining_seconds() -> float | None:
	"""Seconds left in the current ``get_busy`` budget; None outside one."""
	deadline = getattr(frappe.local.flags, "sched_deadline", None)
	return None if deadline is None else max(0.0, deadline - time.monotonic())


def _adapter(provider: str):
	target = ADAPTERS.get(provider)
	if not target:
		return None
	try:
		return frappe.get_attr(target)()
	except (ImportError, AttributeError):
		return None


def _key(host: str, provider: str, start: datetime, end: datetime) -> str:
	raw = f"{host}|{provider}|{start:%Y-%m-%d %H:%M:%S}|{end:%Y-%m-%d %H:%M:%S}"
	return CACHE_PREFIX + sha256_hash(raw)[:32]


def _from_cache(key: str):
	value = frappe.cache.get_value(key)
	if value is None:
		return None
	if value == "fail":
		return "fail"
	return [(datetime.fromisoformat(a), datetime.fromisoformat(b)) for a, b in value]


def _stale(key: str):
	value = frappe.cache.get_value(key + ":stale")
	return [(datetime.fromisoformat(a), datetime.fromisoformat(b)) for a, b in value] if value else None


def _conn_doc(name: str):
	return frappe.get_doc("Scheduler Connection", name)


def get_busy(hosts, start_utc: datetime, end_utc: datetime) -> dict:
	try:
		return _get_busy(list(hosts or []), start_utc, end_utc)
	except Exception:
		try:
			log_error_redacted("Scheduler: external busy lookup failed")
		except Exception:
			pass
		return {}
	finally:
		frappe.local.flags.sched_deadline = None


def _get_busy(hosts: list, start: datetime, end: datetime) -> dict:
	out: dict[str, list] = {}
	deadline = time.monotonic() + BUDGET_SECONDS
	frappe.local.flags.sched_deadline = deadline
	connections = state.host_calendar_connections(hosts)
	for host in hosts:
		conn = connections.get(host)
		if not conn:
			continue
		provider = conn["provider"]
		if conn.get("status") == "Needs reauth":
			# Nothing to ask. Decision (R-06, docs/OPERATIONS.md): slots stay open on the host's own bookings rather
			# than closing every booking link; the host is mailed once and the dashboards warn until they reconnect.
			continue
		key = _key(host, provider, start, end)
		cached = _from_cache(key)
		if cached == "fail":
			stale = _stale(key)
			if stale:
				out[host] = stale
			continue
		if cached is not None:
			if cached:
				out[host] = cached
			continue
		if time.monotonic() >= deadline:
			continue
		adapter = _adapter(provider)
		if adapter is None:
			continue
		try:
			doc = _conn_doc(conn["name"])
			if not any(c.check_conflicts for c in doc.calendars):
				frappe.cache.set_value(key, [], expires_in_sec=CACHE_SECONDS)
				continue
			blocks = [(a, b) for a, b in adapter.freebusy(doc, start, end)]
		except ProviderError as e:
			frappe.cache.set_value(key, "fail", expires_in_sec=FAILURE_CACHE_SECONDS)
			stale = _stale(key) if e.retryable else None  # a slow or down provider: the last answer beats none
			if stale:
				out[host] = stale
			continue
		except Exception:
			log_error_redacted("Scheduler: calendar free/busy failed")
			frappe.cache.set_value(key, "fail", expires_in_sec=FAILURE_CACHE_SECONDS)
			continue
		packed = [(a.isoformat(), b.isoformat()) for a, b in blocks]
		frappe.cache.set_value(key, packed, expires_in_sec=CACHE_SECONDS)
		frappe.cache.set_value(key + ":stale", packed, expires_in_sec=STALE_SECONDS)
		if blocks:
			out[host] = blocks
	return out
