"""The sign-in journey in the app's own look (docs/login-override/README.md): /login, /update-password and /welcome.

How the override works. Frappe resolves a www route by walking the installed apps from the LAST installed to the
first (frappe/website/page_renderers/template_page.py, `reversed(frappe.get_installed_apps())`), so this app's
www/login.html, www/update-password.html and their controllers win over frappe/www. The three .html files are the
auth shell that `yarn build` writes (scripts/build-frontend.sh: a copy of the guest shell, every script carrying the
per-request CSP nonce). Before the first build they do not exist and Frappe's own pages answer, so a fresh checkout
is never without a sign-in page.

Each controller keeps Frappe's own page logic and only adds to it:
  * www/login.py runs frappe.www.login.get_context (signed-in users are redirected with sanitize_redirect;
    disable_signup, disable_user_pass_login, social logins, LDAP, login with an email link) and passes what the page
    needs to the boot object;
  * www/update_password.py runs frappe.www.update_password.get_context;
  * www/welcome.py is new: the calm page for a signed-in person with no Scheduler role (a fresh sign-up).
The endpoints stay Frappe's own (/api/method/login, user.sign_up, user.reset_password, user.update_password,
frappe.www.login.send_login_link and the LDAP login method). Nothing is whitelisted for these pages.

The boot object (window.sched_boot, kind 'auth') holds the public branding subset, the site language and the
switches above. No secret, no token and no other person's data; csrf_token is added only for a signed-in session
(a Guest has none, and Frappe checks the header only when the session has a token).
"""

from __future__ import annotations

import re
from urllib.parse import urlparse

import frappe
from frappe.utils import cint

from benchpress_scheduler.api._common import SCHEDULER_ROLES
from benchpress_scheduler.branding import _url as branding_url
from benchpress_scheduler.branding import get_public_branding
from benchpress_scheduler.compat import get_request_host
from benchpress_scheduler.security.headers import page_nonce

WELCOME = "welcome"
_METHOD = re.compile(r"^[a-z_][a-z0-9_]*(\.[a-z_][a-z0-9_]*)+$")
_ACCESS_ROLES = frozenset((*SCHEDULER_ROLES, "System Manager"))
# Roles every account has; an account with nothing else has nothing to open yet.
_AUTOMATIC_ROLES = frozenset(("All", "Guest", "Desk User"))


def same_site_path(value) -> str:
	"""`value` as a path on this site (path, query and fragment), or '' when it is empty, points to another site or
	back to the sign-in page. Full URLs on this site's own host are reduced to their path."""
	value = str(value or "").strip()
	if not value or len(value) > 1000 or "\\" in value or any(ord(c) < 32 for c in value):
		return ""
	try:
		parsed = urlparse(value)
	except ValueError:
		return ""
	if parsed.scheme or parsed.netloc:
		request = getattr(frappe.local, "request", None)
		host = get_request_host(request) if request else ""
		if parsed.scheme not in ("http", "https") or not host or parsed.netloc != host:
			return ""
	path = parsed.path or "/"
	if not path.startswith("/") or path.startswith("//"):
		return ""
	if path.rstrip("/") in ("/login", "/update-password"):
		return ""
	out = path
	if parsed.query:
		out += "?" + parsed.query
	if parsed.fragment:
		out += "#" + parsed.fragment
	return out


def has_scheduler_access(user: str) -> bool:
	"""Who may open /scheduler (www/scheduler.py): Administrator, a Scheduler role or System Manager."""
	if not user or user == "Guest":
		return False
	return user == "Administrator" or bool(_ACCESS_ROLES.intersection(frappe.get_roles(user)))


def no_role_home_page(user: str, roles) -> str | None:
	"""The home page of a signed-in account that has no Scheduler role (desk_gate.home_page): /welcome when the
	account has nothing else to open (a fresh sign-up: no role but the automatic ones and the portal's default
	sign-up role), else None so Frappe's own choice stands (a portal user of another app keeps its home page)."""
	if not user or user == "Guest":
		return None
	try:
		default_role = frappe.db.get_single_value("Portal Settings", "default_role") or ""
	except Exception:
		frappe.clear_last_message()
		default_role = ""
	extra = set(roles or ()) - _AUTOMATIC_ROLES - {default_role}
	return None if extra else WELCOME


def _show_powered_by() -> bool:
	value = frappe.get_cached_doc("Scheduler Settings").get("show_powered_by")
	return bool(cint(1 if value in (None, "") else value))


def _is_safe_link(url: str) -> bool:
	return url.startswith("https://") or (url.startswith("/") and not url.startswith("//"))


def _provider_icons(names: list[str]) -> dict[str, str]:
	"""The image icon of each provider, in one query (Frappe's context carries icon HTML, never passed on)."""
	if not names:
		return {}
	rows = frappe.get_all("Social Login Key", filters={"name": ("in", names)}, fields=["name", "icon"])
	return {str(row.name): branding_url(row.icon) for row in rows}


def _providers(context) -> list[dict]:
	"""The social logins Frappe's context offers, as plain data: a name, the sign-in address and an image URL when
	the provider has one, sorted A to Z by the name on the button (Frappe hands them over by record name)."""
	logins = [p for p in context.get("provider_logins") or [] if _is_safe_link(str(p.get("auth_url") or ""))]
	icons = _provider_icons([str(p.get("name") or "") for p in logins])
	out = []
	for p in logins:
		name = str(p.get("name") or "")
		label = str(p.get("provider_name") or "")
		if not label or label == "Custom":
			label = name
		out.append({"name": name[:140], "label": label[:140], "url": str(p["auth_url"]), "icon": icons.get(name, "")})
	return sorted(out, key=lambda provider: provider["label"].casefold())


def _ldap_method(context) -> str:
	ldap = context.get("ldap_settings") or {}
	method = str(ldap.get("method") or "") if ldap.get("enabled") else ""
	return method if _METHOD.match(method) else ""


def login_settings(context) -> dict:
	"""What the sign-in page needs from Frappe's login context (frappe/www/login.py get_context)."""
	kinds = ["email"]
	if cint(frappe.get_system_settings("allow_login_using_user_name")):
		kinds.append("username")
	if cint(frappe.get_system_settings("allow_login_using_mobile_number")):
		kinds.append("mobile")
	return {
		"signup": not cint(context.get("disable_signup")),
		"password_login": not cint(context.get("disable_user_pass_login")),
		"providers": _providers(context),
		"ldap_method": _ldap_method(context),
		"email_link": bool(cint(context.get("login_with_email_link"))),
		"login_kinds": kinds,
		"redirect_to": same_site_path(frappe.local.request.args.get("redirect-to")),
	}


def apply(context, page: str, auth: dict) -> None:
	"""Put the auth shell's boot object, the language and the CSP nonce on `context`."""
	from benchpress_scheduler.www.scheduler import site_lang

	user = frappe.session.user
	lang = site_lang()
	boot = {
		"sched_boot": {
			"kind": "auth",
			"page": page,
			"user": user,
			"branding": get_public_branding(),
			"show_powered_by": _show_powered_by(),
			"lang": lang,
			"auth": auth,
		}
	}
	if user != "Guest":
		boot["csrf_token"] = frappe.sessions.get_csrf_token()
	else:
		session = getattr(frappe.local, "session", None)
		token = getattr(getattr(session, "data", None), "csrf_token", None) if session else None
		if token:  # as Frappe's own page does (base_template_page.add_csrf_token): only a token the session has
			boot["csrf_token"] = token
	context.boot = boot
	context.lang = lang
	context.csp_nonce = page_nonce()
	context.no_cache = 1


def redirect(location: str):
	frappe.local.flags.redirect_location = location
	raise frappe.Redirect(302)
