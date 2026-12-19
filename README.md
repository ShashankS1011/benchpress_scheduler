<div align="center">

<img src=".github/logo.svg" alt="Benchpress Scheduler logo" width="80" />
<h1>Benchpress Scheduler</h1>

<p><strong>Self-hosted scheduling for teams. Booking links, team round robin, reminders and reports, on your own Frappe site.</strong></p>

<a href="https://github.com/Venkateshvenki404224/benchpress"><img src=".github/built-for-benchpress.png" alt="Built for Benchpress" height="28" /></a>

<p>
  <a href="https://github.com/Venkateshvenki404224/benchpress_scheduler/wiki"><strong>User guide</strong></a> ·
  <a href="https://github.com/Venkateshvenki404224/benchpress_scheduler/wiki/Getting-started"><strong>Getting started</strong></a> ·
  <a href="#watch-how-it-works"><strong>Watch how</strong></a> ·
  <a href="#installation">Installation</a> ·
  <a href="#features">Features</a> ·
  <a href="#documentation">Documentation</a> ·
  <a href="ROADMAP.md">Roadmap</a>
</p>

<img width="1400" alt="Benchpress Scheduler: the host dashboard on a laptop and the booking page on a phone" src=".github/screenshots/hero.png">

</div>

## Overview

<p>
  <a href="https://github.com/Venkateshvenki404224/benchpress_scheduler/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/Venkateshvenki404224/benchpress_scheduler/actions/workflows/ci.yml/badge.svg"></a>
  <a href="https://github.com/Venkateshvenki404224/benchpress_scheduler/releases"><img alt="Release" src="https://img.shields.io/github/v/release/Venkateshvenki404224/benchpress_scheduler?color=0F8C80"></a>
  <a href="LICENSE"><img alt="License: AGPL-3.0" src="https://img.shields.io/badge/license-AGPL--3.0-blue"></a>
  <a href="https://github.com/frappe/frappe/tree/version-16"><img alt="Frappe v16" src="https://img.shields.io/badge/Frappe-v16-0089FF"></a>
  <a href="#security"><img alt="Security audit: cloudflare/security-audit-skill, December 2026" src="https://img.shields.io/badge/security%20audit-security--audit--skill%20%C2%B7%20Dec%202026-F38020"></a>
</p>

Benchpress Scheduler is a booking product built on the [Frappe Framework](https://github.com/frappe/frappe). Hosts and teams publish meeting types, set their hours and share a link. Customers pick a time on a clean, branded page without an account, and get a confirmation with a calendar invite, a video link and links to reschedule or cancel.

Your bookings, your brand and your customer data stay on your own site, next to the rest of your business data. Hosts never see Frappe's Desk: the app lives at `/scheduler` and the booking pages at `/book`.

## Watch how it works

Four short narrated videos cover what most teams use every day. Each one is the real app, with captions, from the first click to the result.

### 1. How it all works · 1:20

From the admin's first step to a customer's booking: invite the team, each host connects their Google Calendar in one click, the manager creates a round robin event type, and a customer books on the team's link without an account. The booking lands with the next free host and shows why: assigned by round robin.

https://github.com/user-attachments/assets/8a3c919f-4a1b-48be-9486-7d819aec78e7

### 2. Create a team · 0:58

A team lets several people share one booking link. Invite the hosts in Settings › People, press **New team**, add the members and turn on **Manager** for the person who runs the team's event types.

https://github.com/user-attachments/assets/e789725f-2ae3-4904-8240-cbe62fe31af4

### 3. Set up round robin · 1:08

One link for the whole team, and every booking goes to the next free person. Start from the Sales demo template, choose **Round robin**, and every member of the team is already a host. Pick how the host is chosen: **Round robin** takes turns, **Load balancing** picks whoever has the fewest upcoming meetings.

https://github.com/user-attachments/assets/de12fc80-7d80-46af-9d7c-a7c152f1d1aa

### 4. Availability · 1:23

When people can book you. Set your time zone and weekly hours, split a day around lunch, copy hours to other days, close a holiday with a date override, and keep a second schedule (such as weekend support) that an event type can follow. Invitees always see your hours in their own time zone.

https://github.com/user-attachments/assets/f97445cc-1df6-4195-b264-e5ee5aa29c5e

<details>
<summary><strong>More walkthroughs</strong>: your dashboard, event types step by step, bookings</summary>

### Your dashboard · 1:06

Meetings held, Next bookings, the Get ready checklist, Your links, and the guided tour.

https://github.com/user-attachments/assets/f32e2e0e-9a74-4bdb-8e63-29b6df3a98f4

### Event types, step by step · 2:40

Me or a team; the four kinds (one-on-one, group, round robin, collective); title, link, length and colour; schedules, notice, booking window, buffers and limits; location; questions.

https://github.com/user-attachments/assets/ddc1e7a5-1b74-4eaf-92f7-08e29a7376f2

### Bookings · 1:14

Upcoming, Pending, Past and Cancelled; filters and search; the booking sheet with answers, integrations and history; reschedule, cancel, accept and decline.

https://github.com/user-attachments/assets/8c0b1027-6340-4134-875a-340534b6324c

</details>

Every section of the app has a **Watch how** button that plays its video. All eleven videos, including share and embed, teams, reports and settings, are listed in [How-to videos](docs/VIDEOS.md).

## Features

<table>
  <tr>
    <td width="50%" valign="top">
      <h4>Booking links in one click</h4>
      Every meeting type gets its own link and a live preview. Links can carry the customer's name and email, so the form is already filled in.
    </td>
    <td width="50%" valign="top">
      <h4>Built for teams</h4>
      Round robin and load balancing across up to 50 hosts, with assignment rules that send a booking to the right hosts by meeting type, the customer's answer or the day. Collective meetings with several hosts, and group sessions with seats. Team managers see their team's bookings and counts.
    </td>
  </tr>
  <tr>
    <td valign="top">
      <h4>Your brand</h4>
      Your name, logo, colours and email footer on the app and on every booking page. Dark by default, with a light theme for those who prefer it.
    </td>
    <td valign="top">
      <h4>Meet anywhere</h4>
      Google Meet, Jitsi, your own video link, phone or in person.
    </td>
  </tr>
  <tr>
    <td valign="top">
      <h4>Calendars and webhooks</h4>
      Google Calendar, Meet and Gmail: busy times are blocked, bookings land in the host's calendar and mail can go from the host's own address. Signed webhooks for anything else.
    </td>
    <td valign="top">
      <h4>Reports</h4>
      Bookings over time, by meeting type and by host, cancellations, no-shows and the busiest hours, with CSV export.
    </td>
  </tr>
  <tr>
    <td valign="top">
      <h4>Set up in one place</h4>
      Settings opens from your name in the corner: your profile, and for admins the workspace defaults, branding, email, people, assignment rules, calendars and apps, and the activity log. Site administrators with the **System Manager** role also get System: the bot check, the Jitsi server, request expiry, who is a Scheduler admin, sign-up and the product page. The dashboard lists the admin's set-up steps in order.
    </td>
    <td valign="top">
      <h4>A guided start</h4>
      <strong>Getting started</strong> walks admins and hosts through the app, step by step, pointing at each part of the screen. Hosts create their first meeting type during the tour.
    </td>
  </tr>
  <tr>
    <td valign="top">
      <h4>Book anywhere</h4>
      Share the link, or put the booking page on your website: inline, as a pop-up, or as a floating button.
    </td>
    <td valign="top">
      <h4>Desktop and phone app</h4>
      The host app installs as a desktop or phone app and has a place on the Frappe apps screen.
    </td>
  </tr>
  <tr>
    <td valign="top">
      <h4>Your own sign-in</h4>
      Sign in, create an account, reset a password and set a password from an invitation, all on pages in your brand. Sign-in providers Frappe supports (Google, GitHub, Office 365, Keycloak and others) show their buttons there once a System Manager turns them on in Settings › Sign-in. Welcome, reset and sign-in-link emails use the same look as the booking emails.
    </td>
    <td valign="top">
      <h4>Built to scale</h4>
      Tested with 1,000 hosts and 1,000,000 bookings: booking lists, dashboards and free times stay well under a second, and simultaneous bookings never double-book a host. See <a href="docs/SCALE.md">Scale</a>.
    </td>
  </tr>
</table>

### Screenshots

<table>
  <tr>
    <td><img alt="The host dashboard" src=".github/screenshots/dashboard.png"></td>
    <td><img alt="The public booking page" src=".github/screenshots/booking-page.png"></td>
  </tr>
  <tr>
    <td><img alt="The meeting type editor with a live preview" src=".github/screenshots/event-type-editor.png"></td>
    <td><img alt="Reports" src=".github/screenshots/reports.png"></td>
  </tr>
</table>

<details>
<summary>More screenshots</summary>
<br>
<table>
  <tr>
    <td><img alt="Weekly availability" src=".github/screenshots/availability.png"></td>
    <td><img alt="Bookings with the booking drawer" src=".github/screenshots/bookings.png"></td>
  </tr>
  <tr>
    <td><img alt="A team with round robin counts" src=".github/screenshots/teams.png"></td>
    <td><img alt="Branding with a live preview, in the Settings dialog" src=".github/screenshots/branding.png"></td>
  </tr>
  <tr>
    <td><img alt="Getting started: the host tour pointing at New event type" src=".github/screenshots/tour.png"></td>
    <td><img alt="Calendars and apps in the Settings dialog" src=".github/screenshots/integrations.png"></td>
  </tr>
  <tr>
    <td><img alt="The booking page embedded on a customer website" src=".github/screenshots/embed.png"></td>
    <td><img alt="Meeting types" src=".github/screenshots/event-types.png"></td>
  </tr>
</table>
<p align="center">
  <img width="300" alt="The booking page on a phone" src=".github/screenshots/booking-page-phone.png">
  &nbsp;&nbsp;
  <img width="300" alt="The confirmation on a phone" src=".github/screenshots/confirmation-phone.png">
</p>
</details>

All screenshots show invented demo data, in the default dark theme.

## Documentation

| | |
|---|---|
| **[User guide](https://github.com/Venkateshvenki404224/benchpress_scheduler/wiki)** | Step-by-step pages with annotated screenshots, for admins, hosts, team managers and customers |
| **[How-to videos](docs/VIDEOS.md)** | Eleven narrated, captioned walkthroughs, one for every section: dashboard, event types, round robin, share and embed, bookings, availability, teams, reports, settings and installing the app. Also behind the **Watch how** button on every page |
| **[Getting started](https://github.com/Venkateshvenki404224/benchpress_scheduler/wiki/Getting-started)** | Sign in, find your way around, and get ready in five steps |
| [First week as the admin](https://github.com/Venkateshvenki404224/benchpress_scheduler/wiki/Your-first-week-as-the-workspace-admin) | The order to set a workspace up: brand, defaults, people, hours |
| [Integrations](docs/INTEGRATIONS.md) | Google setup, redirect addresses and scopes |
| [Assignment rules](docs/ASSIGNMENT-RULES.md) | Who gets a round robin meeting: Round Robin and Load Balancing, rules by meeting type, answer and day |
| [Webhooks](docs/WEBHOOKS.md) · [Embedding](docs/EMBED.md) | Payloads, signatures, retries; the embed snippet |
| [Running in production](docs/OPERATIONS.md) | The production checklist, monitoring, backups, upgrading, rate limits |
| [Scale](docs/SCALE.md) | How it was tested with 1,000,000 bookings, the numbers, and the limits |
| [Changelog](CHANGELOG.md) | What changed in each version, with upgrade notes |
| [Roadmap](ROADMAP.md) | What we build now, next and later, what we will not build, and how to ask for a feature |
| [Development](docs/DEVELOPMENT.md) · [Demo data](docs/DEMO-DATA.md) | Local setup, tests, architecture, roles, email testing with Mailpit; the invented demo workspace |
| [UI standards](docs/UI-STANDARDS.md) | Every interface and email rule with its source link and the check that enforces it; how to add a component |

## Installation

Runs on **any Frappe 16** bench, from 16.0.0 to the latest version-16 (Python 3.14, MariaDB 11.8, Node 24). Where a later Frappe 16 brought a built-in the app uses, `benchpress_scheduler/compat.py` uses it, and gives an older 16 the same behaviour; CI runs the server tests on 16.0.0 and on the latest version-16, an upgrade from the last release with `bench migrate`, and Frappe Cloud's own pre-build checks and build on Node 24.0.0 and on Frappe Cloud's Node for a new Version 16 bench group ([Development › CI](docs/DEVELOPMENT.md#ci-and-what-frappe-cloud-checks)). One difference shows: before Frappe 16.50, Frappe's own account emails (welcome, password reset, invitation, sign-in link) keep Frappe's standard frame around the Scheduler content. No ERPNext needed. The range is declared in `pyproject.toml` (`[tool.bench.frappe-dependencies]`, which bench checks) and repeated as `required_frappe_version` in `hooks.py`.

```bash
bench get-app https://github.com/Venkateshvenki404224/benchpress_scheduler --branch main
bench --site your-site.example.com install-app benchpress_scheduler
bench --site your-site.example.com migrate
```

Then:

1. As a System Manager, add the first admin in **Settings › System › Scheduler admins** (their email, and a name if they have no account yet; a new account gets an email to set a password). They sign in at `/login` and land on `/scheduler`. Settings › System is for System Managers only: it also holds the bot check, the Jitsi server and how long an unanswered request stays open. The two switches for sign-up and the product page at the site address are Frappe's Website Settings, so they need the Website Manager role too.
2. The System Manager and the admin do the five steps in [Set up as an administrator first](#set-up-as-an-administrator-first), in that order. The admin then follows the [user guide](https://github.com/Venkateshvenki404224/benchpress_scheduler/wiki/Your-first-week-as-the-workspace-admin).

Before going live, set the site's public address (`host_name`), outgoing mail, at least two workers and the scheduler: [Running in production](docs/OPERATIONS.md) has the checklist, and how to back up and upgrade. `bench get-app` and `bench update` build the frontend for you (`bench build`), with the Node and Yarn every bench has. Changes between versions are in the [changelog](CHANGELOG.md). To try it with an invented demo workspace, see [Demo data](docs/DEMO-DATA.md).

### Compatibility

| Benchpress Scheduler | Frappe | Python | MariaDB | Node (build only) |
| :-- | :-- | :-- | :-- | :-- |
| `main` | version-16, any (16.0.0 or later) | 3.14 | 11.8 | 24.0 or later |
| `0.3.2` | version-16, any (16.0.0 or later) | 3.14 | 11.8 | 24.0 or later |
| `0.3.1` | version-16, 16.61 or later | 3.14 | 11.8 | 24.15 or later |
| `0.3.0` | version-16, 16.61 or later | 3.14 | 11.8 | 24.15 or later |
| `0.2.1` | version-16, 16.53 or later | 3.14 | 11.8 | 24 |
| `0.2.0` | version-16, 16.53 or later | 3.14 | 11.8 | 24 |
| `0.1.0` | version-16 | 3.14 | 11.8 | 24 |

## Set up as an administrator first

Once a System Manager has given the first admin the **Scheduler Admin** role (Installation, step 1), the workspace needs five steps, three of them required, before hosts can take bookings. Do them first, in this order. Hosts can then do theirs. An admin's dashboard lists the same steps under **Set up the workspace**. While a step is not done, a host's dashboard says what is missing and what to ask for, for example "Waiting for a Scheduler admin in your workspace to set up email." It never names an admin. On a self-hosted site, those System Manager steps belong to your site administrator. If someone else manages the site, ask whoever holds the System Manager role there.

| Step | Who | Required | What hosts see until it is done |
| :-- | :-- | :-- | :-- |
| 1. Outgoing email account | System Manager (Settings › Email: address, sender name, mail server and password; **Save and check** signs in to the server, then **Send test email**) | Yes | "Waiting for your admin": no confirmations, reminders or invitations are sent. People can still book, and the emails that wait go out once email works. |
| 2. Google keys | System Manager (Settings › Calendars and apps) | No | Google shows Not configured, so hosts cannot connect their Google calendars. Jitsi video links work without keys. |
| 3. Branding: name, logo, colour | Scheduler Admin (Settings › Branding) | Yes | Booking pages and emails show the default name, Benchpress Scheduler, and the default colour. |
| 4. People: invite hosts | Scheduler Admin (Settings › People) | Yes | Nobody can be booked. Each person you invite gets an email to set a password. |
| 5. Teams | Scheduler Admin (Teams) | No | Only one-on-one and group event types. Round robin and collective event types need a team. |

Then each host signs in from their invitation email and does their own steps, listed under **Get ready** on their dashboard: their profile (name, photo and time zone, in Settings › Profile), their weekly hours (Availability), their calendar (Settings › Calendars and apps, once step 2 is done), an event type (Event types), and sharing their link. People book on that link without signing in. An admin who takes bookings too uses **Make me a host** in Settings › Profile, then does the same steps. **Getting started**, at the foot of the side menu, offers a guided tour of all of this: the admin tour and the host tour.

For round robin team meetings, an admin can add **assignment rules** (Settings › Assignment rules, in the Workspace admin group; the admin tour stops there after Calendars and apps). This step is optional: without rules, each round robin event type picks from its own rotating hosts.

- **What a rule is.** A rule sends round robin bookings to hosts you choose. It names one or more round robin event types and, if you want, one booking question and the answers that fit, for example "Which product is this about?" is Hardware. It has its own list of hosts, a way of picking from them and a priority.
- **How a host is picked.** **Round robin:** the hosts take turns in the order of the list. **Load balancing:** the free host with the fewest upcoming meetings, counting all their event types, gets it; the list order breaks ties. Either way, only a host who is free at the time the invitee picked can get the meeting. A busy host is skipped.
- **Which rule.** When someone books, the rules are checked from the highest priority down (rules with the same number go in name order). The first rule that fits the event type, the day and the answer, and has a host free at that time, picks the host. A rule that is switched off is skipped.
- **Fallback.** If a rule does not fit, or none of its hosts is free, the next rule is tried. After the last rule the event type picks from its own rotating hosts, by its own method (Team tab, "How the host is picked"). So a booking always gets a host while any rotating host is free at that time.
- **Days.** A rule can work on some weekdays only. The day is the day of the meeting, in the workspace time zone (Settings › Workspace), not the day the booking is made. No days picked means every day.
- **What stays the same.** The times invitees see do not change: a time shows when every fixed host and at least one rotating host is free. A reschedule keeps the same host when they are free at the new time. The booking sheet shows what assigned the host ("Assigned by"). Hosts and team managers see that rules exist on the Team tab, with "A Scheduler admin in your workspace sets them up."
- **Try it with the demo data.** The demo has one rule, **Hardware questions**: Support call bookings that answer "Which product is this about?" with Hardware go to Priya Nair, then Lena Hoffmann, in turn. Right after `demo.load.reset` no booking shows "Assigned by" (the seeded history was not picked by a rule), so book first: open `/book/t/demo-sales/support-call` signed out, pick a weekday time when both work (7:30 to 10:00 pm India time), answer Hardware and confirm. As demo.admin, open that booking in Bookings: "Assigned by" reads "Rule: Hardware questions" and the host is Priya Nair. Book again with Hardware: it goes to Lena Hoffmann. A Software booking reads "Round robin" (the event type's own turn).

More detail: [Assignment rules](docs/ASSIGNMENT-RULES.md).

A small **"Powered by Benchpress Scheduler"** credit shows on booking pages, embeds, sign-in pages, inside the app and in emails. It is on by default and follows the **Show Powered by on booking pages** switch in **Scheduler Settings** in Desk (at `/app/scheduler-settings`), so a self-hosted workspace can turn it off there. There is no switch inside the Benchpress app yet. If you can, please keep it on: it helps other teams find the project.

## Integrations

| Integration | Needs keys | Status |
|---|---|---|
| Jitsi, custom video link, phone, in person | no | ready |
| Signed webhooks | no | ready, with retries and a delivery log |
| Google Calendar, Meet, Gmail | your Google OAuth client | ready to connect |

> [!NOTE]
> The Google integration is built from Google's API documentation and checked against its documented responses. Benchpress makes the first connection together with each client. Details: [docs/INTEGRATIONS.md](docs/INTEGRATIONS.md).

## What's next

Now, for 1.0: an install command that gives the current release, translations that work, privacy requests for
invitees, a published API, a public demo and a Frappe Cloud Marketplace listing. After that: bookings in your
Frappe CRM pipeline, booking pages in the invitee's language, SMS reminders, Zoom, Outlook and Teams, and routing
forms. Payments and workflows come later.
Benchpress Scheduler stays fully open: no feature will move to a closed or paid edition.

The [roadmap](ROADMAP.md) has the full list, what we will not build and why, and how to ask for a feature. Follow
the work on the [roadmap board](https://github.com/users/Venkateshvenki404224/projects/6), and vote with a 👍 on the
[issues](https://github.com/Venkateshvenki404224/benchpress_scheduler/issues?q=is%3Aissue+is%3Aopen+label%3Aroadmap) you want most.

## Security

In December 2026 the whole app was audited with Cloudflare's open-source [security-audit skill](https://github.com/cloudflare/security-audit-skill): a review of every unit of code, a second independent check of each finding, and passes across units, over the lifecycle of sessions and tokens, over every entry point, the dependencies and the git history. Findings whose deciding step lies in Frappe were checked against the Frappe 16 source and tested on a running site. Every confirmed finding is fixed, each with a regression test. The exception is three low-severity limits that come from accepting bookings without verifying the booker's email address; [Cloudflare Turnstile](docs/OPERATIONS.md) mitigates them, so turn it on in production.

The audit is a careful review of the code, not a guarantee. Please report a vulnerability privately through [GitHub's private vulnerability reporting](https://github.com/Venkateshvenki404224/benchpress_scheduler/security/advisories/new), never in a public issue.

## Contributing

Issues and pull requests are welcome. [CONTRIBUTING.md](CONTRIBUTING.md) says where questions, ideas and bugs go, how to pick a [good first issue](https://github.com/Venkateshvenki404224/benchpress_scheduler/labels/good%20first%20issue), and how to sign off commits (DCO). Everyone who takes part follows the [Code of Conduct](CODE_OF_CONDUCT.md). Every push and pull request runs [CI](.github/workflows/ci.yml): lint, the frontend unit tests, and the full Python test suite on a fresh Frappe v16 site. See [Development](docs/DEVELOPMENT.md) to set up a bench and run the tests locally.

## Support

Questions and help with set-up: [Discussions](https://github.com/Venkateshvenki404224/benchpress_scheduler/discussions/categories/q-a). Bugs and feature requests: [GitHub issues](https://github.com/Venkateshvenki404224/benchpress_scheduler/issues/new/choose). Security problems: [report them privately](https://github.com/Venkateshvenki404224/benchpress_scheduler/security/advisories/new).

## License

Copyright (C) 2026 Venkatesh.

Benchpress Scheduler is free software: you can redistribute it and/or modify it under the terms of the [GNU Affero General Public License v3.0](LICENSE). If you run a modified version on a server that others use, the AGPL requires you to offer them its source code.

<br>
<div align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset=".github/benchpress-dark.png">
    <img src=".github/benchpress-light.png" alt="Benchpress" height="28">
  </picture>
</div>
