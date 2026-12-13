# Demo data

Demo data is invented and obviously fake: "Demo Co", `demo.host1@example.com` and similar. It exists to show the product and is off by default. It loads only when the site's own config has `scheduler_allow_demo` set; developer mode alone is not enough, because it is often switched on for the whole bench. Otherwise loading, resetting and removing refuse to run. Only a System Manager (or `bench execute`, which runs as Administrator) can load, reset or remove it; a Scheduler Admin cannot.

> [!WARNING]
> Load demo data only on a demo or test site. Loading, resetting and removing it also clear the Google client keys and switch off Frappe's Google Settings. Loading turns on `mute_emails` for the whole site and adds a "Demo outbox" Email Account as the default outgoing account. On a development machine you can send the demo's mail to a local [Mailpit](https://mailpit.axllent.org/) inbox instead: see "Email testing with Mailpit" in [Development](DEVELOPMENT.md).

Load it (safe to repeat: it replaces the demo rows and never makes a second set). The password for the demo users comes from an environment variable. It is never printed or written to a file; Frappe keeps only the usual password hash:

```bash
export SCHED_DEMO_PASSWORD='choose-a-password'
bench --site your-site.example.com set-config scheduler_allow_demo 1
bench --site your-site.example.com execute benchpress_scheduler.demo.load.run
```

This creates four demo users (`demo.admin`, `demo.host1`, `demo.host2`, `demo.host3`, all at `example.com`), one team (`demo-sales`), five event types, four schedules, a handful of upcoming bookings (a pending request, a webinar with three seats) and **about 70 invented past bookings over the last 90 days** so Reports has something to show: weekdays at realistic hours, a gentle upward trend, about 10 percent cancelled with a reason, about 6 percent marked as no-shows, and webinar sessions with several seats. The history follows the same pattern on every load, dated back from the day you load it. The load also adds a webhook subscription: on a test site that allows local receivers (`developer_mode` and `scheduler_allow_local_webhooks` both set, see WEBHOOKS.md), an active one to `http://127.0.0.1:8099/hook` for `examples/webhook_receiver.py` (its secret is written to `/tmp/sched-demo-webhook.secret` on the bench machine); elsewhere, where http and local addresses are refused, a switched-off placeholder for `https://hooks.example.invalid/benchpress` that you replace with your own receiver. It also adds the "Demo outbox" email account, and turns on `mute_emails` and `scheduler_demo_mode` in that site's config, so no mail leaves the site and no mail or webhook job is queued by the load.

Booking links after loading (use your own host name):

| Link | What it is |
|---|---|
| `/book/h/demo-host1/intro-call` | one-on-one |
| `/book/t/demo-sales/support-call` | team, round robin |
| `/book/t/demo-sales/team-interview` | team, collective |
| `/book/h/demo-host1/product-webinar` | group event with seats |
| `/book/h/demo-host2/strategy-consult` | one-on-one, host confirms each request |

If a load or reset fails part way (for example the password variable is missing), it puts `mute_emails` and `scheduler_demo_mode` back as they were, removes the "Demo outbox" account if the load added it, and leaves the Google keys alone: they are cleared only after a load has succeeded. A missing password is caught before anything changes.

Reset to the starting state (rebuilds the demo bookings relative to today): sign in as a System Manager, open **Workspace**, and press Reset in the demo panel. The panel and the Reset button work only on a site that has both `scheduler_allow_demo` and `scheduler_demo_mode` (the second is set by the first load), so a reset can never run from the browser on a real site. From the command line:

```bash
bench --site your-site.example.com execute benchpress_scheduler.demo.load.reset
```

Remove demo data completely (the demo rows including the past history, the demo users, the "Demo outbox" account, the two site-config keys `mute_emails` and `scheduler_demo_mode`, and the webhook secret file; no demo `@example.com` row is left). It refuses to run inside a web request, so it is command line only:

```bash
bench --site your-site.example.com execute benchpress_scheduler.demo.load.remove
```

Everything the loader makes carries `is_demo = 1`. Your own event types, hosts and bookings are not touched, except that load, reset and remove also delete any booking whose invitee matches `demo.%@example.com` or that has a demo host, any event type owned by a demo host or team and its bookings, the jobs of those bookings, and the demo users' calendar connections. The Google keys are cleared as described in the warning above.

The demo users' faces are [DiceBear](https://www.dicebear.com/) "notionists" avatars by [Zoish](https://heyzoish.gumroad.com/l/notionists), CC0 1.0 (public domain), made with `@dicebear/core` 9.4.3 and kept in `benchpress_scheduler/public/demo/demo-avatar-1..4` (PNG and SVG). Nothing is loaded from DiceBear at run time.
