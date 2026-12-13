"""Account emails in the Scheduler look (owner, 12 Dec 2026: the welcome email said "Welcome to Frappe" with the Frappe
logo). Frappe sends these itself: the welcome / set-password email of a new user (an invited host or admin, a sign-up),
the password reset, the sign-in link, the two-factor code and user invitations. All of them use the wrapper
`templates/emails/auth_email.html`; Frappe finds templates in the installed apps newest first, so this app's
`templates/emails/auth_email.html`, `new_user.html`, `password_reset.html` and `login_with_email_link.html` replace
Frappe's on sites where the app is installed (other sites of the bench keep Frappe's).

The templates read the brand through the Jinja method `bp_account_mail()` (hooks.py `jinja`): the same tokens and tenant
brand (name, logo on its plate, colour, footer) as the booking emails (notify/mail.py `_brand`).

Frappe takes its subjects and "app name" from Website Settings `app_name` ("Login To {0}"); `sync_app_name` keeps it
equal to the workspace's organisation name, on install and migrate and whenever Branding is saved. The welcome subject
comes from the `welcome_email` hook.
"""

import frappe

DEFAULT_NAME = "Benchpress Scheduler"


def _org_name() -> str:
	from benchpress_scheduler.branding import get_branding

	return (get_branding().get("organisation_name") or DEFAULT_NAME).strip() or DEFAULT_NAME


def bp_account_mail() -> dict:
	"""Jinja method: {tok, brand, fill, fill_text, font, outlook_font} for the account email templates."""
	from benchpress_scheduler.notify import mail
	from benchpress_scheduler.notify.tokens import mail_tokens

	tok = mail_tokens()
	brand = mail._brand(mail._settings())
	return {
		"tok": tok,
		"brand": brand,
		"fill": brand.get("primary_color") or tok["accent"],
		"fill_text": brand.get("button_text_color") or tok["accent-ink"],
		"font": "'IBM Plex Sans', -apple-system, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif",
		"outlook_font": "Arial, sans-serif",
	}


def welcome_subject() -> str:
	"""`welcome_email` hook: the subject of the welcome / set-password email."""
	return frappe._("Your {0} account is ready").format(_org_name())


def sync_app_name(organisation_name: str | None = None) -> None:
	"""Website Settings app_name = the organisation name (Frappe's email subjects and its default page titles).
	``Document.on_update`` runs before Frappe clears the document cache, so a Branding save passes its own new name;
	reading the cached record there would give the old one."""
	try:
		name = organisation_name or _org_name()
		if frappe.db.get_single_value("Website Settings", "app_name") != name:
			frappe.db.set_single_value("Website Settings", "app_name", name)
			frappe.clear_cache(doctype="Website Settings")
	except Exception:
		frappe.clear_last_message()
