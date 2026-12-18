"""CI check "UI before and after": a pull request that changes what people see shows it.

A change to a screen, a page or an email (UI_PREFIXES below) needs a "Before and after" section in the pull request
description (an "Evidence" or "Screenshots" heading counts too) with at least two images, or one video. A
maintainer can add the `no-ui-change` label to a pull request whose frontend change shows nothing new, such as a
refactor; only people with triage access can add labels.

Run in CI:  python .github/helper/ui_evidence.py check   (env: GH_TOKEN, REPO, PR)
Self-test:  python .github/helper/ui_evidence.py selftest   (run by the Lint job of ci.yml, on the pull request's code)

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
	"benchpress_scheduler/www/",  # the pages and their get_context controllers
	"benchpress_scheduler/landing/index.html",  # the product page at /product
	"benchpress_scheduler/public/",
)
NOT_UI = re.compile(
	r"(\.vitest\.ts|\.test\.ts|\.spec\.ts|/test-setup\.ts|\.md)$|/__tests__/|/__init__\.py$|^benchpress_scheduler/public/node_modules"
)

HEADING = re.compile(r"^#{2,4}\s*(before\s*(and|&|/|vs\.?)\s*after|evidence|screenshots?)\b.*$", re.I | re.M)
NEXT_SECTION = re.compile(r"^#{1,2}\s", re.M)
VIDEO_FILE = re.compile(r"\.(mp4|mov|webm)([?#]|$)", re.I)
# Each pattern captures one item's URL. GitHub shows an uploaded video as its bare URL on its own line.
IMAGES = (
	re.compile(r"!\[[^\]]*\]\(\s*<?([^)\s>]+)"),  # markdown image
	re.compile(r"<img\b[^>]*?\bsrc=[\"']?([^\"'\s>]+)", re.I),
)
VIDEOS = (
	re.compile(r"<video\b[^>]*?\bsrc=[\"']?([^\"'\s>]+)", re.I),
	re.compile(r"<source\b[^>]*?\bsrc=[\"']?([^\"'\s>]+)", re.I),
	re.compile(r"^\s*(https://github\.com/user-attachments/assets/[\w-]+)\s*$", re.M),
	re.compile(r"(?<!!)\[[^\]]*\]\(\s*<?(https?://[^)\s>]+\.(?:mp4|mov|webm))", re.I),  # a link to a video file
	re.compile(r"(?<![(\"'=])(https?://\S+?\.(?:mp4|mov|webm))(?=[\s|)]|$)", re.I | re.M),  # a bare video URL, in a table too
)
COMMENT = re.compile(r"<!--.*?-->", re.S)
NEXT_STEP = (
	"Edit the description and the check runs again; no new push is needed. Nothing visible changed? "
	f"Say so in that section and ask a maintainer for the `{SKIP_LABEL}` label."
)


def ui_files(paths: list[str]) -> list[str]:
	"""The changed files that change what people see."""
	return [p for p in paths if p.startswith(UI_PREFIXES) and not NOT_UI.search(p)]


def evidence_section(body: str) -> str | None:
	"""The text of every before and after section, without HTML comments (the template's hints), or None."""
	body = COMMENT.sub("", (body or "").replace("\r\n", "\n"))
	parts = []
	for m in HEADING.finditer(body):
		rest = body[m.end() :]
		end = NEXT_SECTION.search(rest)
		parts.append(rest[: end.start()] if end else rest)
	return "\n".join(parts) if parts else None


def media(section: str) -> tuple[int, int]:
	"""The distinct images and videos in the section, counted by URL."""
	videos = {u for rx in VIDEOS for u in rx.findall(section)}
	images = {u for rx in IMAGES for u in rx.findall(section)} - videos
	videos |= {u for u in images if VIDEO_FILE.search(u)}
	return len(images - videos), len(videos)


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
			"(or a short video for a flow), as the pull request template shows. " + NEXT_STEP
		)
	images, videos = media(section)
	if images >= 2 or videos >= 1:
		return True, f"Before and after: {images} image(s) and {videos} video(s)."
	return False, (
		f"This pull request changes what people see ({shown}). The \"Before and after\" section has {images} image(s) "
		"and no video: add a screenshot before and one after the change (two images), or one short video. " + NEXT_STEP
	)


def _gh(*args: str) -> str:
	done = subprocess.run(["gh", "api", *args], capture_output=True, text=True)
	if done.returncode:
		sys.exit(f"::error title=UI before and after::gh api {args[0]} failed: {done.stderr.strip()}")
	return done.stdout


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
	mention = "## Before and after\n\n![b](https://x/1.png)\n\nRe-rendered teams.mp4\n"
	twice = "## Before and after\n\n![b](https://x/1.png) ![b](https://x/1.png)\n"
	linked = "## Before and after\n\n[demo](https://x/demo.mp4)\n"
	in_table = "## Before and after\n\n| Before | After |\n| --- | --- |\n| https://x/before.mp4 | |\n"
	later = template + "\n## Screenshots\n\n![b](https://x/1.png)\n![a](https://x/2.png)\n"
	crlf = two.replace("\n", "\r\n")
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
		(["benchpress_scheduler/www/book.py"], "", [], False),  # a page's controller decides what it shows
		(["benchpress_scheduler/landing/index.html"], "", [], False),
		(["benchpress_scheduler/www/__init__.py", "benchpress_scheduler/landing/sync.py"], "", [], True),
		(ui, mention, [], False),  # a file name in the text is not a video
		(ui, twice, [], False),  # the same image twice is one image
		(ui, linked, [], True),
		(ui, in_table, [], True),
		(ui, later, [], True),  # the template left empty, the images under a later heading
		(ui, crlf, [], True),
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
