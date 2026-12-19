"""CI job "What changed": does this change need the build and the tests, or does it touch only docs?

A change that touches only the files in DOCS_ONLY below skips Lint, Frontend, the Frappe Cloud builds, the server
tests and the upgrade test; the "CI passed" job then passes on the skipped jobs. Anything else, including any file
this module cannot classify, runs everything. So does every run that is not a pull request or a push (the nightly
run, a manual run), and a push whose previous commit cannot be found.

DOCS_ONLY is an allow-list, kept to files that no build, test or check reads. Markdown that a check does read stays
out of it: DESIGN.md (frontend/src/design/__tests__/tokens.vitest.ts), benchpress_scheduler/templates/emails/README.md
(tests/test_mail_layout.py) and frontend/src/components/ui/README.md (frontend/scripts/check-ui-kit.mjs). Add a path
here only after checking that nothing in CI reads it.

Run in CI:  python .github/helper/ci_scope.py check   (env: EVENT, BEFORE; writes code=true|false to GITHUB_OUTPUT)
Self-test:  python .github/helper/ci_scope.py selftest   (run by the Lint job of ci.yml)
"""

from __future__ import annotations

import os
import re
import subprocess
import sys

DOCS_ONLY = re.compile(
	r"""^(
		docs/.+                                   # the docs folder
		| (?!DESIGN\.md$)[^/]+\.md                # a Markdown file at the root, except DESIGN.md
		| LICENSE
		| \.github/ISSUE_TEMPLATE/.+              # issue forms
		| \.github/pull_request_template\.md
		| \.github/screenshots/.+                 # README pictures
		| \.github/[^/]+\.(png|svg)
	)$""",
	re.X,
)
NO_COMMIT = re.compile(r"^0*$")


def needs_ci(files: list[str]) -> bool:
	"""True unless every file is docs. An empty list (nothing to compare) also runs everything."""
	return not files or not all(DOCS_ONLY.match(f) for f in files)


def changed_files(event: str, before: str) -> list[str] | None:
	"""The files this run is about, or None when they cannot be known (then everything runs)."""
	if event == "pull_request":
		# actions/checkout gives a pull request its merge commit: parent 1 is the base branch, so this is exactly the
		# change the pull request would make.
		base = "HEAD^1"
	elif event == "push" and not NO_COMMIT.match(before or ""):
		base = before
	else:
		return None
	try:
		out = subprocess.run(
			["git", "diff", "--name-only", "--no-renames", base, "HEAD"], capture_output=True, text=True, check=True
		).stdout
	except (subprocess.CalledProcessError, FileNotFoundError):
		return None
	return [line for line in out.splitlines() if line]


def check() -> int:
	files = changed_files(os.environ.get("EVENT", ""), os.environ.get("BEFORE", ""))
	code = files is None or needs_ci(files)
	if files is None:
		reason = "Not a pull request or push with a known base: everything runs."
	elif code:
		others = [f for f in files if not DOCS_ONLY.match(f)] or ["(no files)"]
		reason = f"Code changed ({len(files)} files), for example {others[0]}: everything runs."
	else:
		reason = f"Only docs changed ({len(files)} files): the build and the tests are skipped."
	print(reason)
	for name, text in (("GITHUB_OUTPUT", f"code={'true' if code else 'false'}\n"), ("GITHUB_STEP_SUMMARY", reason + "\n")):
		path = os.environ.get(name)
		if path:
			with open(path, "a") as fh:
				fh.write(text)
	return 0


def selftest() -> int:
	cases = [
		(["ROADMAP.md", "README.md"], False),
		(["docs/DEVELOPMENT.md", "docs/images/a.png"], False),
		(["CHANGELOG.md", "CONTRIBUTING.md", "SECURITY.md", "LICENSE"], False),
		([".github/ISSUE_TEMPLATE/feature_request.yml", ".github/pull_request_template.md"], False),
		([".github/screenshots/dashboard.png", ".github/logo.svg", ".github/benchpress-dark.png"], False),
		(["DESIGN.md"], True),  # read by the design token test
		(["README.md", "DESIGN.md"], True),
		(["benchpress_scheduler/templates/emails/README.md"], True),  # read by the mail layout test
		(["frontend/src/components/ui/README.md"], True),  # read by the UI kit check
		(["docs/x.md", "benchpress_scheduler/hooks.py"], True),
		([".github/workflows/ci.yml"], True),
		([".github/helper/ci_scope.py"], True),
		(["pyproject.toml"], True),
		(["MANIFEST.in"], True),
		(["frontend/package.json"], True),
		(["some/dir/notes.md"], True),
		([], True),
	]
	failed = [(files, want) for files, want in cases if needs_ci(files) != want]
	for files, want in failed:
		print(f"FAIL: {files} should {'run' if want else 'skip'} CI")
	if changed_files("schedule", "") is not None or changed_files("workflow_dispatch", "") is not None:
		print("FAIL: a nightly or manual run must run everything")
		failed.append(([], True))
	if changed_files("push", "0" * 40) is not None:
		print("FAIL: a push with no previous commit must run everything")
		failed.append(([], True))
	print(f"ci_scope self-test: {len(cases) + 2 - len(failed)} passed, {len(failed)} failed")
	return 1 if failed else 0


if __name__ == "__main__":
	sys.exit({"check": check, "selftest": selftest}[sys.argv[1] if len(sys.argv) > 1 else "check"]())
