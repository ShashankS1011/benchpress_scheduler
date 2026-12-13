"""Booking history on Frappe's Version records (findings 1.8): the Version owner is the actor, entries a desk edit
leaves are skipped, a deleted booking takes its Versions along, and the patch moves the old child table rows.

Uses t72.* users and t72-* slugs; committed (the patch test runs DDL, which commits), removed in tearDownClass."""

from datetime import datetime, timedelta

import frappe
from frappe.tests import IntegrationTestCase

from benchpress_scheduler.engine import history
from benchpress_scheduler.patches import booking_history_to_version as patch
from benchpress_scheduler.tests.test_doctypes import make_booking, make_event, make_host, make_user

HOST = "t72.host@example.com"
OLD = "Scheduler Booking History"
START = datetime(2030, 3, 4, 9, 0)


class TestBookingHistory(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		frappe.set_user("Administrator")
		make_user(HOST, ["Scheduler Host"])
		cls.host = make_host(HOST, "t72-host")
		cls.event = make_event(host=cls.host.name, slug="t72-call").insert(ignore_permissions=True)
		frappe.db.commit()  # nosemgrep

	@classmethod
	def tearDownClass(cls):
		frappe.set_user("Administrator")
		frappe.db.rollback()
		for name in frappe.get_all("Scheduler Booking", filters={"event_type": cls.event.name}, pluck="name"):
			frappe.delete_doc("Scheduler Booking", name, force=True, ignore_permissions=True)
		frappe.delete_doc("Scheduler Event Type", cls.event.name, force=True, ignore_permissions=True)
		frappe.delete_doc("Scheduler Host", cls.host.name, force=True, ignore_permissions=True)
		frappe.delete_doc("User", HOST, force=True, ignore_permissions=True)
		frappe.db.commit()  # nosemgrep
		super().tearDownClass()

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.db.rollback()

	def booking(self, hour=9, **kw):
		start = START.replace(hour=hour)
		return make_booking(self.event.name, self.host.name, start=start, end=start + timedelta(minutes=30), created_at_utc=START - timedelta(days=1), **kw)

	def versions(self, name):
		return frappe.get_all("Version", filters={"ref_doctype": "Scheduler Booking", "docname": name}, fields=["owner", "data"])

	# -- writes
	def test_an_invitee_change_is_written_as_guest_whoever_is_signed_in(self):
		doc = self.booking(hour=10)
		frappe.set_user(HOST)
		doc.status = "Cancelled"
		history.set_entry(doc, "cancelled", "invitee", from_start=doc.start_utc, note="Demo reason")
		doc.save(ignore_permissions=True, ignore_version=False)
		self.assertEqual(frappe.session.user, HOST, "the signed-in user is back after the Version")
		self.assertEqual(doc.modified_by, HOST)
		[version] = self.versions(doc.name)
		self.assertEqual(version.owner, "Guest")
		self.assertIn('"changed":[["status","Confirmed","Cancelled"]', version.data.replace(" ", ""))
		last = history.get_entries(doc)[-1]
		self.assertEqual((last.action, last.actor, last.from_start_utc, last.note), ("cancelled", "Guest", doc.start_utc, "Demo reason"))

	def test_a_host_change_keeps_the_signed_in_user(self):
		doc = self.booking(hour=11)
		frappe.set_user(HOST)
		doc.status = "Cancelled"
		history.set_entry(doc, "cancelled", HOST, from_start=doc.start_utc)
		doc.save(ignore_permissions=True, ignore_version=False)
		self.assertEqual([version.owner for version in self.versions(doc.name)], [HOST])

	def test_a_desk_edit_without_an_action_is_left_out(self):
		doc = self.booking(hour=12)
		doc.invitee_name = "Demo Renamed"
		doc.save(ignore_permissions=True, ignore_version=False)
		self.assertEqual(len(self.versions(doc.name)), 1, "track_changes wrote the Version")
		self.assertEqual([entry.action for entry in history.get_entries(doc)], ["created"])

	def test_the_created_entry_comes_from_the_booking(self):
		doc = self.booking(hour=13)
		[created] = history.get_entries(doc)
		self.assertEqual((created.actor, created.at_utc, created.to_start_utc), ("Guest", START - timedelta(days=1), doc.start_utc))
		self.assertFalse(self.versions(doc.name), "an insert writes no Version")
		host_made = self.booking(hour=14, created_by="Host")
		self.assertEqual(history.get_entries(host_made)[0].actor, "Administrator")  # inserted by this session's user

	def test_a_direct_entry_keeps_its_time_and_user(self):
		doc = self.booking(hour=15)
		at = START + timedelta(hours=2)
		history.add_entry(doc.name, "completed", at=at, changed=[("status", "Confirmed", "Completed")], from_start=doc.start_utc)
		last = history.get_entries(doc)[-1]
		self.assertEqual((last.action, last.actor, last.at_utc, last.from_start_utc), ("completed", "Administrator", at, doc.start_utc))

	def test_deleting_a_booking_deletes_its_versions(self):
		doc = self.booking(hour=16)
		history.add_entry(doc.name, "completed", from_start=doc.start_utc)
		frappe.delete_doc("Scheduler Booking", doc.name, force=True, ignore_permissions=True)
		self.assertFalse(self.versions(doc.name))

	# -- the patch
	def test_patch_moves_the_old_rows_and_drops_the_table(self):
		first, second = self.booking(hour=9), self.booking(hour=10, uid="bk_" + "7" * 24)
		frappe.db.commit()  # nosemgrep: the DDL below commits anyway
		self.make_old_table()
		try:
			moved = START.replace(hour=10)
			rows = [
				("t72h1", first.name, START - timedelta(days=1), "invitee", "created", None, START, ""),
				("t72h2", first.name, START - timedelta(hours=5), "host", "rescheduled", START, moved, ""),
				("t72h3", first.name, START - timedelta(hours=4), HOST, "cancelled", moved, None, "Demo reason"),
				("t72h4", second.name, START + timedelta(hours=1), "system", "completed", START.replace(hour=10), None, ""),
			]
			old = frappe.qb.DocType(OLD)
			insert = frappe.qb.into(old).columns(
				old.name, old.creation, old.parent, old.parenttype, old.parentfield, old.idx,
				old.at_utc, old.actor, old.action, old.from_start_utc, old.to_start_utc, old.note,
			)  # fmt: skip
			for idx, (name, parent, at, actor, action, from_start, to_start, note) in enumerate(rows):
				insert = insert.insert(name, at, parent, "Scheduler Booking", "history", idx + 1, at, actor, action, from_start, to_start, note)
			insert.run()
			frappe.db.commit()  # nosemgrep
			self.assertEqual(patch.copy_history(), 4)
			self.assertEqual(patch.copy_history(), 4, "a second run reads the same rows")
			self.assertEqual(len(self.versions(first.name)), 3, "and inserts nothing twice")
			patch.execute()
			self.assertFalse(frappe.db.table_exists(OLD, cached=False))
			patch.execute()  # nothing left to do
		finally:
			frappe.db.sql_ddl(f"drop table if exists `tab{OLD}`")
		entries = history.get_entries(frappe.get_doc("Scheduler Booking", first.name))
		self.assertEqual(
			[(entry.action, entry.actor, entry.at_utc, entry.from_start_utc, entry.to_start_utc, entry.note) for entry in entries],
			[
				("created", "Guest", START - timedelta(days=1), None, START, ""),
				("rescheduled", HOST, START - timedelta(hours=5), START, moved, ""),  # "host": the booking's first host
				("cancelled", HOST, START - timedelta(hours=4), moved, None, "Demo reason"),
			],
		)
		[completed] = history.get_entries(frappe.get_doc("Scheduler Booking", second.name))[1:]
		self.assertEqual((completed.action, completed.actor), ("completed", "Administrator"))

	def make_old_table(self):
		stamp = "timestamp(6)" if frappe.db.db_type == "postgres" else "datetime(6)"
		frappe.db.sql_ddl(f"drop table if exists `tab{OLD}`")
		frappe.db.sql_ddl(
			f"""create table `tab{OLD}` (
				name varchar(140) primary key, creation {stamp}, parent varchar(140), parenttype varchar(140),
				parentfield varchar(140), idx int, at_utc {stamp}, actor varchar(140), action varchar(140),
				from_start_utc {stamp}, to_start_utc {stamp}, note text
			)"""
		)
