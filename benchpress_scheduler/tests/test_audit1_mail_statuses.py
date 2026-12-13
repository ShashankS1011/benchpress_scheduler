"""Security audit run-1, WP10 (F-0413d835f4): the booking-mail sweep (notify/redact.py) knows every Email Queue status.

Run: bench --site scheduler.localhost run-tests --app benchpress_scheduler --module benchpress_scheduler.tests.test_audit1_mail_statuses
"""

import frappe
from frappe.tests import IntegrationTestCase

KNOWN_STATUSES = {"Not Sent", "Sending", "Sent", "Partially Sent", "Error"}


class TestEmailQueueStatuses(IntegrationTestCase):
	def test_email_queue_has_only_the_statuses_the_sweep_knows(self):
		"""Sent and Error rows are swept; Not Sent and Partially Sent still go out with a working link. A Frappe upgrade
		that adds a status (Expired, Cancelled) must be looked at before this list is changed."""
		options = frappe.get_meta("Email Queue").get_field("status").options
		self.assertEqual({option for option in options.split("\n") if option}, KNOWN_STATUSES)
