"""T-23: Gmail sending: Connected App, connect flow, mailbox state.

Run: bench --site scheduler.localhost run-tests --app benchpress_scheduler --module benchpress_scheduler.tests.test_int_gmail

No network: the Gmail profile comes from tests/fixtures/google/gmail_profile.json through `responses`.
The live OAuth SMTP send is UNVERIFIED (L3, docs/INTEGRATIONS.md). Fixtures reuse the t19.* users of test_int_mail.
"""

import email
import json
from unittest import mock
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import frappe
import responses

from benchpress_scheduler.api import integrations as api
from benchpress_scheduler.integrations import gmail, google
from benchpress_scheduler.notify import mail
from benchpress_scheduler.tests import test_int_mail as base

FIXTURES = Path(__file__).parent / "fixtures" / "google"
H1, H2 = base.H1, base.H2
LINE = "Booking emails go out from the workspace address. Replies come to you."


def profile(address=None):
	body = json.loads((FIXTURES / "gmail_profile.json").read_text())
	if address:
		body["emailAddress"] = address
	return body


class GmailCase(base.MailCase):
	def setUp(self):
		self.wipe()
		super().setUp()
		self.addCleanup(self.wipe)

	@staticmethod
	def wipe():
		frappe.set_user("Administrator")
		frappe.db.rollback()
		for n in frappe.get_all("Email Account", filters={"connected_app": ("like", "benchpress-scheduler-gmail%")}, pluck="name"):
			frappe.delete_doc("Email Account", n, force=True, ignore_permissions=True)
		for n in frappe.get_all("Token Cache", filters={"connected_app": ("like", "benchpress-scheduler-%")}, pluck="name"):
			frappe.delete_doc("Token Cache", n, force=True, ignore_permissions=True)
		providers = (google.CONNECTED_APP_PROVIDER_NAME, google.CALENDAR_APP_PROVIDER_NAME)
		for n in frappe.get_all("Connected App", filters={"provider_name": ("in", providers)}, pluck="name"):
			frappe.delete_doc("Connected App", n, force=True, ignore_permissions=True)
		doc = frappe.get_doc("Google Settings")
		doc.enable, doc.client_id, doc.client_secret = 0, "", ""
		doc.flags.ignore_permissions = True
		doc.save()
		frappe.db.delete("__Auth", {"doctype": "Google Settings", "fieldname": "client_secret"})
		frappe.local.outgoing_email_account = {}
		frappe.db.commit()  # nosemgrep

	def as_user(self, user):
		frappe.set_user(user)
		self.addCleanup(frappe.set_user, "Administrator")

	def set_client(self):
		google.save_client("FAKE-GOOGLE-CLIENT-ID.apps.example.com", "FAKE-GOOGLE-CLIENT-SECRET-VALUE")
		frappe.db.commit()  # nosemgrep

	def give_token(self, user=H1):
		"""What Frappe's callback would store after consent."""
		app = gmail.connected_app()
		cache = app.get_token_cache(user)
		cache.update_data({"access_token": "FAKE-ACCESS-M1", "refresh_token": "FAKE-REFRESH-M1", "expires_in": 3599, "token_type": "Bearer", "scope": google.GMAIL_SCOPE})
		frappe.db.commit()  # nosemgrep

	def connect(self, address=None, user=H1):
		self.as_user(user)
		self.set_client()
		api.begin_gmail_connect()
		self.give_token(user)
		with responses.RequestsMock() as rsps:
			rsps.add(responses.GET, gmail.PROFILE_URL, json=profile(address), status=200)
			return api.finish_gmail_connect()


class TestMailState(GmailCase):
	def test_no_matching_account_is_default_with_line(self):
		self.default_account("t19.default@example.com", default_outgoing=1)
		self.as_user(H1)
		out = api.get_mail_state()
		self.assertEqual(out["state"], "default_account")
		self.assertEqual(out["line"], LINE)

	def test_state_is_per_caller(self):
		self.default_account("t19.default@example.com", default_outgoing=1)
		self.default_account(H1)
		self.as_user(H2)
		self.assertEqual(api.get_mail_state()["state"], "default_account")
		self.as_user(H1)
		out = api.get_mail_state()
		self.assertEqual((out["state"], out["address"]), ("host_mailbox", H1))

	def test_role_checked_and_guest_refused(self):
		frappe.set_user("Guest")
		self.addCleanup(frappe.set_user, "Administrator")
		for fn in (api.get_mail_state, api.begin_gmail_connect, api.finish_gmail_connect, api.disconnect_mail):
			with self.assertRaises(frappe.PermissionError):
				fn()
		for fn in (api.get_mail_state, api.begin_gmail_connect, api.finish_gmail_connect, api.disconnect_mail):
			self.assertNotIn(fn, frappe.guest_methods)


class TestBegin(GmailCase):
	def test_not_configured_without_google_settings(self):
		self.as_user(H1)
		with self.assertRaises(frappe.ValidationError):
			api.begin_gmail_connect()
		self.assertEqual(frappe.local.response["sched_error"]["code"], "NOT_CONFIGURED")
		self.assertFalse(frappe.db.exists("Connected App", {"provider_name": google.CONNECTED_APP_PROVIDER_NAME}))

	def test_reuses_connected_app_from_save_client(self):
		self.set_client()
		before = frappe.db.get_value("Connected App", {"provider_name": google.CONNECTED_APP_PROVIDER_NAME}, "name")
		self.assertEqual(before, google.CONNECTED_APP_NAME)
		self.as_user(H1)
		frappe.utils.set_request(method="POST", path="/api/method/benchpress_scheduler.api.integrations.begin_gmail_connect")
		self.addCleanup(setattr, frappe.local, "request", None)
		url = api.begin_gmail_connect()["url"]
		self.assertEqual(frappe.db.count("Connected App", {"provider_name": google.CONNECTED_APP_PROVIDER_NAME}), 1)
		q = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
		self.assertEqual(urlsplit(url).netloc, "accounts.google.com")
		self.assertEqual(q["scope"], google.GMAIL_SCOPE)
		self.assertEqual(q["client_id"], "FAKE-GOOGLE-CLIENT-ID.apps.example.com")
		self.assertIn(google.CONNECTED_APP_NAME, q["redirect_uri"])
		cache = frappe.get_doc("Token Cache", f"{before}-{H1}")
		self.assertTrue(cache.success_uri.endswith("/scheduler/integrations?gmail=1"), cache.success_uri)
		self.assertEqual(cache.state, q["state"])

	def test_creates_connected_app_when_missing(self):
		self.set_client()
		frappe.delete_doc("Connected App", google.CONNECTED_APP_NAME, force=True, ignore_permissions=True)
		frappe.db.commit()  # nosemgrep
		self.as_user(H1)
		url = api.begin_gmail_connect()["url"]
		self.assertTrue(url.startswith("https://accounts.google.com/"))
		self.assertEqual(frappe.db.get_value("Connected App", {"provider_name": google.CONNECTED_APP_PROVIDER_NAME}, "name"), google.CONNECTED_APP_NAME)


class TestFinish(GmailCase):
	def test_address_comes_from_gmail_and_caller_input_is_ignored(self):
		self.as_user(H1)
		self.set_client()
		api.begin_gmail_connect()
		self.give_token()
		with responses.RequestsMock() as rsps:
			rsps.add(responses.GET, gmail.PROFILE_URL, json=profile(), status=200)
			with self.assertRaises(TypeError):  # the method takes no input at all
				api.finish_gmail_connect(address="attacker@example.com")
			frappe.local.form_dict["address"] = "attacker@example.com"
			out = api.finish_gmail_connect()
			self.assertEqual(rsps.calls[0].request.headers["Authorization"], "Bearer FAKE-ACCESS-M1")
		self.assertEqual((out["state"], out["address"]), ("host_mailbox", H1))
		self.assertFalse(frappe.db.exists("Email Account", {"email_id": "attacker@example.com"}))
		acc = frappe.get_doc("Email Account", {"email_id": H1})
		self.assertEqual((acc.auth_method, acc.connected_app, acc.connected_user, acc.enable_outgoing, acc.default_outgoing), ("OAuth", google.CONNECTED_APP_NAME, H1, 1, 0))
		self.assertEqual(acc.smtp_server, "smtp.gmail.com")
		self.assertNotIn("FAKE-ACCESS", json.dumps(out))

	def test_without_consent_is_invalid(self):
		self.as_user(H1)
		self.set_client()
		api.begin_gmail_connect()
		with self.assertRaises(frappe.ValidationError):
			api.finish_gmail_connect()
		self.assertEqual(frappe.local.response["sched_error"]["code"], "INVALID")

	def test_gmail_error_is_invalid_and_creates_nothing(self):
		self.as_user(H1)
		self.set_client()
		api.begin_gmail_connect()
		self.give_token()
		with responses.RequestsMock() as rsps:
			rsps.add(responses.GET, gmail.PROFILE_URL, json={"error": {"code": 401}}, status=401)
			with self.assertRaises(frappe.ValidationError):
				api.finish_gmail_connect()
		self.assertFalse(frappe.db.exists("Email Account", {"email_id": H1}))

	def test_address_owned_by_another_account_refused(self):
		self.default_account(H1)  # a plain account already holds the address
		self.as_user(H1)
		self.set_client()
		api.begin_gmail_connect()
		self.give_token()
		with responses.RequestsMock() as rsps:
			rsps.add(responses.GET, gmail.PROFILE_URL, json=profile(), status=200)
			with self.assertRaises(frappe.ValidationError):
				api.finish_gmail_connect()
		self.assertIsNone(frappe.db.get_value("Email Account", {"email_id": H1}, "connected_app"))

	def test_other_address_is_not_a_host_mailbox(self):
		out = self.connect(address="t19.other@example.com")
		self.assertEqual(out["state"], "default_account")
		self.assertEqual(out["address"], "t19.other@example.com")


class TestSending(GmailCase):
	def test_queued_mail_sender_is_the_host(self):
		self.default_account("t19.default@example.com", default_outgoing=1)
		self.connect()
		self.as_user("Administrator")
		doc = self.booking(invitee_email="demo.invitee@example.com")
		self.send(doc, "created", base.TOKEN)
		inv = self.by_to(self.queued(doc), "demo.invitee@example.com")
		self.assertEqual(email.utils.parseaddr(base.decoded(inv.msg, "From"))[1], H1)
		self.assertEqual(inv.q.email_account, frappe.db.get_value("Email Account", {"email_id": H1}))
		sender, reply_to = mail.sender_for({"email": H1, "display_name": "Demo Host One"})
		self.assertIn(H1, sender)
		self.assertIsNone(reply_to)


class TestDisconnect(GmailCase):
	def test_removes_account_and_token(self):
		self.default_account("t19.default@example.com", default_outgoing=1)
		self.connect()
		self.assertTrue(frappe.db.exists("Token Cache", f"{google.CONNECTED_APP_NAME}-{H1}"))
		out = api.disconnect_mail()
		self.assertFalse(frappe.db.exists("Email Account", {"email_id": H1}))
		self.assertFalse(frappe.db.exists("Token Cache", f"{google.CONNECTED_APP_NAME}-{H1}"))
		self.assertEqual((out["state"], out["line"]), ("default_account", LINE))

	def test_never_touches_another_users_or_a_plain_account(self):
		self.default_account(H2)  # plain account for host 2
		self.connect()
		self.as_user(H2)
		api.disconnect_mail()
		self.assertTrue(frappe.db.exists("Email Account", {"email_id": H1}))
		self.assertTrue(frappe.db.exists("Email Account", {"email_id": H2}))
		self.as_user(H1)
		api.disconnect_mail()
		self.assertTrue(frappe.db.exists("Email Account", {"email_id": H2}))


class TestRemovedHost(GmailCase):
	"""X-7df4cfd20a: the Gmail connection of a host who is removed goes with them, and is not used while it is still there."""

	def account(self, user=H1):
		return frappe.db.exists("Email Account", {"connected_user": user})

	def token(self, user=H1):
		return frappe.db.exists("Token Cache", f"{google.CONNECTED_APP_NAME}-{user}")

	def change_user(self, user=H1, **changes):
		self.addCleanup(self.restore_user, user)
		doc = frappe.get_doc("User", user)
		roles = changes.pop("roles", None)
		doc.update(changes)
		if roles is not None:
			doc.set("roles", [{"role": role} for role in roles])
		doc.save(ignore_permissions=True)

	@staticmethod
	def restore_user(user):
		frappe.set_user("Administrator")
		doc = frappe.get_doc("User", user)
		doc.enabled = 1
		doc.set("roles", [{"role": "Scheduler Host"}])
		doc.save(ignore_permissions=True)
		frappe.db.commit()  # nosemgrep

	def test_disabling_the_user_removes_their_gmail_account_and_token(self):
		self.connect()
		self.as_user("Administrator")
		self.change_user(enabled=0)
		self.assertFalse(self.account())
		self.assertFalse(self.token())

	def test_removing_the_scheduler_role_removes_their_gmail_account(self):
		self.connect()
		self.as_user("Administrator")
		self.change_user(roles=[])
		self.assertFalse(self.account())
		self.assertFalse(self.token())

	def test_deleting_the_host_removes_their_gmail_account(self):
		gone = "t19.gone@example.com"
		base.make_user(gone, ["Scheduler Host"])
		host = base.make_host(gone, "t19-gone", display_name="Demo Gone", timezone="UTC")
		self.addCleanup(lambda: frappe.delete_doc("User", gone, force=True, ignore_permissions=True))
		self.connect(address="t19.gone.mail@example.com", user=gone)
		self.assertTrue(self.account(gone))
		self.as_user("Administrator")
		frappe.delete_doc("Scheduler Host", host.name, force=True, ignore_permissions=True)
		self.assertFalse(self.account(gone))
		self.assertFalse(self.token(gone))

	def test_saving_an_active_host_user_keeps_their_gmail_account(self):
		self.connect()
		self.as_user("Administrator")
		self.change_user(first_name="Renamed")
		self.assertTrue(self.account())
		self.assertTrue(self.token())

	def test_saving_a_user_without_a_scheduler_role_runs_no_disconnect(self):
		self.as_user("Administrator")
		self.change_user(roles=[])
		with mock.patch.object(gmail, "disconnect") as disconnect:
			doc = frappe.get_doc("User", H1)
			doc.first_name = "Again"
			doc.save(ignore_permissions=True)
		disconnect.assert_not_called()

	def test_mail_for_a_disabled_host_goes_out_from_the_default_account(self):
		self.default_account("t19.default@example.com", default_outgoing=1)
		self.connect()
		frappe.db.set_value("User", H1, "enabled", 0)  # a removal that never went through a User save
		self.addCleanup(frappe.db.set_value, "User", H1, "enabled", 1)
		self.assertTrue(self.account())
		sender, reply_to = mail.sender_for({"email": H1, "display_name": "Demo Host One"})
		self.assertIn("t19.default@example.com", sender)
		self.assertNotIn(H1, sender)
		self.assertEqual(reply_to, H1)

	def test_mail_is_refused_when_the_default_account_is_itself_a_removed_hosts_gmail(self):
		self.connect()
		frappe.db.set_value("Email Account", {"connected_user": H1}, "default_outgoing", 1)
		frappe.db.set_value("User", H1, "enabled", 0)  # a removal that never went through a User save
		self.addCleanup(frappe.db.set_value, "User", H1, "enabled", 1)
		with self.assertRaises(mail.ProviderError) as caught:
			mail.sender_for({"email": H1, "display_name": "Demo Host One"})
		self.assertEqual(caught.exception.code, "no_outgoing_email")

	def test_the_patch_removes_the_gmail_of_a_removed_host_and_leaves_others(self):
		from benchpress_scheduler.patches import disable_gmail_of_removed_hosts

		self.connect()
		self.connect(address="t19.second.mail@example.com", user=H2)
		frappe.db.set_value("User", H1, "enabled", 0)  # removed before the hook existed
		self.addCleanup(frappe.db.set_value, "User", H1, "enabled", 1)
		disable_gmail_of_removed_hosts.execute()
		self.assertFalse(self.account(H1))
		self.assertFalse(self.token(H1))
		self.assertEqual(frappe.db.get_value("Email Account", {"connected_user": H2}, "enable_outgoing"), 1)
		self.assertTrue(self.token(H2))

	def test_a_host_the_patch_cleaned_can_connect_gmail_again(self):
		from benchpress_scheduler.patches import disable_gmail_of_removed_hosts

		self.connect()
		frappe.db.set_value("User", H1, "enabled", 0)
		disable_gmail_of_removed_hosts.execute()
		frappe.db.set_value("User", H1, "enabled", 1)
		self.assertEqual(self.connect()["state"], "host_mailbox")
		self.assertEqual(frappe.db.get_value("Email Account", {"connected_user": H1}, "enable_outgoing"), 1)
