"""Public booking shell at /book and /book/<anything> (plan 40 §3.1). Guests allowed, never redirected.

The boot object holds the public branding subset and invitee-facing settings only: no host, event or person data.
csrf_token is added only when the session user is not Guest (a signed-in host opening /book has a saved token and
Frappe then demands the header)."""

import frappe

from benchpress_scheduler.branding import get_public_branding
from benchpress_scheduler.security.headers import page_nonce
from benchpress_scheduler.www.scheduler import _single, site_lang

no_cache = 1


def _flag(value, default=1) -> int:
	return int(default if value in (None, "") else value)


def get_context(context):
	settings = _single("Scheduler Settings")
	lang = site_lang()
	embed = 1 if (frappe.form_dict.get("embed") or "") in ("1", "true") else 0
	sched_boot = {
		"kind": "guest",
		"branding": get_public_branding(),
		"privacy_url": _privacy_url(settings.get("privacy_policy_url")),
		"consent_text": (settings.get("consent_text") or "")[:500],
		"show_powered_by": bool(_flag(settings.get("show_powered_by"))),
		"week_start": settings.get("week_start") or "Monday",
		"time_format": settings.get("time_format") or "12 h",
		"embed": bool(embed),
		"lang": lang,
	}
	boot = {"sched_boot": sched_boot}
	if frappe.session.user != "Guest":
		boot["csrf_token"] = frappe.sessions.get_csrf_token()
	context.boot = boot
	context.lang = lang
	context.csp_nonce = page_nonce()
	context.no_cache = 1
	return context


def _privacy_url(value) -> str:
	value = (value or "").strip()
	return value if value.startswith("https://") or (value.startswith("/") and not value.startswith("//")) else ""
