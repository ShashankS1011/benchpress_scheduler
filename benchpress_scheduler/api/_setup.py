"""Admin-first setup state and invite states (plan §2.2, §3.1 to §3.3). Private module: nothing here is
whitelisted. The two API methods (`host.get_setup_state`, `admin.list_invite_states`) check the role first and then
call into this module. Invitations are Frappe's User Invitation (invites.py); a resend is Frappe's
`resend_invitation`, limited by invites.resend_invitation.

The shapes are the contract frozen in T-06 (docs/ui-redesign/41-api-changes.md).

Never in any answer (plan §1 D-30, §8.1 rules 3 and 7): an `admins` key, an admin's name, user id or address,
or a count of admins. `workspace` is None for a host; the Email Account name (`detail.account`) goes to admins
only."""

import frappe

from benchpress_scheduler.api._common import email_ready, is_admin, is_system_manager
from benchpress_scheduler.invites import APP_NAME
from benchpress_scheduler.integrations.state import google_client_configured, zoho_client_configured
from benchpress_scheduler.jobs.health import failed_mail

# The step order is fixed (plan §2.2): email, integrations, branding, people, teams.
STEP_KEYS = ("email", "integrations", "branding", "people", "teams")
# What a step or a gap waits on: Benchpress staff (System Manager) or the workspace's Scheduler Admin (D-06).
BY_VALUES = ("system_manager", "scheduler_admin")
# The gaps a caller can be waiting on (plan §3.1).
WAITING_KEYS = ("email", "calendar_keys", "mail_failed")
# Who fixes each gap: the email account and the Google/Zoho keys are Benchpress staff's (Settings > Email, Integrations keys);
# failed booking mail is retried by a Scheduler admin from the Activity log once the account works.
WAITING_BY = {"email": "system_manager", "calendar_keys": "system_manager", "mail_failed": "scheduler_admin"}
# Branding counts as done when the name is no longer the default or a logo is set; the colour is ignored (D-27).
DEFAULT_ORGANISATION_NAME = "Benchpress Scheduler"


def _email_account() -> str:
	"""The default outgoing Email Account's name. Called only when `email_ready()` is true. Admins only (§3.1)."""
	from frappe.email.doctype.email_account.email_account import EmailAccount

	try:
		account = EmailAccount.find_default_outgoing()
	except Exception:
		frappe.clear_last_message()
		return ""
	name = str(getattr(account, "name", "") or "") if account else ""
	# never the dummy account Frappe invents on a muted site: only a stored Email Account is named
	return name if name and frappe.db.exists("Email Account", name) else ""


def _branding_done() -> bool:
	from benchpress_scheduler.branding import get_branding

	branding = get_branding()
	name = (branding.get("organisation_name") or "").strip()
	return bool(name and name != DEFAULT_ORGANISATION_NAME) or bool(branding.get("logo"))


def _people() -> dict:
	"""``{hosts, invited}``: active Scheduler Hosts, and the people invited who have not signed in yet: hosts whose user
	never signed in, and pending host invitations (2.2)."""
	users = frappe.get_all("Scheduler Host", filters={"is_active": 1}, pluck="user")
	users = [u for u in users if u]
	invited = frappe.db.count("User", {"name": ("in", users), "last_login": ("is", "not set")}) if users else 0
	pending = frappe.db.count("User Invitation", {"app_name": APP_NAME, "status": "Pending"})
	return {"hosts": len(users), "invited": int(invited) + int(pending)}


def get_pending_invitations(emails: list[str]) -> dict[str, str]:
	"""{email: User Invitation name} of the app's pending invitations to these addresses."""
	if not emails:
		return {}
	return dict(
		frappe.get_all(
			"User Invitation",
			filters={"app_name": APP_NAME, "status": "Pending", "email": ("in", emails)},
			fields=["email", "name"],
			as_list=True,
		)
	)


def _my_host() -> str | None:
	return frappe.db.get_value("Scheduler Host", {"user": frappe.session.user}, "name")


def setup_state() -> dict:
	"""`host.get_setup_state` (plan §3.1, rules §2.2). Computed on every call, read-only; the caller's role was
	checked by the whitelisted wrapper. `workspace` only for an admin. No admin is named or counted (D-30)."""
	email = email_ready()
	google, zoho = google_client_configured(), zoho_client_configured()

	gaps = []
	if not email:
		gaps.append("email")
	if not (google or zoho):
		gaps.append("calendar_keys")
	host = _my_host()
	if host and failed_mail(host):
		gaps.append("mail_failed")
	waiting_on = [{"key": key, "by": WAITING_BY[key]} for key in gaps]

	if not is_admin():
		return {"waiting_on": waiting_on, "workspace": None}

	staff = is_system_manager()
	people = _people()
	teams = int(frappe.db.count("Scheduler Team", {"is_active": 1}))
	steps = [
		{"key": "email", "done": email, "required": True, "by": "system_manager", "can_do": staff,
		 "detail": {"account": _email_account() if email else ""}},
		{"key": "integrations", "done": google or zoho, "required": False, "by": "system_manager", "can_do": staff,
		 "detail": {"google": google, "zoho": zoho}},
		{"key": "branding", "done": _branding_done(), "required": True, "by": "scheduler_admin", "can_do": True,
		 "detail": {}},
		{"key": "people", "done": people["hosts"] > 0, "required": True, "by": "scheduler_admin", "can_do": True,
		 "detail": people},
		{"key": "teams", "done": teams > 0, "required": False, "by": "scheduler_admin", "can_do": True,
		 "detail": {"teams": teams}},
	]
	for step in steps:
		step["done"] = bool(step["done"])
	return {
		"waiting_on": waiting_on,
		"workspace": {"ready": all(s["done"] for s in steps if s["required"]), "steps": steps},
	}


def _when(value) -> str | None:
	"""A stored datetime as `YYYY-MM-DD HH:MM:SS` (site time), or None."""
	if not value:
		return None
	return frappe.utils.get_datetime(value).strftime("%Y-%m-%d %H:%M:%S")


def invite_states() -> list[dict]:
	"""`admin.list_invite_states` (plan §3.2). One row per Scheduler Host, the same rows and order as
	`admin.list_hosts`, joined on `name`. Admins only (the wrapper checked the role). Read-only.

	`signed_in`: `User.last_login` is set. `invited_at`: `User.last_reset_password_key_generated_on` (Frappe stamps
	it when it makes the welcome link), None once signed in. `can_resend`: not signed in, user enabled, outgoing
	email set up, and the row is not the caller's own. `invitation`: the pending User Invitation of a host invited
	again, which a resend sends again; "" when there is none, and a resend invites them afresh."""
	hosts = frappe.get_list("Scheduler Host", fields=["name", "user"], order_by="display_name asc", limit=1000)
	users = [h.user for h in hosts if h.user]
	info = {
		u.name: u
		for u in frappe.get_all(
			"User",
			filters={"name": ("in", users)},
			fields=["name", "enabled", "last_login", "last_reset_password_key_generated_on"],
			limit=len(users),
		)
	} if users else {}
	mail = email_ready()
	me = frappe.session.user
	invitations = get_pending_invitations(users)
	rows = []
	for h in hosts:
		u = info.get(h.user)
		signed_in = 1 if (u and u.last_login) else 0
		can_resend = 1 if (u and not signed_in and u.enabled and mail and h.user != me) else 0
		rows.append(
			{
				"name": h.name,
				"signed_in": signed_in,
				"invited_at": None if (signed_in or not u) else _when(u.last_reset_password_key_generated_on),
				"can_resend": can_resend,
				"invitation": invitations.get(h.user, "") if can_resend else "",
			}
		)
	return rows
