"""The lock-out guard on the ways in (docs/login-override/design/design.md §2.2), enforced on the server.

Frappe guards one path only: System Settings refuses `disable_user_pass_login` = 1 while no Social Login Key, LDAP or
email link is on, and it counts a key with no secret or base address, which the sign-in page never shows. Nothing stops
turning off or deleting the last provider, emptying its secret, or turning off the email link or LDAP. These doc_events
(hooks.py) refuse any save or delete that leaves the site with no way in, whatever path it takes (Settings › Sign-in,
REST, Desk). The screen counts the same way first; this is the backstop.

A way in: password sign-in on, the email link on, LDAP on, or a complete enabled provider (client ID, base address and
a stored secret: the four conditions frappe/www/login.py checks before it shows a button).
"""

import frappe
from frappe import _

SOCIAL_LOGIN_KEY = "Social Login Key"


class LastWayInError(frappe.ValidationError):
	pass


def complete_providers() -> set[str]:
	"""Names of the enabled Social Login Keys the sign-in page shows: two queries, whatever the number of keys."""
	rows = frappe.get_all(
		SOCIAL_LOGIN_KEY,
		filters={"enable_social_login": 1, "client_id": ("is", "set"), "base_url": ("is", "set")},
		pluck="name",
	)
	if not rows:
		return set()
	auth = frappe.qb.Table("__Auth")
	stored = (
		frappe.qb.from_(auth)
		.select(auth.name)
		.where(auth.doctype == SOCIAL_LOGIN_KEY)
		.where(auth.fieldname == "client_secret")
		.where(auth.name.isin(rows))
		.where(auth.password.isnotnull())
		.where(auth.password != "")
		.run(pluck=True)
	)
	return {str(name) for name in stored}


def _site_ways(exclude_provider: str | None = None) -> int:
	"""How many ways in the stored settings give, leaving out one provider (the one being changed)."""
	count = 0
	if not frappe.utils.cint(frappe.db.get_single_value("System Settings", "disable_user_pass_login")):
		count += 1
	if frappe.utils.cint(frappe.db.get_single_value("System Settings", "login_with_email_link")):
		count += 1
	if frappe.utils.cint(frappe.db.get_single_value("LDAP Settings", "enabled")):
		count += 1
	providers = complete_providers()
	providers.discard(str(exclude_provider) if exclude_provider is not None else None)
	return count + len(providers)


def _refuse(way: str):
	frappe.throw(
		_(
			"{0} is the only way in now. Turn on another way first: with every way off, nobody can sign in, site administrators included."
		).format(way),
		exc=LastWayInError,
		title=_("Not saved"),
	)


def _provider_is_way(doc) -> bool:
	return bool(doc.enable_social_login and doc.client_id and doc.base_url and doc.client_secret)


def _check_provider_leaving(doc):
	if str(doc.name) in complete_providers() and not _site_ways(exclude_provider=doc.name):
		_refuse(doc.provider_name or doc.name)


def check_provider_save(doc, method=None):
	"""Social Login Key validate: turning off the last complete provider, or emptying its keys or base address."""
	if not doc.is_new() and not _provider_is_way(doc):
		_check_provider_leaving(doc)


def check_provider_delete(doc, method=None):
	"""Social Login Key on_trash: deleting the last complete provider. Before Frappe 16.10.2 delete_doc drops the stored
	secret before on_trash, so the key no longer counts in complete_providers(); the loaded document still shows a
	stored secret (masked), and counts it here."""
	if _provider_is_way(doc) and not _site_ways(exclude_provider=doc.name):
		_refuse(doc.provider_name or doc.name)
	_check_provider_leaving(doc)


def check_system_settings(doc, method=None):
	"""System Settings before_validate, ahead of Frappe's own check: password sign-in or the email link going off."""
	if not (doc.has_value_changed("disable_user_pass_login") or doc.has_value_changed("login_with_email_link")):
		return
	password = not frappe.utils.cint(doc.disable_user_pass_login)
	email_link = bool(frappe.utils.cint(doc.login_with_email_link))
	if password or email_link:
		return
	ldap = frappe.utils.cint(frappe.db.get_single_value("LDAP Settings", "enabled"))
	if not ldap and not complete_providers():
		before = doc.get_doc_before_save()
		was_password = before is not None and not frappe.utils.cint(before.disable_user_pass_login)
		_refuse(_("Password sign-in") if was_password else _("Sign-in link by email"))


def check_ldap_settings(doc, method=None):
	"""LDAP Settings validate: LDAP going off while it is the only way in."""
	if frappe.utils.cint(doc.enabled) or not doc.has_value_changed("enabled"):
		return
	before = doc.get_doc_before_save()
	if before is None or not frappe.utils.cint(before.enabled):
		return
	if _site_ways() <= 1:
		_refuse(_("LDAP sign-in"))
