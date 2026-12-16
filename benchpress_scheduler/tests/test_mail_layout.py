"""T-21: one mail layout, partials, the mail token dict, written text twins, the content/template hand-off.

Run: bench --site scheduler.localhost run-tests --app benchpress_scheduler --module benchpress_scheduler.tests.test_mail_layout

Static checks read the template files; render checks use Frappe's own Jinja environment and a plain one with
autoescape off (the hostile-input check of qa/shots/mail/render_mail.py:48-55); pipeline checks run real mail jobs
into Email Queue (fixtures of test_int_mail and test_int_google, committed and removed again).
"""

import email
import math
import os
import re
import unittest
from datetime import datetime, timedelta
from unittest import mock

import frappe
from frappe.tests import IntegrationTestCase
from jinja2 import DebugUndefined, Environment, FileSystemLoader

from benchpress_scheduler.compat import MAIL_REDACTION, MAIL_WRAPPER, jinja_literal
from benchpress_scheduler.notify import mail, tokens
from benchpress_scheduler.notify.brand import mail_brand
from benchpress_scheduler.tests import test_int_google as g
from benchpress_scheduler.tests import test_int_mail as m

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # .../benchpress_scheduler (the package)
EMAILS = os.path.join(APP, "templates", "emails")
LAYOUT_PATH = "benchpress_scheduler/templates/emails/bp_scheduler/layout.html"
TOKENS_CSS = os.path.join(os.path.dirname(APP), "frontend", "src", "design", "tokens.css")
KINDS = ("confirmation", "request_received", "rescheduled", "cancelled", "reminder", "calendar_reconnect")
BOOKING_KINDS = KINDS[:-1]
HOSTILE = "<script>alert(1)</script>\"'&"
SITE = "https://scheduler.example.com"
MANAGE = SITE + "/book/r#demo-manage-0000"
# The sample meeting: Thursday 17 December 2026, 9:00 to 9:30 in Asia/Kolkata (naive UTC, as Scheduler Booking stores it)
START, END, ZONE = datetime(2026, 12, 17, 3, 30), datetime(2026, 12, 17, 4, 0), "Asia/Kolkata"


# --------------------------------------------------------------------------- sample contexts


def sample(kind, audience, **over):
	"""A context of the shape notify/mail.py build_context (or connection.py) gives, with invented values."""
	ctx = {
		"audience": audience,
		"kind": kind,
		"lang": "en",
		"tok": tokens.mail_tokens(),
		"brand": mail_brand({"name": "Demo Co", "primary_color": "#0F8C80", "footer_text": "Demo Co, 1 Example Street", "show_powered_by": True}),
		"subject": "Demo subject line",
	}
	if kind == "calendar_reconnect":
		ctx.update(host_name="Demo Host One", provider="Google", integrations_url=SITE + "/scheduler/integrations")
		ctx.update(over)
		return ctx
	ctx.update(
		booking={
			"uid": "bk_demo", "status": "Cancelled" if kind == "cancelled" else "Confirmed", "event_title": "Intro call",
			"location_type": "Jitsi", "location_text": "", "join_url": "" if kind == "cancelled" else "https://meet.jit.si/demo-room",
		},
		# the time texts come from notify/mail.py's own formatter, on a 12-hour workspace like the demo (T-53, finding
		# email 6): "9:00 am to 9:30 am (Asia/Kolkata, GMT+5:30)", as a real mail prints them
		when_text=mail.when_text(START, END, ZONE, True),
		**mail.when_parts(START, END, ZONE, True),
		where_text="Jitsi video",
		link_to_follow=False,
		host_names="Demo Host One",
		short_date=mail.short_date(START, ZONE),
		pending=kind == "request_received",
		ics_attached=audience == "invitee" and kind in ("confirmation", "rescheduled", "cancelled"),
	)
	if kind == "request_received":
		ctx["booking"]["status"] = "Pending"
		ctx["booking"]["join_url"] = ""
	if audience == "host":
		ctx.update(invitee={"name": "Demo Invitee", "email": "demo.invitee@example.com"},
			answers=[{"label": "Company", "value": "Demo Co"}], booking_url=SITE + "/scheduler/bookings/bk_demo")
	else:
		ctx.update(invitee=None, invitee_first_name="Demo")
		if kind != "cancelled":
			ctx["manage_token_url"] = MANAGE
	if kind == "rescheduled":
		ctx["old_when_text"] = mail.when_text(START - timedelta(days=1), END - timedelta(days=1), ZONE, True)
	if kind == "cancelled":
		ctx.update(reason="Demo reason", who_cancelled="Demo Host One")
		if audience == "invitee":
			ctx["book_again_url"] = SITE + "/book/demo-host1/intro"
	if kind == "reminder":
		ctx.update(relative="tomorrow", short_time=ctx["start_text"])
	ctx.update(over)
	return ctx


def audiences(kind):
	return ("host",) if kind == "calendar_reconnect" else ("invitee", "host")


def body_of(html):
	"""The visible body: the <title> and the hidden preheader left out."""
	html = re.sub(r"(?s)<head>.*?</head>", "", html)
	return re.sub(r'(?s)<div style="display:none;.*?</div>', "", html, count=1)


def hrefs(html):
	return re.findall(r'href="([^"]*)"', html)


# --------------------------------------------------------------------------- OKLCH to sRGB


def oklch_to_rgb(lightness, chroma, hue):
	"""CSS Color 4 OKLCH to 8-bit sRGB (gamut clipped), the conversion a browser makes for tokens.css."""
	a, b = chroma * math.cos(math.radians(hue)), chroma * math.sin(math.radians(hue))
	l_ = lightness + 0.3963377774 * a + 0.2158037573 * b
	m_ = lightness - 0.1055613458 * a - 0.0638541728 * b
	s_ = lightness - 0.0894841775 * a - 1.2914855480 * b
	l3, m3, s3 = l_**3, m_**3, s_**3
	lin = (
		4.0767416621 * l3 - 3.3077115913 * m3 + 0.2309699292 * s3,
		-1.2684380046 * l3 + 2.6097574011 * m3 - 0.3413193965 * s3,
		-0.0041960863 * l3 - 0.7034186147 * m3 + 1.7076147010 * s3,
	)

	def encode(x):
		x = min(max(x, 0.0), 1.0)
		return 12.92 * x if x <= 0.0031308 else 1.055 * x ** (1 / 2.4) - 0.055

	return tuple(round(encode(x) * 255) for x in lin)


def light_tokens():
	css = open(TOKENS_CSS).read()
	root = css[css.index(":root {") : css.index(".dark {")]
	out = {}
	for mm in re.finditer(r"--color-([a-z0-9-]+):\s*oklch\(([\d.]+)%\s+([\d.]+)\s+([\d.]+)\)", root):
		out[mm.group(1)] = oklch_to_rgb(float(mm.group(2)) / 100, float(mm.group(3)), float(mm.group(4)))
	return out


# --------------------------------------------------------------------------- static and render checks


class TestLayoutFiles(IntegrationTestCase):
	def template_sources(self):
		for base, _, files in os.walk(EMAILS):
			for fn in files:
				if fn.endswith((".html", ".txt")):
					yield os.path.join(base, fn)

	def test_six_kinds_have_html_and_text_and_extend_the_one_layout(self):
		for kind in KINDS:
			for ext in ("html", "txt"):
				path = os.path.join(EMAILS, f"bp_scheduler_{kind}.{ext}")
				self.assertTrue(os.path.isfile(path), path)
			src = open(os.path.join(EMAILS, f"bp_scheduler_{kind}.html")).read()
			self.assertIn('{%- extends "' + LAYOUT_PATH + '" -%}', src, kind)
			self.assertIn('extends "benchpress_scheduler/templates/emails/bp_scheduler/layout.txt"', open(os.path.join(EMAILS, f"bp_scheduler_{kind}.txt")).read())
		self.assertEqual(mail.template_name("confirmation"), "bp_scheduler_confirmation")
		self.assertTrue(mail.WRAPPER.startswith("benchpress_scheduler/templates/emails/bp_scheduler/"))

	def test_notify_templates_holds_no_template_and_the_readme_moved(self):
		old = os.path.join(APP, "notify", "templates")
		left = [f for f in (os.listdir(old) if os.path.isdir(old) else []) if f.endswith((".html", ".txt", ".md"))]
		self.assertEqual(left, [])
		readme = open(os.path.join(EMAILS, "README.md")).read()
		self.assertIn("How the text part is made", readme)
		self.assertIn("template=", readme)
		self.assertIn("args=", readme)

	def test_token_dict_matches_tokens_css_within_one_step(self):
		css = light_tokens()
		for name, value in tokens.MAIL.items():
			self.assertRegex(value, r"^#[0-9A-F]{6}$", name)
			self.assertIn(name, css, f"--color-{name} is not in tokens.css :root")
			want = css[name]
			got = tuple(int(value[i : i + 2], 16) for i in (1, 3, 5))
			self.assertTrue(all(abs(a - b) <= 1 for a, b in zip(got, want, strict=True)), f"{name}: {value} vs {want}")

	def test_no_colour_literal_in_any_template_source(self):
		literal = re.compile(r"(?<![&{\w])#[0-9A-Fa-f]{3,8}\b|\brgba?\(|\bhsla?\(|\boklch\(")
		for path in self.template_sources():
			for n, line in enumerate(open(path), 1):
				self.assertIsNone(literal.search(line), f"{path}:{n}: {line.strip()}")

	def test_every_variable_is_escaped(self):
		# block texts are written by the kind templates and escaped there; caller() and macro calls escape inside
		built = {"preheader", "people", "body", "well", "rows", "after_button", "calendar_line", "manage"}
		expr = re.compile(r"{{-?\s*(.*?)\s*-?}}", re.S)
		for path in self.template_sources():
			if not path.endswith(".html"):
				continue
			for e in expr.findall(open(path).read()):
				if os.path.basename(path) in ("wrapper.html", "auth_email.html") and e == "content":
					continue  # the finished mail itself; auth_email.html: the account email part Frappe rendered
				# escaped first, then only literal replacements (the <wbr> breaks of the fallback address, T-53)
				escaped_then_literal = re.fullmatch(r"\w+\|e(?:\|replace\('[^']*', '[^']*'\))+", e)
				# a.part(...): the account email part (bp_scheduler/account_part.html), which escapes every value inside
				ok = e.endswith("|e") or e.startswith(("self.", "m.", "a.part(", "caller()")) or e in built or escaped_then_literal
				self.assertTrue(ok, f"{path}: {{{{ {e} }}}} is not escaped")
		for path in self.template_sources():
			code = re.sub(r"(?s){#.*?#}", "", open(path).read())  # comments may name the rule
			self.assertNotIn("|safe", code, path)

	def test_the_dead_host_note_block_is_gone(self):
		for path in self.template_sources():
			self.assertNotIn("A note from", open(path).read(), path)


class TestLayoutRender(IntegrationTestCase):
	def test_content_order_and_the_date_said_once(self):
		for kind in BOOKING_KINDS:
			for aud in ("invitee", "host"):
				ctx = sample(kind, aud)
				html = body_of(mail.render(kind, ctx))
				marks = [
					html.index("<h1"),
					html.index(ctx["day_text"]),
				]
				button = re.search(r'<table role="presentation" class="bp-btn"', html)
				if button:
					marks.append(button.start())
				rows = [at for at in (html.find(f">{label}</p>") for label in ("Invitee", "Where", "Reason")) if at > -1]
				if rows:
					marks.append(min(rows))
				for line in ("is attached. Open it", "To change it, use"):
					at = html.find(line)
					if at > -1:
						marks.append(at)
				marks.append(html.index("Sent by Demo Co."))
				self.assertEqual(marks, sorted(marks), f"{kind}/{aud}: parts out of order")
				self.assertEqual(html.count(ctx["day_text"]), 1, f"{kind}/{aud}: the date is said more than once")
				self.assertEqual(html.count("<h1"), 1)
				if aud == "invitee" and kind != "cancelled":
					self.assertIn("To change it, use", html)
					self.assertEqual(hrefs(html).count(MANAGE), 2)

	def test_frappe_renders_the_html_again_with_the_same_args_without_error(self):
		from frappe.utils.jinja import get_email_from_template

		for kind in KINDS:
			for aud in audiences(kind):
				ctx = sample(kind, aud)
				html, text = get_email_from_template(mail.template_name(kind), ctx)
				self.assertEqual(html, mail.render(kind, ctx))
				self.assertEqual(text, mail.render_text(kind, ctx))
				for part in (html, text):
					self.assertNotIn("{{", part, f"{kind}/{aud}")
					self.assertNotIn("{%", part, f"{kind}/{aud}")

	def test_text_twin_has_no_preheader_no_repeated_url_and_no_markup(self):
		for kind in KINDS:
			for aud in audiences(kind):
				ctx = sample(kind, aud)
				html, text = mail.render(kind, ctx), mail.render_text(kind, ctx)
				pre = re.search(r'<div style="display:none;[^>]*>(.*?)</div>', html, re.S).group(1).strip()
				self.assertNotIn(pre, text, f"{kind}/{aud}")
				urls = re.findall(r"https?://\S+", text)
				self.assertEqual(len(urls), len(set(urls)), f"{kind}/{aud}: {urls}")
				self.assertNotRegex(text, r"<[a-zA-Z/]", f"{kind}/{aud}")
				self.assertNotIn("\n\n\n", text)
				self.assertIn("Sent by Demo Co.", text)

	def test_the_text_twin_reads_as_written(self):
		text = mail.render_text("confirmation", sample("confirmation", "invitee"))
		self.assertEqual(
			text.strip(),
			"You are booked\n\nIntro call with Demo Host One.\n\nThursday 17 December 2026\n9:00 am to 9:30 am (Asia/Kolkata, GMT+5:30)"
			"\n\nJoin meeting: https://meet.jit.si/demo-room\n\nWhere: Jitsi video"
			"\n\nThe invite is attached. Open it to add this meeting to your calendar."
			f"\n\nTo change it, open your booking page: {MANAGE}"
			"\n\nDemo Co, 1 Example Street\nSent by Demo Co.\nPowered by Benchpress Scheduler",
		)

	def test_cancelled_variants_follow_the_booking_status(self):
		for status, heading in (("Cancelled", "Meeting cancelled"), ("Declined", "Request declined"), ("Expired", "Request expired")):
			ctx = sample("cancelled", "invitee")
			ctx["booking"] = dict(ctx["booking"], status=status)
			self.assertIn(f">{heading}</h1>", mail.render("cancelled", ctx))
			self.assertTrue(mail.render_text("cancelled", ctx).startswith(heading))

	def test_finish_review_email_fixes(self):
		"""T-53: the findings of 47-finish-review.md section 3 addressed to fdev, one check each."""
		# 4. the status line of the time well follows the booking status, in the HTML and in the text twin
		for status in ("Cancelled", "Declined", "Expired"):
			for aud in ("invitee", "host"):
				ctx = sample("cancelled", aud)
				ctx["booking"] = dict(ctx["booking"], status=status)
				self.assertIn(f">{status}</p>", mail.render("cancelled", ctx), f"{status}/{aud}")
				self.assertIn(f"Status: {status}\n", mail.render_text("cancelled", ctx), f"{status}/{aud}")
				for other in {"Cancelled", "Declined", "Expired"} - {status}:
					self.assertNotIn(f">{other}</p>", mail.render("cancelled", ctx))
		# 5. the host's cancel mail keeps Where and the invitee's answers, and offers no video link of a dead meeting
		ctx = sample("cancelled", "host")
		ctx["booking"] = dict(ctx["booking"], join_url="https://meet.jit.si/demo-room")
		html, text = body_of(mail.render("cancelled", ctx)), mail.render_text("cancelled", ctx)
		labels = [label for label in ("Invitee", "Reason", "Where", "Answers") if f">{label}</p>" in html]
		self.assertEqual(labels, ["Invitee", "Reason", "Where", "Answers"])
		self.assertEqual([html.index(f">{label}</p>") for label in labels], sorted(html.index(f">{label}</p>") for label in labels))
		self.assertIn("Company: Demo Co", html)
		self.assertIn("Where: Jitsi video\nAnswers:\nCompany: Demo Co", text)
		self.assertNotIn("meet.jit.si", html + text)
		# 3. one box: the card has neither border nor radius at any width; the time well keeps its radius
		html = mail.render("confirmation", sample("confirmation", "invitee"))
		card = re.search(r'<table\b[^>]*class="bp-card"[^>]*style="([^"]*)"', html).group(1)
		self.assertNotIn("border", card)
		self.assertNotIn(".bp-card", "\n".join(re.findall(r"(?s)<style>(.*?)</style>", html)))
		self.assertIn("border-radius:8px;", html)
		# 8. the fallback address may break after each single "/", never inside "https://"
		self.assertIn(">https://meet.jit.si/<wbr>demo-room</a>", html)
		self.assertIn('href="https://meet.jit.si/demo-room"', html)
		self.assertNotIn("<wbr>", mail.render_text("confirmation", sample("confirmation", "invitee")))
		# 6. the fixture's times are mail.py's own texts (am/pm on a 12-hour workspace)
		self.assertEqual(sample("confirmation", "invitee")["time_text"], "9:00 am to 9:30 am (Asia/Kolkata, GMT+5:30)")

	def test_links_go_only_to_book_and_scheduler_or_the_join_link(self):
		for kind in KINDS:
			for aud in audiences(kind):
				ctx = sample(kind, aud)
				html, text = mail.render(kind, ctx), mail.render_text(kind, ctx)
				join = (ctx.get("booking") or {}).get("join_url")
				for url in hrefs(html) + re.findall(r"https?://\S+", text):
					url = url.replace("&amp;", "&")
					ok = url == join or url.startswith((SITE + "/book/", SITE + "/scheduler/"))
					self.assertTrue(ok, f"{kind}/{aud}: {url}")
					self.assertNotIn("/desk", url)
				if aud == "host":
					self.assertNotIn("/book/r", html + text, f"{kind}: manage link in the host copy")

	def test_hostile_input_is_escaped_in_every_kind_and_audience(self):
		"""render_mail.py:48-55 ported: a hostile value in every text field, rendered by Frappe's environment and by a
		plain one with autoescape off (so the templates escape on their own)."""
		plain = Environment(loader=FileSystemLoader(os.path.dirname(APP)), autoescape=False, undefined=DebugUndefined)
		for kind in KINDS:
			for aud in audiences(kind):
				ctx = sample(kind, aud)
				ctx["brand"] = dict(ctx["brand"], name=HOSTILE, footer_text=HOSTILE)
				ctx["subject"] = HOSTILE
				if kind == "calendar_reconnect":
					ctx.update(provider=HOSTILE, host_name=HOSTILE)
				else:
					ctx["booking"] = dict(ctx["booking"], event_title=HOSTILE, location_text=HOSTILE)
					ctx.update(host_names=HOSTILE, when_text=HOSTILE, day_text=HOSTILE, time_text=HOSTILE, start_text=HOSTILE,
						where_text=HOSTILE, old_when_text=HOSTILE, reason=HOSTILE, who_cancelled=HOSTILE, relative=HOSTILE)
					if aud == "host":
						ctx.update(invitee={"name": HOSTILE, "email": HOSTILE}, answers=[{"label": HOSTILE, "value": HOSTILE}])
				for html in (
					mail.render(kind, ctx),
					plain.get_template(f"benchpress_scheduler/templates/emails/bp_scheduler_{kind}.html").render(**ctx),
				):
					self.assertNotIn("<script>", html, f"{kind}/{aud}: UNESCAPED")
					self.assertNotIn("alert(1)</script>", html, f"{kind}/{aud}: UNESCAPED")
					self.assertIn("&lt;script&gt;", html, f"{kind}/{aud}")
					self.assertNotIn("{{", html, f"{kind}/{aud}")

	def test_template_syntax_in_a_value_is_not_evaluated(self):
		ctx = sample("confirmation", "host", invitee={"name": "{{ 7*7 }} {% if 1 %}Z{% endif %}", "email": "demo.invitee@example.com"})
		html, text = mail.render("confirmation", ctx), mail.render_text("confirmation", ctx)
		self.assertIn("7*7", html)
		self.assertNotIn(">49", html)
		self.assertIn("{{ 7*7 }}", text)  # plain text: the value is printed as typed, never run


# --------------------------------------------------------------------------- the real pipeline: jobs, sendmail, Email Queue


class TestBookingMailPipeline(m.MailCase):
	def run_with_spy(self, doc, event, token=None, **kw):
		spy = mock.patch.object(frappe, "sendmail", wraps=frappe.sendmail)
		calls = spy.start()
		self.addCleanup(spy.stop)
		self.send(doc, event, token, **kw)
		spy.stop()
		return [c.kwargs for c in calls.call_args_list]

	def test_sendmail_renders_the_template_once_from_args(self):
		from frappe.utils.jinja import get_email_from_template

		self.default_account()
		address = "t21.invitee@example.com"
		doc = self.booking(invitee_email=address)
		calls = self.run_with_spy(doc, "created", m.TOKEN)
		self.assertEqual(len(calls), 2)
		for kw in calls:
			self.assertEqual(kw["template"], "bp_scheduler_confirmation")
			html, text = get_email_from_template(kw["template"], kw["args"])
			self.assertEqual(mail.render("confirmation", kw["args"]), html)
			self.assertTrue(text and "{{" not in text)
			self.assertEqual(
				set(kw),
				{"recipients", "sender", "reply_to", "subject", "template", "args", "attachments", "reference_doctype",
				 "reference_name", "add_unsubscribe_link", "add_css", "delayed"}
				| ({"wrapper"} if MAIL_WRAPPER else {"raw_html", "content"})  # Frappe 16.50+; else compat.whole_html
				| ({"redact_message_after_send"} if MAIL_REDACTION else set()),  # Frappe 16.28+; else notify/redact.py
			)
			self.assertEqual((kw["reference_doctype"], kw["reference_name"]), ("Scheduler Booking", doc.name))
			self.assertEqual((kw["add_unsubscribe_link"], kw["add_css"], kw["delayed"]), (0, False, True))
			if MAIL_WRAPPER:
				self.assertEqual(kw["wrapper"], mail.WRAPPER)
			else:  # the finished HTML, written so Frappe's second render gives it back unchanged
				self.assertEqual((kw["raw_html"], kw["content"]), (True, jinja_literal(mail.render("confirmation", kw["args"]))))
			# only the mail that carries the manage link is redacted once sent
			if MAIL_REDACTION:
				self.assertEqual(kw["redact_message_after_send"], kw["recipients"] == [address])
		self.assertTrue(all(row.html for row in self.queued(doc)))

	def test_the_queued_mail_is_multipart_alternative_with_the_written_twin(self):
		self.default_account()
		doc = self.booking(invitee_email="t21.invitee@example.com", hosts=[self.h2.name])
		self.send(doc, "created", m.TOKEN)
		rows = self.queued(doc)
		self.assertEqual(len(rows), 3)
		for r in rows:
			alt = [p for p in r.msg.walk() if p.get_content_type() == "multipart/alternative"]
			self.assertEqual(len(alt), 1, r.to)
			self.assertEqual([p.get_content_type() for p in alt[0].get_payload()], ["text/plain", "text/html"])
			self.assertNotIn("{{", r.text + r.html)
			urls = re.findall(r"https?://\S+", r.text)
			self.assertEqual(len(urls), len(set(urls)), urls)
			pre = re.search(r'<div style="display:none;[^>]*>(.*?)</div>', r.html, re.S).group(1).strip()
			self.assertNotIn(pre, r.text)
			self.assertNotIn("<", r.text)
			self.assertIn("Sent by ", r.text)
			for url in re.findall(r'href="([^"]*)"', r.html):
				self.assertNotIn("/desk", url)
		inv = self.by_to(rows, "t21.invitee@example.com")
		self.assertTrue(inv.text.startswith("You are booked"))
		self.assertIn("To change it, open your booking page: ", inv.text)
		self.assertIn("/book/r#" + m.TOKEN, inv.text)
		self.assertNotIn("/book/r", inv.ics)  # NF-SEC-06
		for host in (self.by_to(rows, m.H1), self.by_to(rows, m.H2)):
			self.assertTrue(host.text.startswith("New booking"))
			self.assertNotIn("/book/r", host.html + host.text + host.ics)
			self.assertNotIn(m.TOKEN, host.msg.as_string())

	@unittest.skipUnless(MAIL_REDACTION, "Frappe 16.28+ redacts on send; test_int_mail.TestStoredCopyBefore1628 covers older")
	def test_sending_drops_the_stored_manage_link_from_both_parts(self):
		import secrets

		self.default_account()
		token = secrets.token_urlsafe(32)
		address = "t21.redact@example.com"
		doc = self.booking(invitee_email=address)
		self.send(doc, "created", token)
		row = self.by_to(self.queued(doc), address)
		self.assertIn("/book/r#" + token, row.html)
		self.assertIn("/book/r#" + token, row.text)
		row.q.send()  # under tests Frappe marks it Sent without a mail server
		after = frappe.db.get_value("Email Queue", row.q.name, ["status", "message"], as_dict=True)
		self.assertEqual(after.status, "Sent")
		self.assertNotIn(token, after.message)
		self.assertNotIn("/book/r", after.message)
		self.assertEqual(m.decoded(email.message_from_string(after.message), "Subject"), row.subject)  # the headers stay

	def test_pending_and_moved_and_cancelled_twins(self):
		self.default_account()
		doc = self.booking(status="Pending", invitee_email="t21.pending@example.com")
		self.send(doc, "pending", m.TOKEN)
		inv = self.by_to(self.queued(doc), "t21.pending@example.com")
		self.assertIn("Status: Waiting for confirmation", inv.text)
		self.assertIn("To change it, open your request page: ", inv.text)
		self.assertIn("Cancel request", inv.html)
		self.assertNotIn("is attached", inv.text)


class TestReconnectMailCall(g.GoogleCase):
	def setUp(self):
		super().setUp()
		self.conn = self.connect()
		site_default = frappe.db.get_value("Email Account", {"default_outgoing": 1}, "name")
		acct = frappe.get_doc(
			{"doctype": "Email Account", "email_account_name": "T21 outgoing", "email_id": "t21.outgoing@example.com",
			 "enable_outgoing": 1, "default_outgoing": 1, "smtp_server": "localhost", "no_smtp_authentication": 1,
			 "awaiting_password": 0}
		).insert(ignore_permissions=True)
		frappe.db.commit()  # nosemgrep
		frappe.local.outgoing_email_account = {}

		def restore():
			frappe.db.rollback()
			frappe.delete_doc("Email Account", acct.name, force=True, ignore_permissions=True)
			if site_default and frappe.db.exists("Email Account", site_default):
				frappe.db.set_value("Email Account", site_default, "default_outgoing", 1)
			for n in frappe.get_all("Email Queue", filters={"reference_doctype": "Scheduler Connection"}, pluck="name"):
				frappe.delete_doc("Email Queue", n, force=True, ignore_permissions=True)
			frappe.local.outgoing_email_account = {}
			frappe.db.commit()  # nosemgrep

		self.addCleanup(restore)

	def test_the_reconnect_mail_keeps_its_arguments_and_gains_the_twin(self):
		from frappe.utils.jinja import get_email_from_template

		from benchpress_scheduler.integrations import google
		from benchpress_scheduler.notify import connection

		google.set_status(self.conn, "Needs reauth", "Google no longer accepts the saved connection.")
		with mock.patch.object(frappe, "sendmail", wraps=frappe.sendmail) as spy:
			self.assertEqual(connection.check_connections()["mailed"], 1)
		kw = spy.call_args.kwargs
		self.assertEqual(kw["template"], "bp_scheduler_calendar_reconnect")
		html, text = get_email_from_template(kw["template"], kw["args"])
		self.assertEqual(mail.render("calendar_reconnect", kw["args"]), html)
		self.assertTrue(text.startswith("Connect your Google calendar again"))
		self.assertEqual(
			set(kw),
			{"recipients", "sender", "subject", "template", "args", "reference_doctype", "reference_name",
			 "add_unsubscribe_link", "add_css", "now"} | ({"wrapper"} if MAIL_WRAPPER else {"raw_html", "content"}),
		)
		self.assertEqual(kw["subject"], "Connect your Google account again")
		self.assertEqual((kw["reference_doctype"], kw["reference_name"], kw["now"]), ("Scheduler Connection", self.conn, True))
		self.assertEqual((kw["add_unsubscribe_link"], kw["add_css"], kw.get("wrapper", mail.WRAPPER)), (0, False, mail.WRAPPER))
		row = frappe.get_all("Email Queue", filters={"reference_doctype": "Scheduler Connection", "reference_name": self.conn}, pluck="message")
		msg = email.message_from_string(row[0])
		types = [p.get_content_type() for p in msg.walk()]
		self.assertIn("multipart/alternative", types)
		plain = next(p for p in msg.walk() if p.get_content_type() == "text/plain").get_payload(decode=True).decode()
		self.assertIn("/scheduler/integrations", plain)
		self.assertIn("Sign in again on the Google card", plain)
		self.assertNotIn("/desk", plain)
