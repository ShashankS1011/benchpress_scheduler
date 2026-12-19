# Changelog

All notable changes to Benchpress Scheduler are listed here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Fixed

- **A site that already has "Sign in with Google" no longer asks for Google keys again (#45).** When Google Settings
  has no client but a Google Social Login Key has a client ID and secret, the workspace Google card says so, and a
  System Manager can use that client for Calendar, Meet and Gmail with one click (**Use these keys** in the key
  dialog). The server copies the client, so its secret never reaches the browser. The dialog lists what Google Cloud
  still needs: the redirect addresses registered on that client, and the Calendar and Gmail APIs turned on. A
  Scheduler Admin reads that the keys exist and that a System Manager can use them.
- **Screens name your site administrator, not "Benchpress staff" (#46).** On a site you host yourself nobody from
  Benchpress is involved, so the setup card, the Google keys request, the Email page, the dashboard email
  warning, the health panel, the System page and the sign-in warnings now say "System Manager (your site administrator)" or "your site administrator". The Settings
  group for System Managers is now called **Site administration**.
- **The "Powered by Benchpress Scheduler" credit now follows the switch everywhere (#26).** Turning off **Show
  Powered by on booking pages** in Scheduler Settings also removes the credit inside the app, not only on booking
  pages, and no empty padded line is left where it was.

## [0.3.2] - 2026-12-17

Every Frappe 16 runs the app, from 16.0.0 to the latest version-16, and its frontend builds on every Node 24, so it
installs and updates on a Frappe Cloud bench group that has not updated Frappe or Node. CI now builds every change
the way Frappe Cloud does. No new patches: migrate as usual, and run `bench build --app benchpress_scheduler` after a
pull by hand.

### Fixed

- **Installs on any Frappe 16.** The app declared Frappe 16.50 but used built-ins of later releases, so on an older
  bench, such as a Frappe Cloud bench group not yet updated, the install went ahead and then failed:
  `TypeError: rate_limit() got an unexpected keyword argument 'endpoint'` on every request. The new
  `benchpress_scheduler/compat.py` uses Frappe's own built-in where the release has it and gives an older 16 the
  same behaviour: rate limits by endpoint and by user (16.53, 16.54), invitations with the host's name and time
  zone (16.11) and their resend (16.28), adding and removing Scheduler Admins in Settings › System (16.61), the
  request host (16.53) and the mail language in a background job (16.50). On Postgres before 16.55 a long booking
  read has no statement timeout of its own; its deadline is still checked before each statement (MariaDB is
  unchanged). `pyproject.toml` and `hooks.py` say `>=16.0.0,<17.0.0`.
- **The manage link leaves the stored copy of a booking mail on every Frappe 16 (SEC-05).** Frappe 16.28+ drops the
  body once sent (`redact_message_after_send`), as before. On an older 16, `notify/redact.py` takes the token out
  every 5 minutes, as the app did before 0.3.0; the `booking_mail_redacted_by_frappe` patch does nothing there.
- **The frontend builds on Node 24.0 to 24.14.** `jsdom` 31 and `nopt` 10 (through `@vue/test-utils`) refuse a Node
  before 24.15, and Yarn stopped the build: Frappe Cloud said "incompatible Node version". `jsdom` is now 29 and
  `nopt` 9 (`resolutions`); the tests get `CSS.escape` from `src/test-setup.ts` where jsdom 29 has none.

### Added

- **CI builds the app the way Frappe Cloud does, before a deploy can.** A new job runs Frappe Cloud's own pre-build
  checks (ported from frappe/agent: Python, `engines.node`, `[tool.bench.frappe-dependencies]`, Python syntax) and the
  build bench runs (`yarn install --frozen-lockfile`, `yarn build`) on the lowest Node the app declares and on Frappe
  Cloud's Node for a new Version 16 bench group. CI had built only on the newest Node 24, so the `nopt` failure above
  passed CI and stopped the Frappe Cloud deploy. Run it locally with `.github/helper/frappe_cloud_preflight.py`
  ([Development › CI](docs/DEVELOPMENT.md#ci-and-what-frappe-cloud-checks)).
- **CI upgrades a site from the last release** to the change with `bench build` and `bench migrate`, as a Frappe Cloud
  update does, so a patch that fails on real data fails in CI (frappe/crm's migration test).
- **CI imports every module on Frappe 16.0.0 and on the newest 16**, and after the upgrade: a Frappe API an older 16
  lacks fails there, not on a site (frappe/insights' compatibility matrix).
- **CI runs every night on `develop`**, against the newest Frappe 16 and Frappe Cloud's current Node, and opens or
  updates an issue labelled `nightly-ci` when it fails.

### Security

These hold on every Frappe 16; on a recent one Frappe already did most of them.

- **No template syntax a guest types is evaluated in booking mail.** Before Frappe 16.50 there is no `wrapper`, and
  Frappe's `raw_html` (until 16.66) renders the finished mail as a Jinja template again. `compat.whole_html` sends the
  mail with every `{` written so that render gives it back unchanged; from 16.50 the pass-through wrapper is used, as
  before.
- **Frappe's error hooks never see a raw exception.** `log_error_redacted` logs while a stand-in carrying only the
  redacted title is handled: Frappe hands the handled exception to Sentry (telemetry), and Frappe 16.0 printed its
  traceback, manage link included, to `frappe.log` when that failed outside a request or job.
- **Only System Users send Frappe's email from Settings › Email.** `communication.email.make` let any signed-in user,
  hosts and Scheduler Admins included, mail from the site's account before Frappe 16.60.1; `compat.make` checks.
- **The bookings CSV escapes a cell that starts with `=`, `+`, `-` or `@`**, as Frappe's CSV writer does from 16.32.
- **The last way in cannot be deleted** on Frappe before 16.10.2 either, where `delete_doc` dropped the provider's
  secret before `on_trash` and the guard no longer counted it.

### Changed

- **`engines.node` is `>=24.0.0`** in `package.json` and `frontend/package.json` (Frappe 16's own floor). It said
  `>=20.19.0`, which let Frappe Cloud's pre-build check pass a Node the build then refuses (`jsdom` 29 refuses 22.0 to
  22.12), and no Frappe 16 bench runs a Node before 24.
- A failure after a good Google token answer (saving the new token) is a retry on every Frappe 16; an older Frappe
  let it through as an error.
- Before Frappe 16.50, Frappe's own account emails keep Frappe's standard frame around the Scheduler content:
  `templates/emails/auth_email.html` is used by Frappe from 16.50.
- CI runs the server tests on Frappe 16.0.0 with Node 24.0.0 and on the latest version-16.
- The compatibility table in the README gives what 0.2.x and 0.3.x really need: Frappe 16.53 and 16.61.

## [0.3.1] - 2026-12-15

The Administrator can sign in on the sign-in page again, a new host is asked to connect their Google Calendar, team
event types start with the whole team, and every section has a how-to video. No new patches: migrate as usual, and
run `bench build --app benchpress_scheduler` after a pull by hand.

### Fixed

- **The Administrator can sign in by name.** The sign-in page accepted only an email address, and Frappe finds the
  Administrator by name, so the Administrator could not sign in there. The page now lets the name `Administrator`
  through; every other account still signs in with its email.

### Changed

- **A new team event type starts with the whole team.** Choosing a team as the owner (or picking Round robin or Collective) fills the hosts with every active member of the team, in the team's order: rotating for Round robin, all included for Collective, Round robin as the method. The manager no longer adds again the people the admin put in the team; the Team tab is for exceptions (remove someone, make someone always included, reorder, or switch to Load balancing). Hosts already chosen for that team are kept; existing event types are not changed.
- **Round robin and Collective pick the team for you.** On a new event type owned by you, choosing Round robin or
  Collective makes your team the owner (the first one, when you have several), and the card says which ("Uses Team:
  Sales"). Existing event types keep their owner.

### Added

- **How-to videos and Watch how buttons.** Eleven narrated, captioned walkthroughs of the real app, one for every section (dashboard, event types step by step, round robin, share and embed, bookings, availability, create a team, teams, reports, settings and Install app, and how it all works), with live typing. Every section has a **Watch how** button (a small menu where a section has several videos); the Settings dialog has one under its sections. The video never autoplays, has its captions in the picture (an English captions file comes with it), and ships with the app under `/assets/benchpress_scheduler/videos/`. See [How-to videos](docs/VIDEOS.md).
- **Install app shows the app's icon** in the user menu, the icon the installed app gets, instead of a generic download icon.
- **Get ready: Connect your Google Calendar.** Once an admin has saved the Google client, a host's Get ready list shows
  this step between Set your weekly hours and Create an event type. It is done when the host's Google Calendar
  connection holds a refresh token.

## [0.3.0] - 2026-12-13

A new look for every screen and every booking email, the steps an admin does first said plainly in the app and in
the docs, Settings in one dialog, guided tours, and assignment rules for round robin. Booking links, email links and
the embed snippet stay as they were. Migrate the site after the update, as
in [Running in production](docs/OPERATIONS.md#upgrading). `bench update` builds the frontend; after a pull by hand,
run `bench build --app benchpress_scheduler`.

### Upgrade notes

- **Zoho is removed from this branch.** Zoho CRM, Zoho Calendar, Zoho Meeting, the Zoho keys and the Zoho Mail
  preset in Settings › Email are gone, because they were never verified against a live Zoho account. The work is kept
  on the `zoho-integration` branch. Google Calendar, Meet and Gmail are unchanged. Migrate runs the `remove_zoho`
  patch: it deletes Zoho connections and their stored tokens, deletes the Zoho and CRM rows of the activity
  log, moves event types that used "Zoho Meeting" to Jitsi, keeps the join link of past "Zoho Meeting" bookings as a
  custom link, and deletes the Scheduler Integration Settings DocType with its data. Any SMTP server can still be
  entered by hand. **Breaking for API callers:** `integrations.save_zoho_client`, `integrations.save_crm_settings` and
  `oauth.zoho_callback` are removed; `integrations.get_cards` no longer returns `crm_settings` and its cards no longer
  carry `dc`; the `integrations` step of `host.get_setup_state` reports `{google}` only.
- **Frappe 16.50 or later is required** (`pyproject.toml`, and `required_frappe_version` in `hooks.py`). Booking
  mail now relies on Frappe's own mail redaction (16.28) and on a background job keeping the site language (16.50).
- **Migrate runs new patches:** new booking indexes (one covering index replaces three), a host is listed once per
  booking, the activity-log retention moves into Frappe's Log Settings, and booking mail queued before the update is
  flagged so its manage link is removed after sending. The old activity-log purge job is gone: Log Settings clears
  finished jobs (never unfinished ones). Do not use `bench clear-log-table --doctype "Scheduler Job"`.
- **Breaking for API callers:** the `system.*` methods and `integrations.get_outgoing_email`,
  `save_outgoing_email` and `send_test_email` are removed. Settings › Email and Settings › System now use Frappe's
  own records (Email Account, Scheduler Settings, User roles, Website Settings). `admin.save_settings` no longer
  changes the Jitsi server, request expiry or the bot-check keys (System Manager only, by field permission level).
- **Breaking for API callers, demo sites only:** `demo.load.reset` now answers `{demo_day, bookings}` without the
  `ok` flag. A refusal is still an error, as before.
- **Google Calendar now connects through Frappe's Connected App, like Gmail.** Before the update, add this
  redirect address to the Google OAuth client (Google Cloud console › Credentials):
  `https://<your site>/api/method/frappe.integrations.doctype.connected_app.connected_app.callback/benchpress-scheduler-calendar`.
  The old address `.../api/method/benchpress_scheduler.api.oauth.google_callback` is gone; remove it once every host
  has reconnected or the patch has moved their tokens. A System Manager sees both addresses on the Google card.
- **Migrate moves Google Calendar tokens.** Each host's stored Google tokens move into the Token Cache of the new
  Connected App "Benchpress Scheduler Calendar" (made from the Google client in Google Settings), and are then removed
  from Scheduler Connection. A host connection that cannot move (no Google client saved, or no refresh token) is
  marked "Needs reauth" and its host is asked to connect again. Safe to run more than once. The `scopes` field of Scheduler Connection is gone (`bench trim-tables` drops its column).
- **Breaking for API callers:** `oauth.google_callback` is removed; Google now returns to Frappe's
  `connected_app.callback`, which this app wraps (`oauth.connected_app_callback`, through
  `override_whitelisted_methods`) so a failure still lands on `/scheduler/integrations?oauth=failed`. The wrapper
  applies to every Connected App on the site and stays guest-allowed like Frappe's (a guest is sent to sign in and
  back); it now refuses a callback whose `state` is missing, wrong or older than 10 minutes, for every Connected App.
  `integrations.delete_webhook` now answers nothing instead of `{"ok": true}`. The signed-in rate limits of
  `integrations.*` are Frappe's `rate_limit` (HTTP 429, `RateLimitExceededError`) instead of the `RATE_LIMITED` code.
- **Breaking for API callers: profiles, schedules, event types, teams, settings, branding and assignment rules are
  read and saved through Frappe's REST.** Removed: `host.get_profile`, `save_profile`, `list_schedules`,
  `save_schedule`, `delete_schedule`, `save_event_type`, `duplicate_event_type`, `set_event_type_active`,
  `delete_event_type`, `list_hosts_for_picker`, `get_team`, `save_team`; `admin.get_settings`, `save_settings`,
  `get_branding`, `save_branding`, `set_host_active`, `save_assignment_rule`, `delete_assignment_rule`,
  `set_assignment_rule_enabled`; and the whole `account` module (`get_account`, `save_account`). Upgrade: use
  `/api/resource/<doctype>` or `frappe.client.get_list`, `get`, `insert`, `set_value` and `delete` on Scheduler Host,
  Scheduler Schedule, Scheduler Event Type, Scheduler Team, Scheduler Settings, Scheduler Branding, Scheduler
  Assignment Rule and the person's own User; to copy an event type, `GET /api/v2/document/Scheduler Event Type/<name>/copy`
  then insert it. The doctype controllers check every field, so a refused save answers HTTP 417 with
  `sched_error.data.fields = {field: message}` (now a dict everywhere), and the permission hooks keep a host to their
  own rows as before. A schedule time is sent as `HH:MM` or `24:00`. Deleting a schedule in use or an event type with
  bookings is refused by the doctype itself. Kept: the reads that join several records (`host.get_dashboard`,
  `get_booking`, `list_event_types`, `get_event_type`, `get_event_defaults`, `list_teams`, `get_team_counts`,
  `get_setup_state`, `admin.list_hosts`, `list_invite_states`, `get_health`, `list_assignment_rules`,
  `get_assignment_rule_options`), the booking actions and `admin.make_me_host`.
- **Breaking for API callers: hosts are invited with Frappe's User Invitation.** `admin.invite_host` and
  `admin.resend_invite` are removed. Upgrade: `frappe.core.api.user_invitation.invite_by_email` with
  `app_name="benchpress_scheduler"`, `roles=["Scheduler Host"]` (or `["Scheduler Admin"]`, System Manager only),
  `redirect_to_path="/scheduler"` and the optional `host_full_name` and `host_time_zone`; `resend_invitation`,
  `cancel_invitation` and `get_pending_invitations`. The app wraps Frappe's invite, resend and cancel (HTTP 429 past a
  limit): 10 resends and 50 invites or cancels per admin an hour, and 3 invitations sent again per address in 24 hours
  (a resend, or an invite to someone who already has an account). The invitation, expiry and cancel emails are in the
  workspace's look and never name the admin. The
  host profile is made when the person accepts, so a pending invitation has no host row yet. `admin.list_invite_states`
  rows carry `invitation`. Inviting needs outgoing email: Frappe sends the invitation at once. Hosts invited before the
  update keep their accounts; Resend sends them an invitation. Migrate adds two fields to User Invitation (fixtures).
- **Fields only an admin changes are now Frappe permission levels.** A host's own `is_active` and `is_demo`, a team's
  `members` and `is_demo`, and an event type's `owner_kind`, `host`, `team`, `route_key` and `is_demo` are at level 1
  (Scheduler Admin and System Manager write, Scheduler Host reads); the Round Robin pointers `rr_last_host` and
  `last_host` are read-only for everyone. A host who sends one of these through the API gets the stored value kept
  instead of an error; a write to a team member row itself is refused.
- **Breaking for API callers: a host no longer reads other hosts' email addresses.** Scheduler Host `user` is at
  permission level 2: Scheduler Admin and System Manager read it, only a System Manager changes it. A host gets no
  `user` in a list and may not filter hosts by it; read your own host by name (`boot.host.name` on `/scheduler`).
- **A host or Scheduler Admin changes only their name, photo and time zone on their own User.** Any other change
  through the API (password without the old one, `enabled`, `username`, sessions, social logins, redirect address) is
  refused; a password goes through Frappe's `update_password`.
- **Breaking for API callers: the activity-log retention left Scheduler Settings.** `log_retention_days` is gone;
  Settings › Workspace edits the Scheduler Job row of Frappe's Log Settings, which only a System Manager may change.
  The value already moved there in this release; nothing to do.
- **Breaking: booking history moved to Frappe's Version records.** The `Scheduler Booking History` child table and
  the booking's `history` field are removed; Scheduler Booking now has `track_changes` on, and every change the
  booking engine makes writes a Version whose owner is who did it (Guest is the invitee, Administrator is the system,
  anyone else is that host or admin). The action, the old and new start and the reason are in the Version's
  `data.updater_reference`; the "created" entry is read from the booking itself, so a new booking writes no Version.
  Migrate moves every existing history row into a Version (same time, actor and note; the old `host`/`admin` actor
  becomes the booking's first host) and drops the old table; safe to run more than once. `host.get_booking` answers
  the same `history` rows as before. Upgrade for code that read `booking.history` or the old table: call
  `benchpress_scheduler.engine.history.get_entries(booking)`, or read Version rows with
  `ref_doctype = "Scheduler Booking"` (System Manager only through REST). A host no longer sees an admin's name in a
  booking's history: an admin's change reads "Admin". `engine.booking.create` no longer takes `actor`.
- **The built frontend is no longer in git.** `bench get-app`, `bench update` and `bench build` build it (a
  `package.json` at the app root runs `yarn build` in `frontend/`), with the Node and Yarn the bench already has.
  After a `git pull` by hand, run `bench build --app benchpress_scheduler`, or `/scheduler` and `/book` stay on the
  old screens.
- **Migrate runs one patch.** A workspace whose branding was never changed (default name, default colours, no logo)
  moves to the new default colour. A workspace that changed any of these keeps its own. Safe to run more than once.
- **Migrate also sets how round robin picks a host.** Every round robin event type gets the method **Round Robin**
  (strict turns in the order of its hosts). The old pick by priority, then bookings per weight, then whoever was booked
  longest ago is gone; the priority and weight values stay in the database but nothing reads them. To route bookings
  by the customer's answer or the day, add assignment rules (see [Assignment rules](docs/ASSIGNMENT-RULES.md)).
- **No setting to change.** Every booking link, email link, embed option and permission works as before. The old
  addresses of Settings, Integrations, the Activity log, People, Branding and Workspace open the new Settings dialog.
- **Migrate turns off OAuth self-registration** (OAuth Settings `enable_dynamic_client_registration`, on in Frappe by
  default), so nobody can create an OAuth client while signed out. A site where an app already registered itself
  keeps it on; staff can switch it in Settings › Sign-in for other apps.
- **No way to sign in can be turned off last any more,** whatever the path (Settings, Desk or REST): a save or delete
  of System Settings, a Social Login Key or LDAP Settings that would leave no way in is refused with
  `LastWayInError` (HTTP 417). Only a provider the sign-in page shows counts (on, client ID, base address and a
  stored secret). "Allow people to create an account" moved from Settings › System to Settings › Sign-in.

### Security (audit run-1)

- **Seat answer.** A repeat request for a seat in a group session now answers what a new booking would get (pending on an approval event, no join link, one seat fewer) and a full session answers "no longer available" to everybody. It no longer shows a holder's confirmed seat or join link. The answer's token still opens nothing, so an address that holds a seat can be told from a new one; run Turnstile in production (see THREAT-MODEL.md, residual risks).
- A signed-in user without a Scheduler role can no longer change their own password, username or enabled flag through `PUT /api/resource/User/<self>`; only name, photo and time zone are accepted (System Managers are not limited). Passwords go through the change-password form, which asks for the old one.
- Webhook deliveries read at most 64 KiB of the receiver's answer, within one deadline of the read timeout, so a receiver can no longer hold a worker with an endless or trickling body.
- Removing a team member and adding that member to one of the team's event types at the same moment can no longer leave the removed host bookable: both saves now lock the team and read its members and event types with locking reads (MariaDB). In the rare race the second save waits and may be refused, or may hit a lock timeout and need a retry.
- The demo loader writes the webhook secret to a fresh owner-only file and no longer follows a symlink at `/tmp/sched-demo-webhook.secret`.
- **Reschedule token.** The slot list no longer opens for the token of a cancelled or ended booking.
- **Host photo.** A host photo must be a file of this site; a link to another site is refused on save, guests and staff screens no longer receive one, and a migrate patch clears the ones already stored.
- **Branding.** Double quotes and backticks are removed from the organisation and short names. Saving the branding now updates Website Settings `app_name` in the same save (it used to write the previous name). A logo path with an encoded `..` is refused in the mail logo and in Branding.
- **Upcoming counts.** On the event type list, a team member who is not a manager sees the count of their own upcoming bookings, not the team's total.
- **Gmail of a removed host.** Disabling a host's user, removing their Scheduler roles or deleting the host removes the Gmail connection they made, mail is never sent from such an account, and a migrate patch switches off the accounts of hosts removed before this update. Mail for their bookings goes out from the default account with Reply-To.

### Changed

- **New look.** One calm design for the host app and the booking pages: warm neutrals, one accent colour used only
  where it means something (the main action, the chosen day and time), a self-hosted typeface, tabular figures for
  times and counts, and light and dark modes. Your brand colour still drives the accent; where it would be hard to
  read, the app and the emails darken or lighten it until text on it reads clearly.
- **One component kit.** Every button, field, menu, dialog, tab, calendar and message is built from the same set of
  parts, so they look and behave the same on every screen: the same keyboard keys, a visible focus ring, targets of at
  least 24 by 24 px (44 px on the booking pages and on touch screens), and words that screen readers announce.
- **Every data screen has the same states:** loading, empty, error, no access and offline, each saying what to do
  next. A save shows "Saved" beside the button instead of a message in the corner; Copy link shows its result on the
  button.
- **The side menu has words.** It is 240 px wide with labels on wide screens and opens as a drawer on narrow ones.
- **Booking page:** rebuilt for a phone first, with larger day and time targets and error messages tied to each field.
  It keeps working inside an embed.
- **Booking emails:** one 600 px column built for phones, desktop mail apps and dark mode, with the tenant's logo
  and colour, a button made of a table cell and a link rather than an image, and a plain-text part that reads well on
  its own. The subjects are the same as before. Links go only to the booking and app pages.
- **Branding:** one brand colour field, with a live preview of the booking page in light and dark. The second
  (accent) colour is no longer asked for; the stored value is left as it is.
- **Not allowed page:** the page a signed-in person without a Scheduler role gets now matches the app and offers
  one link, to sign in with another account. Pages that a role cannot open say "Ask a Scheduler admin in your
  workspace for access."
- **Page language:** the app and the booking pages tell the browser the site's language.
- **Settings is one dialog.** Settings opens from the user menu, under your name, as one large dialog with its
  sections on the side: Profile; for admins General (the workspace defaults), Branding, People and Assignment rules;
  Calendars and apps, and the Activity log. The side menu keeps the daily screens: Dashboard, Event types, Bookings,
  Availability, Teams and Reports. The dialog keeps the screen behind it, so an event type you are editing stays as
  it is.
- **Integrations cards are short.** Each card shows its name, status, one line and its buttons, and the cards line
  up. Keys and webhooks open in their own dialogs.
- **Dark by default.** The app and the booking pages open in the dark theme; Light and System stay in the user menu,
  and a choice already made is kept. An embedded booking page stays light, as it sits on your own website.
- **Round robin** picks a host by the event type's method, Round Robin or Load Balancing, after any assignment rule
  that fits (see Added).

### Added

- **Settings › Sign-in and Sign-in for other apps** (Benchpress staff): every way in on one list with the lock-out
  guard, sign-in providers (Google, Office 365, GitHub, Facebook, Salesforce, Keycloak, fairlogin and custom ones) on
  Frappe's Social Login Key, and OAuth clients on Frappe's OAuth Client. The sign-in page lists providers A to Z, in two
  columns from four on.
- **Background jobs that do not run.** When background jobs are switched on but no worker runs them (the
  every-minute job is overdue), Health and the admin dashboard say "Background jobs are not running" and ask whoever
  runs the server to check the background workers. `admin.get_health` has a new `jobs_stalled` key.
- **Built to scale.** Tested with 1,000 hosts and 1,000,000 bookings (see [Scale](docs/SCALE.md)): booking lists,
  dashboards, free times and reports read through indexes; lists show "10,000+" past ten thousand; a 2-year report no
  longer overloads the database. Event types take up to 50 hosts, like assignment rules.
- **Mail fixes.** Booking mail is rendered once, in the site language; calendar invites are built with vobject;
  manage links are removed from stored mail by Frappe's own redaction.
- **Account emails in the Scheduler look.** The welcome / set-password email, password reset and sign-in link (and
  Frappe's two-factor code and invitation emails, through their shared layout) now use the booking emails' card, the
  workspace logo, colour and footer, with Scheduler wording: no Frappe name or logo. The welcome subject is
  "Your {workspace} account is ready", and Website Settings' app name follows the workspace name, so Frappe's own
  subjects ("Login To ...") do too. Other sites on the same bench keep Frappe's emails.
- **"Powered by Benchpress Scheduler", linked to https://benchpress.cloud,** on every booking page and embed, the
  sign-in pages, the sidebar and the Settings dialog. It is part of the product, so the Workspace switch that hid it
  is gone.
- **Settings › Email.** The outgoing email account is set up in the app, not in Desk. Pick the mail provider (Google
  Workspace or Gmail, Microsoft 365 or Outlook, Amazon SES or another server; each links to its page on app
  passwords), enter the address, sender name and password, and **Save and check**: the mail server must accept the
  sign-in or nothing is saved. **Send test email** sends one message at once. Benchpress staff (System Manager) set it
  up; a Scheduler Admin sees the address and what to ask for. The password is never shown again. Every "Add email
  account" button (dashboard, workspace setup, Health) now opens this section, and the user menu no longer offers
  "Open Desk".
- **Settings › System, for System Managers only.** What before needed Desk: the Cloudflare Turnstile bot check (site
  key and secret key; the secret is never shown again; **Turn off the bot check** removes both), the Jitsi server, how
  many hours an unanswered request stays open, and **Scheduler admins** (add someone by email; a new address gets an
  account and an email to set a password; remove the role, the account and its bookings stay). Workspace admins do
  not see the section, and `admin.save_settings` no longer changes the Jitsi server or the request expiry.
- **Admin first.** An admin's dashboard shows **Set up the workspace**: five steps in order (outgoing email, calendar
  provider keys, branding, people, teams), who does each, which are required, and one button for the next step. When
  the required steps are done it reads **Workspace is ready**, with **What hosts do next**. For an admin who is not a
  System Manager, the steps a System Manager does have **Copy request**, a ready message to send.
- **Waiting for your admin.** A host blocked by a step the admin has not done sees what is missing, what it means for
  them and what to ask for, for example "Waiting for a Scheduler admin in your workspace to set up email." No admin is
  named. Admin-only screens say in one line under the title that the admin sets them up for the whole workspace.
- **Invited, not signed in yet.** People shows who was invited but has not signed in, with **Resend**.
- **Assignment rules,** modelled on Frappe's own Assignment Rule. A rule covers one or more round robin event types,
  can require an answer to a booking question (for example "Which product?" is Hardware) and certain weekdays, and
  lists its hosts in turn order. **Round Robin** gives the meeting to the next host in turn who is free at that time;
  **Load Balancing** to the free host with the fewest upcoming meetings. The highest priority rule that fits wins; if
  none fits, or none of its hosts is free, the event type's own method applies. The booking shows which rule or
  method assigned it. In Settings, for admins.
- **Getting started.** Guided tours at the foot of the side menu: the admin tour (set-up checklist, branding, people,
  defaults, calendars and apps, teams, reports) and the host tour (create an event type from a template, share it,
  hours, bookings, profile and calendar). Each step points at the part of the screen it explains; progress is kept,
  so a tour can be continued later.
- **Your own account in Profile.** Everyone can change their photo, name and time zone in Settings › Profile, also an
  admin who does not take bookings (for example the site's Administrator).
- **Email testing with Mailpit (development).** With `scheduler_mail_catcher` in a demo site's config, the demo sends
  its mail to a local Mailpit inbox instead of muting it. See [Development](docs/DEVELOPMENT.md).
- **Docs:** the README, the wiki and the user guide carry the same five steps, in the same order, as the dashboard.
  The interface and email rules, with the source of each and the check that enforces it, are in
  [UI standards](docs/UI-STANDARDS.md).

### Not changed

- **Routes and links:** `/scheduler` and every page under it, `/book` and every booking, host, team and manage link
  are the same. Links already sent in emails keep working.
- **API:** no method or argument is removed or renamed. Added: the admin-first setup state, invite states and
  resend; the assignment rule methods; `account.get_account` and `account.save_account`. The team counts no longer
  carry `priority` and `weight`; the event type carries `assignment_method`, the booking detail `assigned_by`.
- **Embeds:** the snippet, its options and the resize message are the same.
- **Data:** new DocTypes for assignment rules (the rule, its event types, days and hosts); new fields: the event
  type's `assignment_method`, the booking's `assignment_rule`. Nothing is removed.

### Changed since 0.2.1

- **Reports, "This month":** now the whole calendar month, the days still to come included, compared with the whole
  previous month. Before, it ran to today, so a meeting booked for later this month showed as 0 in Reports while the
  Bookings list showed it. Meetings held and no-shows still only count meetings that have ended.
- **Settings for an admin without a host profile:** instead of the red error "You do not have a host profile yet. Ask
  an admin to invite you as a host." with a Try again that could never work, a note says why there is nothing to set,
  with **Open People**. A workspace admin (not the built-in Administrator) also gets **Make me a host**
  (`admin.make_me_host`), which adds their host profile and the Scheduler Host role.

- **Booking emails are sent at once.** Confirmations, requests, reschedules, cancellations and reminders used to wait
  in Frappe's Email Queue for its next flush (every 4 minutes by default), so they arrived up to about 4 minutes after
  the booking. They are now sent as soon as their background job ends, and the Activity log reads **Sent** right away.
  A mail the server does not take at once stays in the queue and is retried in the background as before. The
  "Connect your account again" email is sent at once too. No setting to change.

### Added since 0.2.1

- **Integrations, Google keys (Benchpress staff):** setup links above the key form: turn on the Calendar and Gmail
  APIs, the OAuth consent screen, and create the OAuth client in Google Cloud. It links to the setup guide
  (docs/INTEGRATIONS.md). Each opens in a new tab.

### Fixed since 0.2.1

- **Stored booking mail kept the manage link (Frappe 16.55):** the 5-minute step that removes the invitee's
  reschedule and cancel link from sent mail kept in the Email Queue imported a Frappe helper that 16.55 removed, and
  failed on every run, so those copies kept a working link. It now uses the standard library, and the next run
  cleans the copies it missed.
- **Dashboard, first sign-in as an admin:** an admin with no host profile (for example the site's Administrator)
  saw no **Get ready in four steps** list and no word why. They now get a note, "You do not take bookings with this
  account", with **Open People** to invite the hosts (or themselves), and **Dismiss**.
- **Dashboard and Health, "Email is not set up":** the warning no longer says "until an admin adds" an account, which a
  workspace admin cannot do in the app. A workspace admin now reads "Write to your Benchpress contact"; Benchpress
  staff (System Manager) get an **Add email account** button that opens Desk's new Email Account form.

## [0.2.1] - 2026-12-08

Small fixes found while writing the user guide. No migration step: update the app and restart.

### Fixed

- **Health, "Links in emails":** a workspace admin now reads plain words ("Links in emails point to {address}. Ask your
  Benchpress contact to set the site's web address.") instead of a setting name and a server command. Benchpress
  staff (System Manager) still see the setting name and the command.
- **Health and Dashboard, background jobs:** when background jobs are switched on but paused (for example during an
  update), they now say "Background jobs are paused" instead of "Background jobs are running". Switched off still
  says "Background jobs are off".
- **Event types:** the switch on each card now reads **Off** when the event type is off, and **On** when it is on.
  Before, it always read "On".
- **Activity log:** the log page is now called **Activity log**, like the buttons that open it. It was titled
  "Integration log".

## [0.2.0] - 2026-12-07

A production readiness release: security, reliability and performance work after a full audit, a licence change, and
documentation for the people who use and run the app. Read the upgrade notes before you update.

### Upgrade notes

- **Back up first, then migrate.** `bench update --apps benchpress_scheduler`, or `bench get-app ... --overwrite`
  followed by `bench --site your-site migrate`, then `bench restart`. No build step is needed. The steps are in
  [Running in production](docs/OPERATIONS.md#upgrading).
- **Migrate runs three patches.** Hosts and Scheduler Admins become Frappe *Website Users* (they never used Desk;
  a user who also has System Manager stays a System User). Old time zone names stored on hosts, schedules and
  bookings are renamed to the current ones (Asia/Calcutta becomes Asia/Kolkata). New database indexes are added
  and each booking's start is copied onto its host rows. All three are safe to run more than once.
- **Zoho: reconnect once.** The app now asks Zoho only for the operations it uses. A connection made before this
  release keeps its wider permission until someone presses **Connect Zoho** again.
- **Embedding: list your websites.** With **Allowed websites** (Workspace) empty, no other site can show a
  booking page in a frame; before, any site could. Add each website that embeds your booking pages before you
  update, or the embed shows nothing there.
- **Set `host_name`.** Emails are written by background jobs, so links in them use the site config's `host_name`.
  Without it they start with `http://<site name>`. Run
  `bench --site your-site set-config host_name https://book.example.com`. The Health panel now warns when it is
  missing.
- **Google and Zoho client keys** can be seen and saved only by a System Manager. A Scheduler Admin still connects
  accounts once the keys are in place.
- **Photos and logos** must be PNG, JPG or GIF (SVG, WebP and ICO uploads are refused for Website Users).
- **Webhooks to http or local addresses** now need developer mode *and* the site flag
  `scheduler_allow_local_webhooks` (test sites only). Production webhooks must be https, as before.
- **Demo data** needs `scheduler_allow_demo` in the site's own config; developer mode alone no longer allows it.

### Security

- Only System Managers see and save the Google and Zoho client keys and redirect addresses.
- Hosts and Scheduler Admins are Website Users: no generic Desk API, no error tracebacks, no script-capable uploads.
- Only an admin changes who is in a team and who manages it; a team manager edits the team's details and event
  types.
- Booking spam limits without a third party: a signed form stamp with a minimum fill time, 5 bookings a day per
  email and host or team, a tighter limit for requests that skip the page, and at most 10 booking emails a day to
  one address. An optional Cloudflare Turnstile check can be turned on in Scheduler Settings.
- Booking a group session with an email that already holds a seat gives the same answer as a new booking, so the
  page cannot be used to find out who is registered.
- The secret reschedule and cancel link is removed from the stored copy of every sent booking email.
- Security headers on every response, a script policy with a per-request nonce on the app and booking pages, and
  HSTS over https. Booking pages can be framed only by the websites you list.
- The embed talks only to the page that frames it, never to every window.
- Zoho permissions are narrowed to the operations the app uses; no CRM delete.
- Guest names and other stored plain text lose every angle bracket, not only whole tags.
- Demo load and reset are for System Managers on a site flagged for demo data, and a failed load puts the mail
  settings back.

### Reliability

- Emails, calendar writes and CRM records check the booking when they run: a late or retried job never confirms a
  meeting that was cancelled meanwhile.
- A booking email shows **Sending** until the mail server has taken it, then **Sent**; a refused email is
  **Failed** with the server's answer. Email that could not go out because no account was set up is sent once one
  is saved.
- Two jobs of one booking that run at the same moment make one calendar event and one CRM record.
- When a host's Google or Zoho connection breaks, the host gets one email, their dashboard and the admins'
  dashboards say so, and bookings missed meanwhile are written to the calendar after they reconnect.
- The dashboard warns about undelivered booking emails and, for admins, a stopped scheduler. Admins get a
  **Health** panel on Integrations: email, background jobs, booking emails, calendar connections and the address
  used in emailed links.
- A host whose user account is disabled takes no bookings. Switching a host or an event type off keeps its
  upcoming bookings, and invitees can still reschedule or cancel them; the app asks before switching off.
- The only schedule of a host cannot be deleted while an active event type uses it.
- A request moved to a new time before the host answered sends a "request moved" email, with no calendar invite
  until it is accepted. Reminders that fell due while a request waited are not sent late.
- The daily clean-up of old activity log rows works through any backlog instead of 1,000 rows a day.
- Expiry of unanswered requests and completion of finished meetings work through a backlog in batches, so they
  catch up after the scheduler was off.
- Bookings work with MariaDB's snapshot isolation on (the 11.8 default).

### Performance

- New database indexes for the Bookings tabs and counts, the dashboard, and the background scans. At 50,000
  bookings the Upcoming tab went from 62 ms to 14 ms and the admin dashboard from 106 ms to 55 ms.
- The slot engine reads only a host's bookings around the month shown, not every booking they ever had.
- Expiring a request takes about 45% fewer database statements, and marking a meeting completed about 70% fewer.
- Report results are kept for 60 seconds per user and filters, and dropped as soon as any booking changes.
- The booking page asks for its details and its times at the same moment and loads the time zone search and
  dropdown questions only when they are used: about 19 KB less JavaScript (gzip) and times on screen half a second
  sooner on a slow phone connection.
- The time zone list is read once per process instead of on every booking.

### Changed

- **Licence: GNU AGPL-3.0** (was MIT). If you run a modified version on a server that others use, the AGPL asks
  you to offer them its source code.
- The workspace time zone of a new install is the site's time zone, or Asia/Kolkata when the site has none (it
  was left empty).
- Uninstalling the app also removes its two roles and its scheduled jobs.
- Demo commands on a site that does not allow demo data answer with one clear line instead of a traceback.
- Wording across the host app: "email" for booking emails, plain names for the dashboard warnings, and the
  Integrations cards no longer show developer settings to a client's admin.

### Documentation

- A user guide with annotated screenshots for admins, hosts, team managers and customers, on the
  [project wiki](https://github.com/Venkateshvenki404224/benchpress_scheduler/wiki).
- [Running in production](docs/OPERATIONS.md): a production checklist, monitoring, backups (including the
  encryption key), upgrading and uninstalling.
- The README is split into reference pages: integrations, webhooks, embedding, development and demo data.
- Installing no longer says to finish Frappe's setup wizard: the app does not need it.

### Continuous integration

- Every push and pull request runs lint, the frontend unit tests and the full server test suite on a fresh
  Frappe v16 site.

## [0.1.0] - 2026-12-04

First public release.

- Host app at `/scheduler`: dashboard, event types (one-on-one, round robin, collective, group seats), availability
  with date overrides, bookings, Reports with CSV export, teams, people, branding with light and dark themes.
- Public booking pages at `/book` with add-to-calendar, a manage link, and inline, pop-up and floating embeds.
- Integrations: Google Calendar, Meet and Gmail; Zoho CRM, Calendar and Meeting; Jitsi; signed webhooks; an
  activity log.

[0.3.2]: https://github.com/Venkateshvenki404224/benchpress_scheduler/compare/v0.3.1...v0.3.2
[0.3.1]: https://github.com/Venkateshvenki404224/benchpress_scheduler/compare/v0.3.0...v0.3.1
[0.3.0]: https://github.com/Venkateshvenki404224/benchpress_scheduler/compare/v0.2.1...v0.3.0
[0.2.1]: https://github.com/Venkateshvenki404224/benchpress_scheduler/compare/v0.2.0...v0.2.1
[0.2.0]: https://github.com/Venkateshvenki404224/benchpress_scheduler/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/Venkateshvenki404224/benchpress_scheduler/releases/tag/v0.1.0
