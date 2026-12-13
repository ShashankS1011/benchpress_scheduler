"""A-01 (assignment rules plan §3): the Scheduler Assignment Rule doctype, the event type's assignment_method and
rr_last_host, the booking's assignment_rule, the patch, and who may read or write a rule.

Run: bench --site scheduler.localhost run-tests --app benchpress_scheduler --module benchpress_scheduler.tests.test_assignment_rule_doctype

Fixtures carry the marker `tar` (users tar.*@example.com, host slugs tar-*, team slugs tar-team-*). They are made in
setUpClass and never committed: IntegrationTestCase rolls the class back at the end. Each test runs inside a
savepoint that tearDown rolls back.
"""

from datetime import datetime, timedelta

import frappe
from frappe.tests import IntegrationTestCase

from benchpress_scheduler.benchpress_scheduler.doctype.scheduler_assignment_rule.scheduler_assignment_rule import (
	RuleError,
)
from benchpress_scheduler.patches import round_robin_assignment_method

RULE = "Scheduler Assignment Rule"
P = "tar"
_n = [0]


def _uniq() -> int:
	_n[0] += 1
	return _n[0]


def _user(tag: str, roles: list[str]) -> str:
	email = f"{P}.{tag}@example.com"
	if frappe.db.exists("User", email):
		frappe.delete_doc("User", email, force=True, ignore_permissions=True)
	frappe.get_doc(
		{"doctype": "User", "email": email, "first_name": "Demo", "last_name": tag, "send_welcome_email": 0,
		 "enabled": 1, "roles": [{"role": r} for r in roles]}
	).insert(ignore_permissions=True)
	return email


def _host(tag: str):
	return frappe.get_doc(
		{"doctype": "Scheduler Host", "user": _user(tag, ["Scheduler Host"]), "slug": f"{P}-{tag}",
		 "display_name": f"Demo {tag}", "timezone": "UTC"}
	).insert(ignore_permissions=True)


def _event(team: str, kind: str, rows: list[dict], questions: list[dict] | None = None, **kw):
	i = _uniq()
	return frappe.get_doc(
		{"doctype": "Scheduler Event Type", "owner_kind": "Team", "team": team, "title": f"Demo {kind} {i}",
		 "slug": f"{P}-ev-{i}", "kind": kind, "duration_minutes": 30, "min_notice_minutes": 0, "window_days": 60,
		 "hosts": rows, "questions": questions or [], **kw}
	).insert(ignore_permissions=True)


PRODUCT = {"key": "product", "label": "Which product is this about?", "type": "dropdown", "options": "Hardware\nSoftware\nBilling"}
TOPIC = {"key": "topic", "label": "What is it about?", "type": "short text"}


class TestAssignmentRuleDoctype(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		frappe.set_user("Administrator")
		for n in frappe.get_all(RULE, filters={"title": ("like", "Demo rule%")}, pluck="name"):
			frappe.delete_doc(RULE, n, force=True, ignore_permissions=True)
		cls.h1, cls.h2, cls.h3, cls.h4 = (_host(t) for t in ("one", "two", "three", "four"))
		cls.admin = _user("admin", ["Scheduler Admin"])
		cls.sysmgr = _user("sysmgr", ["System Manager"])
		cls.team = frappe.get_doc(
			{"doctype": "Scheduler Team", "title": "Demo team", "slug": f"{P}-team-{frappe.generate_hash(length=6).lower()}",
			 "members": [{"host": h.name} for h in (cls.h1, cls.h2, cls.h3, cls.h4)]}
		).insert(ignore_permissions=True)
		rot = lambda *hs: [{"host": h.name, "role": "Rotating"} for h in hs]  # noqa: E731
		# rr1 and rr2 ask "product"; rr3 asks only "topic"; h4 is a fixed host on rr1 and rotating on rr3 only
		cls.rr1 = _event(cls.team.name, "Round robin", rot(cls.h1, cls.h2, cls.h3) + [{"host": cls.h4.name, "role": "Fixed"}], [PRODUCT, TOPIC])
		cls.rr2 = _event(cls.team.name, "Round robin", rot(cls.h2, cls.h3), [PRODUCT])
		cls.rr3 = _event(cls.team.name, "Round robin", rot(cls.h4), [TOPIC])
		cls.coll = _event(cls.team.name, "Collective", [{"host": cls.h1.name, "role": "Fixed"}])

	def setUp(self):
		frappe.set_user("Administrator")
		frappe.db.savepoint("tar_test")

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.db.rollback(save_point="tar_test")
		frappe.local.message_log = []

	# -- helpers -----------------------------------------------------------------------------------------
	def data(self, **kw):
		base = {
			"doctype": RULE, "title": f"Demo rule {_uniq()}", "rule": "Round Robin", "priority": 10,
			"event_types": [{"event_type": self.rr1.name}],
			"question_key": "product", "answer_values": "Hardware",
			"hosts": [{"host": self.h2.name}, {"host": self.h3.name}],
		}
		base.update(kw)
		return base

	def make(self, **kw):
		return frappe.get_doc(self.data(**kw)).insert()

	def refused(self, field: str, **kw) -> RuleError:
		with self.assertRaises(RuleError) as ctx:
			self.make(**kw)
		self.assertEqual(ctx.exception.field, field, ctx.exception.fields)
		self.assertIn(field, ctx.exception.fields)
		self.assertTrue(str(ctx.exception).strip())
		return ctx.exception

	# -- schema --------------------------------------------------------------------------------------------
	def test_schema_of_the_rule(self):
		meta = frappe.get_meta(RULE)
		types = {f.fieldname: (f.fieldtype, f.options or "") for f in meta.fields}
		self.assertEqual(types["title"][0], "Data")
		self.assertTrue(meta.get_field("title").reqd and meta.get_field("title").unique)
		self.assertEqual(types["disabled"][0], "Check")
		self.assertEqual(types["priority"][0], "Int")
		self.assertEqual(str(meta.get_field("priority").default), "0")
		self.assertEqual(types["rule"], ("Select", "Round Robin\nLoad Balancing"))
		self.assertTrue(meta.get_field("rule").reqd)
		self.assertEqual(types["event_types"], ("Table MultiSelect", "Scheduler Assignment Rule Event Type"))
		self.assertEqual(types["question_key"][0], "Data")
		self.assertEqual(types["answer_values"][0], "Small Text")
		self.assertEqual(types["days"], ("Table", "Scheduler Assignment Rule Day"))
		self.assertEqual(types["hosts"], ("Table", "Scheduler Assignment Rule Host"))
		self.assertEqual(types["last_host"], ("Link", "Scheduler Host"))
		self.assertTrue(meta.get_field("last_host").read_only)
		self.assertTrue(meta.track_changes)
		self.assertFalse(meta.is_submittable)
		self.assertEqual(frappe.get_meta("Scheduler Assignment Rule Event Type").get_field("event_type").options, "Scheduler Event Type")
		self.assertEqual(
			frappe.get_meta("Scheduler Assignment Rule Day").get_field("day").options,
			"Monday\nTuesday\nWednesday\nThursday\nFriday\nSaturday\nSunday",
		)
		self.assertEqual(frappe.get_meta("Scheduler Assignment Rule Host").get_field("host").options, "Scheduler Host")
		roles = {p.role: p for p in meta.permissions if not p.permlevel}
		self.assertEqual(set(roles), {"System Manager", "Scheduler Admin"})
		for p in roles.values():
			self.assertTrue(p.read and p.write and p.create and p.delete)
		# the pointer is at permission level 1, which nobody may write (only the engine moves it)
		self.assertEqual(meta.get_field("last_host").permlevel, 1)
		pointer = [p for p in meta.permissions if p.permlevel == 1]
		self.assertEqual({p.role for p in pointer}, {"System Manager", "Scheduler Admin"})
		self.assertFalse(any(p.write for p in pointer))

	def test_event_type_and_booking_fields(self):
		ev = frappe.get_meta("Scheduler Event Type")
		method = ev.get_field("assignment_method")
		self.assertEqual((method.fieldtype, method.options, method.default), ("Select", "Round Robin\nLoad Balancing", "Round Robin"))
		self.assertEqual(method.depends_on, "eval:doc.kind=='Round robin'")
		pointer = ev.get_field("rr_last_host")
		self.assertEqual((pointer.fieldtype, pointer.options), ("Link", "Scheduler Host"))
		self.assertTrue(pointer.read_only and pointer.hidden)
		field = frappe.get_meta("Scheduler Booking").get_field("assignment_rule")
		self.assertEqual((field.fieldtype, field.options), ("Link", RULE))
		self.assertTrue(field.read_only)
		kept = frappe.get_meta("Scheduler Booking").get_field("assignment_rule_title")
		self.assertEqual(kept.fieldtype, "Data")
		self.assertTrue(kept.read_only)
		for table in ("Scheduler Event Type", "Scheduler Booking"):
			self.assertTrue(frappe.db.has_column(table, "assignment_method" if table != "Scheduler Booking" else "assignment_rule"))
		# the event host rows keep priority and weight (no data loss)
		self.assertTrue(frappe.db.has_column("Scheduler Event Host", "priority"))
		self.assertTrue(frappe.db.has_column("Scheduler Event Host", "weight"))

	# -- a good rule ---------------------------------------------------------------------------------------
	def test_a_valid_rule_saves_and_is_cleaned(self):
		doc = self.make(
			title="  Demo rule <b>clean</b>  ", rule="Load Balancing", question_key=" Product ",
			answer_values="  hardware \n\nSoftware\nHARDWARE\n", days=[{"day": "Saturday"}, {"day": "Monday"}],
			event_types=[{"event_type": self.rr1.name}, {"event_type": self.rr2.name}],
		)
		self.assertEqual(doc.title, "Demo rule clean")
		self.assertEqual(doc.question_key, "product")
		self.assertEqual(doc.answer_values, "hardware\nSoftware")
		self.assertEqual(doc.priority, 10)
		self.assertEqual(doc.disabled, 0)
		self.assertIsNone(doc.last_host)
		self.assertEqual([r.host for r in doc.hosts], [self.h2.name, self.h3.name])

	def test_no_condition_and_no_days_is_fine(self):
		doc = self.make(question_key="", answer_values="", priority=None)
		self.assertIsNone(doc.question_key)
		self.assertIsNone(doc.answer_values)
		self.assertEqual(doc.priority, 0)
		self.assertEqual(doc.days, [])

	def test_free_text_question_takes_any_answer(self):
		doc = self.make(question_key="topic", answer_values="Invoices\nrefund")
		self.assertEqual(doc.answer_values, "Invoices\nrefund")

	# -- each validation ---------------------------------------------------------------------------------
	def test_title_required_and_unique(self):
		self.assertEqual(str(self.refused("title", title="   ")), "Give the rule a name.")
		first = self.make()
		with self.assertRaises(frappe.UniqueValidationError) as ctx:
			self.make(title=first.title)
		self.assertEqual(str(ctx.exception), "Another rule has this name. Choose another.")
		self.assertEqual(ctx.exception.fields, {"title": "Another rule has this name. Choose another."})

	def test_method_must_be_one_of_two(self):
		for method in ("Weighted Distribution", "Based on Field"):
			with self.assertRaises(frappe.ValidationError):
				self.make(rule=method)

	def test_priority_is_a_whole_number_in_range(self):
		for value in (-1, 1000, "high", 2.5):
			err = self.refused("priority", priority=value)
			self.assertEqual(str(err), "Enter a whole number from 0 to 999.")
		self.assertEqual(self.make(priority="999").priority, 999)

	def test_at_least_one_event_type(self):
		self.assertEqual(str(self.refused("event_types", event_types=[])), "Choose at least one event type.")

	def test_event_types_must_be_round_robin(self):
		err = self.refused("event_types", event_types=[{"event_type": self.rr1.name}, {"event_type": self.coll.name}])
		self.assertEqual(str(err), f"{self.coll.title} is not a round robin event type any more. Remove it.")

	def test_event_type_listed_twice(self):
		self.refused("event_types", event_types=[{"event_type": self.rr1.name}, {"event_type": self.rr1.name}])

	def test_question_must_be_asked_on_every_event_type(self):
		err = self.refused(
			"question_key",
			event_types=[{"event_type": self.rr1.name}, {"event_type": self.rr3.name}],
			hosts=[{"host": self.h2.name}],
		)
		self.assertEqual(str(err), "This question is not on every chosen event type.")
		self.refused("question_key", question_key="no_such_question")

	def test_answers_required_with_a_question(self):
		self.assertEqual(str(self.refused("answer_values", answer_values="")), "Choose at least one answer.")
		self.assertEqual(str(self.refused("answer_values", answer_values=" \n  \n")), "Choose at least one answer.")
		self.assertEqual(str(self.refused("answer_values", question_key="topic", answer_values="")), "Enter at least one answer.")

	def test_answers_need_a_question(self):
		self.refused("question_key", question_key="", answer_values="Hardware")

	def test_an_answer_that_is_no_longer_a_choice_is_kept(self):
		# 44-ux §2.2 row 4: the dialog shows it as "(no longer a choice)"; it never matches, so it does no harm
		doc = self.make(answer_values="Hardware\nFurniture")
		self.assertEqual(doc.answer_values, "Hardware\nFurniture")

	def test_days_valid_and_without_repeats(self):
		err = self.refused("days", days=[{"day": "Monday"}, {"day": "Friday"}, {"day": "Monday"}])
		self.assertIn("Monday", str(err))
		with self.assertRaises(frappe.ValidationError):
			self.make(days=[{"day": "Someday"}])

	def test_at_least_one_host(self):
		self.assertEqual(str(self.refused("hosts", hosts=[])), "Add at least one host.")

	def test_host_listed_twice(self):
		err = self.refused("hosts.1", hosts=[{"host": self.h2.name}, {"host": self.h2.name}])
		self.assertEqual(str(err), "Demo two is already in the list.")

	def test_host_must_be_rotating_on_a_listed_event_type(self):
		# h4 is a fixed host on rr1
		err = self.refused("hosts.1", hosts=[{"host": self.h2.name}, {"host": self.h4.name}])
		self.assertEqual(
			str(err),
			"Demo four is not a rotating host on the chosen event types. Remove them, or choose an event type they rotate on.",
		)
		# h1 rotates on rr1 only, so a rule for rr2 alone cannot use them; every wrong row is reported
		with self.assertRaises(RuleError) as ctx:
			self.make(event_types=[{"event_type": self.rr2.name}], hosts=[{"host": self.h1.name}, {"host": self.h2.name}, {"host": self.h4.name}])
		self.assertEqual(set(ctx.exception.fields), {"hosts.0", "hosts.2"})
		# rotating on one of the listed types is enough
		doc = self.make(event_types=[{"event_type": self.rr1.name}, {"event_type": self.rr2.name}], hosts=[{"host": self.h1.name}])
		self.assertEqual(doc.hosts[0].host, self.h1.name)

	def test_unknown_host_and_event_type(self):
		# Frappe's link check runs before validate on insert; field_errors() (what the admin API calls first)
		# names the field
		doc = frappe.get_doc(self.data(hosts=[{"host": "no-such-host"}], event_types=[{"event_type": "no-such-type"}]))
		self.assertEqual(set(doc.field_errors()), {"hosts.0", "event_types"})
		self.assertRaises(frappe.ValidationError, doc.insert)

	def test_every_wrong_field_is_reported_at_once(self):
		with self.assertRaises(RuleError) as ctx:
			self.make(title="", event_types=[{"event_type": self.coll.name}], days=[{"day": "Monday"}, {"day": "Monday"}], hosts=[])
		self.assertEqual(set(ctx.exception.fields), {"title", "event_types", "days", "hosts"})
		self.assertEqual(ctx.exception.field, "title")
		doc = frappe.get_doc(self.data(hosts=[], days=[{"day": "Monday"}, {"day": "Monday"}]))
		self.assertEqual(set(doc.field_errors()), {"days", "hosts"})
		# one message for the whole save, not one per field
		self.assertLessEqual(len(frappe.local.message_log or []), 1)

	def test_a_rule_error_is_a_validation_error(self):
		self.assertTrue(issubclass(RuleError, frappe.ValidationError))
		self.assertEqual(RuleError.http_status_code, 417)

	# -- pointers -------------------------------------------------------------------------------------------
	def test_last_host_is_moved_only_by_the_engine(self):
		frappe.set_user(self.admin)
		doc = self.make(last_host=self.h3.name)
		self.assertIsNone(doc.last_host)
		frappe.db.set_value(RULE, doc.name, "last_host", self.h2.name)
		doc.reload()
		doc.last_host = self.h3.name
		doc.priority = 20
		doc.save()
		self.assertEqual(frappe.db.get_value(RULE, doc.name, "last_host"), self.h2.name)
		self.assertEqual(frappe.db.get_value(RULE, doc.name, "priority"), 20)

	def test_event_type_assignment_method(self):
		ev = frappe.get_doc("Scheduler Event Type", self.rr2.name)
		self.assertEqual(ev.assignment_method, "Round Robin")
		ev.assignment_method = "Load Balancing"
		ev.save()
		self.assertEqual(frappe.db.get_value("Scheduler Event Type", ev.name, "assignment_method"), "Load Balancing")
		ev.assignment_method = "Weighted Distribution"
		with self.assertRaises(frappe.ValidationError) as ctx:
			ev.save()
		ev.reload()
		ev.assignment_method = ""
		ev.save()
		self.assertEqual(ev.assignment_method, "Round Robin")

	def test_event_type_pointer_is_moved_only_by_the_engine(self):
		frappe.set_user(self.admin)
		ev = frappe.get_doc(
			{"doctype": "Scheduler Event Type", "owner_kind": "Team", "team": self.team.name, "title": f"Demo pointer {_uniq()}",
			 "kind": "Round robin", "hosts": [{"host": self.h2.name, "role": "Rotating"}], "rr_last_host": self.h2.name}
		).insert()
		self.assertIsNone(frappe.db.get_value("Scheduler Event Type", ev.name, "rr_last_host"))
		frappe.db.set_value("Scheduler Event Type", ev.name, "rr_last_host", self.h2.name)
		ev.reload()
		ev.rr_last_host = None
		ev.title = ev.title + " renamed"
		ev.save()
		self.assertEqual(frappe.db.get_value("Scheduler Event Type", ev.name, "rr_last_host"), self.h2.name)

	def test_deleting_an_event_type_drops_it_from_rules(self):
		ev = _event(self.team.name, "Round robin", [{"host": self.h2.name, "role": "Rotating"}], [PRODUCT])
		doc = self.make(event_types=[{"event_type": self.rr2.name}, {"event_type": ev.name}])
		frappe.delete_doc("Scheduler Event Type", ev.name, ignore_permissions=True)
		doc.reload()
		self.assertEqual([r.event_type for r in doc.event_types], [self.rr2.name])

	def test_a_rule_that_assigned_bookings_can_be_deleted(self):
		doc = self.make()
		other = self.make()
		start = datetime(2027, 3, 1, 10, 0) + timedelta(days=_uniq())
		booking = frappe.get_doc(
			{"doctype": "Scheduler Booking", "event_type": self.rr1.name, "kind": "Round robin", "status": "Confirmed",
			 "start_utc": start, "end_utc": start + timedelta(minutes=30), "invitee_name": "Demo Invitee",
			 "invitee_email": f"{P}.invitee@example.com", "hosts": [{"host": self.h2.name, "role": "Organizer"}],
			 "history": [{"at_utc": start, "actor": "invitee", "action": "created", "to_start_utc": start}]}
		).insert(ignore_permissions=True)
		frappe.db.set_value("Scheduler Booking", booking.name, "assignment_rule", doc.name)
		frappe.delete_doc(RULE, doc.name)
		frappe.delete_doc(RULE, other.name)
		self.assertFalse(frappe.db.exists(RULE, doc.name))
		self.assertFalse(frappe.db.exists(RULE, other.name))
		# the booking keeps its host and the rule's title (44-ux §6 "Rule: {0} (deleted)")
		row = frappe.db.get_value("Scheduler Booking", booking.name, ["assignment_rule", "assignment_rule_title"], as_dict=True)
		self.assertIsNone(row.assignment_rule)
		self.assertEqual(row.assignment_rule_title, doc.title)
		self.assertEqual(frappe.get_all("Scheduler Booking Host", filters={"parent": booking.name}, pluck="host"), [self.h2.name])

	# -- patch -----------------------------------------------------------------------------------------------
	def test_patch_sets_round_robin_and_is_idempotent(self):
		frappe.db.sql("update `tabScheduler Event Type` set assignment_method = null where name = %s", self.rr1.name)
		frappe.db.sql("update `tabScheduler Event Type` set assignment_method = 'Load Balancing' where name = %s", self.rr2.name)
		frappe.db.sql("update `tabScheduler Event Type` set assignment_method = 'Old value' where name = %s", self.rr3.name)
		for _ in range(2):
			round_robin_assignment_method.execute()
			got = dict(
				frappe.db.sql(
					"select name, assignment_method from `tabScheduler Event Type` where name in %s",
					[(self.rr1.name, self.rr2.name, self.rr3.name)],
				)
			)
			self.assertEqual(got, {self.rr1.name: "Round Robin", self.rr2.name: "Load Balancing", self.rr3.name: "Round Robin"})
		self.assertEqual(
			frappe.db.count("Scheduler Event Type", {"kind": "Round robin", "assignment_method": ("not in", ["Round Robin", "Load Balancing"])}),
			0,
		)
		lines = [line.strip() for line in open(frappe.get_app_path("benchpress_scheduler", "patches.txt"))]
		post = lines.index("[post_model_sync]")
		self.assertIn("benchpress_scheduler.patches.round_robin_assignment_method", lines[post:])

	# -- permissions ---------------------------------------------------------------------------------------
	def test_a_host_cannot_read_or_write_a_rule(self):
		doc = self.make()
		host = self.h2.user
		frappe.set_user(host)
		for ptype in ("read", "write", "create", "delete"):
			self.assertFalse(frappe.has_permission(RULE, ptype), ptype)
			self.assertFalse(frappe.has_permission(RULE, ptype, doc=doc.name), ptype)
		self.assertRaises(frappe.PermissionError, frappe.get_list, RULE)
		from frappe.client import get as client_get

		self.assertRaises(frappe.PermissionError, client_get, RULE, doc.name)
		self.assertRaises(frappe.PermissionError, frappe.get_doc(self.data()).insert)
		mine = frappe.get_doc(RULE, doc.name)
		mine.priority = 99
		self.assertRaises(frappe.PermissionError, mine.save)
		self.assertRaises(frappe.PermissionError, frappe.delete_doc, RULE, doc.name)
		frappe.set_user("Administrator")
		self.assertEqual(frappe.db.get_value(RULE, doc.name, "priority"), 10)

	def test_scheduler_admin_and_system_manager_manage_rules(self):
		for user in (self.admin, self.sysmgr):
			frappe.set_user(user)
			doc = self.make()
			self.assertIn(doc.name, frappe.get_list(RULE, pluck="name"))
			doc.disabled = 1
			doc.save()
			self.assertEqual(frappe.db.get_value(RULE, doc.name, "disabled"), 1)
			frappe.delete_doc(RULE, doc.name)
			self.assertFalse(frappe.db.exists(RULE, doc.name))
