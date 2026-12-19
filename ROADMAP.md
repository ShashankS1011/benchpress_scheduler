# What's next for Benchpress Scheduler

Benchpress Scheduler is becoming the open-source booking app for teams. It runs on your own Frappe site, next to the
rest of your business data, with no price per host. Team scheduling already works: round robin, load balancing,
assignment rules, collective meetings, group sessions with seats, team managers and reports. Hosted tools often keep
single sign-on, custom domains and routing forms for paid plans
([Calendly pricing](https://calendly.com/pricing), [Zoho Bookings plans](https://www.zoho.com/bookings/plan-comparison.html)).
Here, every feature is in the one free app, under the AGPL-3.0, and routing forms are on the way. Next, we want the project to be easy to install, trust and
join. Then we will reach invitees in their own language and on more channels, and connect to the calendars, video
tools and Frappe apps teams already use.

**Our promise.** Benchpress Scheduler stays fully open under the AGPL-3.0. Team scheduling, and every other feature,
will never move to a closed or paid edition. We earn from hosting and support, not from features we hold back.

This page has no dates. It says what we are working on, what comes after that, and what we will not build. For what
already shipped, see the [changelog](CHANGELOG.md).

## Now

We are working on these for the 1.0 release.

- **[Install the current release](https://github.com/Venkateshvenki404224/benchpress_scheduler/issues/24).** `main` always holds the latest release, and the release workflow moves it; work
  happens on `develop`. The install command in the README gives you that release, every doc names the right branch,
  and questions and security reports go to project addresses, not a personal inbox.
- **[An open project](https://github.com/Venkateshvenki404224/benchpress_scheduler/issues/25).** A contributing guide, a code of conduct, a security policy, issue forms and Discussions.
  Contributions are signed off under the [Developer Certificate of Origin](https://developercertificate.org/), with
  no contributor licence agreement. Starter issues marked `good first issue` that each say which file to open first.
  A public board for this roadmap.
- **[Docs written for self-hosters](https://github.com/Venkateshvenki404224/benchpress_scheduler/issues/26).** On your own site, your site administrator (System Manager) sets things up, and
  the docs say so. The "Powered by Benchpress Scheduler" line in the app follows the same switch as the emails: on by
  default, and you can turn it off. We ask you to keep it if the app is useful to you.
- **[The app in your language](https://github.com/Venkateshvenki404224/benchpress_scheduler/issues/27).** The host app and the booking pages show Frappe's translations. Anyone can translate
  through Crowdin without opening a pull request. We launch with at least three languages besides English.
- **[Privacy requests for invitees](https://github.com/Venkateshvenki404224/benchpress_scheduler/issues/28).** An invitee can ask for a copy of their bookings, or for them to be deleted, through
  Frappe's own personal data requests, even though they have no account on your site. You can also set how long
  past bookings are kept. A privacy guide for self-hosting covers GDPR and HIPAA. It is a guide, not legal advice.
- **[Connect your AI assistant (beta)](https://github.com/Venkateshvenki404224/benchpress_scheduler/issues/29).** A host can connect an AI assistant through Frappe's built-in MCP server and
  ask it about their bookings, or have it change their own event types and hours, with the same permissions they
  have in the app. It needs Frappe 16.62 or later. Booking, moving or cancelling meetings from an assistant comes
  later.
- **[A published API with a stability promise](https://github.com/Venkateshvenki404224/benchpress_scheduler/issues/30).** An API reference and an OpenAPI file, generated from the tests on
  every change, so they cannot drift. A written rule for which methods and webhook payloads stay stable from 1.0.
- **[Try it, then install it in one click](https://github.com/Venkateshvenki404224/benchpress_scheduler/issues/31).** A public demo site that resets every night, so you can click around before
  you install. A listing on the Frappe Cloud Marketplace, our first way to get a hosted site.

## Next

After 1.0, roughly in this order.

- **[Bookings in your Frappe CRM pipeline](https://github.com/Venkateshvenki404224/benchpress_scheduler/issues/58).** When Frappe CRM is installed on the same site, each booking finds or
  creates the lead or deal, adds a note with the answers, and links the meeting. Reps book from the lead page.
  Statuses can move when a meeting is booked, missed or held. Nothing a visitor types changes an existing record.
- **[Booking pages and emails in the invitee's language](https://github.com/Venkateshvenki404224/benchpress_scheduler/issues/32).** Invitees see the booking page and get their emails in their
  own language, whatever language the site uses.
- **[SMS confirmations and reminders](https://github.com/Venkateshvenki404224/benchpress_scheduler/issues/33).** Text invitees through the SMS gateway your Frappe site already uses. You pay
  your gateway, not us.
- **[Integrations as plug-ins](https://github.com/Venkateshvenki404224/benchpress_scheduler/issues/34).** A Frappe app can add a calendar, video or CRM integration without forking Benchpress
  Scheduler, with a guide on how to write one.
- **[Zoom meeting links](https://github.com/Venkateshvenki404224/benchpress_scheduler/issues/35).** Each booking gets its own Zoom link, made in the host's Zoom account.
- **[Zoho Calendar, Meeting and CRM](https://github.com/Venkateshvenki404224/benchpress_scheduler/issues/36).** The work exists, but has not been tested against a live Zoho account. It comes
  back as a plug-in once it has been.
- **[Microsoft 365 and Outlook calendars, then Teams links](https://github.com/Venkateshvenki404224/benchpress_scheduler/issues/37).** Your Outlook busy times block slots, and bookings land in
  your Outlook calendar, with a Teams link if you want one. You can already sign in with Microsoft 365 and send mail
  through it, and invitees get an invitation that Outlook accepts.
- **[Automation basics](https://github.com/Venkateshvenki404224/benchpress_scheduler/issues/38).** Webhooks for requests, declines, no-shows and finished meetings. A follow-up email with a
  rebook link when someone misses a meeting. Booking emails you can reword, and a thank-you email after the meeting.
- **[Routing forms](https://github.com/Venkateshvenki404224/benchpress_scheduler/issues/39).** Ask a couple of questions before the calendar, then send the visitor to the right event type, the
  right team, or a page of your own.
- **[Step-by-step setup guides](https://github.com/Venkateshvenki404224/benchpress_scheduler/issues/40).** Your own booking domain. Single sign-on with Okta, Microsoft Entra ID, Keycloak or
  LDAP, with new sign-ins set up as hosts. Connecting bookings to n8n and Make.
- **[Personal API keys and booking sources](https://github.com/Venkateshvenki404224/benchpress_scheduler/issues/41).** Hosts make their own API keys to script their bookings. Reports show
  which campaign (UTM tags) brought each booking.
- **[A better home for contributors](https://github.com/Venkateshvenki404224/benchpress_scheduler/issues/42).** A docs site built from the repo, so the docs take pull requests. Pre-commit
  checks, dependency updates and code scanning. Releases published automatically.

## Later

We want these. Any of them can move up when Next has room, when many people ask, or when someone offers to build it.

- **Payments.** Take payment when someone books, with Stripe Checkout and a refund when they cancel. Then other
  gateways from Frappe's payments app, such as Razorpay. Then deposits and late-cancel fees.
- **Workflows.** "After a booking, do this, wait, then do that", built on Frappe's Automation Flow.
- **More from your AI assistant.** Book, move and cancel meetings from an assistant. A short brief before each meeting
  from the invitee's answers, using your own AI provider key.
- **WhatsApp** confirmations and reminders, through Frappe's WhatsApp app.
- **More with Frappe CRM.** A known lead or customer is booked with its owner. A new lead gets a booking link at
  once, and its owner hears if no one books. Reports from booking to won deal, by campaign. Our booking events in
  Frappe's automation flows. The lead's stage and notes on the booking, for the host.
- **Frappe apps working together.** Leave and holidays from Frappe HR block your slots. Agents send a booking link
  from a Helpdesk ticket. Bookings link to the ERPNext customer, and a paid booking makes a sales invoice. Each one
  works only when that app is installed, and none is required.
- **One page per invitee** with all their past bookings, kept on Frappe's contacts.
- **On the booking page.** Links that work once. Proposing a few times for the invitee to pick from. Several lengths
  on one event type. Invitees bringing a guest. Times on the hour only. Sending invitees to your own page after
  they book. Right-to-left languages. A waitlist for full sessions. Recurring bookings. Round robin with weights.
- **Trust.** One page for admins showing who changed what, and an accessibility conformance report built from the
  checks we already run.
- **Project.** A one-command Docker try-out. A short note on how decisions are made and how contributions are signed
  off. A branch for Frappe 16 once Frappe 17 is close.
- **With a sponsor or a contributor.** iCloud, Fastmail and Nextcloud calendars (CalDAV). SAML sign-in. Booking rooms
  and equipment. Choosing a branch or location. Showing invitees their own busy times. Push notifications to hosts.
  Interview scheduling in Frappe HR. A Raven message when someone books.

## Not planned

We say no to these so we can do the rest well. If you have a strong case, open a discussion.

- **Several workspaces on one site.** Frappe runs one site per customer on a bench. Use one site per workspace.
- **A separate domain per team on one site.** One site, one domain. The custom domain guide covers it.
- **Native phone apps.** The host app installs on your phone and desktop already. Two more codebases would slow
  everything else.
- **A browser or Gmail extension.** Store reviews and upkeep. Prefilled links and, later, single-use links do the same
  job.
- **Our own Zapier app.** Signed webhooks with n8n and Make guides cover this. We will link a community-built app.
- **Built-in HubSpot or Salesforce sync.** Use the n8n guides, or the Frappe CRM hand-off.
- **Meeting polls.** A different product. [Rallly](https://github.com/lukevella/rallly) (AGPL-3.0) does it well.
- **Packages, memberships and gift codes.** Accounting belongs in ERPNext. We will look again once payments are in use.
- **SCIM user provisioning.** Only very large teams need it. We will look again if they ask, after the single sign-on
  guides.
- **An AI chat that books on the booking page.** The booking page is already quick, and a chat can get a booking
  wrong. Connecting your own assistant is the safer way.

## Recently shipped

From the [changelog](CHANGELOG.md):

- **0.3.2.** Installs and updates on any Frappe 16, from 16.0.0 on, and the frontend builds on any Node 24, so it works
  on a Frappe Cloud bench group that has not updated yet. CI now builds every change the way Frappe Cloud does, tests
  an upgrade from the last release, and runs every night. More security fixes that hold on every Frappe 16.
- **0.3.1.** Eleven narrated how-to videos, with a **Watch how** button in every section. A new team event type starts
  with the whole team. New hosts are asked to connect their Google Calendar. The Administrator can sign in on the
  sign-in page again.
- **0.3.0.** A new look for every screen and every booking email. Settings in one dialog. Guided tours for admins and
  hosts. Assignment rules for round robin, by event type, answer and day. The admin's set-up steps shown in order.
  Sign-in providers and the outgoing email account set up in the app. Tested with 1,000 hosts and 1,000,000 bookings.
  Every confirmed finding of the December 2026 security audit fixed, each with a test.

## Have a say

- **Ask for a feature** with the
  [feature request form](https://github.com/Venkateshvenki404224/benchpress_scheduler/issues/new?template=feature_request.yml).
  Tell us the problem you have, not only the fix you have in mind.
- **Vote** with a 👍 on the issue. Please do not add "+1" comments. We sort requests by 👍, and read every one.
- **Talk it through** in [Discussions](https://github.com/Venkateshvenki404224/benchpress_scheduler/discussions):
  ideas, questions and what you have built.
- **Follow the work** on the [roadmap board](https://github.com/users/Venkateshvenki404224/projects/6): every item,
  its status (Now, Next, Later, Shipped, Not planned), theme, area and size.
- **Help build it.** Issues marked
  [`good first issue`](https://github.com/Venkateshvenki404224/benchpress_scheduler/labels/good%20first%20issue) and
  [`help wanted`](https://github.com/Venkateshvenki404224/benchpress_scheduler/labels/help%20wanted) are ready to pick
  up. [Development](docs/DEVELOPMENT.md) shows how to set up a bench and run the tests.
- **Report a security problem privately**, never in a public issue. See [Security](README.md#security).

## How this roadmap works

- We update this page with every release, and whenever an item moves.
- There are no dates. An item is a plan, not a promise, until it ships.
- Now holds at most eight items. Something leaves Now before something new comes in.
- Priorities change with what you tell us. 👍 votes, issues and discussions move items up or down. Votes inform the
  order; they do not decide it.
- New features ship marked **Beta** until a release passes with no reported break.
- The [changelog](CHANGELOG.md) is the record of what shipped.
