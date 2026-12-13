"""QA helper functions, run through `bench --site <site> execute ...`.

Not whitelisted: these are callable only from the bench CLI, never over HTTP.
"""
import json

import frappe
from frappe.query_builder.functions import Count


# Counter key prefixes (all stored under this site's `<db_name>|` namespace):
#   rl:...                 frappe.rate_limiter decorator counters
#   rate-limit-counter-... site-config rate limit
#   sched_rl:...           the app's own per-email / per-token counters (plan 3.2); if the
#                          app picks another prefix, add it here.
RATE_LIMIT_PREFIXES = ("rl:", "rate-limit-counter-", "sched_rl:")


def reset_rate_limits(quiet=False):
    """Delete this site's rate-limit counters only.

    frappe.cache.get_keys() builds `<db_name>|<prefix>*`, so only the current site's
    counters match; other sites on the shared bench and all non-limiter keys stay.
    """
    n = 0
    for prefix in RATE_LIMIT_PREFIXES:
        keys = frappe.cache.get_keys(prefix)
        n += len(keys)
        frappe.cache.delete_value(list(keys), make_keys=False)
    if not quiet:
        print(f"cleared {n} rate-limit counters on {frappe.local.site}")
    return n


def newest_email_eml(recipient):
    """Print the newest Email Queue message for `recipient` as JSON between markers."""
    rows = frappe.get_all(
        "Email Queue Recipient",
        filters={"recipient": recipient},
        fields=["parent"],
        order_by="creation desc",
        limit=1,
    )
    if not rows:
        return None
    # newest queue entry holding that recipient
    queue = frappe.get_all(
        "Email Queue",
        filters={"name": ["in", [r.parent for r in rows]]},
        fields=["name", "message"],
        limit=1,
    )
    if not queue or not queue[0].message:
        return None
    print("<<EML>>" + json.dumps(queue[0].message) + "<<END>>")
    return queue[0].name


def find_text(pattern: str = "%@example.com%") -> dict:
    """Count rows of the app's doctypes (and its two single doctypes) whose text fields match `pattern`.

    Used by the G2 check: after `demo.load.remove` the answer is {}.
    """
    text_types = ("Data", "Small Text", "Text", "Long Text", "JSON", "Link", "Dynamic Link", "Text Editor", "Code")
    hits = {}
    for dt in frappe.get_all("DocType", filters={"module": "Benchpress Scheduler"}, pluck="name"):
        meta = frappe.get_meta(dt)
        fields = [f.fieldname for f in meta.fields if f.fieldtype in text_types]
        if not fields:
            continue
        if meta.issingle:
            singles = frappe.qb.DocType("Singles")
            n = (
                frappe.qb.from_(singles)
                .select(Count("*"))
                .where(singles.doctype == dt)
                .where(singles.field.isin(fields))
                .where(singles.value.like(pattern))
            ).run()[0][0]
        else:
            n = 0
            for f in fields:
                n += frappe.db.count(dt, {f: ("like", pattern)})
        if n:
            hits[dt] = n
    return hits


# --------------------------------------------------------------------------- mail renderer (T-23, EML-12)
#
#   bench --site <site> execute benchpress_scheduler.demo.tools.render_mails \
#       [--kwargs "{'base_url': '<the site URL as the browser that opens the files reaches it>'}"]
#
# Renders every mail kind for both audiences and four brands through the pipeline the Email Queue uses
# (notify/mail.render, then frappe's get_formatted_html with wrapper=mail.WRAPPER and add_css=False, so Premailer runs)
# and writes, into app/_mail_render/ (gitignored; only app/ is mounted in the bench container):
#   <name>.html          the HTML part as it ships
#   <name>.nostyle.html  the same with every <style> block removed (clients that strip <style>, EML-12)
#   <name>.txt           the written text twin (notify/mail.render_text)
#   index.json           one entry per mail: files, kind, audience, brand, variant, subject, sizes
# Reads only; writes no database row and sends nothing. qa copies the folder to qa/emails/ and screenshots it.

MAIL_KINDS = ("confirmation", "request_received", "rescheduled", "cancelled", "reminder", "calendar_reconnect")
MAIL_SIZE_LIMIT = 102_000  # bytes; Gmail clips a message body above about 102 kB (NF-PRF-05)
DEMO_LOGO = "/assets/benchpress_scheduler/demo/demo-logo.png"
_STYLE_BLOCK = None  # compiled on first use


def mail_brands(base_url=None):
    """The four brands of EML-12, as the input of notify/brand.mail_brand: key -> dict.

    base_url: where the logo is fetched from (default: the site URL as the bench sees it).
    """
    import os

    from frappe.utils import get_url

    from benchpress_scheduler.notify.brand import DEFAULT_PRIMARY

    if base_url and not str(base_url).startswith(("http://", "https://")):
        raise ValueError("base_url must start with http:// or https://")
    logo_file = os.path.join(frappe.get_app_path("benchpress_scheduler"), "public", "demo", "demo-logo.png")
    try:
        from PIL import Image

        with Image.open(logo_file) as image:
            logo_size = image.size
    except Exception:
        logo_size = None
    footer = "Demo Co, 1 Example Street, Example City"
    # the logo on its drawn plate, as a real mail carries it (notify/mail.plated_logo, T-53)
    from benchpress_scheduler.notify.mail import plated_logo

    plated = plated_logo(DEMO_LOGO)
    return {
        "default": {"primary_color": DEFAULT_PRIMARY, "show_powered_by": True},
        "logo": {
            "name": "Demo Co",
            "logo_url": (base_url or get_url()).rstrip("/") + (plated[0] if plated else DEMO_LOGO),
            "logo_plated": bool(plated),
            "logo_size": plated[1] if plated else logo_size,
            "primary_color": DEFAULT_PRIMARY,
            "footer_text": footer,
            "show_powered_by": True,
        },
        "teal": {"name": "Demo Co", "primary_color": "#0F8C80", "footer_text": footer, "show_powered_by": True},
        "amber": {"name": "Demo Co", "primary_color": "#F59E0B", "footer_text": footer, "show_powered_by": True},
    }


def mail_audiences(kind):
    return ("host",) if kind == "calendar_reconnect" else ("invitee", "host")


def mail_variants():
    """(kind, audience, variant name, context overrides): every kind and audience, then the variants a booking can take."""
    for kind in MAIL_KINDS:
        for aud in mail_audiences(kind):
            yield kind, aud, "", {}
    for aud in ("invitee", "host"):
        yield "rescheduled", aud, "pending", {"pending": True}
        yield "confirmation", aud, "link-to-follow", {"link_to_follow": True, "where_text": "Google Meet"}
        for status in ("Declined", "Expired"):
            yield "cancelled", aud, status.lower(), {"booking_status": status}


def mail_context(kind, audience, brand_input, **over):
    """A full context of the shape notify/mail.build_context (or notify/connection.py) gives, with invented values.

    The values come from tests/test_mail_layout.sample, the one sample the mail tests use; the brand, the language
    and the subject are set here the way the real senders set them.
    """
    from benchpress_scheduler.notify import mail
    from benchpress_scheduler.notify.brand import mail_brand
    from benchpress_scheduler.tests.test_mail_layout import sample

    status = over.pop("booking_status", None)
    brand_input = dict(brand_input)
    if kind == "calendar_reconnect":
        brand_input["show_powered_by"] = False  # as notify/connection.py: a mail to the host alone
    ctx = sample(kind, audience, lang=mail.site_language(), brand=mail_brand(brand_input), **over)
    if status:
        ctx["booking"] = {**ctx["booking"], "status": status}
    if kind == "calendar_reconnect":
        ctx["subject"] = f"Connect your {ctx['provider']} account again"
    else:
        ctx["subject"] = mail.subject_for(kind, audience, ctx)
    return ctx


def strip_style(html):
    """The HTML with every <style> element removed (inline styles stay): the no-style pass of EML-12."""
    import re

    global _STYLE_BLOCK
    if _STYLE_BLOCK is None:
        _STYLE_BLOCK = re.compile(r"(?is)<style\b[^>]*>.*?</style\s*>")
    return _STYLE_BLOCK.sub("", html)


def mail_pipeline(kind, ctx):
    """One mail through the shipping path: {subject, html, nostyle, text}. html is get_formatted_html's output."""
    from frappe.email.email_body import get_formatted_html

    from benchpress_scheduler.notify import mail

    account = frappe._dict(footer="", email_id="demo.sender@example.com")
    html = get_formatted_html(
        ctx["subject"], mail.render(kind, ctx), wrapper=mail.WRAPPER, add_css=False, email_account=account
    )
    return {"subject": ctx["subject"], "html": html, "nostyle": strip_style(html), "text": mail.render_text(kind, ctx)}


def mail_render_set(base_url=None):
    """Every mail of the render set, in memory: a list of dicts (name, kind, audience, brand, variant, subject, html,
    nostyle, text). Used by render_mails() and by tests/test_mail_render.py."""
    out = []
    for brand_key, brand_input in mail_brands(base_url).items():
        for kind, aud, variant, over in mail_variants():
            ctx = mail_context(kind, aud, brand_input, **over)
            name = "-".join(p for p in (brand_key, kind, aud, variant) if p)
            out.append({"name": name, "kind": kind, "audience": aud, "brand": brand_key, "variant": variant,
                "primary_color": ctx["brand"]["primary_color"], **mail_pipeline(kind, ctx)})
    return out


def mail_render_dir():
    """app/_mail_render/ (the repository root is the parent of the package; it is the folder mounted in the bench)."""
    import os

    return os.path.join(os.path.dirname(frappe.get_app_path("benchpress_scheduler")), "_mail_render")


def render_mails(out_dir=None, base_url=None, quiet=False):
    """Write the render set to app/_mail_render/ (see the block comment above). Returns the index.

    base_url: the address the logo is loaded from when a browser opens the files. Left out, it is the site URL as
    the bench process sees it, which can differ from the one a browser outside the container reaches (another
    port), so qa passes that one (templates/emails/README.md shows the command).
    """
    import os

    from frappe.utils import now

    out_dir = out_dir or mail_render_dir()
    os.makedirs(out_dir, exist_ok=True)
    for old in os.listdir(out_dir):  # only what this renderer writes
        if old == "index.json" or old.endswith((".html", ".txt")):
            os.remove(os.path.join(out_dir, old))
    entries = []
    for item in mail_render_set(base_url):
        files = {"html": item["name"] + ".html", "nostyle": item["name"] + ".nostyle.html", "text": item["name"] + ".txt"}
        for key, fname in files.items():
            with open(os.path.join(out_dir, fname), "w", encoding="utf-8") as fh:
                fh.write(item[key])
        entries.append({
            "name": item["name"], "kind": item["kind"], "audience": item["audience"], "brand": item["brand"],
            "variant": item["variant"], "subject": item["subject"], "primary_color": item["primary_color"],
            "files": files,
            "bytes": {k: len(item[k].encode("utf-8")) for k in ("html", "nostyle", "text")},
        })
    index = {
        "site": frappe.local.site,
        "generated": now(),
        "pipeline": "notify.mail.render -> frappe.email.email_body.get_formatted_html(wrapper=mail.WRAPPER, add_css=False)",
        "size_limit_bytes": MAIL_SIZE_LIMIT,
        "brands": {k: {kk: vv for kk, vv in v.items() if kk != "logo_size"} for k, v in mail_brands(base_url).items()},
        "count": len(entries),
        "largest_html_bytes": max(e["bytes"]["html"] for e in entries),
        "mails": entries,
    }
    with open(os.path.join(out_dir, "index.json"), "w", encoding="utf-8") as fh:
        json.dump(index, fh, indent=1)
    if not quiet:
        print(f"wrote {len(entries)} mails x 3 files and index.json to {out_dir} (largest HTML {index['largest_html_bytes']} bytes)")
    return index
