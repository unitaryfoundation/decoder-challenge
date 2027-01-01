# Provenance: copied from unitaryfoundation/synthesis-challenge
#   path: site/site_render.py
#   commit: f1db4f9bdf684a7c9e82f06eed2b4baf9b363f89
#   adapted: decoder site constants, the submit link, and attempt-ledger FAQ and glossary links in the navigation;
#     md_to_html tokenises inline Markdown before escaping each piece, links only to absolute http(s) URLs
#     through safe_url, keeps image syntax literal, caps headings at h5, and drops a leading byte-order mark and
#     control and bidirectional characters; upstream's
#     fieldnotes link not ported (this board has no fieldnotes page); a skip link, the fonts served from the site,
#     a footer block that links the three challenges, the current page marked in the navigation, and breadcrumbs with a lower hero on every page but the board; otherwise unchanged
"""Shared HTML helpers: site URLs, safe URL and JSON embedding, the page head and Markdown.

Also the author formatting, and the hero and footer every page carries.
"""

import html
import json
import pathlib
import re
import urllib.parse

from site_assets import GH_ICON, HERO_FLOW, MARK, UF_LOGO

REPO_ROOT = "https://github.com/unitaryfoundation/decoder-challenge"
REPO = REPO_ROOT + "/blob/main"
# Public base URL of the deployed site: canonical URLs, share tags and the
# sitemap. The board is served from the repository's GitHub Pages URL.
SITE_URL = "https://unitaryfoundation.github.io/decoder-challenge"
SITE_NAME = "Decoder Challenge"
SITE_DESCRIPTION = (
    "An open, automatically evaluated leaderboard for quantum error-correction decoders: every "
    "entry runs in an isolated container on fresh shots of pinned memory experiments and is "
    "ranked by block logical failure rate."
)

# The preview card build.py draws (site_og_image.py), below SITE_URL.
OG_IMAGE_PATH = "og-image.png"
OG_IMAGE_ALT = "Decoder Challenge: better decoders for quantum error correction"

# The Unitary Foundation's challenges: name, URL and one line each. The footer lists all three, so the
# same block can go on each of the three sites.
CHALLENGES = (
    ("QEC Challenge", "https://qecchallenge.com/", "Find better quantum error-correcting codes."),
    ("Decoder Challenge", SITE_URL + "/", "Build better decoders for those codes."),
    ("Synthesis Challenge", "https://unitaryfoundation.github.io/synthesis-challenge/",
     "Find cheaper fault-tolerant circuits for Hamiltonian evolution."),
)

# Plausible's per-site script URL is public configuration, not a secret. None
# until the board has its own analytics site; then no analytics script is sent.
PLAUSIBLE_SCRIPT_SRC = None

_SAFE_SLUG = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
_SAFE_DATA_SCRIPT_ID = re.compile(r"[A-Za-z][A-Za-z0-9_-]*")


def safe_url(value, *, allow_relative=True):
    """Return an attribute-escaped HTTP(S) or local URL, rejecting active schemes and parser-confusing controls.

    Use this for submission-derived destinations; escaping alone does not
    reject active schemes such as ``javascript:``.

    """
    value = str(value)
    if not value or any(ord(c) < 0x20 or ord(c) == 0x7F for c in value):
        raise ValueError(f"unsafe URL: {value!r}")
    if value.startswith("//") or "\\" in value:
        raise ValueError(f"unsafe URL: {value!r}")
    parsed = urllib.parse.urlsplit(value)
    if parsed.scheme:
        if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
            raise ValueError(f"unsafe URL scheme: {value!r}")
    elif not allow_relative:
        raise ValueError(f"relative URL not allowed: {value!r}")
    return html.escape(value, quote=True)


def json_for_html(value, **kwargs):
    """Serialize JSON for an HTML raw-text context.

    JSON string escaping alone does not protect a ``<script>`` element because
    the HTML parser recognizes ``</script>`` before JavaScript/JSON parsing.
    Neutralize every HTML-significant character plus JavaScript's historical
    line separators in one shared helper used by every embedded data block.
    """
    encoded = json.dumps(value, **kwargs)
    for char, replacement in (
        ("&", "\\u0026"),
        ("<", "\\u003c"),
        (">", "\\u003e"),
        ("\u2028", "\\u2028"),
        ("\u2029", "\\u2029"),
    ):
        encoded = encoded.replace(char, replacement)
    return encoded


def json_data_script(element_id, value, **kwargs):
    """Return an inert, parseable JSON data element safe against ``</script>``."""
    if not _SAFE_DATA_SCRIPT_ID.fullmatch(element_id):
        raise ValueError(f"unsafe JSON data element id: {element_id!r}")
    payload = json_for_html(value, **kwargs)
    return f'<script id="{element_id}" type="application/json">{payload}</script>'


def plausible_snippet(custom_properties=None):
    """Plausible's cookie-free tracker plus conservative site-wide options.

    The properties describe public page content, never a visitor.  Encoding the
    options as JSON and escaping ``<`` keeps values safe inside an inline script
    even if a future submission-controlled label contains HTML-like text.
    """
    if not PLAUSIBLE_SCRIPT_SRC:
        return ""
    options = {"outboundLinks": True, "fileDownloads": True}
    if custom_properties:
        options["customProperties"] = custom_properties
    encoded = json_for_html(options, sort_keys=True, separators=(",", ":"))
    return (
        "<!-- Privacy-friendly analytics by Plausible -->"
        f'<script async src="{html.escape(PLAUSIBLE_SCRIPT_SRC, quote=True)}">'
        "</script><script>"
        "window.plausible=window.plausible||function(){"
        "(plausible.q=plausible.q||[]).push(arguments)},"
        "plausible.init=plausible.init||function(i){plausible.o=i||{}};"
        f"plausible.init({encoded})</script>"
    )


def discovery_meta(title, path, description):
    """Return the description, canonical URL and OpenGraph/Twitter tags.

    ``path`` is the page's path below SITE_URL ("" for the board). Twitter
    reads the title and description from the og: tags.
    """
    url = html.escape(f"{SITE_URL}/{path}", quote=True)
    t = html.escape(title, quote=True)
    dsc = html.escape(description, quote=True)
    return (
        f'<meta name=description content="{dsc}">'
        f'<link rel=canonical href="{url}">'
        f'<meta property=og:type content=website><meta property=og:site_name content="{SITE_NAME}">'
        f'<meta property=og:title content="{t}"><meta property=og:description content="{dsc}">'
        f'<meta property=og:url content="{url}">'
    )


def share_image_meta():
    """Return the tags that show the preview card (site_og_image.py) beside a shared link."""
    return (
        f'<meta property=og:image content="{SITE_URL}/{OG_IMAGE_PATH}">'
        "<meta property=og:image:type content=image/png>"
        "<meta property=og:image:width content=1200><meta property=og:image:height content=630>"
        f'<meta property=og:image:alt content="{html.escape(OG_IMAGE_ALT, quote=True)}">'
        "<meta name=twitter:card content=summary_large_image>"
    )


def head(title, rel="", page_properties=None, path=None, description=None):
    """Return the page head.

    Pass ``path`` (below SITE_URL) to give the page a canonical URL and share
    tags; ``description`` defaults to the site's.
    """
    return "".join(
        [
            "<!doctype html><html lang=en><head><meta charset=utf-8>",
            '<meta name=viewport content="width=device-width,initial-scale=1">',
            f"<title>{html.escape(title)}</title>",
            discovery_meta(title, path, description or SITE_DESCRIPTION) if path is not None else "",
            share_image_meta(),
            f'<link rel=icon type="image/svg+xml" href="{rel}favicon.svg">',
            f'<link rel="alternate" type="application/rss+xml" title="{SITE_NAME} official results" href="{SITE_URL}/feed.xml">',
            f'<link rel=stylesheet href="{rel}style.css">',
            plausible_snippet(page_properties),
            '</head><body><a class=skip href="#main">Skip to content</a>',
        ]
    )


_SPAN = re.compile(r"`([^`\n]+)`|\[([^\]\n]{1,200})\]\(([^()\s]{1,2000})\)")
_BOLD = re.compile(r"\*\*(.+?)\*\*")
_UNSAFE_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u202a-\u202e\u2066-\u2069]")


def _md_bold(s):
    """Plain text with **bold**: the text between and inside the markers is escaped on its own."""
    out, pos = [], 0
    for m in _BOLD.finditer(s):
        out.append(html.escape(s[pos:m.start()]))
        out.append(f"<b>{html.escape(m.group(1))}</b>")
        pos = m.end()
    out.append(html.escape(s[pos:]))
    return "".join(out)


def _md_link(text, url):
    """A link to an absolute http(s) URL, or the Markdown as literal text for any other destination."""
    try:
        href = safe_url(url, allow_relative=False)
    except ValueError:
        return html.escape(f"[{text}]({url})")
    return f'<a href="{href}" rel="nofollow noopener noreferrer ugc">{_md_bold(text)}</a>'


def _md_inline(s):
    """Inline Markdown: code spans, links and bold.

    Code spans and links are cut out first, left to right, and bold applies only to the plain text
    between them and inside a link's text (upstream's ordering), so a `**` can never open a tag in
    one span and close it in another, nor reach into an href, and the output is always well nested.
    A link preceded by `!` is image syntax and stays literal text. Every piece of text is escaped on
    its own."""
    out, pos = [], 0
    for m in _SPAN.finditer(s):
        out.append(_md_bold(s[pos:m.start()]))
        code, text, url = m.groups()
        if code is not None:
            out.append(f"<code>{html.escape(code)}</code>")
        elif m.start() > 0 and s[m.start() - 1] == "!":
            out.append(html.escape(m.group(0)))  # an image stays literal text, never a link to the picture
        else:
            out.append(_md_link(text, url))
        pos = m.end()
    out.append(_md_bold(s[pos:]))
    return "".join(out)


def md_to_html(md):
    """Render the small Markdown subset allowed in entry notes (notes/<id>.md) as HTML.

    Headings (# to ####, shown as h3 to h5 under the page's own h2), paragraphs,
    bullet lists, **bold**, inline code, fenced code blocks and links to
    absolute http or https URLs. A note is contributor text, so nothing in it
    can reach the page as markup: raw HTML, a javascript:, data: or relative
    link, an image and anything else outside the subset render as literal,
    escaped text, and control and bidirectional-override characters are
    dropped, as is a leading byte-order mark. Links carry rel=nofollow
    noopener noreferrer ugc. Not supported, so shown as text: ~~~ fences,
    numbered lists, and URLs containing parentheses.
    """
    md = _UNSAFE_CHARS.sub("", str(md).removeprefix("\ufeff"))
    out, in_code, in_list, para = [], False, False, []

    def flush_para():
        if para:
            out.append("<p>" + " ".join(para) + "</p>")
            para.clear()

    def close_list():
        nonlocal in_list
        if in_list:
            out.append("</ul>")
            in_list = False

    for line in md.splitlines():
        if line.strip().startswith("```"):
            flush_para()
            close_list()
            out.append("<pre>" if not in_code else "</pre>")
            in_code = not in_code
            continue
        if in_code:
            out.append(html.escape(line))
            continue
        m = re.match(r"(#{1,4})\s+(.*)", line)
        if m:
            flush_para()
            close_list()
            lvl = min(len(m.group(1)) + 2, 5)  # note h1 -> page h3, capped at h5
            out.append(f"<h{lvl}>{_md_inline(m.group(2))}</h{lvl}>")
            continue
        if re.match(r"\s*[-*]\s+", line):
            flush_para()
            if not in_list:
                out.append("<ul>")
                in_list = True
            out.append("<li>" + _md_inline(re.sub(r"\s*[-*]\s+", "", line, count=1)) + "</li>")
            continue
        if not line.strip():
            flush_para()
            close_list()
            continue
        para.append(_md_inline(line.strip()))
    flush_para()
    close_list()
    if in_code:
        out.append("</pre>")
    return "\n".join(out)


def authors_html(lst):
    """Render authors: a GitHub handle as a profile link, anything else as plain text.

    A GitHub handle is written with a leading '@' in the data and rendered as a
    profile link; anything else (a paper-author surname or citation string) is
    plain text. So '@vprusso' links, but 'Kitaev' does not.
    """
    out = []
    for a in lst:
        h = a.strip()
        if h.startswith("@") and re.fullmatch(r"@[A-Za-z0-9-]+", h):
            out.append(f'<a href="https://github.com/{h[1:]}">{h}</a>')
        else:
            out.append(html.escape(h))
    return " and ".join(out)


def authors_compact(lst):
    """Return the board's compact one-line author display.

    Compact author display for the board so every row is one line: GitHub
    handles (short) and single authors render in full; multi-author literature
    collapses to 'Surname et al.'. The full list is on the detail page and in
    the cell's hover title.
    """
    if len(lst) == 1 or all(a.strip().startswith("@") for a in lst):
        return authors_html(lst)
    surname = html.escape(lst[0].split(",")[0].strip())
    return f"{surname} <span class=etal>et al.</span>"


def draft_banner(status):
    """The banner every page carries while the suite is not frozen."""
    if status == "frozen":
        return ""
    return ("<div class=draftbar><div class=wrap><b>Draft.</b> The suite is not frozen: shot budgets, caps, "
            "the baselines' iteration count and the significance bar can still change, and no result here is "
            "final.</div></div>")


NAV = (("index.html", "Board"), ("significant-records.html", "Significant records"),
       ("compare.html", "Compare"), ("attempts.html", "Attempt ledger"), ("rules.html", "Rules"), ("faq.html", "FAQ"),
       ("glossary.html", "Glossary"), ("references.html", "References"))


def breadcrumbs(crumbs):
    """The path from the board to this page, from (name, link) pairs; the page itself has no link."""
    items = "".join(f'<li><a href="{html.escape(href, quote=True)}">{html.escape(name)}</a></li>' if href else
                    f"<li>{html.escape(name)}</li>" for name, href in crumbs)
    return f'<nav class=crumbs aria-label="Breadcrumb"><ol role=list>{items}</ol></nav>' if items else ""


def page_hero(title, lead, rel="", current=None, crumbs=()):
    """Return the hero banner: brand, title, lead and the top navigation, with the link to ``current`` marked.

    A page with ``crumbs``, so every page but the board, has them above its title, and a lower hero."""
    links = "".join(f'<a href="{rel}{page}"{" aria-current=page" if page == current else ""}>{name}</a>'
                    for page, name in NAV)
    return (
        f"<header class={'\"hero compact\"' if crumbs else 'hero'}>" + HERO_FLOW + "<div class=wrap>"
        "<div class=brand>"
        "<span class=brandmark>"
        '<a href="https://unitary.foundation" '
        f'aria-label="Unitary Foundation">{UF_LOGO}</a>'
        "</span>"
        f'<a class="lbcta herocta" href="{REPO}/SUBMIT.md">Submit a decoder</a>'
        "</div>"
        f"{breadcrumbs(crumbs)}<h1>{title}</h1>"
        f"<p>{lead}</p>"
        "<nav class=topnav>"
        f"{links}"
        f'<a href="{REPO_ROOT}">{GH_ICON}GitHub</a>'
        "</nav>"
        "</div></header>"
    )


def suite_line(version):
    """The footer's suite version, with a link to the changelog that says what it judged results by."""
    return f'Suite {html.escape(version)} (<a href="{REPO}/CHANGELOG.md">changelog</a>)'


def challenges_block():
    """The footer's list of the three challenges, the same on each of their sites."""
    items = "".join(f'<li><a href="{url}">{name}</a><span>{line}</span></li>' for name, url, line in CHALLENGES)
    return f'<nav class=challenges aria-label="Unitary Foundation challenges"><ul>{items}</ul></nav>'


def page_footer(rel=""):
    suite = json.loads((pathlib.Path(__file__).resolve().parent.parent / "suite" / "suite.json").read_text())
    return (
        "<footer class=foot><div class=footmain>"
        "<div class=footbrand><div class=fb>"
        f'<svg width=34 height=34 viewBox="0 0 64 64" aria-hidden="true">{MARK}'
        "</svg><span>Decoder Challenge</span></div>"
        "<p>An open, automatically evaluated leaderboard for quantum error-correction "
        "decoders.</p></div>"
        "<nav class=footlinks>"
        f'<a href="{REPO_ROOT}">{GH_ICON}GitHub</a>'
        f'<a href="{REPO}/SUBMIT.md">Submit</a>'
        f'<a href="{rel}rules.html">Rules</a>'
        f'<a href="{rel}faq.html">FAQ</a>'
        f'<a href="{rel}leaderboard.json">leaderboard.json</a>'
        f'<a href="{rel}leaderboard.csv">leaderboard.csv</a>'
        f'<a href="{rel}feed.xml">RSS</a>'
        f'<a href="{rel}references.html">References</a>'
        f'<a href="{rel}fieldnotes.html">Fieldnotes</a>'
        "</nav></div>"
        + challenges_block() +
        "<div class=footbar>&copy; 2026 &middot; Built by "
        '<a href="https://unitary.foundation">Unitary Foundation</a> '
        f'&middot; <a href="{REPO}/LICENSE">Apache 2.0</a> &middot; {suite_line(suite['version'])}</div></footer>'
    )
