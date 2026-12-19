# Contributing to Benchpress Scheduler

Thanks for helping. Questions, bug reports, docs, translations and code are all welcome. This page says where each
goes and what a pull request needs to be merged.

By taking part you agree to the [Code of Conduct](CODE_OF_CONDUCT.md).

## Where things go

| You have | Go to |
| :-- | :-- |
| A question, or trouble setting up | [Discussions › Q&A](https://github.com/Venkateshvenki404224/benchpress_scheduler/discussions/categories/q-a) |
| An idea for a feature | [Discussions › Ideas](https://github.com/Venkateshvenki404224/benchpress_scheduler/discussions/categories/ideas), or the feature form if it is already clear |
| A bug | [The bug form](https://github.com/Venkateshvenki404224/benchpress_scheduler/issues/new/choose) |
| A security problem | Private reporting, never a public issue: see [SECURITY.md](SECURITY.md) |
| Something you built with it | [Discussions › Show and tell](https://github.com/Venkateshvenki404224/benchpress_scheduler/discussions/categories/show-and-tell) |

What is planned, and in what order, is in [ROADMAP.md](ROADMAP.md) and on the
[public board](https://github.com/users/Venkateshvenki404224/projects/6).

## Your first contribution

1. Pick an issue labelled [`good first issue`](https://github.com/Venkateshvenki404224/benchpress_scheduler/labels/good%20first%20issue).
   Each one says which file to open first.
2. Say in the issue that you are taking it, so two people do not do the same work. If nobody answers within a few
   days, go ahead.
3. For anything bigger than a bug fix, agree on the approach in the issue first. A pull request that nobody asked
   for may not fit the roadmap, however good it is.

## Set up a bench

Follow [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md): a Frappe 16 bench, the app on the `develop` branch, a test site,
and how to run the tests. The frontend is Vue 3 in `frontend/`; the server is the Frappe app in
`benchpress_scheduler/`.

## Make the change

- **Branch from `develop` and target `develop`.** `main` holds the latest release and only moves when a release is
  tagged.
- **Use what Frappe already has.** Its doctypes, permissions, REST API, email queue, background jobs and hooks come
  first. Change Frappe's behaviour through hooks and overrides, not with a parallel version of it.
- **Add tests with the change.** Python tests go in `benchpress_scheduler/tests` and run on a real test site; frontend
  tests are Vitest files (`*.vitest.ts`) in `frontend/src`. A bug fix comes with a test that fails without it.
- **Screens and emails follow [UI standards](docs/UI-STANDARDS.md).** Every control is a `Ui*` component built on
  Reka UI, colours and spacing come from the design tokens, and `yarn check:kit` and `yarn check:design` enforce it.
- **Do not commit the build output.** git ignores it; every bench builds it.
- **Say what users will notice** in the docs, and in [CHANGELOG.md](CHANGELOG.md) under an
  "Unreleased" heading at the top.
- **Run it on your machine.** Before you open the pull request, run your branch on your own bench and use the
  change the way a user would: open the screens it touches, book the meeting, send the email. Passing CI is not
  enough, because CI never opens a screen. A pull request that its author has not run, or whose screenshots were not
  taken on their own bench, is sent back or closed.
- **AI assistance is fine; untested work is not.** Say in the pull request that you used it. You are responsible
  for every line: read it, run it on your bench and test it as if you had typed it.

## Sign off your commits (DCO)

Benchpress Scheduler uses the [Developer Certificate of Origin](https://developercertificate.org/) instead of a
contributor licence agreement. Signing off a commit states that you wrote it, or have the right to submit it, under
the project's licence. Add the line with `-s`:

```sh
git commit -s -m "Fix the time zone on the reschedule page"
```

It adds `Signed-off-by: Your Name <you@example.com>` with the name and email of your git config. To sign off commits
you already made on your branch: `git rebase --signoff develop`, then push with `--force-with-lease`.

The **DCO** check on your pull request fails when a commit has no sign-off, and lists those commits. Merge commits
don't need one.

## Open the pull request

The template asks for what changed, why, and how you tested it. Then:

- **A change people can see shows it.** When the pull request changes a screen, a page or an email (the app in
  `frontend/src`, the pages in `www` and `landing`, the emails in `templates`, the files in `public`), its description
  has a "Before and after" section: a screenshot of the same place before and after the change, or a short video for a
  flow. Take both on your bench: the before on `develop`, the after on your branch, the whole browser window as it is
  (for an email, the message as it arrives in Mailpit: see [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md)). Mock-ups,
  collages, captions drawn on the image and generated pictures are not accepted. The **UI before and after** check
  fails without the section, and runs again when you edit the description. If nothing visible changed, say so there
  and a maintainer adds the `no-ui-change` label.

  ```markdown
  ## Before and after

  | Before | After |
  | --- | --- |
  | ![before](drag the screenshot here) | ![after](drag the screenshot here) |
  ```
- CI runs the lint, the frontend checks and unit tests, the server tests on the oldest and newest Frappe 16, an
  upgrade from the last release, and the Frappe Cloud build. All of it must pass before a merge. A pull request that
  changes only docs skips the build and the tests ([which files count](docs/DEVELOPMENT.md#ci-and-what-frappe-cloud-checks)).
  On your first pull request, a maintainer has to approve the CI run before it starts.
- A maintainer reviews it, and runs every screen change on their own bench before merging, to check it looks as your
  screenshots show. Expect questions; answer them in the pull request, and push fixes as new commits.

## Licence

Benchpress Scheduler is licensed under the [GNU AGPL v3](LICENSE). Your contributions are licensed the same way.
