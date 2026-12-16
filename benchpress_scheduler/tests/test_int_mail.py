"""T-19: booking mail. Real rendering, real Email Queue rows, real jobs through jobs.runner.

Run: bench --site scheduler.localhost run-tests --app benchpress_scheduler --module benchpress_scheduler.tests.test_int_mail

Fixtures: users t19.* (hosts), slugs t19-*, bookings bk_191... They are committed and removed again.
"""

import email
import json
import re
import time
import unittest
from datetime import timedelta
from email.header import decode_header, make_header
from unittest import mock

import frappe
import vobject
from frappe.tests import IntegrationTestCase

from benchpress_scheduler.compat import MAIL_REDACTION
from benchpress_scheduler.engine import history
from benchpress_scheduler.engine.validation import utcnow
from benchpress_scheduler.jobs import outbox, runner
from benchpress_scheduler.notify import ics, mail
from benchpress_scheduler.tests.test_doctypes import make_booking, make_event, make_host, make_user

H1 = "t19.host1@example.com"
H2 = "t19.host2@example.com"
TOKEN = "TOKEN-t19-0123456789abcdefghijklmnopqrstuvwxyz"
UID = "bk_" + "191" * 8
BANNED = re.compile(r"frappe|erpnext|nylas|\bAI\b|token|oauth|zoom|teams|outlook", re.I)


_COUNTER = [0]


def future(days=None, hour=9):
	"""A distinct day for each call, so lock keys of different test bookings never collide."""
	if days is None:
		_COUNTER[0] += 1
		days = 20 + _COUNTER[0]
	return (utcnow() + timedelta(days=days)).replace(hour=hour, minute=0, second=0, microsecond=0)


def decoded(msg, name):
	value = msg.get(name)
	return str(make_header(decode_header(value))) if value else ""


class MailCase(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		frappe.set_user("Administrator")
		# Frappe keeps one default outgoing account: remember the site's own so the tests can put it back
		cls.site_default_account = frappe.db.get_value("Email Account", {"default_outgoing": 1}, "name")
		cls.cleanup_all()
		make_user(H1, ["Scheduler Host"])
		make_user(H2, ["Scheduler Host"])
		cls.h1 = make_host(H1, "t19-host1", display_name="Demo Host One", timezone="Europe/Berlin")
		cls.h2 = make_host(H2, "t19-host2", display_name="Demo Host Two", timezone="UTC")
		frappe.db.commit()  # nosemgrep

	@classmethod
	def cleanup_all(cls):
		frappe.db.rollback()
		hosts = frappe.get_all("Scheduler Host", filters={"user": ("like", "t19.%")}, pluck="name")
		events = frappe.get_all("Scheduler Event Type", filters={"host": ("in", hosts or ["~none~"])}, pluck="name")
		bookings = frappe.get_all("Scheduler Booking", filters={"event_type": ("in", events or ["~none~"])}, pluck="name")
		for b in bookings:
			for n in frappe.get_all("Scheduler Job", filters={"booking": b}, pluck="name"):
				frappe.delete_doc("Scheduler Job", n, force=True, ignore_permissions=True)
			for n in frappe.get_all("Email Queue", filters={"reference_name": b}, pluck="name"):
				frappe.delete_doc("Email Queue", n, force=True, ignore_permissions=True)
			frappe.delete_doc("Scheduler Booking", b, force=True, ignore_permissions=True)
		for n in events:
			frappe.delete_doc("Scheduler Event Type", n, force=True, ignore_permissions=True)
		for n in hosts:
			frappe.db.set_value("Scheduler Host", n, "default_schedule", None)
			frappe.delete_doc("Scheduler Host", n, force=True, ignore_permissions=True)
		for n in frappe.get_all("Email Account", filters={"email_id": ("like", "t19.%")}, pluck="name"):
			frappe.delete_doc("Email Account", n, force=True, ignore_permissions=True)
		cls.restore_site_default_account()
		for e in (H1, H2):
			if frappe.db.exists("User", e):
				frappe.delete_doc("User", e, force=True, ignore_permissions=True)
		frappe.db.commit()  # nosemgrep

	@classmethod
	def restore_site_default_account(cls):
		name = getattr(cls, "site_default_account", None)
		if name and frappe.db.exists("Email Account", name) and not frappe.db.exists("Email Account", {"default_outgoing": 1}):
			frappe.db.set_value("Email Account", name, "default_outgoing", 1)

	@classmethod
	def tearDownClass(cls):
		frappe.set_user("Administrator")
		cls.cleanup_all()
		frappe.local.outgoing_email_account = {}
		super().tearDownClass()

	def setUp(self):
		self.created = []
		self.event = make_event(host=self.h1.name, slug="t19-call", title="Intro call").insert(ignore_permissions=True)
		self.addCleanup(self.reset)
		frappe.local.outgoing_email_account = {}
		self.enqueue_patch = mock.patch.object(frappe, "enqueue")
		self.enqueue_patch.start()
		self.addCleanup(self.enqueue_patch.stop)
		# these tests follow a mail the server has not answered yet; TestSendAtOnce covers the immediate send
		send_patch = mock.patch.object(mail, "SEND_AT_ONCE", False)
		send_patch.start()
		self.addCleanup(send_patch.stop)

	def reset(self):
		frappe.db.rollback()
		for b in self.created:
			for n in frappe.get_all("Scheduler Job", filters={"booking": b}, pluck="name"):
				frappe.delete_doc("Scheduler Job", n, force=True, ignore_permissions=True)
			for n in frappe.get_all("Email Queue", filters={"reference_name": b}, pluck="name"):
				frappe.delete_doc("Email Queue", n, force=True, ignore_permissions=True)
			if frappe.db.exists("Scheduler Booking", b):
				frappe.delete_doc("Scheduler Booking", b, force=True, ignore_permissions=True)
		for n in frappe.get_all("Scheduler Event Type", filters={"slug": ("like", "t19-%")}, pluck="name"):
			frappe.delete_doc("Scheduler Event Type", n, force=True, ignore_permissions=True)
		for n in frappe.get_all("Email Account", filters={"email_id": ("like", "t19.%")}, pluck="name"):
			frappe.delete_doc("Email Account", n, force=True, ignore_permissions=True)
		self.restore_site_default_account()
		frappe.local.outgoing_email_account = {}
		frappe.db.commit()  # nosemgrep

	# ---- helpers
	def booking(self, uid=None, event=None, hosts=None, **kw):
		start = kw.pop("start", future())
		end = kw.pop("end", start + timedelta(minutes=30))
		kw.setdefault("invitee_timezone", "Asia/Kolkata")
		uid = uid or "bk_" + frappe.generate_hash(length=24)
		status = kw.pop("status", "Confirmed")
		doc = make_booking((event or self.event).name, self.h1.name, start=start, end=end, uid=uid, status=("Pending" if status == "Pending" else "Confirmed"), **kw)
		if status not in ("Pending", "Confirmed"):
			frappe.db.set_value("Scheduler Booking", doc.name, "status", status)
			doc.reload()
		if hosts:
			for h in hosts:
				doc.append("hosts", {"host": h, "role": "Fixed"})
			doc.save(ignore_permissions=True)
		self.created.append(doc.name)
		frappe.db.commit()  # nosemgrep
		return doc

	def send(self, doc, event="created", token=None, only_mail=True, **kw):
		names = outbox.plan(doc.name, event, token, **kw)
		frappe.db.commit()  # nosemgrep
		out = []
		for n in names:
			if only_mail and frappe.db.get_value("Scheduler Job", n, "kind") != "mail":
				continue
			runner.run_job(n)
			out.append(n)
			row = frappe.db.get_value("Scheduler Job", n, ["status", "reason"], as_dict=True)
			if row.status not in ("Sending", "Sent", "Skipped") and not getattr(self, "expect_fail", False):
				print("JOB", row)
		return out

	def default_account(self, email="t19.default@example.com", **kw):
		kw.setdefault("default_outgoing", 0 if email == H1 else 1)
		doc = frappe.get_doc(
			{"doctype": "Email Account", "email_account_name": "T19 " + email, "email_id": email,
			 "enable_outgoing": 1, "smtp_server": "localhost", "no_smtp_authentication": 1, "awaiting_password": 0,
			 **kw}
		).insert(ignore_permissions=True)
		frappe.db.commit()  # nosemgrep
		frappe.local.outgoing_email_account = {}
		return doc

	def queued(self, doc):
		rows = frappe.get_all("Email Queue", filters={"reference_name": doc.name}, pluck="name", order_by="creation asc, name asc")
		out = []
		for n in rows:
			q = frappe.get_doc("Email Queue", n)
			msg = email.message_from_string(q.message)
			out.append(
				frappe._dict(
					q=q, msg=msg, to=[r.recipient for r in q.recipients],
					html=self.part(msg, "text/html"), text=self.part(msg, "text/plain"),
					ics=self.part(msg, "text/calendar"), subject=decoded(msg, "Subject"),
				)
			)
		return out

	@staticmethod
	def part(msg, ctype):
		for p in msg.walk():
			if p.get_content_type() == ctype:
				return p.get_payload(decode=True).decode("utf-8")
		return ""

	def by_to(self, rows, address):
		return [r for r in rows if address in r.to][0]


class TestConfirmation(MailCase):
	def test_one_mail_per_invitee_and_host_zones_and_links(self):
		self.default_account()
		doc = self.booking(uid=UID, invitee_email="demo.invitee@example.com", hosts=[self.h2.name],
			answers=json.dumps({"company": "Demo Co"}))
		frappe.db.set_value("Scheduler Booking", doc.name, "invitee_timezone", "Asia/Kolkata")
		doc.reload()
		jobs = self.send(doc, "created", TOKEN)
		rows = self.queued(doc)
		self.assertEqual(len(jobs), 3)  # invitee + two hosts
		self.assertEqual(sorted(r for x in rows for r in x.to), sorted([H1, H2, "demo.invitee@example.com"]))
		inv = self.by_to(rows, "demo.invitee@example.com")
		h1 = self.by_to(rows, H1)
		# invitee: zone name in their zone, reschedule and cancel link, invite attached
		self.assertIn("Asia/Kolkata, GMT+5:30", inv.html)
		self.assertIn("/book/r#" + TOKEN, inv.html)
		self.assertIn("Reschedule", inv.html)
		self.assertIn("Cancel booking", inv.html)
		self.assertTrue(inv.ics)
		self.assertTrue(inv.subject.startswith("Confirmed: Intro call with Demo Host One, Demo Host Two on "))
		# host: own zone (Europe/Berlin), answers, no manage link, open-booking link, no invite
		self.assertIn("Europe/Berlin, GMT+1", h1.html)
		self.assertIn("Demo Co", h1.html)
		self.assertNotIn(TOKEN, h1.html + h1.text)
		self.assertNotIn("/book/r", h1.html)
		self.assertIn(f"/scheduler/bookings/{UID}", h1.html)
		self.assertFalse(h1.ics)
		self.assertTrue(h1.subject.startswith("New booking: Demo Invitee, Intro call, "))
		h2 = self.by_to(rows, H2)
		self.assertIn("UTC", h2.html)
		for x in rows:
			self.assertFalse(BANNED.search(re.sub(r"(?i)manage_token_url|/book/r#\S+", "", x.html)), BANNED.search(x.html))
			self.assertNotIn("unsubscribe", x.html.lower())
			self.assertEqual(x.q.add_unsubscribe_link, 0)
			self.assertNotIn("frappe", x.html.lower())

	def test_mailed_ics_is_a_request_without_manage_link(self):
		self.default_account()
		doc = self.booking(invitee_email="demo.invitee@example.com", join_url="https://meet.example.com/benchpress-abc",
			location_type="Jitsi")
		self.send(doc, "created", TOKEN)
		inv = self.by_to(self.queued(doc), "demo.invitee@example.com")
		cal = vobject.readOne(inv.ics, validate=True)
		self.assertEqual(cal.method.value, "REQUEST")
		self.assertNotIn(TOKEN, inv.ics)
		self.assertNotIn("/book/r", inv.ics)
		self.assertEqual(cal.vevent.organizer.value, "mailto:" + H1)
		self.assertEqual(cal.vevent.attendee.value, "mailto:demo.invitee@example.com")
		self.assertEqual(cal.vevent.location.value, "https://meet.example.com/benchpress-abc")

	def test_phone_and_in_person_put_number_or_address_in_location(self):
		self.default_account()
		for kind, text in (("Phone", "+49 30 1234567"), ("In person", "Demo Street 1, Berlin")):
			ev = make_event(host=self.h1.name, slug="t19-" + kind.lower().replace(" ", ""), title=kind).insert(ignore_permissions=True)
			doc = self.booking(event=ev, invitee_email="demo.invitee@example.com", location_type=kind, location_text=text)
			self.assertEqual(vobject.readOne(ics.for_invitee(doc)).vevent.location.value, text)
			self.send(doc, "created", TOKEN)
			inv = self.by_to(self.queued(doc), "demo.invitee@example.com")
			self.assertEqual(vobject.readOne(inv.ics).vevent.location.value, text)

	def test_ics_through_the_lifecycle_same_uid_sequence_rising_cancel(self):
		doc = self.booking(invitee_email="demo.invitee@example.com", sequence=0)
		a = vobject.readOne(ics.for_invitee(doc, now=utcnow())).vevent
		frappe.db.set_value("Scheduler Booking", doc.name, {"sequence": 1, "start_utc": doc.start_utc + timedelta(hours=1), "end_utc": doc.end_utc + timedelta(hours=1)})
		doc.reload()
		b = vobject.readOne(ics.for_invitee(doc)).vevent
		frappe.db.set_value("Scheduler Booking", doc.name, {"sequence": 2, "status": "Cancelled"})
		doc.reload()
		cal = vobject.readOne(ics.for_invitee(doc, cancel=True), validate=True)
		c = cal.vevent
		self.assertEqual(a.uid.value, b.uid.value)
		self.assertEqual(b.uid.value, c.uid.value)
		self.assertEqual([int(x.sequence.value) for x in (a, b, c)], [0, 1, 2])
		self.assertEqual(cal.method.value, "CANCEL")
		self.assertEqual(c.status.value, "CANCELLED")
		self.assertTrue(c.dtstart.value.utcoffset().total_seconds() == 0)

	def test_browser_variant_has_no_address_and_no_manage_link(self):
		from benchpress_scheduler.engine import booking as engine

		doc = self.booking(invitee_email="demo.invitee@example.com", join_url="https://meet.example.com/x")
		view = {**engine.public_view(doc), "event_title": "Intro@call\nwith a line"}
		text = ics.for_browser(doc, view)
		cal = vobject.readOne(text, validate=True)
		self.assertEqual(cal.method.value, "PUBLISH")
		self.assertEqual(cal.vevent.uid.value, (doc.ics_uid or doc.booking_uid).replace("@", "-"))
		self.assertEqual(cal.vevent.summary.value, "Introcall with a line")
		self.assertIn("https://meet.example.com/x", cal.vevent.location.value)
		for bad in ("ORGANIZER", "ATTENDEE", "@", "/book/r"):
			self.assertNotIn(bad, text)
		self.assertEqual(text, ics.for_browser(doc, view), "the same booking always gives the same file")

	def test_only_a_confirmed_booking_has_a_browser_ics(self):
		from benchpress_scheduler.engine import booking as engine

		doc = self.booking(status="Pending", join_url="https://meet.example.com/secret")
		self.assertEqual(ics.for_browser(doc, engine.public_view(doc)), "")

	def test_group_each_invitee_ics_lists_organiser_and_that_invitee_only(self):
		ev = make_event(host=self.h1.name, slug="t19-group", title="Workshop", kind="Group", seats=5).insert(ignore_permissions=True)
		start = future()
		a = self.booking(event=ev, start=start, invitee_name="Demo Alice", invitee_email="demo.alice@example.com", session_key="t19-s", kind="Group")
		b = self.booking(event=ev, start=start, invitee_name="Demo Bob", invitee_email="demo.bob@example.com", session_key="t19-s", kind="Group")
		self.default_account()
		for d in (a, b):
			self.send(d, "created", TOKEN)
		for d, own, other in ((a, "demo.alice@example.com", "demo.bob@example.com"), (b, "demo.bob@example.com", "demo.alice@example.com")):
			inv = self.by_to(self.queued(d), own)
			ev_ = vobject.readOne(inv.ics, validate=True).vevent
			self.assertEqual([x.value for x in ev_.contents["attendee"]], ["mailto:" + own])
			self.assertEqual(ev_.organizer.value, "mailto:" + H1)
			self.assertNotIn(other, inv.ics)
			self.assertNotIn(other, inv.html)


class TestInjection(MailCase):
	EVIL = "Eve\r\nBcc: victim@example.com\r\nX-Inject: 1\r\nATTENDEE:mailto:evil@example.com"

	def test_cr_lf_in_invitee_name_adds_no_ics_line_and_no_header(self):
		self.default_account()
		doc = self.booking(invitee_email="demo.invitee@example.com")
		frappe.db.set_value("Scheduler Booking", doc.name, "invitee_name", self.EVIL)
		doc.reload()
		self.assertIn("\r\n", doc.invitee_name)
		# the .ics
		text = ics.for_invitee(doc)
		logical = [x for x in text.split("\r\n") if not x.startswith(" ")]
		self.assertEqual(len([x for x in logical if x.startswith("ATTENDEE")]), 1)
		self.assertFalse([x for x in logical if x.startswith(("X-Inject", "Bcc"))])
		self.assertEqual(len(vobject.readOne(text, validate=True).vevent.contents["attendee"]), 1)
		# the mails (host copy has the name in the subject)
		self.send(doc, "created", TOKEN)
		rows = self.queued(doc)
		self.assertEqual(len(rows), 2)
		for r in rows:
			self.assertIsNone(r.msg.get("X-Inject"))
			self.assertIsNone(r.msg.get("Bcc"))
			self.assertNotIn("\n", r.subject)
			self.assertNotIn("\r", r.subject)
			self.assertEqual(r.to if r.to == [H1] else ["demo.invitee@example.com"], r.to)
		host_mail = self.by_to(rows, H1)
		self.assertIn("Eve", host_mail.subject)
		header_block = host_mail.msg.as_string().split("\n\n", 1)[0]
		self.assertFalse([ln for ln in header_block.split("\n") if ln.lower().startswith(("bcc:", "x-inject:"))])

	def test_template_syntax_in_name_is_not_evaluated(self):
		self.default_account()
		doc = self.booking(invitee_email="demo.invitee@example.com", invitee_name="{{ 7*7 }} {% if 1 %}Z{% endif %}")
		self.send(doc, "created", TOKEN)
		host_mail = self.by_to(self.queued(doc), H1)
		self.assertIn("7*7", host_mail.html)
		self.assertNotIn(">49<", host_mail.html)

	def test_hostile_name_in_from_header(self):
		self.default_account()
		frappe.db.set_value("Scheduler Host", self.h1.name, "display_name", 'Eve" <evil@example.com>\r\nBcc: x@example.com')
		doc = self.booking(invitee_email="demo.invitee@example.com")
		self.send(doc, "created", TOKEN)
		inv = self.by_to(self.queued(doc), "demo.invitee@example.com")
		frm = decoded(inv.msg, "From")
		self.assertNotIn("\n", frm)
		self.assertEqual(email.utils.parseaddr(frm)[1], "t19.default@example.com")
		self.assertIsNone(inv.msg.get("Bcc"))
		frappe.db.set_value("Scheduler Host", self.h1.name, "display_name", "Demo Host One")
		frappe.db.commit()  # nosemgrep


class TestSender(MailCase):
	def test_matching_account_gives_from_host(self):
		self.default_account("t19.default@example.com", default_outgoing=1)
		self.default_account(H1)
		doc = self.booking(invitee_email="demo.invitee@example.com")
		self.send(doc, "created", TOKEN)
		inv = self.by_to(self.queued(doc), "demo.invitee@example.com")
		self.assertEqual(email.utils.parseaddr(decoded(inv.msg, "From"))[1], H1)
		self.assertIn("Demo Host One", decoded(inv.msg, "From"))
		self.assertIn(H1, inv.msg.get("Reply-To") or H1)
		self.assertEqual(inv.q.email_account, frappe.db.get_value("Email Account", {"email_id": H1}))

	def test_no_matching_account_uses_default_with_host_name_and_reply_to(self):
		self.default_account("t19.default@example.com", default_outgoing=1)
		doc = self.booking(invitee_email="demo.invitee@example.com")
		self.send(doc, "created", TOKEN)
		inv = self.by_to(self.queued(doc), "demo.invitee@example.com")
		name, addr = email.utils.parseaddr(decoded(inv.msg, "From"))
		self.assertEqual(addr, "t19.default@example.com")
		self.assertEqual(name, "Demo Host One")
		self.assertEqual(email.utils.parseaddr(decoded(inv.msg, "Reply-To"))[1], H1)

	def test_no_outgoing_account_fails_with_clear_reason_and_booking_stays_confirmed(self):
		doc = self.booking(invitee_email="demo.invitee@example.com")
		accounts = frappe.get_all("Email Account", filters={"enable_outgoing": 1}, pluck="name")
		for n in accounts:
			frappe.db.set_value("Email Account", n, "enable_outgoing", 0)
		frappe.db.commit()  # nosemgrep
		def restore():
			for n in accounts:
				frappe.db.set_value("Email Account", n, "enable_outgoing", 1)
			frappe.local.outgoing_email_account = {}
			frappe.db.commit()  # nosemgrep
		self.addCleanup(restore)
		frappe.local.outgoing_email_account = {}
		from frappe.email.doctype.email_account.email_account import EmailAccount

		# find_outgoing -> None: the site has no outgoing account, whatever the demo or the site config holds
		with mock.patch.object(EmailAccount, "find_outgoing", return_value=None), mock.patch.object(frappe, "are_emails_muted", return_value=False), mock.patch.object(frappe, "conf", frappe._dict({k: v for k, v in frappe.conf.items() if k != "mail_server"})):
			names = self.send(doc, "created", TOKEN)
		self.assertTrue(names)
		for n in names:
			row = frappe.db.get_value("Scheduler Job", n, ["status", "reason"], as_dict=True)
			self.assertEqual(row.status, "Failed")
			self.assertIn("Email is not set up", row.reason)
		self.assertEqual(frappe.db.get_value("Scheduler Booking", doc.name, "status"), "Confirmed")
		self.assertEqual(self.queued(doc), [])


class TestPendingAndKinds(MailCase):
	def test_pending_request_received_without_ics_and_host_link(self):
		self.default_account()
		doc = self.booking(uid="bk_" + "192" * 8, status="Pending", invitee_email="demo.invitee@example.com")
		self.send(doc, "pending", TOKEN)
		rows = self.queued(doc)
		inv, host = self.by_to(rows, "demo.invitee@example.com"), self.by_to(rows, H1)
		self.assertTrue(inv.subject.startswith("Request received: Intro call on "))
		self.assertFalse(inv.ics)
		self.assertIn("Waiting for confirmation", inv.html)
		self.assertIn("/book/r#" + TOKEN, inv.html)
		self.assertIn("/scheduler/bookings/bk_" + "192" * 8, host.html)
		self.assertNotIn("/book/r", host.html)
		self.assertTrue(host.subject.startswith("Please answer: Demo Invitee asked for Intro call"))

	def test_rescheduled_and_cancelled_mail(self):
		self.default_account()
		old = future()
		doc = self.booking(invitee_email="demo.invitee@example.com", start=old + timedelta(days=1), end=old + timedelta(days=1, minutes=30), sequence=1)
		history.add_entry(doc.name, "rescheduled", user="Guest", from_start=old)
		self.send(doc, "rescheduled", TOKEN)
		rows = self.queued(doc)
		inv = self.by_to(rows, "demo.invitee@example.com")
		self.assertTrue(inv.subject.startswith("Moved: Intro call is now "))
		self.assertEqual(vobject.readOne(inv.ics).method.value, "REQUEST")
		self.assertEqual(vobject.readOne(inv.ics).vevent.sequence.value, "1")
		self.assertIn("Was", inv.html)
		frappe.db.set_value("Scheduler Booking", doc.name, {"status": "Cancelled", "sequence": 2, "cancel_reason": "Demo reason"})
		doc.reload()
		self.send(doc, "cancelled")
		inv2 = [r for r in self.queued(doc) if "demo.invitee@example.com" in r.to and r.subject.startswith("Cancelled")][0]
		cal = vobject.readOne(inv2.ics, validate=True)
		self.assertEqual(cal.method.value, "CANCEL")
		self.assertEqual(cal.vevent.status.value, "CANCELLED")
		self.assertEqual(cal.vevent.sequence.value, "2")
		self.assertNotIn("/book/r", inv2.html)
		self.assertIn("Demo reason", inv2.html)

	def test_reminder_sent_for_confirmed_future_booking_without_ics(self):
		self.default_account()
		doc = self.booking(invitee_email="demo.invitee@example.com", start=utcnow() + timedelta(hours=3), end=utcnow() + timedelta(hours=3, minutes=30))
		self.send(doc, "reminder", recipient="Both", suffix=":r1")
		rows = self.queued(doc)
		self.assertEqual(len(rows), 2)
		for r in rows:
			self.assertTrue(r.subject.startswith("Reminder: Intro call"))
			self.assertFalse(r.ics)
		self.assertIn("in about 3 hours", self.by_to(rows, "demo.invitee@example.com").subject)

	def test_no_reminder_for_cancelled_or_past_booking(self):
		self.default_account()
		cancelled = self.booking(invitee_email="demo.invitee@example.com", status="Cancelled")
		past = self.booking(invitee_email="demo.invitee@example.com", start=utcnow() - timedelta(minutes=5), end=utcnow() + timedelta(minutes=25))
		for doc in (cancelled, past):
			names = self.send(doc, "reminder", recipient="Both", suffix=":r1")
			for n in names:
				self.assertEqual(frappe.db.get_value("Scheduler Job", n, "status"), "Skipped")
			self.assertEqual(self.queued(doc), [])


class TestBackground(MailCase):
	def test_a_worker_without_a_language_writes_the_mail_in_the_site_language(self):
		self.default_account()
		doc = self.booking(invitee_email="demo.invitee@example.com")
		self.addCleanup(setattr, frappe.local, "lang", frappe.local.lang)
		frappe.local.lang = None
		self.send(doc, "created", TOKEN)
		self.assertIsNone(frappe.local.lang)  # print_language puts the worker's own back
		html = self.by_to(self.queued(doc), "demo.invitee@example.com").html
		self.assertIn(f'<html lang="{mail.site_language()}"', html)

	def test_mail_queued_from_a_real_background_job_reaches_the_email_queue(self):
		self.enqueue_patch.stop()
		self.addCleanup(self.enqueue_patch.start)  # restored so the cleanup stays symmetric
		self.default_account()
		doc = self.booking(invitee_email="demo.invitee@example.com")
		names = [n for n in outbox.plan(doc.name, "created", TOKEN) if frappe.db.get_value("Scheduler Job", n, "kind") == "mail"]
		frappe.db.commit()  # nosemgrep  (the after-commit hook enqueues on the real queue; a worker picks it up)
		deadline = time.time() + 60
		while time.time() < deadline:
			frappe.db.rollback()
			if all(frappe.db.get_value("Scheduler Job", n, "status") in ("Sending", "Sent", "Failed", "Skipped") for n in names):
				break
			time.sleep(1)
		# R-05: the job waits as Sending until the Email Queue row is sent (no SMTP server here)
		statuses = {frappe.db.get_value("Scheduler Job", n, "status") for n in names}
		self.assertTrue(statuses and statuses <= {"Sending", "Sent"}, statuses)
		self.assertEqual(len(self.queued(doc)), 2)


class TestSendAtOnce(MailCase):
	"""Booking mail leaves as soon as its job commits, not at Frappe's next queue flush, and the job reads Sent."""

	def setUp(self):
		super().setUp()
		patcher = mock.patch.object(mail, "SEND_AT_ONCE", True)
		patcher.start()
		self.addCleanup(patcher.stop)

	def test_nothing_waits_for_the_queue_flush(self):
		self.default_account()
		doc = self.booking(invitee_email="demo.invitee@example.com")
		with mock.patch("frappe.email.queue.flush", side_effect=AssertionError("the queue flush is not needed")):
			names = self.send(doc, "created", TOKEN)
		self.assertTrue(names)
		self.assertEqual({q["status"] for q in frappe.get_all("Email Queue", filters={"reference_name": doc.name}, fields=["status"])}, {"Sent"})

	def test_the_queue_row_and_the_job_are_sent_when_the_job_ends(self):
		from benchpress_scheduler.notify import delivery

		self.default_account()
		doc = self.booking(invitee_email="demo.invitee@example.com")
		with mock.patch.object(delivery, "sync_mail_jobs", side_effect=AssertionError("the minute sweep is not needed")):
			names = self.send(doc, "created", TOKEN)
		self.assertTrue(names)
		for n in names:
			row = frappe.db.get_value("Scheduler Job", n, ["status", "reason", "response_excerpt"], as_dict=True)
			self.assertEqual((row.status, row.reason), ("Sent", "The email server took this email."), n)
			queue = row.response_excerpt.removeprefix(delivery.QUEUE_PREFIX)
			self.assertEqual(frappe.db.get_value("Email Queue", queue, "status"), "Sent")
			self.assertEqual(frappe.db.count("__Auth", {"doctype": "Scheduler Job", "name": n}), 0)  # token dropped

	def test_a_rolled_back_job_sends_nothing(self):
		self.default_account()
		doc = self.booking(invitee_email="demo.invitee@example.com")
		before = frappe.db.count("Email Queue", {"reference_name": doc.name})
		names = outbox.plan(doc.name, "created", TOKEN)
		frappe.db.commit()  # nosemgrep
		job = next(n for n in names if frappe.db.get_value("Scheduler Job", n, "kind") == "mail")
		frappe.db.rollback()
		from benchpress_scheduler.notify import delivery

		# fails after frappe.sendmail queued the row and its send: the rollback must drop both
		with mock.patch.object(delivery, "queue_ref", side_effect=RuntimeError("boom after sendmail")):
			runner.run_job(job)
		self.assertEqual(frappe.db.get_value("Scheduler Job", job, "status"), "Failed")
		self.assertEqual(frappe.db.count("Email Queue", {"reference_name": doc.name}), before)


class TestRecipientLimit(MailCase):
	"""SEC-04: a guest can make the site mail any address, so one address gets at most RECIPIENT_MAILS_PER_DAY
	guest-triggered booking mails in 24 hours. Host mails and mails a host or the system sends are not limited."""

	def test_the_eleventh_guest_triggered_mail_to_one_address_is_skipped(self):
		self.default_account()
		address = "t19.target@example.com"
		below = self.booking(invitee_email=address)
		with mock.patch.object(mail, "recipient_mails_today", return_value=mail.RECIPIENT_MAILS_PER_DAY - 1):
			self.send(below, "created", TOKEN)
		self.assertEqual({r for x in self.queued(below) for r in x.to}, {H1, address})
		doc = self.booking(invitee_email=address)
		with mock.patch.object(mail, "recipient_mails_today", return_value=mail.RECIPIENT_MAILS_PER_DAY):
			jobs = self.send(doc, "created", TOKEN)
		self.assertEqual({r for x in self.queued(doc) for r in x.to}, {H1})  # the host still hears about it
		reasons = [frappe.db.get_value("Scheduler Job", n, "reason") for n in jobs]
		self.assertIn("Recipient limit reached: 10 booking emails to this address in 24 hours.", reasons)
		# cancelled mail (sent when a host or the guest cancels) is not limited
		with mock.patch.object(mail, "recipient_mails_today", return_value=99):
			self.send(doc, "cancelled")
		self.assertIn(address, {r for x in self.queued(doc) for r in x.to})

	def test_the_count_reads_booking_mails_to_that_address_from_the_last_day(self):
		self.default_account()
		address = "t19.count@example.com"
		doc = self.booking(invitee_email=address)
		self.assertEqual(mail.recipient_mails_today(address), 0)
		self.send(doc, "created", TOKEN)
		self.assertEqual(mail.recipient_mails_today(address), 1)
		self.assertEqual(mail.recipient_mails_today(address.upper()), 1)
		self.assertEqual(mail.recipient_mails_today("t19.other@example.com"), 0)


@unittest.skipUnless(MAIL_REDACTION, "Frappe 16.28+ redacts on send; TestStoredCopyBefore1628 covers older")
class TestStoredCopy(MailCase):
	"""SEC-05: the copy of a booking mail kept in Email Queue holds no working manage token once it is sent, or once
	it failed for good more than three days ago."""

	MANAGE_LINK = re.compile(r"/book/r#([A-Za-z0-9_-]+)")

	def tokens_in(self, row_name):
		"""sha256 of every manage token found in the decoded text parts of the stored mail."""
		import hashlib

		raw = frappe.db.get_value("Email Queue", row_name, "message")
		found = []
		for part in email.message_from_string(raw).walk():
			if part.get_content_maintype() == "text" and not part.is_multipart():
				body = part.get_payload(decode=True).decode("utf-8")
				found += [hashlib.sha256(token.encode()).hexdigest() for token in self.MANAGE_LINK.findall(body)]
		return found

	def invitee_row(self, doc, address):
		for r in self.queued(doc):
			if address in r.to:
				return r.q.name
		raise AssertionError("no invitee mail")

	def test_sent_booking_mail_keeps_no_token_that_matches_the_stored_hash(self):
		import secrets

		from benchpress_scheduler.engine import tokens

		self.default_account()
		token = secrets.token_urlsafe(32)
		address = "t19.stored@example.com"
		doc = self.booking(invitee_email=address)
		frappe.db.set_value("Scheduler Booking", doc.name, "manage_token_hash", tokens.hash_token(token))
		frappe.db.commit()  # nosemgrep
		self.send(doc, "created", token)
		row = self.invitee_row(doc, address)
		host_row = next(r.q for r in self.queued(doc) if H1 in r.to)
		stored = frappe.db.get_value("Scheduler Booking", doc.name, "manage_token_hash")
		# not sent yet: the queued copy holds the live token, the mail still has to go out with a working link
		self.assertIn(stored, self.tokens_in(row))
		self.assertEqual(frappe.db.get_value("Email Queue", row, "redact_message_after_send"), 1)
		self.assertEqual(host_row.redact_message_after_send, 0)  # a host's copy carries no token and stays readable
		frappe.get_doc("Email Queue", row).send()  # under tests Frappe marks it Sent without a mail server
		after = frappe.db.get_value("Email Queue", row, ["status", "message"], as_dict=True)
		self.assertEqual(after.status, "Sent")
		self.assertEqual(self.tokens_in(row), [])
		self.assertNotIn(token, after.message)
		self.assertIn("REDACTED", after.message)

	def test_a_failed_mail_keeps_its_link_for_three_days_then_goes(self):
		import secrets

		from benchpress_scheduler.engine import tasks
		from benchpress_scheduler.notify import redact

		self.default_account()
		token = secrets.token_urlsafe(32)
		address = "t19.failed@example.com"
		doc = self.booking(invitee_email=address)
		jobs = self.send(doc, "created", token)
		row = self.invitee_row(doc, address)
		frappe.db.set_value("Email Queue", row, "status", "Error")
		frappe.db.commit()  # nosemgrep
		tasks.every_five_minutes()
		self.assertTrue(self.tokens_in(row))  # a System Manager can still retry it
		later = frappe.utils.add_to_date(frappe.utils.now_datetime(), days=4)
		redact.redact_booking_mail(now=later)
		# deleted, not redacted: a retried redacted row would send the invitee an empty mail
		self.assertFalse(frappe.db.exists("Email Queue", row))
		# the app's own Retry still writes a fresh mail with the link: the mail job keeps its hand-off token
		self.assertTrue(frappe.db.count("__Auth", {"doctype": "Scheduler Job", "name": ("in", jobs), "fieldname": "handoff"}))


@unittest.skipIf(MAIL_REDACTION, "Before Frappe 16.28 the app sweeps the stored copy itself")
class TestStoredCopyBefore1628(MailCase):
	"""SEC-05: the copy of a sent booking mail kept in Email Queue holds no working manage token."""

	def setUp(self):
		super().setUp()
		from benchpress_scheduler.notify import redact

		frappe.cache.delete_value(redact.WATERMARK_KEY)
		self.addCleanup(frappe.cache.delete_value, redact.WATERMARK_KEY)

	def tokens_in(self, row_name):
		"""sha256 of every manage token found in the decoded text parts of the stored mail."""
		import hashlib

		from benchpress_scheduler.notify import redact

		raw = frappe.db.get_value("Email Queue", row_name, "message")
		found = []
		for part in email.message_from_string(raw).walk():
			if part.get_content_maintype() == "text" and not part.is_multipart():
				body = part.get_payload(decode=True).decode("utf-8")
				found += [hashlib.sha256(m.split("#", 1)[1].encode()).hexdigest() for m in redact.MANAGE_LINK_RE.findall(body)]
		return found

	def invitee_row(self, doc, address):
		for r in self.queued(doc):
			if address in r.to:
				return r.q.name
		raise AssertionError("no invitee mail")

	def test_sent_booking_mail_keeps_no_token_that_matches_the_stored_hash(self):
		import secrets

		from benchpress_scheduler.engine import tasks, tokens
		from benchpress_scheduler.notify import redact

		self.default_account()
		token = secrets.token_urlsafe(32)
		address = "t19.stored@example.com"
		doc = self.booking(invitee_email=address)
		frappe.db.set_value("Scheduler Booking", doc.name, "manage_token_hash", tokens.hash_token(token))
		frappe.db.commit()  # nosemgrep
		self.send(doc, "created", token)
		row = self.invitee_row(doc, address)
		stored = frappe.db.get_value("Scheduler Booking", doc.name, "manage_token_hash")
		# before: the queued copy holds the live token (the hash test of the audit)
		self.assertIn(stored, self.tokens_in(row))
		# not sent yet: left alone, the mail still has to go out with a working link
		self.assertEqual(redact.redact_sent_booking_mail(), 0)
		self.assertIn(stored, self.tokens_in(row))
		before = frappe.db.get_value("Email Queue", row, "message")
		frappe.db.set_value("Email Queue", row, "status", "Sent")
		frappe.db.commit()  # nosemgrep
		out = tasks.every_five_minutes()
		self.assertGreaterEqual(out["redacted"], 1)
		self.assertEqual(self.tokens_in(row), [])
		after = frappe.db.get_value("Email Queue", row, "message")
		self.assertNotIn(token, after)
		self.assertFalse(redact.has_manage_link(after))
		# the rest of the mail is unchanged: subject, the link without its token, the invite
		old, new = email.message_from_string(before), email.message_from_string(after)
		self.assertEqual(decoded(old, "Subject"), decoded(new, "Subject"))
		self.assertIn("/book/r\"", self.part(new, "text/html"))
		self.assertEqual(self.part(old, "text/calendar"), self.part(new, "text/calendar"))
		self.assertEqual(self.part(old, "text/plain").replace("/book/r#" + token, "/book/r"), self.part(new, "text/plain"))
		# a second run finds nothing more to do
		self.assertEqual(redact.redact_sent_booking_mail(), 0)

	def test_a_failed_mail_keeps_its_link_for_three_days_then_loses_it(self):
		import secrets

		from benchpress_scheduler.notify import redact

		self.default_account()
		token = secrets.token_urlsafe(32)
		address = "t19.failed@example.com"
		doc = self.booking(invitee_email=address)
		self.send(doc, "created", token)
		row = self.invitee_row(doc, address)
		frappe.db.set_value("Email Queue", row, "status", "Error")
		frappe.db.commit()  # nosemgrep
		redact.redact_sent_booking_mail()
		self.assertTrue(self.tokens_in(row))  # a System Manager can still retry it
		later = frappe.utils.add_to_date(frappe.utils.now_datetime(), days=4)
		redact.redact_sent_booking_mail(now=later)
		self.assertEqual(self.tokens_in(row), [])


class TestStoredCopyQuotedPrintable(IntegrationTestCase):
	def test_a_token_split_by_a_soft_line_break_is_found(self):
		from email.mime.text import MIMEText

		from benchpress_scheduler.notify import redact

		token = "A" * 43
		html = '<a href="https://a-rather-long-host-name.example.com/book/r#' + token + '">Reschedule</a> ' * 3
		raw = MIMEText(html, "html", redact.utf8_charset()).as_string()
		self.assertNotIn("/book/r#" + token, raw)  # split by quoted-printable soft breaks
		self.assertTrue(redact.has_manage_link(raw))
		clean = redact.redact_message(raw)
		self.assertFalse(redact.has_manage_link(clean))
		self.assertNotIn(token[:20], clean.replace("=\n", "").replace("=\r\n", ""))
		self.assertEqual(redact.redact_message(clean), clean)


class TestJinjaLiteral(IntegrationTestCase):
	"""Before Frappe 16.50 booking mail goes with raw_html, which Frappe (until 16.66) renders as a Jinja template once
	more: compat.jinja_literal must make any finished mail, guest text in it included, render back unchanged."""

	HOSTILE = (
		"{{ 7*7 }}",
		"{{7*7}}{%- if 1 %}x{% endif %}{# c #}",
		"{% raw %}{{ 1 }}{% endraw %}",
		"{{ frappe.db.get_value('User', 'Administrator', 'email') }}",
		"a.__class__ {{''.__class__}}",
		"<style>p{color:red}</style><p>{</p>{{",
		"}} %} #} {",
	)

	def test_frappe_render_template_gives_the_text_back(self):
		from benchpress_scheduler.compat import jinja_literal

		for text in self.HOSTILE:
			self.assertEqual(frappe.render_template(jinja_literal(text), {}), text, text)

	def test_a_guest_name_with_template_syntax_reaches_the_queue_as_text(self):
		from benchpress_scheduler.compat import formatted_whole_html

		html = "<!DOCTYPE html><html><body><p>Booked by {{ 7*7 }} {% if 1 %}yes{% endif %}</p></body></html>"
		out = formatted_whole_html("s", html, mail.WRAPPER, add_css=False)
		self.assertIn("{{ 7*7 }}", out)
		self.assertNotIn("49", out)
		self.assertIn("{% if 1 %}yes{% endif %}", out)


class TestMailLanguage(MailCase):
	"""Findings 2.1: booking mail is written in the site language, not in the language of the user who queued the
	background job (which a job picks up on its first translation)."""

	GERMAN_DAYS = ("Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag")

	def as_job_of(self, user, language):
		frappe.db.set_value("User", user, "language", language)
		frappe.cache.hdel("lang", user)
		frappe.local.job = frappe._dict(user=user)
		lang = frappe.local.lang

		def restore():
			# Frappe checks hasattr(frappe.local, "job") to skip HTTP method checks; a leftover None leaks into later tests
			del frappe.local.job
			frappe.local.lang = lang
			frappe.db.set_value("User", user, "language", None)
			frappe.cache.hdel("lang", user)
			frappe.db.commit()  # nosemgrep

		self.addCleanup(restore)

	def invitee_html(self, address):
		doc = self.booking(invitee_email=address)
		self.send(doc, "created", TOKEN)
		return self.by_to(self.queued(doc), address).html

	def test_a_job_queued_by_a_german_user_still_mails_in_the_site_language(self):
		self.default_account()
		self.as_job_of(H1, "de")
		address = "t19.lang-en@example.com"
		doc = self.booking(invitee_email=address)
		subject_for, seen = mail.subject_for, []

		def probe(*args, **kwargs):
			seen.append(frappe.local.lang)  # after build_context, whose reminder text runs the job's first _()
			return subject_for(*args, **kwargs)

		with mock.patch.object(mail, "site_language", return_value="en"), mock.patch.object(mail, "subject_for", side_effect=probe):
			self.send(doc, "reminder", recipient="Invitee", suffix=":lang")
		self.assertEqual(seen, ["en"])
		html = self.by_to(self.queued(doc), address).html
		self.assertIn('<html lang="en"', html)
		self.assertFalse([day for day in self.GERMAN_DAYS if day in html])

	def test_day_names_follow_the_site_language(self):
		self.default_account()
		with mock.patch.object(mail, "site_language", return_value="de"):
			html = self.invitee_html("t19.lang-de@example.com")
		self.assertIn('<html lang="de"', html)
		self.assertTrue([day for day in self.GERMAN_DAYS if day in html])
