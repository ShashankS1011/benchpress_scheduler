# Running it in production

This page is for the person who runs the server. It has a checklist to go through before the first real booking,
then how to watch the app, back it up and upgrade it, and at the end the reference notes on how each part behaves.

## Production checklist

Replace `your-site.example.com` with the site's name and `https://book.example.com` with the address people open.

| # | Check | How |
|---|---|---|
| 1 | **The public address is set (`host_name`).** Emails are written by background jobs, which have no browser request to take the address from. Without `host_name` every link in a confirmation, reminder or reschedule email starts with `http://<site name>` (plain http, and with the bench port `:8000` on a development bench), and the Google redirect addresses are built the same wrong way. | `bench --site your-site.example.com set-config host_name https://book.example.com`. The Health panel (Integrations) shows the address in use and warns when `host_name` is missing. |
| 2 | **Outgoing email works.** | In the app as a System Manager: Settings › Email. Pick the mail provider (it fills in the server, port and security), enter the address, sender name and password, press **Save and check** (the mail server must accept the sign-in or nothing is saved), then **Send test email**. Without it no confirmation or reminder is sent and the dashboard says "Email is not set up". |
| 3 | **Background workers run under a process manager.** Mail, webhooks, calendar writes and reminders are background jobs on the `short` queue (2 minutes each at most); the scheduled tasks use Frappe's own queues. | `bench setup supervisor` (or systemd) and at least 2 workers: `background_workers: 2` in `common_site_config.json`. A job holds its worker while it waits for a slow provider. |
| 4 | **The scheduler is on.** A new site starts with it off. | `bench --site your-site.example.com enable-scheduler`, and `scheduler_tick_interval: 60` in `common_site_config.json`. |
| 5 | **Backups run, and they include the site config.** | See [Backups and restore](#backups-and-restore). `site_config.json` holds `encryption_key`; without it every stored secret is lost. |
| 6 | **The proxy is set up.** https, `X-Forwarded-For` overwritten (not appended), `X-Forwarded-Proto` passed, gzip or brotli for JS, CSS and SVG, and a long cache time for `/assets` (file names carry a hash). | See "Proxy and client IP" and "Security headers" below. |
| 7 | **Developer and test switches are off.** | `developer_mode` 0, `allow_tests` not set, `scheduler_allow_demo`, `scheduler_demo_mode` and `scheduler_allow_local_webhooks` not set, `mute_emails` not set (loading demo data turns it on for the whole site). Check with `bench show-config`. |
| 8 | **The first admin exists.** | Add one person in **Settings › System › Scheduler admins** (System Managers only). They sign in at `/login` and land on `/scheduler`. The workspace time zone starts as the site's time zone (Asia/Kolkata when the site has none); the admin sets it under Workspace. |
| 9 | **To embed booking pages on a website, that website is listed.** | Workspace, **Allowed websites**. Empty means no other site can frame a booking page. |

**MariaDB snapshot isolation.** MariaDB 11.8 turns `innodb_snapshot_isolation` on by default. The app is written for
it: every booking is made in a fresh transaction after the host lock is taken, and a lock conflict is answered as
"that time was just taken", so you do not need to turn it off. It also works with it off.

## Monitoring

- **Health panel** (host app, Integrations, admins only). Five checks: outgoing email, background jobs (the
  scheduler), booking emails that failed in the last 7 days or have waited more than an hour, hosts who must connect
  their calendar again, and the address used in emailed links (`host_name`). A Scheduler Admin reads that last
  warning in plain words ("Ask your Benchpress contact to set the site's web address"); a System Manager also sees
  the setting name and the command. The same data is in `benchpress_scheduler.api.admin.get_health`: `email_ready`,
  `scheduler_enabled`, `scheduler_paused`, `mail_failed_7d`, `mail_waiting`, `calendars_to_reconnect`, `queued_jobs`,
  `failed_jobs_24h`, `host_name_set`, `link_base_url`.
- **Activity log** (host app, Integrations, Activity log). One row per effect of a booking: each email, calendar
  write, meeting link and webhook. Statuses: Queued, Running, Sending (email handed to the mail server),
  Sent, Skipped (with the reason, for example "not connected"), Retrying, Failed, Dead (gave up). An admin can retry
  a Failed, Dead or Skipped row. Finished rows (Sent, Skipped, Failed, Dead) are removed daily by Frappe's Log Settings
  clean-up after **Keep the activity log for** (Settings › Workspace, 7 days by default; saving it there sets the
  Scheduler Job row of Desk › Log Settings). Rows still Queued, Running, Sending or Retrying are never removed by it.
  Do not run `bench clear-log-table --doctype "Scheduler Job"`: it keeps only recent rows by creation date and so also
  deletes old jobs that have not finished yet.
- **Error Log** (Desk, System Managers). The app writes errors with secrets removed. Titles to look for:
  "Scheduler job failed" and "Scheduler job runner failed" (a booking effect), "Scheduler: sweep failed",
  "Scheduler: 5-minute task step ... failed", "Scheduler: removing expired hand-off tokens failed" (the scheduled tasks), "Scheduler: a booking
  could not be expired or completed", "Scheduler: reminder failed", "Scheduler: external busy lookup failed" (a
  calendar provider did not answer), "Google OAuth callback failed", and "Guest API
  failure" (an unexpected error on a public call; the guest saw a plain message). With developer mode off, Frappe
  logs only server errors, not every "not found".
- **The bench.** `bench doctor` shows the workers and the queue lengths; `logs/worker.error.log` and
  `logs/web.error.log` hold what never reached the Error Log.

## Backups and restore

- `bench --site your-site.example.com backup --with-files` writes the database and the uploaded files (logos,
  photos). Every booking, connection and log row is in the database.
- **Keep the site config with the backup.** `sites/your-site.example.com/site_config.json` holds
  `encryption_key`, which Frappe uses for every Password field: the Google client secret and tokens,
  webhook secrets, the Turnstile secret, the email account password. A database restored without that key cannot
  read any of them, and every connection has to be made again. `bench backup` writes a copy next to the database
  file (`...-site_config_backup.json`): move it off the server together with the backup, and guard it like a
  password (it also holds the database password).
- Restore with `bench --site your-site.example.com restore <database file> --with-public-files <file> --with-private-files <file>`,
  put `encryption_key` back in `site_config.json`, then run `bench --site your-site.example.com migrate`.
- Try a restore on a spare site before you need one.

## Upgrading

1. Read the [changelog](../CHANGELOG.md) for the version you are going to; its "Upgrade notes" say what changes.
2. Back up: `bench --site your-site.example.com backup --with-files`, and keep `site_config.json`.
3. Get the new code, one of:
   - `bench update --apps benchpress_scheduler` (pulls, migrates every site and restarts), or
   - by hand: `bench get-app https://github.com/Venkateshvenki404224/benchpress_scheduler --branch main --overwrite`
     (or a release tag, for example `--branch v0.3.2`), then `bench --site your-site.example.com migrate`.
4. Restart: `bench restart` (supervisor or systemd), so the web and worker processes load the new code.
5. Check: `bench version` shows the new version, the Health panel is "All good", and a test booking arrives.

The frontend is built on the server: `bench get-app` and `bench update` run `bench build`, which runs the app's own
build (`package.json` at the app root: `yarn install` and `yarn build` in `frontend/`). It needs the Node and Yarn the
bench already has; after a `git pull` by hand, run `bench build --app benchpress_scheduler`. `migrate` runs the app's patches (listed in
`benchpress_scheduler/patches.txt`) and adds any missing database index; it is safe to run twice.

### On Frappe Cloud

The bench group's dependencies (Bench Group › Config › Dependencies) must meet the app's: Python 3.14, Node 24.0
or later, and any Frappe 16. CI builds every change the way Frappe Cloud does, on Node 24.0.0 and on Frappe Cloud's
Node for a new Version 16 bench group, so a commit with a green CI builds there.

If a deploy fails with **Incompatible Node version**, Frappe Cloud refuses the next update while both the Node
version and the apps stay the same ("The previous build failed because of an incompatible Node version"). Update the
app to a commit with a green CI and deploy: a changed app lifts the block. Changing the Node version also lifts it,
but is not needed for this app on any Node 24.

## Uninstalling

`bench --site your-site.example.com uninstall-app benchpress_scheduler` removes every booking, event type,
connection and log row of the app, its two roles (Scheduler Admin, Scheduler Host) and its scheduled jobs. Users
stay, without those roles. Take a backup first if you may want the data back.

## How it behaves

- **Proxy and client IP.** Rate limits are counted per client IP, which Frappe reads from the first `X-Forwarded-For`
  value. Your reverse proxy must overwrite `X-Forwarded-For` with the address it saw, not append to what the client
  sent. If it appends, a visitor can forge the header and escape the per-IP limits.
- **Event type limits are ceilings for the whole internet.** Each public event type also has a limit that counts every
  request to it, from everyone, valid or not (per hour: 12000 for the booking page, 6000 for slot lists, 100 for booking
  attempts). It is meant to stop a flood. Reaching it blocks every invitee of that event type until the hour ends, so a
  flood against one link can make it unavailable for a while. Per-IP and per-email limits do the everyday work. Only the
  site config key `scheduler_rl_multiplier` (default 1) scales these numbers.
- **Booking spam limits.** On top of the per-IP and event type limits, bookings are limited without a third party:
  one email address can book one host or team at most 5 times in 24 hours, and the same email address can try at
  most 5 bookings an hour. The booking page carries a signed form stamp; a booking sent less than 2 seconds after the
  page loaded is refused, and a request without a valid stamp (a script that skips the page) gets a tighter limit of
  10 an hour per IP. One address receives at most 10 booking mails that a guest caused (confirmations, requests,
  reschedules) in 24 hours; after that, those mails are skipped and the job log says why. Host mails are not limited.
  `scheduler_rl_multiplier` scales these numbers too.
- **Bot check (Cloudflare Turnstile): turn it on in production.** Off by default. Bookings are accepted without
  verifying the booker's email address, so without the check a script can use up the per-address booking limit of
  someone else's address and learn whether an address already has bookings. To turn it on, create a Turnstile widget for your
  domain in Cloudflare, then as a System Manager open Settings › System, "Bot check", and enter the
  site key and the secret key. The booking form then shows the check and every booking is verified with Cloudflare
  before anything is stored. If Cloudflare cannot be reached, bookings are refused until it can (fail closed). **Turn off the
  bot check** there removes both keys. With it on, the booking page loads a script from `challenges.cloudflare.com`.
- **Security headers.** The app sends `X-Content-Type-Options: nosniff` and a `Referrer-Policy` on every response,
  `Strict-Transport-Security` (one year) when the request came over https, and a frame rule on every page: Frappe's own
  pages can be framed only by this site, the host app and booking pages by nobody, the embed only by **Allowed
  websites**. `/scheduler` and `/book` also get a script policy (`script-src 'self'` plus a per-request nonce). Your
  proxy must pass `X-Forwarded-Proto` for HSTS to be sent; you can also set HSTS at the proxy instead.
- **Hosts are Website Users.** Hosts and Scheduler Admins sign in to `/scheduler` only and are Frappe Website Users,
  so they cannot call Frappe's generic Desk API, see tracebacks, or upload SVG or other script-capable files (photos
  and logos are PNG, JPG or GIF). Give someone System Manager only if they need Desk. After updating, run
  `bench --site your-site.example.com migrate` so existing hosts are moved.
- **Developer mode off in production.** With `developer_mode` on, Frappe logs every error with its local variables, which
  can include customer data. Keep it off. Demo data always needs `scheduler_allow_demo` in the site's own config (developer mode is not
  enough), and you should remove demo data and that key before real use. Never set `scheduler_allow_local_webhooks`
  in production: with developer mode it lets webhooks reach loopback and private addresses (it is for test sites).
- **Outgoing mail.** Set up the outgoing account in Settings › Email (it is Frappe's default outgoing Email Account; nobody needs Desk for it). Without it,
  confirmations and reminders cannot be sent, and the host dashboard shows a warning. Mail of bookings that are still
  to come is sent as soon as an outgoing account is saved (or within a minute), so nobody has to press Retry.
- **Mail status.** A booking mail is handed to Frappe's Email Queue and shows as **Sending** in the Activity log
  until Frappe has sent it; then it is **Sent**. If the mail server refuses it after Frappe's retries, the mail is
  **Failed** with the server's answer, the dashboard warns the admin (and the host of that booking), and the Health
  panel on Integrations counts it (`mail_failed_7d`). An admin can press Retry in the Activity log; a mail for a booking that was
  cancelled since is skipped, never sent late. `mail_waiting` counts mail still not sent after an hour: check the
  scheduler and the mail server.
- **Background workers and scheduler.** Mail, webhooks, calendar writes, reminders and expiry of pending requests run as
  background jobs. Run at least 2 `bench worker` processes (set `background_workers` in `common_site_config.json`),
  because a job holds its worker while it waits for a slow provider. Keep the scheduler enabled
  (`bench --site your-site.example.com enable-scheduler`) and set `scheduler_tick_interval` to `60` in
  `common_site_config.json`. With the scheduler off, no reminder is sent, unanswered requests never expire (their
  times stay held), meetings are never marked Completed and lost jobs are not picked up again; the admins' dashboard
  then says "Background jobs are off", and so does the Health panel on Integrations (`scheduler_enabled: false` in
  `admin.get_health`). A scheduler that is on but held (`pause_scheduler`, or `maintenance_mode`, which `bench
  migrate` sets for its run) does no work either: both then say "Background jobs are paused" (`scheduler_paused:
  true`).
- **A host's calendar connection breaks.** When Google stops accepting a host's connection (the host changed
  their password or removed access, an admin policy, a long idle time, or new client keys), the app cannot read that
  host's busy times or add new bookings to their calendar. **Decision: booking links stay open.** Slots are then
  worked out from the host's weekly hours and their bookings in the app only, so an invitee may pick a time when the
  host's calendar is busy. Closing every link instead would turn one expired token into lost bookings with no
  warning to the invitee. To keep the gap short: the host gets one email ("Connect your Google account again") with a
  link to Integrations, their dashboard shows "Connect your Google account again", every admin's dashboard
  lists the hosts concerned, and the Health panel on Integrations has them (`calendars_to_reconnect`). When the host connects again,
  the bookings that could not be written to their calendar meanwhile are added (confirmed bookings still to come).
- **Time.** Stored times are UTC. Slots are computed in the host's zone with the IANA time zone database, so daylight
  saving changes are handled, and the booking page shows the invitee's zone and lets them change it.
- **Secrets.** Client secrets, tokens and webhook secrets are kept in Password fields. Do not put them in site config
  files or commit them.
- **Manage links in stored mail.** The invitee's mail carries the secret reschedule and cancel link. Frappe keeps a
  copy of every queued mail in Email Queue for weeks; Frappe replaces the body of that copy with a placeholder the
  moment the mail is sent (`redact_message_after_send`), and a 5-minute task catches any it missed (the scheduler must
  be enabled). A mail that failed keeps its link for 3 days, so a System Manager can still retry it from Desk; then the
  queue row is deleted, and Retry in the Activity log writes a fresh mail. Mails not sent yet keep the link until they
  go out.
- **Reports are cached for a minute.** A report result is kept for 60 seconds per user and set of filters, and
  dropped the moment any booking, event type, host or team is saved, so a change shows at once. Only the passing of
  time (a meeting that ended a few seconds ago) can be up to a minute behind.
- **Expiry and completion catch up after an outage.** Every 5 minutes, unanswered requests past their time become
  Expired and finished meetings become Completed, in batches, for up to 45 seconds a run. After the scheduler was
  off for a while the backlog drains over the next runs.
