"""Every Frappe 16 release runs the app (pyproject.toml). Where a later 16 brought a built-in the app uses, this module
takes Frappe's own when the running release has it and gives an older one the same behaviour. Each name says the
release that brought it; nothing outside this module asks which Frappe it runs on.

- 16.28: `sendmail(redact_message_after_send=...)` and `EmailQueue.redact_message` (notify/redact.py),
  `user_invitation.resend_invitation`.
- 16.50: `print_language` settles a background job's own language before it switches; `sendmail` and
  `get_formatted_html` take `wrapper` (`whole_html`).
- 16.32: CSV cells that start a formula are escaped (`csvutils.escape_formula_injection`).
- 16.53: `frappe.utils.get_request_host`. 16.53 and 16.54: `rate_limit(endpoint=..., user_based=...)`.
- 16.55: `frappe.db.execution_timeout`.
- 16.60.1: `communication.email.make` (Settings > Email's test email) for System Users only.
- 16.61: `bulk_add_roles` and `bulk_remove_roles` on User (Settings > System).

- 16.11: `user_invitation.invite_by_email(**extra_invite_params)`.

The fallbacks follow Frappe's own code of the release that brought each built-in (Frappe is MIT licensed)."""

from __future__ import annotations

import inspect
from collections.abc import Callable
from contextlib import contextmanager, nullcontext
from functools import wraps

import frappe
from frappe import _
from frappe.email.doctype.email_queue import email_queue as _email_queue
from frappe.email.email_body import get_formatted_html as _get_formatted_html
from frappe.rate_limiter import rate_limit as _frappe_rate_limit
from frappe.translate import print_language as _frappe_print_language

# 16.11 ------------------------------------------------------------------------------------------------------------
def frappe_invite_by_email(emails: str, roles: list[str], redirect_to_path: str, app_name: str, **kwargs) -> dict:
	"""Frappe's `user_invitation.invite_by_email`. Before 16.11 it took no `extra_invite_params`: the invitations are
	made without them, then given the ones the app's `user_invitation` hook allows (read on accepting, not in the mail)."""
	from frappe.core.api import user_invitation

	# signature() looks through frappe.whitelist's (*args, **kwargs) type-check wrapper to Frappe's own parameters
	params = inspect.signature(user_invitation.invite_by_email).parameters.values()
	if any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params):
		return user_invitation.invite_by_email(emails, roles, redirect_to_path, app_name, **kwargs)
	out = user_invitation.invite_by_email(emails, roles, redirect_to_path, app_name)
	hook = frappe.get_hooks("user_invitation", app_name=app_name)
	allowed = hook.get("extra_invite_params", []) if isinstance(hook, dict) else []
	extra = {param: kwargs[param] for param in allowed if param in kwargs}
	if extra and out.get("invited_emails"):
		for name in frappe.get_all(
			"User Invitation",
			filters={"email": ("in", out["invited_emails"]), "app_name": app_name, "status": "Pending"},
			pluck="name",
		):
			frappe.db.set_value("User Invitation", name, extra)
	return out


# 16.28 ------------------------------------------------------------------------------------------------------------
MAIL_REDACTION = hasattr(_email_queue.EmailQueue, "redact_message")
"""Frappe drops the stored body of a mail queued with `redact_message_after_send` once it is sent."""
REDACTED_MESSAGE: str | None = getattr(_email_queue, "REDACTED_MESSAGE", None)


def frappe_resend_invitation(name: str, app_name: str) -> None:
	"""Frappe's `user_invitation.resend_invitation`; before 16.28 the same checks, then a new key and mail."""
	from frappe.core.api import user_invitation

	if hasattr(user_invitation, "resend_invitation"):
		return user_invitation.resend_invitation(name, app_name)
	from frappe.core.doctype.user_invitation.user_invitation import UserInvitation

	UserInvitation.validate_role(app_name)
	if not frappe.db.exists("User Invitation", name):
		frappe.throw(title=_("Error"), msg=_("Invitation not found"))
	invitation = frappe.get_doc("User Invitation", name)
	if invitation.app_name != app_name:
		frappe.throw(title=_("Error"), msg=_("Invitation not found"))  # no more detail, as Frappe
	if invitation.status != "Pending":
		frappe.throw(title=_("Error"), msg=_("Only pending invitations can be resent"))
	# 16.28 split this out of _after_insert as send_invitation_mail: a fresh key, the mail, email_sent_at
	invitation._after_insert()


# 16.32 ------------------------------------------------------------------------------------------------------------
FORMULA_TRIGGER_CHARS = ("=", "+", "-", "@", "\t", "\r")


def escape_formula(value):
	"""A leading ' on a cell a spreadsheet would read as a formula (Frappe's escape_formula_injection, 16.32). Frappe's
	CSV writer escapes from 16.32 too; an escaped cell starts with ', so it is not escaped twice."""
	if isinstance(value, str) and value.startswith(FORMULA_TRIGGER_CHARS):
		return "'" + value
	return value


# 16.50 ------------------------------------------------------------------------------------------------------------
MAIL_WRAPPER = "wrapper" in inspect.signature(_get_formatted_html).parameters


def jinja_literal(text: str) -> str:
	"""`text` as a Jinja template that renders to `text` itself: every "{" is written {{ "{" }}, so nothing in it opens
	an expression, a statement or a comment, and ".__" (which Frappe's render_template refuses) is split the same way."""
	return text.replace("{", '{{ "{" }}').replace(".__", '.{{ "__" }}')


def whole_html(wrapper: str, render: Callable[[], str]) -> dict:
	"""`frappe.sendmail` arguments that send a mail that is already a whole HTML document as it is, with no Frappe
	header or footer. 16.50+: `wrapper`, the app's pass-through template, whose {{ content }} inserts the mail as a
	value. Before there is no wrapper, and `raw_html` (until 16.66) renders the finished mail as a Jinja template once
	more, which would evaluate template syntax a guest typed into their name or answers: the mail goes as `content`
	written by `jinja_literal`, so that render gives it back unchanged. `render` makes the HTML part."""
	if MAIL_WRAPPER:
		return {"wrapper": wrapper}
	return {"raw_html": True, "content": jinja_literal(render())}


def formatted_whole_html(subject: str, html: str, wrapper: str, **kwargs) -> str:
	"""`get_formatted_html` of a whole HTML document, as the Email Queue builds it (see `whole_html`)."""
	if MAIL_WRAPPER:
		return _get_formatted_html(subject, html, wrapper=wrapper, **kwargs)
	return _get_formatted_html(subject, jinja_literal(html), raw_html=True, **kwargs)


@contextmanager
def print_language(language: str):
	"""Frappe's `print_language`. Before 16.50 it did not settle a background job's lazily resolved language first,
	and the first translation inside could switch it back mid-mail: settled here instead (a no-op on 16.50+)."""
	job = getattr(frappe.local, "job", None)
	if job is not None and getattr(job, "lang_resolved", True) is False:
		frappe.set_user_lang(job.user)
		job.lang_resolved = True
	with _frappe_print_language(language):
		yield


# 16.53 ------------------------------------------------------------------------------------------------------------
def get_request_host(request) -> str:
	return request.host or request.headers.get("Host", "")


# 16.53 / 16.54 ----------------------------------------------------------------------------------------------------
_RL_PARAMS = inspect.signature(_frappe_rate_limit).parameters
FRAPPE_RATE_LIMIT_BY_ENDPOINT_AND_USER = "endpoint" in _RL_PARAMS and "user_based" in _RL_PARAMS


def rate_limit(
	key: str | None = None,
	limit: int | Callable = 5,
	seconds: int = 24 * 60 * 60,
	methods: str | list = "ALL",
	ip_based: bool = True,
	endpoint: str | None = None,
	user_based: bool = False,
):
	"""`frappe.rate_limiter.rate_limit` with `endpoint` and `user_based` (16.53, 16.54) on every Frappe 16: Frappe's
	own where it has them, else the 16.54 decorator below. Before 16.53 Frappe named the counter after
	`form_dict.cmd`, which only the v1 API sets; this one names it after the endpoint, as 16.53 does."""
	if FRAPPE_RATE_LIMIT_BY_ENDPOINT_AND_USER:
		return _frappe_rate_limit(
			key=key,
			limit=limit,
			seconds=seconds,
			methods=methods,
			ip_based=ip_based,
			endpoint=endpoint,
			user_based=user_based,
		)

	# Frappe 16.54's decorator. Its qualname and closure names stay Frappe's: tests/test_api_contract.py reads them.
	def ratelimit_decorator(fn):
		counter = endpoint or f"{fn.__module__}.{fn.__qualname__}"

		@wraps(fn)
		def wrapper(*args, **kwargs):
			if not frappe.request or (
				methods != "ALL" and frappe.request.method and frappe.request.method.upper() not in methods
			):
				return fn(*args, **kwargs)

			_limit = limit() if callable(limit) else limit
			ip = frappe.local.request_ip if ip_based is True else None
			user_key = frappe.form_dict.get(key, "") if key else None

			if user_based:
				user = frappe.session.user
				if user and user != "Guest":
					identity = user
				elif ip:
					identity = ip
				else:
					identity = getattr(frappe.local, "request_ip", None) or "Guest"
				if key and user_key:
					identity = f"{identity}:{user_key}"
			else:
				identity = None
				if key and ip_based:
					identity = ":".join([ip, user_key])
				identity = identity or ip or user_key

			if not identity:
				frappe.throw(_("Either key, IP flag, or User flag is required."))

			cache_key = frappe.cache.make_key(f"rl:{counter}:{identity}")
			if not callable(seconds):
				cache_key += f":{seconds}".encode()

			if not frappe.cache.get(cache_key):
				frappe.cache.setex(cache_key, seconds, 0)
			if frappe.cache.incrby(cache_key, 1) > _limit:
				frappe.throw(
					_("You hit the rate limit because of too many requests. Please try after sometime."),
					frappe.RateLimitExceededError,
				)
			return fn(*args, **kwargs)

		return wrapper

	return ratelimit_decorator


# 16.55 ------------------------------------------------------------------------------------------------------------
def execution_timeout(seconds: float):
	"""`frappe.db.execution_timeout(seconds)`; before 16.55 a block without one (the caller still checks its own
	deadline before each statement)."""
	if hasattr(frappe.db, "execution_timeout"):
		return frappe.db.execution_timeout(seconds)
	return nullcontext()


# 16.60.1 ----------------------------------------------------------------------------------------------------------
# hooks.py routes Frappe's path here. Before 16.60.1 any signed-in user, a host or a Scheduler Admin (Website Users)
# included, could send mail from the site's outgoing account through it; Frappe now refuses all but System Users.
@frappe.whitelist()
def make(**kwargs):
	from frappe.core.doctype.communication import email

	if not frappe.permissions.is_system_user():
		frappe.throw(_("Not permitted"), frappe.PermissionError)
	return email.make(**kwargs)


# 16.61 ------------------------------------------------------------------------------------------------------------
# hooks.py routes Frappe's paths here (override_whitelisted_methods), so Settings > System works on every 16.
@frappe.whitelist(methods=["POST"])
def bulk_add_roles(users: str | list, roles: str | list) -> None:
	from frappe.core.doctype.user import user as frappe_user

	if hasattr(frappe_user, "bulk_add_roles"):
		return frappe_user.bulk_add_roles(users, roles)
	return _bulk_roles(users, roles, "add_roles", _("Roles successfully added to {0} users."))


@frappe.whitelist(methods=["POST"])
def bulk_remove_roles(users: str | list, roles: str | list) -> None:
	from frappe.core.doctype.user import user as frappe_user

	if hasattr(frappe_user, "bulk_remove_roles"):
		return frappe_user.bulk_remove_roles(users, roles)
	return _bulk_roles(users, roles, "remove_roles", _("Roles successfully removed from {0} users."))


def _bulk_roles(users, roles, method: str, done: str) -> None:
	"""Frappe 16.61's bulk role change: User write permission, lists of names, at most 500 users. Frappe queues more
	than 20 users; the Settings screen sends one at a time, so this one always runs them in the request."""
	frappe.has_permission("User", "write", throw=True)
	users = frappe.parse_json(users) if isinstance(users, str) else users
	roles = frappe.parse_json(roles) if isinstance(roles, str) else roles
	if not isinstance(users, list) or not all(isinstance(u, str) for u in users):
		frappe.throw(_("Users must be a list of string identifiers."))
	if not isinstance(roles, list) or not all(isinstance(r, str) for r in roles):
		frappe.throw(_("Roles must be a list of string identifiers."))
	if not users or not roles:
		return
	if len(users) > 500:
		frappe.throw(_("Bulk role assignment is limited to 500 users at a time."))
	for user in users:
		getattr(frappe.get_doc("User", user), method)(*roles)
	frappe.msgprint(done.format(len(users)), alert=True, indicator="green")
