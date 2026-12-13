"""Field rules shared by the doctype controllers (plan §2.4, §8.1-14, ARCH §4.2).

Every rule here runs in a controller's `validate`, so it holds for /api/resource, frappe.client
and our own API alike. Errors are frappe.ValidationError (HTTP 417) with a plain sentence.
"""

import re
from datetime import UTC, datetime
from functools import lru_cache
from urllib.parse import unquote, urlsplit
from zoneinfo import available_timezones

import frappe
from frappe import _
from frappe.utils import strip_html

SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,48}[a-z0-9]$")
COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
RESERVED_SLUGS = frozenset({"team", "r", "e", "embed", "api", "assets"})
_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_PHONE_RE = re.compile(r"^[+0-9 ().\-]{5,40}$")

ADMIN_ROLES = ("Scheduler Admin", "System Manager")


def plural(n: int, one: str, many: str) -> str:
	"""A count with its noun in the right form, translated: plural(1, "{0} booking", "{0} bookings") is
	"1 booking". Both forms are whole sentences for the translator; {0} is the count."""
	return _(one if n == 1 else many).format(n)


def bad(message: str):
	frappe.throw(message, frappe.ValidationError)


def get_last_message(logged: int) -> str:
	"""The text of the last message logged after the first `logged` entries, and forget those entries (one field, one
	message). Empty when none was logged: with frappe.flags.mute_messages, frappe.throw raises without logging."""
	log = getattr(frappe.local, "message_log", None)
	if not log or len(log) <= logged:
		return ""
	last = log[-1]
	del log[logged:]
	text = last.get("message", "") if isinstance(last, dict) else str(last)
	return frappe.utils.strip_html(str(text or ""))


class FieldErrors:
	"""One message per field, raised together as INVALID with `data.fields = {field: message}`, so a save through
	Frappe's REST marks every wrong field, not only the first."""

	def __init__(self):
		self.fields: dict[str, str] = {}

	def run(self, field: str, check, *args, **kwargs):
		"""`check(*args, **kwargs)`, or None with its message kept for `field` (or for the error's own `.field`)."""
		logged = len(getattr(frappe.local, "message_log", None) or [])
		try:
			return check(*args, **kwargs)
		except frappe.ValidationError as error:
			message = get_last_message(logged) or frappe.utils.strip_html(str(error))
			self.add(getattr(error, "field", None) or field, message)
			return None

	def add(self, field: str, message: str) -> None:
		self.fields.setdefault(field, message)

	def raise_if_any(self, error_class: type[frappe.ValidationError] = frappe.ValidationError, title: str | None = None) -> None:
		if not self.fields:
			return
		from benchpress_scheduler.api._common import sched_error

		field, message = next(iter(self.fields.items()))
		error = error_class(message)
		error.field, error.fields = field, dict(self.fields)
		sched_error("INVALID", message, {"fields": dict(self.fields)}, error=error, title=title)


def utcnow() -> datetime:
	"""Naive UTC, the way the database stores it (plan §2)."""
	return datetime.now(UTC).replace(tzinfo=None)


def is_privileged(user: str | None = None) -> bool:
	"""Administrator, System Manager or Scheduler Admin."""
	user = user or frappe.session.user
	if user == "Administrator":
		return True
	return bool(set(frappe.get_roles(user)) & set(ADMIN_ROLES))


def strip_markup(value) -> str:
	"""Tags removed, then every remaining `<` and `>` (an unclosed tag such as `<img src=x onerror=...` has no `>`
	for the tag pattern to match). Stored text then carries no markup at all, whatever a later view does (SEC-06)."""
	return strip_html(str(value or "")).replace("<", "").replace(">", "")


def get_json_field(value) -> frappe._dict:
	"""A JSON field (stored text or an already parsed dict) as a dict: {} when it is empty, not JSON or not an object."""
	try:
		data = frappe.parse_json(value or "{}")
	except ValueError:
		return frappe._dict()
	return data if isinstance(data, dict) else frappe._dict()


def plain(value, max_len: int, label: str, required: bool = False, multiline: bool = False) -> str:
	"""Plain text: tags, angle brackets and control characters removed, whitespace trimmed, length checked."""
	text = _CTRL_RE.sub("", strip_markup(value))
	text = text.replace("\r\n", "\n").replace("\r", "\n")
	if not multiline:
		text = " ".join(text.split())
	else:
		text = "\n".join(line.rstrip() for line in text.split("\n")).strip()
	if required and not text:
		bad(_("{0} is required.").format(_(label)))
	if len(text) > max_len:
		bad(_("{0} can have at most {1} characters.").format(_(label), max_len))
	return text


def int_in(value, low: int, high: int, label: str, default: int | None = None) -> int:
	if value in (None, ""):
		if default is None:
			bad(_("{0} is required.").format(_(label)))
		return default
	try:
		number = int(value)
	except (TypeError, ValueError):
		bad(_("{0} must be a whole number.").format(_(label)))
	if number < low or number > high:
		bad(_("{0} must be between {1} and {2}.").format(_(label), low, high))
	return number


@lru_cache(maxsize=1)
def _zones() -> frozenset:
	return frozenset(available_timezones())


def known_zone(value) -> bool:
	"""True for an IANA zone name this server knows. The list is read from disk once per process (P-06):
	`zoneinfo.available_timezones()` walks the time zone database on every call (about 3 ms)."""
	return isinstance(value, str) and value in _zones()


def check_timezone(value, label: str = "Time zone") -> str:
	value = (value or "").strip()
	if value not in _zones():
		bad(_("{0} must be a time zone name such as Europe/Berlin.").format(_(label)))
	from benchpress_scheduler.engine.tz import canonical

	return canonical(value)


def check_color(value, label: str = "Colour") -> str:
	value = (value or "").strip()
	if not COLOR_RE.match(value):
		bad(_("{0} must look like #1A2B3C.").format(_(label)))
	return value.upper()


def check_slug(value, label: str = "Slug", reserved: bool = False) -> str:
	value = (value or "").strip().lower()
	if not SLUG_RE.match(value):
		bad(_("{0} must be 3 to 50 characters: lower-case letters, digits and hyphens, not starting or ending with a hyphen.").format(_(label)))
	if reserved and value in RESERVED_SLUGS:
		bad(_("This {0} is reserved. Choose another.").format(_(label).lower()))
	return value


def check_https_url(value, label: str, max_len: int = 500, allow_path: bool = False, allow_empty: bool = True) -> str:
	"""https only; no credentials, no whitespace. With allow_path a site-relative path also passes."""
	value = (value or "").strip()
	if not value:
		if allow_empty:
			return ""
		bad(_("{0} is required.").format(_(label)))
	if len(value) > max_len:
		bad(_("{0} is too long.").format(_(label)))
	if allow_path and value.startswith("/") and not value.startswith("//") and not re.search(r"[\s\\]", value):
		return value
	if re.search(r"[\s\x00-\x1f]", value):
		bad(_("{0} must be a web address that starts with https://.").format(_(label)))
	try:
		parts = urlsplit(value)
		host = parts.hostname
	except ValueError:
		parts, host = None, None
	if not parts or parts.scheme != "https" or not host or parts.username or parts.password:
		bad(_("{0} must be a web address that starts with https://.").format(_(label)))
	return value


def safe_file_url(value, label: str) -> str:
	"""An Attach field value: an uploaded file path or an https address. Never javascript: or data:."""
	value = (value or "").strip()
	if not value:
		return ""
	if len(value) > 500 or re.search(r"[\s<>\"'\\]", value):
		bad(_("{0} is not a valid file.").format(_(label)))
	if value.startswith(("/files/", "/private/files/", "/assets/")) or value.startswith("https://"):
		return value
	bad(_("{0} is not a valid file.").format(_(label)))


def is_site_file(value: str, prefixes: tuple[str, ...]) -> bool:
	"""True for a path of this site under one of ``prefixes``. The path is URL-decoded (until it stops changing)
	before ``..`` is refused as a path segment, because the browser and the web server decode it too: ``/files/%2e%2e/x``
	leaves the folder. ``/files/a..b.png`` is a file name, not a step up."""
	value = str(value or "")
	for _ in range(3):
		decoded = unquote(value)
		if decoded == value:
			break
		value = decoded
	return value.startswith(prefixes) and ".." not in re.split(r"[/\\?#]", value)


HOST_PHOTO_PREFIXES = ("/files/", "/private/files/", "/assets/benchpress_scheduler/")
PUBLIC_PHOTO_PREFIXES = ("/files/", "/assets/benchpress_scheduler/demo/")


def site_photo(value) -> str:
	"""The photo or logo a guest may be given: a public file of this site, else "". A private file would 403 for a
	guest anyway."""
	value = str(value or "")
	return value if is_site_file(value, PUBLIC_PHOTO_PREFIXES) else ""


def check_location(location_type: str, value: str) -> str:
	"""Normalise `location_value` for a location type."""
	value = (value or "").strip()
	if location_type == "Custom link":
		return check_https_url(value, "Meeting link", allow_empty=False)
	if location_type == "Phone":
		if not _PHONE_RE.match(value):
			bad(_("Enter a phone number, for example +1 555 0100."))
		return value
	if location_type == "In person":
		return plain(value, 500, "Address", required=True)
	return ""


def parse_time(value, label: str):
	"""Return datetime.time for a Frappe Time value (str, timedelta or time)."""
	from frappe.utils import get_time

	try:
		return get_time(value)
	except Exception:
		bad(_("{0} is not a valid time.").format(_(label)))
