"""T-16: a host's profile, schedules, event types and teams (plan §3.3), saved and read through Frappe's REST
(`frappe.client`, findings 1.2): the controllers check every field, the permission hooks keep a host to their own rows.

Run: bench --site scheduler.localhost run-tests --app benchpress_scheduler --module benchpress_scheduler.tests.test_api_host
Fixtures use t16.* users and t16-* slugs and are committed, then removed in tearDownClass."""

import frappe
from frappe.tests import IntegrationTestCase

from frappe.api.v2 import copy_doc

from benchpress_scheduler.api import host as api
from benchpress_scheduler.tests import rest
from benchpress_scheduler.tests.test_doctypes import make_booking, make_host, make_user

A, B, C, ADM = "t16.a@example.com", "t16.b@example.com", "t16.c@example.com", "t16.admin@example.com"
FUTURE = "2031-03-03 09:00:00"
FUTURE_END = "2031-03-03 09:30:00"
WEEK = [{"weekday": d, "start_time": "09:00", "end_time": "17:00"} for d in ("Monday", "Tuesday")]
HOST_FIELDS = ["name", "display_name", "slug", "bio", "time_format", "timezone", "is_active"]


def as_user(user):
	frappe.set_user(user)


class TestApiHost(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		frappe.set_user("Administrator")
		cls._cleanup()
		for email, roles in ((A, ["Scheduler Host"]), (B, ["Scheduler Host"]), (C, ["Scheduler Host"]), (ADM, ["Scheduler Admin"])):
			make_user(email, roles)
		cls.ha = make_host(A, "t16-host-a")
		cls.hb = make_host(B, "t16-host-b")
		cls.hc = make_host(C, "t16-host-c")
		cls.team = frappe.get_doc(
			{"doctype": "Scheduler Team", "title": "T16 Team", "slug": "t16-team",
			 "members": [{"host": cls.ha.name, "is_manager": 1}, {"host": cls.hb.name, "is_manager": 0}]}
		).insert(ignore_permissions=True)
		frappe.db.commit()  # nosemgrep: fixtures must survive the user switches of these tests

	@classmethod
	def _cleanup(cls):
		hosts = frappe.get_all("Scheduler Host", filters={"user": ("like", "t16.%")}, pluck="name")
		teams = frappe.get_all("Scheduler Team", filters={"slug": ("like", "t16-%")}, pluck="name")
		events = frappe.get_all("Scheduler Event Type", filters={"host": ("in", hosts or ["~none~"])}, pluck="name")
		events += frappe.get_all("Scheduler Event Type", filters={"team": ("in", teams or ["~none~"])}, pluck="name")
		for name in frappe.get_all("Scheduler Booking", filters={"event_type": ("in", events or ["~none~"])}, pluck="name"):
			frappe.delete_doc("Scheduler Booking", name, force=True, ignore_permissions=True)
		for dt, names in (
			("Scheduler Event Type", events),
			("Scheduler Team", teams),
			("Scheduler Schedule", frappe.get_all("Scheduler Schedule", filters={"host": ("in", hosts or ["~none~"])}, pluck="name")),
		):
			for name in names:
				frappe.delete_doc(dt, name, force=True, ignore_permissions=True)
		for name in hosts:
			frappe.delete_doc("Scheduler Host", name, force=True, ignore_permissions=True)
		for user in frappe.get_all("User", filters={"email": ("like", "t16.%")}, pluck="name"):
			frappe.delete_doc("User", user, force=True, ignore_permissions=True)
		frappe.db.commit()  # nosemgrep

	@classmethod
	def tearDownClass(cls):
		frappe.set_user("Administrator")
		frappe.db.rollback()
		cls._cleanup()
		super().tearDownClass()

	def setUp(self):
		frappe.set_user("Administrator")

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.db.rollback()

	# -- profile -----------------------------------------------------------------------------------------
	def profile(self, user=A):
		"""The screen reads the host by name (boot data): a host may not filter hosts by `user`."""
		name = frappe.db.get_value("Scheduler Host", {"user": user}, "name")
		return rest.call_as(user, rest.get_value, "Scheduler Host", HOST_FIELDS, {"name": name})

	def test_a_host_never_reads_another_hosts_address(self):
		"""`user` (the email address) is at permission level 2: admins read it, hosts do not, not even to filter."""
		rows = rest.call_as(A, rest.get_list, "Scheduler Host", fields=["name", "user", "display_name"], filters={"is_active": 1}, limit_page_length=50)
		self.assertTrue(rows)
		self.assertFalse(any(row.get("user") for row in rows))
		self.assertIsNone(rest.call_as(A, rest.get, "Scheduler Host", self.hb.name).get("user"))
		with self.assertRaises(frappe.PermissionError):
			rest.call_as(A, rest.get_list, "Scheduler Host", fields=["name"], filters={"user": B})
		rows = rest.call_as(ADM, rest.get_list, "Scheduler Host", fields=["name", "user"], filters={"user": B})
		self.assertEqual([row["user"] for row in rows], [B])

	def test_profile_roundtrip_and_slug_rules(self):
		self.assertEqual(self.profile()["slug"], "t16-host-a")
		out = rest.call_as(A, rest.set_value, "Scheduler Host", self.ha.name,
			{"display_name": "Host Ay", "bio": "<b>Hi</b>", "time_format": "24h", "timezone": "Europe/Berlin"})
		self.assertEqual((out["display_name"], out["bio"], out["time_format"]), ("Host Ay", "Hi", "24 h"))
		for slug in ("team", "r", "e", "embed", "api", "assets", "Bad Slug", "ab", "-abc"):
			self.assertEqual(list(rest.fields_of(self, A, rest.set_value, "Scheduler Host", self.ha.name, "slug", slug)), ["slug"], slug)
		self.assertEqual(
			rest.fields_of(self, A, rest.set_value, "Scheduler Host", self.ha.name, "slug", "t16-host-b"),
			{"slug": "This slug is already taken."},
		)
		self.assertIn("timezone", rest.fields_of(self, A, rest.set_value, "Scheduler Host", self.ha.name, "timezone", "Mars/Base"))
		self.assertEqual(rest.call_as(A, rest.set_value, "Scheduler Host", self.ha.name, "slug", "t16-host-a2")["slug"], "t16-host-a2")

	def test_profile_cannot_touch_protected_fields(self):
		rest.call_as(A, rest.set_value, "Scheduler Host", self.ha.name, {"user": B, "is_active": 0})
		doc = frappe.get_doc("Scheduler Host", self.ha.name)
		self.assertEqual((doc.user, doc.is_active), (A, 1))
		with self.assertRaises(frappe.PermissionError):  # another host's profile
			rest.call_as(A, rest.set_value, "Scheduler Host", self.hb.name, "bio", "x")

	# -- schedules ---------------------------------------------------------------------------------------
	def schedule(self, user=A, host=None, **kw):
		data = {"doctype": "Scheduler Schedule", "host": host or self.ha.name, "title": "Work", "timezone": "UTC", "hours": WEEK, **kw}
		return rest.call_as(user, rest.insert, data)

	def schedule_list(self, user):
		return rest.call_as(user, rest.get_list, "Scheduler Schedule",
			fields=["name", "is_default", {"hours": ["weekday", "start_time", "end_time"]}], limit_page_length=100)

	def test_schedule_save_list_roundtrip(self):
		out = self.schedule(
			title="Work", timezone="Europe/Berlin", hours=WEEK + [{"weekday": "Friday", "start_time": "09:00", "end_time": "24:00"}],
			overrides=[{"date_from": "2031-12-25", "is_unavailable": 1},
				{"date_from": "2031-12-30", "date_to": "2031-12-31", "start_time": "10:00", "end_time": "12:00"}],
		)
		self.assertEqual(out["is_default"], 1)
		self.assertEqual(str(frappe.get_doc("Scheduler Schedule", out["name"]).hours[2].end_time), "23:59:59")
		self.assertEqual(str(out["overrides"][1]["date_to"]), "2031-12-31")
		self.assertEqual(str(out["overrides"][0]["date_to"]), "2031-12-25")  # one day
		rows = self.schedule_list(A)
		self.assertEqual([s["name"] for s in rows], [out["name"]])
		self.assertEqual([h["weekday"] for h in rows[0]["hours"]], ["Monday", "Tuesday", "Friday"])
		self.assertEqual(self.schedule_list(B), [])

	def test_schedule_errors_name_the_day(self):
		def hours_error(hours, **kw):
			fields = rest.fields_of(self, A, rest.insert,
				{"doctype": "Scheduler Schedule", "host": self.ha.name, "title": "W", "timezone": "UTC", "hours": hours, **kw})
			return fields

		overlap = WEEK + [{"weekday": "Tuesday", "start_time": "16:00", "end_time": "18:00"}]
		self.assertIn("Tuesday", hours_error(overlap)["hours"])
		self.assertIn("Wednesday", hours_error([{"weekday": "Wednesday", "start_time": "17:00", "end_time": "09:00"}])["hours"])
		self.assertIn("Thursday", hours_error([{"weekday": "Thursday", "start_time": "9am", "end_time": "17:00"}])["hours"])
		self.assertIn("hours", hours_error([{"weekday": "Sunday", "start_time": "09:00", "end_time": "09:00"}]))
		self.assertIn("timezone", hours_error([], timezone="Nowhere/Land"))
		self.assertEqual(set(hours_error(overlap, title="", timezone="Nowhere/Land")), {"title", "timezone", "hours"})

	def test_schedule_other_host_is_403(self):
		mine = self.schedule(title="Mine")
		with self.assertRaises(frappe.PermissionError):
			rest.call_as(B, rest.set_value, "Scheduler Schedule", mine["name"], {"title": "Hijack", "hours": []})
		with self.assertRaises(frappe.PermissionError):
			rest.call_as(B, rest.delete, "Scheduler Schedule", mine["name"])
		with self.assertRaises(frappe.PermissionError):
			self.schedule(user=B, host=self.ha.name, title="For A")
		with self.assertRaises(frappe.PermissionError):
			rest.call_as(B, rest.get, "Scheduler Schedule", mine["name"])
		rest.call_as(A, rest.delete, "Scheduler Schedule", mine["name"])
		self.assertFalse(frappe.db.exists("Scheduler Schedule", mine["name"]))

	def test_schedule_in_use_is_not_deleted(self):
		sch = self.schedule(title="Used")
		self._make(slug="t16-uses", schedule=sch["name"])
		with self.assertRaises(frappe.ValidationError) as ctx:
			rest.call_as(A, rest.delete, "Scheduler Schedule", sch["name"])
		self.assertIn("used by 1 event type", str(ctx.exception))

	# -- event types -------------------------------------------------------------------------------------
	def _make(self, user=A, host=None, **kw):
		data = {"doctype": "Scheduler Event Type", "owner_kind": "Host", "host": host or self.ha.name, "title": "Intro",
			"slug": "t16-intro", "kind": "One-on-one", "duration_minutes": 30, "location_type": "Jitsi", **kw}
		if user == B and not host:
			data["host"] = self.hb.name
		return rest.call_as(user, rest.insert, data)

	def full(self, user, name):
		return rest.call_as(user, api.get_event_type, name)

	def test_event_type_create_edit_list(self):
		et = self._make(questions=[{"key": "company", "label": "Company", "type": "short text", "required": 1}],
			reminders=[{"minutes_before": 60, "recipient": "Both"}])
		self.assertEqual(et["route_key"], "h/t16-host-a/t16-intro")
		self.assertEqual(et["questions"][0]["key"], "company")
		self.assertEqual(self.full(A, et["name"])["owner_label"], "T16-Host-A")
		again = rest.call_as(A, rest.set_value, "Scheduler Event Type", et["name"], {"title": "Intro 2", "questions": []})
		self.assertEqual((again["title"], again["questions"]), ("Intro 2", []))
		rows = rest.call_as(A, api.list_event_types, "mine")
		self.assertEqual([r["name"] for r in rows], [et["name"]])
		self.assertEqual(rows[0]["url"], "/book/h/t16-host-a/t16-intro")
		self.assertEqual(rest.call_as(B, api.list_event_types, "mine"), [])
		self.assertNotIn(et["name"], [r["name"] for r in rest.call_as(B, api.list_event_types, "all")])

	def test_event_type_limits_slug_keys_location(self):
		bad = [
			({"duration_minutes": 4}, "duration_minutes"), ({"duration_minutes": 721}, "duration_minutes"),
			({"buffer_before_min": 7}, "buffer_before_min"), ({"buffer_after_min": 125}, "buffer_after_min"),
			({"min_notice_minutes": -1}, "min_notice_minutes"), ({"window_days": 0}, "window_days"),
			({"window_days": 731}, "window_days"), ({"max_per_day": 1001}, "max_per_day"),
			({"color": "red"}, "color"), ({"slug": "team-x!"}, "slug"), ({"slug": "Not Valid"}, "slug"),
			({"questions": [{"key": "a", "label": "A", "type": "short text"}, {"key": "a", "label": "B", "type": "short text"}]}, "questions"),
			({"questions": [{"key": "Bad Key", "label": "A", "type": "short text"}]}, "questions"),
			({"questions": [{"key": "q%d" % i, "label": "Q", "type": "short text"} for i in range(21)]}, "questions"),
			({"reminders": [{"minutes_before": 60, "recipient": "Both"}] * 2}, "reminders"),
			({"location_type": "Custom link", "location_value": "http://insecure.example.com"}, "location_value"),
			({"location_type": "Google Meet"}, "location_type"),
			({"location_type": "Teams meeting"}, "location_type"),
		]
		for extra, field in bad:
			self.assertIn(field, rest.fields_of(self, A, self._make, **extra), str(extra)[:60])
		self.assertEqual(self._make(slug="t16-once")["slug"], "t16-once")
		self.assertIn("slug", rest.fields_of(self, A, self._make, slug="t16-once"))  # unique per owner
		# the same slug for another host is fine
		self.assertEqual(self._make(user=B, slug="t16-once")["route_key"], "h/t16-host-b/t16-once")

	def test_every_wrong_field_is_named_at_once(self):
		fields = rest.fields_of(self, A, self._make, title="", duration_minutes=9999, color="red", window_days=0)
		self.assertEqual(set(fields), {"title", "duration_minutes", "color", "window_days"})

	def test_event_type_other_host_403(self):
		et = self._make()
		for call in (
			lambda: rest.set_value("Scheduler Event Type", et["name"], "title", "Hijack"),
			lambda: rest.get("Scheduler Event Type", et["name"]),
			lambda: api.get_event_type(et["name"]),
			lambda: rest.delete("Scheduler Event Type", et["name"]),
			lambda: copy_doc("Scheduler Event Type", et["name"], ignore_no_copy=False),
			lambda: rest.set_value("Scheduler Event Type", et["name"], "is_active", 0),
			lambda: rest.insert({"doctype": "Scheduler Event Type", "owner_kind": "Host", "host": self.ha.name,
				"title": "For A", "slug": "t16-fora", "kind": "One-on-one"}),
		):
			with self.assertRaises(frappe.PermissionError):
				rest.call_as(B, call)
		self.assertEqual(frappe.db.get_value("Scheduler Event Type", et["name"], ["title", "is_active"]), ("Intro", 1))

	def test_team_event_manager_yes_member_no(self):
		team_rows = [{"host": self.ha.name, "role": "Rotating"}, {"host": self.hb.name, "role": "Rotating"}]
		team_type = {"doctype": "Scheduler Event Type", "owner_kind": "Team", "team": self.team.name, "title": "Team call",
			"slug": "t16-team-call", "kind": "Round robin", "location_type": "Jitsi", "hosts": team_rows}
		et = rest.call_as(A, rest.insert, team_type)  # A manages the team
		self.assertEqual(et["route_key"], "t/t16-team/t16-team-call")
		self.assertEqual(self.full(A, et["name"])["owner_label"], "T16 Team")
		self.assertEqual({h["role"] for h in et["hosts"]}, {"Rotating"})
		self.assertEqual(rest.call_as(A, rest.set_value, "Scheduler Event Type", et["name"], "title", "Renamed")["title"], "Renamed")
		# B, a plain member, may read, may not write
		self.assertEqual(self.full(B, et["name"])["title"], "Renamed")
		# DR1-08: each host row carries its photo ('' when none) for the Team tab's list
		frappe.db.set_value("Scheduler Host", self.ha.name, "photo", "/files/t16-a.png")
		self.assertEqual([h["photo"] for h in self.full(B, et["name"])["hosts"]], ["/files/t16-a.png", ""])
		frappe.db.set_value("Scheduler Host", self.ha.name, "photo", None)
		self.assertIn(et["name"], [r["name"] for r in rest.call_as(B, api.list_event_types, "team")])
		for call in (
			lambda: rest.set_value("Scheduler Event Type", et["name"], "title", "No"),
			lambda: rest.delete("Scheduler Event Type", et["name"]),
			lambda: rest.insert({**team_type, "slug": "t16-new", "kind": "Collective"}),
		):
			with self.assertRaises(frappe.PermissionError):
				rest.call_as(B, call)
		with self.assertRaises(frappe.PermissionError):  # C is outside the team
			rest.call_as(C, api.get_event_type, et["name"])
		self.assertEqual(rest.call_as(C, api.list_event_types, "team"), [])
		self.assertIn("hosts", rest.fields_of(self, A, rest.set_value, "Scheduler Event Type", et["name"],
			"hosts", [{"host": self.hc.name, "role": "Rotating"}]))  # hosts must be team members

	def test_saving_hosts_keeps_stored_priority_and_weight(self):
		"""R2-03, plan §3 (no data loss): a save keeps each existing host's stored priority and weight, whatever the
		payload says (D-2: nothing reads them); a new host takes the defaults."""
		et = rest.call_as(A, rest.insert, {"doctype": "Scheduler Event Type", "owner_kind": "Team", "team": self.team.name,
			"title": "Keep rows", "slug": "t16-keep-rows", "kind": "Round robin", "location_type": "Jitsi",
			"hosts": [{"host": self.ha.name, "role": "Rotating"}]})
		row = frappe.get_doc("Scheduler Event Type", et["name"]).hosts[0]
		frappe.db.set_value("Scheduler Event Host", row.name, {"priority": "High", "weight": 300})

		def stored():
			return {r.host: (r.role, r.priority, r.weight) for r in frappe.get_doc("Scheduler Event Type", et["name"]).hosts}

		def save(values):
			rest.call_as(A, rest.set_value, "Scheduler Event Type", et["name"], values)

		save({"hosts": [{"host": self.hb.name, "role": "Rotating"}, {"host": self.ha.name, "role": "Fixed", "priority": "Low", "weight": 5}]})
		self.assertEqual(stored(), {self.ha.name: ("Fixed", "High", 300), self.hb.name: ("Rotating", "Medium", 100)})
		self.assertEqual([r["host"] for r in self.full(A, et["name"])["hosts"]], [self.hb.name, self.ha.name])
		# a save that does not send hosts leaves the rows alone; dropping and re-adding a host starts it from the defaults
		save({"title": "Keep rows 2"})
		self.assertEqual(stored()[self.ha.name], ("Fixed", "High", 300))
		save({"hosts": [{"host": self.hb.name, "role": "Rotating"}]})
		save({"hosts": [{"host": self.hb.name, "role": "Rotating"}, {"host": self.ha.name, "role": "Rotating"}]})
		self.assertEqual(stored()[self.ha.name], ("Rotating", "Medium", 100))

	def test_duplicate_through_the_copy_route_and_switch_active(self):
		"""Duplicate is REST v2 `/copy` (no no_copy fields) posted back as a new event type."""
		et = self._make(questions=[{"key": "q1", "label": "Q", "type": "short text"}])

		def duplicate():
			copy = rest.call_as(A, copy_doc, "Scheduler Event Type", et["name"], ignore_no_copy=False)
			self.assertNotIn("route_key", copy)
			self.assertFalse(copy.get("is_demo"))
			copy.update({"title": "Intro (copy)", "slug": "", "is_active": 0})
			return rest.call_as(A, rest.insert, copy)

		first = duplicate()
		self.assertNotEqual(first["name"], et["name"])
		self.assertEqual((first["is_active"], first["slug"], first["title"]), (0, "intro-copy", "Intro (copy)"))
		self.assertEqual(first["questions"][0]["key"], "q1")
		self.assertEqual(duplicate()["slug"], "intro-copy-2")
		self.assertEqual(rest.call_as(A, rest.set_value, "Scheduler Event Type", first["name"], "is_active", 1)["is_active"], 1)
		self.assertEqual(rest.call_as(A, rest.set_value, "Scheduler Event Type", first["name"], "is_active", 0)["is_active"], 0)

	def test_delete_refused_with_bookings(self):
		et = self._make(slug="t16-del")
		make_booking(et["name"], self.ha.name, start=FUTURE, end=FUTURE_END, uid="bk_" + "d" * 24)
		with self.assertRaises(frappe.ValidationError) as ctx:
			rest.call_as(A, rest.delete, "Scheduler Event Type", et["name"])
		self.assertIn("1 upcoming booking", str(ctx.exception))
		self.assertTrue(frappe.db.exists("Scheduler Event Type", et["name"]))
		frappe.db.set_value("Scheduler Booking", "bk_" + "d" * 24, "status", "Cancelled")
		with self.assertRaises(frappe.LinkExistsError) as ctx:  # past or cancelled bookings still point at it
			rest.call_as(A, rest.delete, "Scheduler Event Type", et["name"])
		self.assertEqual(str(ctx.exception), "This event type has past bookings and cannot be deleted. Turn it off instead.")
		et2 = self._make(slug="t16-del2")
		rest.call_as(A, rest.delete, "Scheduler Event Type", et2["name"])
		self.assertFalse(frappe.db.exists("Scheduler Event Type", et2["name"]))

	def test_hosts_picker_reads_active_hosts(self):
		rows = rest.call_as(A, rest.get_list, "Scheduler Host", fields=["name", "display_name", "photo"],
			filters={"is_active": 1}, order_by="display_name asc", limit_page_length=500)
		self.assertIn(self.hb.name, {r["name"] for r in rows})
		frappe.db.set_value("Scheduler Host", self.hc.name, "is_active", 0)
		rows = rest.call_as(A, rest.get_list, "Scheduler Host", fields=["name"], limit_page_length=500)
		self.assertNotIn(self.hc.name, {r["name"] for r in rows})  # another host who is off is not read

	# -- teams -------------------------------------------------------------------------------------------
	def test_team_visibility_and_edit(self):
		self.assertEqual([t["name"] for t in rest.call_as(B, api.list_teams)], [self.team.name])
		team = rest.call_as(B, rest.get, "Scheduler Team", self.team.name)
		self.assertEqual({m["host"] for m in team["members"]}, {self.ha.name, self.hb.name})
		self.assertFalse(rest.call_as(B, api.list_teams)[0]["can_manage"])
		with self.assertRaises(frappe.PermissionError):
			rest.call_as(B, rest.set_value, "Scheduler Team", self.team.name, "title", "Mine now")
		self.assertEqual(rest.call_as(C, api.list_teams), [])
		with self.assertRaises(frappe.PermissionError):
			rest.call_as(C, rest.get, "Scheduler Team", self.team.name)
		with self.assertRaises(frappe.PermissionError):  # only an admin creates teams
			rest.call_as(A, rest.insert, {"doctype": "Scheduler Team", "title": "New team", "slug": "t16-new-team"})
		made = rest.call_as(ADM, rest.insert, {"doctype": "Scheduler Team", "title": "Admin team", "slug": "t16-admin-team",
			"members": [{"host": self.hc.name, "is_manager": 1}]})
		self.assertEqual(made["members"][0]["is_manager"], 1)
		for slug in ("team", "api"):
			self.assertIn("slug", rest.fields_of(self, ADM, rest.set_value, "Scheduler Team", made["name"], "slug", slug))
		self.assertEqual(
			rest.fields_of(self, ADM, rest.set_value, "Scheduler Team", made["name"], "slug", "t16-team"),
			{"slug": "This slug is already taken."},
		)

	def stored_members(self):
		return sorted(
			(row.host, row.is_manager)
			for row in frappe.get_all("Scheduler Team Member", filters={"parent": self.team.name}, fields=["host", "is_manager"])
		)

	def test_manager_edits_the_team_but_not_its_members(self):
		"""SEC-03: a manager may rename the team; only an admin adds or removes members or changes managers. `members` is
		at permission level 1, so Frappe keeps the stored rows whatever a manager sends."""
		same = [{"host": self.ha.name, "is_manager": 1}, {"host": self.hb.name, "is_manager": 0}]
		stored = self.stored_members()
		out = rest.call_as(A, rest.set_value, "Scheduler Team", self.team.name, {"title": "T16 Team renamed", "members": same})
		self.assertEqual(out["title"], "T16 Team renamed")
		for members in (
			same + [{"host": self.hc.name, "is_manager": 0}],  # add a host from outside the team
			[{"host": self.ha.name, "is_manager": 1}],  # remove a member
			[{"host": self.ha.name, "is_manager": 1}, {"host": self.hb.name, "is_manager": 1}],  # promote a member
		):
			rest.call_as(A, rest.set_value, "Scheduler Team", self.team.name, "members", members)
			self.assertEqual(self.stored_members(), stored, members)
		out = rest.call_as(ADM, rest.set_value, "Scheduler Team", self.team.name,
			{"title": "T16 Team", "members": same + [{"host": self.hc.name, "is_manager": 0}]})
		self.assertEqual(len(out["members"]), 3)
		out = rest.call_as(ADM, rest.set_value, "Scheduler Team", self.team.name, "members", same)
		self.assertEqual(len(out["members"]), 2)

	def test_a_manager_cannot_change_a_member_row_through_rest_v2(self):
		"""The member row itself (REST v2 on Scheduler Team Member): write needs permission level 1 on the parent's
		`members`, which a manager does not have; a delete through frappe.client saves the parent, which keeps the rows."""
		from frappe.api.v2 import delete_doc, update_doc

		row = frappe.db.get_value("Scheduler Team Member", {"parent": self.team.name, "host": self.hb.name}, "name")
		stored = self.stored_members()
		frappe.set_user(A)
		frappe.local.form_dict = frappe._dict(is_manager=1, host=self.hc.name)
		try:
			with self.assertRaises(frappe.PermissionError):
				update_doc("Scheduler Team Member", row)
		finally:
			frappe.local.form_dict = frappe._dict()
			frappe.set_user("Administrator")
		self.assertEqual(self.stored_members(), stored)
		frappe.set_user(A)
		try:
			delete_doc("Scheduler Team Member", row)
		except frappe.PermissionError:
			pass
		finally:
			frappe.set_user("Administrator")
		self.assertEqual(self.stored_members(), stored)

	def test_guest_and_wrong_role(self):
		for call in (
			lambda: rest.get_list("Scheduler Host", fields=["name"]),
			lambda: rest.get_list("Scheduler Schedule", fields=["name"]),
			lambda: rest.get_list("Scheduler Event Type", fields=["name"]),
			lambda: rest.get_list("Scheduler Team", fields=["name"]),
			lambda: rest.get("Scheduler Team", self.team.name),
			api.list_teams,
			lambda: api.list_event_types("all"),
		):
			with self.assertRaises(frappe.PermissionError):
				rest.call_as("Guest", call)

	def test_lists_use_get_list_with_fields(self):
		import inspect
		import re

		src = inspect.getsource(api)
		self.assertNotIn("get_all(", src)
		for call in re.findall(r"frappe\.get_list\((.*?)\n\t\)", src, re.S):
			self.assertIn("fields=", call)
