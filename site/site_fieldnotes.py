"""Research fieldnotes: load fieldnotes/*.md, render safe HTML with pipe tables, and build index/detail pages."""

import html
import pathlib
import re

from site_render import (
    REPO,
    _BOLD,
    _SPAN,
    _UNSAFE_CHARS,
    authors_html,
    draft_banner,
    head,
    page_footer,
    page_hero,
    safe_url,
)

BANNER = (
    "<p class=note role=note><b>Research fieldnote</b> &mdash; author text, not evaluated "
    "or verified by the official evaluator. Official results never come from fieldnotes and "
    "fieldnotes never move a record.</p>"
)

_FILENAME_DATE = re.compile(r"^(\d{4}-\d{2}-\d{2})-[a-z0-9][a-z0-9-]*$")
_SEP_CELL = re.compile(r"^:?-{2,}:?$")
_SIBLING_NOTE = re.compile(r"^([a-z0-9][a-z0-9-]*)\.md(#.*)?$")


def parse_frontmatter(text):
    """Parse minimal YAML frontmatter between leading --- markers. Returns (meta, body)."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, text
    end = None
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            end = i
            break
    if end is None:
        return {}, text
    meta = {}
    for line in lines[1:end]:
        if ":" not in line:
            continue
        k, v = line.split(":", 1)
        k = k.strip().lower()
        v = v.strip().strip('"').strip("'")
        if k == "related_tasks":
            v = [t.strip().strip('"').strip("'") for t in v.strip("[]").split(",") if t.strip()]
        meta[k] = v
    return meta, "\n".join(lines[end + 1:]).lstrip("\n")


def load_fieldnotes(root):
    """Return fieldnotes sorted newest first."""
    d = pathlib.Path(root) / "fieldnotes"
    if not d.is_dir():
        return []
    out = []
    for p in sorted(d.glob("*.md")):
        stem = p.stem
        text = p.read_text(encoding="utf-8")
        meta, body = parse_frontmatter(text)
        m = _FILENAME_DATE.match(stem)
        date = meta.get("date") or (m.group(1) if m else "")
        author = meta.get("author") or ""
        authors = [a.strip() for a in author.split(",") if a.strip()] if isinstance(author, str) else list(author)
        out.append({
            "slug": stem,
            "path": f"fieldnotes/{p.name}",
            "href": f"fieldnotes/{stem}.html",
            "title": meta.get("title") or stem,
            "authors": authors,
            "date": date,
            "kind": meta.get("kind") or "note",
            "related_tasks": meta.get("related_tasks") if isinstance(meta.get("related_tasks"), list) else [],
            "body": body,
        })
    out.sort(key=lambda n: (n["date"], n["slug"]), reverse=True)
    return out


def _fn_bold(s):
    out, pos = [], 0
    for m in _BOLD.finditer(s):
        out.append(html.escape(s[pos:m.start()]))
        out.append(f"<b>{html.escape(m.group(1))}</b>")
        pos = m.end()
    out.append(html.escape(s[pos:]))
    return "".join(out)


def _resolve_fieldnote_url(url):
    """Resolve sibling fieldnote links and ../ repo-relative links safely."""
    m = _SIBLING_NOTE.fullmatch(url)
    if m:
        return f"{m.group(1)}.html{m.group(2) or ''}", True
    if url.startswith("../"):
        rel = url[3:].lstrip("/")
        if rel and ".." not in rel.split("/"):
            return f"{REPO}/{rel}", False
    return url, False


def _fn_link(text, url):
    resolved, is_local = _resolve_fieldnote_url(url)
    try:
        href = safe_url(resolved, allow_relative=is_local)
    except ValueError:
        return html.escape(f"[{text}]({url})")
    rel_attr = "" if is_local else ' rel="nofollow noopener noreferrer ugc"'
    return f'<a href="{href}"{rel_attr}>{_fn_bold(text)}</a>'


def _fn_inline(s):
    """Inline Markdown for fieldnotes: code spans, links (with relative resolution), and bold."""
    tokens = []

    def stash(html_piece):
        key = f"\x00{len(tokens)}\x00"
        tokens.append(html_piece)
        return key

    parts, pos = [], 0
    for m in _SPAN.finditer(s):
        parts.append(html.escape(s[pos:m.start()]))
        code, text, url = m.groups()
        if code is not None:
            parts.append(stash(f"<code>{html.escape(code)}</code>"))
        elif m.start() > 0 and s[m.start() - 1] == "!":
            parts.append(html.escape(m.group(0)))
        else:
            parts.append(stash(_fn_link(text, url)))
        pos = m.end()
    parts.append(html.escape(s[pos:]))
    joined = "".join(parts)
    joined = _BOLD.sub(lambda m: f"<b>{m.group(1)}</b>", joined)
    return re.sub(r"\x00(\d+)\x00", lambda m: tokens[int(m.group(1))], joined)


def _split_row(line):
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|"):
        s = s[:-1]
    return [c.strip() for c in s.split("|")]


def _is_sep_row(line):
    cells = _split_row(line)
    return bool(cells) and all(_SEP_CELL.match(c) for c in cells)


def _render_table(header, rows):
    ths = "".join(f"<th>{_fn_inline(c)}</th>" for c in header)
    trs = "".join("<tr>" + "".join(f"<td>{_fn_inline(c)}</td>" for c in r) + "</tr>" for r in rows)
    return (
        "<div class=boardwrap tabindex=0 role=region aria-label='Fieldnote table'>"
        f"<table class=board><thead><tr>{ths}</tr></thead><tbody>{trs}</tbody></table></div>"
    )


def render_fieldnote_md(md):
    """Render fieldnote Markdown safely: join wrapped lines/bullets, resolve relative links, escape tables."""
    md = _UNSAFE_CHARS.sub("", str(md).removeprefix("\ufeff"))
    lines = md.splitlines()
    out = []
    para = []
    list_items = []
    in_code = False
    code_lines = []
    i = 0

    def flush_para():
        if para:
            out.append("<p>" + _fn_inline(" ".join(para)) + "</p>")
            para.clear()

    def flush_list():
        if list_items:
            out.append("<ul>" + "".join("<li>" + _fn_inline(" ".join(it)) + "</li>" for it in list_items) + "</ul>")
            list_items.clear()

    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if stripped.startswith("```"):
            if in_code:
                out.append("<pre>" + "\n".join(html.escape(c) for c in code_lines) + "</pre>")
                code_lines.clear()
                in_code = False
            else:
                flush_para()
                flush_list()
                in_code = True
            i += 1
            continue
        if in_code:
            code_lines.append(line)
            i += 1
            continue
        if not stripped:
            flush_para()
            flush_list()
            i += 1
            continue
        if "|" in line and i + 1 < len(lines) and "|" in lines[i + 1] and _is_sep_row(lines[i + 1]):
            flush_para()
            flush_list()
            header = _split_row(line)
            i += 2
            rows = []
            while i < len(lines) and "|" in lines[i] and lines[i].strip():
                rows.append(_split_row(lines[i]))
                i += 1
            out.append(_render_table(header, rows))
            continue
        m_head = re.match(r"(#{1,4})\s+(.*)", line)
        if m_head:
            flush_para()
            flush_list()
            lvl = min(len(m_head.group(1)) + 2, 5)
            out.append(f"<h{lvl}>{_fn_inline(m_head.group(2))}</h{lvl}>")
            i += 1
            continue
        m_bullet = re.match(r"\s*[-*]\s+(.*)", line)
        if m_bullet:
            flush_para()
            list_items.append([m_bullet.group(1).strip()])
            i += 1
            continue
        if list_items:
            list_items[-1].append(stripped)
            i += 1
            continue
        para.append(stripped)
        i += 1

    flush_para()
    flush_list()
    if in_code:
        out.append("<pre>" + "\n".join(html.escape(c) for c in code_lines) + "</pre>")
    return "\n".join(x for x in out if x)


def fieldnotes_index_page(board, notes):
    status = board["status"]
    crumbs = (("Board", "index.html"), ("Fieldnotes", None))
    parts = [
        head("Fieldnotes | Decoder Challenge", rel="", path="fieldnotes.html",
             description="Research fieldnotes, negative results, and off-board pilot measurements."),
        draft_banner(status),
        page_hero("Fieldnotes", "Negative results, literature reimplementations, and pilot measurements.", "", "fieldnotes.html", crumbs),
        "<main class=wrap id=main tabindex=-1>",
        BANNER,
    ]
    if not notes:
        parts.append("<p>No fieldnotes yet.</p>")
    else:
        parts.append("<ul class=points>")
        for n in notes:
            by = authors_html(n["authors"]) if n["authors"] else "unknown"
            meta = f"{html.escape(n['date'])} &middot; {by}" if n["date"] else by
            kind = f" <span class='lvl baseline'>{html.escape(n['kind'])}</span>" if n["kind"] and n["kind"] != "note" else ""
            parts.append(
                f"<li><a href='{html.escape(n['href'])}'>{html.escape(n['title'])}</a>{kind} "
                f"<span class=note>({meta})</span></li>"
            )
        parts.append("</ul>")
    parts.append("</main>" + page_footer("") + "</body></html>")
    return "\n".join(parts)


def fieldnote_detail_page(board, note):
    status = board["status"]
    rel = "../"
    crumbs = (("Board", f"{rel}index.html"), ("Fieldnotes", f"{rel}fieldnotes.html"), (note["title"], None))
    by = authors_html(note["authors"]) if note["authors"] else "unknown"
    lead = f"{html.escape(note['date'])} &middot; {by}" if note["date"] else by
    task_links = []
    for t in note.get("related_tasks") or []:
        if t in board["tasks"]:
            task_links.append(f"<a href='{rel}tasks/{html.escape(t)}.html'><code>{html.escape(t)}</code></a>")
    parts = [
        head(f"{note['title']} | Decoder Challenge", rel=rel, path=note["href"],
             description=f"Research fieldnote: {note['title']}"),
        draft_banner(status),
        page_hero(html.escape(note["title"]), lead, rel, "fieldnotes.html", crumbs),
        "<main class=wrap id=main tabindex=-1>",
        BANNER,
    ]
    if task_links:
        parts.append(f"<p class=note><b>Related tasks:</b> {', '.join(task_links)}</p>")
    parts.append(f"<article class=note-body>{render_fieldnote_md(note['body'])}</article>")
    parts.append(f"<p class=note><a href='{REPO}/{html.escape(note['path'])}'>View Markdown source on GitHub</a></p>")
    parts.append("</main>" + page_footer(rel) + "</body></html>")
    return "\n".join(parts)
