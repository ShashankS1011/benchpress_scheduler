"""Shared role helpers for the API modules (plan §8.1 rule 1: role check first)."""

import frappe

HOST_ROLE = "Scheduler Host"
ADMIN_ROLE = "Scheduler Admin"
SCHEDULER_ROLES = (HOST_ROLE, ADMIN_ROLE)
# Roles the Desk gate lets through (plan §9.3).
DESK_ROLES = ("System Manager",)
# Roles that pass every admin check.
ADMIN_ROLES = (ADMIN_ROLE, "System Manager")


# Error codes of plan §3 and their HTTP status.
SCHED_ERROR_STATUS = {
	"INVALID": 417,
	"FORBIDDEN": 403,
	"NOT_FOUND": 404,
	"SLOT_TAKEN": 409,
	"EMAIL_CAP": 409,
	"OUTSIDE_WINDOW": 417,
	"NOT_CONFIGURED": 409,
	"RATE_LIMITED": 429,
}


class SlotTakenError(frappe.ValidationError):
	http_status_code = 409


class EmailCapError(frappe.ValidationError):
	http_status_code = 409


class OutsideWindowError(frappe.ValidationError):
	http_status_code = 417


class NotConfiguredError(frappe.ValidationError):
	http_status_code = 409


_SCHED_EXC = {
	"INVALID": frappe.ValidationError,
	"FORBIDDEN": frappe.PermissionError,
	"NOT_FOUND": frappe.DoesNotExistError,
	"SLOT_TAKEN": SlotTakenError,
	"EMAIL_CAP": EmailCapError,
	"OUTSIDE_WINDOW": OutsideWindowError,
	"NOT_CONFIGURED": NotConfiguredError,
	"RATE_LIMITED": frappe.RateLimitExceededError,
}


def email_ready() -> bool:
	"""True when the site has a default outgoing Email Account (plan §3.3 warnings, §3.4 get_health).

	With mail muted and no account Frappe invents a dummy account, so the answer reads the account
	itself and never trusts the dummy: a muted site with no real account is "not set up"."""
	from frappe.email.doctype.email_account.email_account import EmailAccount

	try:
		account = EmailAccount.find_default_outgoing()
	except Exception:
		frappe.clear_last_message()
		return False
	if not account:
		return False
	# Frappe's invented account for a muted site is not a real one
	if getattr(account, "email_id", "") == "notifications@example.com" and not frappe.db.exists("Email Account", account.name):
		return False
	return True


def sched_error(code: str, message: str, data: dict | None = None, error: Exception | None = None, title: str | None = None):
	"""Raise with the plan §3 body `sched_error: {code, data}` and the matching HTTP status. `error` is an instance of
	the code's exception class to raise instead of a new one (it can carry more, like a controller's `.fields`).

	`data` must never hold a token or a secret (it is sent to the browser)."""
	frappe.local.response["sched_error"] = {"code": code, "data": data or {}}
	frappe.throw(message, error or _SCHED_EXC[code], title=title)


def invalid(message: str, fields: list[str] | None = None):
	"""INVALID (417) with `data.fields`."""
	sched_error("INVALID", message, {"fields": fields or []})


def _roles(user: str | None = None) -> set[str]:
	user = user or frappe.session.user
	if user == "Administrator":
		return {"Administrator", "System Manager", ADMIN_ROLE, HOST_ROLE}
	return set(frappe.get_roles(user))


def is_admin(user: str | None = None) -> bool:
	"""Scheduler Admin, System Manager or Administrator."""
	return bool(_roles(user).intersection(ADMIN_ROLES) or (user or frappe.session.user) == "Administrator")


def is_system_manager(user: str | None = None) -> bool:
	"""System Manager or Administrator: Benchpress staff. A Scheduler Admin is the client's admin and is not."""
	return "System Manager" in _roles(user)


def is_host(user: str | None = None) -> bool:
	return bool(_roles(user).intersection({HOST_ROLE}))


def require_role(*roles: str) -> str:
	"""Raise PermissionError unless the session user holds one of `roles`.

	"System Manager" and Administrator always pass an admin-level check. Guests never pass.
	Returns the user name."""
	user = frappe.session.user
	if not user or user == "Guest":
		sched_error("FORBIDDEN", frappe._("Sign in to continue."))
	held = _roles(user)
	allowed = set(roles) or set(SCHEDULER_ROLES)
	if ADMIN_ROLE in allowed:
		allowed.add("System Manager")
	if user != "Administrator" and not held.intersection(allowed):
		sched_error("FORBIDDEN", frappe._("You do not have access to this."))
	return user
