"""Calls through Frappe's REST functions (`frappe.client`) as one user, the way the screens save and read the app's
doctypes. The controllers check every field; a refusal carries `sched_error.data.fields = {field: message}`."""

import frappe
from frappe import client


def call_as(user: str, fn, *args, **kwargs):
	frappe.set_user(user)
	frappe.local.response = frappe._dict(docs=[])
	try:
		return fn(*args, **kwargs)
	finally:
		frappe.set_user("Administrator")


def status_of(user: str, fn, *args, **kwargs) -> int:
	try:
		call_as(user, fn, *args, **kwargs)
		return 200
	except Exception as exc:  # noqa: BLE001
		return int(getattr(exc, "http_status_code", 500))


def fields_of(test, user: str, fn, *args, **kwargs) -> dict:
	"""The {field: message} map of a refused save (fails the test when the save is not refused)."""
	try:
		call_as(user, fn, *args, **kwargs)
	except frappe.ValidationError as exc:
		test.assertEqual(exc.http_status_code, 417)
		error = frappe.local.response.get("sched_error") or {}
		test.assertEqual(error.get("code"), "INVALID", str(exc))
		fields = error["data"]["fields"]
		test.assertIsInstance(fields, dict)
		return fields
	test.fail("expected a validation error")


insert = client.insert
set_value = client.set_value
delete = client.delete
get = client.get
get_list = client.get_list
get_value = client.get_value
