"""Outbound webhooks (plan 3.7, ARCH 3.5): subscriptions, signed delivery, retries, pause, send test.

Delivery runs as a Scheduler Job of kind ``webhook`` (planned by ``jobs.outbox.plan``, run by
``jobs.runner``). The runner owns the retry schedule (1 min, 5 min, 30 min, 2 h, 6 h, 24 h) and the Dead
state; this module owns the payload, the signature, the SSRF guard and the pause rule.

Rules kept here:

* The signature covers the exact bytes that are sent (``body`` is built once and passed as ``data``).
* The payload holds no token and no manage URL (PM-21): ``booking_url`` opens the host app.
* Redirects are never followed. The guard (``ssrf.check_url``) runs at save and again at every send; an
  ``http`` URL passes only in developer mode and only when every address is loopback or private.
* The signing secret is ``secrets.token_urlsafe(32)``, stored only in the Password field ``secret``.
* "A failed event" is an event whose first delivery failed. Six failed events in a row (no success in
  between; a success on any attempt resets the count) pause the subscription with ``paused_reason``.
  The retries of an event already counted do not count again.
"""

from __future__ import annotations

import json
import secrets

import frappe
from frappe.utils import get_url

from benchpress_scheduler.engine import history
from benchpress_scheduler.engine.validation import get_json_field, utcnow
from benchpress_scheduler.integrations import signing, ssrf
from benchpress_scheduler.integrations.base import ProviderError, redact_text

EVENTS = ("booking.created", "booking.rescheduled", "booking.cancelled")
TEST_EVENT = "booking.test"
ACTION_EVENT = {"created": "booking.created", "rescheduled": "booking.rescheduled", "cancelled": "booking.cancelled", "test": TEST_EVENT}
PAUSE_AFTER = 6
TIMEOUT = (5, 10)
MAX_RESPONSE_BYTES = 64 * 1024  # only a 200 character excerpt is ever kept
EXCERPT_CHARS = 200
SCOPES = ("Workspace", "Team", "Event Type")
USER_AGENT = "Benchpress-Scheduler-Webhooks/1"


# --------------------------------------------------------------------------- URL guard


def check_target(url: str) -> ssrf.CheckedTarget:
	"""The SSRF guard plus the http rule. Raises ``ssrf.BlockedURL`` (a ProviderError) with a plain message."""
	target = ssrf.check_url(url)
	if target.scheme == "http":
		if not ssrf.local_allowed() or any(ssrf.ip_allowed(a, False) for a in target.addresses):
			raise ssrf.BlockedURL("Use an https address. http is accepted only for a local receiver on a test site.")
	return target


def new_secret() -> str:
	return secrets.token_urlsafe(32)


# --------------------------------------------------------------------------- payload


def _iso(value) -> str | None:
	if not value:
		return None
	return frappe.utils.get_datetime(value).strftime("%Y-%m-%dT%H:%M:%SZ")


def build_payload(booking, event: str, delivery_id: str, created_at) -> dict:
	"""Payload version 1 of plan 3.7 for a Scheduler Booking document."""
	et = frappe.db.get_value("Scheduler Event Type", booking.event_type, ["title", "slug", "kind"], as_dict=True) or {}
	names = [row.host for row in booking.get("hosts") or []]
	display_names = {}
	if names:
		display_names = dict(
			frappe.get_all("Scheduler Host", filters={"name": ("in", names)}, fields=["name", "display_name"], as_list=True)
		)
	hosts = [{"name": display_names.get(name) or ""} for name in names]
	previous = None
	if event == "booking.rescheduled":
		for row in reversed(history.get_entries(booking)):
			if row.action == "rescheduled":
				previous = _iso(row.from_start_utc)
				break
	uid = booking.get("booking_uid") or booking.name
	return {
		"version": 1,
		"id": delivery_id,
		"type": event,
		"created_at": _iso(created_at),
		"data": {
			"booking_uid": uid,
			"status": booking.status,
			"event_type": {"title": et.get("title") or "", "slug": et.get("slug") or "", "kind": et.get("kind") or ""},
			"hosts": hosts,
			"invitee": {
				"name": booking.invitee_name or "",
				"email": booking.invitee_email or "",
				"time_zone": booking.invitee_timezone or "",
			},
			"start_utc": _iso(booking.start_utc),
			"end_utc": _iso(booking.end_utc),
			"location": {"type": booking.get("location_type") or "", "text": booking.get("location_text") or ""},
			"video_link": booking.get("join_url") or "",
			"answers": get_json_field(booking.get("answers")),
			"previous_start_utc": previous,
			"booking_url": get_url(f"/scheduler/bookings/{uid}"),
		},
	}


def test_payload(delivery_id: str, created_at) -> dict:
	"""A clearly fake booking for Send test."""
	start = utcnow().replace(minute=0, second=0, microsecond=0)
	return {
		"version": 1,
		"id": delivery_id,
		"type": TEST_EVENT,
		"created_at": _iso(created_at),
		"data": {
			"booking_uid": "bk_" + "0" * 24,
			"status": "Confirmed",
			"event_type": {"title": "Test event (not a real booking)", "slug": "test-event", "kind": "One-on-one"},
			"hosts": [{"name": "Demo Host"}],
			"invitee": {"name": "Test Invitee", "email": "test.invitee@example.com", "time_zone": "UTC"},
			"start_utc": _iso(start),
			"end_utc": _iso(start),
			"location": {"type": "Jitsi", "text": ""},
			"video_link": "",
			"answers": {},
			"previous_start_utc": None,
			"booking_url": get_url("/scheduler"),
		},
	}


def encode(payload: dict) -> bytes:
	"""The one place the body bytes are made. Sign these bytes and send these bytes."""
	return json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


# --------------------------------------------------------------------------- delivery


def post(url: str, secret: str, body: bytes, event: str, delivery_id: str):
	"""POST ``body`` signed with ``secret``. Returns the requests.Response (any status).

	Raises ``ProviderError`` for a blocked address or a network failure."""
	headers = {
		"Content-Type": "application/json",
		"User-Agent": USER_AGENT,
		"Accept-Encoding": "identity",  # the cap then counts the bytes on the wire
		"Benchpress-Event": event,
		"Benchpress-Delivery": delivery_id,
		"Benchpress-Signature": signing.sign(secret, body),
	}
	check_target(url)  # at send, not only at save: DNS can change
	return ssrf.safe_request(
		"POST", url, data=body, headers=headers, timeout=TIMEOUT, max_retries=0, raise_for_status=False,
		max_response_bytes=MAX_RESPONSE_BYTES,
	)


class HmacWebhook:
	"""``WebhookSink`` of plan 3.6."""

	def deliver(self, webhook, event, payload) -> dict:
		body = encode(payload)
		response = post(webhook.url, webhook.get_password("secret", raise_exception=False) or "", body, event, payload["id"])
		return {"status_code": response.status_code, "excerpt": excerpt(response)}


def excerpt(response) -> str:
	try:
		text = response.text or ""
	except Exception:
		return ""
	return redact_text(text[: EXCERPT_CHARS * 2])[:EXCERPT_CHARS]


def _retry_after(response, backoff: float) -> float | None:
	"""A receiver may ask to wait longer than the schedule, never shorter."""
	from benchpress_scheduler.integrations.base import _parse_retry_after

	asked = _parse_retry_after(response.headers.get("Retry-After"))
	return max(asked, backoff) if asked else None


def _record(webhook_name: str, ok: bool, first_attempt: bool, reason: str = "") -> None:
	"""Update failure_count and pause the subscription. Commits (the runner rolls back on errors)."""
	row = frappe.db.get_value(
		"Scheduler Webhook", webhook_name, ["failure_count", "is_active"], as_dict=True, for_update=True
	)
	if not row:
		return
	count = row.failure_count or 0
	if ok:
		if count:
			frappe.db.set_value("Scheduler Webhook", webhook_name, "failure_count", 0, update_modified=False)
	elif first_attempt:
		count += 1
		values = {"failure_count": count}
		if count >= PAUSE_AFTER and row.is_active:
			values["is_active"] = 0
			values["paused_reason"] = (
				f"Paused after {PAUSE_AFTER} failed events in a row. Last error: {redact_text(reason)}"
			)[:500]
		frappe.db.set_value("Scheduler Webhook", webhook_name, values, update_modified=False)
	frappe.db.commit()  # nosemgrep


def run_job(job) -> dict | None:
	"""Runner handler for kind ``webhook`` (see jobs.runner)."""
	from benchpress_scheduler.jobs.runner import BACKOFF_SECONDS

	name = job.webhook
	if not name or not frappe.db.exists("Scheduler Webhook", name):
		return {"status": "Skipped", "reason": "The subscription no longer exists."}
	hook = frappe.get_doc("Scheduler Webhook", name)
	if not hook.is_active:
		return {"status": "Skipped", "reason": hook.paused_reason and "The subscription is paused." or "The subscription is off."}
	event = ACTION_EVENT.get(job.action)
	if not event:
		return {"status": "Skipped", "reason": "This change is not a webhook event."}
	if not job.booking or not frappe.db.exists("Scheduler Booking", job.booking):
		return {"status": "Skipped", "reason": "The booking no longer exists."}
	secret = hook.get_password("secret", raise_exception=False)
	if not secret:
		raise ProviderError("no_secret", False, "The subscription has no signing secret. Rotate it.")

	delivery_id = frappe.parse_json(job.payload or "{}").get("delivery_id") or "evt_" + frappe.generate_hash(length=20)
	booking = frappe.get_doc("Scheduler Booking", job.booking)
	body = encode(build_payload(booking, event, delivery_id, job.creation))
	first = (job.attempts or 1) <= 1
	backoff = BACKOFF_SECONDS[min(max(job.attempts or 1, 1), len(BACKOFF_SECONDS)) - 1]

	try:
		response = post(hook.url, secret, body, event, delivery_id)
	except ProviderError as e:
		_record(name, False, first, f"{e.code}: {e.message}")
		raise
	status = response.status_code
	if 200 <= status < 300:
		_record(name, True, first)
		return {"status": "Sent", "response_code": status, "response_excerpt": excerpt(response)}
	text = excerpt(response)
	if 300 <= status < 400:
		code, retryable = "redirect_not_followed", False
	elif status in (408, 425, 429) or status >= 500:
		code, retryable = ("rate_limited" if status == 429 else "server_error"), True
	else:
		code, retryable = "rejected", False
	reason = f"Receiver answered {status}. {text}".strip()
	_record(name, False, first, reason)
	raise ProviderError(code, retryable, reason, retry_after=_retry_after(response, backoff) if retryable else None)


# --------------------------------------------------------------------------- admin operations


def send_test(webhook_name: str) -> dict:
	"""Post a booking.test event now. Returns ``{status_code, excerpt}``; status_code is 0 when nothing was
	received (blocked address, network failure). Does not change failure_count or pause state."""
	hook = frappe.get_doc("Scheduler Webhook", webhook_name)
	delivery_id = "evt_" + frappe.generate_hash(length=20)
	now = utcnow()
	body = encode(test_payload(delivery_id, now))
	code, text, status, reason = 0, "", "Sent", ""
	try:
		response = post(hook.url, hook.get_password("secret", raise_exception=False) or "", body, TEST_EVENT, delivery_id)
		code, text = response.status_code, excerpt(response)
		if not 200 <= code < 300:
			status, reason = "Failed", f"Receiver answered {code}."
	except ProviderError as e:
		status, reason, text = "Failed", f"{e.code}: {e.message}", e.message
	_log_test(hook.name, delivery_id, status, reason, code, text, now)
	return {"status_code": code, "excerpt": text}


def _log_test(webhook_name, delivery_id, status, reason, code, text, now) -> None:
	"""One Scheduler Job row so a test shows up in the integration log. Never raises."""
	try:
		frappe.get_doc(
			{
				"doctype": "Scheduler Job",
				"kind": "webhook",
				"provider": "Webhook",
				"action": "test",
				"status": status,
				"webhook": webhook_name,
				"idempotency_key": f"test:{webhook_name}:{delivery_id}",
				"attempts": 1,
				"reason": redact_text(reason)[:500],
				"response_code": code,
				"response_excerpt": redact_text(text)[:500],
				"payload": {"delivery_id": delivery_id},
			}
		).insert(ignore_permissions=True)
	except Exception:
		from benchpress_scheduler.integrations.base import log_error_redacted

		log_error_redacted("Scheduler: could not log a webhook test")
