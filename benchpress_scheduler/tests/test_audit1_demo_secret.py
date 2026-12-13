"""Audit run 1, F-ec5ea0b382: the demo loader writes the webhook secret to a fixed path in /tmp. A planted symlink
must not be followed, and an existing file must not keep its owner or mode."""

import os
import stat
import tempfile
import unittest
from unittest import mock

import frappe

from benchpress_scheduler.demo import data as D
from benchpress_scheduler.demo.load import save_webhook_secret


class TestDemoSecretFile(unittest.TestCase):
	def setUp(self):
		self.directory = tempfile.TemporaryDirectory()
		self.addCleanup(self.directory.cleanup)
		self.path = os.path.join(self.directory.name, "secret")
		patcher = mock.patch.object(D, "WEBHOOK_SECRET_FILE", self.path)
		patcher.start()
		self.addCleanup(patcher.stop)

	def test_the_secret_file_replaces_a_symlink_and_leaves_its_target_alone(self):
		target = os.path.join(self.directory.name, "victim")
		with open(target, "w") as file:
			file.write("keep me")
		os.symlink(target, self.path)
		save_webhook_secret("new-secret")
		self.assertFalse(os.path.islink(self.path))
		with open(self.path) as file:
			self.assertEqual(file.read(), "new-secret")
		with open(target) as file:
			self.assertEqual(file.read(), "keep me")

	def test_the_secret_file_is_new_and_owner_only(self):
		with open(self.path, "w") as file:
			file.write("old")
		os.chmod(self.path, 0o666)
		save_webhook_secret("fresh")
		status = os.stat(self.path)
		self.assertEqual(stat.S_IMODE(status.st_mode), 0o600)
		self.assertEqual(status.st_uid, os.getuid())
		with open(self.path) as file:
			self.assertEqual(file.read(), "fresh")

	def test_the_load_stops_when_the_old_file_cannot_be_removed(self):
		with open(self.path, "w") as file:
			file.write("old")
		with mock.patch("os.remove", side_effect=PermissionError):
			with self.assertRaises(frappe.ValidationError):
				save_webhook_secret("fresh")
