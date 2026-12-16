"""T-22: the mail's tenant colour (notify/brand.py, the twin of brand.js brandPalette), classic Outlook, forced dark,
the preheader and the accessibility of the HTML part.

Run: bench --site scheduler.localhost run-tests --app benchpress_scheduler --module benchpress_scheduler.tests.test_mail_brand

The colour checks read design/brand-vectors.json, the file the vitest of brand.js reads, so both sides must give the
same colours. The HTML checks run on the output of Frappe's get_formatted_html (Premailer), the same function the
Email Queue uses, and once more on a mail queued by a real job.
"""

import json
import os
import re
from unittest import mock

import frappe
from frappe.tests import IntegrationTestCase

from benchpress_scheduler.compat import formatted_whole_html
from benchpress_scheduler.notify import brand as B
from benchpress_scheduler.notify import mail, tokens
from benchpress_scheduler.tests import test_int_mail as m
from benchpress_scheduler.tests.test_mail_layout import BOOKING_KINDS, KINDS, audiences, body_of, sample

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VECTORS = os.path.join(APP, "design", "brand-vectors.json")
KEYS = {"accent": "fill", "accent_ink": "fg", "accent_text": "text", "accent_soft": "light", "accent_strong": "strong", "focus": "ring"}
# a sweep of tenant colours: the shared vectors plus extremes and mid greys
SWEEP = [v["hex"] for v in json.load(open(VECTORS))["vectors"]] + [
	"#000000", "#FFFFFF", "#808080", "#F0F0F0", "#FFFF00", "#00FFFF", "#FF00FF", "#7A7A7A", "#009688", "#FF5722", "#2196F3", "#0A0A0A",
]
LOGO = "https://scheduler.example.com/files/demo-logo.png"
LOGO_DARK = "https://scheduler.example.com/files/demo-logo-dark.png"


def grounds():
	s = B.SURFACES["light"]
	return [s["paper"], s["paper-2"], s["sunk"]]


def formatted(kind, audience, **over):
	"""The HTML part as the Email Queue builds it: mail.render, then get_formatted_html with Premailer."""
	html = mail.render(kind, sample(kind, audience, **over))
	account = frappe._dict(footer="", email_id="demo.sender@example.com")
	return formatted_whole_html("Demo subject line", html, mail.WRAPPER, add_css=False, email_account=account)


def variants():
	"""Every kind and audience, plus a pending move, a late video link and the cancelled variants."""
	for kind in KINDS:
		for aud in audiences(kind):
			yield kind, aud, {}
	for aud in ("invitee", "host"):
		yield "rescheduled", aud, {"pending": True}
		yield "confirmation", aud, {"link_to_follow": True, "where_text": "Google Meet"}
		for status in ("Declined", "Expired"):
			ctx = sample("cancelled", aud)
			yield "cancelled", aud, {"booking": {**ctx["booking"], "status": status}}


def style_blocks(html):
	return re.findall(r"(?s)<style>(.*?)</style>", html)


# --------------------------------------------------------------------------- the colour rule


class TestBrandPalette(IntegrationTestCase):
	def test_every_shared_vector_gives_the_colours_of_brand_js(self):
		data = json.load(open(VECTORS))
		self.assertEqual(data["vectors"][0]["hex"], B.DEFAULT_PRIMARY)  # the default comes from brand-defaults.json
		text, edge = data["thresholds"]["text"], data["thresholds"]["control_edge"]
		for v in data["vectors"]:
			for mode in ("light", "dark"):
				p = B.brand_palette(v["hex"], mode)
				exp = v["expected"][mode]
				self.assertTrue(exp["pass"])
				for key, name in KEYS.items():
					self.assertEqual(p[name], exp[key], f"{v['hex']} {mode} {key}")
				s = B.SURFACES[mode]
				g = [s["paper"], s["paper-2"], s["sunk"]]

				def low(fg, bgs):
					return round(min(B.contrast(fg, b) for b in bgs) + 1e-9, 2)

				self.assertEqual(
					{"accent": low(p["fill"], g), "accent_ink": low(p["fg"], [p["fill"]]), "accent_text": low(p["text"], g),
					 "accent_strong": low(p["strong"], [*g, p["light"]])},
					exp["lowest"], f"{v['hex']} {mode}",
				)
				self.assertGreaterEqual(min(B.contrast(p["text"], b) for b in g), text)
				self.assertGreaterEqual(min(B.contrast(p["fill"], b) for b in g), edge)
				self.assertGreaterEqual(B.contrast(p["fg"], p["fill"]), text)

	def test_when_neither_label_reads_the_fill_darkens_until_the_near_white_does(self):
		for colour in ("#808080", "#E7515A"):
			first = colour  # already 3:1 on the grounds, so the edge rule leaves it as it is
			self.assertTrue(all(B.contrast(first, g) >= 3 for g in grounds()))
			self.assertLess(B.contrast(B.ON_FILL, first), 4.5)
			self.assertLess(B.contrast(B.INK, first), 4.5)
			b = B.mail_brand({"primary_color": colour})
			self.assertNotEqual(b["primary_color"], colour)
			self.assertEqual(b["button_text_color"], B.ON_FILL)
			self.assertGreaterEqual(B.contrast(b["button_text_color"], b["primary_color"]), 4.5)
			self.assertLess(B.hex_to_oklch(b["primary_color"])[0], B.hex_to_oklch(colour)[0])  # darker

	def test_a_light_fill_is_darkened_for_the_near_white_label_and_reaches_3_to_1_on_the_card(self):
		# T-53 (finding email 2): the app's rule gives amber the dark ink label; a client that forces dark mode
		# lightens that label on the same fill (3.3:1), so the mail darkens the fill and keeps the near-white label.
		self.assertEqual(B.brand_palette("#F59E0B")["fg"], B.INK)
		b = B.mail_brand({"primary_color": "#F59E0B"})
		self.assertEqual(b["button_text_color"], B.ON_FILL)
		self.assertLess(B.hex_to_oklch(b["primary_color"])[0], B.hex_to_oklch(B.brand_palette("#F59E0B")["fill"])[0])
		self.assertLess(abs(B.hex_to_oklch(b["primary_color"])[2] - B.hex_to_oklch("#F59E0B")[2]), 8)  # still amber
		for colour in SWEEP:
			b = B.mail_brand({"primary_color": colour})
			self.assertEqual(b["button_text_color"], B.ON_FILL, colour)  # never the dark label
			for g in grounds():  # the card (paper-2), the page and the time well
				self.assertGreaterEqual(B.contrast(b["primary_color"], g), 3, f"{colour} fill on {g}")
			self.assertGreaterEqual(B.contrast(b["button_text_color"], b["primary_color"]), 4.5, colour)

	def test_links_are_checked_on_the_details_background(self):
		sunk = B.SURFACES["light"]["sunk"]
		for colour in SWEEP:
			link = B.mail_brand({"primary_color": colour})["link_color"]
			for g in grounds():
				self.assertGreaterEqual(B.contrast(link, g), 4.5, f"{colour} link on {g}")
		# the mail draws its links in ink and its secondary text in ink-2: both read on the time well and the card
		t = tokens.mail_tokens()
		for fg in ("ink", "ink-2"):
			for bg in (sunk, t["paper-2"], t["paper"]):
				self.assertGreaterEqual(B.contrast(t[fg], bg), 4.5, f"{fg} on {bg}")
		self.assertGreaterEqual(B.contrast(t["focus"], t["paper-2"]), 3)  # the focus ring (WCAG 2.4.11)

	def test_no_pure_white_or_black_comes_out(self):
		for colour in SWEEP + ["", None, "red", "#12345"]:
			b = B.mail_brand({"primary_color": colour})
			for key in ("primary_color", "button_text_color", "link_color"):
				self.assertNotIn(b[key], ("#000000", "#FFFFFF"), f"{colour} {key}")
		self.assertEqual(B.mail_brand({})["primary_color"], B.brand_palette(B.DEFAULT_PRIMARY)["fill"])

	def test_logo_box_keeps_the_aspect_inside_32_by_160(self):
		self.assertEqual(B.logo_box(400, 100), (128, 32))
		self.assertEqual(B.logo_box(1000, 50), (160, 8))
		self.assertEqual(B.logo_box(20, 16), (20, 16))  # never enlarged
		self.assertEqual(B.logo_box(0, 0), (160, 32))
		self.assertEqual(B.logo_box("x", None), (160, 32))
		b = B.mail_brand({"logo_url": LOGO, "logo_size": (64, 64)})
		self.assertEqual((b["logo_width"], b["logo_height"]), (32, 32))
		self.assertEqual(B.mail_brand({"logo_dark_url": LOGO_DARK})["logo_dark_url"], "")  # no dark logo without a logo


# --------------------------------------------------------------------------- the HTML part after Premailer


class TestOutlookAndForcedDark(IntegrationTestCase):
	def test_the_ghost_table_and_the_outlook_head_survive_premailer(self):
		for kind, aud, over in variants():
			html = formatted(kind, aud, **over)
			where = f"{kind}/{aud}/{over}"
			self.assertIn(
				'<!--[if mso]><table role="presentation" align="center" width="600" cellpadding="0" cellspacing="0" border="0"><tr><td width="600"><![endif]-->',
				html, where,
			)
			self.assertIn("<!--[if mso]></td></tr></table><![endif]-->", html, where)
			head = html[: html.index("</head>")]
			mso = re.search(r"(?s)<!--\[if mso\]>(.*?)<!\[endif\]-->", head)
			self.assertIsNotNone(mso, where)
			self.assertIn("<o:PixelsPerInch>96</o:PixelsPerInch>", mso.group(1))
			self.assertIn("font-family:Arial, sans-serif !important", mso.group(1))
			self.assertIn('xmlns:o="urn:schemas-microsoft-com:office:office"', html)

	def test_the_button_is_a_link_over_its_whole_area_in_outlook_too(self):
		seen = 0
		for kind, aud, over in variants():
			html = formatted(kind, aud, **over)
			button = re.search(r'<a class="bp-btn-link" href="([^"]+)"[^>]*>([^<]+)</a>', html)
			if not button:
				self.assertNotIn("v:roundrect", html)
				continue
			seen += 1
			url, label = button.groups()
			vml = re.search(r"(?s)<!--\[if mso\]>\s*<v:roundrect [^>]*href=\"([^\"]+)\"[^>]*>(.*?)</v:roundrect>\s*<!\[endif\]-->", html)
			self.assertIsNotNone(vml, f"{kind}/{aud}")
			self.assertEqual(vml.group(1), url)
			self.assertIn("<w:anchorlock/>", vml.group(2))
			self.assertIn(f">{label}</center>", vml.group(2))
			self.assertIn("<!--[if !mso]><!-->", html)
			# every other client: the cell holds one link padded to fill it, 48 px tall
			cell = re.search(r'(?s)<td class="bp-btn bp-btn-cell"[^>]*height:48px[^>]*>\s*<a class="bp-btn-link"[^>]*display:inline-block;padding:0 24px;line-height:48px;height:48px', html)
			self.assertIsNotNone(cell, f"{kind}/{aud}")
		self.assertGreater(seen, 8)

	def test_light_only_and_the_forced_dark_rules_sit_in_media_screen(self):
		for kind, aud, over in variants():
			html = formatted(kind, aud, **over)
			self.assertIn('<meta name="color-scheme" content="light only">', html)
			css = "\n".join(style_blocks(html))
			self.assertRegex(css, r":root \{color-scheme:light only")
			screen = re.search(r"(?s)@media screen \{(.*?)\n    \}", css)
			self.assertIsNotNone(screen, kind)
			outside = css.replace(screen.group(0), "")
			self.assertNotIn("[data-og", outside)
			self.assertIn("[data-ogsc] .bp-btn-link", screen.group(1))
			self.assertIn("[data-ogsc] .bp-logo-dark", screen.group(1))
			# no pure white or pure black anywhere in the mail
			self.assertIsNone(re.search(r"#(?:fff|ffffff|000|000000)\b", html, re.I), f"{kind}/{aud}")
			self.assertIsNone(re.search(r"(?:color|background(?:-color)?|bgcolor)\s*[:=]\s*\"?(?:white|black)\b", html, re.I))

	def test_the_logo_has_size_and_alt_and_a_plate_or_a_dark_swap(self):
		plate = mail.render("confirmation", sample("confirmation", "invitee", brand=B.mail_brand(
			{"name": "Demo Co", "logo_url": LOGO, "logo_size": (400, 100), "primary_color": "#0F8C80"})))
		img = re.search(r'<td class="bp-plate"[^>]*padding:8px[^>]*>\s*<img src="([^"]+)" alt="Demo Co" width="128" height="32"', plate)
		self.assertIsNotNone(img)
		self.assertEqual(img.group(1), LOGO)
		self.assertNotIn("bp-logo-dark", body_of(plate))
		swap = mail.render("confirmation", sample("confirmation", "invitee", brand=B.mail_brand(
			{"name": "Demo Co", "logo_url": LOGO, "logo_dark_url": LOGO_DARK, "logo_size": (400, 100)})))
		self.assertRegex(swap, r'<img class="bp-logo-light" src="' + re.escape(LOGO) + r'" alt="Demo Co" width="128" height="32"')
		dark = re.search(r'<!--\[if !mso\]><!--><img class="bp-logo-dark" src="' + re.escape(LOGO_DARK) + r'" alt="Demo Co" width="128" height="32" style="([^"]+)"', swap)
		self.assertIsNotNone(dark)
		self.assertIn("display:none", dark.group(1))
		self.assertIn("mso-hide:all", dark.group(1))
		self.assertNotIn('class="bp-plate"', body_of(swap))
		# no logo: the organisation name as text
		self.assertIn(">Demo Co</p>", mail.render("confirmation", sample("confirmation", "invitee")))


class TestPreheaderAndAccessibility(IntegrationTestCase):
	def preheader(self, html):
		div = re.search(r'<div style="(display:none;[^"]*)">(.*?)</div>', html, re.S)
		self.assertIsNotNone(div)
		raw = div.group(2)
		visible = re.split("[͏‌]|&#847;|&zwnj;", raw, maxsplit=1)[0]
		return div.group(1), visible.strip(), raw

	def test_the_preheader_is_under_90_characters_hidden_and_followed_by_the_spacer(self):
		for kind, aud, over in variants():
			style, text, raw = self.preheader(formatted(kind, aud, **over))
			self.assertTrue(text, f"{kind}/{aud}")
			self.assertLess(len(text), 90, f"{kind}/{aud}: {text}")
			for rule in ("display:none", "max-height:0", "overflow:hidden", "mso-hide:all"):
				self.assertIn(rule, style)
			self.assertGreaterEqual(raw.count("͏") + raw.count("&#847;"), 30, "the spacer follows the text")

	def test_a_long_preheader_is_cut_at_a_word_boundary(self):
		title = "Quarterly planning review for the regional operations and finance teams"
		ctx = sample("cancelled", "invitee")
		html = mail.render("cancelled", {**ctx, "booking": {**ctx["booking"], "event_title": title}})
		_, text, _ = self.preheader(html)
		full = f"{title} on {ctx['day_text']} will not take place."
		self.assertGreater(len(full), 89)
		self.assertLessEqual(len(text), 89)
		self.assertTrue(full.startswith(text))
		self.assertEqual(full[len(text)], " ")  # cut between two words

	def test_lang_role_alt_headings_and_focus(self):
		for kind, aud, over in variants():
			html = formatted(kind, aud, **over)
			where = f"{kind}/{aud}"
			self.assertRegex(html, r'<html lang="en"')
			body = body_of(html)
			tables = re.findall(r"<table\b[^>]*>", html)
			self.assertTrue(tables)
			for tag in tables:
				self.assertIn('role="presentation"', tag, where)
			self.assertEqual(body.count("<h1"), 1, where)
			self.assertIn("<p ", body)
			for tag in re.findall(r"<img\b[^>]*>", html):
				self.assertRegex(tag, r'alt="[^"]+"')
				self.assertRegex(tag, r'width="\d+"')
				self.assertRegex(tag, r'height="\d+"')
			css = "\n".join(style_blocks(html))
			self.assertIn("a:focus-visible {outline:2px solid", css)
			self.assertIsNone(re.search(r"outline\s*:\s*(?:none|0)\b", html), where)
			# every link says where it goes: a named place or the address itself, never "here"
			for text in re.findall(r"<a\b[^>]*>([^<]*)</a>", html):
				self.assertTrue(text.strip(), where)
				self.assertNotIn(text.strip().lower(), ("here", "click here", "link", "this link"), where)
		self.assertRegex(mail.render("confirmation", sample("confirmation", "invitee", lang="de")), r'<html lang="de"')


class TestLogoSize(IntegrationTestCase):
	def test_the_size_of_an_uploaded_logo_is_read_from_the_file(self):
		from PIL import Image

		path = frappe.get_site_path("public", "files", "t22-demo-logo.png")
		Image.new("RGB", (300, 60), (200, 200, 200)).save(path)
		self.addCleanup(os.remove, path)
		self.assertEqual(mail._logo_size("/files/t22-demo-logo.png"), (300, 60))
		self.assertIsNone(mail._logo_size("/files/t22-missing.png"))
		self.assertIsNone(mail._logo_size("/files/../site_config.json"))
		self.assertIsNone(mail._logo_size("https://cdn.example.com/logo.png"))
		box = B.mail_brand({"logo_url": "x", "logo_size": mail._logo_size("/files/t22-demo-logo.png")})
		self.assertEqual((box["logo_width"], box["logo_height"]), (160, 32))

	def test_the_plate_is_drawn_into_the_logo_image(self):
		"""T-53 (finding email 1): forced dark darkens an HTML plate with the card, so the plate is image pixels."""
		from PIL import Image

		path = frappe.get_site_path("public", "files", "t53-demo-logo.png")
		Image.new("RGBA", (400, 100), (20, 30, 90, 255)).save(path)
		self.addCleanup(os.remove, path)
		url, shown = mail.plated_logo("/files/t53-demo-logo.png")
		self.addCleanup(lambda: os.path.exists(frappe.get_site_path("public", url.lstrip("/"))) and os.remove(frappe.get_site_path("public", url.lstrip("/"))))
		self.assertRegex(url, r"^/files/bp-mail/logo-[0-9a-f]{16}\.png$")
		self.assertEqual(shown, (128 + 16, 32 + 16))  # the logo box plus 8 px of plate around it
		self.assertEqual(mail.plated_logo("/files/t53-demo-logo.png")[0], url)  # one file per logo and plate colour
		with Image.open(frappe.get_site_path("public", url.lstrip("/"))) as image:
			self.assertEqual(image.size, (shown[0] * 2, shown[1] * 2))
			plate = "#%02X%02X%02X" % image.convert("RGB").getpixel((8, image.height // 2))
			self.assertEqual(plate, tokens.mail_tokens()["paper-2"])
			self.assertEqual(image.convert("RGB").getpixel((image.width // 2, image.height // 2)), (20, 30, 90))
		for nowhere in ("https://cdn.example.com/logo.png", "/files/../site_config.json", "/files/t53-missing.png", ""):
			self.assertIsNone(mail.plated_logo(nowhere), nowhere)
		html = mail.render("confirmation", sample("confirmation", "invitee", brand=B.mail_brand(
			{"name": "Demo Co", "logo_url": "https://scheduler.example.com" + url, "logo_plated": True, "logo_size": shown})))
		self.assertIn(f'<img src="https://scheduler.example.com{url}" alt="Demo Co" width="144" height="48"', html)
		self.assertNotIn('class="bp-plate"', body_of(html))


# --------------------------------------------------------------------------- a mail queued by a real job


class TestQueuedMailHtml(m.MailCase):
	def test_the_queued_mail_keeps_the_outlook_blocks_and_the_site_language(self):
		real = frappe.get_system_settings

		def site_language(key):
			return "de" if key == "language" else real(key)

		self.addCleanup(setattr, frappe.local, "lang", "en")
		self.default_account()
		doc = self.booking(invitee_email="t22.invitee@example.com")
		with mock.patch.object(frappe, "get_system_settings", side_effect=site_language):
			self.send(doc, "created", m.TOKEN)
		rows = self.queued(doc)
		self.assertEqual(len(rows), 2)
		for r in rows:
			self.assertIn('<html lang="de"', r.html, r.to)
			self.assertIn('<!--[if mso]><table role="presentation" align="center" width="600"', r.html)
			self.assertIn("<o:PixelsPerInch>96</o:PixelsPerInch>", r.html)
			self.assertIn("[data-ogsc]", r.html)
			self.assertNotIn("Hallmark", r.html)  # the design stamp is a CSS comment and never ships
			self.assertNotIn("/*", r.html)
		host = self.by_to(rows, m.H1)
		self.assertIn("<v:roundrect", host.html)  # the host copy always has its "Open booking" button


class TestHostSender(IntegrationTestCase):
	"""Fix round 1 D4: a host's copy of a booking mail (and the reconnect mail) comes From the workspace's brand
	name, never From the Email Account's own name, which only admins see (plan 8.1 rule 7)."""

	ACCOUNT = frappe._dict(name="Demo outbox", email_id="demo.outbox@example.com", default_sender='"Demo outbox" <demo.outbox@example.com>')

	def _sender(self, organisation_name):
		with mock.patch("benchpress_scheduler.branding.get_branding", return_value={"organisation_name": organisation_name}):
			return mail._system_sender(self.ACCOUNT)

	def test_the_brand_name_is_the_sender_name(self):
		sender = self._sender("Demo Co Consulting")
		self.assertEqual(sender, "Demo Co Consulting <demo.outbox@example.com>")
		self.assertNotIn("Demo outbox", sender)

	def test_without_a_brand_name_it_reads_benchpress_scheduler(self):
		self.assertEqual(self._sender(""), "Benchpress Scheduler <demo.outbox@example.com>")

	def test_a_brand_name_cannot_break_the_header(self):
		sender = self._sender('Evil "Co" <x@evil.example.com>\r\nBcc: y@evil.example.com')
		self.assertTrue(sender.endswith("<demo.outbox@example.com>"), sender)
		self.assertEqual(sender.count("@"), 1, sender)
		self.assertNotIn("\n", sender)

	def test_no_account_is_still_email_not_set_up(self):
		from benchpress_scheduler.integrations.base import ProviderError

		with self.assertRaises(ProviderError):
			mail._system_sender(frappe._dict(name="x", email_id=""))
