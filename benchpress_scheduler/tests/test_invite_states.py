"""Invitations on Frappe's User Invitation (findings 1.4) and the invite states of the People screen (plan 40 §3.2,
D-24, D-25).

Run: bench --site scheduler.localhost run-tests --app benchpress_scheduler --module benchpress_scheduler.tests.test_invite_states

  frappe.core.api.user_invitation.invite_by_email   a Scheduler Admin invites hosts; a System Manager also admins
  invites.after_accept                               the accepted user is a Website User with a Scheduler Host row
  invites.invite_by_email / resend_invitation /      Frappe's, limited: 3 invitations sent again per address a day,
  cancel_invitation                                  10 resends and 50 invites or cancels per admin an hour
  admin.list_invite_states                           one row per Scheduler Host, with the pending invitation to resend

Users t19i.* are made in setUpClass and removed in tearDownClass; invitations are made inside each test and rolled
back. Mail is muted (frappe.flags.mute_emails). The resend counters live in Redis: cleared before and after each test."""

import re
from unittest.mock import patch

import frappe
from frappe.core.api.user_invitation import get_pending_invitations
from frappe.core.doctype.user_invitation.user_invitation import UserInvitation
from frappe.tests import IntegrationTestCase
from werkzeug.test import EnvironBuilder

from benchpress_scheduler import invites
from benchpress_scheduler.api import _setup
from benchpress_scheduler.api import admin as admin_api
from benchpress_scheduler.compat import frappe_invite_by_email as invite_by_email  # extra params on every 16
from benchpress_scheduler.tests import rest
from benchpress_scheduler.tests.test_int_jobs import real_outgoing_account

ADMIN = "t19i.admin@example.com"
ADMIN2 = "t19i.admin2@example.com"
SYSMGR = "t19i.sysmgr@example.com"
HOST = "t19i.host@example.com"
HOST2 = "t19i.host2@example.com"
NOROLE = "t19i.norole@example.com"
USERS = {
	ADMIN: ["Scheduler Admin"], ADMIN2: ["Scheduler Admin"], SYSMGR: ["System Manager"],
	HOST: ["Scheduler Host"], HOST2: ["Scheduler Host"], NOROLE: [],
}
INVITES = [f"t19i.inv{n}@example.com" for n in range(1, 6)]
APP = invites.APP_NAME
ROW_KEYS = {"name", "signed_in", "invited_at", "can_resend", "invitation"}
HOST_DICT_KEYS = {"name", "user", "display_name", "slug", "timezone", "photo", "is_active", "user_enabled", "upcoming", "teams"}
STAMP = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")
COUNTERS = ("rl:benchpress_scheduler.invites.", f"sched_rl:{invites.SENDS_AGAIN_SCOPE}:")


def _remove_users():
	frappe.set_user("Administrator")
	emails = list(USERS) + INVITES
	for name in frappe.get_all("User Invitation", filters={"email": ("in", emails)}, pluck="name"):
		frappe.delete_doc("User Invitation", name, force=True, ignore_permissions=True, delete_permanently=True)
	for email in emails:
		for h in frappe.get_all("Scheduler Host", filters={"user": email}, pluck="name"):
			frappe.delete_doc("Scheduler Host", h, force=True, ignore_permissions=True)
		if frappe.db.exists("User", email):
			frappe.delete_doc("User", email, force=True, ignore_permissions=True, delete_permanently=True)


def _make_user(email, roles):
	user = frappe.get_doc(
		{"doctype": "User", "email": email, "first_name": "T19I", "send_welcome_email": 0, "enabled": 1,
		 "roles": [{"role": r} for r in roles]}
	)
	user.flags.ignore_permissions = True
	user.insert()


def _host_row(email, slug):
	return frappe.get_doc(
		{"doctype": "Scheduler Host", "user": email, "slug": slug, "display_name": f"Demo {slug}", "timezone": "UTC", "is_active": 1}
	).insert(ignore_permissions=True)


def _clear_counters():
	for counter in COUNTERS:
		frappe.cache.delete_keys(counter)


# sends the invitation mail, on inviting and on resending: send_invitation_mail from Frappe 16.28, _after_insert before
SEND_MAIL = "frappe.core.doctype.user_invitation.user_invitation.UserInvitation." + (
	"send_invitation_mail" if hasattr(UserInvitation, "send_invitation_mail") else "_after_insert"
)

class TestInvitations(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		_remove_users()
		for email, roles in USERS.items():
			_make_user(email, roles)
		cls.host_name = _host_row(HOST, "t19i-host").name
		cls.host2_name = _host_row(HOST2, "t19i-host-two").name
		frappe.db.commit()  # nosemgrep - the users must exist across set_user calls; removed in tearDownClass

	@classmethod
	def tearDownClass(cls):
		frappe.db.rollback()
		_remove_users()
		_clear_counters()
		frappe.db.commit()  # nosemgrep
		super().tearDownClass()

	def setUp(self):
		_clear_counters()
		self._patches = [
			patch.dict(frappe.flags, {"mute_emails": True}),
			patch.object(_setup, "email_ready", return_value=True),
			# links in the mail come from the request when the site sets no host_name, as on CI
			patch.dict(frappe.local.conf, {"host_name": None, "hostname": None}),
		]
		for p in self._patches:
			p.start()
		real_outgoing_account(self)

	def tearDown(self):
		for p in reversed(self._patches):
			p.stop()
		frappe.local.request = None
		frappe.local.form_dict = frappe._dict()
		frappe.db.rollback()
		frappe.set_user("Administrator")
		_clear_counters()

	# -- helpers -----------------------------------------------------------------------------------------
	def invite(self, email, user=ADMIN, roles=("Scheduler Host",), **extra):
		return rest.call_as(user, invite_by_email, email, list(roles), "/scheduler", APP, **extra)

	def invitation(self, email):
		return frappe.get_doc("User Invitation", {"email": email, "app_name": APP, "status": "Pending"})

	def accept(self, email):
		invitation = self.invitation(email)
		frappe.set_user("Guest")
		try:
			invitation.accept(ignore_permissions=True)
		finally:
			frappe.set_user("Administrator")
		return invitation

	def states(self, user=ADMIN):
		return {row["name"]: row for row in rest.call_as(user, admin_api.list_invite_states)}

	def resend(self, name, user=ADMIN):
		"""Frappe's resend through the override, as a POST request so the rate limits count."""
		return self.post(user, invites.resend_invitation, name=name, app_name=APP)

	def invite_limited(self, email, user=ADMIN):
		"""Frappe's invite through the override (the People screen's call), as a POST request."""
		return self.post(user, invites.invite_by_email, emails=email, roles=["Scheduler Host"], redirect_to_path="/scheduler", app_name=APP)

	def post(self, user, fn, **args):
		frappe.local.request = EnvironBuilder(method="POST", path="/api/method/x", base_url="http://scheduler.localhost").get_request()
		frappe.local.form_dict = frappe._dict(args)
		try:
			return rest.status_of(user, fn, **args)
		finally:
			frappe.local.request = None

	# -- invite and accept --------------------------------------------------------------------------------
	def test_an_admin_invites_a_host_who_becomes_a_website_user_with_a_host_row(self):
		out = self.invite(" T19I.Inv1@Example.com ".strip().lower(), host_full_name="Demo Invitee", host_time_zone="Asia/Kolkata")
		self.assertEqual(out["invited_emails"], [INVITES[0]])
		self.assertFalse(frappe.db.exists("Scheduler Host", {"user": INVITES[0]}))  # nothing until accepted
		invitation = self.invitation(INVITES[0])
		self.assertEqual((invitation.host_full_name, invitation.host_time_zone), ("Demo Invitee", "Asia/Kolkata"))
		self.assertEqual([r.role for r in invitation.roles], ["Scheduler Host"])
		self.accept(INVITES[0])
		user = frappe.get_doc("User", INVITES[0])
		self.assertEqual(user.user_type, "Website User")  # SEC-09: a host never uses Desk
		self.assertEqual({r.role for r in user.roles}, {"Scheduler Host"})
		self.assertEqual(user.full_name, "Demo Invitee")
		host = frappe.get_doc("Scheduler Host", {"user": INVITES[0]})
		self.assertEqual((host.display_name, host.timezone, host.is_active), ("Demo Invitee", "Asia/Kolkata", 1))
		self.assertTrue(host.slug.startswith("demo-invitee"))
		self.assertEqual(frappe.db.get_value("User Invitation", invitation.name, "status"), "Accepted")

	def test_a_taken_slug_and_an_unknown_zone_still_give_a_host(self):
		frappe.db.set_value("Scheduler Host", self.host_name, "slug", "demo-invitee")
		self.invite(INVITES[0], host_full_name="Demo Invitee", host_time_zone="Mars/Base")
		self.accept(INVITES[0])
		host = frappe.get_doc("Scheduler Host", {"user": INVITES[0]})
		self.assertNotEqual(host.slug, "demo-invitee")
		self.assertTrue(host.slug.startswith("demo-invitee-"))
		self.assertEqual(host.timezone, frappe.get_cached_doc("Scheduler Settings").default_timezone or "UTC")

	def test_accepting_twice_or_an_existing_host_never_makes_a_second_row(self):
		self.invite(HOST2)  # a host from before (a host row, never signed in) invited again
		self.accept(HOST2)
		self.assertEqual(frappe.db.count("Scheduler Host", {"user": HOST2}), 1)

	def test_who_may_invite_whom(self):
		# a Scheduler Admin invites hosts, not admins; a System Manager may invite both; hosts and guests nobody
		with self.assertRaises(frappe.ValidationError):
			self.invite(INVITES[0], roles=("Scheduler Admin",))
		with self.assertRaises(frappe.ValidationError):
			self.invite(INVITES[0], roles=("System Manager",))
		self.assertFalse(frappe.db.exists("User Invitation", {"email": INVITES[0]}))
		self.invite(INVITES[0], user=SYSMGR, roles=("Scheduler Admin",))
		self.accept(INVITES[0])
		user = frappe.get_doc("User", INVITES[0])
		self.assertEqual(({r.role for r in user.roles}, user.user_type), ({"Scheduler Admin"}, "Website User"))
		self.assertFalse(frappe.db.exists("Scheduler Host", {"user": INVITES[0]}))  # an admin takes no bookings
		for who in (HOST, NOROLE, "Guest"):
			with self.assertRaises(frappe.PermissionError, msg=who):
				self.invite(INVITES[1], user=who)
		self.assertFalse(frappe.db.exists("User Invitation", {"email": INVITES[1]}))

	def test_the_invitation_email_names_no_admin_and_shows_the_apps_address(self):
		html = frappe.render_template(
			"templates/emails/user_invitation.html",
			{"title": "Benchpress Scheduler", "invited_by": "Secret Admin Person", "expiry_days": 3,
			 "invite_link": "https://demo.example.com/api/method/frappe.core.api.user_invitation.accept_invitation?key=0a1b2c"},
		)
		self.assertNotIn("Secret Admin Person", html)
		self.assertIn("https://demo.example.com/invite/0a1b2c", html)
		self.assertNotIn("frappe", html.lower())
		self.assertIn("3 days", html)

	def test_the_expired_and_cancelled_emails_are_in_the_scheduler_look_and_name_nobody(self):
		for template, heading in (("user_invitation_expired", "has expired"), ("user_invitation_cancelled", "was cancelled")):
			html = frappe.render_template(f"templates/emails/{template}.html", {"title": "Benchpress Scheduler"})
			self.assertIn(heading, html, template)
			self.assertNotIn("site administrator", html, template)
			self.assertNotIn("frappe", html.lower(), template)
			self.assertNotIn("email-title", html, template)  # Frappe's own markup is replaced

	def test_the_invite_address_leads_to_frappes_accept_method(self):
		from frappe.website.path_resolver import resolve_redirect

		frappe.cache.delete_key("website_redirects")
		with self.assertRaises(frappe.Redirect):
			resolve_redirect("invite/0a1b2c3d")
		self.assertEqual(frappe.flags.redirect_location, "/api/method/frappe.core.api.user_invitation.accept_invitation?key=0a1b2c3d")
		frappe.flags.redirect_location = None
		resolve_redirect("invite/not-a-key")  # only a key of hex digits is passed on
		self.assertFalse(frappe.flags.redirect_location)

	def test_pending_invitations_are_listed_and_counted(self):
		self.invite(INVITES[0], host_full_name="Demo One")
		pending = rest.call_as(ADMIN, get_pending_invitations, APP)
		self.assertIn(INVITES[0], {row["email"] for row in pending})
		self.assertIn(INVITES[0], _setup.get_pending_invitations([INVITES[0], INVITES[1]]))
		people = next(s for s in rest.call_as(ADMIN, _setup.setup_state)["workspace"]["steps"] if s["key"] == "people")
		self.assertGreaterEqual(people["detail"]["invited"], 1)
		with self.assertRaises(frappe.PermissionError):
			rest.call_as(HOST, get_pending_invitations, APP)

	# -- list_invite_states ---------------------------------------------------------------------------------
	def test_one_row_per_host_in_the_order_of_list_hosts(self):
		hosts = rest.call_as(ADMIN, admin_api.list_hosts)
		rows = rest.call_as(ADMIN, admin_api.list_invite_states)
		self.assertEqual([r["name"] for r in rows], [h["name"] for h in hosts])
		for row in rows:
			self.assertEqual(set(row), ROW_KEYS)
			if row["signed_in"]:
				self.assertIsNone(row["invited_at"])
				self.assertEqual((row["can_resend"], row["invitation"]), (0, ""))
		for host in hosts:
			self.assertEqual(set(host), HOST_DICT_KEYS)
		self.assertNotIn("@", frappe.as_json(rows))  # the state rows carry no address

	def test_a_host_invited_again_carries_the_invitation_to_resend(self):
		frappe.db.set_value("User", HOST2, "last_login", None, update_modified=False)
		row = self.states()[self.host2_name]
		self.assertEqual((row["signed_in"], row["can_resend"], row["invitation"]), (0, 1, ""))
		self.invite(HOST2)
		row = self.states()[self.host2_name]
		self.assertEqual(row["invitation"], self.invitation(HOST2).name)
		frappe.db.set_value("User", HOST2, "last_login", frappe.utils.now_datetime(), update_modified=False)
		row = self.states()[self.host2_name]
		self.assertEqual((row["signed_in"], row["can_resend"], row["invitation"]), (1, 0, ""))

	def test_can_resend_needs_email_an_enabled_user_and_not_the_caller(self):
		frappe.db.set_value("User", HOST2, "last_login", None, update_modified=False)
		self.assertEqual(self.states()[self.host2_name]["can_resend"], 1)
		with patch.object(_setup, "email_ready", return_value=False):
			self.assertEqual(self.states()[self.host2_name]["can_resend"], 0)
		frappe.db.set_value("User", HOST2, "enabled", 0, update_modified=False)
		self.assertEqual(self.states()[self.host2_name]["can_resend"], 0)
		own = _host_row(ADMIN, "t19i-admin-own").name
		frappe.db.set_value("User", ADMIN, "last_login", None, update_modified=False)
		self.assertEqual(self.states(ADMIN)[own]["can_resend"], 0)
		self.assertEqual(self.states(ADMIN2)[own]["can_resend"], 1)

	def test_a_never_invited_host_has_no_invited_at(self):
		frappe.db.set_value("User", HOST, {"last_login": None, "last_reset_password_key_generated_on": None}, update_modified=False)
		row = self.states()[self.host_name]
		self.assertEqual(row, {"name": self.host_name, "signed_in": 0, "invited_at": None, "can_resend": 1, "invitation": ""})

	def test_host_guest_and_no_role_cannot_read_the_states(self):
		for user in (HOST, "Guest", NOROLE):
			self.assertEqual(rest.status_of(user, admin_api.list_invite_states), 403, user)

	# -- resend ----------------------------------------------------------------------------------------------
	def test_resend_makes_a_new_link_and_only_for_a_pending_invitation(self):
		self.invite(INVITES[0])
		invitation = self.invitation(INVITES[0])
		key = frappe.db.get_value("User Invitation", invitation.name, "key")
		self.assertEqual(self.resend(invitation.name), 200)
		self.assertNotEqual(frappe.db.get_value("User Invitation", invitation.name, "key"), key)  # the old link is dead
		self.accept(INVITES[0])
		self.assertEqual(self.resend(invitation.name), 417)  # accepted: nothing to send again
		self.assertEqual(self.resend("no-such-invitation"), 417)

	def test_three_sends_again_per_address_in_24_hours(self):
		"""D-25: the limit is on the address, so cancelling and inviting again does not reset it."""
		self.assertEqual(invites.SENDS_AGAIN_PER_ADDRESS, (3, 86400))
		self.invite(INVITES[0])
		self.invite(INVITES[1])
		first, second = self.invitation(INVITES[0]).name, self.invitation(INVITES[1]).name
		with patch(SEND_MAIL) as send:
			for n in range(3):
				self.assertEqual(self.resend(first), 200, f"resend {n + 1}")
			self.assertEqual(self.resend(first), 429)
			self.assertEqual(self.resend(first, user=ADMIN2), 429)  # the limit is on the address
			self.assertEqual(self.resend(second), 200)  # another address is not touched by it
			self.assertEqual(self.post(ADMIN, invites.cancel_invitation, name=first, app_name=APP), 200)
			self.invite(INVITES[0])
			self.assertEqual(self.resend(self.invitation(INVITES[0]).name), 429)  # a new invitation, the same address
			self.assertEqual(send.call_count, 5)  # three resends, the other address's one, and the new invitation

	def test_inviting_someone_with_an_account_again_counts_as_sending_again(self):
		"""A host invited before User Invitation gets Resend as a fresh invitation: the same limit applies."""
		with patch(SEND_MAIL):
			self.assertEqual(self.invite_limited(HOST2), 200)
			name = self.invitation(HOST2).name
			self.assertEqual(self.resend(name), 200)
			self.assertEqual(self.resend(name), 200)
			self.assertEqual(self.resend(name), 429)
			self.assertEqual(self.invite_limited(INVITES[2]), 200)  # a new address is not counted

	def test_invite_and_cancel_check_the_role_before_the_limits(self):
		self.invite(INVITES[0])
		name = self.invitation(INVITES[0]).name
		for user in (HOST, NOROLE, "Guest"):
			self.assertEqual(self.invite_limited(INVITES[1], user=user), 403, user)
			self.assertEqual(self.post(user, invites.cancel_invitation, name=name, app_name=APP), 403, user)
		self.assertEqual(frappe.db.get_value("User Invitation", name, "status"), "Pending")

	def test_ten_resends_per_admin_in_an_hour(self):
		self.assertEqual(invites.RESEND_PER_ADMIN, (10, 3600))
		for email in INVITES:
			self.invite(email)
		names = [self.invitation(email).name for email in INVITES]
		with patch(SEND_MAIL) as send:
			for name in names[:3]:
				for _ in range(3):
					self.assertEqual(self.resend(name), 200)
			self.assertEqual(self.resend(names[3]), 200)  # ten
			self.assertEqual(self.resend(names[4]), 429)  # a fresh invitation: still this admin's limit
			self.assertEqual(self.resend(names[4], user=ADMIN2), 200)  # another admin has a limit of their own
			self.assertEqual(send.call_count, 11)

	def test_the_role_check_comes_before_the_rate_limit(self):
		"""A refused caller never uses up an invitation's resends."""
		self.invite(INVITES[0])
		name = self.invitation(INVITES[0]).name
		with patch(SEND_MAIL) as send:
			for user in (HOST, NOROLE, "Guest") * 2:
				self.assertEqual(self.resend(name, user=user), 403, user)
			for _ in range(3):
				self.assertEqual(self.resend(name), 200)
			self.assertEqual(send.call_count, 3)

	def test_the_overrides_replace_frappes_invite_resend_and_cancel(self):
		overrides = frappe.get_hooks("override_whitelisted_methods")
		for method in ("invite_by_email", "resend_invitation", "cancel_invitation"):
			self.assertEqual(overrides[f"frappe.core.api.user_invitation.{method}"], [f"benchpress_scheduler.invites.{method}"])
