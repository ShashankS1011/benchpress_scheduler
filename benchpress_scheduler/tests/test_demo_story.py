"""T-20: demo helpers for the story and the timing runs (plan 40 §6.2, §6.3).

`reset` deletes the story invites and stamps `last_login` of the four core users; `default_branding` opens the
Branding step; `first_run` gives a workspace whose admin steps are open; `reset` brings everything back.

These tests run on the demo site's own data, and nothing they do outlives a test: `frappe.db.commit` is patched
to do nothing for the length of a test and tearDown rolls the whole transaction back (Frappe deletes a File's
copy on disk only after a commit, so the rollback leaves files alone too). The demo webhook secret file and the
rate-limit counters, which live outside the database, are left as they were. They skip without a loaded demo
unless SCHED_DEMO_PASSWORD is set (then the demo is loaded inside the same rolled-back transaction).
"""

import ast
import inspect
import io
import json
import os
import textwrap
from contextlib import redirect_stdout
from datetime import UTC, datetime
from unittest import mock

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import convert_utc_to_system_timezone, get_datetime

from benchpress_scheduler.demo import data as D
from benchpress_scheduler.demo import load, tools
from benchpress_scheduler.setup.install import BRANDING_DEFAULTS

PWD = os.environ.get("SCHED_DEMO_PASSWORD")
APP_DIR = os.path.dirname(os.path.dirname(__file__))
STORY_PNG = os.path.join(APP_DIR, "public", "demo", "demo-logo-story.png")
ADMIN = D.USERS["admin"][0]
HOST1 = D.USERS["host1"][0]


def _quiet(fn, *a, **kw):
	with redirect_stdout(io.StringIO()):
		return fn(*a, **kw)


def _steps(user: str) -> dict:
	"""host.get_setup_state as `user`: {step key: done}, and `ready`."""
	from benchpress_scheduler.api import host

	prev = frappe.session.user
	frappe.set_user(user)
	try:
		ws = host.get_setup_state()["workspace"]
	finally:
		frappe.set_user(prev)
	return {**{s["key"]: s["done"] for s in ws["steps"]}, "ready": ws["ready"]}


class TestDemoStory(IntegrationTestCase):
	@classmethod
	def tearDownClass(cls):
		# A site with a local mail catcher (Mailpit) gets it back after the muted-default checks below.
		frappe.set_user("Administrator")
		if load._mail_catcher():
			with redirect_stdout(io.StringIO()):
				load.use_mail_catcher()
		super().tearDownClass()

	def setUp(self):
		frappe.set_user("Administrator")
		# Branding is read through Frappe's document cache, which a save clears and a rollback clears again
		frappe.clear_document_cache("Scheduler Branding", "Scheduler Branding")
		# The story checks the default demo, where mail is muted; a configured mail catcher is off inside each test.
		self._catcher = mock.patch.object(load, "_mail_catcher", return_value=None)
		self._catcher.start()
		self.addCleanup(self._catcher.stop)
		loaded = bool(frappe.db.exists("Scheduler Host", {"user": HOST1}))
		if not loaded and not PWD:
			self.skipTest("the demo is not loaded and SCHED_DEMO_PASSWORD is not set")
		self.secret = None
		if os.path.exists(D.WEBHOOK_SECRET_FILE):
			with open(D.WEBHOOK_SECRET_FILE) as fh:
				self.secret = fh.read()
		with open(frappe.get_site_path("site_config.json")) as fh:
			self.site_config = fh.read()
		frappe.db.commit()  # nosemgrep: a clean start, then nothing commits until tearDown rolls back
		for patcher in (
			mock.patch.object(frappe.db, "commit"),
			mock.patch.object(tools, "reset_rate_limits", return_value=0),  # QA's live counters stay
		):
			patcher.start()
			self.addCleanup(patcher.stop)
		self.addCleanup(self._put_back)
		if not loaded:
			_quiet(load.run)

	def _put_back(self):
		frappe.set_user("Administrator")
		frappe.db.rollback()
		if self.secret is not None:
			fd = os.open(D.WEBHOOK_SECRET_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
			with os.fdopen(fd, "w") as fh:
				fh.write(self.secret)
		elif os.path.exists(D.WEBHOOK_SECRET_FILE):
			os.remove(D.WEBHOOK_SECRET_FILE)
		with open(frappe.get_site_path("site_config.json")) as fh:
			changed = fh.read() != self.site_config
		if changed:
			with open(frappe.get_site_path("site_config.json"), "w") as fh:
				fh.write(self.site_config)
			frappe.local.conf.update(json.loads(self.site_config))
		frappe.clear_document_cache("Scheduler Branding", "Scheduler Branding")

	# --------------------------------------------------------------------------------------- data
	def test_story_constants_and_logo(self):
		self.assertEqual(
			D.STORY_INVITES,
			("demo.host4@example.com", "demo.invite1@example.com", "demo.invite2@example.com", "demo.invite3@example.com"),
		)
		self.assertEqual(D.STORY_HOST_NAME, "Sam Okafor")
		self.assertFalse(set(D.STORY_INVITES) & set(D.USER_EMAILS), "a story invite is never a core user")
		with open(STORY_PNG, "rb") as fh:
			head = fh.read(24)
		self.assertEqual(head[:8], b"\x89PNG\r\n\x1a\n")
		self.assertLess(os.path.getsize(STORY_PNG), 2 * 1024 * 1024, "the Branding uploader takes images under 2 MB")
		self.assertTrue(load._is_demo_logo("/files/demo-logo-story.png"))
		self.assertTrue(load._is_demo_logo(D.LOGO))
		self.assertFalse(load._is_demo_logo("/files/acme-logo.png"))

	# -------------------------------------------------------------------------------------- reset
	def test_reset_deletes_story_invites_and_keeps_core_users(self):
		_quiet(load.reset)  # a clean start: a story run may have left invites behind
		created = {u: frappe.db.get_value("User", u, "creation") for u in D.USER_EMAILS}
		others = set(frappe.get_all("Scheduler Host", filters={"is_demo": 0, "user": ("not in", D.STORY_INVITES)}, pluck="name"))
		# Frappe's invite_by_email; with the extra invite params on every Frappe 16 (they came in 16.11)
		from benchpress_scheduler.compat import frappe_invite_by_email as invite_by_email

		frappe.set_user(ADMIN)  # story step 5: Settings > People invites a host
		invite_by_email(D.STORY_INVITES[0], ["Scheduler Host"], "/scheduler", "benchpress_scheduler", host_full_name=D.STORY_HOST_NAME, host_time_zone="Asia/Kolkata")
		frappe.set_user("Administrator")
		invitation = frappe.get_last_doc("User Invitation", filters={"email": D.STORY_INVITES[0], "status": "Pending"})
		invitation.accept(ignore_permissions=True)
		made = frappe.db.get_value("Scheduler Host", {"user": D.STORY_INVITES[0]}, ["name", "display_name"], as_dict=True)
		self.assertEqual(made["display_name"], D.STORY_HOST_NAME)
		for email in D.STORY_INVITES[1:]:  # T7 runs, without a host row
			frappe.get_doc(
				{"doctype": "User", "email": email, "first_name": "T20", "send_welcome_email": 0, "roles": [{"role": "Scheduler Host"}]}
			).insert(ignore_permissions=True)

		out = load.reset()

		self.assertTrue(out["demo_day"])
		self.assertEqual(frappe.db.count("User", {"name": ("in", D.STORY_INVITES)}), 0)
		self.assertEqual(frappe.db.count("Scheduler Host", {"user": ("in", D.STORY_INVITES)}), 0)
		self.assertEqual(frappe.db.count("User Invitation", {"email": ("in", D.STORY_INVITES)}), 0)
		self.assertFalse(frappe.db.exists("Scheduler Host", made["name"]))
		self.assertEqual({u: frappe.db.get_value("User", u, "creation") for u in D.USER_EMAILS}, created, "core users are never deleted")
		self.assertEqual(frappe.db.count("Scheduler Host", {"user": ("in", D.USER_EMAILS)}), 4)
		kept = set(frappe.get_all("Scheduler Host", filters={"is_demo": 0, "user": ("not in", D.STORY_INVITES)}, pluck="name"))
		self.assertEqual(kept, others, "a person an admin invited outside the story is kept")

	def test_reset_stamps_last_login_of_the_four_core_users(self):
		_quiet(load.reset)
		modified = {u: frappe.db.get_value("User", u, "modified") for u in D.USER_EMAILS}
		for u in D.USER_EMAILS:
			frappe.db.set_value("User", u, "last_login", None, update_modified=False)

		load.reset()

		want = convert_utc_to_system_timezone(D.last_login_utc(datetime.now(UTC).date())).replace(tzinfo=None)
		demo_day = D.next_working_day(datetime.now(UTC).date())
		self.assertEqual((demo_day - D.last_login_utc(datetime.now(UTC).date()).date()).days, 7)
		self.assertEqual(D.last_login_utc(datetime.now(UTC).date()).strftime("%H:%M"), "09:00")
		for u in D.USER_EMAILS:
			self.assertEqual(get_datetime(frappe.db.get_value("User", u, "last_login")), want, u)
		self.assertEqual({u: frappe.db.get_value("User", u, "modified") for u in D.USER_EMAILS}, modified, "update_modified is off")
		# People reads them as signed in (admin.list_invite_states)
		from benchpress_scheduler.api import _setup

		frappe.set_user(ADMIN)
		rows = {r["name"]: r for r in _setup.invite_states()}
		frappe.set_user("Administrator")
		core = frappe.get_all("Scheduler Host", filters={"user": ("in", D.USER_EMAILS)}, pluck="name")
		self.assertEqual(len(core), 4)
		for name in core:
			self.assertEqual(rows[name]["signed_in"], 1, name)
			self.assertIsNone(rows[name]["invited_at"])

	# ---------------------------------------------------------------------------- default_branding
	def _branding(self, **values):
		doc = frappe.get_doc("Scheduler Branding")
		doc.update(values)
		doc.save(ignore_permissions=True)
		frappe.clear_document_cache("Scheduler Branding", "Scheduler Branding")
		return doc

	def _logo_file(self, name: str, attached: bool) -> str:
		with open(STORY_PNG, "rb") as fh:
			content = fh.read()
		doc = frappe.get_doc(
			{
				"doctype": "File",
				"file_name": name,
				"content": content,
				"is_private": 0,
				**({"attached_to_doctype": "Scheduler Branding", "attached_to_name": "Scheduler Branding"} if attached else {}),
			}
		).insert(ignore_permissions=True)
		return doc.name

	def _assert_default(self):
		doc = frappe.get_doc("Scheduler Branding")
		for k, v in BRANDING_DEFAULTS.items():
			self.assertEqual(doc.get(k), v, k)
		self.assertEqual((doc.logo or "", doc.logo_dark or "", doc.favicon or ""), ("", "", ""))

	def test_default_branding_on_the_story_record(self):
		attached = self._logo_file("demo-logo-story.png", attached=True)
		loose = self._logo_file("demo-logo-story-2.png", attached=False)  # Branding uploads attach nothing
		url = frappe.db.get_value("File", attached, "file_url")
		self._branding(organisation_name="Demo Co Consulting", logo=url, logo_dark=D.LOGO_DARK, favicon=D.FAVICON)
		self.assertTrue(_steps(ADMIN)["branding"])

		out = _quiet(load.default_branding)

		self.assertEqual(out["branding"], 1)
		self.assertGreaterEqual(out["logo_files"], 2, "these two, and any a story run left behind")
		self.assertEqual(frappe.db.count("File", {"file_name": ("like", "demo-logo%")}), 0)
		self._assert_default()
		self.assertFalse(frappe.db.exists("File", attached))
		self.assertFalse(frappe.db.exists("File", loose))
		self.assertFalse(_steps(ADMIN)["branding"], "the Branding step is open again")

	def test_default_branding_on_the_loaded_name_and_on_a_demo_logo(self):
		self._branding(organisation_name="Demo Co", logo="", logo_dark="", favicon="")
		self.assertEqual(_quiet(load.default_branding)["branding"], 1)
		self._assert_default()
		# nobody named it, but the logo is a demo asset
		self._branding(organisation_name=BRANDING_DEFAULTS["organisation_name"], logo=D.LOGO)
		self.assertEqual(_quiet(load.default_branding)["branding"], 1)
		self._assert_default()

	def test_default_branding_leaves_a_record_a_person_named(self):
		loose = self._logo_file("demo-logo-story.png", attached=False)
		for values in (
			{"organisation_name": "Acme Rentals", "logo": "", "logo_dark": "", "favicon": ""},
			{"organisation_name": "Acme Rentals", "logo": D.LOGO, "logo_dark": D.LOGO_DARK, "favicon": D.FAVICON},
		):
			before = self._branding(**values).as_dict()
			with redirect_stdout(io.StringIO()) as printed:
				out = load.default_branding()
			self.assertEqual(out, {"branding": 0, "logo_files": 0})
			self.assertTrue(printed.getvalue().startswith("Nothing was changed."))
			after = frappe.get_doc("Scheduler Branding").as_dict()
			for k in ("organisation_name", "short_name", "logo", "logo_dark", "favicon", "primary_color", "accent_color", "modified"):
				self.assertEqual(after.get(k), before.get(k), k)
			self.assertTrue(frappe.db.exists("File", loose))

	# ----------------------------------------------------------------------------------- first_run
	def test_first_run_opens_the_admin_steps_and_reset_brings_everything_back(self):
		self._branding(organisation_name="Demo Co Consulting")
		self.assertTrue(_steps(ADMIN)["ready"])
		hosts_before = frappe.db.count("Scheduler Host", {"user": ("in", D.USER_EMAILS)})
		self.assertEqual(hosts_before, 4)
		with open(frappe.get_site_path("site_config.json")) as fh:
			mute_before = json.load(fh).get("mute_emails")

		out = _quiet(load.first_run)

		self.assertGreaterEqual(out["hosts"], 4)
		self.assertEqual(frappe.db.count("Scheduler Host"), 0, "every host row, the demo admin's own included")
		self.assertFalse(frappe.db.exists("Scheduler Host", {"slug": D.USERS["admin"][2]}))
		self.assertEqual(frappe.db.count("Scheduler Team"), 0)
		self.assertEqual(frappe.db.count("Scheduler Team Member"), 0)
		self.assertEqual(frappe.db.count("Scheduler Event Type"), 0)
		self.assertEqual(frappe.db.count("Scheduler Schedule"), 0)
		self.assertEqual(frappe.db.count("Scheduler Booking"), 0)
		self.assertEqual(frappe.db.count("Scheduler Booking Host"), 0)
		self.assertTrue(frappe.db.get_value("User", ADMIN, "enabled"))
		self.assertIn("Scheduler Admin", frappe.get_roles(ADMIN))
		acct = frappe.get_doc("Email Account", D.OUTBOX_ACCOUNT)
		self.assertEqual((acct.enable_outgoing, acct.default_outgoing), (1, 1))
		# first_run keeps mail as it was: muted, or sent to a local mail catcher (Mailpit) when the site has one
		with open(frappe.get_site_path("site_config.json")) as fh:
			self.assertEqual(json.load(fh).get("mute_emails"), mute_before)
		self._assert_default()
		steps = _steps(ADMIN)
		self.assertTrue(steps["email"], "email done (Demo outbox)")
		self.assertFalse(steps["branding"], "branding not done")
		self.assertFalse(steps["people"], "people not done")
		self.assertFalse(steps["ready"])

		info = load.reset()

		self.assertTrue(info["demo_day"])
		self.assertEqual(frappe.db.count("Scheduler Host", {"user": ("in", D.USER_EMAILS), "is_active": 1}), 4)
		self.assertEqual(frappe.db.count("Scheduler Team", {"slug": D.TEAM["slug"]}), 1)
		self.assertEqual(frappe.db.count("Scheduler Event Type", {"is_demo": 1}), len(D.EVENT_TYPES))
		self.assertEqual(frappe.get_doc("Scheduler Branding").organisation_name, D.WORKSPACE_NAME)
		steps = _steps(ADMIN)
		self.assertTrue(steps["ready"], steps)
		self.assertTrue(all(steps[k] for k in ("email", "branding", "people", "teams")), steps)

	# ------------------------------------------------------------------------------------- guards
	def test_helpers_are_not_whitelisted_and_use_the_existing_guards(self):
		for fn in (load.default_branding, load.first_run):
			self.assertNotIn(fn, frappe.whitelisted, fn.__name__)
			body = ast.parse(textwrap.dedent(inspect.getsource(fn))).body[0].body
			calls = [ast.unparse(s.value) for s in body[1:3]]  # after the docstring
			self.assertEqual(calls, ["_guard()", "_require_staff()"], fn.__name__)
		hosts = frappe.db.count("Scheduler Host")
		name = frappe.get_doc("Scheduler Branding").organisation_name
		# a host, a Scheduler Admin and Guest are refused (System Manager or Administrator only)
		for user in (HOST1, ADMIN, "Guest"):
			frappe.set_user(user)
			for fn in (load.default_branding, load.first_run):
				with self.assertRaises(frappe.PermissionError):
					_quiet(fn)
		frappe.set_user("Administrator")
		# not a demo site
		with mock.patch.dict(frappe.local.conf, {"scheduler_allow_demo": 0}):
			for fn in (load.default_branding, load.first_run):
				with self.assertRaises(frappe.PermissionError):
					_quiet(fn)
		# inside a web request, even on a demo site
		with mock.patch.object(load, "_in_web_request", return_value=True):
			for fn in (load.default_branding, load.first_run):
				with self.assertRaises(frappe.PermissionError):
					fn()
		# on the command line: one line and exit status 1, no traceback
		with mock.patch.object(load, "_from_command_line", return_value=True):
			with mock.patch.dict(frappe.local.conf, {"scheduler_allow_demo": 0}):
				for fn in (load.default_branding, load.first_run):
					with redirect_stdout(io.StringIO()) as printed, self.assertRaises(SystemExit) as stop:
						fn()
					self.assertEqual(stop.exception.code, 1)
					lines = printed.getvalue().strip().splitlines()
					self.assertEqual(len(lines), 1)
					self.assertTrue(lines[0].startswith("Nothing was changed."))
			frappe.set_user(HOST1)
			for fn in (load.default_branding, load.first_run):
				with redirect_stdout(io.StringIO()) as printed, self.assertRaises(SystemExit):
					fn()
				self.assertEqual(printed.getvalue().strip(), "Nothing was changed. Only a System Manager can load or reset demo data.")
			frappe.set_user("Administrator")
		self.assertEqual(frappe.db.count("Scheduler Host"), hosts, "a refusal changes nothing")
		self.assertEqual(frappe.get_doc("Scheduler Branding").organisation_name, name)
