"""Host and admin shell at /scheduler (plan 40 §3.1). The SPA is served from www/scheduler.html.

Signed out: 302 to /login?redirect-to=<path under /scheduler>. Signed in without a Scheduler role: 403.
The boot object carries no secret, token or refresh value; csrf_token is the session's own token."""

import re
from urllib.parse import quote

import frappe

from benchpress_scheduler.api._common import ADMIN_ROLES, SCHEDULER_ROLES
from benchpress_scheduler.branding import get_public_branding
from benchpress_scheduler.security.headers import page_nonce

no_cache = 1

_BOOT_ROLES = set(SCHEDULER_ROLES) | {"System Manager"}


def _safe_url(value) -> str:
	value = (value or "").strip()
	if value.startswith("/") and not value.startswith("//") or value.startswith("https://"):
		return value
	return ""


def _single(doctype: str):
	"""The cached single (cleared on save), or {} while the doctype is not installed yet."""
	try:
		return frappe.get_cached_doc(doctype)
	except Exception:
		frappe.clear_last_message()
	return {}


_LANG = re.compile(r"^[A-Za-z]{2,3}(?:-[A-Za-z0-9]{2,8})*$")


def site_lang() -> str:
	"""The site language (System Settings `language`, for example 'en' or 'ar') for `<html lang>` and the boot data
	of both shells (plan 40 §3.6). Anything that is not a plain language tag reads as 'en'."""
	value = str(frappe.get_system_settings("language") or "").strip()
	return value if _LANG.match(value) else "en"


def _host_profile(user: str):
	try:
		row = frappe.db.get_value(
			"Scheduler Host", {"user": user}, ["name", "slug", "display_name", "timezone", "time_format"], as_dict=True
		)
		return dict(row) if row else None
	except Exception:
		frappe.clear_last_message()
		return None


def _login_redirect():
	path = frappe.request.path or "/scheduler"
	if not (path == "/scheduler" or path.startswith("/scheduler/")):
		path = "/scheduler"
	frappe.local.flags.redirect_location = "/login?redirect-to=" + quote(path, safe="/")
	raise frappe.Redirect(302)


def demo_allowed(user: str, user_roles: set) -> bool:
	"""The Reset demo data panel: Benchpress staff only (System Manager or Administrator) on a demo site.
	A Scheduler Admin is the client's admin and never sees it. The reset API keeps its own role check."""
	if not (frappe.conf.get("scheduler_demo_mode") and frappe.conf.get("scheduler_allow_demo")):
		return False  # the reset refuses without both (demo/load.py _guard), so the panel is not offered
	return user == "Administrator" or "System Manager" in user_roles


def _show_powered_by(settings) -> bool:
	"""The Scheduler Settings credit switch, on by default (as www/book.py and auth_pages.py read it)."""
	value = settings.get("show_powered_by")
	return bool(int(1 if value in (None, "") else value))


def _page_tokens() -> dict:
	"""The light token values in hex for the not-allowed page, from the mail token dict (one place, notify/tokens.py)."""
	from benchpress_scheduler.notify.tokens import mail_tokens

	return mail_tokens()


def get_context(context):
	user = frappe.session.user
	if user == "Guest":
		_login_redirect()

	lang = site_lang()
	context.lang = lang
	user_roles = set(frappe.get_roles(user))
	if not user_roles & set(SCHEDULER_ROLES + ("System Manager",)):
		context.tok = _page_tokens()
		context.template = "templates/scheduler_not_allowed.html"
		context.http_status_code = 403
		context.no_cache = 1
		return context

	settings = _single("Scheduler Settings")
	site_name = frappe.local.site
	is_admin = bool(user_roles & set(ADMIN_ROLES))
	demo = bool(frappe.conf.get("scheduler_demo_mode"))

	sched_boot = {
		"kind": "host",
		"user": user,
		"full_name": frappe.utils.get_fullname(user),
		"roles": sorted(user_roles & _BOOT_ROLES),
		"is_admin": is_admin,
		"host": _host_profile(user),
		"image": _safe_url(frappe.db.get_value("User", user, "user_image")),
		"branding": get_public_branding(),
		"settings": {
			"week_start": settings.get("week_start") or "Monday",
			"time_format": settings.get("time_format") or "12 h",
			"default_timezone": settings.get("default_timezone") or "UTC",
		},
		"demo_mode": demo,
		"demo_allowed": demo_allowed(user, user_roles),
		"site_name": site_name,
		"show_powered_by": _show_powered_by(settings),
		"lang": lang,
	}
	context.boot = {"sched_boot": sched_boot, "csrf_token": frappe.sessions.get_csrf_token()}
	context.csp_nonce = page_nonce()
	context.no_cache = 1
	return context
