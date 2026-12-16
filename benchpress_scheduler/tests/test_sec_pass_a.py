"""Security pass A (docs/prod-readiness 10-security.md): the findings that need no fixture world.

Run: bench --site <site> run-tests --app benchpress_scheduler --module benchpress_scheduler.tests.test_sec_pass_a
The findings with a world of users and bookings are tested next to the code they change (test_api_host,
test_qa_demo, test_int_google, test_int_webhooks, test_api_public, test_int_mail)."""

import re
from pathlib import Path

import frappe
from frappe.tests import IntegrationTestCase

from benchpress_scheduler.engine import booking as eng
from benchpress_scheduler.engine.validation import plain

APP_DIR = Path(__file__).resolve().parents[1]


class TestSec06Markup(IntegrationTestCase):
	"""SEC-06: stored text never keeps markup, even an unclosed tag that the tag pattern cannot match."""

	PROBES = (
		"<img src=x onerror=alert(1)//",
		"Bob <svg onload=alert(1)//",
		"<b>bold</b> <i>x",
		"a > b and c < d",
		"<<script>>alert(1)<</script>>",
	)

	def test_plain_removes_every_angle_bracket(self):
		for probe in self.PROBES:
			for multiline in (False, True):
				out = plain(probe, 500, "Title", multiline=multiline)
				self.assertNotIn("<", out, probe)
				self.assertNotIn(">", out, probe)
		self.assertEqual(plain("<b>Demo</b> call", 140, "Title"), "Demo call")
		self.assertEqual(plain("<img src=x onerror=alert(1)//", 140, "Title"), "img src=x onerror=alert(1)//")  # text only

	def test_guest_name_cleaner_removes_every_angle_bracket(self):
		for probe in self.PROBES:
			out = eng._clean_name(probe)
			self.assertNotIn("<", out, probe)
			self.assertNotIn(">", out, probe)
		self.assertEqual(eng._clean_name("Bob <svg onload=alert(1)//"), "Bob svg onload=alert(1)//")
		self.assertEqual(eng._clean_name(" Asha\r\n <b>Demo</b> "), "Asha Demo")

	def test_every_mail_template_variable_is_escaped(self):
		"""Frappe's render_template does not autoescape, so every `{{ }}` in a mail template ends with `|e`. The few
		exceptions are named here: a URL block escaped where it is used, HTML the template itself built, a literal."""
		allowed = {
			"booking_url",  # inside {% block button_url %}: base.html prints it as {{ button_url|e }}
			"booking.join_url",
			"book_again_url",
			"content",  # wrapper.html: the body rendered (and escaped) by the templates above
			"caller()",  # base.html macro body, escaped by its caller
			"links_html",  # base.html: the links block, built by the template from escaped values
			"'0' if last else '14px'",  # a literal
			# T-21 layout (templates/emails/bp_scheduler/layout.html): block texts the kind templates wrote and escaped
			"preheader", "people", "body", "well", "rows", "after_button", "calendar_line", "manage",
		}
		offenders = []
		# T-21 moved the mail templates from notify/templates/ to templates/emails/ (the layout and partials in bp_scheduler/)
		for path in sorted((APP_DIR / "templates" / "emails").rglob("*.html")):
			for expr in re.findall(r"{{-?\s*(.*?)\s*-?}}", path.read_text(), flags=re.S):
				escaped = re.search(r"\|\s*e\s*$", expr) or re.fullmatch(r"[\w.]+\|e if [\w.]+ else '[^'{}<>]*'", expr)
				# escaped first, then only literal replacements: the <wbr> breaks of the fallback address (T-53)
				escaped = escaped or re.fullmatch(r"\w+\|e(?:\|replace\('[^']*', '[^']*'\))+", expr)
				# self.<block>() and m.<macro>(): block texts and partials that escape their own values; a.part(): the
				# account email part (bp_scheduler/account_part.html), which escapes every value it prints
				if escaped or expr in allowed or expr.startswith(("self.", "m.", "a.part(")):
					continue
				offenders.append(f"{path.name}: {{{{ {expr} }}}}")
		self.assertEqual(offenders, [])
		# the URLs really are escaped where the partials print them (the layout passes them only to m.button / m.link)
		macros = (APP_DIR / "templates" / "emails" / "bp_scheduler" / "macros.html").read_text()
		self.assertIn('href="{{ url|e }}"', macros)


class TestSec09WebsiteUsers(IntegrationTestCase):
	"""SEC-09: hosts and Scheduler Admins are Website Users, so they lose Frappe's generic Desk surface (the user list,
	any file type upload, tracebacks) and keep the app."""

	HOST = "t50.host@example.com"
	ADMIN = "t50.admin@example.com"
	STAFF = "t50.staff@example.com"

	def setUp(self):
		frappe.set_user("Administrator")
		self.addCleanup(self.cleanup)

	def cleanup(self):
		frappe.set_user("Administrator")
		frappe.db.rollback()
		for email in (self.HOST, self.ADMIN, self.STAFF, "t50.invited@example.com"):
			frappe.db.delete("User Invitation", {"email": email})
			for h in frappe.get_all("Scheduler Host", filters={"user": email}, pluck="name"):
				frappe.delete_doc("Scheduler Host", h, force=True, ignore_permissions=True)
			if frappe.db.exists("User", email):
				frappe.delete_doc("User", email, force=True, ignore_permissions=True)
		frappe.db.commit()  # nosemgrep

	def make(self, email, roles):
		from benchpress_scheduler.tests.test_doctypes import make_user

		make_user(email, roles)
		frappe.db.commit()  # nosemgrep
		return email

	def test_the_app_roles_give_no_desk_access(self):
		for role in ("Scheduler Host", "Scheduler Admin"):
			self.assertEqual(frappe.db.get_value("Role", role, "desk_access"), 0, role)

	def test_hosts_and_admins_are_website_users_and_staff_stay_system_users(self):
		from frappe.permissions import SYSTEM_USER_ROLE

		self.make(self.HOST, ["Scheduler Host"])
		self.make(self.ADMIN, ["Scheduler Host", "Scheduler Admin"])
		self.make(self.STAFF, ["Scheduler Host", "System Manager"])
		for email, kind in ((self.HOST, "Website User"), (self.ADMIN, "Website User"), (self.STAFF, "System User")):
			self.assertEqual(frappe.db.get_value("User", email, "user_type"), kind, email)
		self.assertNotIn(SYSTEM_USER_ROLE, frappe.get_roles(self.HOST))
		self.assertIn("Scheduler Host", frappe.get_roles(self.HOST))

	def test_a_host_cannot_list_users_roles_or_notes(self):
		self.make(self.HOST, ["Scheduler Host"])
		self.make(self.ADMIN, ["Scheduler Host", "Scheduler Admin"])
		frappe.set_user(self.HOST)
		seen = {}
		for doctype in ("User", "Role", "Note", "ToDo", "Event"):
			try:
				seen[doctype] = sorted(r["name"] for r in frappe.client.get_list(doctype, fields=["name"], limit_page_length=50))
			except frappe.PermissionError:
				seen[doctype] = "refused"
		self.assertIn(seen["User"], ("refused", [], [self.HOST]))  # never another user (a System User saw all of them)
		for doctype in ("Role", "Note", "ToDo", "Event"):
			self.assertIn(seen[doctype], ("refused", []), doctype)

	def test_a_host_gets_no_traceback(self):
		from frappe.permissions import is_system_user

		self.make(self.HOST, ["Scheduler Host"])
		frappe.set_user(self.HOST)
		self.assertFalse(is_system_user())  # Frappe adds `exc` to an error answer only for system users

	def test_an_invited_host_is_a_website_user_and_reaches_the_host_app(self):
		# Frappe's invite_by_email; with the extra invite params on every Frappe 16 (they came in 16.11)
		from benchpress_scheduler.compat import frappe_invite_by_email as invite_by_email

		from benchpress_scheduler.tests.test_int_jobs import real_outgoing_account

		real_outgoing_account(self)  # Frappe sends the invitation at once
		invite_by_email(
			"t50.invited@example.com", ["Scheduler Host"], "/scheduler", "benchpress_scheduler", host_full_name="Demo Invited"
		)
		invitation = frappe.get_last_doc("User Invitation", filters={"email": "t50.invited@example.com", "status": "Pending"})
		invitation.accept(ignore_permissions=True)  # what the invitation link does
		frappe.db.commit()  # nosemgrep
		self.assertEqual(frappe.db.get_value("User", "t50.invited@example.com", "user_type"), "Website User")
		from benchpress_scheduler.desk_gate import home_page

		frappe.set_user("t50.invited@example.com")
		self.assertEqual(home_page().strip("/"), "scheduler")

	def test_the_patch_moves_existing_system_user_hosts(self):
		from benchpress_scheduler.patches import hosts_are_website_users

		self.make(self.HOST, ["Scheduler Host"])
		self.make(self.STAFF, ["Scheduler Host", "System Manager"])
		frappe.db.set_value("User", self.HOST, "user_type", "System User")  # as saved before this change
		frappe.db.commit()  # nosemgrep
		hosts_are_website_users.execute()
		self.assertEqual(frappe.db.get_value("User", self.HOST, "user_type"), "Website User")
		self.assertEqual(frappe.db.get_value("User", self.STAFF, "user_type"), "System User")

	def upload(self, filename, content):
		from io import BytesIO

		from frappe.handler import upload_file
		from werkzeug.test import EnvironBuilder
		from werkzeug.wrappers import Request

		env = EnvironBuilder(method="POST", data={"file": (BytesIO(content), filename), "is_private": "0"}).get_environ()
		frappe.local.request = Request(env)
		frappe.local.form_dict = frappe._dict(is_private="0", folder="Home")
		self.addCleanup(lambda: setattr(frappe.local, "request", None))
		return upload_file()

	def test_a_host_can_upload_a_photo_but_not_an_svg(self):
		self.make(self.HOST, ["Scheduler Host"])
		frappe.set_user(self.HOST)
		with self.assertRaises(frappe.ValidationError):
			self.upload("t50-probe.svg", b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>')
		self.assertFalse(frappe.db.exists("File", {"file_name": "t50-probe.svg"}))
		png = bytes.fromhex(
			"89504e470d0a1a0a0000000d4948445200000001000000010806000000"
			"1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082"
		)
		doc = self.upload("t50-photo.png", png)
		self.addCleanup(frappe.delete_doc, "File", doc.name, force=True, ignore_permissions=True)
		self.assertTrue(doc.file_url.endswith(".png"))
