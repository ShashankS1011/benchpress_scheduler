"""T-38: load, remove and reset the demo data (plan section 6).

    bench --site <site> execute benchpress_scheduler.demo.load.run
    bench --site <site> execute benchpress_scheduler.demo.load.remove
    bench --site <site> execute benchpress_scheduler.demo.load.reset            (kwargs: with_branding)
    bench --site <site> execute benchpress_scheduler.demo.load.default_branding  (story state, T-20)
    bench --site <site> execute benchpress_scheduler.demo.load.first_run         (first-run state, T-20)

`reset` is also the whitelisted method behind the Reset button (POST, System Manager only). `default_branding` and
`first_run` are command-line only (not whitelisted). `reset` also deletes the story invites (data.STORY_INVITES,
users and host rows) and stamps `last_login` of the four core users; a Branding nobody named comes back as the demo brand (Benchpress).
"Support call" has the optional question `product` and the assignment rule "Hardware questions" (data.ASSIGNMENT_RULES,
assignment rules plan §7); a wipe deletes every rule that lists a demo event type or host, so both Round Robin
pointers start empty after each reset.
The demo workspace zone (Scheduler Settings.default_timezone) is the admin's, Asia/Kolkata (data.DEMO_ZONE): a load
sets it and keeps the zone it replaced in this site's config (data.ZONE_BEFORE_KEY); `remove` and a failed load put
that zone back.
The loader works on the site it is run on and never names another. It refuses to run unless this site's config
has `scheduler_allow_demo` (developer mode alone is not enough: it is often set for the whole bench). From a web
request it also needs `scheduler_demo_mode`, which only a demo load sets, so a reset never runs on a real site.
A load that fails part way puts back `mute_emails` and `scheduler_demo_mode` as they were, removes a "Demo outbox"
account it added, and leaves the Google keys alone (they are cleared only after a load succeeds).

Bookings are made through the engine, so every rule applies; only the past rows (three Completed ones and
about 70 more of invented history for the Reports page, see `data.history_plan`) are inserted directly. While loading, `frappe.flags.in_demo_load`
is set and `jobs.outbox.plan` queues nothing: no mail or webhook job is created by the load.
The password comes from the environment variable SCHED_DEMO_PASSWORD and is never printed or stored.
"""

from __future__ import annotations

import json
import os
import secrets
from datetime import UTC, datetime, timedelta

import frappe
from frappe.installer import update_site_config
from frappe.utils import cint, create_batch

from benchpress_scheduler.demo import data as D
from benchpress_scheduler.engine import booking as eng
from benchpress_scheduler.engine import history
from benchpress_scheduler.engine.validation import utcnow

APP = "benchpress_scheduler"
PASSWORD_ENV = "SCHED_DEMO_PASSWORD"
STAFF_ROLE = "System Manager"
IN_BATCH = 1000


# --------------------------------------------------------------------------------------------- guards
def _guard() -> None:
	"""Refuse on a site without the app, on a site whose own config does not allow demo data, and (from a web
	request) on a site that is not already a demo site. Developer mode does not count: it is often bench-wide."""
	if APP not in frappe.get_installed_apps():
		_refuse(frappe._("The scheduler app is not installed on this site."))
	if not frappe.conf.get("scheduler_allow_demo"):
		_refuse(
			frappe._("Demo data is off on this site. Set scheduler_allow_demo in this site's config to allow it."),
			hint=f"bench --site {frappe.local.site} set-config scheduler_allow_demo 1",
			short=frappe._("Demo data is off on this site."),
		)
	if _in_web_request() and not frappe.conf.get("scheduler_demo_mode"):
		_refuse(frappe._("Demo data can be reset only on a demo site."))


def _refuse(message: str, hint: str = "", short: str = "") -> None:
	"""Say no. In a web request or a test that is a PermissionError. From the command line (`bench execute`) it is
	one line and exit status 1 (I-04): `bench execute` answers any exception with a long traceback and then a
	second, misleading NameError from its fallback, which hid the reason."""
	if _from_command_line():
		print(f"Nothing was changed. {short or message}" + (f" To allow it: {hint}" if hint else ""))
		raise SystemExit(1)
	frappe.throw(message, frappe.PermissionError)


def _from_command_line() -> bool:
	return not _in_web_request() and not frappe.flags.in_test


def _require_staff() -> None:
	"""System Manager (or Administrator, which `bench execute` runs as). A Scheduler Admin is the client's admin."""
	if STAFF_ROLE not in frappe.get_roles(frappe.session.user):  # Administrator holds every role
		_refuse(frappe._("Only a System Manager can load or reset demo data."))


def _preflight() -> None:
	"""Everything that can refuse cheaply, before anything is changed: a missing demo user needs the password."""
	if not _password() and any(not frappe.db.exists("User", e) for e in D.USER_EMAILS):
		frappe.throw(
			frappe._("Set the environment variable {0} before the first load.").format(PASSWORD_ENV),
			frappe.ValidationError,
		)


def _in_web_request() -> bool:
	return bool(getattr(frappe.local, "request", None))


# ---------------------------------------------------------------------------------------- site config
def _site_config_path() -> str:
	return frappe.get_site_path("site_config.json")  # this site's own file, never the common config


def _edit_site_config(set_keys: dict | None = None, drop_keys: tuple = ()) -> None:
	"""Through Frappe's locked, atomic writer; this process's own copy of the config follows at once."""
	for key, value in (set_keys or {}).items():
		update_site_config(key, value, site_config_path=_site_config_path())
		frappe.local.conf[key] = value
	for key in drop_keys:
		update_site_config(key, "None", site_config_path=_site_config_path())  # "None" removes the key
		frappe.local.conf.pop(key, None)


# ------------------------------------------------------------------------------------------ workspace zone
def _workspace_zone() -> str | None:
	return frappe.db.get_single_value("Scheduler Settings", "default_timezone")


def _write_workspace_zone(zone: str | None) -> None:
	frappe.db.set_single_value("Scheduler Settings", "default_timezone", zone or None)
	frappe.clear_document_cache("Scheduler Settings", "Scheduler Settings")


def _set_demo_zone() -> None:
	"""DR2-01: the demo workspace speaks the admin's zone (data.DEMO_ZONE), so a rule's days are judged in India time
	and the rule page names the same zone as Bookings and the Dashboard. The zone it replaced is kept in this site's
	config (data.ZONE_BEFORE_KEY) the first time only, so a reload never records the demo's own zone as "before"."""
	if D.ZONE_BEFORE_KEY not in frappe.local.conf:
		_edit_site_config({D.ZONE_BEFORE_KEY: _workspace_zone() or ""})
	if _workspace_zone() != D.DEMO_ZONE:
		_write_workspace_zone(D.DEMO_ZONE)


def _restore_zone() -> None:
	"""Put back the workspace zone the demo replaced (remove, failed load). The caller drops data.ZONE_BEFORE_KEY."""
	if D.ZONE_BEFORE_KEY in frappe.local.conf:
		_write_workspace_zone(frappe.local.conf.get(D.ZONE_BEFORE_KEY))


# ------------------------------------------------------------------------------------------ mail catcher
def _mail_catcher() -> dict | None:
	"""A local mail catcher for development, from this site's config, for example Mailpit:

	    bench --site <site> set-config -p scheduler_mail_catcher '{"host": "mailpit.benchpress.internal", "port": 1025}'

	With it, the demo sends mail for real, but only to the catcher: the "Demo outbox" account points at it with no
	SMTP login and `mute_emails` is 0, so every booking email can be read and checked in the catcher's inbox. Without
	it the demo mutes mail as before. A demo site only (the loaders call _guard first)."""
	raw = frappe.conf.get("scheduler_mail_catcher")
	if isinstance(raw, str):
		try:
			raw = json.loads(raw)
		except ValueError:
			return None
	if not isinstance(raw, dict) or not str(raw.get("host") or "").strip():
		return None
	return {"host": str(raw["host"]).strip(), "port": cint(raw.get("port")) or 1025}


def _outbox_smtp() -> dict:
	c = _mail_catcher()
	if c:
		return {"smtp_server": c["host"], "smtp_port": c["port"], "no_smtp_authentication": 1, "use_tls": 0, "use_ssl": 0}
	return {"smtp_server": "localhost", "smtp_port": 25, "no_smtp_authentication": 0, "use_tls": 0, "use_ssl": 0}


def use_mail_catcher() -> dict:
	"""Apply `scheduler_mail_catcher` now, without a reset: point the "Demo outbox" account at it (or back at the
	muted default when the key is gone) and set `mute_emails` to match.

	    bench --site <site> execute benchpress_scheduler.demo.load.use_mail_catcher"""
	_guard()
	_require_staff()
	_cli_only("The mail catcher switch")
	c = _mail_catcher()

	def work():
		_edit_site_config({"mute_emails": 0 if c else 1})
		if frappe.db.exists("Email Account", D.OUTBOX_ACCOUNT):
			for k, v in _outbox_smtp().items():
				frappe.db.set_value("Email Account", D.OUTBOX_ACCOUNT, k, v, update_modified=False)
		else:
			_load_outbox_account()
		frappe.db.commit()  # nosemgrep
		return {"catcher": f"{c['host']}:{c['port']}" if c else None, "mute_emails": 0 if c else 1}

	out = _as_administrator(work)
	print("mail catcher:", out["catcher"] or "off (mail muted)")
	return out


# ------------------------------------------------------------------------------------------------ wipe
def _app_doctypes() -> list[str]:
	return frappe.get_all("DocType", filters={"module": "Benchpress Scheduler"}, pluck="name")


def _kill(doctype: str, names) -> int:
	names = list(names)
	names = frappe.get_all(doctype, filters={"name": ("in", names)}, pluck="name") if names else []
	for n in names:
		frappe.delete_doc(doctype, n, force=True, ignore_permissions=True, delete_permanently=True)
	if names:
		frappe.db.delete("Version", {"ref_doctype": doctype, "docname": ("in", names)})
	return len(names)


def _ids(doctype: str, filters=None, or_filters=None) -> list[str]:
	return frappe.get_all(doctype, filters=filters, or_filters=or_filters, pluck="name", ignore_permissions=True)


def _people() -> tuple:
	"""The addresses the demo owns: the four core users and the story invites (T-20)."""
	return D.USER_EMAILS + D.STORY_INVITES


def _demo_scope(every_host: bool = False) -> dict:
	"""The rows a wipe removes. `every_host` (first_run): every Scheduler Host, Scheduler Team, event type (each
	belongs to a host or a team), booking and schedule on the site, their jobs, and the webhooks scoped to a team
	or an event type (the workspace webhook stays)."""
	if every_host:
		hosts = _ids("Scheduler Host")
		teams = _ids("Scheduler Team")
		events = _ids("Scheduler Event Type")
		bookings = set(_ids("Scheduler Booking"))
	else:
		hosts = _ids("Scheduler Host", or_filters=[["is_demo", "=", 1], ["user", "in", _people()]])
		teams = _ids("Scheduler Team", or_filters=[["is_demo", "=", 1], ["slug", "=", D.TEAM["slug"]]])
		ev_or = [["is_demo", "=", 1]]
		if hosts:
			ev_or.append(["host", "in", hosts])
		if teams:
			ev_or.append(["team", "in", teams])
		events = _ids("Scheduler Event Type", or_filters=ev_or)
		bk_or = [["is_demo", "=", 1], ["invitee_email", "like", f"demo.%@{D.DOMAIN}"]]
		if events:
			bk_or.append(["event_type", "in", events])
		bookings = set(_ids("Scheduler Booking", or_filters=bk_or))
	if hosts:
		bookings |= set(frappe.get_all("Scheduler Booking Host", filters={"host": ("in", hosts)}, pluck="parent"))
	if every_host:  # the workspace webhook stays; only those that point at a team or event type going away
		wh_or = ([["team", "in", teams]] if teams else []) + ([["event_type", "in", events]] if events else [])
		webhooks = _ids("Scheduler Webhook", or_filters=wh_or) if wh_or else []
	else:
		webhooks = _ids("Scheduler Webhook", {"url": ("in", D.WEBHOOK_URLS)})
	jobs_or = []
	if bookings:
		jobs_or.append(["booking", "in", list(bookings)])
	if hosts:
		jobs_or.append(["host", "in", hosts])
	if webhooks:
		jobs_or.append(["webhook", "in", webhooks])
	jobs = set(_ids("Scheduler Job", or_filters=jobs_or) if jobs_or else [])
	# jobs whose booking is already gone (a guest or a test removed it) are orphans: no screen can show them
	J, B = frappe.qb.DocType("Scheduler Job"), frappe.qb.DocType("Scheduler Booking")
	jobs |= {
		r[0]
		for r in frappe.qb.from_(J).left_join(B).on(J.booking == B.name).select(J.name).where(J.booking.isnotnull() & (J.booking != "") & B.name.isnull()).run()
	}
	jobs = sorted(jobs)
	return {
		"hosts": hosts,
		"teams": teams,
		"events": events,
		"rules": _rules_in_scope(hosts, events, every_host),
		"bookings": sorted(bookings),
		"webhooks": webhooks,
		"jobs": jobs,
		"schedules": _ids("Scheduler Schedule") if every_host else _ids(
			"Scheduler Schedule", or_filters=[["is_demo", "=", 1]] + ([["host", "in", hosts]] if hosts else [])
		),
		"connections": _ids("Scheduler Connection", {"user": ("in", _people())}),
	}


def _rules_in_scope(hosts: list, events: list, every_host: bool) -> list[str]:
	"""Assignment rules (plan §7, A-07) that go with the demo: every rule on `first_run` (no host is left), else
	each rule that lists a demo event type or a demo host, and the demo's own titles (data.ASSIGNMENT_RULES), so a
	reload never meets a title it cannot reuse. A rule on demo rows only would be left pointing at nothing."""
	RULE = "Scheduler Assignment Rule"
	if every_host:
		return sorted(_ids(RULE))
	names = set(_ids(RULE, {"title": ("in", [r["title"] for r in D.ASSIGNMENT_RULES])}))
	for child, field, values in (
		("Scheduler Assignment Rule Event Type", "event_type", events),
		("Scheduler Assignment Rule Host", "host", hosts),
	):
		if values:
			names |= set(frappe.get_all(child, filters={"parenttype": RULE, field: ("in", values)}, pluck="parent"))
	return sorted(names)


def _delete_scope(s: dict) -> dict:
	"""Delete the rows of a `_demo_scope` in dependency order. Does not commit."""
	n = {}
	n["jobs"] = _kill("Scheduler Job", s["jobs"])
	n["connections"] = _kill("Scheduler Connection", s["connections"])
	n["bookings"] = _kill("Scheduler Booking", s["bookings"])
	n["assignment_rules"] = _kill("Scheduler Assignment Rule", s["rules"])  # before the event types and hosts they list
	n["event_types"] = _kill("Scheduler Event Type", s["events"])
	n["webhooks"] = _kill("Scheduler Webhook", s["webhooks"])
	n["teams"] = _kill("Scheduler Team", s["teams"])
	if s["hosts"]:
		frappe.db.set_value("Scheduler Host", {"name": ("in", s["hosts"])}, "default_schedule", None, update_modified=False)
	n["schedules"] = _kill("Scheduler Schedule", s["schedules"])
	n["hosts"] = _kill("Scheduler Host", s["hosts"])
	return n


def _wipe(*, delete_users: bool, reset_branding: bool) -> dict:
	"""Remove the demo rows in dependency order. Commits. The story invites (T-20) are deleted every time, users
	included; the four core users only when `delete_users` (remove)."""
	n = _delete_scope(_demo_scope())
	n["email_queue"] = _wipe_email_queue()
	story = [e for e in D.STORY_INVITES if e not in D.USER_EMAILS]
	n["story_invitations"] = _kill("User Invitation", frappe.get_all("User Invitation", filters={"email": ("in", story)}, pluck="name"))
	n["story_users"] = _kill("User", story)
	if delete_users:  # a reload clears the keys only once it has succeeded (_rebuild)
		n["provider_keys"] = _clear_provider_keys()
	if frappe.db.exists("Email Account", D.OUTBOX_ACCOUNT):
		frappe.delete_doc("Email Account", D.OUTBOX_ACCOUNT, force=True, ignore_permissions=True, delete_permanently=True)
		n["email_account"] = 1
	n["users"] = _kill("User", [e for e in D.USER_EMAILS]) if delete_users else 0
	if delete_users:
		_restore_zone()
		_edit_site_config(drop_keys=D.SITE_CONFIG_KEYS)
		if os.path.exists(D.WEBHOOK_SECRET_FILE):
			os.remove(D.WEBHOOK_SECRET_FILE)
		if reset_branding:
			_reset_branding_if_demo()
	frappe.db.commit()  # nosemgrep
	return n


def _clear_provider_keys() -> int:
	"""Put Google back to the honest first-run state (demo script step 24): no client ID or secret, Google Settings
	off. Test runs and rehearsals leave keys behind otherwise.
	The demo reset only runs on a site that allows demo data (`_guard`), and a load that fails never gets here."""
	n = 0
	g = frappe.get_doc("Google Settings")
	if g.client_id or g.get_password("client_secret", raise_exception=False) or g.enable:
		g.enable = 0
		g.client_id = ""
		g.client_secret = ""
		g.flags.ignore_permissions = True  # demo reset runs as Administrator
		g.save()
		n += 1
	app = frappe.db.get_value("Connected App", {"provider_name": "Benchpress Scheduler Gmail"}, "name")
	if app and frappe.db.get_value("Connected App", app, "client_id"):
		frappe.db.set_value("Connected App", app, "client_id", "")
		frappe.db.delete("__Auth", {"doctype": "Connected App", "name": app, "fieldname": "client_secret"})
		n += 1
	return n


def _wipe_email_queue() -> int:
	queued = set(
		frappe.get_all("Email Queue Recipient", filters={"recipient": ("like", f"%demo%@{D.DOMAIN}")}, pluck="parent")
	)
	queued |= set(_ids("Email Queue", {"sender": ("like", f"%demo%@{D.DOMAIN}")}))
	# mail to other invitees (a reviewer booked a demo event as x@example.com) for a booking that is gone now
	booking_mail = frappe.get_all(
		"Email Queue", filters={"reference_doctype": "Scheduler Booking"}, fields=["name", "reference_name"], limit_page_length=0
	)
	referenced = list({q.reference_name for q in booking_mail if q.reference_name})
	alive = set()
	for batch in create_batch(referenced, IN_BATCH):
		alive.update(frappe.get_all("Scheduler Booking", filters={"name": ("in", batch)}, pluck="name"))
	orphans = [q.name for q in booking_mail if q.reference_name and q.reference_name not in alive]
	for batch in create_batch(orphans, IN_BATCH):
		queued.update(
			frappe.get_all(
				"Email Queue Recipient", filters={"parent": ("in", batch), "recipient": ("like", f"%@{D.DOMAIN}")}, pluck="parent"
			)
		)
	for batch in create_batch(list(queued), IN_BATCH):
		for name in frappe.get_all("Email Queue", filters={"name": ("in", batch)}, pluck="name"):
			frappe.delete_doc("Email Queue", name, force=True, ignore_permissions=True, delete_permanently=True)
	return len(queued)


def _is_demo_logo(url) -> bool:
	return str(url or "").startswith(D.DEMO_LOGO_URL_PREFIXES)


def _branding_is_demo(doc) -> bool:
	"""Demo data, not a person's own: the name is the demo's (Benchpress), or starts with "Demo Co" (the earlier demo
	name and the one the story types),
	or nobody named it (empty or the default name) and the logo is a demo asset or an uploaded demo-logo* file.
	A record a person named otherwise is never touched, whatever its logo."""
	from benchpress_scheduler.setup.install import BRANDING_DEFAULTS

	name = (doc.organisation_name or "").strip()
	# exactly the demo name: "Benchpress Scheduler" is the factory default, not demo data
	if name == D.WORKSPACE_NAME or name.startswith(D.LEGACY_DEMO_NAME_PREFIX):
		return True
	return name in ("", BRANDING_DEFAULTS["organisation_name"]) and _is_demo_logo(doc.logo)


def _branding_untouched(doc) -> bool:
	"""Still the factory default: nobody gave it a name or an image (the Branding step is open)."""
	from benchpress_scheduler.setup.install import BRANDING_DEFAULTS

	name = (doc.organisation_name or "").strip()
	return name in ("", BRANDING_DEFAULTS["organisation_name"]) and not (doc.logo or doc.logo_dark or doc.favicon)


def _demo_logo_files() -> list[str]:
	"""File rows named demo-logo* that belong to Branding: attached to Scheduler Branding, or uploaded without a
	record (Branding uploads through Frappe's plain upload_file, which attaches nothing)."""
	pattern = D.DEMO_LOGO_FILE_PREFIX + "%"
	files = frappe.get_all(
		"File",
		filters={"file_name": ("like", pattern), "is_folder": 0},
		or_filters=[["attached_to_doctype", "=", "Scheduler Branding"], ["attached_to_doctype", "is", "not set"]],
		pluck="name",
	)
	return sorted(files)


def _reset_branding_if_demo() -> dict:
	"""Branding back to BRANDING_DEFAULTS (logos cleared) when it is demo data, and the demo-logo* uploads gone.
	Does nothing on a record a person named otherwise. Does not commit."""
	from benchpress_scheduler.setup.install import BRANDING_DEFAULTS

	doc = frappe.get_doc("Scheduler Branding")
	if not _branding_is_demo(doc):
		return {"branding": 0, "logo_files": 0}
	for k, v in BRANDING_DEFAULTS.items():
		doc.set(k, v)
	for k in ("logo", "logo_dark", "favicon"):
		if k not in BRANDING_DEFAULTS:
			doc.set(k, None)
	doc.save(ignore_permissions=True)
	files = _demo_logo_files()
	for name in files:
		frappe.delete_doc("File", name, force=True, ignore_permissions=True, delete_permanently=True)
	return {"branding": 1, "logo_files": len(files)}


# ------------------------------------------------------------------------------------------------ load
def _password() -> str | None:
	return os.environ.get(PASSWORD_ENV) or None


def _upsert_user(key: str) -> str:
	email, full, _slug, _zone, roles = D.USERS[key]
	pwd = _password()
	if frappe.db.exists("User", email):
		user = frappe.get_doc("User", email)
		have = {r.role for r in user.roles}
		missing = [r for r in roles if r not in have]
		avatar = D.AVATARS.get(key, "")
		changed = bool(missing) or not user.enabled or user.full_name != full or (avatar and user.user_image != avatar)
		if changed:
			user.enabled = 1
			user.first_name = full
			if avatar:
				user.user_image = avatar
			for r in missing:
				user.append("roles", {"role": r})
			user.flags.ignore_permissions = True
			user.flags.ignore_password_policy = True
			user.save()
		if pwd:
			_set_password(email, pwd)
		return email
	if not pwd:
		frappe.throw(
			frappe._("Set the environment variable {0} before the first load.").format(PASSWORD_ENV),
			frappe.ValidationError,
		)
	user = frappe.get_doc(
		{
			"doctype": "User",
			"email": email,
			"first_name": full,
			"send_welcome_email": 0,
			"enabled": 1,
			"new_password": pwd,
			"user_image": D.AVATARS.get(key, ""),
			"roles": [{"role": r} for r in roles],
		}
	)
	user.flags.ignore_permissions = True
	user.flags.ignore_password_policy = True
	user.insert()
	return email


def _stamp_last_login() -> None:
	"""The four core users have signed in before (an invented time: demo day minus 7 days, 09:00 UTC), so People
	shows them as signed in. Frappe stores it in the system time zone. Never touches `modified`."""
	from frappe.utils import convert_utc_to_system_timezone

	at = convert_utc_to_system_timezone(D.last_login_utc(datetime.now(UTC).date())).replace(tzinfo=None)
	for email in D.USER_EMAILS:
		if frappe.db.exists("User", email):
			frappe.db.set_value("User", email, "last_login", at, update_modified=False)


def _set_password(email: str, pwd: str) -> None:
	from frappe.utils.password import check_password, update_password

	try:
		check_password(email, pwd)
		return  # already right: do not touch it, nobody is signed out
	except frappe.AuthenticationError:
		pass
	update_password(email, pwd)


def _load_branding() -> None:
	doc = frappe.get_doc("Scheduler Branding")
	doc.organisation_name = D.WORKSPACE_NAME
	doc.short_name = D.WORKSPACE_NAME
	doc.logo = D.LOGO
	doc.logo_dark = D.LOGO_DARK
	doc.favicon = D.FAVICON
	doc.primary_color = D.BRAND_COLOR  # the blue of the Benchpress logo (owner, 12 Dec 2026)
	doc.accent_color = D.BRAND_ACCENT
	doc.email_footer_text = D.FOOTER
	doc.save(ignore_permissions=True)


def _load_outbox_account() -> None:
	if frappe.db.exists("Email Account", D.OUTBOX_ACCOUNT):
		return
	prev = frappe.flags.in_patch
	frappe.flags.in_patch = True  # skips the SMTP check (plan 6.1)
	try:
		frappe.get_doc(
			{
				"doctype": "Email Account",
				"email_account_name": D.OUTBOX_ACCOUNT,
				"email_id": D.OUTBOX_EMAIL,
				"enable_outgoing": 1,
				"default_outgoing": 1,
				**_outbox_smtp(),
				"always_use_account_email_id_as_sender": 1,
			}
		).insert(ignore_permissions=True)
	finally:
		frappe.flags.in_patch = prev


def _make_hosts_and_schedules() -> dict[str, str]:
	hosts = {}
	for key, (email, full, slug, zone, _roles) in D.USERS.items():
		host = frappe.get_doc(
			{"doctype": "Scheduler Host", "user": email, "slug": slug, "display_name": full, "timezone": zone, "is_demo": 1,
			 "photo": D.AVATARS.get(key, "")}
		).insert(ignore_permissions=True)
		hours = D.HOURS["host2"] if key == "host2" else D.HOURS["default"]
		frappe.get_doc(
			{
				"doctype": "Scheduler Schedule",
				"host": host.name,
				"title": "Working hours",
				"timezone": zone,
				"is_default": 1,
				"is_demo": 1,
				"hours": [{"weekday": d, "start_time": a, "end_time": b} for d in D.WEEKDAYS for a, b in hours],
			}
		).insert(ignore_permissions=True)
		hosts[key] = host.name
	return hosts


def _make_team(hosts: dict) -> str:
	t = D.TEAM
	return frappe.get_doc(
		{
			"doctype": "Scheduler Team",
			"title": t["title"],
			"slug": t["slug"],
			"is_demo": 1,
			"members": [{"host": hosts[k], "is_manager": 1 if k == t["manager"] else 0} for k in t["members"]],
		}
	).insert(ignore_permissions=True).name


def _make_events(hosts: dict, team: str) -> dict[str, str]:
	out = {}
	for key, spec in D.EVENT_TYPES.items():
		spec = dict(spec)
		owner = spec.pop("owner")
		rows = spec.pop("hosts", ())
		questions = spec.pop("questions", ())
		doc = {
			"doctype": "Scheduler Event Type",
			"is_demo": 1,
			"min_notice_minutes": 60,
			"window_days": 30,
			**spec,
			**({"owner_kind": "Team", "team": team} if owner == "team" else {"owner_kind": "Host", "host": hosts[owner]}),
			"hosts": [{"host": hosts[h], "role": role, "priority": "Medium", "weight": 100} for h, role in rows],
			"questions": [{**q, "options": "\n".join(q.get("options", ()))} for q in questions],
		}
		out[key] = frappe.get_doc(doc).insert(ignore_permissions=True).name
	return out


def _make_assignment_rules(hosts: dict, events: dict) -> int:
	"""The demo's assignment rules (plan §7, A-07: "Hardware questions"). New rows, so the rule's Round Robin
	pointer is empty, like the pointer of the event types `_make_events` has just made."""
	for spec in D.ASSIGNMENT_RULES:
		frappe.get_doc(
			{
				"doctype": "Scheduler Assignment Rule",
				"title": spec["title"],
				"disabled": 0,
				"priority": spec["priority"],
				"rule": spec["rule"],
				"event_types": [{"event_type": events[k]} for k in spec["event_types"]],
				"question_key": spec["question_key"],
				"answer_values": "\n".join(spec["answer_values"]),
				"days": [{"day": d} for d in spec["days"]],
				"hosts": [{"host": hosts[k]} for k in spec["hosts"]],
			}
		).insert(ignore_permissions=True)
	return len(D.ASSIGNMENT_RULES)


def _make_webhook() -> None:
	"""On a test site that allows local webhooks (developer mode and scheduler_allow_local_webhooks): an active
	subscription to the local example receiver. Elsewhere http and local addresses are refused, so the row points
	at a placeholder and is loaded switched off: real bookings made on a demo site are never posted anywhere until
	an admin enters their own receiver."""
	from benchpress_scheduler.integrations import ssrf

	local = ssrf.local_allowed()
	secret = secrets.token_urlsafe(32)
	frappe.get_doc(
		{
			"doctype": "Scheduler Webhook",
			"url": D.WEBHOOK_URL if local else D.WEBHOOK_PLACEHOLDER_URL,
			"scope": "Workspace",
			"is_active": 1 if local else 0,
			"paused_reason": None if local else "Demo placeholder. Enter your own receiver's https address, then switch it on.",
			"secret": secret,
			"events": [{"event": e} for e in ("booking.created", "booking.rescheduled", "booking.cancelled")],
		}
	).insert(ignore_permissions=True)
	if not local:
		return
	save_webhook_secret(secret)


def save_webhook_secret(secret: str) -> None:
	"""A fresh owner-only file. /tmp is shared: opening an existing path would follow a symlink another user planted
	and keep that file's owner, so the old file is removed first and the new one must not exist and not be a link."""
	path = D.WEBHOOK_SECRET_FILE
	try:
		if os.path.lexists(path):
			os.remove(path)
		file_descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
	except OSError as error:
		frappe.throw(f"The demo webhook secret file {path} could not be created ({type(error).__name__}). Remove it and load again.")
	with os.fdopen(file_descriptor, "w") as file:
		file.write(secret)


def _past_booking(event: str, host: str, n: int, back: int, zone: str, role: str, today) -> str:
	ev = frappe.get_doc("Scheduler Event Type", event)
	day = D.previous_working_day(today, back)
	start = D.local_to_utc(day, "10:00", zone)
	name, email = D.invitee(n)
	made = start - timedelta(days=2)
	doc = frappe.get_doc(
		{
			"doctype": "Scheduler Booking",
			"is_demo": 1,
			"event_type": event,
			"kind": ev.kind,
			"status": "Completed",
			"start_utc": start,
			"end_utc": start + timedelta(minutes=int(ev.duration_minutes)),
			"invitee_name": name,
			"invitee_email": email,
			"invitee_timezone": zone,
			"answers": "{}",
			"created_by": "Invitee",
			"created_at_utc": made,
			"location_type": ev.location_type,
			"hosts": [{"host": host, "role": role}],
		}
	).insert(ignore_permissions=True)
	history.add_entry(doc.name, "completed", at=start + timedelta(hours=1), changed=[("status", "Confirmed", "Completed")], from_start=start)
	return doc.name


def _engine_booking(event: str, start: datetime, n: int) -> object:
	name, email = D.invitee(n)
	return eng.create(
		event,
		start,
		name=name,
		email=email,
		tz="Europe/London",
		answers={},
		consent=True,
		idempotency_key=f"demo-key-{n:04d}-{secrets.token_hex(4)}",
	)


def _make_history(hosts: dict, events: dict, today) -> int:
	"""About 70 invented past bookings (data.history_plan) for the Reports page. Inserted directly, like the three
	past rows: the engine would refuse a start in the past. Nothing is queued (`in_demo_load`)."""
	ev_docs = {k: frappe.get_doc("Scheduler Event Type", v) for k, v in events.items()}
	n = 0
	for row in D.history_plan(today):
		ev = ev_docs[row["event"]]
		start = row["start"]
		end = start + timedelta(minutes=int(ev.duration_minutes))
		made = start - timedelta(days=row["lead_days"])
		host_user = D.USERS[row["hosts"][0][0]][0]
		entries = []
		doc = {
			"doctype": "Scheduler Booking",
			"is_demo": 1,
			"event_type": ev.name,
			"kind": ev.kind,
			"status": row["status"],
			"start_utc": start,
			"end_utc": end,
			"invitee_name": row["name"],
			"invitee_email": row["email"],
			"invitee_timezone": row["invitee_zone"],
			"answers": "{}",
			"created_by": "Invitee",
			"created_at_utc": made,
			"location_type": ev.location_type,
			"hosts": [{"host": hosts[k], "role": role} for k, role in row["hosts"]],
		}
		if row["status"] == "Cancelled":
			gone = made + timedelta(days=min(row["lead_days"], 2), hours=3)
			doc["cancel_reason"] = row["reason"]
			user = "Guest" if row["cancelled_by"] == "invitee" else host_user
			entries.append(("cancelled", user, gone, [("status", "Confirmed", "Cancelled")], row["reason"]))
		else:
			entries.append(("completed", "Administrator", end + timedelta(hours=1), [("status", "Confirmed", "Completed")], ""))
			if row["no_show"]:
				marked = end + timedelta(minutes=30)
				doc.update(no_show=1, no_show_marked_by=host_user, no_show_at_utc=marked)
				entries.append(("no_show_marked", host_user, marked, [("no_show", "0", "1")], ""))
		name = frappe.get_doc(doc).insert(ignore_permissions=True).name
		for action, user, at, changed, note in entries:
			history.add_entry(name, action, user=user, at=at, changed=changed, from_start=start, note=note)
		n += 1
	return n


def _make_bookings(hosts: dict, events: dict) -> dict:
	today = datetime.now(UTC).date()
	day = D.next_working_day(today)
	after = D.next_working_day(day)
	# three past Completed bookings, one per host (the only rows not made through the engine)
	_past_booking(events["intro"], hosts["host1"], 1, 2, "Asia/Kolkata", "Organizer", today)
	_past_booking(events["consult"], hosts["host2"], 2, 3, "Europe/London", "Organizer", today)
	_past_booking(events["support"], hosts["host3"], 3, 5, "America/New_York", "Assigned", today)
	made = []
	# host 2 at 11:00 London on the demo day: made on strategy-consult, then accepted
	res = _engine_booking(events["consult"], D.local_to_utc(day, "11:00", "Europe/London"), 4)
	eng.accept(res.booking.name, "host")
	made.append(res.booking.name)
	# webinar: three seats on the first slot of the demo day (09:00 in host 1's zone)
	first = D.local_to_utc(day, "09:00", D.USERS["host1"][3])
	for n in (5, 6, 7):
		made.append(_engine_booking(events["webinar"], first, n).booking.name)
	# one Pending request the working day after
	made.append(_engine_booking(events["consult"], D.local_to_utc(after, "15:00", "Europe/London"), 8).booking.name)
	for name in made:
		frappe.db.set_value("Scheduler Booking", name, "is_demo", 1, update_modified=False)
	past = _make_history(hosts, events, today)
	return {"demo_day": str(day), "pending_day": str(after), "booked": len(made), "history": past}


def _load(with_branding: bool) -> dict:
	frappe.flags.in_demo_load = True
	try:
		# mail is muted, unless a local mail catcher (Mailpit) is configured: then it goes there and only there
		_edit_site_config({"mute_emails": 0 if _mail_catcher() else 1, "scheduler_demo_mode": 1})
		_set_demo_zone()
		# a Branding nobody named (after first_run or default_branding) comes back too: `reset` restores the demo
		# state, where every required step is done; a name a person typed is kept unless `with_branding`
		if with_branding or _branding_untouched(frappe.get_doc("Scheduler Branding")):
			_load_branding()
		_load_outbox_account()
		for key in D.USERS:
			_upsert_user(key)
		_stamp_last_login()
		hosts = _make_hosts_and_schedules()
		team = _make_team(hosts)
		events = _make_events(hosts, team)
		_make_assignment_rules(hosts, events)
		_make_webhook()
		frappe.db.commit()  # nosemgrep
		info = _make_bookings(hosts, events)
		frappe.db.commit()  # nosemgrep
		return info
	finally:
		frappe.flags.in_demo_load = False


def _config_snapshot() -> dict:
	with open(_site_config_path()) as fh:
		conf = json.load(fh)
	return {k: conf[k] for k in D.SITE_CONFIG_KEYS if k in conf}


def _undo_site_effects(before: dict, had_outbox: bool) -> None:
	"""After a failed load: the site config keys and the outbox account as they were before it started."""
	frappe.db.rollback()
	if D.ZONE_BEFORE_KEY not in before:  # this load replaced the zone (it may have been committed): put it back
		_restore_zone()
	_edit_site_config(set_keys=before, drop_keys=tuple(k for k in D.SITE_CONFIG_KEYS if k not in before))
	if not had_outbox and frappe.db.exists("Email Account", D.OUTBOX_ACCOUNT):
		frappe.delete_doc("Email Account", D.OUTBOX_ACCOUNT, force=True, ignore_permissions=True, delete_permanently=True)
	frappe.db.commit()  # nosemgrep


def _rebuild(with_branding: bool) -> dict:
	"""Wipe and load again. Commits. On failure the site's mail settings are put back and the keys are kept."""
	_preflight()
	before = _config_snapshot()
	had_outbox = bool(frappe.db.exists("Email Account", D.OUTBOX_ACCOUNT))
	try:
		_wipe(delete_users=False, reset_branding=False)
		info = _load(with_branding)
	except Exception:
		_undo_site_effects(before, had_outbox)
		raise
	_clear_provider_keys()
	frappe.db.commit()  # nosemgrep
	return info


# ----------------------------------------------------------------------------------------- commands
def _as_administrator(fn):
	prev = frappe.session.user
	frappe.set_user("Administrator")
	try:
		return fn()
	except Exception:
		frappe.db.rollback()
		raise
	finally:
		frappe.set_user(prev)


def apply_identity() -> dict:
	"""Set the demo logo, mark and avatars on the demo records that already exist (no reset, no other change).

	    bench --site <site> execute benchpress_scheduler.demo.load.apply_identity

	Idempotent. `run` and `reset` set the same fields when they load (`_load_branding`, `_upsert_user`,
	`_make_hosts_and_schedules`). Branding is touched only while its logo is empty or one of the demo logos; names are never changed."""
	_guard()
	_require_staff()

	def work():
		done = {"branding": False, "users": 0, "hosts": 0}
		doc = frappe.get_doc("Scheduler Branding")
		old = doc.logo or ""
		if not old or old.startswith("/files/demo-logo") or old.startswith("/assets/benchpress_scheduler/demo/"):
			doc.logo, doc.logo_dark, doc.favicon = D.LOGO, D.LOGO_DARK, D.FAVICON
			doc.save(ignore_permissions=True)
			done["branding"] = True
		for key, (email, *_rest) in D.USERS.items():
			image = D.AVATARS.get(key)
			if not image:
				continue
			if frappe.db.exists("User", email):
				frappe.db.set_value("User", email, "user_image", image, update_modified=False)
				done["users"] += 1
			if frappe.db.exists("Scheduler Host", {"user": email}):
				frappe.db.set_value("Scheduler Host", {"user": email}, "photo", image, update_modified=False)
				done["hosts"] += 1
		frappe.db.commit()
		frappe.clear_cache()
		return done

	return _as_administrator(work)


def run(with_branding: bool = True) -> dict:
	"""Load everything in plan 6.1. Running it again gives the same single set (it replaces the app's
	demo rows and upserts the users)."""
	_guard()
	_require_staff()

	def go():
		info = _rebuild(bool(cint(with_branding)))
		info["site"] = frappe.local.site
		return info

	info = _as_administrator(go)
	print(f"demo data loaded on {info['site']}: demo day {info['demo_day']}, {info['booked']} bookings made by the engine, {info['history']} past bookings")
	return info


def remove() -> dict:
	"""Remove all demo data, including the demo users. A command-line tool only: it refuses to run inside
	a web request, because it would delete the caller."""
	if _in_web_request():
		frappe.throw(frappe._("Removing demo data is a command-line tool."), frappe.PermissionError)
	_guard()
	_require_staff()
	n = _as_administrator(lambda: _wipe(delete_users=True, reset_branding=True))
	print("demo data removed:", ", ".join(f"{k}={v}" for k, v in n.items() if v))
	return n


@frappe.whitelist(methods=["POST"])
def reset(with_branding: bool = False) -> dict:
	"""Remove the app's demo data, load it again, upsert (never delete) the demo users, clear rate limits.
	Keeps Branding unless `with_branding`. Nobody is signed out. System Manager only (SEC-02): a Scheduler Admin
	is the client's admin, and on a real site a reset would mute mail and clear the provider keys."""
	frappe.only_for(STAFF_ROLE)
	_guard()
	from benchpress_scheduler.demo import tools

	def go():
		info = _rebuild(bool(cint(with_branding)))
		info["rate_limits_cleared"] = tools.reset_rate_limits(quiet=True)
		return info

	info = _as_administrator(go)
	return {"demo_day": info["demo_day"], "bookings": info["booked"]}


# ------------------------------------------------------------------------------- story and first run (T-20)
def _cli_only(what: str) -> None:
	"""The T-20 helpers are command-line tools (not whitelisted). Refuse inside a web request all the same."""
	if _in_web_request():
		frappe.throw(frappe._("{0} is a command-line tool.").format(what), frappe.PermissionError)


def default_branding() -> dict:
	"""Branding back to the default so the admin's Branding step is open (the story state, plan §6.3).

	    bench --site <site> execute benchpress_scheduler.demo.load.default_branding

	Only when the record is demo data: the name is Benchpress or starts with "Demo Co", or the logo is a demo asset or a
	/files/demo-logo* upload. Then it also deletes the File rows named demo-logo* that belong to Branding.
	A record a person named otherwise is left exactly as it is. System Manager only, demo sites only."""
	_guard()
	_require_staff()
	_cli_only("Setting the demo branding back")

	def work():
		out = _reset_branding_if_demo()
		frappe.db.commit()  # nosemgrep
		return out

	out = _as_administrator(work)
	if out["branding"]:
		print(f"Branding set back to the default; {out['logo_files']} demo logo file(s) removed.")
	else:
		print("Nothing was changed. Branding is not demo data (its name is not the demo's).")
	return out


def first_run() -> dict:
	"""A workspace whose admin steps are open (the first-run state of plan §6.3, for the admin-first spec and T8).

	    bench --site <site> execute benchpress_scheduler.demo.load.first_run

	Removes every Scheduler Host row (Arjun Rao's own `demo-admin` row included: the People step counts any
	active host), every team and their event types, bookings, schedules and jobs, then runs `default_branding`.
	Keeps the users (Arjun Rao keeps its Scheduler Admin role), the "Demo outbox" account and `mute_emails`, so
	the Email step stays done. `reset` brings everything back. System Manager only, demo sites only."""
	_guard()
	_require_staff()
	_cli_only("The first-run state")

	def work():
		n = _delete_scope(_demo_scope(every_host=True))
		n.update(_reset_branding_if_demo())
		frappe.db.commit()  # nosemgrep
		return n

	n = _as_administrator(work)
	print("first-run state:", ", ".join(f"{k}={v}" for k, v in n.items() if v) or "nothing to remove")
	return n
