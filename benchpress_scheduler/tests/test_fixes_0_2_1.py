"""0.2.1: background jobs that are paused (not only switched off) show as a problem on Health and the Dashboard.

Run: bench --site scheduler.localhost run-tests --app benchpress_scheduler --module benchpress_scheduler.tests.test_fixes_0_2_1
"""

from datetime import timedelta
from unittest import mock

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import now_datetime
from frappe.utils.scheduler import get_scheduler_tick

from benchpress_scheduler.api import admin as admin_api
from benchpress_scheduler.api import host as host_api
from benchpress_scheduler.jobs import health
from benchpress_scheduler.tests import factory


def site_conf(drop=(), **extra):
	"""The site config without `drop` and with `extra` (never kept in a local: it holds the database password)."""
	return frappe._dict({k: v for k, v in frappe.local.conf.items() if k not in drop}, **extra)


HELD = ("pause_scheduler", "maintenance_mode", "disable_scheduler")


class TestSchedulerPaused(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls._patch = mock.patch.object(frappe, "enqueue", lambda *a, **k: None)
		cls._patch.start()
		cls.w = factory.build_world()
		frappe.db.commit()  # nosemgrep

	@classmethod
	def tearDownClass(cls):
		cls._patch.stop()
		frappe.set_user("Administrator")
		factory.cleanup()
		super().tearDownClass()

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.db.rollback()

	def stamp_sweep(self, minutes_ago: int) -> None:
		"""When the scheduler last queued the sweep (rolled back in tearDown)."""
		frappe.db.set_value(
			"Scheduled Job Type", {"method": health.SWEEP_METHOD}, "last_execution",
			now_datetime() - timedelta(minutes=minutes_ago), update_modified=False,
		)

	def state(self, disabled=False, **conf):
		"""(scheduler_state, get_health as the admin, dashboard warnings of the admin and of a host)."""
		with (
			mock.patch.object(frappe.local, "conf", site_conf(drop=HELD, **conf)),
			mock.patch("frappe.utils.scheduler.is_scheduler_disabled", return_value=disabled),
		):
			frappe.set_user(self.w.emails["admin"])
			res = admin_api.get_health()
			admin_warnings = host_api.get_dashboard()["warnings"]
			frappe.set_user(self.w.emails["host_a"])
			host_warnings = host_api.get_dashboard()["warnings"]
			frappe.set_user("Administrator")
			return health.scheduler_state(), res, admin_warnings, host_warnings

	def test_running(self):
		state, res, admin_w, host_w = self.state()
		self.assertEqual(state, "running")
		self.assertEqual((res["scheduler_enabled"], res["scheduler_paused"]), (True, False))
		self.assertFalse({"scheduler_off", "scheduler_paused"} & set(admin_w))

	def test_pause_scheduler_is_paused_not_running(self):
		state, res, admin_w, host_w = self.state(pause_scheduler=1)
		self.assertEqual(state, "paused")
		self.assertEqual((res["scheduler_enabled"], res["scheduler_paused"]), (True, True))
		self.assertIn("scheduler_paused", admin_w)
		self.assertNotIn("scheduler_off", admin_w)
		self.assertFalse({"scheduler_off", "scheduler_paused"} & set(host_w))  # admins only

	def running(self):
		"""Switched on and not held, whatever this test site's own scheduler switch says."""
		return (
			mock.patch.object(frappe.local, "conf", site_conf(drop=HELD)),
			mock.patch("frappe.utils.scheduler.is_scheduler_disabled", return_value=False),
		)

	def test_a_due_sweep_that_has_not_run_is_jobs_stalled_not_paused(self):
		"""Workers down or backed up: Frappe's own check (30 scheduler ticks), reported apart from "paused"."""
		self.stamp_sweep(30 * get_scheduler_tick() // 60 + 5)
		conf, switch = self.running()
		with conf, switch:
			self.assertEqual(health.scheduler_state(), "running")
			self.assertFalse(health.scheduler_paused())
			self.assertTrue(health.jobs_stalled())

	def test_a_recent_sweep_is_not_stalled(self):
		self.stamp_sweep(1)
		conf, switch = self.running()
		with conf, switch:
			self.assertFalse(health.jobs_stalled())

	def test_switched_off_or_paused_is_not_reported_as_stalled(self):
		self.stamp_sweep(30 * get_scheduler_tick() // 60 + 5)
		with mock.patch("frappe.utils.scheduler.is_scheduler_disabled", return_value=True):
			self.assertFalse(health.jobs_stalled())
		with mock.patch.object(frappe.local, "conf", site_conf(drop=HELD, pause_scheduler=1)):
			self.assertFalse(health.jobs_stalled())

	def test_maintenance_mode_is_paused(self):
		state, res, admin_w, _ = self.state(maintenance_mode=1)
		self.assertEqual(state, "paused")
		self.assertTrue(res["scheduler_paused"])
		self.assertIn("scheduler_paused", admin_w)

	def test_switched_off_wins_over_paused(self):
		state, res, admin_w, host_w = self.state(disabled=True, pause_scheduler=1)
		self.assertEqual(state, "off")
		self.assertEqual((res["scheduler_enabled"], res["scheduler_paused"]), (False, False))
		self.assertIn("scheduler_off", admin_w)
		self.assertNotIn("scheduler_paused", admin_w)
		self.assertNotIn("scheduler_off", host_w)

	def test_the_real_frappe_checks_are_used(self):
		"""No mock of Frappe's own check: the site config flags alone decide (the settings switch is mocked on)."""
		with mock.patch.object(frappe.local, "conf", site_conf(drop=HELD, disable_scheduler=1)):
			self.assertEqual(health.scheduler_state(), "off")
		with (
			mock.patch.object(frappe.local, "conf", site_conf(drop=HELD, pause_scheduler=1)),
			mock.patch("frappe.get_system_settings", return_value=1),
		):
			self.assertEqual(health.scheduler_state(), "paused")
