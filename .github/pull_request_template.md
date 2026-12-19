<!--
Thanks for the pull request. Before you open it:
- Target `develop`, not `main` (main holds the latest release).
- Link the issue it closes. For a new feature, agree on it in the issue or in Discussions › Ideas first.
- Sign off every commit (`git commit -s`): see CONTRIBUTING.md.
-->

<!-- One line: what changes, as a user sees it. -->

- **Why:** <!-- the problem or the cause of the bug -->
- **What changed:** <!-- the change, as a user sees it -->
- **How you tested it:** <!-- what you did on your own bench with this branch running: the screens you opened, what you clicked, and the tests you ran -->

## Before and after

<!--
Required when the pull request changes a screen, a page or an email: the "UI before and after" check fails
without it. Drag a screenshot of the same place before and after the change into
the table, or a short video for a flow. Take both on your own machine: the before on `develop`, the after on this
branch, the whole browser window as it is (an email: as it arrives in Mailpit). No mock-ups, collages, captions on
the image or generated pictures. A new screen: show where it is reached from before, and the screen after.
Nothing visible changed (a refactor): write that here, and a maintainer adds the `no-ui-change` label.
No screen, page or email changed: delete this section.
-->

| Before | After |
| --- | --- |
|  |  |

## Checklist

- [ ] Tests cover the change (Python in `benchpress_scheduler/tests`, Vitest in `frontend`).
- [ ] Screens and emails follow [UI standards](https://github.com/Venkateshvenki404224/benchpress_scheduler/blob/develop/docs/UI-STANDARDS.md), if any changed.
- [ ] The docs and `CHANGELOG.md` say what users will notice, if anything.
- [ ] I ran this branch on my own machine, and the screenshots come from that run.
- [ ] Every commit is signed off (DCO).
- [ ] I used AI assistance: <!-- yes or no; if yes, you have read every line and run it yourself -->

Closes #
