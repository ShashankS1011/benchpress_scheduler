# Security Policy

## Report a vulnerability

Please report security problems privately through
[GitHub's private vulnerability reporting](https://github.com/Venkateshvenki404224/benchpress_scheduler/security/advisories/new).
Do not open a public issue, a Discussion or a forum post about them.

A useful report says:

- which version of Benchpress Scheduler and of Frappe you ran (Desk shows both under your name › **About**, and
  `bench version` prints them);
- what an attacker can do, and as whom: a guest on a booking page, a host, a Scheduler Admin;
- the steps or the request that shows it, and what you expected instead.

We reply in the advisory, work on the fix there with you, and release it as a patch release. The advisory is then
published in this repository's [Security tab](https://github.com/Venkateshvenki404224/benchpress_scheduler/security/advisories),
and it credits you unless you ask us not to.

## Supported versions

Until 1.0, only the latest release gets security fixes. To get them, update to the latest release: `main` always holds
it (see [Branches and releases](docs/DEVELOPMENT.md#branches-and-releases)).

| Version | Supported |
| ------- | --------- |
| 0.3.x   | Yes       |
| < 0.3   | No        |

Benchpress Scheduler runs on Frappe 16. A problem in Frappe itself, not in this app, goes to Frappe: see
[frappe.io/security](https://frappe.io/security).

## What has been checked

The [Security section of the README](README.md#security) describes the December 2026 audit of the whole app, and
[THREAT-MODEL.md](THREAT-MODEL.md) lists what the app defends against and how.
