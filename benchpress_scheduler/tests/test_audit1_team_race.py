"""Audit run 1, X-d1842c00ea: a team save that removes a member and an event type save that lists that member must not
both succeed, or the removed host keeps a row in the team's event type and stays bookable.

The fixtures are COMMITTED (a second database connection must see them) and removed in tearDownClass through
factory.cleanup (marker t37). MariaDB only: the row-lock behaviour is tested here, not on Postgres, which runs
REPEATABLE READ where a locking read does not see rows committed after the transaction's first read."""

import threading
from unittest import mock

import frappe
from frappe.tests import IntegrationTestCase

from benchpress_scheduler.tests import factory

HOLD_SECONDS = 1.5
FAILED_LOCK_OR_CHECK = (frappe.ValidationError, frappe.QueryDeadlockError, frappe.QueryTimeoutError)


def in_second_connection(fn, results: dict, key: str, started: threading.Event):
	"""Run ``fn`` on its own database connection; it sets ``started`` once it holds its row locks."""
	site, sites_path = frappe.local.site, frappe.local.sites_path

	def target():
		try:
			frappe.init(site=site, sites_path=sites_path)
			frappe.connect()
			frappe.set_user("Administrator")
			frappe.flags.in_test = True
			try:
				results[key] = ("ok", fn(started))
			except BaseException as error:
				results[key] = ("error", error)
		finally:
			frappe.destroy()

	thread = threading.Thread(target=target)
	thread.start()
	return thread


class TestTeamRace(IntegrationTestCase):
	@classmethod
	def tearDownClass(cls):
		factory.cleanup()
		super().tearDownClass()

	def setUp(self):
		"""Rebuilt for every test: the two-connection tests commit a team without H."""
		frappe.set_user("Administrator")
		factory.cleanup()
		self.host_a = factory.make_host(factory.make_user("t37.race.a@example.com", ["Scheduler Host"]), "t37-race-a").name
		self.host_h = factory.make_host(factory.make_user("t37.race.h@example.com", ["Scheduler Host"]), "t37-race-h").name
		self.team = factory.make_team("T37 race", "t37-race", [(self.host_a, True), (self.host_h, False)]).name
		self.event = factory.make_event(team=self.team, kind="Collective", hosts=[{"host": self.host_a, "role": "Fixed"}]).name
		frappe.db.commit()  # nosemgrep

	def tearDown(self):
		frappe.db.rollback()

	def event_hosts(self) -> set:
		return set(frappe.get_all("Scheduler Event Host", filters={"parent": self.event}, pluck="host"))

	def test_a_removed_member_cannot_be_added_to_the_teams_event_type(self):
		"""Sequential: the team is saved without H, then an event type save that adds H is refused."""
		team = frappe.get_doc("Scheduler Team", self.team)
		team.members = [row for row in team.members if row.host == self.host_a]
		team.save()
		event = frappe.get_doc("Scheduler Event Type", self.event)
		event.append("hosts", {"host": self.host_h, "role": "Fixed"})
		with self.assertRaises(frappe.ValidationError):
			event.save()

	def test_check_hosts_locks_the_team_and_its_members(self):
		event = frappe.get_doc("Scheduler Event Type", self.event)
		real = frappe.db.get_value
		with mock.patch.object(frappe.db, "get_value", wraps=real) as get_value:
			event.check_hosts()
		locked = [call for call in get_value.call_args_list if call.args[:2] == ("Scheduler Team", self.team)]
		self.assertTrue(locked and locked[0].kwargs.get("for_update"))

	def test_an_event_type_save_waits_for_a_team_save_that_removes_the_member(self):
		"""Two connections: the team save holds its row locks with H already deleted, uncommitted. The event type
		save in this connection must wait for it, then see H gone and refuse; before the fix it read H as a member
		from a plain read and went through."""
		started, release = threading.Event(), threading.Event()
		results: dict = {}

		def remove_member(started_event):
			team = frappe.get_doc("Scheduler Team", self.team)
			team.members = [row for row in team.members if row.host == self.host_a]
			team.save()
			started_event.set()
			release.wait(20)
			frappe.db.commit()  # nosemgrep

		thread = in_second_connection(remove_member, results, "team", started)
		try:
			self.assertTrue(started.wait(20))
			threading.Timer(HOLD_SECONDS, release.set).start()
			event = frappe.get_doc("Scheduler Event Type", self.event)
			event.append("hosts", {"host": self.host_h, "role": "Fixed"})
			with self.assertRaises(FAILED_LOCK_OR_CHECK):
				event.save()
		finally:
			release.set()
			thread.join(30)
		self.assertEqual(results["team"][0], "ok", results["team"])
		frappe.db.rollback()
		self.assertEqual(self.event_hosts(), {self.host_a})
		self.assertEqual(set(frappe.get_all("Scheduler Team Member", filters={"parent": self.team}, pluck="host")), {self.host_a})

	def test_a_team_save_waits_for_an_event_type_save_that_lists_the_member(self):
		"""Two connections, the other way round: an event type that lists H as its only host is saved but not yet
		committed. The team save that removes H must wait for it and read it, then be refused (H would be its last
		host); a plain read from an older snapshot would not see it and would leave H's row in a team that dropped H."""
		results: dict = {}
		started = threading.Event()

		def remove_member(_started):
			team = frappe.get_doc("Scheduler Team", self.team)
			team.members = [row for row in team.members if row.host == self.host_a]
			team.save()
			frappe.db.commit()  # nosemgrep

		factory.make_event(team=self.team, kind="Collective", hosts=[{"host": self.host_h, "role": "Fixed"}])
		thread = in_second_connection(remove_member, results, "team", started)
		threading.Event().wait(HOLD_SECONDS)
		frappe.db.commit()  # nosemgrep
		thread.join(30)
		members = set(frappe.get_all("Scheduler Team Member", filters={"parent": self.team}, pluck="host"))
		event_types = frappe.get_all("Scheduler Event Type", filters={"team": self.team}, pluck="name")
		listed = set(frappe.get_all("Scheduler Event Host", filters={"parent": ("in", event_types)}, pluck="host"))
		self.assertFalse(self.host_h not in members and self.host_h in listed, (results, members, listed))
		self.assertEqual(results["team"][0], "error")
