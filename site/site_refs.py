# Provenance: copied from unitaryfoundation/synthesis-challenge
#   path: site/site_refs.py
#   commit: f1db4f9bdf684a7c9e82f06eed2b4baf9b363f89
#   adapted: decoder page title and description; refs.bib is read from the build's root, not at import;
#     a bib url field links only through safe_url; the navigation marks the page; otherwise unchanged; ported multi-word surname matching (4ca9434)
"""The bibliography: refs.bib parsed from the build's root, inline citations, and the references page."""

import html
import os
import re
import urllib.parse

from site_render import REPO, draft_banner, head, page_footer, page_hero, safe_url

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load_refs(root=ROOT):
    """Parse refs.bib into an ordered list of entries.

    Each entry is a dict of lowercased field -> value plus 'key' and 'type'.
    No external dependency: a BibTeX file is regular enough that a brace-aware
    scan handles it.
    """
    path = os.path.join(str(root), "refs.bib")
    try:
        text = open(path, encoding="utf-8").read()
    except Exception:
        return []
    entries = []
    for m in re.finditer(r"@(\w+)\s*\{\s*([^,]+),", text):
        typ, key = m.group(1).lower(), m.group(2).strip()
        # capture the entry body by matching balanced braces from the opening {
        i = text.index("{", m.start())
        depth, j = 0, i
        while j < len(text):
            if text[j] == "{":
                depth += 1
            elif text[j] == "}":
                depth -= 1
                if depth == 0:
                    break
            j += 1
        body = text[i + 1 : j]
        fields = {"key": key, "type": typ}
        for fm in re.finditer(r"(\w+)\s*=\s*(\{(?:[^{}]|\{[^{}]*\})*\}|[^,\n]+)", body):
            name, val = fm.group(1).lower(), fm.group(2).strip()
            if name == key.split(",")[0]:  # skip the key token itself
                continue
            val = re.sub(r"\s+", " ", val).strip().strip(",").strip()
            # resolve the few LaTeX accents, then drop all BibTeX braces (they
            # are case-protection markup, not part of the displayed text).
            val = val.replace("{\\'e}", "e").replace("\\'e", "e").replace('{\\"o}', "o").replace('\\"o', "o")
            val = val.replace("{", "").replace("}", "")
            fields[name] = val
        entries.append(fields)
    return entries


def _surnames(author_field):
    """Return the lowercased surnames in a BibTeX 'and'-joined author string.

    Surnames from a BibTeX 'and'-joined author string ('Last, First and ...' or
    'First Last and ...'), lowercased, for loose citation matching.
    A surname may be several words: 'van den Berg, Ewout' gives 'van den berg'.
    In the 'First von Last' form the surname starts at the first lowercase word
    before the last one ('Ewout van den Berg' also gives 'van den berg').
    """
    out = []
    for raw in author_field.split(" and "):
        a = raw.strip()
        if "," in a:
            out.append(a.split(",")[0].strip().lower())
            continue
        words = a.split()
        if not words:
            continue
        start = next((i for i, w in enumerate(words[:-1]) if w[:1].islower()), len(words) - 1)
        out.append(" ".join(words[start:]).lower())
    return [s for s in out if s]


def _match_surnames(toks, surnames):
    """Whether the reference tokens name only authors among surnames.

    Each surname, possibly several words, must match a run of whole tokens.
    The string resolves when at least one surname matches and every token left
    over is short (two characters or fewer, e.g. initials), so a stray 'van' or
    'de' never resolves on its own and a name outside the entry blocks a match.
    """
    phrases = sorted({tuple(s.split()) for s in surnames if s.split()}, key=len, reverse=True)
    i, matched, leftover = 0, False, []
    while i < len(toks):
        for ph in phrases:
            if tuple(toks[i: i + len(ph)]) == ph:
                i += len(ph)
                matched = True
                break
        else:
            leftover.append(toks[i])
            i += 1
    return matched and all(len(t) <= 2 for t in leftover)


def resolve_ref(s, refs):
    """Map a free-text reference string from a submission to a refs.bib key, or None.

    Map a free-text reference string from a submission (e.g. 'arXiv:2504.08887' or
    'Liang, Eberhardt, Chen') to a refs.bib key, or None. Matches by arXiv id or
    DOI when present, else by author surnames (which may be several words, as in
    'van den Berg, Temme').
    """
    low = s.lower()
    # modern (2504.08887) or old-style (quant-ph/9707021) arXiv id
    am = re.search(r"(\d{4}\.\d{4,5}|[a-z-]+(?:\.[a-z]{2})?/\d{7})", low)
    aid = am.group(1) if am else None
    for e in refs:
        if aid and e.get("eprint", "").strip() == aid:
            return e["key"]
        doi = e.get("doi", "").lower()
        if doi and doi in low:
            return e["key"]
    if aid:
        return None
    toks = [t for t in re.split(r"[,\s]+", low) if t]
    for e in refs:
        sn = _surnames(e.get("author", ""))
        if sn and toks and _match_surnames(toks, sn):
            return e["key"]
    return None


def cite(s, refs, rel=""):
    """Render a reference string as a link.

    An arXiv reference links straight to the paper on arXiv; any other reference
    that resolves to a bib entry links to its entry on the references page
    (reachable from the footer too).
    """
    if s.lower().startswith("arxiv:"):
        aid = s.split(":", 1)[1].strip()
        # Link only a complete arXiv identifier.  Free-form provenance strings
        # must never be allowed to supply part of an HTML attribute.
        if not re.fullmatch(r"(?:\d{4}\.\d{4,5}|[a-z-]+(?:\.[a-z]{2})?/\d{7})(?:v\d+)?", aid, re.IGNORECASE):
            return html.escape(s)
        href = safe_url(f"https://arxiv.org/abs/{aid}")
        return f'<a href="{href}">{html.escape(s)}</a>'
    key = resolve_ref(s, refs)
    if key:
        fragment = urllib.parse.quote(key, safe="-._~")
        href = safe_url(f"{rel}references.html#{fragment}")
        return f'<a href="{href}">{html.escape(s)}</a>'
    return html.escape(s)


def _safe_bib_url(e):
    """Return the entry's url field attribute-escaped, or None if it is absent or not an absolute HTTP(S) URL.

    escape() alone would let ``url = {javascript:...}`` build into a live link.
    """
    try:
        return safe_url(e["url"], allow_relative=False) if e.get("url") else None
    except ValueError:
        return None


def ref_target(e):
    """Return the best canonical URL for a reference.

    Best canonical URL for a reference: the journal posting (a real DOI) if
    there is one, else the arXiv abstract, else the arXiv DOI, else whatever
    resource the entry points at (url). None if the entry links nowhere.
    """
    doi = e.get("doi", "")
    is_arxiv_doi = doi.lower().startswith("10.48550/arxiv")
    if doi and not is_arxiv_doi:
        return f"https://doi.org/{doi}"
    if e.get("eprint"):
        return f"https://arxiv.org/abs/{urllib.parse.quote(e['eprint'], safe='/.')}"
    if doi:
        return f"https://doi.org/{doi}"
    if _safe_bib_url(e):
        return e["url"]
    m = re.search(r"https?://[^\s}]+", e.get("howpublished", ""))
    if m:
        return m.group(0)
    return None


def fmt_citation(e, extra=""):
    """Format one reference as HTML.

    One reference, formatted as HTML: bibtag, authors, title, venue/year,
    links, plus an optional trailing block (e.g. the citing codes).
    """
    sn = e.get("author", "")
    authors = " and ".join(a.strip() for a in sn.split(" and ")) if sn else ""
    title = html.escape(e.get("title", e["key"]))
    bits = []
    pages = e.get("pages", "").replace("--", "-")
    if e.get("journal"):
        v = e["journal"]
        if e.get("volume"):
            v += f" {e['volume']}"
        if e.get("number"):
            v += f"({e['number']})"
        if pages:
            v += f":{pages}"
        bits.append(html.escape(v))
    elif e.get("booktitle"):
        v = f"In {e['booktitle']}"
        if pages:
            v += f", pp. {pages}"
        bits.append(html.escape(v))
    if e.get("year"):
        bits.append(html.escape(e["year"]))
    links = []
    if e.get("eprint"):
        links.append(f'<a href="https://arxiv.org/abs/{html.escape(e["eprint"])}">arXiv:{html.escape(e["eprint"])}</a>')
    if e.get("doi"):
        links.append(f'<a href="https://doi.org/{html.escape(e["doi"])}">doi</a>')
    url = _safe_bib_url(e)
    if url and not e.get("eprint") and not e.get("doi"):
        host = re.sub(r"^https?://(www\.)?|/.*$", "", e["url"]) or "link"
        links.append(f'<a href="{url}">{html.escape(host)}</a>')
    out = [f'<div class=ref id="{html.escape(e["key"])}">']
    tgt = ref_target(e)
    key_html = html.escape(e["key"])
    if tgt:
        out.append(f'<a class=refkey href="{html.escape(tgt)}">{key_html}</a>')
    else:
        out.append(f"<span class=refkey>{key_html}</span>")
    out.append("<div class=refbody>")
    if authors:
        sep = "" if authors.endswith(".") else "."
        out.append(f"<span class=refauth>{html.escape(authors)}{sep}</span> ")
    out.append(f"<span class=reftitle>{title}.</span>")
    if bits:
        out.append(f" <span class=refmeta>{'. '.join(bits)}.</span>")
    if links:
        out.append(f" {' &middot; '.join(links)}")
    out.append(extra)
    out.append("</div></div>")
    return "".join(out)




def references_page(status, root=ROOT):
    """Page listing every bib entry."""
    P = [head("References | Decoder Challenge", rel="", path="references.html",
              description="Selected papers and tools behind the Decoder Challenge.")]
    P.append(draft_banner(status))
    P.append(page_hero("References", "Selected papers and tools behind the challenge's tasks, baselines and rules. RULES.md and TRACKS.md link the others.",
                       current="references.html", crumbs=(("Board", "index.html"), ("References", None))))
    P.append("<main class=wrap id=main tabindex=-1>")
    P.append('<p style="color:var(--mut);max-width:60ch">The machine-readable source is '
             f'<a href="{REPO}/refs.bib">refs.bib</a>.</p>')
    for e in sorted(load_refs(root), key=lambda e: e["key"].lower()):
        P.append(fmt_citation(e))
    P.append("</main>" + page_footer() + "</body></html>")
    return "\n".join(P)
