"""A host's Google connection broke, or works again (R-06).

When a provider stops accepting a host's connection (revoked, password changed, client keys changed), the host gets
ONE mail that says so and links to Integrations; ``reauth_notified_at_utc`` on the connection remembers it. When the
connection works again the mark is cleared and the host's calendar jobs that failed for this reason, of confirmed
bookings still to come, go back in the queue, so the meetings reach the calendar after all.

Slots are not closed while the connection is broken (the decision in docs/OPERATIONS.md): the host and the admins see
a warning on the dashboard instead.

``check_connections`` runs every 5 minutes and right after a provider call marks a connection broken.
"""

from __future__ import annotations

import frappe
from frappe.utils import get_url

from benchpress_scheduler.compat import whole_html
from benchpress_scheduler.engine.validation import utcnow
from benchpress_scheduler.integrations.base import ProviderError, log_error_redacted
from benchpress_scheduler.notify.tokens import mail_tokens

CONNECTION = "Scheduler Connection"
BROKEN = ("Needs reauth", "Error")
KIND = "calendar_reconnect"
CHECK_JOB_ID = "sched-connection-check"


def check_connections(now=None) -> dict:
	"""Mail hosts whose connection broke (once per break); after a reconnect, clear the mark and re-queue."""
	now = now or utcnow()
	out = {"mailed": 0, "requeued": 0}
	broken = frappe.get_all(
		CONNECTION,
		filters={"scope": "Host", "status": ("in", list(BROKEN)), "reauth_notified_at_utc": ("is", "not set")},
		pluck="name",
	)
	for name in broken:
		try:
			out["mailed"] += 1 if _mail_host(name, now) else 0
		except Exception as exc:
			frappe.db.rollback()
			log_error_redacted("Scheduler: reconnect mail failed", exc)
	working = frappe.get_all(
		CONNECTION, filters={"scope": "Host", "status": "Active", "reauth_notified_at_utc": ("is", "set")}, pluck="name"
	)
	for name in working:
		out["requeued"] += len(restored(name, now))
	return out


def queue_check() -> None:
	"""Run ``check_connections`` soon in a worker (after a provider marked a connection broken). Never raises."""
	try:
		frappe.enqueue(
			"benchpress_scheduler.notify.connection.check_connections", queue="short", job_id=CHECK_JOB_ID, deduplicate=True
		)
	except Exception:
		log_error_redacted("Scheduler: could not queue the connection check")


def _claim(name: str, now) -> bool:
	"""Mark the connection as mailed with a conditional UPDATE: two runs can never both mail the host."""
	frappe.db.commit()  # nosemgrep: a fresh snapshot before the write
	connection = frappe.qb.DocType(CONNECTION)
	(
		frappe.qb.update(connection)
		.set(connection.reauth_notified_at_utc, now)
		.where(connection.name == name)
		.where(connection.reauth_notified_at_utc.isnull())
		.where(connection.status.isin(BROKEN))
	).run()
	return bool(frappe.db._cursor.rowcount)


def _mail_host(name: str, now) -> bool:
	from benchpress_scheduler.notify import mail

	if not _claim(name, now):
		frappe.db.rollback()
		return False
	conn = frappe.db.get_value(CONNECTION, name, ["provider", "user"], as_dict=True)
	host = frappe.db.get_value("Scheduler Host", {"user": conn.user}, ["display_name", "is_active"], as_dict=True) if conn.user else None
	address = frappe.db.get_value("User", {"name": conn.user, "enabled": 1}, "email") if conn.user else None
	if not host or not host.is_active or not address:
		frappe.db.commit()  # nosemgrep: nobody to tell; keep the mark so this is not looked at again
		return False
	try:
		sender = mail._system_sender()
	except ProviderError:
		frappe.db.rollback()  # email is not set up: try again on a later run
		return False
	with mail.mail_language():
		send_reconnect_mail(name, conn.provider, host.display_name, address, sender)
	frappe.db.commit()  # nosemgrep: the mark and the queued mail land together
	return True


def send_reconnect_mail(connection_name: str, provider: str, host_name: str, address: str, sender: str) -> None:
	from benchpress_scheduler.notify import mail

	subject = f"Connect your {provider} account again"
	ctx = {
		"audience": "host",
		"kind": KIND,
		"lang": frappe.local.lang or "en",
		"tok": mail_tokens(),
		# a mail to the host alone: no "Powered by" line (ux spec §8.2 E-06)
		"brand": {**mail._brand(mail._settings()), "show_powered_by": False},
		"subject": subject,
		"host_name": mail.clean_text(host_name, 100),
		"provider": provider,
		"integrations_url": get_url("/scheduler/integrations"),
	}
	frappe.sendmail(
		recipients=[address],
		sender=sender,
		subject=subject,
		template=mail.template_name(KIND),
		args=ctx,
		reference_doctype=CONNECTION,
		reference_name=connection_name,
		add_unsubscribe_link=0,
		**whole_html(mail.WRAPPER, lambda: mail.render(KIND, ctx)),
		add_css=False,
		now=True,  # sent right after the caller's commit, not at Frappe's next queue flush
	)


def restored(name: str, now=None) -> list[str]:
	"""The connection works again: clear the mark and re-queue the host's calendar jobs that failed because of it.
	Returns the re-queued job names. Never raises."""
	from benchpress_scheduler.jobs import outbox

	now = now or utcnow()
	try:
		user = frappe.db.get_value(CONNECTION, name, "user")
		host = frappe.db.get_value("Scheduler Host", {"user": user}, "name") if user else None
		names = []
		if host:
			J, B = frappe.qb.DocType("Scheduler Job"), frappe.qb.DocType("Scheduler Booking")
			failed = (
				frappe.qb.from_(J)
				.join(B)
				.on(B.name == J.booking)
				.select(J.name)
				.where(J.kind == "calendar")
				.where(J.host == host)
				.where(J.status == "Failed")
				.where(J.reason.like("needs_reauth:%"))
				.where(B.status == "Confirmed")
				.where(B.start_utc > now)
				.limit(500)
				.run(pluck=True)
			)
			names = [n for n in failed if outbox.retry(n).get("queued")]
		frappe.db.set_value(CONNECTION, name, "reauth_notified_at_utc", None, update_modified=False)
		frappe.db.commit()  # nosemgrep: the jobs are enqueued after this commit
		return names
	except Exception as exc:
		frappe.db.rollback()
		log_error_redacted("Scheduler: re-queue after reconnect failed", exc)
		return []
