# Integrations: setup guide

Benchpress Scheduler talks to Google (Calendar, Meet, Gmail sending) and Zoho (Calendar, Meeting, CRM). The adapters are
built and tested against documented responses (recorded fixtures and a mock server). They have not run against a real
Google or Zoho account yet. Until you add keys, the Google and Zoho cards on the Integrations page say "Not configured",
and the demo uses credential-free options only (Jitsi or a custom link, and webhooks).

Who does what: a System Manager (Benchpress staff) saves the client id and secret once per workspace (Integrations page, Google and Zoho
cards). Each host then presses "Connect" on their own card. Secrets are stored in Password fields and never shown again.
The server enforces this: saving Google or Zoho keys as a Scheduler Admin is refused ("You do not have access to this."),
and only a System Manager sees the client id and the redirect addresses on the cards.

## 1. The three redirect addresses

Register exactly these with the providers. The Integrations cards print the live values for your site; replace
`https://YOUR-SITE` below with your site's public HTTPS address (Google only accepts `http://localhost` and HTTPS hosts;
see "Unverified" for `scheduler.localhost`).

| # | Used for | Address |
|---|----------|---------|
| 1 | Google Calendar Connected App callback (Calendar and Meet) | `https://YOUR-SITE/api/method/frappe.integrations.doctype.connected_app.connected_app.callback/benchpress-scheduler-calendar` |
| 2 | Gmail Connected App callback (host mailbox) | `https://YOUR-SITE/api/method/frappe.integrations.doctype.connected_app.connected_app.callback/<connected app name>` |
| 3 | Zoho callback (CRM, Calendar, Meeting) | `https://YOUR-SITE/api/method/benchpress_scheduler.api.oauth.zoho_callback` |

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
flow has finished. Frappe's code exchange in that callback has no timeout of its own. Zoho tokens stay
on the Scheduler Connection row, because a Connected App has one fixed token address and Zoho's data centre and API
address only arrive with the sign-in.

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

How to test: press "Test" on the host's Google card (it reads the host's primary calendar), book a demo slot with
location Google Meet and check the event and link, then connect Gmail and send a test booking mail.

## 3. Zoho client

1. Open the Zoho API console for your data centre: `https://api-console.zoho.com` (.com), `https://api-console.zoho.in`
   (.in) or `https://api-console.zoho.eu` (.eu). Use the console of the data centre your Zoho account lives in.
2. Add Client, type "Server-based Applications". Client name: anything. Homepage: your site. Authorised redirect URI:
   address 3 from the table. Create, then copy the client id and client secret.
3. In Benchpress Scheduler open Integrations, Zoho card. Choose the data centre (.com, .in or .eu), paste the client id
   and secret, "Save keys". Changing client or data centre marks existing Zoho connections as needing a new sign-in
   (the card shows "Sign in again").
4. An admin presses "Connect Zoho" on the workspace Zoho card (CRM). Each host presses "Connect Zoho" on their own Zoho
   card (Calendar and Meeting).

| Scope | Connection | Why |
|-------|-----------|-----|
| `ZohoCRM.modules.leads.CREATE`, `.UPDATE` | workspace | Save the booking as a Lead (upsert by Email). |
| `ZohoCRM.modules.contacts.READ`, `.CREATE`, `.UPDATE` | workspace | Find the Contact for the invitee, create it (upsert), link it to its Account. |
| `ZohoCRM.modules.accounts.READ`, `.CREATE` | workspace | Find or create the Account (mode "Contact and Account"). Added 4 Dec 2026. |
| `ZohoSearch.securesearch.READ` | workspace | Required by Search Records (without it Zoho answers OAUTH_SCOPE_MISMATCH 401). Added 4 Dec 2026. |
| `ZohoCRM.modules.events.CREATE`, `.UPDATE` | workspace | Log the booking as a CRM Event and update it on reschedule or cancel. |
| `ZohoCRM.settings.fields.READ` | workspace | Read field definitions so the mapping only uses fields that exist. |
| `ZohoCRM.settings.modules.READ` | workspace | Check that the Leads, Contacts and Events modules are available. |
| `ZohoCRM.users.READ` | workspace | Read the owner list to assign the record. |
| `ZohoCalendar.calendar.READ` | host | List the host's calendars and choose the default one. |
| `ZohoCalendar.event.ALL` | host | Create, read, update and delete the booking event (all four are used). |
| `ZohoCalendar.freebusy.READ` | host | Read busy time for slot availability. |
| `ZohoMeeting.meeting.ALL` | host | Create and delete Zoho Meeting links. |

**Why these scopes (7 Dec 2026).** No CRM scope allows DELETE or ALL: a stolen workspace token can add and edit CRM
records but not delete them. Each narrower scope is the one Zoho documents for the call the app makes: Search Records
lists `ZohoCRM.modules.{module}.READ`, Insert Records `CREATE`, Update Records `UPDATE`, and Upsert Records `ALL`,
`WRITE` or `CREATE` (we ask for `CREATE` plus `UPDATE`, because an upsert can update the record it finds). Zoho
Calendar documents `calendar.READ` for listing calendars and `freebusy.READ` for busy time; the event calls use every
operation, so `event.ALL` stays. `ZohoMeeting.meeting.ALL` stays because Zoho does not document which narrower scope
its delete-session and `user.json` calls need. Gmail keeps `https://mail.google.com/`: mail goes out through Frappe's
Email Account over SMTP with XOAUTH2, and Google documents that IMAP, POP and SMTP access needs that scope
(https://developers.google.com/workspace/gmail/imap/xoauth2-protocol); `gmail.send` covers only the Gmail API.
Connections made before this change keep their wider grant until someone presses "Connect Zoho" again; do that once
to narrow them. The narrower CRM and Calendar scopes are unconfirmed against a live Zoho account (see the list below).

**Existing workspace connections must be signed in again** (press "Connect Zoho" on the workspace card) to get the two scopes added on 4 Dec 2026; until then the Contact search and the Account calls fail with a scope error.

### Zoho CRM settings (Integrations page, Zoho card, admins only)

Saved through `integrations.save_crm_settings`; shown even before Zoho is linked. The Event always links the person.

| Setting | Choices | Effect |
|---|---|---|
| Save new bookings as | `Lead` (default), `Contact`, `Contact and Account` | Lead: upsert the Lead by Email. Contact: upsert the Contact by Email. Contact and Account: find the Account by exact name or create it, then upsert the Contact by Email with `Account_Name: {"id": ...}`. |
| Lead source | text, up to 80 | `Lead_Source` on a new Lead. |
| Run Zoho workflow rules | on or off | `trigger: ["workflow"]` on writes. |
| When a booking is cancelled | Mark cancelled, Do nothing | Prefix the Event title with "Cancelled: " and add a note, or leave it. |

In every mode an existing Contact with that email is reused, never duplicated; in "Contact and Account" mode it is linked to the Account when it has none. The Account name is the booking's company answer (question key `company`, `company_name`, `organisation` or `organization`; add a question labelled "Company" in the event type editor), else the email domain, unless the domain is free-mail (gmail.com, googlemail.com, outlook.com, hotmail.com, live.com, yahoo.com, icloud.com, me.com, aol.com, proton.me, protonmail.com, zoho.com, zohomail.com, gmx.com, yandex.com, rediffmail.com): then the Contact has no Account. The booking's `external` keeps `zoho_account_id`, `zoho_contact_id` or `zoho_lead_id`, and `zoho_event_id`. The Event gets `Who_Id` (contact) and, with an Account, `What_Id: {"id": ...}` plus `$se_module: "Accounts"`.

### Zoho CRM: source docs

The adapter calls CRM API v7 (`/crm/v7`, set in `benchpress_scheduler/integrations/zoho_oauth.py`); the pages below are the v7 pages. Test fixtures in `benchpress_scheduler/tests/fixtures/zoho/` copy the documented response shapes.

| URL | Fact relied on |
|---|---|
| https://www.zoho.com/crm/developer/docs/api/v7/upsert-records.html | `POST /crm/v7/{module}/upsert`; body `data` (max 100), optional `duplicate_check_fields` (system-defined or unique fields only; listing `Email` checks Email first), `trigger` (`[]` skips workflows). Response `data[]` in input order with `code`, `status`, `message`, `action` (`insert` or `update`), `duplicate_field`, `details.id`. HTTP 207 for partial success. Scope `ZohoCRM.modules.{module}.{ALL, WRITE, CREATE}` or `ZohoCRM.modules.ALL`. |
| https://www.zoho.com/crm/developer/docs/api/v7/search-records.html | `GET /{module}/search?email=` searches every email field; `?criteria=((api_name:operator:value)and(...))`, `,` `(` `)` in values escaped with a backslash then URL-encoded; `equals` behaves like "contains" (so we filter to an exact name ourselves); 204 No Content can also mean the search index has not caught up after a recent write; scopes `ZohoCRM.modules.{module}.{ALL, READ}` plus `ZohoSearch.securesearch.READ`. |
| https://www.zoho.com/crm/developer/docs/api/v7/insert-records.html | Insert answer `{"data":[{"code":"SUCCESS","details":{"id":...},"message":"record added","status":"success"}]}`; lookup fields take `{"id": "<record id>"}`; Accounts: `Account_Name` mandatory (single line text); Contacts: `Last_Name` mandatory; Events: `Who_Id` `{id}`, `What_Id` `{id}` with `$se_module` (API name of the What_Id module, for example Accounts) required together with it, `Participants` `[{type: lead|contact|user|email, participant: id}]` (max 50). |

Unconfirmed until a live check with a real Zoho account, where the docs are silent or unclear:

- That Zoho accepts the per-operation CRM scopes (`READ`, `CREATE`, `UPDATE`) for these calls as its pages say. If a call answers `OAUTH_SCOPE_MISMATCH`, add that module's missing operation, not `ALL`.
- The docs page for insert shows no `Account_Name` lookup example on Contacts; `{"id": ...}` follows the generic lookup rule. The adapter checks `Account_Name` exists in `settings/fields?module=Contacts` first.
- Whether `Account_Name` works as an Accounts `duplicate_check_fields` entry. We do not rely on it: we search, then insert.
- The documented Events mandatory list includes `Remind_At`; the adapter does not send it (as before). If Zoho refuses the Event for that, add a reminder (unconfirmed).
- A Contact search right after a Contact write can return 204 (index delay); two bookings from the same new person within seconds could therefore make two Contacts or two Accounts. The per-booking ids make a retry safe; cross-booking races are not covered.
- Whether `$se_module` appears in `settings/fields`; the adapter does not check it against the field list.
- Whether the Contacts search row always carries `Account_Name` (we treat a missing or empty value as "no account").

How to test: press "Test" on the host card. It runs the live Calendar and Meeting calls and only on success
records the data centre as verified. On the workspace card it reads the CRM Leads module settings. Then book a demo
slot and check the Lead and Event in Zoho CRM and the event in Zoho Calendar.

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

## Zoho Calendar and Zoho Meeting: what it does

Each host connects their own Zoho account on the Integrations page (a System Manager first saves the Zoho client: data centre, client id, client secret). The host connection asks for `ZohoCalendar.calendar.ALL`, `ZohoCalendar.event.ALL`, `ZohoCalendar.freebusy.ALL` and `ZohoMeeting.meeting.ALL`.

What it does:

- **Calendar event.** A confirmed booking creates one event in the host's destination calendar (title, UTC start and end, a description with the invitee and the answers, the video link as location). A reschedule updates it (the adapter reads the event's etag first), a cancel deletes it. The event has no attendee list on purpose: Zoho would send its own invitation next to the Benchpress mail. The id is stored on the booking as `<calendar uid>:<event uid>`.
- **Zoho Meeting.** For an event type with location "Zoho Meeting" the organiser's account creates a meeting; its `joinLink` becomes the booking's video link and goes into the confirmation mail and the .ics. The confirmation waits up to two minutes for the link. If the meeting cannot be created the booking stays Confirmed; with "Fallback location: Jitsi" on the event type the invitee gets a Jitsi room, otherwise the mail says the link will follow and a later successful retry sends an updated invitation. Cancel deletes the meeting. A reschedule does not move the Zoho Meeting (the link keeps working; the time shown in Zoho is the old one).
- **Calendar adapter with `conference=zmeeting`.** `ZohoCalendar.create_event(..., conference="zmeeting")` asks Zoho Calendar to add the meeting link itself and returns it; no job uses it yet, the Meeting API above is the path in use.
- **Free/busy.** `ZohoCalendar.freebusy` reads busy time of the ticked calendars so those slots are removed from the booking page. **Needs live check**: the free/busy parameters and answer shape are from Zoho's documentation and have never run against a real account.

The "Test" button on the host's Zoho card is the live check. It lists the host's calendars (this also fills the calendar rows: the default calendar blocks time and receives bookings) and reads the Zoho Meeting user. Each success writes the data centre into `zoho_calendar_verified_dcs` / `zoho_meeting_verified_dcs`. Until both are set for the host's data centre the card says "Not yet tested with a real Zoho account." and, outside .com, adds that the Calendar and Meeting addresses are unconfirmed. "Zoho Meeting" stays greyed in the event type editor until the Meeting flag is set for the host's data centre. A host without a Zoho Meeting licence keeps a working Calendar connection; only the Meeting flag stays empty.

Needs live check (nothing here ran against Zoho): the `eventdata` field names and the `conference` value `zmeeting`, the answer of `conference`, the free/busy call, the Meeting session body, `user.json` giving `zsoid`/`zuid`, the delete paths, and every address outside .com (`calendar.zoho.<tld>/api/v1`, `meeting.zoho.<tld>/api/v2`; confirmed only by naming pattern for .in and .eu).

## 4. Where the keys go, and where they must not

- Google: Integrations page, Google card (client id, client secret). Stored in Frappe's Google Settings.
- Zoho: Integrations page, Zoho card (data centre, client id, client secret). Stored in Scheduler Integration Settings (the secret in a Password field).
- Never put keys in the repo, in `site_config.json` examples, or in webhook settings. Tokens are issued per host at connect time.
- To revoke, press Disconnect on the card, then remove the app in the provider's console.

## 5. Unverified until a live run

Nothing in this app has run against a real Google or Zoho account. It is built and tested against documented
responses. Needs a live run with real keys:

- Google accepting `scheduler.localhost` as a redirect host (a public HTTPS test address may be needed), Google
  accepting the restricted Gmail scope for an unverified app, and the SMTP login with the OAuth token.
- The Gmail connect flow, once the known gap under "Gmail sending" is fixed.
- Zoho: the items under "Needs live check" in the Zoho section above, plus every non-.com address.
- Zoho Meeting needs a Zoho Meeting licence on the host's account.
- Quotas, consent-screen verification and any provider review are yours to complete.

The Google cards always carry the line "Not yet tested with a real Google account.". The Zoho workspace (CRM)
card always carries "Not yet tested with a real Zoho account."; a host's Zoho card drops it only after "Test"
has passed for both Calendar and Meeting in that data centre.
