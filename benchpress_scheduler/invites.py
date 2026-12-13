"""Hosts and admins are invited with Frappe's User Invitation (hooks.py `user_invitation`).

An admin invites through `frappe.core.api.user_invitation.invite_by_email` with `app_name="benchpress_scheduler"`;
the name and time zone typed for a host travel on the invitation (`extra_invite_params`). Accepting creates the user,
and `after_accept` below creates their Scheduler Host row. Frappe gives an invited user Desk access; hosts and admins
never use Desk (SEC-09), so the user is made a Website User unless one of their roles opens Desk.

Frappe's invite, resend and cancel have no limit, so this module wraps them (hooks.py `override_whitelisted_methods`),
the role check first so a refused caller never uses up a limit:
- one admin: 10 resends an hour, 50 invites and 50 cancels an hour;
- one address: 3 invitation emails sent again in 24 hours (D-25). A resend counts, and so does an invite to someone
  who already has an account: that is how a host invited before User Invitation gets the invitation again."""

import re

import frappe
from frappe.core.api.user_invitation import cancel_invitation as frappe_cancel_invitation
from frappe.core.api.user_invitation import invite_by_email as frappe_invite_by_email
from frappe.core.api.user_invitation import resend_invitation as frappe_resend_invitation
from frappe.core.doctype.user_invitation.user_invitation import UserInvitation
from frappe.model.naming import append_number_if_name_exists
from frappe.rate_limiter import rate_limit

from benchpress_scheduler.engine import ratelimit
from benchpress_scheduler.engine.validation import RESERVED_SLUGS, check_timezone, known_zone, plain

APP_NAME = "benchpress_scheduler"
HOST_ROLE = "Scheduler Host"
SLUG_BASE = "host"
SENDS_AGAIN_PER_ADDRESS = (3, 86400)
SENDS_AGAIN_SCOPE = "invitation_sent_again"
RESEND_PER_ADMIN = (10, 3600)
CHANGES_PER_ADMIN = (50, 3600)


def after_accept(invitation, user, user_inserted: bool):
	if user_inserted and invitation.get("host_full_name"):
		user.first_name = invitation.host_full_name
		user.last_name = ""
	if user.user_type == "System User" and not user.has_desk_access():
		user.user_type = "Website User"
	user.save(ignore_permissions=True)
	if HOST_ROLE in {row.role for row in invitation.roles} and not frappe.db.exists("Scheduler Host", {"user": user.name}):
		add_host(user, invitation.get("host_time_zone"))


def add_host(user, time_zone: str | None = None):
	"""The Scheduler Host row of `user`: their full name, a free booking link made from it, and their time zone."""
	display_name = plain(user.full_name or user.name.split("@")[0], 140, "Full name", required=True)
	zone = time_zone if known_zone(time_zone) else frappe.get_cached_doc("Scheduler Settings").default_timezone
	return frappe.get_doc(
		{
			"doctype": "Scheduler Host",
			"user": user.name,
			"slug": get_free_slug(display_name),
			"display_name": display_name,
			"timezone": check_timezone(zone or "UTC"),
			"is_active": 1,
		}
	).insert(ignore_permissions=True)


def get_free_slug(full_name: str) -> str:
	base = re.sub(r"[^a-z0-9]+", "-", full_name.lower()).strip("-")[:40].strip("-")
	if len(base) < 3 or base in RESERVED_SLUGS:
		base = SLUG_BASE
	return append_number_if_name_exists("Scheduler Host", base, fieldname="slug")


@frappe.whitelist(methods=["POST"])
def invite_by_email(emails: str, roles: list[str], redirect_to_path: str, app_name: str = "frappe", **kwargs):
	# the same signature as Frappe's: its `extra_invite_params` arrive as keyword arguments
	UserInvitation.validate_role(app_name)
	return invite_within_limits(emails, roles, redirect_to_path, app_name, **kwargs)


@frappe.whitelist(methods=["POST"])
def resend_invitation(name: str, app_name: str) -> None:
	UserInvitation.validate_role(app_name)
	return resend_within_limits(name, app_name)


@frappe.whitelist(methods=["PATCH", "POST"])
def cancel_invitation(name: str, app_name: str):
	UserInvitation.validate_role(app_name)
	return cancel_within_limits(name, app_name)


@rate_limit(limit=CHANGES_PER_ADMIN[0], seconds=CHANGES_PER_ADMIN[1], user_based=True, ip_based=False)
def invite_within_limits(emails: str, roles: list[str], redirect_to_path: str, app_name: str, **kwargs):
	if app_name == APP_NAME:
		addresses = frappe.utils.split_emails(emails)
		existing = frappe.get_all("User", filters={"name": ("in", addresses)}, pluck="name") if addresses else []
		for address in existing:
			count_sent_again(address)
	return frappe_invite_by_email(emails, roles, redirect_to_path, app_name, **kwargs)


@rate_limit(limit=RESEND_PER_ADMIN[0], seconds=RESEND_PER_ADMIN[1], user_based=True, ip_based=False)
def resend_within_limits(name: str, app_name: str) -> None:
	email = frappe.db.get_value("User Invitation", name, "email") if app_name == APP_NAME else None
	if email:
		count_sent_again(email)
	return frappe_resend_invitation(name, app_name)


@rate_limit(limit=CHANGES_PER_ADMIN[0], seconds=CHANGES_PER_ADMIN[1], user_based=True, ip_based=False)
def cancel_within_limits(name: str, app_name: str):
	return frappe_cancel_invitation(name, app_name)


def count_sent_again(email: str):
	"""One more invitation email sent again to `email`; refused past the limit, with words for the admin."""
	try:
		ratelimit.hit(SENDS_AGAIN_SCOPE, email.strip().lower(), *SENDS_AGAIN_PER_ADDRESS)
	except frappe.RateLimitExceededError:
		frappe.clear_last_message()
		frappe.throw(
			frappe._("{0} was sent an invitation again {1} times in the last 24 hours. Try again tomorrow.").format(
				email, SENDS_AGAIN_PER_ADDRESS[0]
			),
			frappe.RateLimitExceededError,
		)
