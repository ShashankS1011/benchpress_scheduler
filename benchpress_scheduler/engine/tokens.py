"""Manage tokens (plan PM-07, §2.6): 32 random bytes, only the SHA-256 is stored.

The raw token is handed to the invitee once (browser answer plus the invitee's mail job) and never
stored. Lookups go through the unique `manage_token_hash` index and are confirmed with
`hmac.compare_digest`. A reschedule rotates the token; the previous hash stays valid for 10 minutes and
only for a retry with the same reschedule key (see engine.booking).

All datetimes are naive UTC.
"""

from __future__ import annotations

import hmac
import secrets
from datetime import datetime, timedelta

import frappe
from frappe.utils import sha256_hash

from benchpress_scheduler.engine.ratelimit import looks_like_token
from benchpress_scheduler.engine.validation import utcnow

DOCTYPE = "Scheduler Booking"
TOKEN_BYTES = 32
VALID_AFTER_END = timedelta(days=7)  # PM-07: the link expires 7 days after the meeting ends
RESCHEDULE_GRACE = timedelta(minutes=10)


def new_token() -> str:
	"""A fresh raw token: 43 URL-safe characters."""
	return secrets.token_urlsafe(TOKEN_BYTES)


def hash_token(raw_token: str) -> str:
	"""SHA-256 hex digest, the only form that is stored."""
	return sha256_hash(raw_token)


def matches(raw_token: str, stored_hash: str | None) -> bool:
	"""Constant-time comparison of a raw token with a stored hash."""
	if not stored_hash or not isinstance(raw_token, str):
		return False
	return hmac.compare_digest(hash_token(raw_token), str(stored_hash))


def matches_hash(a: str | None, b: str | None) -> bool:
	"""Constant-time comparison of two stored hashes."""
	return bool(a and b) and hmac.compare_digest(str(a), str(b))


def expiry_for(end_utc: datetime) -> datetime:
	return end_utc + VALID_AFTER_END


def find_current(raw_token: str, *, now: datetime | None = None, for_update: bool = False) -> str | None:
	"""Name of the booking whose current token is `raw_token`, else None (unknown or expired).

	A malformed token returns None without a database call."""
	if not looks_like_token(raw_token):
		return None
	digest = hash_token(raw_token)
	row = frappe.db.get_value(
		DOCTYPE, {"manage_token_hash": digest}, ["name", "manage_token_hash", "token_expires_utc"], as_dict=True, for_update=for_update
	)
	if not row or not hmac.compare_digest(digest, str(row.manage_token_hash or "")):
		return None
	if row.token_expires_utc and row.token_expires_utc < (now or utcnow()):
		return None
	return row.name


def find_previous(raw_token: str, reschedule_key: str, *, now: datetime | None = None, for_update: bool = False) -> str | None:
	"""Name of the booking that this raw token USED to open, if the grace window is still open and the
	request carries the same key that rotated it. Anything else is None (NOT_FOUND to the caller)."""
	if not looks_like_token(raw_token) or not reschedule_key:
		return None
	digest = hash_token(raw_token)
	row = frappe.db.get_value(
		DOCTYPE,
		{"prev_token_hash": digest},
		["name", "prev_token_hash", "prev_token_until_utc", "reschedule_key"],
		as_dict=True,
		for_update=for_update,
	)
	if not row or not hmac.compare_digest(digest, str(row.prev_token_hash or "")):
		return None
	if not row.prev_token_until_utc or row.prev_token_until_utc < (now or utcnow()):
		return None
	if not hmac.compare_digest(str(row.reschedule_key or ""), str(reschedule_key)):
		return None
	return row.name
