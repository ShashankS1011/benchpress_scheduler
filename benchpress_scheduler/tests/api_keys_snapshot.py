"""The answer-key record of plan §3.8 step 1 (T-06): what every GET method answers, before any backend change.

Run: bench --site scheduler.localhost execute benchpress_scheduler.tests.api_keys_snapshot.run
Output: app/_api_keys_before.json (gitignored). qa/tools/api_diff.py (T-20) compares a later run with it and
fails on an answer key that went missing.

For every GET method of contract_spec.SPEC, as demo.admin@example.com and as demo.host1@example.com, it records
the top-level keys of the answer (for a list: the keys of its first row; for `rows`-style dicts the dict keys).
Where a sample argument names an object (an event type, a booking, a team, a public page) it is swapped for a
real one the caller can see, so the answer is a real one and not a "not found". Every call is rolled back.

It writes no value, only key names and types: no address, token or name of a person lands in the file.
Pass `out` to write elsewhere (the after-run of T-20 writes app/_api_keys_after.json)."""

import importlib
import json
import pathlib

import frappe

from benchpress_scheduler.tests.contract_spec import SPEC

APP_ROOT = pathlib.Path(__file__).resolve().parents[2]
DEFAULT_OUT = APP_ROOT / "_api_keys_before.json"
USERS = {"admin": "demo.admin@example.com", "host": "demo.host1@example.com"}


def _fn(module: str, name: str):
	return getattr(importlib.import_module(f"benchpress_scheduler.api.{module}"), name)


def _shape(value) -> dict:
	"""Key names and types only, never a value."""
	if isinstance(value, dict):
		return {"type": "dict", "keys": sorted(str(k) for k in value)}
	if isinstance(value, list):
		out = {"type": "list", "length": len(value)}
		first = next((r for r in value if isinstance(r, dict)), None)
		if first is not None:
			out["row_keys"] = sorted(str(k) for k in first)
		return out
	return {"type": type(value).__name__}


def _real_objects() -> dict:
	"""Real names the signed-in user can see, to replace the fake sample arguments (read-only lookups)."""
	found: dict = {}
	for scope in ("mine", "team", "all"):
		try:
			rows = _fn("host", "list_event_types")(scope=scope)
		except Exception:
			frappe.clear_last_message()
			continue
		rows = [r for r in rows or [] if isinstance(r, dict)]
		if rows and "event_type" not in found:
			found["event_type"] = rows[0].get("name")
		public = [r for r in rows if r.get("route_key") and r.get("is_active")]
		if public and "event_ref" not in found:
			found["event_ref"] = public[0]["route_key"]
	for tab in ("upcoming", "pending", "past", "cancelled"):
		try:
			res = _fn("host", "list_bookings")(tab=tab)
		except Exception:
			frappe.clear_last_message()
			continue
		rows = res.get("rows", []) if isinstance(res, dict) else []
		if rows:
			found["uid"] = rows[0].get("uid")
			break
	try:
		res = _fn("host", "list_teams")()
		rows = res.get("rows", res) if isinstance(res, dict) else res
		rows = [r for r in rows or [] if isinstance(r, dict)]
		if rows:
			found["team"] = rows[0].get("name")
	except Exception:
		frappe.clear_last_message()
	frappe.db.rollback()
	return {k: v for k, v in found.items() if v}


def _args_for(module: str, name: str, sample: dict, real: dict) -> tuple[dict, bool]:
	args = dict(sample)
	swapped = False
	if module == "host" and name == "get_event_type" and real.get("event_type"):
		args["name"], swapped = real["event_type"], True
	elif module == "host" and name in ("get_booking", "get_reschedule_slots") and real.get("uid"):
		args["uid"], swapped = real["uid"], True
	elif module == "host" and name == "get_team_counts" and real.get("team"):
		args["name"], swapped = real["team"], True
	elif module == "public" and name in ("get_public_page", "get_slots") and real.get("event_ref"):
		args["event_ref"], swapped = real["event_ref"], True
	return args, swapped


def _call(module: str, name: str, args: dict) -> dict:
	frappe.local.response = frappe._dict(docs=[])
	try:
		result = _fn(module, name)(**args)
		return {"status": 200, **_shape(result)}
	except Exception as exc:  # noqa: BLE001 - a refusal is part of the record
		code = (frappe.local.response or {}).get("sched_error", {}).get("code")
		frappe.clear_last_message()
		return {"status": int(getattr(exc, "http_status_code", 500) or 500), "error": code or type(exc).__name__}
	finally:
		frappe.db.rollback()


def run(out: str | None = None):
	target = pathlib.Path(out) if out else DEFAULT_OUT
	gets = [row for row in SPEC if "GET" in row[2]]
	record: dict = {
		"note": "Top-level answer keys of every GET method in contract_spec.SPEC (plan 3.8, T-06). Key names only.",
		"commit_base": "aed3158",
		"methods": len(gets),
		"by_user": {},
	}
	previous = frappe.session.user
	try:
		for label, user in USERS.items():
			if not frappe.db.exists("User", user):
				record["by_user"][label] = {"missing_user": True}
				continue
			frappe.set_user(user)
			real = _real_objects()
			answers = {}
			for module, name, _verbs, _who, _sig, sample in gets:
				args, swapped = _args_for(module, name, sample, real)
				row = _call(module, name, args)
				row["real_object"] = swapped
				answers[f"{module}.{name}"] = row
			record["by_user"][label] = answers
	finally:
		frappe.set_user(previous or "Administrator")
		frappe.db.rollback()
	target.write_text(json.dumps(record, indent=1, sort_keys=True) + "\n")
	print("wrote", target, len(gets), "GET methods x", len(USERS), "users")
