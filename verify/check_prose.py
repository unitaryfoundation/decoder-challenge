# Provenance: copied from unitaryfoundation/synthesis-challenge
#   path: verify/check_prose.py
#   commit: f80f39f50670e658179f6884896e9714d8677693
#   adapted: decoder-challenge's top-level directories and file types; decoder-challenge on the public list; the `synth submit` footer rule dropped; weights left out of the added lines;
#     the PR body's unfilled-template rule refuses any `<...>` placeholder left in its prose, the template's placeholder-only code spans, and any placeholder in its Local check
#     paragraph, however the labels are styled; upstream's fieldnote binding on modify and delete, its shared frontmatter parser and its starter/ directory not ported
#     (fieldnotes/ is a trusted path here, so only a maintainer merges a change to it, after reading it, and there is no starter/)
"""Check that a PR body and its notes only point at things a reader can open.

The board's durable value is the evidence trail, and an evidence trail that cites
a file nobody else has is not one. Three habits recur in agent-written submissions
and this check refuses all three:

  * a repo-relative path that does not exist in the PR's own tree (local tooling
    named as if it were committed here);
  * `receipts/`, `build/`, `_site/`, `.venv/` and anything else the repository's
    .gitignore matches, offered as the audit trail -- it is deliberately never
    committed, so the citation cannot be resolved by anyone, ever;
  * an absolute local path (/Users/..., /home/..., /tmp/..., C:\\...).

The escape hatch is the convention good notes already use: name the source
and pin it, e.g. "taken from github.com/org/repo @ 82fb695,
`scripts/trotter.py`". A file that names an external source is trusted to be
citing that source, not this repo. A path under one of this repository's own
top-level directories gets no such excuse.

Also refuses naming a unitaryfoundation repository that is not listed in
PUBLIC_REPOSITORIES (a reader of this public repository may not be able to
open it), in the PR body and notes and, on a pull request, in every line the
change adds and every commit message it carries; leftover tool
scaffolding (HTML comments, unticked checklist boxes, TODO markers, the pull
request template's unfilled placeholders, in the PR body); session
URLs; and a note `notes/<id>.md` whose
`<id>` names no `submissions/<id>/` entry in the tree.

When `--pr-author` is given (CI always passes it), every fieldnote ADDED by the
PR must credit the PR author's handle in its frontmatter `author:` line.
Modified files are exempt (fixing a typo in someone else's note is fine); a
missing author line fails.

Only files CHANGED by the PR are checked: Markdown under `notes/` and
`fieldnotes/`. Either directory may be absent, in which case there is nothing
to check there. `--all` sweeps every committed notes/ and fieldnotes/ file
instead, and `--report PATH` writes the problems as markdown grouped by target,
for a tracking issue.

Usage:
  python3 verify/check_prose.py [--root PATH] [--base origin/main]
                                [--body-file PATH] [--files a.md b.md]
                                [--pr-author LOGIN] [--all] [--report PATH]

Exit status is 0 when nothing is refused and 1 otherwise, including when git
cannot produce the diff (the check fails closed).

The PR body is passed as a FILE, never as a command-line string: it is untrusted
input and must not reach a shell. Standard library only, so it runs under plain
python3 before any environment is installed.
"""

import argparse
import hashlib
import fnmatch
import html
import os
import re
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Label for problems that came from the PR description rather than a committed
# file. Named once because the reporter prints it and the closing hint tests for
# it: a body problem is fixed by editing the PR, not by touching the tree.
BODY_LABEL = "PR body"

# Directories the repo deliberately does not commit: receipts, the built site
# and build output are regenerated from main, never committed. Citing one as
# evidence is unfalsifiable by construction. This floor holds even where the
# root has no .gitignore; the root's .gitignore patterns are added on top.
GITIGNORED = (
    "receipts/",
    "_site/",
    "build/",
    ".venv/",
    "__pycache__/",
    ".pytest_cache/",
)

# unitaryfoundation repositories a reader of this public repository can open.
# Naming any other repository of the organisation, by owner/name or URL, is
# refused: it may be private, and then no outside reader can follow it. Add a
# repository here once it is public.
PUBLIC_REPOSITORIES = frozenset({
    "decoder-challenge", "synthesis-challenge", "qldpc-challenge", "mitiq", "metriq", "metriq-gym", "metriq-data",
    "clifft", "clifft-bench", "ucc", "ucc-bench", "qrack", "pyqrack", "unitary.foundation",
})

# Top-level directories that make a token repo-relative rather than incidental
# prose. Anything starting with one of these must resolve in the tree. The
# never-committed directories are listed so that a bare citation of one is
# recognised as a path and refused.
TOPDIRS = (
    "baselines/",
    "board/",
    "container/",
    "evaluator/",
    "freeze/",
    "hostile/",
    "runner/",
    "schemas/",
    "site/",
    "submissions/",
    "suite/",
    "tests/",
    "verify/",
    "notes/",
    "fieldnotes/",
    ".githooks/",
    ".github/",
) + GITIGNORED

FILE_EXT = (
    ".py",
    ".json",
    ".md",
    ".npz",
    ".npy",
    ".txt",
    ".csv",
    ".tex",
    ".yml",
    ".yaml",
    ".ipynb",
    ".sh",
    ".lean",
    ".log",
    ".pkl",
    ".safetensors",
    ".stim",
    ".dem",
    ".in",
)

ABSOLUTE_LOCAL = re.compile(r"(?:^|[\s(`\"'])((?:/Users/|/home/|/tmp/|/private/tmp/|/var/folders/|~/|C:\\)[\w./\\~-]+)")

# A file may cite an external artifact if it says where that artifact lives.
EXTERNAL_MARKERS = re.compile(
    r"https?://|github\.com|gitlab\.com|zenodo|doi\.org|arxiv\.org/abs|"
    r"upstream repo|authors'? (?:own )?(?:published )?(?:repo|artifact)",
    re.I,
)

SESSION_URL = re.compile(r"claude\.ai/code/session[_/]|chatgpt\.com/c/", re.I)

TEMPLATE_PLACEHOLDER = "unfilled pull request template placeholder"

SCAFFOLDING = (
    ("HTML comment left in the text", re.compile(r"<!--")),
    ("unticked checklist box", re.compile(r"^\s*[-*]\s*\[ \]", re.M)),
    ("TODO/FIXME placeholder", re.compile(r"\b(TODO|FIXME|TBD)\b")),
    # The template's one field without angle brackets: the training regime
    # left as its choice of the two. The `<...>` placeholders are matched in
    # the PR body by unfilled_placeholders below.
    (TEMPLATE_PLACEHOLDER, re.compile(
        r"`general` or `instance_specific`, and why"
        r"|Training regime\W{0,6}general`? or `?instance_specific")),
)

# --- unfilled placeholders in a PR body ---------------------------------------
#
# The template's fields are `<...>` placeholders, and a contributor may restyle a
# label, shorten a placeholder or drop its backticks, so the body is not matched
# field by field. Three rules, each linear in the body's length:
#
#   * prose: any `<...>` outside code (inline code spans and fenced blocks) is a
#     placeholder, unless it is an HTML tag GitHub renders, an autolink or an
#     e-mail address. A comparison such as `a < b` has a space after `<`, and
#     `p<0.01` starts with a digit, so neither is read as one.
#   * inline code spans that hold nothing but placeholders: one worded as a
#     phrase (`<what the decoder does>`) anywhere, and two or more joined, as
#     the Decoder and Tasks fields have them (`<module>:<attribute>`,
#     `<track>.<code>`), on a line that starts with a field label in any
#     styling. Prose that names such a spec mid-paragraph, a path or a flag with
#     a placeholder in it (`submissions/<id>/`, `--decoder <module>:<attribute>`),
#     one bare word (`<id>`) or anything in a fenced block is not refused.
#   * the Local check paragraph: any `<...>` in it, code or not, since its
#     commands are filled with the entry's own id, decoder and regime. The
#     label is found in any styling (`**Local check:**`, `__Local checks__:`,
#     no bold), and the paragraph runs from after the label, past any blank
#     lines that follow it, to the next blank line or the next bold field label.
#
# tests/test_check_prose.py fails when the template gains a placeholder that the
# fills it knows leave behind.

# HTML that GitHub renders in a description, as an opening or closing tag. <code>
# is one, but <track> is not on the list, so `<track>.<code>` stays a placeholder.
HTML_TAGS = frozenset({
    "a", "abbr", "b", "blockquote", "br", "code", "dd", "del", "details", "div", "dl", "dt", "em", "h1", "h2",
    "h3", "h4", "h5", "h6", "hr", "i", "img", "ins", "kbd", "li", "ol", "p", "picture", "pre", "q", "s", "samp",
    "source", "span", "strike", "strong", "sub", "summary", "sup", "table", "tbody", "td", "tfoot", "th", "thead",
    "tr", "tt", "u", "ul", "var",
})
# `<` then a letter, up to 300 characters without another angle bracket, then a
# `>` with no space before it. Bounded, so each `<` costs a fixed amount.
ANGLE_SPAN = re.compile(r"<([A-Za-z_/][^<>]{0,300}?)>")
HTML_TAG = re.compile(r"/?([A-Za-z][A-Za-z0-9]*)(?:\s[^<>]*)?/?\Z")
AUTOLINK = re.compile(r"[A-Za-z][A-Za-z0-9+.-]{1,31}:\S*\Z")
EMAIL = re.compile(r"[^\s@]+@[^\s@]+\Z")
# A code span made of placeholders alone, joined by `.`, `:`, `/` or `-`.
PLACEHOLDER_ONLY = re.compile(r"\s*<[^<>]{1,300}>(?:\s*[.:/-]?\s*<[^<>]{1,300}>)*\s*\Z")
PHRASE = re.compile(r"<[^<>]*[\s,][^<>]*>")
# A line that opens with a field label: `**Decoder:**`, `**Decoder (entry point)**:`,
# `__Tasks:__`, `Decoder:`, in a list item or not.
FIELD_LINE = re.compile(r"[ \t]*(?:[-*+>][ \t]+)?(?:\*\*|__|\*|_)?[A-Z][A-Za-z0-9 ()/-]{0,40}(?:\*\*|__|\*|_)?[ \t]*:")
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
BLANK_LINE = re.compile(r"\n[ \t]*\n")
# The Local check label, in any of the styles Markdown renders as a label. Not
# right after a backtick or another emphasis marker, so prose that quotes the
# label in code is not one.
LOCAL_CHECK_LABEL = re.compile(r"(?<![\w`*])(?:\*\*|__|\*|_)?[ \t]*[Ll]ocal[ \t]+[Cc]hecks?[ \t]*"
                               r"(?:\*\*|__|\*|_)?[ \t]*:[ \t]*(?:\*\*|__|\*|_)?")
# Where the Local check paragraph ends: a blank line, or the next bold label, as
# `**Label:**`, `**Label**:` or the same with underscores.
# One pattern for both, so the search stops at whichever comes first.
PARAGRAPH_END = re.compile(r"\n[ \t]*\n|\*\*[^*\n]{1,60}?(?::\*\*|\*\*[ \t]*:)|__[^_\n]{1,60}?(?::__|__[ \t]*:)")


# What a code span leaves in the prose: not a space, so a placeholder that holds
# one (the template's first, which ends in `instance_specific`) is still read whole.
CODE_MARK = "\x1a"


def _code_spans(text):
    """Split ``text`` into prose and inline code: (prose with each code span marked, [(line start, code)]).

    Fenced blocks (``` or ~~~) are dropped. Inline code spans are matched as CommonMark does: a run
    of n backticks opens a span that the next run of exactly n backticks closes. Each span comes with
    the start of its line, at most 200 characters, enough to tell a field label. Linear: each run's
    closer is found from a table built in one backward pass, and the line start is carried forward."""
    lines, code, fenced = [], [], None
    for line in text.split("\n"):
        m = FENCE.match(line)
        if fenced is None and m:
            fenced = m.group(1)
            lines.append("")
        elif fenced is not None:
            if line.strip().startswith(fenced[0] * len(fenced)) and not line.strip().strip(fenced[0]):
                fenced = None
            lines.append("")
        else:
            lines.append(line)
    prose = "\n".join(lines)
    runs = [(m.start(), m.end()) for m in re.finditer(r"`+", prose)]
    closer, last = [None] * len(runs), {}
    for i in range(len(runs) - 1, -1, -1):
        n = runs[i][1] - runs[i][0]
        closer[i] = last.get(n)
        last[n] = i
    out, pos, i, line_start = [], 0, 0, 0
    while i < len(runs):
        j = closer[i]
        if j is None:
            i += 1
            continue
        out.append(prose[pos:runs[i][0]])
        out.append(CODE_MARK)
        newline = prose.rfind("\n", pos, runs[i][0])
        if newline >= 0:
            line_start = newline + 1
        code.append((prose[line_start:min(runs[i][0], line_start + 200)], prose[runs[i][1]:runs[j][0]]))
        pos = runs[j][1]
        i = j + 1
    out.append(prose[pos:])
    return "".join(out), code


def _is_placeholder(inner):
    """Whether the text between `<` and `>` is a placeholder, not markup a reader sees rendered."""
    if inner[-1:].isspace() or BLANK_LINE.search(inner):
        return False
    if AUTOLINK.match(inner) or EMAIL.match(inner):
        return False
    tag = HTML_TAG.match(inner)
    return not (tag and tag.group(1).lower() in HTML_TAGS)


def _placeholders(text):
    return [m.group(0) for m in ANGLE_SPAN.finditer(text) if _is_placeholder(m.group(1))]


def _local_check_paragraphs(text):
    """The text of every Local check paragraph, from after its label to its end. Linear: the next
    label is looked for only after the end of the paragraph before it."""
    out, pos = [], 0
    while True:
        m = LOCAL_CHECK_LABEL.search(text, pos)
        if not m:
            return out
        start = m.end()
        while start < len(text) and text[start] in " \t\r\n":
            start += 1
        m_end = PARAGRAPH_END.search(text, start)
        end = m_end.start() if m_end else len(text)
        out.append(text[start:end])
        pos = max(end, m.end())


def unfilled_placeholders(text):
    """The template placeholders a PR body leaves unfilled, in order, each once."""
    found = []
    prose, code = _code_spans(text)
    # A backslash escape or an entity renders as the bracket itself.
    prose = html.unescape(prose.replace("\\<", "<").replace("\\>", ">"))
    found += _placeholders(prose)
    for line_prefix, span in code:
        if PLACEHOLDER_ONLY.match(span) and (PHRASE.search(span) or span.count("<") > 1
                                             and FIELD_LINE.match(line_prefix)):
            found.append(span.strip())
    for paragraph in _local_check_paragraphs(text):
        found += _placeholders(html.unescape(paragraph))
    return list(dict.fromkeys(found))


# Backticked span, or a bare slash-separated token.
TOKEN = re.compile(r"`([^`\n]+)`|(?<![\w/`])((?:\.{0,2}/)?[\w.\-]+(?:/[\w.\-]+)+)")

# arXiv-style identifiers look like paths (quant-ph/9601029) but are not.
ARXIV_ID = re.compile(r"^(quant-ph|math|cs|cond-mat|physics)/")

# A note is filed under its entry's id: lowercase [a-z0-9-], as submissions/<id>/.
NOTE_ID = re.compile(r"^notes/([a-z0-9-]+)\.md$")

# Frontmatter of a fieldnote: the block between the opening and closing `---`.
FRONTMATTER = re.compile(r"\A---\s*\n(.*?)\n---\s*\n", re.S)
# `author: "@handle"` (quotes and @ optional). GitHub logins are case-insensitive.
AUTHOR_LINE = re.compile(r"^author:\s*[\"']?@?([A-Za-z0-9][A-Za-z0-9-]*)[\"']?\s*$", re.M)

# The note template is scaffolding by definition: it carries the placeholders
# and the instruction comment that every real note must not.
EXEMPT = {"notes/TEMPLATE.md"}

# Index files in notes/ describe the directory, not an entry.
NOTE_INDEXES = {"notes/README.md", "notes/TEMPLATE.md"}


def strip_rel_prefix(tok):
    """Remove a leading './' only.

    NOT lstrip('./'): that eats every leading dot, so a legitimate
    dot-directory path like `.github/workflows/pr-checks.yml` became
    'github/...' and could never resolve.
    """
    return tok[2:] if tok.startswith("./") else tok


def gitignore_patterns(root):
    """The root .gitignore's patterns, in order, as (negated, pattern) pairs.

    Comments and blank lines are skipped. A missing .gitignore gives no
    patterns; GITIGNORED still applies.
    """
    path = os.path.join(root, ".gitignore")
    if not os.path.isfile(path):
        return []
    out = []
    with open(path, encoding="utf-8") as f:
        for raw in f:
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            negated = line.startswith("!")
            out.append((negated, line[1:] if negated else line))
    return out


def _pattern_matches(pattern, bare):
    """Whether one .gitignore pattern matches a repo-relative path or a parent of it.

    The common subset of gitignore(5): `*` and `?` globs, a trailing `/` for a
    directory, and a pattern holding a `/` anchored at the root. `**` is
    treated as `*`.
    """
    is_dir_ref = bare.endswith("/")
    parts = [p for p in bare.split("/") if p]
    if not parts:
        return False
    dir_only = pattern.endswith("/")
    pat = pattern.strip("/").replace("**", "*")
    if not pat:
        return False
    anchored = "/" in pattern.rstrip("/")
    for i in range(len(parts)):
        # A directory-only pattern matches a component that has something below
        # it, or the last component of a path written with a trailing slash.
        if dir_only and i == len(parts) - 1 and not is_dir_ref:
            continue
        subject = "/".join(parts[: i + 1]) if anchored else parts[i]
        if fnmatch.fnmatchcase(subject, pat):
            return True
    return False


def is_gitignored(bare, patterns):
    """True when the path falls under GITIGNORED or the root's .gitignore."""
    if any(_pattern_matches(g, bare) for g in GITIGNORED):
        return True
    ignored = False
    for negated, pat in patterns:
        if _pattern_matches(pat, bare):
            ignored = not negated
    return ignored


def is_repo_pathish(tok):
    """True when a token claims to be a path inside THIS repo."""
    if not tok or " " in tok or tok.startswith(("http", "www.", "@", "#")):
        return False
    if ARXIV_ID.match(tok):
        return False
    if "<" in tok or ">" in tok or "*" in tok:  # placeholder or glob
        return False
    bare = strip_rel_prefix(tok)
    if bare.startswith(TOPDIRS):
        return True
    return "/" in bare and bare.endswith(FILE_EXT)


def resolves(tok, root, near=None):
    """A token resolves if the path, or the module file behind a
    `module.function` / `file.py::symbol` reference, exists in the tree.

    `near` is the directory the text itself lives in, and a token is tried
    there as well as at the repository root. A markdown link is relative to
    its own file, so a note writing `../evaluator/evaluate.py` opens for a reader
    on GitHub. The guarantee is unchanged, since a path relative to the
    containing file is one a reader can open.
    """
    bare = strip_rel_prefix(tok).rstrip("/")
    candidates = [bare]
    if "::" in bare:  # file.py::symbol
        candidates.append(bare.split("::", 1)[0])
    if not bare.endswith(FILE_EXT):  # evaluator/stats.wilson
        head = bare.rsplit(".", 1)[0]
        candidates += [head, head + ".py", bare + ".py"]
    bases = [root] if near is None else [root, os.path.join(root, near)]
    if any(os.path.exists(os.path.join(b, c)) for b in bases for c in candidates):
        return True
    # An extensionless reference to a source file that is not .py, such as a
    # shell script named without its .sh.
    for b, c in ((b, c) for b in bases for c in candidates):
        d, base = os.path.split(os.path.join(b, c))
        if base and os.path.isdir(d):
            if any(f.startswith(base + ".") for f in os.listdir(d)):
                return True
    return False


ORG_REPOSITORY = re.compile(r"(?<![\w.-])unitaryfoundation/([A-Za-z0-9_.-]+?)(?=[^A-Za-z0-9_-]|\.git\b|$)", re.I)


# SHA-256 of the lowercased names of this organisation's repositories that are
# not public. A bare name (without its owner) matching one of these is refused
# too. Hashes, so that this public file never spells a private name out.
PRIVATE_NAME_SHA256 = frozenset({
    "597305cbc10797e0cf4beefb487837aa250e53af1a33ec32891cc809b2df2356",
})
NAME_TOKEN = re.compile(r"(?<![A-Za-z0-9_.-])[A-Za-z0-9][A-Za-z0-9_.-]{2,99}(?![A-Za-z0-9_-])")


def private_names(text):
    """Bare words in `text` whose lowercased SHA-256 is in PRIVATE_NAME_SHA256."""
    hits = []
    for m in NAME_TOKEN.finditer(text):
        word = m.group(0).rstrip(".")
        if hashlib.sha256(word.lower().encode()).hexdigest() in PRIVATE_NAME_SHA256 and word not in hits:
            hits.append(word)
    return hits


# A bare "<name>#<number>" issue or pull-request reference, which GitHub resolves
# against this organisation: refused unless <name> is a listed public repository.
# Requires a separator (-, _ or .) so ordinary single-word labels followed by
# "#<n>" do not false-positive; bare single-word private repo names are still
# caught by PRIVATE_NAME_SHA256.
BARE_ISSUE_REF = re.compile(r"(?<![\w/.#-])([A-Za-z0-9][A-Za-z0-9_.-]{2,99})#\d+\b")


def unlisted_issue_refs(text):
    public = {n.lower() for n in PUBLIC_REPOSITORIES}
    return [
        m.group(0)
        for m in BARE_ISSUE_REF.finditer(text)
        if any(sep in m.group(1) for sep in "-_.") and m.group(1).lower() not in public
    ]


def unlisted_repositories(text):
    """unitaryfoundation/<name> mentions whose <name> is not in PUBLIC_REPOSITORIES."""
    public = {n.lower() for n in PUBLIC_REPOSITORIES}
    owned = [m.group(0) for m in ORG_REPOSITORY.finditer(text) if m.group(1).rstrip(".").lower() not in public]
    refs = [r for r in unlisted_issue_refs(text) if not any(r in o for o in owned)]
    bare = [w for w in private_names(text) if not any(w in o for o in owned + refs)]
    return owned + refs + bare


def check_text(text, label, root, problems, note_id=None, near=None, body=False):
    external_ok = bool(EXTERNAL_MARKERS.search(text))
    ignore = gitignore_patterns(root)

    # One line per distinct problem: a path repeated through a note should be
    # reported once, and never under two headings at the same time.
    def add(why, detail):
        if (label, why, detail) not in problems:
            problems.append((label, why, detail))

    absolute = set()
    for m in ABSOLUTE_LOCAL.finditer(text):
        absolute.add(m.group(1))
        add("absolute local path", m.group(1))

    if SESSION_URL.search(text):
        add("session URL", "links a private session")

    for name in unlisted_repositories(text):
        add("names a repository that is not listed as public", name)

    for why, pat in SCAFFOLDING:
        if pat.search(text):
            add("leftover scaffolding", why)

    # The template's placeholders are a PR body's own: a note or a document may
    # name `<id>` or `<module>:<attribute>` in its prose.
    if body:
        for placeholder in unfilled_placeholders(text):
            shown = placeholder.replace(CODE_MARK, "`...`")
            shown = shown if len(shown) <= 80 else shown[:77] + "..."
            add("leftover scaffolding", f"{TEMPLATE_PLACEHOLDER}: {shown}")

    seen = set()
    for m in TOKEN.finditer(text):
        span = (m.group(1) or m.group(2) or "").strip()
        # A backticked command names its files one word at a time:
        # `python3 evaluator/evaluate.py submissions/x/` claims both paths.
        toks = [span]
        if m.group(1) and " " in span:
            toks += [w for w in span.split() if strip_rel_prefix(w).startswith(TOPDIRS)]
        for raw in toks:
            # `file.py::func(args)` names file.py; the call is not part of the path.
            tok = raw.strip().rstrip(".,;:)`").lstrip("(").split("(", 1)[0]
            if not is_repo_pathish(tok) or tok in seen or tok in absolute:
                continue
            seen.add(tok)
            bare = strip_rel_prefix(tok)
            # A file under one of this repo's top-level directories claims this
            # repo, so an external source named elsewhere in the text does not
            # excuse it. An external artifact that happens to sit under a
            # same-named directory of its own repo keeps the excuse as long as
            # it does not carry one of this repo's file extensions.
            claims_this_repo = bare.startswith(TOPDIRS) and bare.endswith(FILE_EXT)
            if is_gitignored(bare, ignore):
                add("gitignored working output cited as evidence", tok)
            elif not resolves(tok, root, near) and (claims_this_repo or not external_ok):
                add("path does not exist in this tree", tok)

    if note_id is not None and not os.path.isdir(os.path.join(root, "submissions", note_id)):
        add("note names no submission", f"expected submissions/{note_id}/ for notes/{note_id}.md")


def changed_prose(base, root):
    try:
        out = subprocess.check_output(
            ["git", "diff", "-z", "--name-only", "--diff-filter=AMR", f"{base}...HEAD"], cwd=root, text=True
        )
    except Exception as e:
        print(f"could not diff vs {base}: {e}; failing closed")
        return None
    return [
        f for f in out.split("\0") if f.endswith(".md") and (f.startswith("notes/") or f.startswith("fieldnotes/"))
    ]


def all_prose(root):
    """Every committed notes/*.md and fieldnotes/*.md, or None if git failed."""
    try:
        out = subprocess.check_output(["git", "ls-files", "-z", "--", "notes", "fieldnotes"], cwd=root, text=True)
    except Exception as e:
        print(f"could not list committed prose: {e}; failing closed")
        return None
    return [f for f in out.split("\0") if f.endswith(".md")]


def write_report(problems, nfiles, path):
    """Write the problems as markdown grouped by (kind, target), largest group first."""
    groups = {}
    for label, why, detail in problems:
        groups.setdefault((why, detail), set()).add(label)
    nbad = len({label for label, _, _ in problems})
    lines = [
        f"`verify/check_prose.py --all` over {nfiles} committed notes and fieldnotes: "
        f"{len(problems)} problem(s) in {nbad} file(s).",
        "",
    ]
    for (why, detail), labels in sorted(groups.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        names = ", ".join(f"`{label}`" for label in sorted(labels))
        lines.append(f"- {why}: `{detail}` in {len(labels)} file(s): {names}")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def added_fieldnotes(base, root):
    """Fieldnotes ADDED (not modified) by this PR, or None if git failed."""
    try:
        out = subprocess.check_output(
            ["git", "diff", "-z", "--name-only", "--diff-filter=A", f"{base}...HEAD", "--", "fieldnotes/"],
            cwd=root,
            text=True,
        )
    except Exception as e:
        print(f"could not diff vs {base}: {e}; failing closed")
        return None
    return [f for f in out.split("\0") if f.endswith(".md")]


def added_lines(base, root):
    """[(path, line)] for every line the change adds, or None if git failed.

    Weights are left out by pathspec: they are binary arrays, not text.
    """
    try:
        out = subprocess.check_output(
            ["git", "-c", "core.quotePath=false", "diff", "--no-color", "--no-ext-diff", "--no-renames", "-U0",
             f"{base}...HEAD", "--", ".", ":(exclude)submissions/*/*.npz", ":(exclude)submissions/*/*.safetensors"],
            cwd=root, text=True, errors="replace",
        )
    except Exception as e:
        print(f"could not diff vs {base}: {e}; failing closed")
        return None
    lines, path = [], None
    for line in out.split("\n"):
        if line.startswith("+++ "):
            path = line[6:] if line.startswith("+++ b/") else line[4:]
        elif line.startswith("+") and path is not None:
            lines.append((path, line[1:]))
    return lines


# GitHub's own merge commit names the head branch as "<owner>/<branch>", as in
# "Merge pull request #14 from <owner>/claude/workflows". That is a branch, not
# a repository: drop the owner, so ORG_REPOSITORY does not read the owner and
# the branch's first segment as a repository name. The branch text itself is
# still scanned like the rest of the message.
GITHUB_MERGE_LINE = re.compile(r"^(Merge pull request #\d+ from )[A-Za-z0-9-]+/(\S+)$", re.M)


def commit_messages(base, root):
    """[(short sha, message)] for every commit the change adds, or None if git failed."""
    try:
        out = subprocess.check_output(["git", "log", "--format=%h%x00%B%x00", f"{base}..HEAD"],
                                      cwd=root, text=True, errors="replace")
    except Exception as e:
        print(f"could not list the commits since {base}: {e}; failing closed")
        return None
    parts = out.split("\0")
    return [(parts[i].strip(), GITHUB_MERGE_LINE.sub(r"\1<owner>/\2", parts[i + 1]))
            for i in range(0, len(parts) - 1, 2)]


def check_repository_names(base, root, problems):
    """Apply the PUBLIC_REPOSITORIES allow-list to the added lines and the commit messages.

    Path citations are a matter for notes and the PR body; here only one rule
    applies, everywhere the change writes text: a unitaryfoundation repository
    that is not listed as public must not be named. Returns False if git failed.
    """
    added = added_lines(base, root)
    messages = commit_messages(base, root)
    if added is None or messages is None:
        return False
    for path, line in added:
        for name in unlisted_repositories(line):
            entry = (f"{path} (added line)", "names a repository that is not listed as public", name)
            if entry not in problems:
                problems.append(entry)
    for sha, message in messages:
        for name in unlisted_repositories(message):
            entry = (f"commit {sha} message", "names a repository that is not listed as public", name)
            if entry not in problems:
                problems.append(entry)
    return True


def check_fieldnote_author(rel, text, pr_author, problems):
    """A newly added fieldnote must credit the PR author's own handle."""
    fm = FRONTMATTER.match(text)
    if not fm:
        problems.append((rel, "fieldnote has no frontmatter", "cannot verify the author line"))
        return
    am = AUTHOR_LINE.search(fm.group(1))
    if not am:
        problems.append((rel, "fieldnote frontmatter states no author", f'expected author: "@{pr_author}"'))
    elif am.group(1).lower() != pr_author.lower():
        problems.append(
            (
                rel,
                "fieldnote author does not match the PR author",
                f"note credits @{am.group(1)} but the PR is by @{pr_author}",
            )
        )


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=ROOT)
    ap.add_argument("--base", default="origin/main")
    ap.add_argument("--body-file", help="file holding the PR body (never pass the body inline)")
    ap.add_argument("--files", nargs="*", help="explicit files to check instead of the diff")
    ap.add_argument(
        "--pr-author",
        help="GitHub login of the PR author; every fieldnote added "
        "by the PR must credit this handle (CI passes it; "
        "local runs without it skip the attribution check)",
    )
    ap.add_argument(
        "--all", action="store_true", help="check every committed notes/ and fieldnotes/ file instead of the diff"
    )
    ap.add_argument("--report", help="write the problems as grouped markdown to this file")
    args = ap.parse_args(argv)
    root = os.path.abspath(args.root)

    files = args.files
    diff_mode = files is None and not args.all
    if files is None:
        files = all_prose(root) if args.all else changed_prose(args.base, root)
        if files is None:
            return 1

    problems = []
    # On a pull request, the allow-list also covers every added line and every
    # commit message: provenance headers, documents and submission data are
    # where a reference to a private repository is most likely to slip in.
    if diff_mode and not check_repository_names(args.base, root, problems):
        return 1
    for rel in files:
        if rel in EXEMPT:
            continue
        path = os.path.join(root, rel)
        if not os.path.exists(path):
            continue
        with open(path, encoding="utf-8") as f:
            text = f.read()
        note_id = None
        m = NOTE_ID.match(rel)
        if m and rel not in NOTE_INDEXES:
            note_id = m.group(1)
        check_text(text, rel, root, problems, note_id=note_id, near=os.path.dirname(rel))

    if args.body_file and os.path.exists(args.body_file):
        with open(args.body_file, encoding="utf-8") as f:
            check_text(f.read(), BODY_LABEL, root, problems, body=True)

    if args.pr_author:
        added = added_fieldnotes(args.base, root)
        if added is None:
            return 1
        for rel in added:
            path = os.path.join(root, rel)
            if not os.path.exists(path):
                continue
            with open(path, encoding="utf-8") as f:
                check_fieldnote_author(rel, f.read(), args.pr_author, problems)

    if args.report:
        write_report(problems, len(files), args.report)

    if not problems:
        print(f"prose check ok ({len(files)} file(s) checked)")
        return 0

    print("Prose check failed: the text points at things a reviewer cannot open.\n")
    for label, why, detail in problems:
        print(f"  {label}: {why}\n    {detail}")
    if any(label == BODY_LABEL for label, _, _ in problems):
        print(
            f"\nAnything labelled '{BODY_LABEL}' above is in the PR description, "
            "not in a\ncommitted file: fix it by editing the PR body. Nothing in "
            "the tree has to\nchange for it."
        )
    if any(why == "names a repository that is not listed as public" for _, why, _ in problems):
        print("\nOnly repositories in PUBLIC_REPOSITORIES may be named: a reader of this one may")
        print("not be able to open any other. State what it says in plain words instead.")

    print("\nFix by pointing at something that exists in this PR, or by naming the")
    print("external source and pinning it (e.g. 'github.com/org/repo @ abc1234,")
    print("`path/in/that/repo.py`'). receipts/, build/ and _site/ are gitignored")
    print("working output and can never be cited as evidence: cite the committed")
    print("submissions/<id>/ files instead.")
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
