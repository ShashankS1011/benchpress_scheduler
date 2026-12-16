# Mail templates

Look and words: `docs/ui-redesign/44-ux-spec.md` §8 (E-01 to E-06). Contract: plan 40 §3.5 and §4.6.
Colours: `../../notify/tokens.py` (the mail token dict, hex of the `tokens.css` light values) and the tenant
brand from `../../notify/brand.py` (`mail_brand()`, the Python twin of `brand.js` `brandPalette`). Tests:
`../../tests/test_mail_layout.py`, `../../tests/test_mail_brand.py`, `../../tests/test_mail_copy.py`,
`../../tests/test_mail_render.py`. Renderer for review and screenshots: `../../demo/tools.py` `render_mails`.

Contents: the layout and the partials (Files), how the text part is made, rules, the token dict, the context, how to
add a kind, how to run the renderer, the tests.

## Files

| File | Use |
|---|---|
| `bp_scheduler/layout.html` | The one layout every HTML mail extends, through its app-prefixed path `benchpress_scheduler/templates/emails/bp_scheduler/layout.html`. Content order (EML-04): heading, people line, time well, button, where and who rows, calendar file line, manage sentence, footer. A part with nothing to say is left out. Light only, table based, 600 px at most. |
| `bp_scheduler/layout.txt` | The text twin layout: the same order, parts joined by one blank line. |
| `bp_scheduler/macros.html` | Partials: `styles` (the one style block with the design stamp, the focus rule, the 480 px rules and the forced-dark rules, plus the classic Outlook head), `row` (label above value, hairline above), `link` (underlined, in ink), `button` (the one accent use, with a VML button for classic Outlook), `logo` (width and height attributes; the plate drawn into the image when `brand.logo_plated`, else an HTML plate; the dark logo swap for Outlook.com). |
| `bp_scheduler/wrapper.html` | Pass-through wrapper for `frappe.sendmail(wrapper=...)`: Frappe adds no header, footer or unsubscribe block. |
| `bp_scheduler_<kind>.html`, `bp_scheduler_<kind>.txt` | One pair per kind: `confirmation`, `request_received`, `rescheduled`, `cancelled`, `reminder`, `calendar_reconnect`. Both copies (invitee, host) come from the same file through `audience`; `calendar_reconnect` is host only. Each fills the blocks `preheader` (HTML only), `heading`, `people`, `button` (a key: `join`, `booking`, `book_again`, `integrations`; the layout takes the URL from the context), `button_label`, and may replace `body`, `well`, `rows`, `after_button` / `after_action`, `calendar_line`, `manage`. |

## How the text part is made

Frappe's `sendmail` has no argument for a text part. `notify/mail.py` and `notify/connection.py` call it with

- `message=html` and `content=html`: the HTML part (`content` wins; existing tests read `message`),
- `template="bp_scheduler_<kind>"` and `args=<the same context the HTML was rendered with>` (D-28).

Frappe then renders `templates/emails/bp_scheduler_<kind>.html` with `args` and throws that away (`content` wins), and
renders `templates/emails/bp_scheduler_<kind>.txt` with `args` as the `text/plain` part
(`frappe/utils/jinja.py` `get_email_from_template`). So the text part is the written twin, not text derived from the
HTML. Because Frappe renders the `.html` a second time with `args`, `args` must be the full context: a missing name
would print as `{{ name }}`. `notify/mail.py` `render_text()` renders the twin the same way for tests and tools.

The text twin has no preheader, each URL once, labels followed by a colon, a blank line between parts and no markup.
It is plain text, so it is not escaped.

## Rules

- Frappe's Jinja does not autoescape and prints a missing variable as text. Every variable in an `.html` template is
  escaped with `|e`; every optional one is guarded. Never pass HTML in a variable and never use `|safe`.
- No colour is written in a template: colours come from `tok` (`notify/tokens.py`) or `brand`. A test fails on any
  hex or `rgb(` in a template source.
- Links go only to `/book/...` and `/scheduler/...` on the site, and to the meeting's own join link; never `/desk`.
- The manage link (`/book/r#<token>`) is in the invitee copy only, never in the host copy or the `.ics`. The stored
  copy in Email Queue loses its token once sent (`notify/redact.py`, every `text/*` part, so the twin too).
- No tracking pixel and no remote image other than the tenant logo.
- Classic Outlook (T-22, EML-07): the card sits in a 600 px ghost table, the button has a VML twin whose whole area
  is the link, the head sets 96 DPI and Arial. All of it lives in `<!--[if mso]>` comments, which Premailer keeps.
- Light only (D-20): `color-scheme: light only`, no pure white or black. For clients that force dark, the
  `[data-ogsc]` / `[data-ogsb]` rules sit inside `@media screen` (Premailer would drop them otherwise); the logo sits
  on a `paper-2` plate, and swaps to `logo_dark` in Outlook.com when the tenant set one (EML-08). For a logo the site
  serves, `notify/mail.plated_logo` draws that plate into a copy of the image (`/files/bp-mail/logo-<hash>.png`),
  because clients that force dark darken an HTML plate with the card but never image pixels (T-53).
- Preheader (EML-10): cut at 89 characters on a word boundary, hidden with `mso-hide:all`, then a spacer.
- Words (EML-05): sentence case, labels 14 px, footer 13 px, no letter spacing or capitals as style, no em or en
  dash, no emoji, no middle dot. The design stamp is a CSS comment: Premailer drops it, so it never ships.

## The token dict

`notify/tokens.py` `MAIL` is the one place a mail colour is written: the light values of
`frontend/src/design/tokens.css`, converted from OKLCH to hex, because mail clients read neither CSS variables nor
OKLCH. Every render context carries a copy as `tok` (`mail_tokens()`), and the templates read `tok['paper']`,
`tok['ink-2']` and so on.

| Key | Use |
|---|---|
| `paper` | The page around the card. |
| `paper-2` | The card, and the plate behind a logo. |
| `sunk` | The time well, the one tinted area. |
| `line` | The card border and the hairlines. |
| `ink` | Text and links. |
| `ink-2` | Labels, the old time, the fallback address, the footer. |
| `accent`, `accent-ink` | The default button fill and its text, when the tenant set no colour. |
| `focus` | The `a:focus-visible` outline. |

The tenant colour is not in the dict: `brand.primary_color` (the button fill after the contrast rule),
`brand.button_text_color` and `brand.link_color` come from `notify/brand.py`, which follows the same rule as the
app's `brand.js` (`design/brand-vectors.json` holds the shared cases). When a token changes in `tokens.css`,
`test_token_dict_matches_tokens_css_within_one_step` fails until `MAIL` follows; change the hex there, never in a
template.

## Context

| Name | Audience | Notes |
|---|---|---|
| `audience` | both | `"invitee"` or `"host"`. |
| `kind` | both | The kind name, as in the file name. |
| `lang` | both | The site language for `<html lang>`. |
| `tok` | both | `notify/tokens.mail_tokens()`: `paper`, `paper-2`, `sunk`, `line`, `ink`, `ink-2`, `accent`, `accent-ink`, `focus`. |
| `brand` | both | `brand.mail_brand(...)`: `name`, `logo_url`, `logo_plated`, `logo_dark_url`, `logo_width`, `logo_height`, `primary_color` (the button fill after the mail rule, `brand.mail_fill`: near-white label, a light fill darkened to 4.5:1), `button_text_color`, `link_color`, `footer_text`, `show_powered_by`. |
| `subject` | both | The subject, used as the HTML `<title>`. |
| `booking` | booking kinds | PublicBooking (plan 3.2). Used: `event_title`, `status`, `location_type`, `join_url`. |
| `when_text` | booking kinds | Start to end in the recipient's zone, one line. |
| `day_text`, `time_text`, `start_text` | booking kinds | The well's day line, time line with the zone, start time. A meeting across midnight: `day_text` is `when_text`, `time_text` is empty. |
| `where_text` | booking kinds | The place in words ("Jitsi video", the address, "Google Meet"). |
| `link_to_follow` | booking kinds | A Google Meet link is not made yet. |
| `host_names`, `short_date`, `pending`, `ics_attached` | booking kinds | As before; `short_date` is for subjects only. |
| `manage_token_url` | invitee | `https://<site>/book/r#<token>`; missing means no manage sentence. |
| `invitee_first_name` | invitee | Kept for older callers. |
| `invitee`, `answers`, `booking_url` | host | `{name, email}`; `[{label, value}]`; `https://<site>/scheduler/bookings/<uid>`. |
| `old_when_text` | rescheduled | The "Was:" line, struck through. |
| `reason`, `who_cancelled`, `book_again_url` | cancelled | Reason row; host people line; invitee button when the event type is still open. |
| `relative`, `short_time` | reminder | "tomorrow", "in about 3 hours". |
| `host_name`, `provider`, `integrations_url` | calendar_reconnect | The host's name, the provider (Google), the Integrations page. |

## How to add a kind

1. Name it. The kind is the file stem after `bp_scheduler_`, for example `waitlist`.
2. Write `bp_scheduler_<kind>.html`. Start with `{%- extends "benchpress_scheduler/templates/emails/bp_scheduler/layout.html" -%}`
   and fill the blocks the layout reads (see Files): `preheader`, `heading`, `people`, `button` (a key the layout
   turns into a URL: `join`, `booking`, `book_again`, `integrations`), `button_label`, and only the optional blocks the
   mail needs. Escape every variable with `|e` and guard every optional one. No colour, no `|safe`, no new style
   block: style lives in `macros.html`.
3. Write the text twin `bp_scheduler_<kind>.txt` extending `bp_scheduler/layout.txt`, with the same blocks and the
   same words. It is plain text, so it is not escaped.
4. Send it from Python the way `notify/mail.py` `run_job` does: build the context (every key either template reads),
   render the HTML with `mail.render(kind, ctx)` and call `frappe.sendmail(message=html, content=html,
   template=mail.template_name(kind), args=ctx, wrapper=mail.WRAPPER, add_css=False, ...)`. `args` must be the same
   context, or the text part prints `{{ name }}`. A booking mail also needs a subject in `mail.subject_for` and, if
   an action sends it, an entry in `KIND_BY_ACTION` and `SEND_WHEN`.
5. Add the kind to `KINDS` in `tests/test_mail_layout.py` (and its sample values in `sample()`), to
   `MAIL_KINDS` in `demo/tools.py`, and to the context table above. Then run the tests and the renderer below, and
   look at the output at 375 px and 600 px.

## How to run the renderer

`demo/tools.py` `render_mails` (not whitelisted: the command line only) renders every kind for both audiences, the
variants a booking can take (a pending move, a video link to follow, declined, expired) and four brands (`default`;
`logo`, Demo Co with the demo logo; `teal`, `#0F8C80`; `amber`, `#F59E0B`). Each mail goes through the path the
Email Queue uses: `mail.render`, then Frappe's `get_formatted_html(..., wrapper=mail.WRAPPER, add_css=False)`, so
Premailer runs. It reads only: no database row is written and nothing is sent.

```
env/benchl --site scheduler.localhost execute benchpress_scheduler.demo.tools.render_mails \
  --kwargs "{'base_url': 'http://scheduler.localhost:8020'}"
```

`base_url` is where the logo is loaded from; leave it out and the logo URL is the site URL as the bench container
sees it (port 8000), which a browser on the host cannot open. The output goes to `app/_mail_render/` (gitignored;
the folder is emptied of `.html`, `.txt` and `index.json` first):

| File | What it is |
|---|---|
| `<brand>-<kind>-<audience>[-<variant>].html` | The HTML part as it ships. |
| `<...>.nostyle.html` | The same with every `<style>` block removed, for clients that strip it (EML-12). |
| `<...>.txt` | The written text twin. |
| `index.json` | One entry per mail: files, kind, audience, brand, variant, subject, button fill, sizes in bytes, and the largest HTML size. |

qa copies the folder to `qa/emails/` and takes the screenshots (light and forced dark, 375 px and 600 px). In
Python, `mail_render_set()` returns the same set in memory and `mail_pipeline(kind, ctx)` renders one context.

## Tests

| Module | Checks |
|---|---|
| `test_mail_layout` | Files and layout, the token dict against `tokens.css`, no colour literal, escaping, content order, the text twin, hostile input, links, the queued mail is `multipart/alternative`, redaction. |
| `test_mail_brand` | The tenant colour rule against `brand-vectors.json`, classic Outlook, forced dark, the preheader, accessibility, the logo size. |
| `test_mail_copy` | No dash, middle dot, emoji or buzzword in templates, subjects and rendered parts; label and footer sizes. |
| `test_mail_render` | Every mail of the render set: under 102,000 bytes, no `{{`, no `/desk` link, `lang` and `role="presentation"` on every table, the no-style pass, no unescaped hostile value after Premailer, no tool or product name, the renderer's files and index. |

Run alone, `test_mail_render` also runs the token dict test, the multipart test and the brand vector test, so one
command checks the mail:

```
env/benchl --site scheduler.localhost run-tests --app benchpress_scheduler --module benchpress_scheduler.tests.test_mail_render
```

Every mail module (`MAIL_MODULES` in `test_mail_render.py`) is also run one by one with `--module`.
