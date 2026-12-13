"""Hosts and admins are invited with Frappe's User Invitation (hooks.py `user_invitation`).

An admin invites through `frappe.core.api.user_invitation.invite_by_email` with `app_name="benchpress_scheduler"`;
the name and time zone typed for a host travel on the invitation (`extra_invite_params`). Accepting creates the user,
and `after_accept` below creates their Scheduler Host row. Frappe gives an invited user Desk access; hosts and admins
never use Desk (SEC-09), so the user is made a Website User unless one of their roles opens Desk.

Frappe's resend has no limit: `resend_invitation` wraps it (hooks.py `override_whitelisted_methods`)."""

import re

import frappe
from frappe.core.api.user_invitation import resend_invitation as frappe_resend_invitation
from frappe.core.doctype.user_invitation.user_invitation import UserInvitation
from frappe.model.naming import append_number_if_name_exists
from frappe.rate_limiter import rate_limit

from benchpress_scheduler.engine.validation import RESERVED_SLUGS, check_timezone, known_zone, plain

APP_NAME = "benchpress_scheduler"
HOST_ROLE = "Scheduler Host"
SLUG_BASE = "host"
RESEND_PER_INVITATION = (3, 86400)
RESEND_PER_ADMIN = (10, 3600)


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
def resend_invitation(name: str, app_name: str) -> None:
	# the role check comes first, so a refused caller never uses up an invitation's resends
	UserInvitation.validate_role(app_name)
	return resend_within_limits(name, app_name)


@rate_limit(key="name", limit=RESEND_PER_INVITATION[0], seconds=RESEND_PER_INVITATION[1], ip_based=False)
@rate_limit(limit=RESEND_PER_ADMIN[0], seconds=RESEND_PER_ADMIN[1], user_based=True, ip_based=False)
def resend_within_limits(name: str, app_name: str) -> None:
	return frappe_resend_invitation(name, app_name)
