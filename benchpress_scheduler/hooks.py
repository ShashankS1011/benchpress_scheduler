app_name = "benchpress_scheduler"
app_title = "Benchpress Scheduler"
app_publisher = "Benchpress"
app_description = "Scheduling for meetings and appointments"
app_email = "dev@benchpress.cloud"
app_license = "agpl-3.0"
app_logo_url = "/assets/benchpress_scheduler/images/benchpress-scheduler.svg"

# Bench enforces this range from pyproject.toml [tool.bench.frappe-dependencies]; tests/test_packaging.py keeps the two
# equal. Every Frappe 16 runs the app: compat.py gives an older 16 what a later one brought (16.11 to 16.61).
required_frappe_version = ">=16.0.0,<17.0.0"

# The v16 apps screen (/apps) and the apps list in the Scheduler user menu (frappe.apps.get_apps).
add_to_apps_screen = [
	{
		"name": "benchpress_scheduler",
		"logo": "/assets/benchpress_scheduler/images/benchpress-scheduler.svg",
		"title": "Scheduler",
		"route": "/scheduler",
		"has_permission": "benchpress_scheduler.permissions.has_app_permission",
		"sequence_id": 100,
	}
]

# Installation: roles and defaults are created in code, idempotent (plan §8.3-11).
after_install = [
	"benchpress_scheduler.setup.install.after_install",
	# Frappe marks patches done on install without running them; this one is wanted on a new site too
	"benchpress_scheduler.patches.oauth_self_registration_off.execute",
]
after_migrate = "benchpress_scheduler.setup.install.after_migrate"
after_uninstall = "benchpress_scheduler.setup.install.after_uninstall"

# Routes served by the SPA shells (www pages arrive with T-07).
website_route_rules = [
	{"from_route": "/scheduler/<path:app_path>", "to_route": "scheduler"},
	{"from_route": "/book/<path:app_path>", "to_route": "book"},
]

# Desk gate: only Administrator and System Manager reach Desk (plan §9.3).
before_request = [
	"benchpress_scheduler.desk_gate.before_request",
	"benchpress_scheduler.api.public.before_request",
]
page_renderer = ["benchpress_scheduler.desk_gate.DeskGatePage", "benchpress_scheduler.landing.ProductPage"]
extend_bootinfo = ["benchpress_scheduler.desk_gate.refuse_desk_boot"]
get_website_user_home_page = "benchpress_scheduler.desk_gate.home_page"

# Response headers (plan §3.9)
after_request = ["benchpress_scheduler.security.headers.apply"]

# Branding on web pages
update_website_context = ["benchpress_scheduler.branding.update_website_context"]

# DocType permission hooks for the doctypes a host is narrowed on (plan §2.4); the admin-only ones need none
permission_query_conditions = {
	"Scheduler Host": "benchpress_scheduler.permissions.host_query",
	"Scheduler Schedule": "benchpress_scheduler.permissions.schedule_query",
	"Scheduler Team": "benchpress_scheduler.permissions.team_query",
	"Scheduler Event Type": "benchpress_scheduler.permissions.event_type_query",
	"Scheduler Booking": "benchpress_scheduler.permissions.booking_query",
}

has_permission = {
	"Scheduler Host": "benchpress_scheduler.permissions.host_permission",
	"Scheduler Schedule": "benchpress_scheduler.permissions.schedule_permission",
	"Scheduler Team": "benchpress_scheduler.permissions.team_permission",
	"Scheduler Event Type": "benchpress_scheduler.permissions.event_type_permission",
	"Scheduler Booking": "benchpress_scheduler.permissions.booking_permission",
}

# R-09: mail held back while email was not set up is sent once an outgoing account is saved
# P-09: a saved or deleted booking, event type, host or team drops the cached report results
_REPORTS_CHANGED = {
	"on_update": "benchpress_scheduler.api.report_cache.clear",
	"on_trash": "benchpress_scheduler.api.report_cache.clear",
}
# a saved or deleted host or team also drops the request cache of permissions._my_host and _my_teams
_REACH_CHANGED = {
	"on_update": ["benchpress_scheduler.api.report_cache.clear", "benchpress_scheduler.permissions.reset_reach_cache"],
	"on_trash": ["benchpress_scheduler.api.report_cache.clear", "benchpress_scheduler.permissions.reset_reach_cache"],
}
# a host who is deleted, disabled or loses the Scheduler roles loses the Gmail sending connection they made
_HOST_REMOVED = "benchpress_scheduler.integrations.gmail.remove_gmail_of_deleted_host"
doc_events = {
	"Email Account": {
		# Frappe checks the mail server on save only when a password is set; check a no-sign-in relay too
		"validate": "benchpress_scheduler.notify.email_account.validate_relay",
		"on_update": "benchpress_scheduler.notify.delivery.on_email_account_change",
	},
	# without it Frappe's home page check clears home_page = product on the save that turns the page on
	"Website Settings": {"before_validate": "benchpress_scheduler.landing.allow_home_page"},
	# Settings › Profile saves the person's own User through frappe.client; before Frappe's validate clears new_password
	"User": {
		"before_validate": "benchpress_scheduler.user_account.check_own_account",
		"on_update": "benchpress_scheduler.integrations.gmail.remove_gmail_of_removed_user",
	},
	# the lock-out guard (sign_in_guard.py): Frappe guards only the System Settings path, and counts incomplete keys
	"System Settings": {"before_validate": "benchpress_scheduler.sign_in_guard.check_system_settings"},
	"Social Login Key": {
		"validate": "benchpress_scheduler.sign_in_guard.check_provider_save",
		"on_trash": "benchpress_scheduler.sign_in_guard.check_provider_delete",
	},
	"LDAP Settings": {"validate": "benchpress_scheduler.sign_in_guard.check_ldap_settings"},
	"Scheduler Booking": _REPORTS_CHANGED,
	"Scheduler Event Type": _REPORTS_CHANGED,
	"Scheduler Host": {**_REACH_CHANGED, "on_trash": [*_REACH_CHANGED["on_trash"], _HOST_REMOVED]},
	"Scheduler Team": _REACH_CHANGED,
}

scheduler_events = {
	"cron": {
		"* * * * *": ["benchpress_scheduler.jobs.tasks.sweep"],
		"*/5 * * * *": ["benchpress_scheduler.engine.tasks.every_five_minutes"],
	},
	"daily": ["benchpress_scheduler.jobs.tasks.remove_expired_handoffs"],
}

default_log_clearing_doctypes = {"Scheduler Job": [7]}

# Hosts and admins are invited with Frappe's User Invitation (invites.py)
user_invitation = {
	"allowed_roles": {
		"Scheduler Admin": ["Scheduler Host"],
		"System Manager": ["Scheduler Admin", "Scheduler Host"],
	},
	"extra_invite_params": ["host_full_name", "host_time_zone"],
	"after_accept": ["benchpress_scheduler.invites.after_accept"],
}
override_whitelisted_methods = {
	# Frappe's invite, resend and cancel have no limit (invites.py)
	"frappe.core.api.user_invitation.invite_by_email": "benchpress_scheduler.invites.invite_by_email",
	"frappe.core.api.user_invitation.resend_invitation": "benchpress_scheduler.invites.resend_invitation",
	"frappe.core.api.user_invitation.cancel_invitation": "benchpress_scheduler.invites.cancel_invitation",
	# Google returns to Frappe's OAuth callback, which raises on a bad state or token answer; this one redirects
	# to the integrations page for the app's own two Google apps and leaves any other one to Frappe.
	"frappe.integrations.doctype.connected_app.connected_app.callback": "benchpress_scheduler.api.oauth.connected_app_callback",
	# Settings > System adds and removes Scheduler Admins with these; Frappe has them from 16.61 (compat.py)
	"frappe.core.doctype.user.user.bulk_add_roles": "benchpress_scheduler.compat.bulk_add_roles",
	"frappe.core.doctype.user.user.bulk_remove_roles": "benchpress_scheduler.compat.bulk_remove_roles",
	# Settings > Email sends its test email with this; System Users only on every 16 (Frappe does so from 16.60.1)
	"frappe.core.doctype.communication.email.make": "benchpress_scheduler.compat.make",
}
# The invitation email shows this address instead of Frappe's method path
website_redirects = [
	{
		"source": r"/invite/([0-9a-f]+)",
		"target": r"/api/method/frappe.core.api.user_invitation.accept_invitation?key=\1",
	},
]
fixtures = [
	{"dt": "Custom Field", "filters": [["name", "in", ["User Invitation-host_full_name", "User Invitation-host_time_zone"]]]},
]

# Account emails in the Scheduler look (notify/account_mail.py): the templates read the brand through this method, and
# the welcome / set-password email gets the workspace's subject.
jinja = {"methods": ["benchpress_scheduler.notify.account_mail.bp_account_mail"]}
welcome_email = "benchpress_scheduler.notify.account_mail.welcome_subject"
