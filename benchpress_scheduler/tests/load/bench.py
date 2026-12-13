"""Benchmark runner for the scale test (docs/qa/scale-test-plan.md).

    bench --site schedload.localhost execute benchpress_scheduler.tests.load.bench.run --kwargs '{"label": "small"}'

Calls the app's own API functions as the right user (Guest for the booking page, the busy host, a team manager,
a Scheduler Admin) and its own background steps, and writes p50/p95/max, statement counts, the slowest statements
with their EXPLAIN, and row counts to sites/<site>/loadtest/bench_<label>_<time>.json (and bench_<label>_latest.json).

Sections (`only=[...]` runs a subset): env, slots, create, concurrency, rotation, host_views, admin_lists, reports,
activity, jobs, explain, integrity. `purge_run()` is separate because it deletes most of the activity log.

Writes it makes (all on the load site): bookings created by the create, concurrency and rotation sections (future
dates, left in place so the next run sees a busier calendar; the create section cancels its own), backlog rows for
the expiry and completion sweeps, reminder rows for the reminder step. RQ enqueue is switched off in this process;
the scheduler is paused on the load site, so no mail or job leaves it.
"""

from __future__ import annotations

import hashlib
import json
import math
import multiprocessing
import os
import secrets
import time
import traceback
import urllib.request
from datetime import timedelta

import frappe

from benchpress_scheduler.tests.load import gen
from benchpress_scheduler.tests.load.common import (
	INVITEE_DOMAIN,
	PREFIX,
	SqlLog,
	Watch,
	db_size_mb,
	exact_counts,
	explain,
	guard,
	indexes,
	measure,
	mem_available_mb,
	no_enqueue,
	one_line,
	read_json,
	stats,
	table_sizes,
	utcnow,
	write_json,
)

SECTIONS = (
	"env", "slots", "create", "concurrency", "rotation", "host_views", "admin_lists", "reports", "activity", "jobs", "explain", "integrity",
)  # fmt: skip
TZ = "Europe/Berlin"
_n = [0]


def log(msg: str) -> None:
	print(f"[bench {time.strftime('%H:%M:%S')}] {msg}", flush=True)


def _key() -> str:
	return "ltb" + secrets.token_hex(12)


def _email(tag: str = "b") -> str:
	_n[0] += 1
	return f"{PREFIX}.{tag}{int(time.time())}{_n[0]}{secrets.token_hex(2)}@{INVITEE_DOMAIN}"


def iso(dt) -> str:
	return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def month_of(dt) -> str:
	return dt.strftime("%Y-%m")


def next_month(dt) -> str:
	y, m = dt.year + (dt.month == 12), 1 if dt.month == 12 else dt.month + 1
	return f"{y}-{m:02d}"


def _strip(res: dict) -> dict:
	res.pop("_last", None)
	return res


def as_user(user: str):
	frappe.set_user(user)
	frappe.local.response = frappe._dict()


# ------------------------------------------------------------------------------------------------- entry
def run(label: str = "small", repeat: int = 10, conc: int = 12, rotation_n: int = 300, only: list | None = None, skip: list | None = None) -> dict:
	guard()
	state = read_json(gen.STATE)
	if not state or not state.get("setup_done"):
		raise RuntimeError("Run gen.run first.")
	fx = state["fixtures"]
	watch = Watch(ping_every=1)
	out = {"label": label, "started": utcnow(), "repeat": repeat, "gen_state": {k: v for k, v in state.items() if k != "fixtures"}}
	todo = [s for s in SECTIONS if (not only or s in only) and s not in (skip or [])]
	t_all = time.monotonic()
	with no_enqueue():
		for sec in todo:
			watch.check(sec)
			log(f"section {sec}")
			t = time.monotonic()
			try:
				fn = globals()[f"sec_{sec}"]
				out[sec] = fn(fx, repeat=repeat, conc=conc, rotation_n=rotation_n)
			except Exception:
				frappe.db.rollback()
				out[sec] = {"error": traceback.format_exc()[-3000:]}
				log(f"section {sec} FAILED\n{out[sec]['error']}")
			finally:
				frappe.set_user("Administrator")
			out[sec + "_seconds"] = round(time.monotonic() - t, 1)
			write_json(f"bench_{label}_partial", out)
	out["seconds"] = round(time.monotonic() - t_all, 1)
	out["watch"] = watch.summary()
	stamp = time.strftime("%Y%m%d-%H%M%S")
	write_json(f"bench_{label}_{stamp}", out)
	path = write_json(f"bench_{label}_latest", out)
	log(f"written {path}")
	log(json.dumps(summary(out), default=str)[:6000])
	return summary(out)


def summary(out: dict) -> dict:
	"""One line per measurement: name -> p50/p95/max (ms) and statements."""
	s = {}

	def walk(prefix, node):
		if isinstance(node, dict):
			if "p50_ms" in node:
				s[prefix] = f"p50 {node['p50_ms']} p95 {node['p95_ms']} max {node['max_ms']} q {node.get('queries', '')}"
				return
			for k, v in node.items():
				if k in ("top_queries", "gen_state", "tables", "indexes"):
					continue
				walk(f"{prefix}.{k}" if prefix else k, v)
		elif isinstance(node, list):
			return

	walk("", out)
	for sec in SECTIONS:
		node = out.get(sec)
		if isinstance(node, dict):
			if "error" in node:
				s[sec] = "ERROR"
			if "verdict" in node:
				s[f"{sec}.verdict"] = node["verdict"]
	return s


# ------------------------------------------------------------------------------------------------- env
def sec_env(fx, **kw) -> dict:
	v = {}
	for name in ("version", "innodb_buffer_pool_size", "transaction_isolation", "innodb_snapshot_isolation", "innodb_lock_wait_timeout"):
		v[name] = frappe.db.sql("select @@" + name)[0][0]
	return {
		"mariadb": v,
		"counts": exact_counts(),
		"db_size_mb": db_size_mb(),
		"tables": table_sizes()[:15],
		"mem_available_mb": mem_available_mb(),
		"indexes": {d: indexes(d) for d in (gen.BOOKING, gen.BH, gen.REM, gen.JOB, gen.HIST)},
		"busy_host_rows": frappe.db.count(gen.BH, {"host": fx["busy_host"]}),
		"status_mix": dict(frappe.db.sql("select status, count(*) from `tabScheduler Booking` group by status")),
	}


# ------------------------------------------------------------------------------------------------- slots
def _get_slots(ref: str, month: str):
	from benchpress_scheduler.api import public

	as_user("Guest")
	return public.get_slots(ref, month)


def _window_rows(host: str, lo, hi) -> int:
	return frappe.db.sql(
		"""select count(*) from `tabScheduler Booking Host` h join `tabScheduler Booking` b on b.name = h.parent
		where h.host = %s and b.status in ('Pending','Confirmed') and b.start_utc < %s and b.end_utc > %s""",
		(host, hi, lo),
	)[0][0]


def sec_slots(fx, repeat=10, **kw) -> dict:
	from benchpress_scheduler.engine import slots

	now = utcnow()
	out = {}
	months = {"this_month": month_of(now), "next_month": next_month(now)}
	for label, ref in (("one_on_one_busy", fx["ev_busy_ref"]), ("rr20", fx["ev_rr20_ref"]), ("rr50", fx["ev_rr50_ref"])):
		for mlabel, month in months.items():
			r = measure(f"get_slots {label} {mlabel}", lambda ref=ref, month=month: _get_slots(ref, month), repeat=repeat)
			r["slots_returned"] = len(r["_last"]["slots"])
			out[f"{label}.{mlabel}"] = _strip(r)
	lo, hi = slots.month_range(months["next_month"])
	out["busy_host_active_in_next_month"] = _window_rows(fx["busy_host"], lo, hi)
	out["busy_host_lifetime_rows"] = frappe.db.count(gen.BH, {"host": fx["busy_host"]})
	# the full HTTP request through the dev web server (Werkzeug, shared: a few sequential calls only)
	url = f"http://127.0.0.1:8000/api/method/benchpress_scheduler.api.public.get_slots?event_ref={fx['ev_busy_ref']}&month={months['next_month']}"
	times, codes = [], []
	for _ in range(min(repeat, 10)):
		req = urllib.request.Request(url, headers={"Host": frappe.local.site})
		t = time.perf_counter()
		try:
			with urllib.request.urlopen(req, timeout=30) as resp:
				resp.read()
				codes.append(resp.status)
		except Exception as exc:
			codes.append(getattr(exc, "code", 0))
		times.append((time.perf_counter() - t) * 1000)
	out["http_get_slots_one_on_one_busy"] = {**stats(times), "codes": sorted(set(codes))}
	return out


# ------------------------------------------------------------------------------------------------- create
def free_starts(ev_name: str, days_from: int = 2, days_to: int = 80, need_all: bool = False) -> list:
	"""Free starts of an event type (engine view), optionally only those where every rotating host is free."""
	from benchpress_scheduler.engine import slots

	now = utcnow()
	ev = frappe.get_doc("Scheduler Event Type", ev_name)
	all_hosts = {r.host for r in ev.hosts} if ev.hosts else None
	out = []
	for s in slots.compute_slots(ev, now + timedelta(days=days_from), now + timedelta(days=days_to), use_external=False):
		if need_all and all_hosts and set(s["hosts"]) != all_hosts:
			continue
		out.append(s)
	return out


def _create(ref: str, start, answers=None, email=None, key=None) -> dict:
	from benchpress_scheduler.api import public

	as_user("Guest")
	return public.create_booking(
		ref, iso(start), "Load Bench", email or _email(), TZ, answers or {}, True, key or _key()
	)


def _cancel(uid: str):
	from benchpress_scheduler.engine import booking as engine

	frappe.set_user("Administrator")
	return engine.cancel(uid, "bench cleanup", actor="host")


def sec_create(fx, repeat=10, **kw) -> dict:
	out = {}
	cases = (
		("one_on_one_busy", fx["ev_busy"], fx["ev_busy_ref"], {}),
		("rr20_with_rules", fx["ev_rr20"], fx["ev_rr20_ref"], {"topic": "Sales"}),
		("rr50", fx["ev_rr50"], fx["ev_rr50_ref"], {}),
	)
	for label, ev, ref, answers in cases:
		starts = [s["start"] for s in free_starts(ev)]
		if len(starts) < repeat + 1:
			out[label] = {"error": f"only {len(starts)} free starts"}
			continue
		step = max(1, len(starts) // (repeat + 2))
		pick = iter(starts[::step])
		made: list[str] = []

		def one(ref=ref, answers=answers, pick=pick, made=made):
			res = _create(ref, next(pick), answers)
			made.append(res["booking"]["uid"])
			return res

		r = _strip(measure(f"create_booking {label}", one, repeat=repeat, warmup=1))
		# cancel what was made (and time the cancel)
		ct = []
		for uid in made:
			t = time.perf_counter()
			_cancel(uid)
			ct.append((time.perf_counter() - t) * 1000)
		r["cancel"] = stats(ct)
		out[label] = r
	return out


# -------------------------------------------------------------------------------------------- concurrency
def _racer(i, barrier, q, payload):
	"""A forked process: its own database connection, waits at the barrier, books, reports, exits hard."""
	res = (i, "error", "not started", None, 0.0)
	try:
		frappe.connect()
		frappe.enqueue = lambda *a, **k: None
		as_user("Guest")
		barrier.wait(timeout=60)
		t = time.perf_counter()
		try:
			from benchpress_scheduler.api import public

			r = public.create_booking(**payload)
			res = (i, "ok", r["booking"]["uid"], bool(r.get("replayed")), (time.perf_counter() - t) * 1000)
		except Exception as exc:
			code = ((frappe.local.response or {}).get("sched_error") or {}).get("code") or type(exc).__name__
			res = (i, "err", code, str(exc)[:120], (time.perf_counter() - t) * 1000)
			frappe.db.rollback()
	except Exception as exc:
		res = (i, "error", type(exc).__name__, str(exc)[:200], 0.0)
	finally:
		try:
			q.put(res)
			q.close()
			q.join_thread()
		finally:
			os._exit(0)


def race(payloads: list[dict]) -> list[tuple]:
	"""Run every payload in its own forked process at the same moment. The parent closes its connection first so
	no child shares its socket, and reconnects after."""
	frappe.db.commit()  # nosemgrep
	frappe.db.close()
	ctx = multiprocessing.get_context("fork")
	barrier, q = ctx.Barrier(len(payloads)), ctx.Queue()
	procs = [ctx.Process(target=_racer, args=(i, barrier, q, p)) for i, p in enumerate(payloads)]
	for p in procs:
		p.start()
	results = []
	deadline = time.monotonic() + 180
	while len(results) < len(payloads) and time.monotonic() < deadline:
		try:
			results.append(q.get(timeout=5))
		except Exception:
			pass
	for p in procs:
		p.join(timeout=10)
		if p.is_alive():
			p.kill()
	frappe.connect()
	frappe.set_user("Administrator")
	return sorted(results)


def _payload(ref, start, answers=None, email=None, key=None) -> dict:
	return {
		"event_ref": ref, "start": iso(start), "name": "Race Bench", "email": email or _email("r"), "tz": TZ,
		"answers": answers or {}, "consent": True, "idempotency_key": key or _key(),
	}  # fmt: skip


def _hosts_of(uids: list[str]) -> list[str]:
	if not uids:
		return []
	return frappe.get_all(gen.BH, filters={"parent": ("in", uids), "parenttype": gen.BOOKING}, pluck="host")


def _active_at(ev_name: str, start) -> list:
	return frappe.get_all(gen.BOOKING, filters={"event_type": ev_name, "start_utc": start, "status": ("in", ["Pending", "Confirmed"])}, pluck="name")


def _race_case(name, ev_name, start, payloads, expect_ok: int, expect_codes=("SLOT_TAKEN",), same_key=False, shared_host=False) -> dict:
	res = race(payloads)
	oks = [r for r in res if r[1] == "ok"]
	errs = [r for r in res if r[1] != "ok"]
	uids = sorted({r[2] for r in oks})
	active = _active_at(ev_name, start)
	hosts = _hosts_of(active)
	codes: dict[str, int] = {}
	for r in errs:
		codes[r[2]] = codes.get(r[2], 0) + 1
	if same_key:
		passed = len(uids) == 1 and len(active) == 1 and not errs and sum(1 for r in oks if not r[3]) == 1
	else:
		passed = len(oks) == expect_ok and len(active) == expect_ok and all(c in expect_codes for c in codes) and (shared_host or len(hosts) == len(set(hosts)))
	return {
		"case": name,
		"requests": len(payloads),
		"answers": len(res),
		"confirmed": len(oks),
		"distinct_bookings": len(uids),
		"active_in_db": len(active),
		"error_codes": codes,
		"hosts_of_active": len(hosts),
		"distinct_hosts": len(set(hosts)),
		"latency": stats([r[4] for r in res]),
		"loser_latency": stats([r[4] for r in errs]),
		"pass": bool(passed),
	}


def sec_concurrency(fx, conc=12, **kw) -> dict:
	cases = []
	s = free_starts(fx["ev_busy"])
	if len(s) >= 2:
		start = s[len(s) // 2]["start"]
		cases.append(_race_case("one_on_one_same_slot", fx["ev_busy"], start, [_payload(fx["ev_busy_ref"], start) for _ in range(conc)], 1))
		start2 = s[len(s) // 2 + 1]["start"]
		key = _key()
		cases.append(
			_race_case("same_idempotency_key", fx["ev_busy"], start2, [_payload(fx["ev_busy_ref"], start2, email=f"{PREFIX}.samekey@{INVITEE_DOMAIN}", key=key) for _ in range(conc)], 1, same_key=True)
		)
	rot = free_starts(fx["ev_rot_rr"], need_all=True)
	if rot:
		start = rot[len(rot) // 3]["start"]
		n_hosts = len(fx["rot_hosts"])
		cases.append(_race_case("rr10_same_slot_15_requests", fx["ev_rot_rr"], start, [_payload(fx["ev_rot_rr_ref"], start) for _ in range(n_hosts + 5)], n_hosts))
	g = free_starts(fx["ev_group"])
	if g:
		start = g[len(g) // 2]["start"]
		cases.append(_race_case("group_3_seats_8_requests", fx["ev_group"], start, [_payload(fx["ev_group_ref"], start) for _ in range(8)], 3, shared_host=True))
	return {"cases": cases, "verdict": "pass" if cases and all(c["pass"] for c in cases) else "FAIL"}


# ------------------------------------------------------------------------------------------------ rotation
def _rules_for_model(ev_name: str) -> list[dict]:
	"""The enabled rules of an event type read straight from the tables (not through engine/assign.py)."""
	rows = frappe.db.sql(
		"""select r.name, r.title, r.priority, r.rule, r.question_key, r.last_host from `tabScheduler Assignment Rule` r
		join `tabScheduler Assignment Rule Event Type` e on e.parent = r.name and e.parenttype = 'Scheduler Assignment Rule'
		where e.event_type = %s and r.disabled = 0""",
		ev_name,
		as_dict=True,
	)
	out = []
	for r in rows:
		hosts = frappe.db.sql_list(
			"select host from `tabScheduler Assignment Rule Host` where parent = %s and parentfield = 'hosts' order by idx", r.name
		)
		days = frappe.db.sql_list("select day from `tabScheduler Assignment Rule Day` where parent = %s and parentfield = 'days'", r.name)
		out.append({**r, "hosts": hosts, "days": days})
	out.sort(key=lambda r: (-int(r["priority"] or 0), (r["title"] or "").casefold(), r["name"]))
	return out


def _upcoming(hosts: list[str], now) -> dict[str, int]:
	"""Independent count of each host's upcoming meetings (Pending or Confirmed, start after now, role Assigned or
	Organizer, a group session once)."""
	rows = frappe.db.sql(
		"""select h.host, count(distinct if(b.kind = 'Group' and b.session_key is not null, concat('s', b.session_key), b.name))
		from `tabScheduler Booking Host` h join `tabScheduler Booking` b on b.name = h.parent and h.parenttype = 'Scheduler Booking'
		where h.host in %(hosts)s and h.role in ('Assigned', 'Organizer') and b.status in ('Pending', 'Confirmed') and b.start_utc > %(now)s
		group by h.host""",
		{"hosts": tuple(hosts), "now": now},
	)
	counts = dict.fromkeys(hosts, 0)
	counts.update({h: int(n) for h, n in rows})
	return counts


class Model:
	"""The documented rule (engine/assign.py docstring, plan §2/§4) written again: rules by priority desc then title;
	a rule is skipped on a day not in its days, or when none of its hosts is free; Round Robin = the first free host
	after the rule's pointer in the rule's order (no catch-up for a busy host, the pointer moves to whoever got it);
	Load Balancing = the free host with the fewest upcoming meetings, the earlier one in the list on a tie; after the
	rules the event type's own method over its rotating hosts."""

	def __init__(self, ev_name: str):
		self.ev = ev_name
		self.rules = _rules_for_model(ev_name)
		self.pointer = {r["name"]: r["last_host"] for r in self.rules}
		row = frappe.db.get_value("Scheduler Event Type", ev_name, ["assignment_method", "rr_last_host"], as_dict=True)
		self.method = row.assignment_method or "Round Robin"
		self.pointer["__event__"] = row.rr_last_host
		self.rotating = frappe.db.sql_list(
			"select host from `tabScheduler Event Host` where parent = %s and parenttype = 'Scheduler Event Type' and role = 'Rotating' order by idx",
			ev_name,
		)
		self.zone = frappe.db.get_single_value("Scheduler Settings", "default_timezone") or "UTC"

	def _weekday(self, start) -> str:
		from zoneinfo import ZoneInfo

		local = start.replace(tzinfo=ZoneInfo("UTC")).astimezone(ZoneInfo(self.zone))
		return gen.WEEKDAYS[local.weekday()]

	def _pick(self, method, order, free, pointer, now):
		cands = [h for h in order if h in free]
		if not cands:
			return None
		if method == "Load Balancing":
			counts = _upcoming(cands, now)
			low = min(counts[h] for h in cands)
			return next(h for h in cands if counts[h] == low)
		start = order.index(pointer) + 1 if pointer in order else 0
		for i in range(len(order)):
			h = order[(start + i) % len(order)]
			if h in free:
				return h
		return None

	def expect(self, start, free: set, answers: dict, now) -> tuple[str | None, str | None]:
		eligible = free & set(self.rotating)
		day = self._weekday(start)
		for r in self.rules:
			if r["days"] and day not in r["days"]:
				continue
			if r["question_key"]:
				continue  # the rotation fixtures carry no answer rules
			h = self._pick(r["rule"], r["hosts"], eligible & set(r["hosts"]), self.pointer[r["name"]], now)
			if h:
				return h, r["name"]
		return self._pick(self.method, self.rotating, eligible, self.pointer["__event__"], now), None

	def advance(self, host, rule):
		self.pointer[rule or "__event__"] = host


def _assigned(uid: str) -> tuple[str | None, str | None]:
	host = frappe.db.get_value(gen.BH, {"parent": uid, "parenttype": gen.BOOKING, "role": "Assigned"}, "host")
	return host, frappe.db.get_value(gen.BOOKING, uid, "assignment_rule")


def _block(fx, host: str, start) -> str:
	"""Make `host` busy at `start` with a booking on their own one-on-one type (as the host would)."""
	from benchpress_scheduler.engine import booking as engine

	frappe.set_user("Administrator")
	res = engine.create(fx["ev_rot_block"][host], start, name="Busy Block", email=_email("blk"), tz=TZ, answers={}, consent=True, idempotency_key=_key(), created_by="Host")
	return res.booking.name


def _rotation_phase(fx, ev, ref, slots_iter, n, block_mode, label, refill=None) -> dict:
	"""n bookings, one per slot; block_mode: None, 'next' (block the host whose turn it is, half the time) or 'random'.

	Every slot is checked just before use: it must still have all rotating hosts free (an earlier booking or block
	can overlap a later candidate when the duration is longer than the step). When the candidates run out, `refill()`
	gives a fresh list once (1M fix: the phase used to die with StopIteration); if that runs out too, the phase stops
	early and says so (`slots_exhausted`), so the checks it did run still count."""
	import random

	from benchpress_scheduler.engine import slots as slots_engine

	rnd = random.Random(f"rot:{label}")
	model = Model(ev)
	start_pointer = dict(model.pointer)
	hosts = model.rotating
	got: dict[str, int] = dict.fromkeys(hosts, 0)
	mismatches, blocked, times = [], 0, []
	used: set = set()
	state = {"it": slots_iter, "refilled": refill is None, "skipped": 0}

	def next_all_free():
		while True:
			for s in state["it"]:
				if s["start"] in used:
					continue
				found = slots_engine.find_slot(ev, s["start"], use_external=False)
				if found and set(found["hosts"]) >= set(hosts):
					return s
				state["skipped"] += 1
			if state["refilled"]:
				return None
			state["refilled"] = True
			state["it"] = iter(refill())

	exhausted = False
	for i in range(n):
		s = next_all_free()
		if s is None:
			exhausted = True
			break
		start = s["start"]
		used.add(start)
		victim = None
		if block_mode:
			now = utcnow()
			want, _r = model.expect(start, set(hosts), {}, now)
			if block_mode == "next" and rnd.random() < 0.5:
				victim = want
			elif block_mode == "random" and rnd.random() < 0.33:
				victim = rnd.choice(hosts)
			if victim:
				_block(fx, victim, start)
				blocked += 1
		found = slots_engine.find_slot(ev, start, use_external=False)
		free = set(found["hosts"]) if found else set()
		expect_free = set(hosts) - ({victim} if victim else set())
		now = utcnow()
		want, want_rule = model.expect(start, free, {}, now)
		t = time.perf_counter()
		res = _create(ref, start)
		times.append((time.perf_counter() - t) * 1000)
		frappe.set_user("Administrator")
		host, rule = _assigned(res["booking"]["uid"])
		if host != want or rule != want_rule or free != expect_free:
			mismatches.append(
				{"i": i, "start": iso(start), "expected": want, "got": host, "expected_rule": want_rule, "rule": rule,
				 "victim": victim, "free_from_engine": sorted(free), "free_expected": sorted(expect_free)}
			)  # fmt: skip
		model.advance(host, rule)  # follow the engine, so one mismatch is reported once and not cascaded
		got[host] = got.get(host, 0) + 1
	return {
		"bookings": sum(got.values()),
		"bookings_wanted": n,
		"slots_exhausted": exhausted,
		"candidates_skipped": state["skipped"],
		"blocked_turns": blocked,
		"mismatches": len(mismatches),
		"mismatch_examples": mismatches[:10],
		"per_host": got,
		"start_pointer": start_pointer,
		"create_latency": stats(times),
	}


def sec_rotation(fx, rotation_n=300, **kw) -> dict:
	"""Round Robin exactness (strict turns, then busy hosts skipped) and Load Balancing (always a host with the fewest)."""
	n_strict = rotation_n * 2 // 3
	n_skip = rotation_n - n_strict
	n_lb = max(30, rotation_n // 3)
	need = n_strict + n_skip
	cand = free_starts(fx["ev_rot_rr"], days_from=1, days_to=88, need_all=True)
	cand_lb = free_starts(fx["ev_rot_lb"], days_from=1, days_to=88, need_all=True)
	if len(cand) < need + 5 or len(cand_lb) < n_lb + need + 5:
		return {"error": f"not enough all-free slots: {len(cand)} for RR, {len(cand_lb)} for LB"}
	def rr_refill():
		return free_starts(fx["ev_rot_rr"], days_from=1, days_to=88, need_all=True)

	def lb_refill():
		return free_starts(fx["ev_rot_lb"], days_from=1, days_to=88, need_all=True)

	it = iter(cand)
	strict = _rotation_phase(fx, fx["ev_rot_rr"], fx["ev_rot_rr_ref"], it, n_strict, None, "strict", refill=rr_refill)
	skip = _rotation_phase(fx, fx["ev_rot_rr"], fx["ev_rot_rr_ref"], it, n_skip, "next", "skip", refill=rr_refill)
	# LB slots that are still all-free after the RR bookings (the same ten hosts), checked again one by one
	lb = _rotation_phase(fx, fx["ev_rot_lb"], fx["ev_rot_lb_ref"], iter(lb_refill()), n_lb, "random", "lb", refill=lb_refill)
	n_hosts = len(fx["rot_hosts"])
	even = n_strict % n_hosts == 0 and set(strict["per_host"].values()) == {n_strict // n_hosts}
	complete = not (strict["slots_exhausted"] or skip["slots_exhausted"] or lb["slots_exhausted"])
	ok = strict["mismatches"] == 0 and skip["mismatches"] == 0 and lb["mismatches"] == 0 and even and complete
	return {"round_robin_strict": strict, "round_robin_busy_skipped": skip, "load_balancing": lb, "strict_even_split": even, "verdict": "pass" if ok else "FAIL"}


# ---------------------------------------------------------------------------------------------- host views
def _as(user, fn):
	def call():
		as_user(user)
		return fn()

	return call


def sec_host_views(fx, repeat=10, **kw) -> dict:
	from benchpress_scheduler.api import host as host_api

	out = {}
	for who, user in (("busy_host", fx["busy_user"]), ("team_manager", fx["manager_user"]), ("admin", fx["admin"])):
		out[f"dashboard.{who}"] = _strip(measure(f"get_dashboard {who}", _as(user, host_api.get_dashboard), repeat=repeat))
	for tab in ("upcoming", "pending", "past", "cancelled"):
		r = measure(f"list_bookings {tab} busy host", _as(fx["busy_user"], lambda tab=tab: host_api.list_bookings(tab)), repeat=repeat)
		r["total"] = r["_last"]["total"]
		out[f"list_bookings.busy_host.{tab}"] = _strip(r)
	for tab in ("past", "upcoming", "cancelled"):
		r = measure(f"list_bookings {tab} manager", _as(fx["manager_user"], lambda tab=tab: host_api.list_bookings(tab)), repeat=repeat)
		r["total"] = r["_last"]["total"]
		out[f"list_bookings.team_manager.{tab}"] = _strip(r)
	out["list_event_types.busy_host"] = _strip(measure("list_event_types mine", _as(fx["busy_user"], lambda: host_api.list_event_types("mine")), repeat=repeat))
	return out


# --------------------------------------------------------------------------------------------- admin lists
def sec_admin_lists(fx, repeat=10, **kw) -> dict:
	from benchpress_scheduler.api import admin as admin_api
	from benchpress_scheduler.api import host as host_api
	from benchpress_scheduler.api import reports

	out = {}
	admin = fx["admin"]
	for tab in ("upcoming", "pending", "past", "cancelled"):
		first = measure(f"admin list {tab} p1", _as(admin, lambda tab=tab: host_api.list_bookings(tab)), repeat=repeat)
		total = first["_last"]["total"]
		first["total"] = total
		first["total_capped"] = first["_last"].get("total_capped")
		out[f"list_bookings.{tab}.first_page"] = _strip(first)
		last_page = max(1, math.ceil(total / 20))
		out[f"list_bookings.{tab}.last_page"] = _strip(
			measure(f"admin list {tab} last", _as(admin, lambda tab=tab, p=last_page: host_api.list_bookings(tab, page=p)), repeat=max(3, repeat // 2))
		)
		out[f"list_bookings.{tab}.last_page"]["page"] = last_page
	# older bookings than the 10,000-row paging bound: reached with a date range (one month, 13 months back)
	old_from = (utcnow() - timedelta(days=400)).date()
	old_to = old_from + timedelta(days=30)
	r = measure(
		"admin list past, one month 13 months back",
		_as(admin, lambda: host_api.list_bookings("past", date_from=old_from.isoformat(), date_to=old_to.isoformat())),
		repeat=max(3, repeat // 2),
	)
	r["total"] = r["_last"]["total"]
	out["list_bookings.past.old_month"] = _strip(r)
	out["list_bookings.past.search"] = _strip(measure("admin search", _as(admin, lambda: host_api.list_bookings("past", search="Invitee 123")), repeat=max(3, repeat // 2)))
	out["list_bookings.past.host_filter"] = _strip(
		measure("admin host filter", _as(admin, lambda: host_api.list_bookings("past", host=fx["busy_host"])), repeat=max(3, repeat // 2))
	)
	r = measure("list_hosts", _as(admin, admin_api.list_hosts), repeat=max(3, repeat // 2))
	r["returned"] = len(r["_last"])
	r["hosts_in_db"] = frappe.db.count("Scheduler Host")
	out["list_hosts"] = _strip(r)
	r = measure("list_event_types all", _as(admin, lambda: host_api.list_event_types("all")), repeat=max(3, repeat // 2))
	r["returned"] = len(r["_last"])
	r["event_types_in_db"] = frappe.db.count("Scheduler Event Type")
	out["list_event_types.all"] = _strip(r)
	r = measure("get_report_filters", _as(admin, reports.get_report_filters), repeat=max(3, repeat // 2))
	r["returned"] = {k: len(v) for k, v in r["_last"].items() if isinstance(v, list)}
	out["get_report_filters"] = _strip(r)
	return out


# ------------------------------------------------------------------------------------------------- reports
def sec_reports(fx, repeat=10, **kw) -> dict:
	from benchpress_scheduler.api import report_cache, reports

	out = {}
	today = utcnow().date()
	periods = (
		("this_month", {}),
		("last_90", {}),
		("this_year", {}),
		("custom", {"date_from": (today - timedelta(days=730)).isoformat(), "date_to": today.isoformat()}),
	)
	n = max(3, repeat // 2)
	for who, user in (("admin", fx["admin"]), ("team_manager", fx["manager_user"])):
		for period, extra in periods:
			out[f"{who}.{period}.uncached"] = _strip(
				measure(f"report {who} {period}", _as(user, lambda p=period, e=extra: reports.get_report(p, **e)), repeat=n, between=report_cache.clear)
			)
	out["admin.last_90.cached"] = _strip(measure("report cached", _as(fx["admin"], lambda: reports.get_report("last_90")), repeat=n))

	def export():
		as_user(fx["admin"])
		reports.export_csv("last_90")
		return len(frappe.response.get("filecontent") or b"")

	r = measure("export_csv last_90", export, repeat=max(2, n // 2))
	r["bytes"] = r["_last"]
	out["export_csv.last_90"] = _strip(r)
	return out


# ------------------------------------------------------------------------------------------------ activity
def sec_activity(fx, repeat=10, **kw) -> dict:
	from benchpress_scheduler.api import integrations
	from benchpress_scheduler.jobs import health

	out = {}
	admin = fx["admin"]
	first = measure("list_jobs p1", _as(admin, lambda: integrations.list_jobs()), repeat=repeat)
	total = first["_last"]["total"]
	first["total"] = total
	out["list_jobs.first_page"] = _strip(first)
	last = min(10000, max(1, math.ceil(total / 25)))
	out["list_jobs.last_page"] = _strip(measure("list_jobs last", _as(admin, lambda: integrations.list_jobs(page=last)), repeat=max(3, repeat // 2)))
	out["list_jobs.last_page"]["page"] = last
	out["list_jobs.status_failed"] = _strip(measure("list_jobs failed", _as(admin, lambda: integrations.list_jobs(status="Failed")), repeat=max(3, repeat // 2)))
	out["list_jobs.provider_email"] = _strip(measure("list_jobs email", _as(admin, lambda: integrations.list_jobs(provider="email")), repeat=max(3, repeat // 2)))
	out["list_jobs.provider_zoho"] = _strip(measure("list_jobs zoho", _as(admin, lambda: integrations.list_jobs(provider="zoho")), repeat=max(3, repeat // 2)))
	uid = frappe.db.get_value(gen.JOB, {}, "booking_uid", order_by="modified desc")
	if uid:
		out["list_jobs.one_booking"] = _strip(measure("list_jobs booking", _as(admin, lambda: integrations.list_jobs(booking_uid=uid)), repeat=max(3, repeat // 2)))
	out["failed_mail.admin"] = _strip(measure("failed_mail", lambda: health.failed_mail(None), repeat=max(3, repeat // 2)))
	out["failed_mail.busy_host"] = _strip(measure("failed_mail host", lambda: health.failed_mail(fx["busy_host"]), repeat=max(3, repeat // 2)))
	return out


# ---------------------------------------------------------------------------------------------------- jobs
def _backlog(kind: str, n: int) -> list[str]:
	"""n bookings that a 5-minute step must handle: 'pending' = Pending past its expiry, 'confirmed' = Confirmed
	and already over. Same columns as the generator. Returns their names."""
	import random

	rnd = random.Random()
	now = utcnow()
	hosts = frappe.get_all("Scheduler Host", filters={"slug": ("like", f"{PREFIX}-h%")}, pluck="name")
	evs = {h: e for h, e in frappe.db.sql("select host, name from `tabScheduler Event Type` where kind = 'One-on-one' and owner_kind = 'Host'")}
	b, hr, y = [], [], []
	names = []
	for i in range(n):
		h = rnd.choice(hosts)
		ev = evs.get(h) or next(iter(evs.values()))
		uid = "bk_%024x" % rnd.getrandbits(96)
		start = (now - timedelta(days=rnd.randint(1, 6), minutes=rnd.randint(0, 600))).replace(second=rnd.randint(0, 59))
		end = start + timedelta(minutes=30)
		created = start - timedelta(days=2)
		status = "Pending" if kind == "pending" else "Confirmed"
		expires = start - timedelta(hours=1) if kind == "pending" else None
		stamp = gen._stamp(start)
		b.append(
			(uid, created, created, "Administrator", "Guest", 0, 0, uid, ev, "One-on-one", status, start, end, None, "Invitee",
			 created, None, None, None, 0, "Backlog Invitee", f"{PREFIX}.backlog{i}@{INVITEE_DOMAIN}", "UTC", "{}", created, "", "", 0,
			 None, None, 0, f"{uid}@x", hashlib.sha256(uid.encode()).hexdigest(), end + timedelta(days=7), f"{PREFIX}k{uid[3:]}",
			 None, None, None, expires, 0, 0, "Jitsi", "", "https://meet.jit.si/lt-backlog", "Ready", None)
		)  # fmt: skip
		hr.append((f"{uid[3:19]}h0", created, created, "Administrator", "Guest", 0, 1, uid, gen.BOOKING, "hosts", h, "Organizer", f"{h}|{stamp}", start, "", ""))
		y.append((f"{uid[3:19]}y0", created, created, "Administrator", "Guest", 0, 1, uid, gen.BOOKING, "history", created, "invitee", "created", None, start, ""))
		names.append(uid)
	frappe.db.bulk_insert(gen.BOOKING, gen.BOOKING_FIELDS, b, chunk_size=2500)
	frappe.db.bulk_insert(gen.BH, gen.BH_FIELDS, hr, chunk_size=5000)
	frappe.db.bulk_insert(gen.HIST, gen.HIST_FIELDS, y, chunk_size=5000)
	frappe.db.commit()  # nosemgrep
	return names


def _due_reminder_rows(n: int) -> int:
	"""Unsent reminder rows already due on n future Confirmed bookings (what the 5-minute step should send)."""
	now = utcnow()
	rows = frappe.db.sql(
		"select name from `tabScheduler Booking` where status = 'Confirmed' and start_utc > %s order by start_utc limit %s", (now + timedelta(days=2), n)
	)
	vals = [
		(f"{name[3:19]}d{secrets.token_hex(2)}", now, now, "Administrator", "Guest", 0, 90, name, gen.BOOKING, "reminders", "Invitee", now - timedelta(minutes=1), None)
		for (name,) in rows
	]
	if vals:
		frappe.db.bulk_insert(gen.REM, gen.REM_FIELDS, vals)
	frappe.db.commit()  # nosemgrep
	return len(vals)


def _timed(fn) -> tuple[float, object, SqlLog]:
	with SqlLog() as log:
		t = time.perf_counter()
		res = fn()
		ms = (time.perf_counter() - t) * 1000
	return ms, res, log


def sec_jobs(fx, repeat=10, **kw) -> dict:
	from benchpress_scheduler.engine import booking as engine
	from benchpress_scheduler.engine import tasks as etasks
	from benchpress_scheduler.jobs import tasks as jtasks

	out = {}
	now = utcnow()
	# the reminder scan: the select alone (what runs every 5 minutes even when nothing is due)
	dead = frappe.db.sql(
		"select count(*) from `tabScheduler Booking Reminder` where sent_at_utc is null and due_at_utc <= %s", now
	)[0][0]
	out["reminder_scan.select"] = _strip(measure("_due_reminders", lambda: etasks._due_reminders(utcnow(), 200), repeat=repeat, explain_top=1))
	out["reminder_scan.unsent_past_due_rows"] = dead
	made = _due_reminder_rows(50)
	ms, sent, log = _timed(lambda: etasks.send_reminders(utcnow()))
	out["reminder_scan.send"] = {"due_rows_seeded": made, "sent": sent, "ms": round(ms, 1), "per_reminder_ms": round(ms / max(1, sent), 2), "queries": log.count}
	# pending expiry and completion, each with a seeded backlog
	n_back = max(200, kw.get("backlog", 0) or 0, int(frappe.db.count(gen.BOOKING) * 0.001))
	pend = _backlog("pending", n_back)
	sel = measure(
		"expire select",
		lambda: frappe.get_all(gen.BOOKING, filters={"status": "Pending", "expires_at_utc": ("<=", utcnow())}, pluck="name", order_by="expires_at_utc asc", limit=200),
		repeat=repeat,
	)
	out["expire_pending.select"] = _strip(sel)
	ms, n, log = _timed(lambda: engine.expire_pending(now=utcnow()))
	left = frappe.db.count(gen.BOOKING, {"name": ("in", pend), "status": "Pending"})
	out["expire_pending.sweep"] = {"backlog": len(pend), "handled": n, "left": left, "ms": round(ms, 1), "per_booking_ms": round(ms / max(1, n), 2), "queries": log.count}
	conf = _backlog("confirmed", n_back)
	sel = measure(
		"complete select",
		lambda: frappe.get_all(gen.BOOKING, filters={"status": "Confirmed", "end_utc": ("<=", utcnow())}, pluck="name", order_by="end_utc asc", limit=200),
		repeat=repeat,
	)
	out["complete_finished.select"] = _strip(sel)
	ms, n, log = _timed(lambda: engine.complete_finished(now=utcnow()))
	left = frappe.db.count(gen.BOOKING, {"name": ("in", conf), "status": "Confirmed"})
	out["complete_finished.sweep"] = {"backlog": len(conf), "handled": n, "left": left, "ms": round(ms, 1), "per_booking_ms": round(ms / max(1, n), 2), "queries": log.count}
	# the every-minute sweep (enqueue is off in this process)
	out["sweep"] = _strip(measure("sweep", jtasks.sweep, repeat=max(3, repeat // 2), explain_top=2))
	# what the daily purge would remove (the purge itself: purge_run)
	days = (frappe.db.get_value("Logs To Clear", {"parent": "Log Settings", "ref_doctype": "Scheduler Job"}, "days") or 7)
	cutoff = utcnow() - timedelta(days=int(days))
	out["purge.eligible_rows"] = frappe.db.count(gen.JOB, {"status": ("in", ["Sent", "Skipped", "Dead", "Failed"]), "modified": ("<", cutoff)})
	q = (
		"select name from `tabScheduler Job` where status in ('Sent','Skipped','Dead','Failed') and modified < %s limit 1000"
	)
	out["purge.select_explain"] = explain(q, (cutoff,))
	t = time.perf_counter()
	frappe.db.sql(q, (cutoff,))
	out["purge.select_ms"] = round((time.perf_counter() - t) * 1000, 2)
	return out


def purge_run(label: str = "small") -> dict:
	"""The daily activity-log purge over the generated backlog. Deletes most job rows: run it last."""
	guard()
	from benchpress_scheduler.benchpress_scheduler.doctype.scheduler_job import scheduler_job

	before = frappe.db.count(gen.JOB)
	days = (frappe.db.get_value("Logs To Clear", {"parent": "Log Settings", "ref_doctype": "Scheduler Job"}, "days") or 7)
	cutoff = utcnow() - timedelta(days=int(days))
	eligible = frappe.db.count(gen.JOB, {"status": ("in", ["Sent", "Skipped", "Dead", "Failed"]), "modified": ("<", cutoff)})
	watch = Watch(ping_every=1)
	watch.check("purge start")
	ms, removed, log = _timed(lambda: scheduler_job.SchedulerJob.clear_old_logs(int(days)))
	watch.check("purge end")
	out = {
		"jobs_before": before,
		"eligible": eligible,
		"removed": removed,
		"jobs_after": frappe.db.count(gen.JOB),
		"seconds": round(ms / 1000, 1),
		"rows_per_second": round(removed / max(0.001, ms / 1000)),
		"queries": log.count,
		"slowest": [{"ms": round(m, 1), "sql": one_line(q, 300)} for m, q, _v in log.top(3)],
		"capped_by_max_batches": removed >= scheduler_job.CLEAR_BATCH * scheduler_job.CLEAR_MAX_BATCHES,
		"watch": watch.summary(),
	}
	write_json(f"purge_{label}_{time.strftime('%Y%m%d-%H%M%S')}", out)
	log_line = json.dumps(out, default=str)
	print(log_line[:3000], flush=True)
	return out


# ------------------------------------------------------------------------------------------------ integrity
def sec_integrity(fx, **kw) -> dict:
	"""Whole-data invariants: no host has two active bookings that overlap (group sessions excepted); every booking
	has a host row; every round robin booking's assigned host rotates on its event type (or is a generator row on a
	type it was a member of)."""
	t = time.perf_counter()
	rows = frappe.db.sql(
		"""select h.host, b.start_utc, b.end_utc, b.name from `tabScheduler Booking Host` h
		join `tabScheduler Booking` b on b.name = h.parent and h.parenttype = 'Scheduler Booking'
		where b.status in ('Pending', 'Confirmed') and b.kind != 'Group'
		order by h.host, b.start_utc""",
	)
	overlaps, prev = [], None
	for host, s, e, name in rows:
		if prev and prev[0] == host and s < prev[2]:
			overlaps.append({"host": host, "a": prev[3], "b": name, "a_end": prev[2], "b_start": s})
		if not prev or prev[0] != host or e > prev[2]:
			prev = (host, s, e, name)
	no_host = frappe.db.sql(
		"""select count(*) from `tabScheduler Booking` b where not exists
		(select 1 from `tabScheduler Booking Host` h where h.parent = b.name and h.parenttype = 'Scheduler Booking')"""
	)[0][0]
	dup_keys = frappe.db.sql(
		"select count(*) from (select lock_key from `tabScheduler Booking Host` where lock_key is not null group by lock_key having count(*) > 1) x"
	)[0][0]
	rr_bad = frappe.db.sql(
		"""select count(*) from `tabScheduler Booking` b join `tabScheduler Booking Host` h on h.parent = b.name and h.role = 'Assigned'
		where b.kind = 'Round robin' and b.status in ('Pending','Confirmed') and not exists (select 1 from `tabScheduler Event Host` e
		where e.parent = b.event_type and e.parenttype = 'Scheduler Event Type' and e.host = h.host and e.role = 'Rotating')"""
	)[0][0]
	sample = _sample_reads(200)
	ok = not overlaps and no_host == 0 and dup_keys == 0 and rr_bad == 0 and not sample["problems"]
	return {
		"sample_reads": sample,
		"active_host_rows_checked": len(rows),
		"double_bookings": len(overlaps),
		"double_booking_examples": overlaps[:5],
		"bookings_without_host_row": no_host,
		"duplicate_lock_keys": dup_keys,
		"active_rr_assigned_not_rotating": rr_bad,
		"ms": round((time.perf_counter() - t) * 1000, 1),
		"verdict": "pass" if ok else "FAIL",
	}


def _sample_reads(n: int) -> dict:
	"""Generated bookings read back through the app: the document loads, its own validate() passes and recomputes
	the same lock keys and host-row starts that are stored, the host API and the guest view render it."""
	import random

	from benchpress_scheduler.api import host as host_api
	from benchpress_scheduler.engine import booking as engine

	rnd = random.Random(7)
	names = set()
	for _ in range(n * 2):
		row = frappe.db.sql("select name from `tabScheduler Booking` where name >= %s order by name limit 1", "bk_%024x" % rnd.getrandbits(96))
		if row:
			names.add(row[0][0])
		if len(names) >= n:
			break
	problems = []
	for name in sorted(names):
		try:
			frappe.set_user("Administrator")
			doc = frappe.get_doc(gen.BOOKING, name)
			stored = {r.name: (r.lock_key, r.booking_start_utc) for r in doc.hosts}
			doc.validate()
			for r in doc.hosts:
				if stored[r.name] != (r.lock_key, r.booking_start_utc):
					problems.append({"name": name, "row": r.name, "stored": stored[r.name], "validate": (r.lock_key, r.booking_start_utc)})
			engine.public_view(doc)
			as_user(_admin_user())
			host_api.get_booking(name)
		except Exception as exc:
			problems.append({"name": name, "error": f"{type(exc).__name__}: {str(exc)[:200]}"})
		finally:
			frappe.db.rollback()
			frappe.set_user("Administrator")
	return {"checked": len(names), "problems": problems[:20], "problem_count": len(problems)}


def _admin_user() -> str:
	return read_json(gen.STATE)["fixtures"]["admin"]


# ---------------------------------------------------------------------------------------------- explain set
def explain_set(label: str = "small") -> dict:
	"""The `explain` section on its own, written to explain_<label>.json."""
	guard()
	out = sec_explain(read_json(gen.STATE)["fixtures"])
	write_json(f"explain_{label}", out)
	print(json.dumps(out, default=str)[:8000], flush=True)
	return out


def sec_explain(fx, **kw) -> dict:
	"""Time and EXPLAIN of the hot queries found in the code review (as the app writes them, and the proposed
	rewrites next to them), with real parameters."""
	now = utcnow()
	rot = tuple(fx["rot_hosts"])
	bench = tuple(frappe.get_all("Scheduler Event Host", filters={"parent": fx["ev_rr50"]}, pluck="host"))
	qs = {
		"assign.open_meeting_counts (LB)": (
			"""select h.host, b.name, b.kind, b.session_key from `tabScheduler Booking` b join `tabScheduler Booking Host` h
			on h.parent = b.name and h.parenttype = 'Scheduler Booking' where h.host in %(h)s and h.role in ('Assigned','Organizer')
			and b.status in ('Pending','Confirmed') and b.start_utc > %(now)s""",
			{"h": rot, "now": now},
		),
		"PROPOSED open_meeting_counts with a host-row window": (
			"""select h.host, b.name, b.kind, b.session_key from `tabScheduler Booking Host` h straight_join `tabScheduler Booking` b
			on h.parent = b.name and h.parenttype = 'Scheduler Booking' where h.host in %(h)s and h.booking_start_utc > %(now)s
			and h.role in ('Assigned','Organizer') and b.status in ('Pending','Confirmed') and b.start_utc > %(now)s""",
			{"h": rot, "now": now},
		),
		"admin.upcoming_by_host (list_hosts)": (
			"""select h.host, count(distinct b.name) from `tabScheduler Booking Host` h join `tabScheduler Booking` b
			on h.parent = b.name and h.parenttype = 'Scheduler Booking' where h.host in %(h)s and b.status in ('Pending','Confirmed')
			and b.end_utc > %(now)s group by h.host""",
			{"h": bench, "now": now},
		),
		"slots._load_bookings (rr50, one month)": (
			"""select b.name, b.event_type, b.start_utc, b.end_utc, h.host from `tabScheduler Booking Host` h join `tabScheduler Booking` b
			on h.parent = b.name and h.parenttype = 'Scheduler Booking' where h.host in %(h)s and (h.booking_start_utc is null or
			(h.booking_start_utc < %(hi)s and h.booking_start_utc > %(lo2)s)) and b.status in ('Pending','Confirmed')
			and b.start_utc < %(hi)s and b.end_utc > %(lo)s""",
			{"h": bench, "lo": now, "hi": now + timedelta(days=45), "lo2": now - timedelta(days=2)},
		),
		"tasks._due_reminders": (
			"""select r.name, r.parent from `tabScheduler Booking Reminder` r join `tabScheduler Booking` b on r.parent = b.name
			and r.parenttype = 'Scheduler Booking' where r.sent_at_utc is null and r.due_at_utc <= %(now)s and b.status = 'Confirmed'
			and b.start_utc > %(now)s order by r.due_at_utc limit 200""",
			{"now": now},
		),
		"host.list_bookings past count, as frappe.get_list writes it (IFNULL)": (
			"""select count(*) from `tabScheduler Booking` where status in ('Confirmed','Completed','No-show')
			and ifnull(end_utc, '0001-01-01 00:00:00.000000') <= %(now)s""",
			{"now": now},
		),
		"PROPOSED past count without IFNULL (ignore_ifnull=True)": (
			"""select count(*) from `tabScheduler Booking` where status in ('Confirmed','Completed','No-show') and end_utc <= %(now)s""",
			{"now": now},
		),
		"host.list_bookings past first page, as get_list writes it": (
			"""select name from `tabScheduler Booking` where status in ('Confirmed','Completed','No-show')
			and ifnull(end_utc, '0001-01-01 00:00:00.000000') <= %(now)s order by start_utc desc, name asc limit 20""",
			{"now": now},
		),
		"host.list_bookings past deep page (offset 10000)": (
			"""select name from `tabScheduler Booking` where status in ('Confirmed','Completed','No-show')
			and ifnull(end_utc, '0001-01-01 00:00:00.000000') <= %(now)s order by start_utc desc, name asc limit 20 offset 10000""",
			{"now": now},
		),
		"PROPOSED _due_reminders driven by the reminder index": (
			"""select straight_join r.name, r.parent from `tabScheduler Booking Reminder` r join `tabScheduler Booking` b on r.parent = b.name
			and r.parenttype = 'Scheduler Booking' where r.sent_at_utc is null and r.due_at_utc <= %(now)s and b.status = 'Confirmed'
			and b.start_utc > %(now)s order by r.due_at_utc limit 200""",
			{"now": now},
		),
		"install.sync_host_starts (every migrate), as a read": (
			"""select count(*) from `tabScheduler Booking Host` h join `tabScheduler Booking` b on b.name = h.parent
			where h.parenttype = 'Scheduler Booking' and (h.booking_start_utc is null or h.booking_start_utc != b.start_utc)""",
			{},
		),
		"integrations.list_jobs p1": ("select name from `tabScheduler Job` order by modified desc, name desc limit 25", {}),
		"integrations.list_jobs provider=zoho": (
			"select name from `tabScheduler Job` where lower(provider) = 'zoho' order by modified desc, name desc limit 25",
			{},
		),
		"jobs.purge select": (
			"select name from `tabScheduler Job` where status in ('Sent','Skipped','Dead','Failed') and modified < %(c)s limit 1000",
			{"c": now - timedelta(days=7)},
		),
		"permissions.booking_query host list": (
			"""select name from `tabScheduler Booking` where status = 'Confirmed' and end_utc > %(now)s and `tabScheduler Booking`.`name` in
			(select `parent` from `tabScheduler Booking Host` where `parenttype` = 'Scheduler Booking' and `host` = %(h)s)
			order by start_utc asc, name asc limit 20""",
			{"now": now, "h": fx["busy_host"]},
		),
	}
	out = {}
	for name, (q, v) in qs.items():
		t = time.perf_counter()
		try:
			frappe.db.sql(q, v)
			ms = round((time.perf_counter() - t) * 1000, 2)
		except Exception as exc:
			ms = f"error {exc}"
		out[name] = {"ms": ms, "explain": explain(q, v)}
	return out
