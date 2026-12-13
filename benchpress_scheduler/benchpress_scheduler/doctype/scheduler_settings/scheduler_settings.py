"""Checked here and nowhere else, so every way of saving (REST, frappe.client, the app's API) names each wrong field."""

import re
from urllib.parse import urlsplit

import frappe
from frappe import _
from frappe.model.document import Document

from benchpress_scheduler.engine.validation import (
	FieldErrors,
	bad,
	check_https_url,
	check_timezone,
	int_in,
	plain,
)

ORIGIN_RE = re.compile(r"^https://[A-Za-z0-9.-]+(:\d{1,5})?$|^http://(localhost|[A-Za-z0-9-]+\.localhost)(:\d{1,5})?$")
SITE_KEY_RE = re.compile(r"^[A-Za-z0-9_-]{1,100}$")
SECRET_MAX = 200
TIME_FORMATS = {"12h": "12 h", "24h": "24 h", "12 h": "12 h", "24 h": "24 h"}
# fieldname, lowest, highest, label, default
WHOLE_NUMBERS = (
	("default_min_notice_minutes", 0, 525600, "Default minimum notice", 60),
	("default_window_days", 1, 730, "Default booking window", 30),
	("pending_expiry_hours", 1, 720, "Request expiry", 48),
)


class SettingsError(frappe.ValidationError):
	"""`.fields` = {fieldname: message}; `.field` = the first one."""

	field: str = ""
	fields: dict | None = None


class SchedulerSettings(Document):
	def validate(self):
		errors = self.collect_field_errors()
		errors.raise_if_any(SettingsError, title=_("Check the settings"))

	def get_field_errors(self) -> dict:
		"""Clean the values in place and return {fieldname: message} for every value that is wrong."""
		return dict(self.collect_field_errors().fields)

	def collect_field_errors(self) -> FieldErrors:
		errors = FieldErrors()
		errors.run("default_timezone", self.check_default_timezone)
		errors.run("week_start", self.check_week_start)
		errors.run("time_format", self.check_time_format)
		for fieldname, low, high, label, default in WHOLE_NUMBERS:
			errors.run(fieldname, self.check_whole_number, fieldname, low, high, label, default)
		errors.run("jitsi_base_url", self.check_jitsi_base_url)
		errors.run("privacy_policy_url", self.check_privacy_policy_url)
		errors.run("consent_text", self.check_consent_text)
		errors.run("embed_allowed_origins", self.check_embed_allowed_origins)
		self.show_powered_by = 1 if self.show_powered_by else 0
		errors.run("turnstile_site_key", self.check_turnstile_site_key)
		errors.run("turnstile_secret_key", self.check_turnstile_secret_key)
		self.check_turnstile_pair(errors)
		return errors

	def check_default_timezone(self):
		self.default_timezone = check_timezone(self.default_timezone or "UTC", "Default time zone")

	def check_week_start(self):
		if self.week_start not in ("Monday", "Sunday", "Saturday"):
			bad(_("Choose the first day of the week."))

	def check_time_format(self):
		value = TIME_FORMATS.get(str(self.time_format or "").strip())
		if not value:
			bad(_("Time format must be 12 h or 24 h."))
		self.time_format = value

	def check_whole_number(self, fieldname, low, high, label, default):
		self.set(fieldname, int_in(self.get(fieldname), low, high, label, default=default))

	def check_jitsi_base_url(self):
		url = check_https_url(self.jitsi_base_url or "https://meet.jit.si", "Jitsi server", max_len=200, allow_empty=False)
		parts = urlsplit(url)
		if parts.query or parts.fragment:
			bad(_("Jitsi server cannot have a query or fragment."))
		self.jitsi_base_url = url.rstrip("/")

	def check_privacy_policy_url(self):
		self.privacy_policy_url = check_https_url(self.privacy_policy_url, "Privacy policy URL", max_len=500, allow_path=True)

	def check_consent_text(self):
		self.consent_text = plain(self.consent_text, 1000, "Consent text", multiline=True)

	def check_embed_allowed_origins(self):
		lines = [line.strip().rstrip("/") for line in (self.embed_allowed_origins or "").splitlines() if line.strip()]
		if len(lines) > 20:
			bad(_("List at most 20 websites."))
		for line in lines:
			if not ORIGIN_RE.match(line):
				bad(_("{0} is not a website address. Use https://example.com without a path.").format(line[:80]))
		self.embed_allowed_origins = "\n".join(dict.fromkeys(lines))

	def check_turnstile_site_key(self):
		self.turnstile_site_key = (self.turnstile_site_key or "").strip()
		if self.turnstile_site_key and not SITE_KEY_RE.match(self.turnstile_site_key):
			bad(_("Enter the site key as Cloudflare shows it: letters, digits, - and _."))

	def check_turnstile_secret_key(self):
		secret = self.turnstile_secret_key or ""
		if secret and set(secret) != {"*"}:  # a stored secret reads as asterisks
			self.turnstile_secret_key = secret.strip()
			if len(self.turnstile_secret_key) > SECRET_MAX:
				bad(_("The secret key is too long."))

	def check_turnstile_pair(self, errors: FieldErrors):
		# asked only when a key changes, so a record stored with one key never blocks saving the other settings
		if not (self.has_value_changed("turnstile_site_key") or self.has_value_changed("turnstile_secret_key")):
			return
		if "turnstile_site_key" in errors.fields or "turnstile_secret_key" in errors.fields:
			return
		if self.turnstile_site_key and not self.turnstile_secret_key:
			errors.add("turnstile_secret_key", _("Enter the secret key too. The bot check needs both keys."))
		elif self.turnstile_secret_key and not self.turnstile_site_key:
			errors.add("turnstile_site_key", _("Enter the site key too. The bot check needs both keys."))
