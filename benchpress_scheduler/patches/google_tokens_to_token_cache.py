"""Google Calendar tokens move from Scheduler Connection into the Token Cache of the calendar Connected App (1.1).

A connection whose tokens cannot move (no Google client, no refresh token) is marked ``Needs reauth`` so the host is
told to connect again. The token values on every Google row are removed afterwards.

The token fields have since left Scheduler Connection. Frappe keeps a removed field's column, so a site that still
needs this patch has `expires_at_utc`; it is read through the query builder, which does not check the DocType."""

import frappe
from frappe.utils import create_batch
from frappe.utils.password import decrypt

from benchpress_scheduler.engine.validation import utcnow
from benchpress_scheduler.integrations import google, state

CONNECTION = "Scheduler Connection"
TOKEN_FIELDS = ("access_token", "refresh_token")
BATCH_SIZE = 500


def execute():
	if not frappe.db.has_column(CONNECTION, "expires_at_utc"):
		return  # the site never had the token fields, so no Google tokens were ever stored on the row
	connection = frappe.qb.DocType(CONNECTION)
	rows = (
		frappe.qb.from_(connection)
		.select(connection.name, connection.provider, connection.user, connection.status, connection.expires_at_utc)
		.where(connection.provider == "Google")
		.run(as_dict=True)
	)
	if not rows:
		return
	names = [row.name for row in rows]
	tokens = get_stored_tokens(names)
	movable = state.google_client_configured()
	if movable:
		google.save_connected_app(google.CALENDAR_APP_NAME, google.get_client())
	existing = set(frappe.get_all("Token Cache", filters={"connected_app": google.CALENDAR_APP_NAME}, pluck="name"))
	moved = set().union(*(state.names_with_refresh_token(batch) for batch in create_batch(rows, BATCH_SIZE)))
	stranded = []
	for row in rows:
		row_tokens = tokens.get(row.name, {})
		if row.name in moved and not row_tokens:
			continue  # moved by an earlier run
		if movable and row.user and row_tokens.get("refresh_token"):
			save_token_cache(row, row_tokens, existing)
		elif row.status != "Needs reauth":
			stranded.append(row.name)
	for batch in create_batch(stranded, BATCH_SIZE):
		frappe.db.set_value(
			CONNECTION, {"name": ("in", batch)},
			{"status": "Needs reauth", "status_reason": "Connect your Google Calendar again."}, update_modified=False,
		)
	for batch in create_batch(names, BATCH_SIZE):
		frappe.db.delete("__Auth", {"doctype": CONNECTION, "name": ("in", batch), "fieldname": ("in", TOKEN_FIELDS)})
	frappe.qb.update(connection).set(connection.expires_at_utc, None).where(connection.provider == "Google").run()


def get_stored_tokens(names: list[str]) -> dict[str, dict]:
	"""``{row name: {access_token, refresh_token}}``, decrypted, read in batches."""
	auth = frappe.qb.DocType("__Auth")
	tokens: dict[str, dict] = {}
	for batch in create_batch(names, BATCH_SIZE):
		stored = (
			frappe.qb.from_(auth)
			.select(auth.name, auth.fieldname, auth.password)
			.where(auth.doctype == CONNECTION)
			.where(auth.fieldname.isin(TOKEN_FIELDS))
			.where(auth.name.isin(batch))
			.run(as_dict=True)
		)
		for row in stored:
			try:
				tokens.setdefault(row.name, {})[row.fieldname] = decrypt(row.password)
			except Exception:
				tokens.setdefault(row.name, {})  # a value the site key cannot open: without it the host connects again
	return tokens


def save_token_cache(row, tokens: dict, existing: set[str]) -> None:
	name = state.token_cache_name(google.CALENDAR_APP_NAME, row.user)
	token_cache = frappe.get_doc("Token Cache", name) if name in existing else frappe.new_doc("Token Cache")
	seconds_left = int((row.expires_at_utc - utcnow()).total_seconds()) if row.expires_at_utc and tokens.get("access_token") else 0
	token_cache.update(
		{
			"user": row.user,
			"connected_app": google.CALENDAR_APP_NAME,
			"access_token": tokens.get("access_token") or "",
			"refresh_token": tokens["refresh_token"],
			"expires_in": max(0, seconds_left),
			"token_type": "Bearer",
		}
	)
	token_cache.set("scopes", [{"scope": scope} for scope in google.SCOPES])
	token_cache.flags.ignore_links = True  # a row whose user was removed still moves; the user check is not the patch's job
	token_cache.save(ignore_permissions=True)
