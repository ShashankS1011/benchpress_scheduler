# Integrations: setup guide

Benchpress Scheduler talks to Google (Calendar, Meet, Gmail sending). The adapters are built and tested against
documented responses (recorded fixtures and a mock server). Until you add keys, the Google cards on the Integrations
page say "Not configured", and the demo uses credential-free options only (Jitsi or a custom link, and webhooks).

Who does what: the site administrator (a user with the System Manager role) saves the client ID and secret once per workspace
(Integrations page, Google card). Each host then presses "Connect" on their own card. Secrets are stored in Password fields and never shown again.
The server enforces this: saving Google keys as a Scheduler Admin is refused ("You do not have access to this."),
and only a System Manager sees the client id and the redirect addresses on the cards.

## 1. The two redirect addresses

Register exactly these with Google. The Integrations cards print the live values for your site; replace
`https://YOUR-SITE` below with your site's public HTTPS address (Google only accepts `http://localhost` and HTTPS hosts;
see "Unverified" for `scheduler.localhost`).

| # | Used for | Address |
|---|----------|---------|
| 1 | Google Calendar Connected App callback (Calendar and Meet) | `https://YOUR-SITE/api/method/frappe.integrations.doctype.connected_app.connected_app.callback/benchpress-scheduler-calendar` |
| 2 | Gmail Connected App callback (host mailbox) | `https://YOUR-SITE/api/method/frappe.integrations.doctype.connected_app.connected_app.callback/<connected app name>` |

Addresses 1 and 2 belong to the two Connected Apps a System Manager creates by saving the Google client: "Benchpress
Scheduler Calendar" (always named `benchpress-scheduler-calendar`) and "Benchpress Scheduler Gmail" (normally
`benchpress-scheduler-gmail`). The Google card under "Redirect addresses to register in Google Cloud" prints both
addresses with a Copy button; a System Manager can also check the "Redirect URI" field of each Connected App in Desk.
Addresses 1 and 2 both go on the same Google client. Sites from before 12 Dec 2026 used
`.../api/method/benchpress_scheduler.api.oauth.google_callback` for address 1; that address is gone.

Google Calendar tokens live in Frappe's Token Cache (one per host), refreshed by Frappe's Connected App with these
additions in `integrations/oauth_connection.py`: a refresh timeout, a 90 second expiry margin, no refresh at all inside
the 3 second free/busy budget (a background job refreshes the token and the slot list uses its last answer), and a
refused grant (Frappe then deletes the Token Cache) marking the connection "Needs reauth" and mailing the host once.
Disconnect revokes the refresh token at Google first; Frappe itself never does. The callback (`api.oauth.
connected_app_callback`, which replaces Frappe's for every Connected App on the site) refuses a missing, wrong or
older-than-10-minutes state before Frappe exchanges the code; Frappe's own check lets a missing state through once a
flow has finished. Frappe's code exchange in that callback has no timeout of its own.

## 2. Google client

1. Open the Google Cloud console, create or pick a project.
2. APIs and Services, Library: enable "Google Calendar API" and "Gmail API".
3. APIs and Services, OAuth consent screen: choose External (or Internal for a Workspace-only company), name the app,
   add the scopes below, and add your test users while the app is in Testing.
4. Credentials, Create credentials, OAuth client ID, type "Web application". Under "Authorised redirect URIs" add
   addresses 1 and 2 from the table. Copy the client id and secret.
5. In Benchpress Scheduler open Integrations, Google card, paste the client id and the client secret, "Save keys". This
   also turns on Frappe's Google Settings and creates the Gmail Connected App.
6. Each host presses "Connect Google" on their own Google card and then, for mail, "Send from my Gmail" on the same card
   (see "Gmail sending" below for a known gap in that flow).

| Scope | Why |
|-------|-----|
| `https://www.googleapis.com/auth/calendar.events` | Create, move and delete the booking's event on the host's calendar; add the Meet link. |
| `https://www.googleapis.com/auth/calendar.freebusy` | Read busy time so taken slots disappear from the booking page. Only free/busy, no event details. |
| `https://mail.google.com/` | Send booking mail from the host's own Gmail address (SMTP with OAuth). Restricted scope; only asked when the host connects Gmail. |

Gmail keeps `https://mail.google.com/`: mail goes out through Frappe's Email Account over SMTP with XOAUTH2, and Google
documents that IMAP, POP and SMTP access needs that scope
(https://developers.google.com/workspace/gmail/imap/xoauth2-protocol); `gmail.send` covers only the Gmail API.

How to test: press "Test" on the host's Google card (it reads the host's primary calendar), book a demo slot with
location Google Meet and check the event and link, then connect Gmail and send a test booking mail.

## Gmail sending (host mailbox)

A host can send booking mail from their own Gmail address instead of the site's default account.

How it works:

1. An admin saves the Google client (Integrations, Google card). That also creates the Connected App
   "Benchpress Scheduler Gmail" (scope `https://mail.google.com/`). Register its callback address with the Google
   client; the Google card lists it.
2. The host opens Integrations and presses "Send from my Gmail" on their Google card. The page sends them to Google.
   Stay signed in while connecting. Settings, "My mailbox" shows the result.
3. Google returns the browser through Frappe's Connected App callback to `/scheduler/integrations?gmail=1`. That page
   then calls `finish_gmail_connect`: the server reads the address from Gmail `users/me/profile`. The address is never
   taken from the browser.
4. The server creates an Email Account for that address (OAuth, `smtp.gmail.com:587`, outgoing only, not the default).
5. Mail for that host is sent From the host when the Gmail address equals the host's login email. Otherwise it is sent
   from the default account with the host's name and Reply-To the host. "Disconnect" removes the Email Account and its token.

### Unverified: live OAuth SMTP send

Not tested against a real Google account. What is tested (no network, recorded Gmail profile): the Connected App
reuse, the consent URL, the address read, the Email Account created, the queued mail's From, and disconnect.
What is not verified and needs a real Google account and keys:

- Google accepting the scope `https://mail.google.com/` for an unverified app (restricted scope; Google may show a
  warning screen or require app verification for use outside test users).
- Frappe's SMTP login with the OAuth access token (XOAUTH2) against `smtp.gmail.com`, including token refresh.
- Google accepting `scheduler.localhost` as a redirect address.

Until an admin saves the Google keys the Google card says "Not configured", and mail goes from the default account.

## 3. Where the keys go, and where they must not

- Google: Integrations page, Google card (client id, client secret). Stored in Frappe's Google Settings.
- Never put keys in the repo, in `site_config.json` examples, or in webhook settings. Tokens are issued per host at connect time.
- To revoke, press Disconnect on the card, then remove the app in the provider's console.

## 4. Unverified until a live run

The adapters are built and tested against documented responses. Still to check with real keys:

- Google accepting `scheduler.localhost` as a redirect host (a public HTTPS test address may be needed), Google
  accepting the restricted Gmail scope for an unverified app, and the SMTP login with the OAuth token.
- The Gmail connect flow, once the known gap under "Gmail sending" is fixed.
- Quotas, consent-screen verification and any provider review are yours to complete.

The Google cards always carry the line "Not yet tested with a real Google account.".
