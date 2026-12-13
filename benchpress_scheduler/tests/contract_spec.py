"""The plan §3 API table as data. One source for test_api_contract.py and the generated docs/46 file.

Each row: (module, method, verbs, who, signature, sample_args)
  who: "guest" (plan §3.2), "HA" (Scheduler Host or Admin), "A" (Scheduler Admin), "SM" (System Manager only:
  Benchpress staff, SEC-01).
  signature: the argument list exactly as it must read in `inspect.signature`, without parentheses.
Sample values are invented and obviously fake."""

TOKEN = ("FAKE-TOKEN_0123456789abcdefghijklmnopqrstuvwxyz")[:43]  # 43 URL-safe characters, fake
assert len(TOKEN) == 43
IDEM = "idem-0123456789abcdef"
START = "2026-12-08T05:30:00Z"
REF = "h/demo-host-one/intro-call"
UID = "bk_DEMO0001"

SPEC = [
	# --- api/public.py (plan §3.2)
	("public", "get_public_page", ("GET",), "guest", "event_ref: str, preview: int = 0", {"event_ref": REF}),
	("public", "get_slots", ("GET", "POST"), "guest", "event_ref: str, month: str, reschedule_token: str = '', preview: int = 0", {"event_ref": REF, "month": "2026-12"}),
	(
		"public", "create_booking", ("POST",), "guest",
		"event_ref: str, start: str, name: str, email: str, tz: str, answers: dict, consent: bool, idempotency_key: str, website: str = '', form_stamp: str = '', captcha: str = ''",
		{"event_ref": REF, "start": START, "name": "Asha Demo", "email": "asha.demo@example.com", "tz": "Asia/Kolkata", "answers": {"company_name": "Demo Co"}, "consent": True, "idempotency_key": IDEM},
	),
	("public", "get_booking", ("POST",), "guest", "token: str", {"token": TOKEN}),
	("public", "reschedule_booking", ("POST",), "guest", "token: str, start: str, idempotency_key: str", {"token": TOKEN, "start": START, "idempotency_key": IDEM}),
	("public", "cancel_booking", ("POST",), "guest", "token: str, reason: str = ''", {"token": TOKEN, "reason": "Demo: plans changed"}),
	# --- api/host.py (plan §3.3)
	("host", "get_dashboard", ("GET",), "HA", "", {}),
	("host", "list_event_types", ("GET",), "HA", "scope: str = 'mine'", {}),
	("host", "get_event_type", ("GET",), "HA", "name: str", {"name": "ET-DEMO-0001"}),
	("host", "get_event_defaults", ("GET",), "HA", "", {}),
	(
		"host", "list_bookings", ("GET",), "HA",
		"tab: str, event_type: str = '', host: str = '', date_from: str = '', date_to: str = '', search: str = '', page: int = 1, page_size: int = 20",
		{"tab": "upcoming"},
	),
	("host", "get_booking", ("GET",), "HA", "uid: str", {"uid": UID}),
	("host", "cancel_booking", ("POST",), "HA", "uid: str, reason: str = ''", {"uid": UID, "reason": "Demo: host unavailable"}),
	("host", "reschedule_booking", ("POST",), "HA", "uid: str, start: str", {"uid": UID, "start": START}),
	("host", "accept_booking", ("POST",), "HA", "uid: str", {"uid": UID}),
	("host", "decline_booking", ("POST",), "HA", "uid: str, reason: str = ''", {"uid": UID, "reason": "Demo: not a fit"}),
	("host", "get_reschedule_slots", ("GET",), "HA", "uid: str, month: str", {"uid": UID, "month": "2026-12"}),
	("host", "list_teams", ("GET",), "HA", "", {}),
	("host", "get_team_counts", ("GET",), "HA", "name: str, days: int = 30", {"name": "TEAM-DEMO-0001"}),
	# T-06 (UI redesign, plan 40 §3.1): admin-first setup state
	("host", "get_setup_state", ("GET",), "HA", "", {}),
	# --- api/admin.py (plan §3.4)
	("admin", "list_hosts", ("GET",), "A", "", {}),
	("admin", "make_me_host", ("POST",), "A", "", {}),
	("admin", "get_health", ("GET",), "A", "", {}),
	# T-06 (UI redesign, plan 40 §3.2): invite states, computed for real from T-19 (tests/test_invite_states.py); a resend
	# is Frappe's resend_invitation, limited by invites.resend_invitation
	("admin", "list_invite_states", ("GET",), "A", "", {}),
	# A-03 (assignment rules plan §5, docs/assignment-rules/41-api.md): admin only
	("admin", "list_assignment_rules", ("GET",), "A", "", {}),
	("admin", "get_assignment_rule_options", ("GET",), "A", "", {}),
	# --- api/integrations.py (plan §3.5)
	("integrations", "get_cards", ("GET",), "HA", "", {}),
	("integrations", "get_location_options", ("GET",), "HA", "", {}),
	("integrations", "save_google_client", ("POST",), "SM", "client_id: str, client_secret: str", {"client_id": "FAKE-CLIENT-ID", "client_secret": "FAKE-CLIENT-SECRET"}),
	("integrations", "save_zoho_client", ("POST",), "SM", "dc: str, client_id: str, client_secret: str", {"dc": "in", "client_id": "FAKE-CLIENT-ID", "client_secret": "FAKE-CLIENT-SECRET"}),
	("integrations", "save_crm_settings", ("POST",), "A", "settings: dict", {"settings": {"push_leads": True}}),
	("integrations", "begin_oauth", ("POST",), "HA", "provider: str, scope: str", {"provider": "google", "scope": "host"}),
	("integrations", "test_connection", ("POST",), "HA", "provider: str, scope: str", {"provider": "google", "scope": "host"}),
	("integrations", "disconnect", ("POST",), "HA", "provider: str, scope: str", {"provider": "google", "scope": "host"}),
	("integrations", "set_calendar_selection", ("POST",), "HA", "provider: str, calendars: list", {"provider": "google", "calendars": ["primary"]}),
	("integrations", "get_mail_state", ("GET",), "HA", "", {}),
	("integrations", "begin_gmail_connect", ("POST",), "HA", "", {}),
	("integrations", "finish_gmail_connect", ("POST",), "HA", "", {}),
	("integrations", "disconnect_mail", ("POST",), "HA", "", {}),
	("integrations", "list_jobs", ("GET",), "A", "booking_uid: str = '', provider: str = '', status: str = '', page: int = 1", {}),
	("integrations", "retry_job", ("POST",), "A", "name: str", {"name": "JOB-DEMO-0001"}),
	("integrations", "list_webhooks", ("GET",), "A", "", {}),
	("integrations", "save_webhook", ("POST",), "A", "webhook: dict", {"webhook": {"url": "http://127.0.0.1:9099/hook", "events": ["booking.created"]}}),
	("integrations", "rotate_webhook_secret", ("POST",), "A", "name: str", {"name": "WH-DEMO-0001"}),
	("integrations", "delete_webhook", ("POST",), "A", "name: str", {"name": "WH-DEMO-0001"}),
	("integrations", "send_test_webhook", ("POST",), "A", "name: str", {"name": "WH-DEMO-0001"}),
	# --- api/oauth.py (plan §3.5): GET, signed-in only
	("oauth", "zoho_callback", ("GET",), "HA", "code: str = '', state: str = '', location: str = '', error: str = ''", {}),
]

# Plan §3.2: per-method limits (ip_limit, event_ref_limit or None for the token methods).
GUEST_LIMITS = {
	"get_public_page": (300, 12000),
	"get_slots": (100, 6000),
	"create_booking": (20, 100),
	"get_booking": (60, None),
	"reschedule_booking": (20, None),
	"cancel_booking": (20, None),
}
