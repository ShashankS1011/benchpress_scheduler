"""Frappe reuse, core: the booking lock on frappe.cache.lock, the JSON field helper, the request-cached permission
lookups, one host query for the guest view and the webhook payload, the batched user type refresh and the job
reasons patch on frappe.qb.

Run: bench --site scheduler.localhost run-tests --module benchpress_scheduler.tests.test_frappe_reuse_core
"""

import time
from datetime import datetime
from unittest import mock

import frappe
from frappe.tests import IntegrationTestCase

from benchpress_scheduler import permissions
from benchpress_scheduler.engine import booking as engine
from benchpress_scheduler.engine.validation import get_json_field
from benchpress_scheduler.integrations import locks, webhooks
from benchpress_scheduler.integrations.base import ProviderError
from benchpress_scheduler.jobs import outbox
from benchpress_scheduler.patches import job_reasons_as_sentences as patch
from benchpress_scheduler.setup import install
from benchpress_scheduler.tests import factory

BOOKING = "bk-reuse-core-lock"


class TestBookingLock(IntegrationTestCase):
	def test_a_second_holder_gets_a_retryable_busy_and_the_lock_is_released(self):
		with locks.booking_lock(BOOKING, "calendar"):
			with self.assertRaises(ProviderError) as busy:
				with locks.booking_lock(BOOKING, "calendar", wait=0):
					self.fail("two holders at once")
		self.assertEqual((busy.exception.code, busy.exception.retryable), ("busy", True))
		self.assertEqual(busy.exception.retry_after, locks.RETRY_AFTER_SECONDS)
		with locks.booking_lock(BOOKING, "calendar", wait=0):
			pass

	def test_scopes_are_apart_and_the_key_names_the_site(self):
		with locks.booking_lock(BOOKING, "calendar"):
			with locks.booking_lock(BOOKING, "calendar:some-host", wait=0):
				pass
		self.assertEqual(locks.lock_name(BOOKING, "calendar"), frappe.cache.make_key(f"bps:calendar|{BOOKING}"))
		self.assertIn(str(frappe.conf.db_name).encode(), locks.lock_name(BOOKING, "calendar"))

	def test_an_error_inside_releases_the_lock(self):
		with self.assertRaises(RuntimeError):
			with locks.booking_lock(BOOKING, "calendar"):
				raise RuntimeError("provider call failed")
		with locks.booking_lock(BOOKING, "calendar", wait=0):
			pass

	def test_the_lock_outlives_rqs_hard_kill(self):
		self.assertGreater(locks.HOLD_SECONDS, outbox.JOB_TIMEOUT + 60)

	def test_a_holder_whose_lock_ran_out_cannot_store_an_id_or_commit(self):
		with mock.patch.object(locks, "HOLD_SECONDS", 0.2):
			with self.assertRaises(ProviderError) as lost:
				with locks.booking_lock(BOOKING, "calendar"):
					locks.check_lock_held()  # still ours
					time.sleep(0.4)
					engine.set_external("no-such-booking", "meet_event", "EVT1")
		self.assertEqual((lost.exception.code, lost.exception.retryable), ("lock_lost", True))
		with self.assertRaises(ProviderError):
			with mock.patch.object(locks, "HOLD_SECONDS", 0.2), locks.booking_lock(BOOKING, "calendar"):
				time.sleep(0.4)  # nothing stored, but the final commit is refused too
		with locks.booking_lock(BOOKING, "calendar", wait=0):
			locks.check_lock_held()
		locks.check_lock_held()  # no lock held: nothing to check


class TestJsonField(IntegrationTestCase):
	def test_text_dict_and_junk(self):
		self.assertEqual(get_json_field('{"a": 1}'), {"a": 1})
		self.assertEqual(get_json_field({"a": 1}).a, 1)
		for junk in (None, "", "not json", "[1, 2]", "3", []):
			self.assertEqual(get_json_field(junk), {}, junk)


class HostsCase(IntegrationTestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		self.users = [factory.make_user(f"{factory.PREFIX}.reuse-core-{i}@example.com", ["Scheduler Host"]) for i in (1, 2)]
		self.hosts = [factory.make_host(user, f"{factory.PREFIX}-reuse-core-{i}") for i, user in enumerate(self.users, 1)]

	def tearDown(self):
		frappe.db.rollback()
		permissions.remove_reach_cache()


class TestReachCache(HostsCase):
	def test_host_and_team_lookups_follow_a_save_in_the_same_request(self):
		user, host = self.users[0], self.hosts[0].name
		self.assertEqual(permissions._my_host(user), host)
		self.assertEqual(permissions._my_teams(host, managers_only=True), ())
		with self.assertQueryCount(0):
			self.assertEqual(permissions._my_host(user), host)
		team = factory.make_team("Reuse core", f"{factory.PREFIX}-reuse-core-team", [(host, True)])
		self.assertEqual(permissions._my_teams(host, managers_only=True), (team.name,))
		frappe.delete_doc("Scheduler Team", team.name, force=True, ignore_permissions=True)
		self.assertEqual(permissions._my_teams(host, managers_only=True), ())
		frappe.delete_doc("Scheduler Host", host, force=True, ignore_permissions=True)
		self.assertIsNone(permissions._my_host(user))

	def test_a_rolled_back_host_is_not_kept_for_the_rest_of_the_request(self):
		user = factory.make_user(f"{factory.PREFIX}.reuse-core-3@example.com", ["Scheduler Host"])
		host = factory.make_host(user, f"{factory.PREFIX}-reuse-core-3").name
		self.assertEqual(permissions._my_host(user), host)
		frappe.db.rollback()
		with self.assertQueryCount(1):
			self.assertIsNone(permissions._my_host(user))


class TestHostCards(HostsCase):
	def setUp(self):
		super().setUp()
		self.event = factory.make_event(host=self.hosts[0].name)

	def booking(self, *hosts):
		return frappe._dict(
			name="bk-reuse-core", booking_uid="bk-reuse-core", event_type="", kind="One-on-one", status="Confirmed",
			start_utc=datetime(2030, 1, 7, 9), end_utc=datetime(2030, 1, 7, 9, 30), invitee_name="Demo Invitee",
			invitee_email="demo.invitee@example.com", invitee_timezone="UTC", answers='{"topic": "Billing"}',
			hosts=[frappe._dict(host=host) for host in hosts],
		)  # fmt: skip

	def test_guest_view_and_webhook_keep_the_host_order_in_one_query(self):
		first, second = (host.name for host in self.hosts)
		booking = self.booking(second, "gone-host", first)
		booking.event_type = self.event.name
		with self.assertQueryCount(2):  # the event type and every host at once
			view = engine.public_view(booking, now=datetime(2030, 1, 1))
		self.assertEqual(
			[card["display_name"] for card in view["hosts"]], [self.hosts[1].display_name, "", self.hosts[0].display_name]
		)
		payload = webhooks.build_payload(booking, "booking.created", "evt_test", datetime(2030, 1, 1))
		self.assertEqual([h["name"] for h in payload["data"]["hosts"]], [self.hosts[1].display_name, "", self.hosts[0].display_name])
		self.assertEqual(payload["data"]["answers"], {"topic": "Billing"})


class TestUserTypes(HostsCase):
	def test_hosts_become_website_users_unless_another_role_opens_desk(self):
		plain, staff = self.users
		frappe.get_doc("User", staff).add_roles("System Manager")
		frappe.db.set_value("User", {"name": ("in", self.users)}, "user_type", "System User", update_modified=False)
		self.assertGreaterEqual(install.refresh_user_types(), 1)
		self.assertEqual(frappe.db.get_value("User", plain, "user_type"), "Website User")
		self.assertEqual(frappe.db.get_value("User", staff, "user_type"), "System User")
		self.assertEqual(install.refresh_user_types(), 0)


class TestJobReasonsPatch(IntegrationTestCase):
	def tearDown(self):
		frappe.db.rollback()

	def job(self, reason: str) -> str:
		name = frappe.get_doc(
			{
				"doctype": "Scheduler Job", "kind": "webhook", "provider": "Webhook", "action": "test", "status": "Skipped",
				"idempotency_key": "reuse-core-" + frappe.generate_hash(length=12), "attempts": 1,
			}
		).insert(ignore_permissions=True).name  # fmt: skip
		frappe.db.set_value("Scheduler Job", name, "reason", reason, update_modified=False)
		return name

	def test_only_exact_old_texts_change_in_batches(self):
		old = [self.job("booking is not confirmed"), self.job("booking is not confirmed"), self.job("sent")]
		cased = self.job("Booking Is Not Confirmed")
		new = self.job("The booking is not confirmed.")
		google = self.job("nothing to send to Google for 'created'")
		with mock.patch.object(patch, "NAMES_PER_UPDATE", 1):
			patch.execute()
		reason = {name: frappe.db.get_value("Scheduler Job", name, "reason") for name in (*old, cased, new, google)}
		self.assertEqual([reason[name] for name in old], ["The booking is not confirmed."] * 2 + ["The email server took this email."])
		self.assertEqual(reason[cased], "Booking Is Not Confirmed")
		self.assertEqual(reason[new], "The booking is not confirmed.")
		self.assertEqual(reason[google], "Nothing to send to Google for 'created'.")
