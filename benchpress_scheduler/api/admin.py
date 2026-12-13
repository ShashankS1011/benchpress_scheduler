"""Admin API (plan §3.4). Every method needs Scheduler Admin (System Manager and Administrator pass).

Only reads that join several doctypes in one round trip, and "make me a host", live here. Settings, Branding,
a host's switch and the assignment rules are read and saved through Frappe's REST (`frappe.client`): the
controllers check every field and name each wrong one. Hosts are invited with Frappe's User Invitation
(invites.py)."""

import frappe

from benchpress_scheduler.api import booking_reads as reads
from benchpress_scheduler.api._common import ADMIN_ROLE, HOST_ROLE, email_ready, invalid, require_role
from benchpress_scheduler.engine.slots import signed_in_users
from benchpress_scheduler.engine.validation import HOST_PHOTO_PREFIXES, is_site_file

# -- hosts ----------------------------------------------------------------------------------------------


def _host_dict(row, teams: list[str] | None = None, upcoming: dict | None = None, enabled: set | None = None) -> dict:
	"""`upcoming`: bookings still to come per host (R-08); `enabled`: users whose sign-in is on (R-07)."""
	if upcoming is None:
		upcoming = upcoming_by_host([row.name])
	if enabled is None:
		enabled = signed_in_users([row.user])
	return {
		"name": row.name,
		"user": row.user,
		"display_name": row.display_name,
		"slug": row.slug,
		"timezone": row.timezone,
		"photo": row.get("photo") if is_site_file(row.get("photo"), HOST_PHOTO_PREFIXES) else "",
		"is_active": 1 if row.is_active else 0,
		"user_enabled": 1 if row.user in enabled else 0,
		"upcoming": int(upcoming.get(row.name, 0)),
		"teams": teams or [],
	}


def upcoming_by_host(host_names: list[str]) -> dict[str, int]:
	"""Pending or confirmed bookings that have not ended, per host. They stay valid when the host is switched off.
	A short list reads each host's own rows; a long one the upcoming bookings once, then their host rows."""
	if not host_names:
		return {}
	from frappe.query_builder.functions import Count

	from benchpress_scheduler.api.host import FUTURE_STATUSES
	from benchpress_scheduler.engine.validation import utcnow

	filters = reads.Filters(statuses=FUTURE_STATUSES, ended_after=utcnow())
	wanted = tuple(host_names)
	hosts = wanted if len(wanted) <= reads.SHORT_LIST else None
	rows = reads.aggregate_by_host(None, None, filters, lambda booking: [Count("*").as_("bookings")], hosts=hosts)
	return {row.host: int(row.bookings) for row in rows if row.host in host_names}


def _teams_of(host_names: list[str]) -> dict[str, list[str]]:
	if not host_names:
		return {}
	members = frappe.get_list(
		"Scheduler Team Member",
		parent_doctype="Scheduler Team",
		filters={"host": ("in", host_names), "parenttype": "Scheduler Team"},
		fields=["parent", "host"],
		limit=10000,
	)
	titles = {
		t.name: t.title
		for t in frappe.get_list("Scheduler Team", filters={"name": ("in", list({m.parent for m in members}) or [""])}, fields=["name", "title"], limit=1000)
	}
	out: dict[str, list[str]] = {}
	for m in members:
		if m.parent in titles:
			out.setdefault(m.host, []).append(titles[m.parent])
	return {h: sorted(t) for h, t in out.items()}


@frappe.whitelist(methods=["GET"])
def list_hosts():
	require_role(ADMIN_ROLE)
	rows = frappe.get_list(
		"Scheduler Host",
		fields=["name", "user", "display_name", "slug", "timezone", "is_active", "photo"],
		order_by="display_name asc",
		limit=reads.LIST_CAP,
	)
	teams = _teams_of([r.name for r in rows])
	upcoming = upcoming_by_host([r.name for r in rows])
	enabled = signed_in_users([r.user for r in rows])
	return [_host_dict(r, teams.get(r.name), upcoming, enabled) for r in rows]


@frappe.whitelist(methods=["POST"])
def make_me_host():
	"""Give the signed-in admin a host profile of their own, so they can take bookings too (Settings, "Make me a
	host"). Name from their user, link name made unique, time zone from the workspace default; adds the Scheduler
	Host role. The built-in Administrator is refused: a shared account with no real mailbox must not take bookings."""
	require_role(ADMIN_ROLE)
	user = frappe.session.user
	if user == "Administrator":
		invalid(frappe._("The Administrator account cannot take bookings. Invite yourself from People with your own email address."))
	if frappe.db.exists("Scheduler Host", {"user": user}):
		invalid(frappe._("You already have a host profile."))
	from benchpress_scheduler.invites import add_host

	account = frappe.get_doc("User", user)
	host = add_host(account)
	if HOST_ROLE not in frappe.get_roles(user):
		account.flags.ignore_permissions = True  # a Scheduler Admin is not a System Manager (plan 8.2); only this role
		account.add_roles(HOST_ROLE)
	return _host_dict(host)


# -- health ---------------------------------------------------------------------------------------------


@frappe.whitelist(methods=["GET"])
def get_health():
	"""What is broken on this site (jobs/health.py): mail, the Frappe scheduler, calendar connections, job counts,
	and the address used in mailed links (`host_name`)."""
	require_role(ADMIN_ROLE)
	from benchpress_scheduler.jobs import health

	job = "Scheduler Job"
	return {
		"email_ready": email_ready(),
		"scheduler_enabled": health.scheduler_enabled(),
		"scheduler_paused": health.scheduler_paused(),
		"jobs_stalled": health.jobs_stalled(),
		"mail_failed_7d": health.failed_mail(),
		"mail_waiting": health.waiting_mail(),
		"calendars_to_reconnect": health.calendars_to_reconnect(),
		"queued_jobs": frappe.db.count(job, {"status": ("in", ["Queued", "Retrying", "Running"])}),
		"failed_jobs_24h": frappe.db.count(
			job, {"status": ("in", ["Failed", "Dead"]), "modified": (">=", frappe.utils.add_to_date(None, hours=-24))}
		),
		"demo_mode": bool(frappe.conf.get("scheduler_demo_mode")),
		**health.link_address(),
	}


# -- invite states (plan §3.2; T-06 contract, T-19 computes them) ------------------------------------------


@frappe.whitelist(methods=["GET"])
def list_invite_states():
	"""One row per Scheduler Host, keyed by the `name` of `list_hosts`: signed in yet, when invited, can resend, and
	the pending User Invitation to resend (invites.py)."""
	require_role(ADMIN_ROLE)
	from benchpress_scheduler.api import _setup

	return _setup.invite_states()


# -- assignment rules (docs/assignment-rules/40-plan.md §5, 44-ux.md §1, §2, §4, §10; ticket A-03) -----------
#
# The rule doctype (Scheduler Assignment Rule) checks every field and words its errors (44-ux §2.2), so a save,
# a switch and a delete go through Frappe's REST and the refusal carries `data.fields = {key: message}`
# (`hosts.<i>` names one host row, from 0). The engine (engine/assign.py) is the only reader at booking time.

RULE = "Scheduler Assignment Rule"
RULE_CHILDREN = (
	# (doctype, parentfield, value field)
	("Scheduler Assignment Rule Event Type", "event_types", "event_type"),
	("Scheduler Assignment Rule Day", "days", "day"),
	("Scheduler Assignment Rule Host", "hosts", "host"),
)
RULE_QUESTION_TYPES = ("dropdown", "radio", "checkboxes", "short text", "long text")  # 44-ux §2.2 row 3


def _rule_module():
	from benchpress_scheduler.benchpress_scheduler.doctype.scheduler_assignment_rule import scheduler_assignment_rule

	return scheduler_assignment_rule


def _options(text) -> list[str]:
	return [o.strip() for o in str(text or "").split("\n") if o.strip()]


def _children(names: list[str]) -> dict[str, dict[str, list]]:
	"""{parentfield: {rule name: [values in row order]}} for the rules `names`."""
	out: dict[str, dict[str, list]] = {field: {} for _dt, field, _v in RULE_CHILDREN}
	if not names:
		return out
	for doctype, field, value in RULE_CHILDREN:
		for row in frappe.get_all(
			doctype,
			filters={"parenttype": RULE, "parentfield": field, "parent": ("in", names)},
			fields=["parent", value],
			order_by="idx asc",
			limit=100000,
		):
			if row.get(value):
				out[field].setdefault(row.parent, []).append(row.get(value))
	return out


def _rule_rows(names: list[str] | None = None) -> list[dict]:
	"""The list rows of 44-ux §1.2 and §10 item 1, in the order the engine checks the rules: priority high to
	low, then title A to Z. Hosts by display name only (no email)."""
	filters = {"name": ("in", names)} if names is not None else {}
	if names is not None and not names:
		return []
	rules = frappe.get_all(
		RULE,
		filters=filters,
		fields=["name", "title", "disabled", "priority", "rule", "question_key", "answer_values", "last_host"],
		limit=1000,
	)
	found = [r.name for r in rules]
	kids = _children(found)
	event_names = sorted({e for rows in kids["event_types"].values() for e in rows})
	events = {
		e.name: e
		for e in frappe.get_all(
			"Scheduler Event Type",
			filters={"name": ("in", event_names or ["~"])},
			fields=["name", "title", "kind", "is_active"],
		)
	}
	keys = sorted({(r.question_key or "").strip().lower() for r in rules if r.question_key})
	questions: dict[tuple, dict] = {}
	if keys and event_names:
		for q in frappe.get_all(
			"Scheduler Event Question",
			filters={"parenttype": "Scheduler Event Type", "parent": ("in", event_names), "key": ("in", keys)},
			fields=["parent", "key", "label", "type"],
		):
			questions[(q.parent, q.key)] = q
	host_names = {h for rows in kids["hosts"].values() for h in rows} | {r.last_host for r in rules if r.last_host}
	labels = dict(
		frappe.get_all(
			"Scheduler Host",
			filters={"name": ("in", sorted(host_names) or ["~"])},
			fields=["name", "display_name"],
			as_list=True,
		)
	)
	from benchpress_scheduler.api.host import _host_photos

	photos = _host_photos(host_names)  # DR1-08: the rule editor's host list shows each host's picture
	weekdays = _rule_module().WEEKDAYS
	out = []
	for r in rules:
		listed = kids["event_types"].get(r.name, [])
		key = (r.question_key or "").strip().lower()
		question = next((questions[(e, key)] for e in listed if (e, key) in questions), None) if key else None
		days = [d for d in weekdays if d in set(kids["days"].get(r.name, []))]
		out.append(
			{
				"name": r.name,
				"title": r.title or "",
				"enabled": 0 if r.disabled else 1,
				"priority": int(r.priority or 0),
				"rule": r.rule or "",
				"event_types": [
					{
						"name": e,
						"title": events[e].title if e in events else "",
						"kind": events[e].kind if e in events else "",
						"is_active": 1 if e in events and events[e].is_active else 0,
					}
					for e in listed
				],
				"question_key": key,
				"question_label": (question.label or "") if question else "",
				"question_type": (question.type or "") if question else "",
				"answer_values": _options(r.answer_values),
				"days": days,
				"hosts": [
					{"host": h, "display_name": labels.get(h, ""), "photo": photos.get(h, "")}
					for h in kids["hosts"].get(r.name, [])
				],
				"last_host": r.last_host or "",
				"last_host_name": labels.get(r.last_host, "") if r.last_host else "",
			}
		)
	out.sort(key=lambda row: (-row["priority"], row["title"].casefold(), row["name"]))
	return out


@frappe.whitelist(methods=["GET"])
def list_assignment_rules():
	"""Every assignment rule, in the order the engine checks them (44-ux §1.2)."""
	require_role(ADMIN_ROLE)
	return _rule_rows()


@frappe.whitelist(methods=["GET"])
def get_assignment_rule_options():
	"""What the rule dialog can offer (44-ux §2.2, §10 item 1): the workspace time zone, and every round robin
	event type in title order with its team, its booking questions a rule can match on (choices as a list) and
	its rotating hosts in turn order."""
	require_role(ADMIN_ROLE)
	from benchpress_scheduler.engine.assign import workspace_zone

	mod = _rule_module()
	events = frappe.get_all(
		"Scheduler Event Type",
		filters={"kind": "Round robin"},
		fields=["name", "title", "team", "is_active", "assignment_method"],
		order_by="title asc",
		limit=reads.LIST_CAP,
	)
	names = [e.name for e in events] or ["~"]
	teams = dict(
		frappe.get_all(
			"Scheduler Team",
			filters={"name": ("in", sorted({e.team for e in events if e.team}) or ["~"])},
			fields=["name", "title"],
			as_list=True,
		)
	)
	questions: dict[str, list] = {}
	for q in frappe.get_all(
		"Scheduler Event Question",
		filters={"parenttype": "Scheduler Event Type", "parent": ("in", names), "type": ("in", RULE_QUESTION_TYPES)},
		fields=["parent", "key", "label", "type", "options"],
		order_by="idx asc",
	):
		questions.setdefault(q.parent, []).append(
			{
				"key": q.key,
				"label": q.label or "",
				"type": q.type,
				"options": _options(q.options) if q.type in mod.CHOICE_TYPES else [],
			}
		)
	rotating: dict[str, list] = {}
	for h in frappe.get_all(
		"Scheduler Event Host",
		filters={"parenttype": "Scheduler Event Type", "parent": ("in", names), "role": "Rotating"},
		fields=["parent", "host"],
		order_by="idx asc",
	):
		rotating.setdefault(h.parent, []).append(h.host)
	labels = dict(
		frappe.get_all(
			"Scheduler Host",
			filters={"name": ("in", sorted({h for rows in rotating.values() for h in rows}) or ["~"])},
			fields=["name", "display_name"],
			as_list=True,
		)
	)
	from benchpress_scheduler.api.host import _host_photos

	photos = _host_photos(h for rows in rotating.values() for h in rows)  # DR1-08
	return {
		"time_zone": workspace_zone(),
		"methods": list(mod.METHODS),
		"days": list(mod.WEEKDAYS),
		"priority_min": mod.PRIORITY_MIN,
		"priority_max": mod.PRIORITY_MAX,
		"event_types": [
			{
				"name": e.name,
				"title": e.title or "",
				"team": e.team or "",
				"team_title": teams.get(e.team, "") if e.team else "",
				"is_active": 1 if e.is_active else 0,
				"assignment_method": e.assignment_method or "Round Robin",
				"questions": questions.get(e.name, []),
				"hosts": [
					{"host": h, "display_name": labels.get(h, ""), "photo": photos.get(h, "")}
					for h in dict.fromkeys(rotating.get(e.name, []))
				],
			}
			for e in events
		],
	}
