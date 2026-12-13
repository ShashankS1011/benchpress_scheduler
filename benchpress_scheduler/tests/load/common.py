"""Shared helpers of the load harness: the site guard, the resource watch, timing with SQL capture, EXPLAIN and the
result files."""

from __future__ import annotations

import json
import os
import statistics
import time
import urllib.request
from contextlib import contextmanager
from datetime import date, datetime
from decimal import Decimal

import frappe

PREFIX = "lt"  # every user, slug and title the generator makes starts with this marker
DOMAIN = "example.com"
INVITEE_DOMAIN = "example.net"
PING_URL = "http://127.0.0.1:8000/api/method/ping"
WATCH_HOST = "scheduler.localhost"  # the build teams' site: it must keep answering while we load
# The owner's other site on the same bench: only ever a GET of /api/method/ping, nothing else is sent to it.
WATCH_HOSTS = (WATCH_HOST, "wedding.localhost")
MEM_PAUSE_MB = 1100  # below this much MemAvailable in the container: pause before the next batch
MEM_ABORT_MB = 1000  # owner rule (2026-12-12): under 1 GB available the run stops and reports
MEM_ABORT_GRACE_S = 20  # a short spike is tolerated; under the line for longer than this is fatal


class LoadAbort(RuntimeError):
	"""Resources got critical: the run stops with a reason instead of hurting the shared machine."""


def guard() -> None:
	"""Refuse to run anywhere but the dedicated load site."""
	if not frappe.conf.get("scheduler_load_site"):
		raise RuntimeError(
			f"Refusing to run on {frappe.local.site}: the load harness runs only on a site whose config has "
			"scheduler_load_site = 1 (schedload.localhost)."
		)


def utcnow() -> datetime:
	return datetime.utcnow().replace(microsecond=0)


# ------------------------------------------------------------------------------------------- resource watch
def mem_available_mb() -> int:
	try:
		with open("/proc/meminfo") as f:
			for line in f:
				if line.startswith("MemAvailable:"):
					return int(line.split()[1]) // 1024
	except OSError:
		pass
	return -1


def ping(host: str = WATCH_HOST, timeout: float = 10.0) -> int:
	req = urllib.request.Request(PING_URL, headers={"Host": host})
	try:
		with urllib.request.urlopen(req, timeout=timeout) as resp:
			return resp.status
	except Exception as exc:
		return getattr(exc, "code", 0) or 0


class Watch:
	"""Called between batches: pauses while memory is low, stops when it stays critical or the watched site stops
	answering. Keeps the lowest memory and the ping results for the report."""

	def __init__(self, ping_every: int = 5, log=print):
		self.calls = 0
		self.ping_every = ping_every
		self.min_mem = 10**9
		self.pings = {"ok": 0, "bad": 0}
		self.pauses = 0
		self.log = log

	def check(self, label: str = "") -> None:
		self.calls += 1
		mem = mem_available_mb()
		self.min_mem = min(self.min_mem, mem)
		started, low_since = time.monotonic(), None
		while 0 <= mem < MEM_PAUSE_MB and time.monotonic() - started < 180:
			# wait up to 3 minutes for memory to come back; under the abort line for a whole minute is fatal
			if mem < MEM_ABORT_MB:
				low_since = low_since or time.monotonic()
				if time.monotonic() - low_since > MEM_ABORT_GRACE_S:
					raise LoadAbort(f"MemAvailable stayed under {MEM_ABORT_MB} MB ({mem} MB) at {label}")
			else:
				low_since = None
			self.pauses += 1
			self.log(f"[watch] {label}: MemAvailable {mem} MB, pausing")
			time.sleep(5)
			mem = mem_available_mb()
			self.min_mem = min(self.min_mem, mem)
		if self.calls % self.ping_every == 0:
			for host in WATCH_HOSTS:
				code = ping(host)
				if code != 200:
					for _ in range(3):
						time.sleep(10)
						code = ping(host)
						if code == 200:
							break
				if code == 200:
					self.pings["ok"] += 1
				else:
					self.pings["bad"] += 1
					raise LoadAbort(f"{host} ping answered {code} at {label}")

	def summary(self) -> dict:
		return {"min_mem_available_mb": self.min_mem, "pings": self.pings, "pauses": self.pauses}


# ------------------------------------------------------------------------------------------------ timing
class SqlLog:
	"""Counts and times every statement that goes through frappe.db.sql while active."""

	def __init__(self):
		self.rows: list[tuple[float, str, object]] = []
		self._real = None

	def __enter__(self):
		self._real = real = frappe.db.sql
		rows = self.rows

		def logged(query, values=(), *a, **kw):
			t = time.perf_counter()
			try:
				return real(query, values, *a, **kw)
			finally:
				rows.append(((time.perf_counter() - t) * 1000, str(query), values))

		frappe.db.sql = logged
		return self

	def __exit__(self, *exc):
		frappe.db.sql = self._real
		return False

	@property
	def count(self) -> int:
		return len(self.rows)

	@property
	def total_ms(self) -> float:
		return sum(r[0] for r in self.rows)

	def top(self, n: int = 3) -> list[tuple[float, str, object]]:
		return sorted(self.rows, key=lambda r: -r[0])[:n]


def pct(values: list[float], p: float) -> float:
	"""Nearest-rank percentile."""
	if not values:
		return 0.0
	s = sorted(values)
	k = max(0, min(len(s) - 1, int(round(p / 100 * len(s) + 0.5)) - 1))
	return s[k]


def stats(ms: list[float]) -> dict:
	if not ms:
		return {"n": 0}
	return {
		"n": len(ms),
		"p50_ms": round(statistics.median(ms), 2),
		"p95_ms": round(pct(ms, 95), 2),
		"max_ms": round(max(ms), 2),
		"min_ms": round(min(ms), 2),
		"mean_ms": round(statistics.fmean(ms), 2),
	}


def one_line(sql: str, limit: int = 600) -> str:
	text = " ".join(str(sql).split())
	return text if len(text) <= limit else text[:limit] + " ..."


def explain(query: str, values=()) -> list[dict]:
	"""EXPLAIN of a captured SELECT (compact rows). [] for anything else or when EXPLAIN fails."""
	head = " ".join(str(query).split())[:12].lower()
	if not head.startswith("select") and not head.startswith("(select"):
		return []
	try:
		rows = frappe.db.sql("explain " + str(query), values, as_dict=True)
	except Exception as exc:
		frappe.db.rollback()
		return [{"error": str(exc)[:200]}]
	keep = ("table", "type", "possible_keys", "key", "rows", "filtered", "Extra")
	return [{k: r.get(k) for k in keep} for r in rows]


def measure(name: str, fn, *, repeat: int = 10, warmup: int = 1, explain_top: int = 2, between=None) -> dict:
	"""Run `fn` warmup + repeat times; p50/p95/max over the timed runs, the statement count of the last run, the
	slowest statements of the slowest run with their EXPLAIN. `between` runs (untimed) before every call."""
	for _ in range(warmup):
		if between:
			between()
		fn()
		frappe.db.rollback()
	times, logs, last = [], [], None
	for _ in range(repeat):
		if between:
			between()
		with SqlLog() as log:
			t = time.perf_counter()
			last = fn()
			times.append((time.perf_counter() - t) * 1000)
		logs.append(log)
		frappe.db.rollback()
	slowest = logs[times.index(max(times))] if logs else None
	out = {"name": name, **stats(times), "queries": logs[-1].count if logs else 0}
	if slowest:
		out["sql_ms_slowest_run"] = round(slowest.total_ms, 2)
		out["top_queries"] = [
			{"ms": round(ms, 2), "sql": one_line(q), "explain": explain(q, v) if i < explain_top else []}
			for i, (ms, q, v) in enumerate(slowest.top(3))
		]
	out["_last"] = last
	return out


@contextmanager
def no_enqueue():
	"""Background jobs are not handed to the shared workers: rows are written (that is part of the cost), the RQ
	enqueue after commit is skipped. The scheduler is paused on the load site, so nothing picks them up later."""
	real = frappe.enqueue
	frappe.enqueue = lambda *a, **k: None
	try:
		yield
	finally:
		frappe.enqueue = real


# ------------------------------------------------------------------------------------------------ results
def _default(o):
	if isinstance(o, (datetime, date)):
		return o.isoformat()
	if isinstance(o, Decimal):
		return float(o)
	if isinstance(o, set):
		return sorted(o)
	return str(o)


def result_dir() -> str:
	path = frappe.get_site_path("loadtest")
	os.makedirs(path, exist_ok=True)
	return path


def write_json(name: str, data) -> str:
	path = os.path.join(result_dir(), f"{name}.json")
	with open(path, "w") as f:
		json.dump(data, f, indent=1, default=_default)
	return path


def read_json(name: str, default=None):
	path = os.path.join(result_dir(), f"{name}.json")
	if not os.path.exists(path):
		return default
	with open(path) as f:
		return json.load(f)


def table_sizes() -> list[dict]:
	"""Rows (estimate), data and index MB of the app's tables and the whole site database."""
	rows = frappe.db.sql(
		"""select table_name as t, table_rows as r, round(data_length/1048576, 1) as data_mb,
			round(index_length/1048576, 1) as index_mb
		from information_schema.tables where table_schema = database()
		order by data_length + index_length desc""",
		as_dict=True,
	)
	return rows


def db_size_mb() -> float:
	return float(
		frappe.db.sql(
			"select round(sum(data_length + index_length)/1048576, 1) from information_schema.tables where table_schema = database()"
		)[0][0]
		or 0
	)


def exact_counts() -> dict:
	out = {}
	for t in (
		"Scheduler Booking",
		"Scheduler Booking Host",
		"Version",
		"Scheduler Booking Reminder",
		"Scheduler Job",
		"Scheduler Host",
		"Scheduler Event Type",
		"Scheduler Event Host",
		"Scheduler Team",
		"Scheduler Assignment Rule",
	):
		out[t] = frappe.db.sql(f"select count(*) from `tab{t}`")[0][0]
	return out


def indexes(doctype: str) -> dict[str, list[str]]:
	rows = frappe.db.sql(f"show index from `tab{doctype}`", as_dict=True)
	out: dict[str, list[str]] = {}
	for r in sorted(rows, key=lambda r: (r.Key_name, r.Seq_in_index)):
		out.setdefault(r.Key_name, []).append(r.Column_name)
	return out
