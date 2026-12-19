# Development

1. [Set up a bench](https://docs.frappe.io/framework/user/en/installation) on the `version-16` branch and run `bench start`.
2. In a new terminal, from the `frappe-bench` folder:

    ```sh
    bench get-app https://github.com/Venkateshvenki404224/benchpress_scheduler --branch develop
    bench new-site scheduler.localhost --install-app benchpress_scheduler
    bench --site scheduler.localhost set-config developer_mode 1
    bench --site scheduler.localhost set-config scheduler_allow_demo 1          # demo data and its tests
    bench --site scheduler.localhost set-config scheduler_allow_local_webhooks 1 # webhooks to 127.0.0.1 (demo, tests)
    ```

    Then open `http://scheduler.localhost:8000/login`, sign in as Administrator and go to `/scheduler`. The app does not need Frappe's setup wizard; Desk offers it to Administrator, and you can skip it.

3. Change the frontend: in `apps/benchpress_scheduler/frontend` run `yarn` once, then `yarn build` after each change. It rebuilds `benchpress_scheduler/public/frontend`, `www/scheduler.html` (the host shell) and `www/book.html` (the guest shell). Do not commit the build output: git ignores it, and `bench get-app`, `bench update` and `bench build` build it on every bench. The Vite dev server (`yarn dev`) is not wired to Frappe in this setup (no API proxy), so check changes through the bench at port 8000.
4. Run the tests on a test site, not on a site with real bookings:

    ```sh
    bench --site scheduler.localhost set-config allow_tests true
    bench --site scheduler.localhost run-tests --app benchpress_scheduler
    ```

    Frontend unit tests: `yarn test` in `frontend`.

5. Before you change a screen, a component or an email, read [UI standards](UI-STANDARDS.md): every rule with its source link, the check that enforces it, and how to add a component.

## Branches and releases

- **`main` holds the latest release.** `bench get-app ... --branch main` installs it, and a Frappe Cloud bench group
  that follows `main` gets each release and nothing in between.
- **`develop` is where work lands.** Branch from `develop` and open pull requests against it. It is the default branch
  on GitHub.
- **A release** is a `release/x.y.z` branch with the version bump and the changelog, merged into `develop`, then tagged
  `vX.Y.Z` on that merge commit. Pushing the tag runs [Move main to the release](../.github/workflows/release-main.yml),
  which fast-forwards `main` to the tag. It never rewrites `main`: if a fast-forward is impossible it stops with an
  error. To move `main` to an existing tag, run the workflow by hand from the Actions tab.
- To install one exact release, use its tag: `--branch v0.3.2`.

## CI, and what Frappe Cloud checks

CI (`.github/workflows/ci.yml`) runs on every pull request, on each push to `main` and `develop`, and every night on `develop`:

| Job | What it proves |
| :-- | :-- |
| What changed | Whether the change touches only docs: then every job below is skipped. The docs are `docs/`, the Markdown files at the root except `DESIGN.md`, `LICENSE`, the issue forms, the pull request template and the README pictures (`.github/helper/ci_scope.py`). Anything else, the nightly run and a manual run run everything |
| Lint, Frontend | Python errors (Ruff); type check, unit tests, UI kit, design and bundle checks, on the newest Node 24 |
| Frappe Cloud build (Node …) | Frappe Cloud's own pre-build checks pass, and the build bench runs succeeds, on the **lowest Node the app declares** and on **Frappe Cloud's Node for a new Version 16 bench group** |
| Server tests (Frappe v16.0.0, version-16) | The app installs and its tests pass on the first and the newest Frappe 16; every module imports |
| Upgrade from the last release | A site on the last release tag moves to this code with `bench build` and `bench migrate`, as a Frappe Cloud update does |
| Report a failed night | A red night opens or updates an issue labelled `nightly-ci` |
| CI passed | The one check branch protection requires: every job passed, or the change is docs only and the jobs were skipped. The Frappe Cloud builds are not part of it |

Frappe Cloud checks an app before it builds the bench image ([frappe/agent `builder.py`](https://github.com/frappe/agent/blob/master/agent/builder.py), `ImageBuilder._validate`): the bench's Python against `requires-python`, the bench's Node against `engines.node` of every `package.json` at the root and one folder down, and the bench's Frappe against `[tool.bench.frappe-dependencies]`. Then the build runs `yarn install --frozen-lockfile` and `yarn build` at the app root, and Yarn refuses any package in `frontend/yarn.lock` whose own `engines.node` leaves out the bench's Node. CI used to build on the newest Node 24 only, so a dependency that needs a later 24 passed CI and failed on a bench group with an earlier one (16 Dec 2026: `nopt@10.0.1` needs 24.15, the bench group had 24.12.0).

So:

- `engines.node` in `package.json` and `frontend/package.json` is one lower bound, the same in both (`>=24.0.0`, Frappe 16's own). CI builds on exactly that Node, and Frappe Cloud refuses a bench with less, with a clear message.
- Before you add or upgrade a frontend package, check its `engines.node` (`yarn info <package> engines`). If it needs a later Node than the floor, pin an older version (as `resolutions` does for `nopt`), or raise the floor in both `package.json` files on purpose and say so in the changelog: Frappe Cloud bench groups on an older Node stop building.
- Raising the Frappe range in `pyproject.toml` (and `hooks.py`) means a bench group on an older Frappe refuses the update. The preflight checks 16.0.0 on purpose; change it only together with the README's compatibility table.

Run the same checks on your machine before you push:

```sh
pip install semantic-version
python .github/helper/frappe_cloud_preflight.py matrix                  # the versions CI uses
python .github/helper/frappe_cloud_preflight.py check --node 24.12.0 --python 3.14 --frappe 16.0.0
npx -p node@24.0.0 -p yarn@1 yarn build                                 # at the app root, on a clean frontend/node_modules
```

## Architecture

-   [Frappe Framework](https://github.com/frappe/frappe) v16 for users, roles, permissions, email and background jobs. No ERPNext needed.
-   **Vue 3 with frappe-ui and Reka UI.** Reka UI is headless, so behaviour and accessibility come from it and the look is the app's own Tailwind styling. The built frontend is not kept in git: `bench build` makes it through the `package.json` at the app root (`yarn build` in `frontend/`). No CDN scripts.
-   **Two shells:** the host app at `/scheduler` and the public pages at `/book`. The embed route can only be framed by the sites you list; everything else refuses to be framed.
-   **Settings is a dialog driven by the address:** `?settings=<key>` on whatever screen is open (sections in `frontend/src/lib/settings.ts`, the dialog in `components/shell/SettingsDialog.vue`, links through `settingsTo()` in `lib/settingsLink.ts`). The old addresses (`/settings`, `/integrations`, `/people`, `/branding`, `/workspace`, `/integrations/log`) redirect to it.
-   **Product tours:** the steps are data in `frontend/src/lib/tours.ts`, progress per person in `stores/tour.ts` (this browser only), the runner in `components/tour/TourRunner.vue`, each step a `UiCoachMark`. A step points at a `data-testid`, so keep those stable.
-   **Theme:** dark by default (`stores/branding.ts` and the no-flash script in `frontend/index.html`); embeds default to light.
-   **Round robin:** `engine/assign.py` picks the host (assignment rules, then the event type's Round Robin or Load Balancing over the free rotating hosts) inside the booking lock; see [Assignment rules](ASSIGNMENT-RULES.md).
-   **Time is UTC in the database;** slots are computed in the host's zone with the IANA database, so daylight saving is handled. Double bookings are prevented with locks and a database backstop.
-   **Private by default:** secrets live in Password fields, webhooks are signed, rate limits and a signed form stamp guard every public method, and the app loads no scripts from outside (unless a System Manager turns on the optional Cloudflare Turnstile bot check, see OPERATIONS.md).
-   **Tests:** the Python suite (`benchpress_scheduler/tests`) covers the engine, API, permissions, integrations and demo loader, and Vitest covers frontend units. The browser end-to-end specs (Playwright: host app, guest pages, phone widths, embed, the full demo story) are kept outside this repository.


## Email testing with Mailpit

[Mailpit](https://mailpit.axllent.org/) catches every email the demo site sends, so you can read them in a web inbox,
check how their HTML holds up across email clients and click their links. Nothing leaves your machine.

1. Run Mailpit on the bench's Docker network (web inbox on <http://127.0.0.1:8025>, SMTP on port 1025):

   ```bash
   docker run -d --name benchpress-scheduler-mailpit --restart unless-stopped \
     --network <bench network> --network-alias mailpit.benchpress.internal \
     -p 127.0.0.1:8025:8025 -p 127.0.0.1:1025:1025 -e MP_MAX_MESSAGES=5000 axllent/mailpit:v1.35.0
   ```

2. Point the demo site at it, then apply it without a reset (a reset applies it too):

   ```bash
   bench --site <site> set-config -p scheduler_mail_catcher '{"host": "mailpit.benchpress.internal", "port": 1025}'
   bench --site <site> execute benchpress_scheduler.demo.load.use_mail_catcher
   ```

   The "Demo outbox" account then sends to Mailpit with no login and `mute_emails` is 0. Remove the key and run
   `use_mail_catcher` again to go back to muted mail.

3. So the links in emails open, set the site's public address to the one you use locally:
   `bench --site <site> set-config host_name http://<site>:<port>`.

Book a meeting on a booking page and the confirmation, the host's notice and later the reschedule or cancel emails
show up in the inbox. Mailpit's **HTML Check** tab scores each email against common clients. From the command line:
`qa/tools/mailpit.sh list`, `search to:<address>`, `check <ID>`, `clear`. The end-to-end check is
`qa/e2e/tests/ui/mailpit.spec.ts` (skipped when Mailpit is not running).

## Roles

| Role | Can do |
|---|---|
| **System Manager** | Site administrator: Desk, the Google client keys and redirect addresses, and the demo data reset |
| **Scheduler Admin** | Everything a host can, plus Branding, Workspace settings (time zone, consent text, allowed websites), People (invite and switch off hosts), creating teams and choosing their members and managers, connecting Google once a System Manager has saved the keys, webhooks and the activity log, and every event type, booking and report on the site |
| **Scheduler Host** | Their own profile, weekly hours and date overrides, event types, the bookings they host and their reports; connects their own calendar and mailbox. Sees (read only) the event types and per-host counts of teams they belong to |
| **Team manager** | A host marked as manager of a team: also edits the team's name and description and its event types, and sees the team's bookings and reports. Only an admin adds or removes members or changes who is a manager |
| **Invitee** | Needs no login. Books, reschedules and cancels from the page and from secret links in their email |

A host needs a host profile as well as the role: inviting someone from **People** creates both. System Managers keep Desk. Nobody else is sent there. Hosts and Scheduler Admins are Frappe *Website Users* (the two app roles have no Desk access), so they do not get Frappe's generic Desk API (the user list, Notes, ToDos), error tracebacks, or uploads other than PNG, JPG, GIF, PDF and office files; a user who also has System Manager stays a System User. The patch `hosts_are_website_users` moves existing hosts on migrate.
