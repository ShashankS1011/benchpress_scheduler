"""Adapter interfaces, the one HTTP client, redaction and redacted error logging (plan 3.6, rule 8.1-13).

Adapters take a ``Scheduler Connection`` row and raise only ``ProviderError``. They never let a
raw ``requests`` exception out, and every message in a ``ProviderError`` is already redacted.
"""

from __future__ import annotations

import re
import time
import traceback
from datetime import datetime
from email.utils import parsedate_to_datetime
from typing import Any, Protocol, runtime_checkable
from urllib.parse import urlsplit

import requests

REDACTED = "[redacted]"

CONNECT_TIMEOUT = 5
READ_TIMEOUT = 10
MAX_RETRIES = 3
MAX_WAIT_SECONDS = 30.0
EXCERPT_CHARS = 200


# --------------------------------------------------------------------------- errors


class ProviderError(Exception):
	"""The only exception an adapter raises. ``message`` is redacted on construction."""

	def __init__(self, code: str, retryable: bool = False, message: str = "", retry_after: float | None = None):
		self.code = str(code)
		self.retryable = bool(retryable)
		self.message = redact(str(message))
		self.retry_after = retry_after
		super().__init__(f"{self.code}: {self.message}")


# --------------------------------------------------------------------------- interfaces


@runtime_checkable
class CalendarAdapter(Protocol):
	def freebusy(self, conn, start, end) -> list: ...

	def create_event(self, conn, booking, meeting) -> str: ...

	def update_event(self, conn, external_id, booking) -> None: ...

	def cancel_event(self, conn, external_id) -> None: ...


@runtime_checkable
class MeetingAdapter(Protocol):
	def create_meeting(self, conn, booking) -> dict: ...

	def delete_meeting(self, conn, meeting_id) -> None: ...


@runtime_checkable
class WebhookSink(Protocol):
	def deliver(self, webhook, event, payload) -> dict: ...


# --------------------------------------------------------------------------- redaction

_EXACT_KEYS = {
	"authorization",
	"proxy_authorization",
	"access_token",
	"refresh_token",
	"id_token",
	"client_secret",
	"code",
	"state",
	"cookie",
	"set_cookie",
	"password",
	"passwd",
	"secret",
	"token",
	"api_key",
	"apikey",
}
_SUBSTRINGS = ("token", "secret", "password", "authorization", "cookie", "api_key", "apikey")

_NAME = r"[A-Za-z0-9_\-]*(?:token|secret|password|passwd|authorization|cookie|api[_-]?key)[A-Za-z0-9_\-]*"
_VALUE = r"""(?P<v>"[^"]*"|'[^']*'|[^\s&,;"'}\])]+)"""

# Authorization: Bearer xxx
_RE_AUTH = re.compile(
	r"""(?ix)(?P<k>\b(?:proxy-)?authorization["']?\s*[:=]\s*)["']?(?:(?:bearer|basic|token)\s+)?[^\s"',;&}]+"""
)
_RE_BEARER = re.compile(r"(?i)\b(bearer)\s+[A-Za-z0-9._~+/=\-]{6,}")
# access_token=abc, "refresh_token": "abc", client_secret: abc, manage_token_url=https://...
_RE_NAMED = re.compile(r"(?i)(?P<k>[\"']?\b" + _NAME + r"[\"']?)(?P<sep>\s*[=:]\s*)" + _VALUE)
# code and state are common words: only the query/form form (code=abc) or a quoted JSON key
_RE_CODE_STATE_EQ = re.compile(r"(?i)(?P<k>(?<![A-Za-z0-9_\-])(?:code|state))(?P<sep>=)" + _VALUE)
_RE_CODE_STATE_JSON = re.compile(r"(?i)(?P<k>[\"'](?:code|state)[\"'])(?P<sep>\s*:\s*)" + _VALUE)
_RE_USERINFO = re.compile(r"(?P<p>[A-Za-z][A-Za-z0-9+.\-]*://)[^/\s:@]+:[^/\s@]+@")
# well-known token shapes: JWT, Google access (ya29.) and refresh (1//) tokens
_RE_SHAPES = re.compile(
	r"\beyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{4,}"
	r"|\bya29\.[A-Za-z0-9_\-]{10,}"
	r"|(?<![A-Za-z0-9])1//[A-Za-z0-9_\-]{20,}"
)


def _is_sensitive_key(key: Any) -> bool:
	if not isinstance(key, str):
		return False
	k = key.strip().lower().replace("-", "_")
	return k in _EXACT_KEYS or any(s in k for s in _SUBSTRINGS)


def _value_sub(m: re.Match) -> str:
	v = m.group("v")
	quote = v[0] if v[:1] in "\"'" and len(v) >= 2 else ""
	return f"{m.group('k')}{m.group('sep')}{quote}{REDACTED}{quote}"


# a manage link (`/book/r#<token>`) and any bare 43-character URL-safe run (the shape of a manage token or webhook secret) in free
# text, e.g. an exception message that echoes one. Added by T-39 after a failed-mail probe found a raw token in the Error Log.
_RE_MANAGE_LINK = re.compile(r"(/book/r[#/?])[A-Za-z0-9_\-]{16,}")
_RE_TOKEN_43 = re.compile(r"(?<![A-Za-z0-9_\-])[A-Za-z0-9_\-]{43}(?![A-Za-z0-9_\-])")


def redact_text(text: str) -> str:
	text = _RE_AUTH.sub(lambda m: f"{m.group('k')}{REDACTED}", text)
	text = _RE_BEARER.sub(lambda m: f"{m.group(1)} {REDACTED}", text)
	text = _RE_NAMED.sub(_value_sub, text)
	text = _RE_CODE_STATE_JSON.sub(_value_sub, text)
	text = _RE_CODE_STATE_EQ.sub(_value_sub, text)
	text = _RE_USERINFO.sub(lambda m: f"{m.group('p')}{REDACTED}@", text)
	text = _RE_MANAGE_LINK.sub(lambda m: f"{m.group(1)}{REDACTED}", text)
	text = _RE_TOKEN_43.sub(REDACTED, text)
	return _RE_SHAPES.sub(REDACTED, text)


def redact(obj: Any) -> Any:
	"""Return a copy of ``obj`` with secrets removed.

	Dicts: the value of every sensitive key (Authorization, access_token, refresh_token,
	client_secret, code, state, anything with token/secret/password/cookie in the name) becomes
	``[redacted]``, at any depth. Strings: the same patterns inside free text, URLs and headers.
	Lists, tuples and sets are walked. Other values pass through unchanged.
	"""
	if isinstance(obj, str):
		return redact_text(obj)
	if isinstance(obj, bytes):
		return redact_text(obj.decode("utf-8", "replace"))
	if isinstance(obj, dict):
		return {k: (REDACTED if _is_sensitive_key(k) else redact(v)) for k, v in obj.items()}
	if isinstance(obj, (list, tuple, set, frozenset)):
		return type(obj)(redact(v) for v in obj) if not isinstance(obj, (set, frozenset)) else [redact(v) for v in obj]
	return obj


def log_error_redacted(title: str, exc: BaseException | None = None) -> None:
	"""Write an Error Log row with ``redact()`` of the traceback, without local variables.

	Call inside an ``except`` block (or pass ``exc``). Never call ``frappe.log_error()`` without a
	message: with developer mode on Frappe would add every local variable of every frame.
	"""
	import frappe

	if exc is not None:
		tb = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
	else:
		tb = traceback.format_exc()
	title, message = redact_text(str(title))[:140], redact_text(tb)
	# Frappe's log_error hands the exception being handled (sys.exc_info) to its Sentry hook when telemetry is on, and
	# Frappe 16.0 writes its whole traceback to frappe.log when that hook fails outside a request or job: the raw
	# exception may hold a token. Logged while a stand-in that carries only the redacted title is handled instead
	# (`from None`: neither Sentry nor a printed traceback follows it back to the raw one).
	try:
		raise RedactedError(title) from None
	except RedactedError:
		frappe.log_error(title=title, message=message)


class RedactedError(Exception):
	"""Stands in for an exception while log_error_redacted writes its redacted copy."""


# --------------------------------------------------------------------------- HTTP client


def _safe_url(url: str) -> str:
	"""scheme://host/path with the query and fragment dropped (they may hold tokens)."""
	try:
		p = urlsplit(url)
		port = f":{p.port}" if p.port else ""
		return redact_text(f"{p.scheme}://{p.hostname or ''}{port}{p.path}")
	except ValueError:
		return "<url>"


def _parse_retry_after(value: str | None) -> float | None:
	if not value:
		return None
	value = value.strip()
	try:
		return max(0.0, float(value))
	except ValueError:
		pass
	try:
		when = parsedate_to_datetime(value)
		return max(0.0, (when - datetime.now(when.tzinfo)).total_seconds())
	except (TypeError, ValueError):
		return None


def _excerpt(response: requests.Response) -> str:
	try:
		text = response.text or ""
	except Exception:
		return ""
	return redact_text(text[:EXCERPT_CHARS * 2])[:EXCERPT_CHARS]


def error_for_response(response: requests.Response, method: str = "", url: str = "") -> ProviderError:
	status = response.status_code
	if status == 429:
		code, retryable = "rate_limited", True
	elif status == 401:
		code, retryable = "auth_failed", False
	elif status == 403:
		code, retryable = "forbidden", False
	elif status == 404:
		code, retryable = "not_found", False
	elif status == 408 or status >= 500:
		code, retryable = "server_error", True
	else:
		code, retryable = "bad_request", False
	retry_after = _parse_retry_after(response.headers.get("Retry-After"))
	return ProviderError(
		code,
		retryable,
		f"{method} {_safe_url(url or response.url or '')} returned {status}: {_excerpt(response)}".strip(),
		retry_after=retry_after,
	)


def read_capped_body(response: requests.Response, limit: int, deadline_seconds: float) -> None:
	"""Keep at most ``limit`` bytes of the body, within one total deadline, and close the connection."""
	deadline = time.monotonic() + deadline_seconds
	body = bytearray()
	try:
		# read1 returns as soon as any bytes arrive; iter_content blocks until a full chunk, so a trickle never hit the deadline
		while chunk := response.raw.read1(8192):
			body.extend(chunk)
			if len(body) >= limit:
				break
			if time.monotonic() > deadline:
				raise requests.Timeout("response body deadline")
	finally:
		response.close()
	response._content = bytes(body[:limit])
	response._content_consumed = True


def http_request(
	method: str,
	url: str,
	*,
	session: requests.Session | None = None,
	headers: dict | None = None,
	params: dict | None = None,
	json: Any = None,
	data: Any = None,
	timeout: tuple[float, float] = (CONNECT_TIMEOUT, READ_TIMEOUT),
	max_retries: int = MAX_RETRIES,
	backoff_base: float = 1.0,
	max_wait: float = MAX_WAIT_SECONDS,
	raise_for_status: bool = True,
	allow_redirects: bool = False,
	max_response_bytes: int | None = None,
	sleep=time.sleep,
) -> requests.Response:
	"""The one HTTP call every adapter uses.

	* Timeouts: 5 s connect, 10 s read.
	* 429 (and 503 that sends Retry-After): wait ``Retry-After`` seconds if the header is there,
	  else ``backoff_base * 2**attempt``, never more than ``max_wait``; up to ``max_retries`` retries.
	* Redirects are not followed unless asked.
	* ``max_response_bytes`` reads at most that many bytes of the body, all within the read timeout as one deadline
	  (a slow trickle is a timeout), then closes the connection; the response keeps the truncated body. The deadline
	  covers the body only: slow headers stay bounded by the caller's job timeout.
	* Network errors and error statuses become ``ProviderError`` with a redacted message
	  (``raise_for_status=False`` returns the response for 4xx/5xx, so a caller can read a 207).
	"""
	method = method.upper()
	sess = session or requests.Session()
	own_session = session is None
	try:
		attempt = 0
		while True:
			try:
				response = sess.request(
					method,
					url,
					headers=headers,
					params=params,
					json=json,
					data=data,
					timeout=timeout,
					allow_redirects=allow_redirects,
					stream=max_response_bytes is not None,
				)
				if max_response_bytes is not None:
					read_capped_body(response, max_response_bytes, timeout[1])
			except requests.Timeout as e:
				raise ProviderError("timeout", True, f"{method} {_safe_url(url)} timed out: {type(e).__name__}") from None
			except requests.RequestException as e:
				raise ProviderError("network_error", True, f"{method} {_safe_url(url)} failed: {type(e).__name__}") from None

			status = response.status_code
			retry_after = _parse_retry_after(response.headers.get("Retry-After"))
			if status == 429 or (status == 503 and retry_after is not None):
				if attempt < max_retries:
					response.close()
					wait = retry_after if retry_after is not None else backoff_base * (2**attempt)
					sleep(min(wait, max_wait))
					attempt += 1
					continue
			if status >= 400 and raise_for_status:
				raise error_for_response(response, method, url)
			return response
	finally:
		if own_session:
			sess.close()
