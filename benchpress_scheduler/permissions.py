"""permission_query_conditions and has_permission hooks for the doctypes a host is narrowed on (plan §2.4).

The doctypes only admins use (Settings, Branding, Integration Settings, Connection, Job, Webhook) have no hook:
their DocType permission rows already decide, which is what a hook that answers "" or True did.

How Frappe reads these (frappe/permissions.py has_controller_permissions): a has_permission hook can
only DENY. It must return True to leave the decision to the DocType permissions; None or False
denies. A hook is called with the document being judged, so on create and write it sees the NEW
values; for an existing document the saved values are read again from the database here, so a
host cannot edit their way into someone else's rows.

Hosts (role Scheduler Host without Scheduler Admin or System Manager) are narrowed to "own" and
"team" rows. Administrator, System Manager and Scheduler Admin are not narrowed.
"""

import frappe

ADMINS = {"System Manager", "Scheduler Admin"}
APP_ROLES = ("Scheduler Admin", "Scheduler Host", "System Manager")
READ_LIKE = {"read", "select", "print", "email", "export", "report", "share"}


# -- helpers --------------------------------------------------------------------------------------


def _user(user):
	return user or frappe.session.user


def _unrestricted(user) -> bool:
	return user == "Administrator" or bool(set(frappe.get_roles(user)) & ADMINS)


@frappe.request_cache
def _my_host(user):
	return frappe.db.get_value("Scheduler Host", {"user": user}, "name")


def _is_new(doc) -> bool:
	return bool(doc.is_new() if hasattr(doc, "is_new") else doc.get("__islocal"))


@frappe.request_cache
def _my_teams(host, managers_only=False) -> tuple[str, ...]:
	"""A tuple: the request cache hands every caller the same object."""
	if not host:
		return ()
	filters = {"host": host, "parenttype": "Scheduler Team"}
	if managers_only:
		filters["is_manager"] = 1
	return tuple(frappe.get_all("Scheduler Team Member", filters=filters, pluck="parent"))


def reset_reach_cache(doc=None, method=None):
	"""doc_events of Scheduler Host and Scheduler Team: a host or a membership changed in this request, so the
	request cache of `_my_host` and `_my_teams` is out of date. It is dropped again if the change is rolled back
	(the pattern of frappe.clear_document_cache), so a membership that never landed is not kept either."""
	remove_reach_cache()
	frappe.db.after_rollback.add(remove_reach_cache)


def remove_reach_cache():
	cache = getattr(frappe.local, "request_cache", None)
	if cache is not None:
		cache.pop(_my_host.__wrapped__, None)
		cache.pop(_my_teams.__wrapped__, None)


def _in_list(values) -> str:
	return ", ".join(frappe.db.escape(v) for v in values) or "''"


def _saved(doc, fields):
	"""Saved values of an existing document, or None for a new one."""
	if _is_new(doc) or not doc.get("name"):
		return None
	return frappe.db.get_value(doc.doctype, doc.name, fields, as_dict=True)


def _event_scope_ok(row, host, managed) -> bool:
	if row.get("owner_kind") == "Host":
		return bool(host) and row.get("host") == host
	if row.get("owner_kind") == "Team":
		return row.get("team") in managed
	return False


# -- Scheduler Host: read all active, write own -------------------------------------------------


def host_query(user=None, **kwargs):
	user = _user(user)
	if _unrestricted(user):
		return ""
	return f"(`tabScheduler Host`.`is_active` = 1 or `tabScheduler Host`.`user` = {frappe.db.escape(user)})"


def host_permission(doc=None, ptype=None, user=None, **kwargs):
	user = _user(user)
	if _unrestricted(user):
		return True
	if ptype in READ_LIKE:
		return bool(doc.get("is_active")) or doc.get("user") == user
	if ptype != "write" or _is_new(doc):
		return False
	# the saved owner decides; `user` and `is_active` sit at higher permission levels, so Frappe silently keeps their
	# stored values when a host sends others (no error)
	saved = _saved(doc, ["user"])
	return bool(saved) and saved.user == user


# -- Scheduler Schedule: own host only ------------------------------------------------------------


def schedule_query(user=None, **kwargs):
	user = _user(user)
	if _unrestricted(user):
		return ""
	host = _my_host(user)
	return f"`tabScheduler Schedule`.`host` = {frappe.db.escape(host)}" if host else "1=0"


def schedule_permission(doc=None, ptype=None, user=None, **kwargs):
	user = _user(user)
	if _unrestricted(user):
		return True
	host = _my_host(user)
	if not host or doc.get("host") != host:
		return False
	saved = _saved(doc, ["host"])
	return saved is None or saved.host == host


# -- Scheduler Team: members read, managers write -------------------------------------------------


def team_query(user=None, **kwargs):
	user = _user(user)
	if _unrestricted(user):
		return ""
	teams = _my_teams(_my_host(user))
	return f"`tabScheduler Team`.`name` in ({_in_list(teams)})" if teams else "1=0"


def team_permission(doc=None, ptype=None, user=None, **kwargs):
	user = _user(user)
	if _unrestricted(user):
		return True
	host = _my_host(user)
	if ptype in READ_LIKE:
		return doc.get("name") in _my_teams(host)
	if ptype != "write" or _is_new(doc):
		return False
	return doc.get("name") in _my_teams(host, managers_only=True)


# -- Scheduler Event Type: own, managed team (write), member team (read) ------------------------


def event_type_query(user=None, **kwargs):
	user = _user(user)
	if _unrestricted(user):
		return ""
	host = _my_host(user)
	if not host:
		return "1=0"
	teams = _my_teams(host)
	parts = [f"`tabScheduler Event Type`.`host` = {frappe.db.escape(host)}"]
	if teams:
		parts.append(f"`tabScheduler Event Type`.`team` in ({_in_list(teams)})")
	return "(" + " or ".join(parts) + ")"


def event_type_permission(doc=None, ptype=None, user=None, **kwargs):
	user = _user(user)
	if _unrestricted(user):
		return True
	host = _my_host(user)
	if not host:
		return False
	if ptype in READ_LIKE:
		if doc.get("owner_kind") == "Host":
			return doc.get("host") == host
		return doc.get("team") in _my_teams(host)
	managed = _my_teams(host, managers_only=True)
	# the new values must be in scope, and so must the saved ones
	if not _event_scope_ok(doc, host, managed):
		return False
	saved = _saved(doc, ["owner_kind", "host", "team"])
	return saved is None or _event_scope_ok(saved, host, managed)


# -- Scheduler Booking: read only; own, attended, team if manager --------------------------------


def booking_reach(user=None) -> dict | None:
	"""Who may read which booking, as data: None when the user is not narrowed, else ``{"me": host or None,
	"events": event types of the teams they manage}``. A host reads the bookings they are on, a team manager also
	every booking of those event types. The one statement of the rule: `booking_query` and `booking_permission`
	render it for Frappe, `api/booking_reads` as indexed branches."""
	user = _user(user)
	if _unrestricted(user):
		return None
	host = _my_host(user)
	if not host:
		return {"me": None, "events": ()}
	managed = _my_teams(host, managers_only=True)
	events = ()
	if managed:
		events = tuple(sorted(frappe.get_all("Scheduler Event Type", filters={"team": ("in", managed)}, pluck="name")))
	return {"me": host, "events": events}


def booking_query(user=None, **kwargs):
	reach = booking_reach(user)
	if reach is None:
		return ""
	if not reach["me"]:
		return "1=0"
	parts = [
		"exists (select 1 from `tabScheduler Booking Host` bh where bh.`parent` = `tabScheduler Booking`.`name` "
		f"and bh.`parenttype` = 'Scheduler Booking' and bh.`host` = {frappe.db.escape(reach['me'])})"
	]
	if reach["events"]:
		parts.append(f"`tabScheduler Booking`.`event_type` in ({_in_list(reach['events'])})")
	return "(" + " or ".join(parts) + ")"


def booking_permission(doc=None, ptype=None, user=None, **kwargs):
	reach = booking_reach(user)
	if reach is None:
		return True
	if ptype not in READ_LIKE or not reach["me"] or _is_new(doc):
		return False
	if doc.get("event_type") in reach["events"]:
		return True
	return bool(
		frappe.db.exists(
			"Scheduler Booking Host", {"parent": doc.get("name"), "parenttype": "Scheduler Booking", "host": reach["me"]}
		)
	)


def has_app_permission() -> bool:
	"""Show Scheduler on the apps screen for Scheduler Admin, Scheduler Host and System Manager."""
	return bool(set(APP_ROLES) & set(frappe.get_roles()))
