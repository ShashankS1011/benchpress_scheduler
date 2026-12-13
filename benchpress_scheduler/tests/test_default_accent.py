"""T-24 (UI redesign): the shell language, the not-allowed page and the default accent on the server.

Run: bench --site scheduler.localhost run-tests --app benchpress_scheduler --module benchpress_scheduler.tests.test_default_accent

- `lang` (the site language) is in the page context and in `window.sched_boot` of /scheduler and /book (plan 40 §3.6).
- The not-allowed page answers 403, takes its colours from notify/tokens.py, uses no Nunito, carries the site
  language and the words of ux spec §6.16, and links only to /login (back to /scheduler).
- The default colours come from design/brand-defaults.json (plan 40 D-18). An untouched Branding record moves to them
  through the `default_accent_untouched` patch and through setup/install.py `_run()` (fresh install); a record
  anybody renamed, recoloured or gave a logo keeps what it has.
- `0F766E` appears in the app's .py and .html files only in demo/, tests/ and the one OLD_DEFAULTS constant.
- The not-allowed page and the mail subjects hold none of the banned brand words of plan 40 §8.5.
"""

import json
import os
import re
from unittest import mock

import frappe
from frappe.tests import IntegrationTestCase
from werkzeug.test import EnvironBuilder

from benchpress_scheduler import branding
from benchpress_scheduler.notify import tokens
from benchpress_scheduler.setup import install

NOROLE = "t24.norole@example.com"
HOST = "t24.host@example.com"
APP = frappe.get_app_path("benchpress_scheduler")
BANNED = re.compile(
	r"\b(Selfmade|SNA|Ninja|Labs|Care|Vristo|Nunito|Hallmark|sloplint|Nylas|Calendly|Cal\.com)\b", re.I
)
FIELDS = ("organisation_name", "short_name", "logo", "logo_dark", "favicon", "primary_color", "accent_color")


def brand_defaults() -> dict:
	with open(os.path.join(APP, "design", "brand-defaults.json")) as f:
		return json.load(f)


def doctype_json_defaults() -> dict:
	"""The field defaults Frappe's init_singles stores on a fresh install (scheduler_branding.json, not edited: D-22)."""
	path = os.path.join(APP, "benchpress_scheduler", "doctype", "scheduler_branding", "scheduler_branding.json")
	with open(path) as f:
		meta = json.load(f)
	return {f["fieldname"]: f["default"] for f in meta["fields"] if f.get("default") is not None}


def _make_user(email, roles):
	if frappe.db.exists("User", email):
		frappe.delete_doc("User", email, force=True, ignore_permissions=True, delete_permanently=True)
	user = frappe.get_doc(
		{
			"doctype": "User",
			"email": email,
			"first_name": "T24",
			"send_welcome_email": 0,
			"enabled": 1,
			"roles": [{"role": r} for r in roles],
		}
	)
	user.flags.ignore_permissions = True
	user.insert()


def _request(path):
	frappe.local.request = EnvironBuilder(path=path, base_url="http://scheduler.localhost").get_request()
	frappe.local.path = path.strip("/")
	frappe.local.form_dict = frappe._dict()


def _render(path):
	from frappe.website.serve import get_response

	_request(path)
	response = get_response(path.strip("/"))
	return response.status_code, response.get_data(as_text=True)


def _boot(html):
	m = re.search(r'window\["sched_boot"\]\s*=\s*(\{.*?\});\s*\n', html)
	assert m, "no sched_boot in the page"
	return json.loads(m.group(1))


class _SiteLanguage:
	def set_lang(self, value):
		"""The site language for one test. Rendering a page may commit, so the System Settings row is not changed:
		`site_lang` is replaced in both shells (test_site_lang_reads_system_settings checks the real read)."""
		for target in ("benchpress_scheduler.www.scheduler.site_lang", "benchpress_scheduler.www.book.site_lang"):
			patcher = mock.patch(target, return_value=value)
			patcher.start()
			self.addCleanup(patcher.stop)


class TestShellLanguage(_SiteLanguage, IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		_make_user(NOROLE, [])
		_make_user(HOST, ["Scheduler Host"])
		frappe.db.commit()  # nosemgrep - the users must exist across set_user calls; removed in tearDownClass

	@classmethod
	def tearDownClass(cls):
		frappe.set_user("Administrator")
		for email in (NOROLE, HOST):
			if frappe.db.exists("User", email):
				frappe.delete_doc("User", email, force=True, ignore_permissions=True, delete_permanently=True)
		frappe.db.commit()  # nosemgrep
		super().tearDownClass()

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.local.request = None

	def test_site_lang_reads_system_settings_and_falls_back_to_en(self):
		from benchpress_scheduler.www.scheduler import site_lang

		with mock.patch.object(frappe, "get_system_settings", return_value="de") as read:
			self.assertEqual(site_lang(), "de")
		read.assert_called_with("language")
		self.assertEqual(site_lang(), frappe.db.get_single_value("System Settings", "language") or "en")
		for bad in ("", '"><script>', "x" * 20):
			with mock.patch.object(frappe, "get_system_settings", return_value=bad):
				self.assertEqual(site_lang(), "en", bad)

	def test_scheduler_context_and_boot_carry_lang(self):
		from benchpress_scheduler.www import scheduler as page

		self.set_lang("ar")
		frappe.set_user(HOST)
		_request("/scheduler")
		ctx = page.get_context(frappe._dict())
		self.assertEqual(ctx.lang, "ar")
		self.assertEqual(ctx.boot["sched_boot"]["lang"], "ar")
		self.assertEqual(ctx.boot["sched_boot"]["kind"], "host")  # additive: the old keys are still there

	def test_book_context_and_boot_carry_lang_for_a_guest(self):
		from benchpress_scheduler.www import book as page

		self.set_lang("fr")
		frappe.set_user("Guest")
		_request("/book")
		ctx = page.get_context(frappe._dict())
		self.assertEqual(ctx.lang, "fr")
		self.assertEqual(ctx.boot["sched_boot"]["lang"], "fr")
		self.assertNotIn("csrf_token", ctx.boot)  # unchanged for a guest

	def test_rendered_shells_set_html_lang_and_the_boot_key(self):
		self.set_lang("de")
		frappe.set_user(HOST)
		status, html = _render("/scheduler")
		self.assertEqual(status, 200)
		self.assertIn('<html lang="de">', html)
		self.assertEqual(_boot(html)["lang"], "de")
		frappe.set_user("Guest")
		status, html = _render("/book")
		self.assertEqual(status, 200)
		self.assertIn('<html lang="de">', html)
		self.assertEqual(_boot(html)["lang"], "de")

	# ------------------------------------------------------------------ the not-allowed page (S-17)
	def test_not_allowed_page(self):
		self.set_lang("de")
		frappe.set_user(NOROLE)
		status, html = _render("/scheduler")
		self.assertEqual(status, 403)
		self.assertIn('<html lang="de">', html)
		self.assertIn("<title>Not allowed, Benchpress Scheduler</title>", html)
		self.assertIn("You do not have access to Benchpress Scheduler", html)
		self.assertIn(
			"Your account has no Scheduler role yet. Ask a Scheduler admin in your workspace to give you access.", html
		)
		self.assertIn("Sign in with another account", html)
		self.assertNotIn("sched_boot", html)  # no boot data for a user with no role
		hrefs = re.findall(r'href="([^"]*)"', html)
		self.assertEqual(hrefs, ["/login?redirect-to=/scheduler"])
		self.assertNotIn("/desk", html)
		self.assertNotRegex(html, r"(?i)nunito")
		self.assertIn('"IBM Plex Sans"', html)
		self.assertNotRegex(html, r"https?://")  # no font or script from another origin
		# every colour on the page is a token value from notify/tokens.py
		colours = set(re.findall(r"#[0-9A-Fa-f]{6}\b", html))
		self.assertTrue(colours)
		self.assertLessEqual({c.upper() for c in colours}, set(tokens.MAIL.values()))
		self.assertNotIn("box-shadow", html)

	def test_not_allowed_template_holds_no_colour_literal_and_no_banned_word(self):
		path = os.path.join(APP, "templates", "scheduler_not_allowed.html")
		with open(path) as f:
			src = f.read()
		shipped = re.sub(r"(?s){#.*?#}", "", src)
		self.assertIsNone(re.search(r"(?<![&{\w])#[0-9A-Fa-f]{3,8}\b|\brgba?\(|\bhsla?\(|\boklch\(", shipped))
		self.assertIsNone(BANNED.search(shipped))
		self.assertNotRegex(shipped, "[‒-―]")  # no en or em dash

	def test_not_allowed_page_text_has_no_banned_word(self):
		frappe.set_user(NOROLE)
		_status, html = _render("/scheduler")
		text = re.sub(r"<[^>]+>", " ", re.sub(r"(?s)<style.*?</style>", "", html))
		self.assertIsNone(BANNED.search(text), text)
		self.assertIsNone(BANNED.search(html))  # the design stamp sits in a Jinja comment and never ships

	def test_mail_subjects_have_no_banned_word(self):
		import inspect

		from benchpress_scheduler.notify import connection
		from benchpress_scheduler.tests.test_mail_copy import subjects

		for kind, aud, subject in subjects():
			self.assertIsNone(BANNED.search(subject), f"{kind} {aud}: {subject}")
		self.assertIsNone(BANNED.search(inspect.getsource(connection)), "notify/connection.py")


class TestDefaultAccent(IntegrationTestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		before = frappe.db.get_singles_dict("Scheduler Branding")
		saved = {k: before.get(k) for k in FIELDS}

		def restore():
			frappe.db.set_single_value("Scheduler Branding", saved)
			frappe.clear_document_cache("Scheduler Branding", "Scheduler Branding")

		self.addCleanup(restore)

	def _set(self, **values):
		row = {k: "" for k in ("logo", "logo_dark", "favicon")}
		row.update(install.OLD_DEFAULTS)
		row.update(values)
		frappe.db.set_single_value("Scheduler Branding", row)
		frappe.clear_document_cache("Scheduler Branding", "Scheduler Branding")

	def _colours(self):
		row = frappe.db.get_singles_dict("Scheduler Branding")
		return row.get("primary_color"), row.get("accent_color")

	def _patch(self):
		from benchpress_scheduler.patches import default_accent_untouched

		default_accent_untouched.execute()

	def test_defaults_are_read_from_brand_defaults_json(self):
		d = brand_defaults()
		self.assertEqual(branding.DEFAULTS["primary_color"], d["primary_color"])
		self.assertEqual(branding.DEFAULTS["accent_color"], d["accent_color"])
		self.assertEqual(install.BRANDING_DEFAULTS["primary_color"], d["primary_color"])
		self.assertEqual(install.BRANDING_DEFAULTS["accent_color"], d["accent_color"])
		from benchpress_scheduler.notify import brand

		self.assertEqual(brand.DEFAULT_PRIMARY, d["primary_color"])
		self.assertEqual(brand.DEFAULT_ACCENT, d["accent_color"])
		# a saved colour that is not a colour falls back to the new default on the way out
		self.assertEqual(branding._clean({"primary_color": "red"})["primary_color"], d["primary_color"])
		# the old constant names the old colours and equals the DocType JSON defaults (D-22)
		jd = doctype_json_defaults()
		for key, value in install.OLD_DEFAULTS.items():
			self.assertEqual(jd[key], value, key)
		self.assertEqual(install.OLD_DEFAULTS["primary_color"], "#0F766E")

	def test_patch_moves_an_untouched_record(self):
		self._set()
		self._patch()
		d = brand_defaults()
		self.assertEqual(self._colours(), (d["primary_color"], d["accent_color"]))
		self.assertEqual(branding.get_branding()["primary_color"], d["primary_color"])  # the cache was cleared
		row = frappe.db.get_singles_dict("Scheduler Branding")
		self.assertEqual(row.get("organisation_name"), "Benchpress Scheduler")  # nothing else changes
		self._patch()  # runs any number of times
		self.assertEqual(self._colours(), (d["primary_color"], d["accent_color"]))

	def test_patch_moves_old_colours_written_in_lower_case(self):
		self._set(primary_color="#0f766e", accent_color="#3d9c94")
		self._patch()
		self.assertEqual(self._colours(), (brand_defaults()["primary_color"], brand_defaults()["accent_color"]))

	def test_patch_leaves_a_renamed_record(self):
		for change in ({"organisation_name": "Example Clinic"}, {"short_name": "Clinic"}):
			self._set(**change)
			self._patch()
			self.assertEqual(self._colours(), ("#0F766E", "#3D9C94"), change)

	def test_patch_leaves_a_recoloured_record(self):
		for change in ({"primary_color": "#0F8C80"}, {"accent_color": "#47A39A"}):
			self._set(**change)
			self._patch()
			want = (change.get("primary_color", "#0F766E"), change.get("accent_color", "#3D9C94"))
			self.assertEqual(self._colours(), want, change)

	def test_patch_leaves_a_record_with_a_logo(self):
		for field in ("logo", "logo_dark", "favicon"):
			self._set(**{field: "/files/t24-logo.png"})
			self._patch()
			self.assertEqual(self._colours(), ("#0F766E", "#3D9C94"), field)

	def test_fresh_install_run_moves_the_doctype_json_defaults(self):
		"""init_singles stores the DocType JSON defaults before after_install, `_ensure_single` keeps them and patches
		do not run on a fresh install: `_run()` (after_install and after_migrate) makes the same move."""
		jd = doctype_json_defaults()
		row = {k: "" for k in ("logo", "logo_dark", "favicon")}
		row.update({k: jd[k] for k in ("organisation_name", "short_name", "primary_color", "accent_color")})
		frappe.db.set_single_value("Scheduler Branding", row)
		frappe.clear_document_cache("Scheduler Branding", "Scheduler Branding")
		with mock.patch.object(frappe.db, "commit"):  # keep the test inside its own transaction
			install._run()
		d = brand_defaults()
		self.assertEqual(self._colours(), (d["primary_color"], d["accent_color"]))

	def test_run_leaves_a_tenant_colour(self):
		self._set(organisation_name="Example Clinic", logo="/files/t24-logo.png")
		with mock.patch.object(frappe.db, "commit"):
			install._run()
		self.assertEqual(self._colours(), ("#0F766E", "#3D9C94"))

	def test_old_colour_is_named_only_in_demo_tests_and_old_defaults(self):
		hits = []
		for root, dirs, files in os.walk(APP):
			dirs[:] = [d for d in dirs if d not in ("node_modules", "__pycache__")]
			for name in files:
				if not name.endswith((".py", ".html")):
					continue
				path = os.path.join(root, name)
				with open(path, errors="ignore") as f:
					for n, line in enumerate(f, 1):
						if "0F766E" in line:
							hits.append((os.path.relpath(path, APP), n, line.strip()))
		outside = [h for h in hits if not h[0].startswith(("demo" + os.sep, "tests" + os.sep))]
		self.assertEqual(len(outside), 1, outside)
		path, n, line = outside[0]
		self.assertEqual(path, os.path.join("setup", "install.py"))
		with open(os.path.join(APP, path)) as f:
			src = f.read()
		block = src[src.index("OLD_DEFAULTS = {") : src.index("}", src.index("OLD_DEFAULTS = {"))]
		self.assertIn(line, block)
