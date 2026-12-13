"""Security audit run-1, WP1: the guest booking surface.

Run: bench --site scheduler.localhost run-tests --app benchpress_scheduler --module benchpress_scheduler.tests.test_audit1_guest

Fixtures are the ones of test_api_public (users t12.t14*, committed, removed in tearDownClass).
"""

from datetime import timedelta

import frappe

from benchpress_scheduler.api import public
from benchpress_scheduler.engine import booking as engine
from benchpress_scheduler.engine.validation import is_site_file, site_photo, utcnow
from benchpress_scheduler.tests import test_api_public as base
from benchpress_scheduler.tests.test_eng_slots import make_event

BOOKING = "Scheduler Booking"
SHARED_LINK = "https://meet.example.com/shared-room"


class TestSeatAnswer(base.GuestCase):
	def group(self, **kw):
		frappe.set_user("Administrator")
		event = make_event(host=self.host.name, kind="Group", seats=5, **kw)
		frappe.db.commit()  # nosemgrep
		frappe.set_user("Guest")
		return event

	def test_seat_answer_of_an_approval_event_is_pending_without_a_join_link(self):
		event = self.group(requires_confirmation=1)
		start, email = base.weekday_start(8), base.uniq_email()
		first = self.create(ref=event.route_key, start=start, email=email)
		self.assertEqual(first["booking"]["status"], "Pending")
		# the host confirms the first seat; the session now has a link
		name = frappe.db.get_value(BOOKING, {"event_type": event.name, "invitee_email": email}, "name")
		frappe.db.set_value(BOOKING, name, {"status": "Confirmed", "join_url": SHARED_LINK})
		again = self.create(ref=event.route_key, start=start, email=email)
		fresh = self.create(ref=event.route_key, start=start)
		for answer in (again, fresh):
			self.assertEqual(answer["booking"]["status"], "Pending")
			self.assertEqual(answer["booking"]["join_url"], "")
			self.assertEqual(answer["ics"], "")
		self.assertEqual(base.keys_of(again), base.keys_of(fresh))
		self.assertNotIn(SHARED_LINK, str(again))

	def test_seat_answer_keeps_the_session_link_only_when_a_new_seat_would_get_it(self):
		event = self.group()
		start, email = base.weekday_start(8), base.uniq_email()
		self.create(ref=event.route_key, start=start, email=email)
		name = frappe.db.get_value(BOOKING, {"event_type": event.name, "invitee_email": email}, "name")
		frappe.db.set_value(BOOKING, name, "join_url", SHARED_LINK)
		again = self.create(ref=event.route_key, start=start, email=email)
		self.assertEqual((again["booking"]["status"], again["booking"]["join_url"]), ("Confirmed", SHARED_LINK))
		self.assertIn(SHARED_LINK, again["ics"])

	def test_seat_answer_counts_one_seat_fewer(self):
		event = self.group(show_seats_left=1)
		start, email = base.weekday_start(8), base.uniq_email()
		first = self.create(ref=event.route_key, start=start, email=email)
		self.assertEqual(first["booking"]["seats_left"], 4)
		again = self.create(ref=event.route_key, start=start, email=email)
		fresh = self.create(ref=event.route_key, start=start)
		self.assertEqual(again["booking"]["seats_left"], 3)
		self.assertEqual(fresh["booking"]["seats_left"], 3)

	def test_a_full_session_answers_slot_taken_for_a_seat_holder_too(self):
		frappe.set_user("Administrator")
		event = make_event(host=self.host.name, kind="Group", seats=2)
		frappe.db.commit()  # nosemgrep
		frappe.set_user("Guest")
		start, email = base.weekday_start(8), base.uniq_email()
		self.create(ref=event.route_key, start=start, email=email)
		self.create(ref=event.route_key, start=start)
		self.fails("SLOT_TAKEN", public.create_booking, **self.args(event, start, email))
		self.fails("SLOT_TAKEN", public.create_booking, **self.args(event, start, base.uniq_email()))

	def args(self, event, start, email):
		return dict(
			event_ref=event.route_key, start=start, name="Demo Invitee", email=email, tz="UTC", answers={}, consent=True,
			idempotency_key=base.idem(),
		)


class TestSlotsToken(base.GuestCase):
	def booked(self):
		start = base.weekday_start(5)
		made = self.create(start=start)
		self.as_request("POST")
		return made["manage_token"], start, frappe.db.get_value(BOOKING, {"event_type": self.ev.name, "start_utc": start.replace("T", " ")[:-1]}, "name")

	def test_get_slots_refuses_the_token_of_a_cancelled_booking(self):
		token, start, name = self.booked()
		month = start[:7]
		self.assertIn(start, [s["start"] for s in public.get_slots(event_ref=self.ref, month=month, reschedule_token=token)["slots"]])
		frappe.db.set_value(BOOKING, name, "status", "Cancelled")
		self.fails("NOT_FOUND", public.get_slots, event_ref=self.ref, month=month, reschedule_token=token)

	def test_get_slots_refuses_the_token_of_an_ended_booking(self):
		token, start, name = self.booked()
		frappe.db.set_value(BOOKING, name, "end_utc", utcnow() - timedelta(minutes=1))
		self.fails("NOT_FOUND", public.get_slots, event_ref=self.ref, month=start[:7], reschedule_token=token)

	def test_get_slots_still_serves_an_active_booking_of_a_switched_off_event_type(self):
		token, start, _name = self.booked()
		frappe.db.set_value("Scheduler Event Type", self.ev.name, "is_active", 0)
		try:
			out = public.get_slots(event_ref=self.ref, month=start[:7], reschedule_token=token)
			self.assertIn(start, [s["start"] for s in out["slots"]])
		finally:
			frappe.db.set_value("Scheduler Event Type", self.ev.name, "is_active", 1)


class TestHostPhoto(base.GuestCase):
	def photo(self, value):
		host = frappe.get_doc("Scheduler Host", self.host.name)
		host.photo = value
		host.save(ignore_permissions=True)

	def test_host_photo_must_be_a_site_file(self):
		frappe.set_user("Administrator")
		for value in ("https://tracker.example.net/p.png", "/assets/frappe/x.png", "/api/method/logout"):
			with self.assertRaises(frappe.ValidationError, msg=value):
				self.photo(value)
		self.photo("/files/me.png")
		self.assertEqual(frappe.db.get_value("Scheduler Host", self.host.name, "photo"), "/files/me.png")
		self.photo("")

	def test_host_photo_refuses_an_encoded_parent_path(self):
		frappe.set_user("Administrator")
		for value in ("/files/../api/method/logout", "/files/%2e%2e/api/method/logout", "/files/%252e%252e/x"):
			with self.assertRaises(frappe.ValidationError, msg=value):
				self.photo(value)

	def test_a_stored_outside_photo_is_kept_while_the_host_saves_other_fields(self):
		frappe.set_user("Administrator")
		frappe.db.set_value("Scheduler Host", self.host.name, "photo", "https://tracker.example.net/p.png")
		host = frappe.get_doc("Scheduler Host", self.host.name)
		host.bio = "Changed."
		host.save(ignore_permissions=True)
		self.assertEqual(host.photo, "https://tracker.example.net/p.png")
		frappe.db.set_value("Scheduler Host", self.host.name, "photo", "")

	def test_public_view_drops_a_stored_outside_photo(self):
		frappe.set_user("Administrator")
		frappe.db.set_value("Scheduler Host", self.host.name, "photo", "https://tracker.example.net/p.png")
		frappe.set_user("Guest")
		made = self.create()
		self.assertEqual(made["booking"]["hosts"][0]["photo"], "")
		doc = frappe.get_doc(BOOKING, frappe.db.get_value(BOOKING, {"event_type": self.ev.name}, "name"))
		self.assertEqual(engine.public_view(doc)["hosts"][0]["photo"], "")
		frappe.set_user("Administrator")
		frappe.db.set_value("Scheduler Host", self.host.name, "photo", "")

	def test_site_file_predicate_decodes_before_it_refuses_parent_paths(self):
		prefixes = ("/files/",)
		self.assertTrue(is_site_file("/files/a%20b.png", prefixes))
		self.assertFalse(is_site_file("/files/%2e%2e/x.png", prefixes))
		self.assertFalse(is_site_file("/files/%252e%252e/x.png", prefixes))
		self.assertFalse(is_site_file("/files/a/../x.png", prefixes))
		self.assertFalse(is_site_file("/files/a\\..\\x.png", prefixes))
		self.assertTrue(is_site_file("/files/a..b.png", prefixes))
		self.assertEqual(site_photo("/files/a..b.png"), "/files/a..b.png")
		self.assertFalse(is_site_file("/other/x.png", prefixes))
		self.assertEqual(site_photo("/files/%2e%2e/x.png"), "")
		self.assertEqual(site_photo("/files/x.png"), "/files/x.png")


class TestOutsidePhotoPatch(base.GuestCase):
	def test_the_patch_clears_only_photos_outside_the_site(self):
		from benchpress_scheduler.patches import clear_outside_host_photos

		frappe.set_user("Administrator")
		other = base.make_host("t14b")
		frappe.db.set_value("Scheduler Host", self.host.name, "photo", "https://tracker.example.net/p.png")
		frappe.db.set_value("Scheduler Host", other.name, "photo", "/files/mine.png")
		clear_outside_host_photos.execute()
		self.assertEqual(frappe.db.get_value("Scheduler Host", self.host.name, "photo"), "")
		self.assertEqual(frappe.db.get_value("Scheduler Host", other.name, "photo"), "/files/mine.png")
