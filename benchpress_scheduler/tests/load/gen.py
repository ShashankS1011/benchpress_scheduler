"""Deterministic data generator for the scale test (docs/qa/scale-test-plan.md).

    bench --site schedload.localhost execute benchpress_scheduler.tests.load.gen.run --kwargs '{"size": "small"}'

Two parts:

1. Reference data through the real documents (`doc.insert`, so every validation and hook runs): users and hosts,
   one weekly schedule per host (Mon to Fri 08:00 to 18:00 in the host's zone), teams, event types (one-on-one,
   group, team round robin and collective, some with booking questions and reminders), assignment rules (by event
   type, by answer, by weekday; Round Robin and Load Balancing) and the fixtures the benchmarks use.
   One exception, on purpose: `lt-rr50` is a round robin type with 50 rotating hosts. The app allows 20
   (`scheduler_event_type.py` MAX_HOSTS); the extra 30 host rows are written by SQL to measure what 50 would cost.
2. Bookings in batches of raw multi-row INSERTs (bookings, host rows, history, reminders, jobs), one transaction per
   batch, the resource watch between batches. Every column the documents write is filled the way the engine fills it
   (lock_key, booking_start_utc, token hash, idempotency key, ics uid, session key, ...), so the app reads the rows
   normally.

Shape of a booking: host chosen with weight rank^-0.35 (the busiest host has about 0.7 % of all bookings), then one
of the host's event types (own 65 %, team round robin 30 %, collective 3 %, group 2 %). Its start is the host's next
cell in a fixed permutation of their working-hour grid (30 minute cells, Mon to Fri 08:00 to 18:00 local, from 24
months back to 3 months ahead), so a host's own bookings never overlap. Status follows the start: past ones are
Completed (80 %, 3 % of them no-shows), Cancelled (12 %), Expired or Declined (types that need confirmation), the
rest Cancelled; future ones Confirmed, Pending (types that need confirmation) or Cancelled. Active rows never share a
(host, start) lock key. Jobs (the activity log) are written for a sample of the bookings created in the last
JOB_DAYS (120) days, sized to the jobs target, with mail mostly Sent, calendar and CRM Skipped, a few Failed and
Dead; with the default 7-day retention most of them are what the daily purge must remove.

Resumable: the state file (sites/<site>/loadtest/gen_state.json) holds the seed, the sizes, the generation `now`
and the batches done. A batch is one transaction, and each batch has its own random stream, so a rerun continues
where the last one stopped; per-host cursors are rebuilt from the host rows in the database. Raising `bookings`
(100k, then 1M) on the same reference data continues the same streams.
"""

from __future__ import annotations

import bisect
import hashlib
import json
import math
import random
import time
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import frappe

from benchpress_scheduler.engine import history
from benchpress_scheduler.tests.load.common import (
	DOMAIN,
	INVITEE_DOMAIN,
	PREFIX,
	Watch,
	db_size_mb,
	exact_counts,
	guard,
	no_enqueue,
	read_json,
	table_sizes,
	utcnow,
	write_json,
)

SIZES = {
	"small": {"hosts": 50, "teams": 5, "event_types": 120, "rules": 10, "bookings": 20_000, "jobs": 10_000},
	"mid": {"hosts": 1000, "teams": 50, "event_types": 2000, "rules": 100, "bookings": 100_000, "jobs": 50_000},
	"full": {"hosts": 1000, "teams": 50, "event_types": 2000, "rules": 100, "bookings": 1_000_000, "jobs": 500_000},
}
ZONES = (
	"Asia/Kolkata",
	"Asia/Kolkata",
	"Europe/Berlin",
	"Europe/London",
	"America/New_York",
	"America/Los_Angeles",
	"Asia/Singapore",
	"Australia/Sydney",
	"America/Sao_Paulo",
	"UTC",
)
INVITEE_ZONES = ("Asia/Kolkata", "Europe/Berlin", "America/New_York", "UTC", "Asia/Dubai")
WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
TOPICS = ("Sales", "Support", "Billing", "Partnership")
CELLS_PER_DAY = 20  # 08:00 to 18:00 in 30 minute cells
CELLS_PER_WEEK = CELLS_PER_DAY * 5
PAST_DAYS, FUTURE_DAYS = 730, 90
WEIGHT_EXP = 0.35
JOB_DAYS = 120  # the activity log reaches back this far: longer than the longest retention an admin can set (90)
ROT_HOSTS = 10
BENCH_TEAM_MAX = 50
STATE = "gen_state"
BOOKING, BH, HIST, REM, JOB = (
	"Scheduler Booking",
	"Scheduler Booking Host",
	"Version",  # the booking history (engine/history.py)
	"Scheduler Booking Reminder",
	"Scheduler Job",
)

BOOKING_FIELDS = (
	"name", "creation", "modified", "modified_by", "owner", "docstatus", "idx",
	"booking_uid", "event_type", "kind", "status", "start_utc", "end_utc", "session_key", "created_by",
	"created_at_utc", "assignment_rule", "assignment_rule_title", "assignment_method", "is_demo", "invitee_name",
	"invitee_email", "invitee_timezone", "answers", "consent_at_utc", "consent_text", "cancel_reason", "no_show",
	"no_show_marked_by", "no_show_at_utc", "sequence", "ics_uid", "manage_token_hash", "token_expires_utc",
	"idempotency_key", "reschedule_key", "prev_token_hash", "prev_token_until_utc", "expires_at_utc",
	"buffer_before_min", "buffer_after_min", "location_type", "location_text", "join_url", "conference_state", "external",
)  # fmt: skip
CHILD_STD = ("name", "creation", "modified", "modified_by", "owner", "docstatus", "idx", "parent", "parenttype", "parentfield")
BH_FIELDS = (*CHILD_STD, "host", "role", "lock_key", "booking_start_utc", "calendar_provider", "calendar_event_id")
HIST_FIELDS = ("name", "creation", "modified", "modified_by", "owner", "docstatus", "idx", "ref_doctype", "docname", "data")
REM_FIELDS = (*CHILD_STD, "recipient", "due_at_utc", "sent_at_utc")
JOB_FIELDS = (
	"name", "creation", "modified", "modified_by", "owner", "docstatus", "idx",
	"kind", "provider", "action", "status", "booking", "booking_uid", "host", "webhook", "idempotency_key", "reason",
	"attempts", "next_try_at_utc", "response_code", "response_excerpt", "payload", "handoff",
)  # fmt: skip
ACTIVE = ("Pending", "Confirmed")


def log(msg: str) -> None:
	print(f"[gen {datetime.now():%H:%M:%S}] {msg}", flush=True)


# ------------------------------------------------------------------------------------------------- entry
def run(
	size: str = "small",
	seed: int = 42,
	batch: int = 5000,
	pause: float = 0.3,
	max_batches: int | None = None,
	**overrides,
) -> dict:
	"""Build (or continue building) the data set. `overrides` replace any value of SIZES[size] (hosts, teams,
	event_types, rules, bookings, jobs). `max_batches` stops after that many booking batches (to split a long run)."""
	guard()
	frappe.set_user("Administrator")
	cfg = {**SIZES[size], **{k: int(v) for k, v in overrides.items() if k in SIZES["full"]}}
	state = read_json(STATE) or {}
	if state:
		for key in ("seed", "hosts", "teams", "event_types", "rules"):
			want = seed if key == "seed" else cfg[key]
			if state.get(key) != want:
				raise RuntimeError(f"gen_state has {key}={state.get(key)}, this run asks {want}: use a fresh site")
	else:
		state = {"seed": seed, **{k: cfg[k] for k in ("hosts", "teams", "event_types", "rules")}, "now": utcnow().isoformat()}
	state["bookings_target"], state["jobs_target"], state["batch"] = cfg["bookings"], cfg["jobs"], batch
	watch = Watch()
	t0 = time.monotonic()
	with no_enqueue():
		if not state.get("setup_done"):
			t = time.monotonic()
			state["fixtures"] = setup(cfg, seed, watch)
			state["setup_done"] = True
			state["setup_seconds"] = round(time.monotonic() - t, 1)
			write_json(STATE, state)
		gen_bookings(state, watch, pause, max_batches)
	write_json(STATE, state)
	t = time.monotonic()
	for tab in (BOOKING, BH, HIST, REM, JOB):
		frappe.db.sql(f"analyze table `tab{tab}`")
	summary = {
		"size": size,
		"cfg": cfg,
		"seconds_this_run": round(time.monotonic() - t0, 1),
		"analyze_seconds": round(time.monotonic() - t, 1),
		"batches_done": state.get("batches_done", 0),
		"counts": exact_counts(),
		"db_size_mb": db_size_mb(),
		"tables": table_sizes()[:15],
		"watch": watch.summary(),
		"booking_seconds_total": state.get("booking_seconds"),
		"setup_seconds": state.get("setup_seconds"),
	}
	write_json(f"gen_summary_{size}", summary)
	log(json.dumps({k: summary[k] for k in ("counts", "db_size_mb", "seconds_this_run", "watch")}, default=str))
	return summary


# --------------------------------------------------------------------------------------------- reference data
def _user(email: str, first: str, roles: list[str]) -> str:
	if frappe.db.exists("User", email):
		return email
	doc = frappe.get_doc(
		{"doctype": "User", "email": email, "first_name": first, "send_welcome_email": 0, "enabled": 1, "roles": [{"role": r} for r in roles]}
	)
	doc.flags.ignore_permissions = True
	doc.insert()
	return email


def _insert(data: dict):
	return frappe.get_doc(data).insert(ignore_permissions=True)


def host_slug(i: int) -> str:
	return f"{PREFIX}-h{i:04d}"


def setup(cfg: dict, seed: int, watch: Watch) -> dict:
	"""Users, hosts, schedules, teams, event types, assignment rules, fixtures. Returns the fixture names."""
	rnd = random.Random(f"{seed}:setup")
	n_hosts = cfg["hosts"]
	t = time.monotonic()
	admin = _user(f"{PREFIX}.admin@{DOMAIN}", "Load Admin", ["Scheduler Admin"])
	hosts: list[str] = []
	rot_from = n_hosts - ROT_HOSTS + 1
	for i in range(1, n_hosts + 1):
		email = _user(f"{PREFIX}.h{i:04d}@{DOMAIN}", f"Load Host {i}", ["Scheduler Host"])
		zone = "UTC" if i >= rot_from else rnd.choice(ZONES)
		name = frappe.db.get_value("Scheduler Host", {"slug": host_slug(i)}, "name")
		if not name:
			h = _insert({"doctype": "Scheduler Host", "user": email, "slug": host_slug(i), "display_name": f"Load Host {i:04d}", "timezone": zone})
			name = h.name
			hours = [{"weekday": d, "start_time": "08:00:00", "end_time": "18:00:00"} for d in WEEKDAYS[:5]]
			_insert({"doctype": "Scheduler Schedule", "host": name, "title": "Working hours", "timezone": zone, "is_default": 1, "hours": hours})
		hosts.append(name)
		if i % 50 == 0:
			frappe.db.commit()  # nosemgrep
			watch.check(f"hosts {i}")
			log(f"hosts {i}/{n_hosts} ({time.monotonic() - t:.0f} s)")
	frappe.db.commit()  # nosemgrep
	log(f"hosts done in {time.monotonic() - t:.0f} s")

	# teams: the bench team (up to 50 busiest hosts, host 2 manages it), the rotation team (10 lightest hosts, all
	# in UTC), the rest random with 5 to 50 members
	bench_members = hosts[: min(BENCH_TEAM_MAX, n_hosts)]
	rot_members = hosts[-ROT_HOSTS:]
	teams = {}
	teams["bench"] = _insert(
		{"doctype": "Scheduler Team", "title": "LT Bench team", "slug": f"{PREFIX}-bench",
		 "members": [{"host": h, "is_manager": 1 if j == 1 else 0} for j, h in enumerate(bench_members)]}
	).name  # fmt: skip
	teams["rot"] = _insert(
		{"doctype": "Scheduler Team", "title": "LT Rotation team", "slug": f"{PREFIX}-rot", "members": [{"host": h} for h in rot_members]}
	).name
	random_teams = []
	for k in range(max(0, cfg["teams"] - 2)):
		size = rnd.randint(5, min(50, n_hosts))
		members = rnd.sample(hosts, size)
		random_teams.append(
			(_insert({"doctype": "Scheduler Team", "title": f"LT Team {k + 1:03d}", "slug": f"{PREFIX}-team-{k + 1:03d}",
					  "members": [{"host": h, "is_manager": 1 if j == 0 else 0} for j, h in enumerate(members)]}).name, members)
		)  # fmt: skip
	frappe.db.commit()  # nosemgrep
	log(f"teams: {2 + len(random_teams)}")

	n_ev = [0]

	def event(owner: dict, kind: str, **kw) -> str:
		n_ev[0] += 1
		i = n_ev[0]
		data = {
			"doctype": "Scheduler Event Type",
			"title": kw.pop("title", f"LT {kind} {i:04d}"),
			"slug": kw.pop("slug", f"{PREFIX}-ev-{i:04d}"),
			"kind": kind,
			"duration_minutes": 30,
			"location_type": "Jitsi",
			**owner,
		}
		data.update(kw)
		return _insert(data).name

	def host_owner(h):
		return {"owner_kind": "Host", "host": h}

	def team_owner(tm):
		return {"owner_kind": "Team", "team": tm}

	def reminders():
		r = rnd.random()
		if r < 0.6:
			return [{"minutes_before": 1440, "recipient": "Invitee"}]
		if r < 0.8:
			return [{"minutes_before": 1440, "recipient": "Invitee"}, {"minutes_before": 60, "recipient": "Both"}]
		return []

	def general(kind):
		"""Random knobs of a general (non-fixture) event type."""
		kw = {
			"duration_minutes": 15 if rnd.random() < 0.2 else 30,
			"window_days": rnd.choice((30, 60, 90)),
			"min_notice_minutes": rnd.choice((0, 60, 240, 1440)),
			"reminders": reminders(),
		}
		if rnd.random() < 0.1:
			kw["buffer_before_min"], kw["buffer_after_min"] = rnd.choice(((0, 10), (5, 5), (15, 0)))
		if rnd.random() < 0.1:
			kw["max_per_day"] = rnd.randint(4, 8)
		r = rnd.random()
		if r < 0.1:
			kw["location_type"], kw["location_value"] = "Phone", "+1 555 0100"
		elif r < 0.15:
			kw["location_type"], kw["location_value"] = "In person", "Main office"
		if kind == "One-on-one" and rnd.random() < 0.1:
			kw["requires_confirmation"] = 1
		if kind == "Group":
			kw["seats"] = rnd.randint(3, 10)
		return kw

	def topic_question():
		return [
			{"key": "topic", "label": "What is it about?", "type": "dropdown", "required": 1, "options": "\n".join(TOPICS)},
			{"key": "notes", "label": "Anything else?", "type": "long text"},
		]

	fx: dict = {"admin": admin, "hosts_first": hosts[:3], "bench_team": teams["bench"], "rot_team": teams["rot"]}
	t = time.monotonic()
	# fixtures
	fx["busy_host"], fx["busy_user"] = hosts[0], f"{PREFIX}.h0001@{DOMAIN}"
	fx["manager_host"], fx["manager_user"] = hosts[1], f"{PREFIX}.h0002@{DOMAIN}"
	fixture = {"window_days": 90, "min_notice_minutes": 0, "per_email_active_cap": 50}
	fx["ev_busy"] = event(host_owner(hosts[0]), "One-on-one", title="LT Busy intro", slug=f"{PREFIX}-busy", **fixture,
						  reminders=[{"minutes_before": 1440, "recipient": "Invitee"}])  # fmt: skip
	fx["ev_group"] = event(host_owner(hosts[min(2, n_hosts - 1)]), "Group", title="LT Group session", slug=f"{PREFIX}-group", seats=3, **fixture)
	rot20 = [{"host": h, "role": "Rotating"} for h in bench_members[:20]]
	fx["ev_rr20"] = event(team_owner(teams["bench"]), "Round robin", title="LT RR 20", slug=f"{PREFIX}-rr20", hosts=rot20,
						  questions=topic_question(), **fixture)  # fmt: skip
	fx["ev_rr50"] = event(team_owner(teams["bench"]), "Round robin", title="LT RR 50", slug=f"{PREFIX}-rr50", hosts=rot20, **fixture)
	_extend_hosts(fx["ev_rr50"], bench_members[20:])
	fx["rr50_hosts"] = len(bench_members)
	rot_rows = [{"host": h, "role": "Rotating"} for h in rot_members]
	fx["rot_hosts"] = rot_members
	fx["ev_rot_rr"] = event(team_owner(teams["rot"]), "Round robin", title="LT Rotation RR", slug=f"{PREFIX}-rot-rr", hosts=rot_rows, **fixture)
	fx["ev_rot_lb"] = event(team_owner(teams["rot"]), "Round robin", title="LT Rotation LB", slug=f"{PREFIX}-rot-lb", hosts=rot_rows, **fixture)
	fx["ev_rot_block"] = {
		h: event(host_owner(h), "One-on-one", title=f"LT Block {j}", slug=f"{PREFIX}-block", **fixture) for j, h in enumerate(rot_members)
	}
	fx["rule_rot_rr"] = _rule("LT Rotation RR", "Round Robin", [fx["ev_rot_rr"]], rot_members, priority=10)
	fx["rule_rot_weekend"] = _rule("LT Rotation weekend", "Round Robin", [fx["ev_rot_rr"]], rot_members[:5], priority=20,
								   days=["Saturday", "Sunday"])  # fmt: skip
	fx["rule_rot_lb"] = _rule("LT Rotation LB", "Load Balancing", [fx["ev_rot_lb"]], rot_members, priority=10)
	fx["rule_rr20_topic"] = _rule("LT RR20 sales", "Round Robin", [fx["ev_rr20"]], bench_members[:6], priority=5,
								  question_key="topic", answer_values="Sales")  # fmt: skip
	fx["rule_rr20_lb"] = _rule("LT RR20 load", "Load Balancing", [fx["ev_rr20"]], bench_members[:20], priority=1)
	n_rules = 5
	frappe.db.commit()  # nosemgrep

	# team event types: 2 to 8 per random team (round robin 5 to 20 rotating hosts, one in 6 collective of 2 to 4),
	# plus 2 more round robin types on the bench team
	team_events: list[tuple[str, list[str], bool]] = []  # (name, rotating hosts, has topic question)
	for tm, members in [(teams["bench"], bench_members)] + random_teams:
		for _ in range(2 if tm == teams["bench"] else rnd.randint(2, 8)):
			if rnd.random() < 1 / 6 and len(members) >= 2:
				chosen = rnd.sample(members, rnd.randint(2, min(4, len(members))))
				event(team_owner(tm), "Collective", hosts=[{"host": h, "role": "Fixed"} for h in chosen], **general("Collective"))
				continue
			chosen = rnd.sample(members, rnd.randint(min(5, len(members)), min(20, len(members))))
			topic = rnd.random() < 0.4
			kw = general("Round robin")
			if topic:
				kw["questions"] = topic_question()
			if rnd.random() < 0.3:
				kw["assignment_method"] = "Load Balancing"
			name = event(team_owner(tm), "Round robin", hosts=[{"host": h, "role": "Rotating"} for h in chosen], **kw)
			team_events.append((name, chosen, topic))
	frappe.db.commit()  # nosemgrep
	log(f"team event types: {n_ev[0]} so far ({time.monotonic() - t:.0f} s)")

	# one-on-one (and a few group) types: one per host, the rest at random
	left = max(0, cfg["event_types"] - n_ev[0])
	owners = list(hosts) + [rnd.choice(hosts) for _ in range(max(0, left - n_hosts))]
	for j, h in enumerate(owners[:left]):
		kind = "Group" if rnd.random() < 0.03 else "One-on-one"
		kw = general(kind)
		if kind == "One-on-one" and rnd.random() < 0.3:
			kw["questions"] = [{"key": "notes", "label": "What would you like to talk about?", "type": "long text"}]
		event(host_owner(h), kind, **kw)
		if j % 100 == 99:
			frappe.db.commit()  # nosemgrep
			watch.check(f"event types {j}")
	frappe.db.commit()  # nosemgrep
	log(f"event types: {n_ev[0]} ({time.monotonic() - t:.0f} s)")

	# assignment rules on the general round robin types
	made, tries = n_rules, 0
	while made < cfg["rules"] and team_events and tries < cfg["rules"] * 5:
		tries += 1
		name, rotating, topic = rnd.choice(team_events)
		picked = rnd.sample(rotating, rnd.randint(min(3, len(rotating)), len(rotating)))
		kw: dict = {"priority": rnd.randint(0, 20)}
		r = rnd.random()
		if r < 0.3 and topic:
			kw["question_key"], kw["answer_values"] = "topic", "\n".join(rnd.sample(TOPICS, rnd.randint(1, 2)))
		elif r < 0.5:
			kw["days"] = rnd.sample(WEEKDAYS[:5], rnd.randint(2, 4))
		method = "Load Balancing" if rnd.random() < 0.35 else "Round Robin"
		try:
			_rule(f"LT Rule {made + 1:03d}", method, [name], picked, **kw)
			made += 1
		except frappe.ValidationError:
			frappe.db.rollback()
	frappe.db.commit()  # nosemgrep
	fx["rules_made"] = made
	log(f"assignment rules: {made}")
	for key in ("ev_busy", "ev_group", "ev_rr20", "ev_rr50", "ev_rot_rr", "ev_rot_lb"):
		fx[key + "_ref"] = frappe.db.get_value("Scheduler Event Type", fx[key], "route_key")
	return fx


def _extend_hosts(event_type: str, hosts: list[str]) -> None:
	"""Rows 21..n of a host table, past the app's MAX_HOSTS = 20, written by SQL (only for lt-rr50)."""
	now = utcnow()
	start = frappe.db.sql("select coalesce(max(idx), 0) from `tabScheduler Event Host` where parent = %s", event_type)[0][0]
	rows = [
		(f"{event_type[:6]}x{j:03d}", now, now, "Administrator", "Administrator", 0, int(start) + j + 1, event_type,
		 "Scheduler Event Type", "hosts", h, "Rotating", "Medium", 100)
		for j, h in enumerate(hosts)
	]  # fmt: skip
	if rows:
		frappe.db.bulk_insert("Scheduler Event Host", (*CHILD_STD, "host", "role", "priority", "weight"), rows)


def _rule(title: str, method: str, events: list[str], hosts: list[str], **kw) -> str:
	name = frappe.db.get_value("Scheduler Assignment Rule", {"title": title}, "name")
	if name:
		return name
	days = kw.pop("days", None) or []
	return _insert(
		{
			"doctype": "Scheduler Assignment Rule",
			"title": title,
			"rule": method,
			"event_types": [{"event_type": e} for e in events],
			"hosts": [{"host": h} for h in hosts],
			"days": [{"day": d} for d in days],
			**kw,
		}
	).name


# ------------------------------------------------------------------------------------------------- bookings
class World:
	"""Everything a batch needs, loaded once from the database (so a resumed run sees the same world)."""

	def __init__(self, state: dict):
		self.now = datetime.fromisoformat(state["now"])
		self.lo, self.hi = self.now - timedelta(days=PAST_DAYS), self.now + timedelta(days=FUTURE_DAYS)
		self.seed = state["seed"]
		fx = state["fixtures"]
		skip_events = {fx["ev_rot_rr"], fx["ev_rot_lb"], *fx["ev_rot_block"].values()}
		hosts = frappe.get_all("Scheduler Host", filters={"slug": ("like", f"{PREFIX}-h%")}, fields=["name", "slug", "timezone", "user"], order_by="slug asc")
		self.hosts = [h.name for h in hosts]
		self.users = {h.name: h.user for h in hosts}
		self.zone = {h.name: ZoneInfo(h.timezone) for h in hosts}
		w = [(i + 1) ** -WEIGHT_EXP for i in range(len(self.hosts))]
		total = sum(w)
		acc, self.cum = 0.0, []
		for x in w:
			acc += x / total
			self.cum.append(acc)
		# the host's working-hour grid: Monday of the week holding `lo` (local), whole weeks up to `hi`
		self.grid0, self.cap, self.stride, self.off = {}, {}, {}, {}
		for idx, h in enumerate(self.hosts):
			local_lo = self.lo.replace(tzinfo=UTC).astimezone(self.zone[h]).date()
			monday = local_lo - timedelta(days=local_lo.weekday())
			weeks = (self.hi.date() - monday).days // 7
			cap = weeks * CELLS_PER_WEEK
			r = random.Random(f"{self.seed}:grid:{idx}")
			s = r.randint(cap // 3, cap // 2) | 1
			while math.gcd(s, cap) != 1:
				s += 2
			self.grid0[h], self.cap[h], self.stride[h], self.off[h] = monday, cap, s, r.randrange(cap)
		# event types per host, by category
		evs = frappe.get_all(
			"Scheduler Event Type",
			filters={"slug": ("like", f"{PREFIX}-%")},
			fields=["name", "kind", "owner_kind", "host", "duration_minutes", "requires_confirmation", "assignment_method",
					"location_type", "location_value", "buffer_before_min", "buffer_after_min"],
		)  # fmt: skip
		self.ev = {e.name: e for e in evs}
		ev_hosts: dict[str, list[tuple[str, str]]] = {}
		for r in frappe.get_all("Scheduler Event Host", filters={"parenttype": "Scheduler Event Type"}, fields=["parent", "host", "role", "idx"], order_by="parent, idx"):
			ev_hosts.setdefault(r.parent, []).append((r.host, r.role))
		self.ev_hosts = ev_hosts
		self.reminders: dict[str, list[tuple[int, str]]] = {}
		for r in frappe.get_all("Scheduler Event Reminder", filters={"parenttype": "Scheduler Event Type"}, fields=["parent", "minutes_before", "recipient"]):
			self.reminders.setdefault(r.parent, []).append((int(r.minutes_before), r.recipient))
		self.topic = set(frappe.get_all("Scheduler Event Question", filters={"parenttype": "Scheduler Event Type", "key": "topic"}, pluck="parent"))
		self.notes = set(frappe.get_all("Scheduler Event Question", filters={"parenttype": "Scheduler Event Type", "key": "notes"}, pluck="parent"))
		self.by_host: dict[str, dict[str, list[str]]] = {h: {"own": [], "group": [], "rr": [], "coll": []} for h in self.hosts}
		for e in evs:
			if e.name in skip_events:
				continue
			if e.kind == "One-on-one":
				self.by_host[e.host]["own"].append(e.name)
			elif e.kind == "Group":
				self.by_host[e.host]["group"].append(e.name)
			elif e.kind == "Round robin":
				for h, role in ev_hosts.get(e.name, []):
					if role == "Rotating" and h in self.by_host:
						self.by_host[h]["rr"].append(e.name)
			elif e.kind == "Collective":
				for h, _r in ev_hosts.get(e.name, []):
					if h in self.by_host:
						self.by_host[h]["coll"].append(e.name)
		for d in self.by_host.values():
			for v in d.values():
				v.sort()
		# Jobs: a booking created in the last JOB_DAYS days gets its jobs with probability job_p. Bookings created in
		# that window: the past starts of the window plus every future booking (all made recently), about
		# N / 820 * (JOB_DAYS + 90); about 4.2 jobs each (measured on the small run).
		days = PAST_DAYS + FUTURE_DAYS
		self.job_days = JOB_DAYS
		est = 4.2 * state["bookings_target"] / days * (JOB_DAYS + FUTURE_DAYS)
		self.job_p = min(1.0, state["jobs_target"] / max(1.0, est))
		self.job_from = self.now - timedelta(days=self.job_days)
		# cursors and active lock keys from the database (resume)
		self.counter = dict.fromkeys(self.hosts, 0)
		for h, n in frappe.db.sql("select host, count(*) from `tabScheduler Booking Host` where parenttype = 'Scheduler Booking' group by host"):
			if h in self.counter:
				self.counter[h] = int(n)
		self.active = set(frappe.db.sql_list("select lock_key from `tabScheduler Booking Host` where lock_key is not null"))
		self.full: set[str] = set()

	def cell_start(self, h: str, cell: int) -> datetime:
		week, rem = divmod(cell, CELLS_PER_WEEK)
		day, slot = divmod(rem, CELLS_PER_DAY)
		local = datetime.combine(self.grid0[h] + timedelta(days=week * 7 + day), datetime.min.time()) + timedelta(hours=8, minutes=30 * slot)
		return local.replace(tzinfo=self.zone[h]).astimezone(UTC).replace(tzinfo=None)

	def pick_host(self, rnd) -> str:
		return self.hosts[min(len(self.hosts) - 1, bisect.bisect_left(self.cum, rnd.random()))]

	def pick_event(self, rnd, h) -> str | None:
		d = self.by_host[h]
		cats = [(c, p) for c, p in (("own", 0.65), ("rr", 0.30), ("coll", 0.03), ("group", 0.02)) if d[c]]
		if not cats:
			return None
		x = rnd.random() * sum(p for _c, p in cats)
		for c, p in cats:
			x -= p
			if x <= 0:
				return rnd.choice(d[c])
		return rnd.choice(d[cats[-1][0]])

	def next_start(self, h: str) -> datetime | None:
		"""The host's next free cell inside [lo, hi), or None when the host is full."""
		while True:
			k = self.counter[h]
			if k >= self.cap[h] * 0.95:
				self.full.add(h)
				return None
			self.counter[h] = k + 1
			start = self.cell_start(h, (self.off[h] + k * self.stride[h]) % self.cap[h])
			if self.lo <= start < self.hi:
				return start


def _stamp(dt: datetime) -> str:
	return dt.strftime("%Y-%m-%d %H:%M:%S")


def _rand_between(rnd, a: datetime, b: datetime) -> datetime:
	if b <= a:
		return a
	return a + timedelta(seconds=rnd.randint(0, int((b - a).total_seconds())))


def make_booking(world: World, rnd, out: dict) -> bool:
	"""Append one booking and its child rows (and jobs) to the lists in `out`. False when no slot was found."""
	for _try in range(10):
		h = world.pick_host(rnd)
		if h in world.full:
			continue
		ev_name = world.pick_event(rnd, h)
		if not ev_name:
			continue
		start = world.next_start(h)
		if start:
			break
	else:
		return False
	ev = world.ev[ev_name]
	now = world.now
	uid = "bk_%024x" % rnd.getrandbits(96)
	end = start + timedelta(minutes=int(ev.duration_minutes))
	kind = ev.kind
	if kind == "Collective":
		members = [x for x, _r in world.ev_hosts.get(ev_name, [])]
		rows = [(x, "Organizer" if j == 0 else "Fixed") for j, x in enumerate(members)]
		for x in members:
			if x != h:
				world.counter[x] = world.counter.get(x, 0) + 1
	elif kind == "Round robin":
		rows = [(h, "Assigned")]
	else:
		rows = [(h, "Organizer")]
	confirm = bool(ev.requires_confirmation)

	# status and its times
	lead = timedelta(minutes=rnd.randint(10, 21 * 24 * 60))
	created = min(start - lead, now - timedelta(seconds=rnd.randint(60, 5 * 86400)))
	status, no_show, terminal_at, expires = "Confirmed", 0, None, None
	r = rnd.random()
	if end <= now:
		if r < 0.80:
			status, terminal_at = "Completed", end + timedelta(minutes=5)
		elif r < 0.83:
			status, no_show, terminal_at = "Completed", 1, end + timedelta(minutes=5)
		elif r < 0.95 or not confirm:
			status, terminal_at = "Cancelled", _rand_between(rnd, created, start)
		elif r < 0.975:
			status = "Expired"
			terminal_at = expires = min(created + timedelta(hours=48), start)
		else:
			status, terminal_at = "Declined", _rand_between(rnd, created, min(start, created + timedelta(hours=40)))
	elif start > now:
		if confirm and r < 0.35:
			# a request still waiting: made in the last 40 hours, so it expires after now (no hidden backlog)
			status = "Pending"
			created = min(now - timedelta(minutes=rnd.randint(60, 40 * 60)), start - timedelta(minutes=10))
			expires = min(created + timedelta(hours=48), start)
		elif r > 0.91:
			status, terminal_at = "Cancelled", _rand_between(rnd, created, now)
	active = status in ACTIVE and kind != "Group"
	stamp = _stamp(start)
	if active:
		keys = [f"{x}|{stamp}" for x, _r in rows]
		if any(k in world.active for k in keys):
			status, terminal_at, expires, active = "Cancelled", _rand_between(rnd, created, min(start, now)), None, False
		else:
			world.active.update(keys)

	# answers and invitee
	answers = {}
	if ev_name in world.topic:
		answers["topic"] = rnd.choice(TOPICS)
	if ev_name in world.notes and rnd.random() < 0.5:
		answers["notes"] = "Load test note"
	inv = rnd.randrange(1, 400_000)
	session_key = f"{ev_name}|{stamp}" if kind == "Group" else None
	loc = ev.location_type or "Jitsi"
	join_url = f"https://meet.jit.si/lt-{uid[3:15]}" if loc == "Jitsi" else ""
	modified = max(created, terminal_at or created)
	seq = 1 if status in ("Cancelled", "Declined", "Expired") else 0
	first_host_user = world.users.get(rows[0][0], "Administrator")
	out["b"].append(
		(
			uid, created, modified, "Administrator", "Guest", 0, 0,
			uid, ev_name, kind, status, start, end, session_key, "Invitee",
			created, None, None, (ev.assignment_method if kind == "Round robin" else None), 0, f"Invitee {inv}",
			f"{PREFIX}.inv{inv}@{INVITEE_DOMAIN}", rnd.choice(INVITEE_ZONES), json.dumps(answers), created, "",
			"Changed plans" if status == "Cancelled" and rnd.random() < 0.3 else "", no_show,
			first_host_user if no_show else None, end + timedelta(hours=1) if no_show else None, seq,
			f"{uid}@schedload.localhost", hashlib.sha256(uid.encode()).hexdigest(), end + timedelta(days=7),
			f"{PREFIX}k{uid[3:]}", None, None, None, expires,
			int(ev.buffer_before_min or 0), int(ev.buffer_after_min or 0), loc,
			ev.location_value or "" if loc in ("Phone", "In person") else "", join_url, "Ready" if join_url else "None", None,
		)
	)  # fmt: skip
	base = uid[3:19]
	for j, (x, role) in enumerate(rows):
		out["h"].append(
			(f"{base}h{j}", created, modified, "Administrator", "Guest", 0, j + 1, uid, BOOKING, "hosts",
			 x, role, f"{x}|{stamp}" if active else None, start, "", "")
		)  # fmt: skip
	hist = []  # "created" is read from the booking itself
	if confirm and status in ("Confirmed", "Completed"):
		hist.append((created + timedelta(minutes=rnd.randint(5, 600)), first_host_user, "accepted", start, None))
	if status == "Completed":
		hist.append((terminal_at, "system", "completed", start, None))
		if no_show:
			hist.append((end + timedelta(hours=1), first_host_user, "no_show_marked", start, None))
	elif status == "Cancelled":
		hist.append((terminal_at, rnd.choice(("invitee", first_host_user)), "cancelled", start, None))
	elif status in ("Expired", "Declined"):
		hist.append((terminal_at, "system" if status == "Expired" else first_host_user, status.lower(), start, None))
	for j, (at, actor, action, f, _to) in enumerate(hist):
		user = history.ACTOR_USERS.get(actor, actor)
		out["y"].append((f"{base}y{j}", at, at, user, user, 0, 0, BOOKING, uid, history.get_version_data(action, from_start=f)))
	n = 0
	for minutes, who in world.reminders.get(ev_name, []):
		due = start - timedelta(minutes=minutes)
		if due <= created:
			continue
		if status in ("Confirmed", "Completed") and due <= now:
			sent = due + timedelta(minutes=rnd.randint(1, 5))
		elif status == "Cancelled" and terminal_at and due <= terminal_at:
			sent = due + timedelta(minutes=rnd.randint(1, 5))
		else:
			sent = None
		for rcp in ("Invitee", "Host") if who == "Both" else (who,):
			n += 1
			out["r"].append((f"{base}r{n}", created, sent or created, "Administrator", "Guest", 0, n, uid, BOOKING, "reminders", rcp, due, sent))
	if created >= world.job_from and rnd.random() < world.job_p:
		_jobs(world, rnd, out, uid, rows, created, "pending" if confirm else "created", 0)
		if status == "Cancelled" and terminal_at:
			_jobs(world, rnd, out, uid, rows, terminal_at, "cancelled", 1)
	return True


MAIL_REASONS = {"Failed": "The mail server refused the message.", "Dead": "Gave up after 5 attempts.", "Skipped": "Email is not set up."}


def _jobs(world, rnd, out, uid, rows, at, event, seq) -> None:
	base = f"{uid}:{seq}:{event}"
	items = [("mail", "Email", None, f"{base}:mail:invitee", '{"recipient": "invitee"}')]
	items += [("mail", "Email", x, f"{base}:mail:host:{x}", '{"recipient": "host"}') for x, _r in rows]
	if event != "pending":
		items += [("calendar", "", x, f"{base}:calendar:{x}", "{}") for x, _r in rows]
		items.append(("crm", "Zoho", None, f"{base}:crm", "{}"))
	for j, (kind, provider, host, key, payload) in enumerate(items):
		if kind == "mail":
			r = rnd.random()
			status = "Sent" if r < 0.96 else "Failed" if r < 0.97 else "Dead" if r < 0.975 else "Skipped"
			reason = MAIL_REASONS.get(status, "")
			attempts = 1 if status == "Sent" else 3 if status == "Failed" else 5 if status == "Dead" else 0
		else:
			status, attempts = "Skipped", 0
			reason = "No calendar is connected." if kind == "calendar" else "Zoho CRM is not connected."
		mod = at + timedelta(seconds=rnd.randint(1, 30))
		out["j"].append(
			(f"j{uid[3:16]}{seq}{j:02d}", at, mod, "Administrator", "Administrator", 0, 0, kind, provider, event, status,
			 uid, uid, host, None, key, reason, attempts, at, 250 if status == "Sent" else 0, "", payload, None)
		)  # fmt: skip


def _check_columns() -> None:
	for doctype, fields in ((BOOKING, BOOKING_FIELDS), (BH, BH_FIELDS), (HIST, HIST_FIELDS), (REM, REM_FIELDS), (JOB, JOB_FIELDS)):
		have = set(frappe.db.get_table_columns(doctype))
		missing = [f for f in fields if f not in have]
		if missing:
			raise RuntimeError(f"{doctype}: columns not in the table: {missing}")


def gen_bookings(state: dict, watch: Watch, pause: float, max_batches: int | None) -> None:
	_check_columns()
	world = World(state)
	state["job_days"], state["job_p"] = world.job_days, round(world.job_p, 3)
	size = state["batch"]
	target = state["bookings_target"]
	have = frappe.db.count(BOOKING, {"event_type": ("like", "%")})  # every booking (the bench adds a few)
	done = state.get("batches_done", 0)
	total_batches = math.ceil(target / size)
	log(f"bookings: {have} in the table, batches done {done}/{total_batches}, job window {world.job_days:.0f} days")
	made_batches = 0
	secs = state.get("booking_seconds", 0.0)
	while done < total_batches:
		if max_batches is not None and made_batches >= max_batches:
			break
		t = time.monotonic()
		rnd = random.Random(f"{state['seed']}:batch:{done}")
		out = {"b": [], "h": [], "y": [], "r": [], "j": []}
		n = min(size, target - done * size)
		for _ in range(n):
			if not make_booking(world, rnd, out):
				break
		frappe.db.bulk_insert(BOOKING, BOOKING_FIELDS, out["b"], chunk_size=2500)
		frappe.db.bulk_insert(BH, BH_FIELDS, out["h"], chunk_size=5000)
		frappe.db.bulk_insert(HIST, HIST_FIELDS, out["y"], chunk_size=5000)
		if out["r"]:
			frappe.db.bulk_insert(REM, REM_FIELDS, out["r"], chunk_size=5000)
		if out["j"]:
			frappe.db.bulk_insert(JOB, JOB_FIELDS, out["j"], chunk_size=5000)
		frappe.db.commit()  # nosemgrep: one batch is one transaction
		done += 1
		made_batches += 1
		dt = time.monotonic() - t
		secs += dt
		state["batches_done"], state["booking_seconds"] = done, round(secs, 1)
		write_json(STATE, state)
		if done % 5 == 0 or done == total_batches:
			log(
				f"batch {done}/{total_batches}: {len(out['b'])} bookings, {len(out['h'])} host, {len(out['y'])} history, "
				f"{len(out['r'])} reminder, {len(out['j'])} job rows in {dt:.1f} s; full hosts {len(world.full)}"
			)
		watch.check(f"batch {done}")
		time.sleep(pause)


def reset_bookings() -> dict:
	"""Empty the five booking-side tables of the LOAD site and set the batch count back to 0 (reference data stays).
	Guarded like everything else here: it refuses to run on any site without scheduler_load_site."""
	guard()
	for tab in (JOB, REM, HIST, BH, BOOKING):
		frappe.db.sql(f"truncate table `tab{tab}`")  # nosemgrep: load site only (guard above)
	state = read_json(STATE) or {}
	for key in ("batches_done", "booking_seconds", "job_days", "job_p"):
		state.pop(key, None)
	write_json(STATE, state)
	frappe.db.commit()  # nosemgrep
	return exact_counts()
