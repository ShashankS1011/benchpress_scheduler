"""CI check "UI before and after": a pull request that changes what people see shows it.

A change to a screen, a page or an email (UI_PATHS below) needs a "Before and after" section in the pull request
description (an "Evidence" or "Screenshots" heading counts too) with at least two images, or one video. A
maintainer can add the `no-ui-change` label to a pull request whose frontend change shows nothing new, such as a
refactor; only people with triage access can add labels.

Run in CI:  python .github/helper/ui_evidence.py check   (env: GH_TOKEN, REPO, PR)
Self-test:  python .github/helper/ui_evidence.py selftest

The description is untrusted text: it is only parsed here, never run or put into a shell.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys

SKIP_LABEL = "no-ui-change"

UI_PREFIXES = (
	"frontend/src/",  # the host app, booking pages, sign-in pages and their design tokens
	"frontend/index.html",
	"frontend/tailwind.config.js",
	"benchpress_scheduler/templates/",  # emails and web templates
	"benchpress_scheduler/www/",
	"benchpress_scheduler/public/",
)
NOT_UI = re.compile(
	r"(\.vitest\.ts|\.test\.ts|\.spec\.ts|/__tests__/|/test-setup\.ts|\.py|\.md)$|/__tests__/|^benchpress_scheduler/public/node_modules"
)

HEADING = re.compile(r"^#{2,4}\s*(before\s*(and|&|/|vs\.?)\s*after|evidence|screenshots?)\b.*$", re.I | re.M)
NEXT_SECTION = re.compile(r"^#{1,2}\s", re.M)
MEDIA = (
	re.compile(r"!\[[^\]]*\]\([^)\s]+[^)]*\)"),  # markdown image
	re.compile(r"<img\b[^>]*\bsrc=", re.I),  # html image
	re.compile(r"<video\b", re.I),
	re.compile(r"^\s*https://github\.com/user-attachments/assets/[\w-]+\s*$", re.M),  # an uploaded video on its own line
)
VIDEO = re.compile(r"<video\b|^\s*https://github\.com/user-attachments/assets/[\w-]+\s*$|\.(mp4|mov|webm)\b", re.I | re.M)
COMMENT = re.compile(r"<!--.*?-->", re.S)


def ui_files(paths: list[str]) -> list[str]:
	"""The changed files that change what people see."""
	return [p for p in paths if p.startswith(UI_PREFIXES) and not NOT_UI.search(p)]


def evidence_section(body: str) -> str | None:
	"""The text of the before and after section, without HTML comments (the template's hints), or None."""
	body = COMMENT.sub("", body or "")
	m = HEADING.search(body)
	if not m:
		return None
	rest = body[m.end() :]
	end = NEXT_SECTION.search(rest)
	return rest[: end.start()] if end else rest


def media_count(section: str) -> int:
	return sum(len(rx.findall(section)) for rx in MEDIA)


def verdict(paths: list[str], body: str, labels: list[str]) -> tuple[bool, str]:
	changed = ui_files(paths)
	if not changed:
		return True, "No screen, page or email changed: no screenshots needed."
	if SKIP_LABEL in labels:
		return True, f"A maintainer marked this pull request `{SKIP_LABEL}`."
	shown = ", ".join(f"`{p}`" for p in changed[:5]) + (f" and {len(changed) - 5} more" if len(changed) > 5 else "")
	section = evidence_section(body)
	if section is None:
		return False, (
			f"This pull request changes what people see ({shown}), and its description has no "
			"\"## Before and after\" section. Add one with a screenshot before and one after the change "
			"(or a short video for a flow), as the pull request template shows."
		)
	n = media_count(section)
	if n >= 2 or (n >= 1 and VIDEO.search(section)):
		return True, f"Before and after: {n} image(s) or video(s) found."
	return False, (
		f"This pull request changes what people see ({shown}). The \"Before and after\" section has {n} image(s): "
		"add a screenshot before and one after the change (two images), or one short video."
	)


def _gh(*args: str) -> str:
	return subprocess.run(["gh", "api", *args], check=True, capture_output=True, text=True).stdout


def check() -> int:
	repo, pr = os.environ["REPO"], os.environ["PR"]
	paths = _gh(f"repos/{repo}/pulls/{pr}/files", "--paginate", "--jq", ".[].filename").split()
	data = json.loads(_gh(f"repos/{repo}/pulls/{pr}"))
	ok, message = verdict(paths, data.get("body") or "", [label["name"] for label in data.get("labels", [])])
	print(message)
	summary = os.environ.get("GITHUB_STEP_SUMMARY")
	if summary:
		with open(summary, "a") as f:
			f.write(("### UI before and after: passed\n\n" if ok else "### UI before and after: missing\n\n") + message + "\n")
	if not ok:
		print(f"::error title=UI before and after::{message}")
	return 0 if ok else 1


def selftest() -> int:
	ui = ["frontend/src/pages/host/Integrations.vue"]
	template = "## Before and after\n\n<!-- hint ![x](./a.png) -->\n\n| Before | After |\n| --- | --- |\n|  |  |\n"
	two = "## Summary\n\nText.\n\n## Before and after\n\n| Before | After |\n|---|---|\n| ![b](https://github.com/user-attachments/assets/1) | ![a](https://github.com/user-attachments/assets/2) |\n\n## Review\n"
	html = '### Screenshots\n<img width="10" src="https://x/1.png"> <img src="https://x/2.png">'
	video = "## Evidence\n\n**1. Flow** · live\n\nhttps://github.com/user-attachments/assets/0f1e2d3c-aaaa-bbbb\n"
	after_section = "## Before and after\n\n![b](https://x/1.png)\n\n## Notes\n\n![a](https://x/2.png)\n"
	cases = [
		(["README.md", "benchpress_scheduler/api/admin.py"], "", [], True),
		(["frontend/src/components/x/__tests__/X.vitest.ts", "frontend/src/a.vitest.ts"], "", [], True),
		(ui, "", [], False),
		(ui, template, [], False),  # the untouched template, and an image only inside a comment
		(ui, two, [], True),
		(ui, html, [], True),
		(ui, video, [], True),
		(ui, after_section, [], False),  # the second image is in another section
		(ui, "", [SKIP_LABEL], True),
		(["benchpress_scheduler/templates/emails/booking.html"], "", [], False),
		(["benchpress_scheduler/www/book.py"], "", [], True),
	]
	bad = []
	for paths, body, labels, want in cases:
		got, message = verdict(paths, body, labels)
		if got != want:
			bad.append(f"{paths} {body[:30]!r} {labels}: expected {want}, got {got} ({message})")
	print("\n".join(bad) or f"ui_evidence selftest: {len(cases)} cases pass")
	return 1 if bad else 0


if __name__ == "__main__":
	sys.exit({"check": check, "selftest": selftest}[sys.argv[1] if len(sys.argv) > 1 else "check"]())
