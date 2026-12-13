# Threat model: Benchpress Scheduler
<!-- threat-model-format: 1 -->
<!-- DRAFT by an agent from the code (2026-12-13), not yet read by an owner. "(assumed)": not stated in the repo. -->

## System
A Frappe v16 app (`benchpress_scheduler`, AGPL-3.0) installed on a Frappe site: self-hosted scheduling with booking
links, team round robin, reminders, booking emails with calendar invites, and reschedule/cancel links. Hosts use the
Vue app at `/scheduler`; customers book without an account at `/book` (guest API in `api/public.py`); sign-in pages
(`/login`, `/update-password`, `/welcome`) replace Frappe's. One workspace per Frappe site (singleton Scheduler
Settings and Branding). Benchpress staff operate the site as System Manager; the client's admin is Scheduler Admin.
Not part of the running product: `benchpress_scheduler/tests/**`, `examples/**`, `_mail_render/**`, `_api_keys_*.json`, `.hallmark/**`,
`frontend/scripts/**`, `docs/**`. `demo/**` ships but refuses to run unless site config `scheduler_allow_demo` is set.

Deployment facts:
- `/book`, the guest API and `/login` are reachable from the internet (assumed).
- A proxy terminates https and overwrites `X-Forwarded-For` (rate limits key on it) (assumed; `docs/OPERATIONS.md` requires it).
- Site config `host_name` is set, so mailed links never come from a request `Host` header (assumed; `docs/OPERATIONS.md` item 1).
- A System Manager sets up the outgoing Email Account; SPF/DKIM for its domain are set outside the app (assumed).
- Turnstile is off unless both keys are set in Scheduler Settings (code: `engine/antispam.py`).
- Frappe self sign-up may be on; a signed-up account with no Scheduler role lands on `/welcome` (assumed).
- Other sites on the same bench are separate tenants handled by Frappe (assumed).

## Principals
- P1 Booker / anonymous visitor: anyone on the internet. Controls: `event_ref`, `month`, `start`, `name`, `email`,
  `tz`, `answers`, `consent`, `idempotency_key`, `website`, `form_stamp`, `captcha`, `preview`, request headers and
  IP. Trusted for: nothing; may book an offered free slot and receive mail at the address they typed.
- P2 Manage-link holder: whoever has a `/book/r#<token>` link (the invitee, or anyone it was forwarded or leaked to).
  Controls: `token`, `start`, `reason`, `idempotency_key`. Trusted for: viewing, rescheduling and cancelling that one
  booking until the token expires or rotates.
- P3 Signed-in user without a Scheduler role: a self sign-up, a portal user of another app. Controls: every
  whitelisted method's arguments, their own User record via `frappe.client`. Trusted for: their own User fields only.
- P4 Invitation, reset or sign-in-link holder: whoever has a Frappe User Invitation key (`/invite/<key>`), password
  reset key or email sign-in link. Controls: the key, the new password. Trusted for: the account the link was sent for.
- P5 External services: Google (Calendar, Meet, Gmail), Cloudflare Turnstile, Jitsi,
  webhook receivers. Controls: OAuth callback `code`/`state`/`location`/`error` (through the user's browser), API
  answers (busy times, meeting links, profile address, HTTP status and body). Trusted for: the data of the account
  that was connected.
- P6 Scheduler Host: an invited host. Controls: own host profile (display name, bio, photo, slug), own schedules,
  own event types (title, description, questions, location, custom meeting link), actions on bookings they are on,
  own calendar and Gmail connections. Trusted for: their own rows and the bookings they are on.
- P7 Team manager: a host with `is_manager` on a team. Controls: P6 plus the team's event types. Trusted for: the
  team's event types and every booking of them.
- P8 Scheduler Admin: the client's admin. Controls: Scheduler Settings, Branding (name, logo, colours, footer text),
  people and invitations (hosts only), assignment rules, webhooks, workspace integrations, report filters. Trusted
  for: all workspace scheduling data. Not trusted for: Desk, System Settings, Email Account, Google client
  secrets, demo reset, inviting admins.
- P9 System Manager / Administrator: Benchpress staff, the site operator. Trusted for: everything, incl. Desk.

## Assets
- A1 Outgoing mail integrity: sender, recipients, headers, body and links of every mail; the outgoing account's reputation.
- A2 Link secrets: manage tokens, invitation, reset and sign-in keys, OAuth `state`, form stamp key, webhook secrets.
- A3 Invitee personal data: names, emails, answers, booking times, cancel reasons.
- A4 Host data: login emails, calendar busy times, schedules, OAuth refresh tokens (Password fields under
  `encryption_key`), the ability to send mail as the host through Gmail.
- A5 Accounts and roles: host and admin accounts, Desk access, System Manager.
- A6 Booking integrity: only offered slots are booked, no double-booking, fair round robin.


## Wanted
- W1 Header or content injection into any mail the app sends or styles (confirmation, request received,
  rescheduled, cancelled, reminder, calendar reconnect, invitation, welcome, reset, sign-in link): a booker, link
  holder or host adds a header, recipient, link, HTML or script, or a line in the `.ics`. Where: S3, S1, S4, S5.
  Why: owner priority, email must be tamper-proof.
- W2 Forged, guessed, replayed or reused link tokens (cancel, reschedule, accept/decline, invitation, password
  reset, sign-in link, OAuth state), including a token that still works after the state it grants has ended
  (cancelled, rescheduled, declined, expired, invitation cancelled, account disabled). Where: S2, S1, S6, S7.
  Why: owner priority.
- W3 Spoofed sender or attacker-chosen recipients: mail sent as another user, host or brand, or to addresses an
  attacker picks, used as a relay or for spam through the public booking endpoints or invitations. Where: S3, S1,
  S5, S7. Why: owner priority.
- W4 Unauthenticated access to host or workspace data through `/book` and the guest API: host emails, busy
  details, secret or inactive event types, other invitees' bookings. Where: S1, S2. Why: P1 is anonymous. (assumed)
- W5 Cross-host or cross-team data access: a host reads or changes bookings, event types, schedules, reports or
  integrations outside their reach. Where: S4, S7. Why: A3, A4. (assumed)
- W6 Privilege escalation of a host, signed-up user or Scheduler Admin to Scheduler Admin, System Manager or Desk.
  Where: S5, S6, S4. Why: A5. (assumed)
- W7 Account takeover in the custom sign-in flow: open redirect, reset or sign-in link sent with a poisoned host,
  own-User edits that bypass the old password, lock-out of every sign-in method. Where: S6. Why: A5. (assumed)
- W8 SSRF or OAuth code injection through integrations and webhooks. Where: S7. Why: A4, internal network. (assumed)

## Not wanted

## Validation
- V1 A finding names the request (method, verb, arguments), the principal sending it, and the path to the sink. (assumed)
- V2 A mail finding shows the rendered result: the header line or the HTML/text part as `notify/mail.py` `render` /
  `render_text` / `subject_for` would produce it, or the `.ics` from `notify/ics.py`. (assumed)
- V3 A token finding states the token's state (current, previous within grace, expired, booking cancelled) and the
  check in `engine/tokens.py` or `engine/booking.py` that accepts it. (assumed)
- V4 Server tests: `bench --site <site> run-tests --app benchpress_scheduler` (from `.github/workflows/ci.yml`; the
  site needs `allow_tests`). Frontend: `yarn test` and `yarn type-check` in `frontend/`. Guest-surface, permission,
  mail and token tests: `tests/test_qa_guest_surface.py`, `test_qa_permissions.py`, `test_mail_layout.py`,
  `test_int_mail.py`, `test_eng_tokens.py`, `test_sec_pass_a.py`.

## Surfaces
### S1 Public booking API and pages
- paths: `benchpress_scheduler/api/public.py`, `benchpress_scheduler/engine/**`, `benchpress_scheduler/www/book.py`, `benchpress_scheduler/www/book.html`
- reached by: P1, P2
- input: event ref, month, start, name, email, tz, answers, consent, idempotency key, honeypot, stamp, captcha, preview
- invariants:
  - I1 Only the six functions of `api/public.py` and `api/oauth.py` `connected_app_callback` are `allow_guest`.
    Enforced: `benchpress_scheduler/api/public.py` (decorators); checked by `benchpress_scheduler/tests/test_qa_guest_surface.py`.
  - I2 Every guest method runs inside `_guard` (32 KB body cap, generic 500 with no locals) and has a per-IP rate
    limit; methods taking `event_ref` also have an IP-independent limit on it. Enforced: `benchpress_scheduler/api/public.py` `_guard`, `check_body_size`, `before_request`.
  - I3 `create_booking` validates every field before the engine runs: name 1-100 chars without control characters,
    email by `_EMAIL` and `validate_email_address` (max 254), answer keys only from the event's questions, answers
    max 8 KB. Enforced: `benchpress_scheduler/api/public.py` `_validate_create`.
  - I4 Spam checks come before anything is stored: form stamp age, Turnstile when configured (fails closed),
    5 attempts per email per hour, a per-email-per-owner daily cap, a tighter per-IP limit without a stamp.
    Enforced: `benchpress_scheduler/api/public.py` `_spam_checks`; `benchpress_scheduler/engine/antispam.py` `stamp_age`, `verify_captcha`, `bookings_with_owner_today`.
  - I5 Guest answers carry only the public host card (display name, a `/files/` photo path, bio), free slots and the
    caller's own booking; an inactive, disabled-user, secret-listing or unknown ref gives one NOT_FOUND body; the
    browser `.ics` has no addresses. Enforced: `benchpress_scheduler/api/public.py` `_resolve_event`, `_owner_of`, `_signed_in`; `benchpress_scheduler/engine/validation.py` `site_photo`; `benchpress_scheduler/engine/booking.py` `public_view`; `benchpress_scheduler/notify/ics.py` `for_browser`.
  - I6 `preview=1` opens an inactive event type only for its signed-in owner, its team's manager or an admin.
    Enforced: `benchpress_scheduler/api/public.py` `_can_preview`.
  - I7 A second seat request from an email that already holds a seat stores nothing and sends no mail, and the answer
    is built from the event's defaults (status from the approval rule, the session's shared link only when a new seat
    would be confirmed, one seat fewer), never from the holder's own booking. A full session answers SLOT_TAKEN to a
    seat holder as to anybody else. NOT fully held: the `manage_token` of that answer opens nothing, so one
    `get_booking` call tells a seat holder's address from a new one (see residual risks R1). Enforced: `benchpress_scheduler/api/public.py` `_existing_seat`, `_seat_answer`.
- sinks: booking insert, mail jobs to the typed email, calendar/meeting/webhook jobs.

### S2 Manage links and token lifecycle
- paths: `benchpress_scheduler/engine/tokens.py`, `benchpress_scheduler/engine/booking.py`, `benchpress_scheduler/engine/ratelimit.py`, `benchpress_scheduler/notify/redact.py`, `benchpress_scheduler/jobs/runner.py`, `frontend/src/pages/guest/**`
- reached by: P2, P1
- input: raw manage token, new start, reason, reschedule idempotency key
- invariants:
  - I8 A manage token is 32 random bytes; only its SHA-256 is stored; lookup is by hash and confirmed with
    `hmac.compare_digest`; a value that is not 43 URL-safe characters never reaches the database.
    Enforced: `benchpress_scheduler/engine/tokens.py` `new_token`, `hash_token`, `find_current`; `benchpress_scheduler/engine/ratelimit.py` `looks_like_token`.
  - I9 A token expires 7 days after the meeting ends. Enforced: `benchpress_scheduler/engine/tokens.py` `expiry_for`, `find_current`.
  - I10 A reschedule rotates the token; the old one works for 10 minutes only as a replay with the same reschedule key
    and moves nothing. Enforced: `benchpress_scheduler/engine/booking.py` `_reschedule`, `reschedule_by_token`; `benchpress_scheduler/engine/tokens.py` `find_previous`.
  - I11 Cancel and reschedule by token compare the hash again under the row lock and refuse a booking that is no
    longer active or already over. Enforced: `benchpress_scheduler/engine/booking.py` `cancel`, `_reschedule` (`expected_hash`).
  - I12 A token is never sent in a query string (token methods are POST; `get_slots` refuses a token on GET); rate
    counters key on a hash prefix, and an unknown token counts double. Enforced: `benchpress_scheduler/api/public.py` `get_slots`, `_token_gate`, `_unknown_token`; `benchpress_scheduler/engine/ratelimit.py` `hit_token`, `hit_unknown_token`.
  - I13 The raw token exists only in the mail job's encrypted hand-off field and the mail body; the hand-off is removed
    when the job finishes (a Failed mail keeps it for Retry); Email Queue has the statuses Not Sent, Sending, Sent,
    Partially Sent and Error on Frappe 16.62 and no Expired or Cancelled one, so the sweep that redacts Sent and Error
    rows leaves Not Sent and Partially Sent rows alone, which still go out with a working link (guard test
    `tests/test_audit1_mail_statuses.py` fails when a Frappe upgrade adds a status); a mail carrying it is queued with
    `redact_message_after_send`, and a sweep redacts or deletes what Frappe left. Enforced: `benchpress_scheduler/jobs/runner.py` `handoff_token`, `_finish`, `_drop_handoff`; `benchpress_scheduler/notify/mail.py` `send_booking_mail`; `benchpress_scheduler/notify/redact.py` `redact_booking_mail`.
  - I14 The link puts the token in the fragment (`/book/r#<token>`); that page is no-store, no-referrer, noindex and
    never framed. Enforced: `benchpress_scheduler/notify/mail.py` `build_context`; `benchpress_scheduler/security/headers.py` `classify`, `apply`.
- sinks: booking status/time changes, mail and calendar jobs, invitee data in `get_booking`.

### S3 Mail rendering and sending
- paths: `benchpress_scheduler/notify/**`, `benchpress_scheduler/templates/**`, `benchpress_scheduler/jobs/outbox.py`
- reached by: P1, P2, P6, P7, P8 (through the text they store), P5 (meeting links)
- input: invitee name, email, answers, reason; host name, location text; event title; Branding; join URLs
- invariants:
  - I15 Each booking mail has exactly one recipient, chosen by the server: the booking's invitee address
    (`ics.clean_address`) or the email of a host on the booking; no caller-supplied recipient, cc or bcc.
    Enforced: `benchpress_scheduler/notify/mail.py` `send_booking_mail`.
  - I16 From is always an enabled outgoing Email Account's address; the host's address is From only when an account
    has exactly that address, otherwise it is Reply-To; display names pass `display_name` (no quotes, brackets,
    separators, `@`, control characters) and `formataddr`. Mail to hosts uses the brand name at the account address.
    Enforced: `benchpress_scheduler/notify/mail.py` `sender_for`, `_system_sender`, `display_name`.
  - I17 Subject and every one-line value pass `clean_text` (CR, LF and control characters become spaces, length
    capped). Enforced: `benchpress_scheduler/notify/mail.py` `clean_text`, `subject_for`, `build_context`.
  - I18 Frappe's Jinja does not autoescape: every template variable is written with `|e` and no template uses `|safe`.
    Enforced: `benchpress_scheduler/templates/emails/bp_scheduler/layout.html` (rule), `macros.html`; `|safe` checked by `benchpress_scheduler/tests/test_mail_layout.py`.
  - I19 Stored invitee text is plain text (markup and control characters removed) before any mail reads it.
    Enforced: `benchpress_scheduler/benchpress_scheduler/doctype/scheduler_booking/scheduler_booking.py` `SchedulerBooking.validate`; `benchpress_scheduler/engine/validation.py` `plain`.
  - I20 A host's custom meeting link must be `https://` without credentials; `.ics` URLs pass `safe_url`; control
    characters are stripped from every `.ics` value. Enforced: `benchpress_scheduler/engine/validation.py` `check_location`, `check_https_url`; `benchpress_scheduler/notify/ics.py` `safe_url`, `plain_text`, `parameter_text`.
  - I21 Guest-triggered mail (confirmation, request received, rescheduled) is capped at 10 per recipient address per
    24 hours; a stale job never sends mail that contradicts the booking status. Enforced: `benchpress_scheduler/notify/mail.py` `recipient_mails_today`, `GUEST_TRIGGERED_KINDS`, `SEND_WHEN`.
- sinks: `frappe.sendmail` (headers, HTML/text parts, `.ics`), Email Queue, Frappe account mail (`notify/account_mail.py`).

### S4 Host app API and doctype permissions
- paths: `benchpress_scheduler/api/host.py`, `benchpress_scheduler/api/booking_reads.py`, `benchpress_scheduler/api/reports.py`, `benchpress_scheduler/api/report_cache.py`, `benchpress_scheduler/permissions.py`, `benchpress_scheduler/benchpress_scheduler/doctype/**`
- reached by: P6, P7, P8, P3 (refused)
- input: booking uids, new start, reasons, report filters, doctype writes through `frappe.client` and REST
- invariants:
  - I22 Every whitelisted method calls `require_role` before reading input; Guest never passes.
    Enforced: `benchpress_scheduler/api/_common.py` `require_role`.
  - I23 A booking is opened by uid only through `_load_booking`, which requires read permission: a booking the host
    is on, or one of an event type of a team they manage. Enforced: `benchpress_scheduler/api/host.py` `_load_booking`; `benchpress_scheduler/permissions.py` `booking_permission`, `booking_query`.
  - I24 Lists, dashboards, reports and CSV export filter by the same reach. Enforced: `benchpress_scheduler/permissions.py` `booking_reach`; `benchpress_scheduler/api/booking_reads.py`; `benchpress_scheduler/api/reports.py` `get_report`, `export_csv`.
  - I25 A host writes only their own Host and Schedule rows, own event types and those of teams they manage; for an
    existing row the saved values are read again, so a row cannot be moved into or out of scope. Bookings are
    read-only to hosts through doctype APIs. Enforced: `benchpress_scheduler/permissions.py` `host_permission`, `schedule_permission`, `team_permission`, `event_type_permission`, `booking_permission`.
- sinks: booking cancel/reschedule/accept/decline (mail to the invitee), report SQL, event type content shown on `/book`.

### S5 Admin, settings, invitations and setup
- paths: `benchpress_scheduler/api/admin.py`, `benchpress_scheduler/api/_setup.py`, `benchpress_scheduler/api/_common.py`, `benchpress_scheduler/invites.py`, `benchpress_scheduler/branding.py`, `benchpress_scheduler/landing/**`, `benchpress_scheduler/demo/**`, `benchpress_scheduler/setup/**`, `benchpress_scheduler/patches/**`, `benchpress_scheduler/fixtures/**`, `benchpress_scheduler/hooks.py`, `benchpress_scheduler/unique_fields.py`
- reached by: P8, P9, P6 and P3 (refused)
- input: invitation emails and roles, host name and time zone, settings and Branding fields, assignment rules
- invariants:
  - I26 Admin methods call `require_role(ADMIN_ROLE)` (System Manager also passes). Enforced: `benchpress_scheduler/api/admin.py`; `benchpress_scheduler/api/_common.py` `require_role`.
  - I27 A Scheduler Admin may invite only Scheduler Host; only a System Manager may invite a Scheduler Admin.
    Invites, resends and cancels are rate limited per admin and per address. Enforced: `benchpress_scheduler/hooks.py` `user_invitation`; `benchpress_scheduler/invites.py` `invite_by_email`, `invite_within_limits`, `resend_within_limits`, `count_sent_again`.
  - I28 Accepting an invitation leaves the user a Website User unless a role opens Desk. Enforced: `benchpress_scheduler/invites.py` `after_accept`.
  - I29 Demo reset needs System Manager and site config `scheduler_allow_demo`. Enforced: `benchpress_scheduler/demo/load.py` `reset`, `_guard`.
- sinks: User and role creation, invitation mail to typed addresses, Branding text in every mail and page.

### S6 Sign-in, Desk gate and response headers
- paths: `benchpress_scheduler/desk_gate.py`, `benchpress_scheduler/sign_in_guard.py`, `benchpress_scheduler/auth_pages.py`, `benchpress_scheduler/user_account.py`, `benchpress_scheduler/security/**`, `benchpress_scheduler/www/login.*`, `benchpress_scheduler/www/update_password.py`, `benchpress_scheduler/www/update-password.html`, `benchpress_scheduler/www/welcome.*`, `benchpress_scheduler/www/scheduler.*`, `frontend/src/pages/auth/**`, `frontend/src/router.auth.ts`
- reached by: P1, P3, P4, P6, P7, P8
- input: request path, `redirect-to`, credentials, reset and sign-in keys, own User fields, sign-in settings saves
- invariants:
  - I30 Only Administrator and System Manager reach Desk; any other signed-in user gets a 302 to `/scheduler`; the
    first path segment is matched whole after decoding and normalising. Enforced: `benchpress_scheduler/desk_gate.py` `before_request`, `DeskGatePage`, `refuse_desk_boot`.
  - I31 Redirect targets after sign-in are same-site paths only. Enforced: `benchpress_scheduler/auth_pages.py` `same_site_path`.
  - I32 A user saving their own User, whatever roles they hold except System Manager, may change only first name, last name, a site-held photo and time zone; a
    password change goes through Frappe's `update_password`. Enforced: `benchpress_scheduler/user_account.py` `check_own_account`, `check_only_account_fields_changed`, `check_user_image`.
  - I33 No save or delete may leave the site without a way to sign in. Enforced: `benchpress_scheduler/sign_in_guard.py` `check_system_settings`, `check_provider_save`, `check_provider_delete`, `check_ldap_settings`.
  - I34 `/scheduler` serves the app only to Scheduler roles and System Manager. Enforced: `benchpress_scheduler/www/scheduler.py` `get_context`; `benchpress_scheduler/auth_pages.py` `has_scheduler_access`.
  - I35 The sign-in pages keep Frappe's own endpoints and page logic; the boot object holds no secret or other
    person's data. Enforced: `benchpress_scheduler/www/login.py` `get_context`; `benchpress_scheduler/auth_pages.py` `apply`.
  - I36 `/login`, `/scheduler` and the host and admin APIs are never framed; app pages get a nonce script policy.
    Enforced: `benchpress_scheduler/security/headers.py` `apply`, `classify`, `script_policy`.
- sinks: session creation, password set, role-based routing.

### S7 Integrations, OAuth and webhooks
- paths: `benchpress_scheduler/api/integrations.py`, `benchpress_scheduler/api/oauth.py`, `benchpress_scheduler/integrations/**`
- reached by: P5, P6, P8, P9
- input: OAuth callback parameters, provider API answers, webhook URLs, calendar selections
- invariants:
  - I37 (retired: Zoho is not on this branch.)
  - I38 The Google callback requires a present state equal to the user's Token Cache state and at most 10 minutes
    old. Enforced: `benchpress_scheduler/api/oauth.py` `connected_app_callback`.
  - I39 Workspace connections need Scheduler Admin; host connections need a host row; provider client secrets need
    System Manager. Enforced: `benchpress_scheduler/api/integrations.py` `_check_provider_scope`, `_check_host_profile`.
  - I40 Webhook URLs are https, resolved and pinned to global addresses at save and every send; redirects are not
    followed. Enforced: `benchpress_scheduler/integrations/ssrf.py` `check_url`, `safe_request`; `benchpress_scheduler/benchpress_scheduler/doctype/scheduler_webhook/scheduler_webhook.py` `SchedulerWebhook`.
  - I41 Webhook payloads carry no token or manage URL and are signed with HMAC-SHA256 over timestamp and body.
    Enforced: `benchpress_scheduler/integrations/webhooks.py` `build_payload`; `benchpress_scheduler/integrations/signing.py` `sign`.
  - I42 A Gmail sending account takes its address from Gmail's profile for the token, never from the caller; it is
    never the default outgoing account and is refused if another account has the address. Enforced: `benchpress_scheduler/integrations/gmail.py` `finish`.
  - I46 A Gmail sending account lives only while its user is an enabled Scheduler user: disabling the user, removing
    every Scheduler role or deleting the host removes the Email Account and Token Cache, and a send ignores such an
    account that is still there. Enforced: `benchpress_scheduler/integrations/gmail.py` `remove_gmail_of_removed_user`, `remove_gmail_of_deleted_host`, `is_for_removed_host`; `benchpress_scheduler/notify/mail.py` `sender_for`.
  - I47 (retired: Zoho is not on this branch.)
- sinks: provider HTTP calls, stored refresh tokens, Email Account creation, outbound webhook POSTs.

### S8 Background jobs
- paths: `benchpress_scheduler/jobs/**`, `benchpress_scheduler/engine/tasks.py`
- reached by: P1, P2, P6 (indirectly, through queued work), P5 (provider answers)
- input: Scheduler Job rows planned by the engine, provider responses; scheduled by `hooks.py` `scheduler_events`
- invariants:
  - I43 The runner catches every job exception and logs only through `log_error_redacted`. Enforced: `benchpress_scheduler/jobs/runner.py` `_run`; `benchpress_scheduler/integrations/base.py` `log_error_redacted`.
- sinks: mail, calendar, meeting and webhook handlers.

### S9 Frontend rendering of user content
- paths: `frontend/src/**`, `frontend/index.html`
- reached by: P1, P6, P7, P8 (their stored text is shown to others)
- input: host names, bios, photos, event titles, descriptions, questions, invitee names, answers, Branding
- invariants:
  - I44 User text is rendered as text (Vue interpolation, no `v-html`); server error HTML is parsed inertly with
    `DOMParser`. Enforced: `frontend/src/lib/errors.ts`, `frontend/src/lib/toast.ts`, `frontend/src/components/guest/HostHeader.vue`.
  - I45 Photo and logo addresses are site paths only: a host photo is refused on save unless it is a file of this site
    (`/files/`, `/private/files/`, `/assets/benchpress_scheduler/`), guests are given only public site files, and the
    host and rule screens skip a stored outside link (a patch clears the stored ones). One predicate, which URL-decodes
    before it refuses `..`, serves host photos and Branding images. Enforced: `benchpress_scheduler/engine/validation.py` `is_site_file`, `site_photo`; `benchpress_scheduler/benchpress_scheduler/doctype/scheduler_host/scheduler_host.py` `check_photo`; `benchpress_scheduler/benchpress_scheduler/doctype/scheduler_branding/scheduler_branding.py` `is_site_image`; `benchpress_scheduler/api/host.py` `_host_photos`; `benchpress_scheduler/user_account.py` `check_user_image`.
- sinks: DOM of `/book` (also framed on client sites via `/book/e`) and `/scheduler`.

## Residual risks (accepted, owner decision 2026-12-13)
All come from one design fact: the booking email is typed and never verified. Email verification before a booking is
stored is out of scope; until then **production must run Turnstile** (Scheduler Settings, both keys), because without
it nobody has to pass a check before the counters below are used.
- R1 Dead-token oracle of the seat answer (F-9a5ad8a8ea, X-7fa694a01f, I7): the answer to a repeat seat request holds a
  `manage_token` that opens nothing, so `get_booking` with it tells a seat holder's address from a new one. The
  holder's status and join link no longer leak.
- R2 Per-email allowance (F-9a5ad8a8ea): a stranger can use up the five attempts per hour of somebody's address.
- R3 `EMAIL_CAP` (X-7fa694a01f): the "most bookings allowed" answer shows that an address holds bookings of an event
  type with a cap; one bit, rate limited to 5 per email per hour, and a probe under the cap makes a real booking and
  mails the address.
- R4 (retired: Zoho CRM is not on this branch.)

## Global invariants
- G1 No raw manage token, OAuth code, state or password is written to logs, cache key names or webhook payloads.
  Enforced: `benchpress_scheduler/api/public.py` `_guard`; `benchpress_scheduler/engine/ratelimit.py` `hash_prefix`; `benchpress_scheduler/integrations/base.py` `log_error_redacted`.
- G2 Every non-guest whitelisted method checks the role first. Enforced: `benchpress_scheduler/api/_common.py` `require_role`; `benchpress_scheduler/invites.py` (`UserInvitation.validate_role`); `benchpress_scheduler/demo/load.py` `reset` (`frappe.only_for`).
