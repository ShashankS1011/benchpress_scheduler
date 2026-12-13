"""Security audit run-1, WP4 (F-f8ebfb53e9): the upcoming counts of the event type list follow the caller's reach.

Run: bench --site scheduler.localhost run-tests --app benchpress_scheduler --module benchpress_scheduler.tests.test_audit1_reach
Uses the t37 factory world; committed, removed in tearDownClass.
"""

from datetime import timedelta
from unittest import mock

import frappe
from frappe.tests import IntegrationTestCase

from benchpress_scheduler.api import host as api
from benchpress_scheduler.tests import factory

HOST_ROW = "Scheduler Booking Host"


class TestUpcomingCountsFollowReach(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls.world = world = factory.build_world()
		with mock.patch.object(frappe, "enqueue", lambda *args, **kwargs: None):
			second = factory.book(world.event_rr.name, world.start + timedelta(hours=3), 41).booking
		# one round-robin booking on the manager, one on the plain member
		frappe.db.set_value(HOST_ROW, {"parent": world.booking_team.name}, "host", world.host_m.name)
		frappe.db.set_value(HOST_ROW, {"parent": second.name}, "host", world.host_a.name)
		frappe.db.commit()  # nosemgrep

	@classmethod
	def tearDownClass(cls):
		frappe.set_user("Administrator")
		factory.cleanup()
		frappe.db.commit()  # nosemgrep
		super().tearDownClass()

	def counts(self, persona):
		frappe.set_user(self.world.emails[persona])
		return api.upcoming_by_event([self.world.event_rr.name]).get(self.world.event_rr.name, 0)

	def test_upcoming_counts_follow_booking_reach(self):
		self.assertEqual(self.counts("host_a"), 1)  # a member sees their own booking, not the team's two
		self.assertEqual(self.counts("manager"), 2)
		self.assertEqual(self.counts("admin"), 2)
		self.assertEqual(self.counts("host_b"), 0)

	def test_list_event_types_shows_the_same_counts(self):
		frappe.set_user(self.world.emails["host_a"])
		rows = {row["id"] if "id" in row else row["name"]: row for row in api.list_event_types("team")}
		self.assertEqual(rows[self.world.event_rr.name]["upcoming"], 1)

	def test_staff_screens_are_not_given_a_stored_outside_photo(self):
		frappe.set_user("Administrator")
		frappe.db.set_value("Scheduler Host", self.world.host_a.name, "photo", "https://tracker.example.net/p.png")
		frappe.db.set_value("Scheduler Host", self.world.host_m.name, "photo", "/files/m.png")
		self.addCleanup(lambda: frappe.db.rollback())
		photos = api._host_photos([self.world.host_a.name, self.world.host_m.name])
		self.assertEqual(photos, {self.world.host_m.name: "/files/m.png"})
