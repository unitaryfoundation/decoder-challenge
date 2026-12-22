# Provenance: copied from unitaryfoundation/synthesis-challenge
#   path: verify/check_authorship.py
#   commit: f80f39f50670e658179f6884896e9714d8677693
#   adapted: maintainers come from decoder-challenge's CODEOWNERS; upstream's notes/<id>.md binding kept, but a
#     note arrives in its own pull request (the scope check refuses one in a submission pull request), so every
#     touched note is bound to its entry's authors (maintainers may moderate any note), and a path under
#     notes/ other than notes/<id>.md is for maintainers only; a change under .github/ by anyone but a maintainer
#     fails, so a stubbed tests, gonogo or build workflow cannot merge on green checks (issue #75)
"""Bind a submission to the person opening the PR.

Author handles in submission.json are self-reported, so without a check anyone
could submit an entry under someone else's @handle. This asserts that the
GitHub user opening the PR is listed among the @handle authors of every
submission directory the PR adds under submissions/.

The rules, for each added submissions/<id>/submission.json:

- The top-level `authors` array lists people as GitHub @handles, and the PR
  author is one of them (compared case-insensitively, as GitHub logins are).
  A maintainer submitting on someone's behalf adds themselves as a co-author.
- A malformed handle (no leading @, spaces, characters GitHub does not allow)
  is refused, never read as "no handle" and never treated as a baseline.
- Baselines say so explicitly with `"baseline": true` in their own
  submission.json. Only maintainers add baselines, so a new submission may set
  it only when the PR author is in the --maintainers allow-list.
- A model or tool may not be listed as an author. AI assistance is declared in
  `provenance.agent_model` (exact model and version, in its canonical
  spelling) and the tool that ran it in `provenance.agent_harness`.

Only directories ADDED relative to --base are checked: an entry that already
exists on the base branch is left alone (changing or deleting existing entries
is a separate check's business). There is no edit path, so every case either
binds or fails.

Notes bind the same way. Every notes/<id>.md the PR adds, modifies, deletes
or retypes (a rename counts as a deletion plus an addition) must belong to an
entry submissions/<id>/ whose `authors` include the PR author, because the
board shows the note as written by the entry's authors. The one exception is a
maintainer (--maintainers, the CODEOWNERS handles), who may add, change or
remove any note, for moderation; the output names the rule that passed. A note arrives in its
own pull request, after its entry is on the base branch; the scope check
refuses a submission pull request that carries one. Any other path under
notes/ may be changed only by a maintainer.

Workflows. The `checks` job runs from the base branch on pull_request_target,
so a pull request cannot stub it, but `tests`, `gonogo` and `build` run on
pull_request from the pull request's own copy of their workflow files. Every
path under .github/ the PR adds, modifies, deletes or retypes therefore fails
unless the PR author is a maintainer: a maintainer may merge such a change only
after reading it, with the admin bypass of the branch rules.

Fails CLOSED: a git failure, an unreadable or malformed submission.json, or an
added directory without one is a failure, because a new entry that cannot be
bound to its author must not merge.

Usage:
  python3 verify/check_authorship.py --author <github-login> [--root PATH] [--base origin/main]
                                     [--maintainers a,b,c]
  python3 verify/check_authorship.py --author <login> submissions/<id> [submissions/<id>/submission.json ...]

Exit status: 0 when every added submission binds (or there is none), 1 on any
violation or when the diff cannot be computed, 2 on a usage error (including a
missing or malformed --author).
"""

import argparse
import json
import os
import re
import stat
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import attribution

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HANDLE = attribution.HANDLE
# A GitHub App's login, such as github-actions[bot], which opens the official run's results pull requests.
# Accepted as the PR author only. It can never equal an @handle in an envelope, so a bot still cannot
# add a submission, and it is never a maintainer.
BOT_LOGIN = re.compile(r"[a-z0-9](?:[a-z0-9]|-(?=[a-z0-9])){0,38}\[bot\]")
SUBMISSIONS = "submissions"
ENVELOPE_FILE = "submission.json"
MAX_ENVELOPE_BYTES = 256 * 1024


def _git(root, *args):
    return subprocess.check_output(["git", *args], cwd=root, text=True, stderr=subprocess.PIPE)


def added_submissions(base, root=ROOT):
    """Sorted submissions/<id> paths touched by the PR that do not exist on base.

    Returns (added, existing) lists, or None when git cannot compute the diff.
    --no-renames keeps a moved directory visible as a new one.
    """
    try:
        out = _git(root, "diff", "-z", "--name-only", "--no-renames", f"{base}...HEAD", "--", SUBMISSIONS)
        on_base = _git(root, "ls-tree", "-z", "-d", "--name-only", f"{base}:{SUBMISSIONS}")
    except subprocess.CalledProcessError as e:
        # A base without submissions/ at all is a valid (empty) base.
        if "ls-tree" in e.cmd and "Not a valid object name" in (e.stderr or ""):
            on_base = ""
        else:
            print(f"(could not diff vs {base}: {(e.stderr or str(e)).strip()})")
            return None
    except Exception as e:
        print(f"(could not diff vs {base}: {e})")
        return None
    base_ids = {n for n in on_base.split("\0") if n}
    touched = set()
    for line in (p for p in out.split("\0") if p):
        parts = line.split("/")
        if len(parts) >= 3 and parts[0] == SUBMISSIONS:
            touched.add(parts[1])
        elif line.strip():
            print(f"note  {line}: not inside a submissions/<id>/ directory; not an authorship matter")
    added = sorted(f"{SUBMISSIONS}/{i}" for i in touched if i not in base_ids)
    existing = sorted(f"{SUBMISSIONS}/{i}" for i in touched if i in base_ids)
    return added, existing


def handles(doc):
    """The lowercased logins of the well-formed @handle authors."""
    auth = doc.get("authors") if isinstance(doc, dict) else None
    out = []
    for a in auth if isinstance(auth, list) else []:
        m = HANDLE.fullmatch(a) if isinstance(a, str) else None
        if m:
            out.append(m.group(1).lower())
    return out


def _no_duplicate_keys(pairs):
    seen = set()
    for k, _ in pairs:
        if k in seen:
            raise ValueError(f"duplicate key {k!r}")
        seen.add(k)
    return dict(pairs)


def load_envelope(path):
    """Read submission.json strictly. Returns (doc, None) or (None, reason)."""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return None, f"no {ENVELOPE_FILE}; a new submission must carry one naming its authors"
    except OSError as e:
        return None, f"could not read {ENVELOPE_FILE}: {e}"
    if not stat.S_ISREG(st.st_mode):
        return None, f"{ENVELOPE_FILE} must be a regular file"
    if st.st_size > MAX_ENVELOPE_BYTES:
        return None, f"{ENVELOPE_FILE} is larger than {MAX_ENVELOPE_BYTES} bytes"
    try:
        with open(path, encoding="utf-8") as f:
            doc = json.load(f, object_pairs_hook=_no_duplicate_keys)
    except Exception as e:
        return None, f"could not parse {ENVELOPE_FILE}: {e}"
    if not isinstance(doc, dict):
        return None, f"{ENVELOPE_FILE} must be a JSON object"
    return doc, None


def attribution_violation(doc):
    """Return an attribution metadata violation for a new submission, or None.

    Checks the authors array (well-formed @handles, no model or tool names) and
    the provenance.agent_model / agent_harness declarations.
    """
    prov = doc.get("provenance")
    prov = prov if isinstance(prov, dict) else {}
    for legacy, field in (("model", "agent_model"), ("harness", "agent_harness")):
        if legacy in prov:
            return f"provenance.{legacy} is not a field of this challenge; use provenance.{field}"
    model = prov.get("agent_model")
    if "agent_model" in prov:
        if not isinstance(model, str) or not model.strip():
            return "provenance.agent_model must be a non-empty string naming the exact model and version"
        if len(model) > attribution.MODEL_MAX_LENGTH:
            return f"provenance.agent_model is longer than {attribution.MODEL_MAX_LENGTH} characters"
        suggestion = attribution.model_suggestion(model)
        if suggestion is not None:
            hint = attribution.model_harness_hint(model)
            extra = f", and put {hint!r} in provenance.agent_harness" if hint else ""
            return f"provenance.agent_model {model!r} is not canonical; use {suggestion!r}{extra}"
        if not attribution.model_versioned(model):
            return (
                f"provenance.agent_model {model!r} names no version; give the exact model+version "
                "(e.g. 'Claude Opus 4.8')"
            )
    if "agent_harness" in prov:
        harness = prov.get("agent_harness")
        if not isinstance(harness, str) or not harness.strip():
            return "provenance.agent_harness must be a non-empty string naming the tool"
        if len(harness) > attribution.HARNESS_MAX_LENGTH:
            return f"provenance.agent_harness is longer than {attribution.HARNESS_MAX_LENGTH} characters"

    authors = doc.get("authors")
    if not isinstance(authors, list) or not authors:
        return "authors must be a non-empty array of GitHub @handles"
    for author in authors:
        if not isinstance(author, str):
            return f"authors: {author!r} is not a string; list GitHub @handles"
        why = attribution.author_problem(author, model)
        if why:
            return f"authors: {why}"
        if not HANDLE.fullmatch(author):
            return (
                f"authors: {author!r} is not a GitHub @handle (an @ followed by 1-39 letters, digits "
                "or single hyphens, no spaces); malformed handles are refused, never read as a baseline"
            )
    return None


def check_submission(sub_dir, author, maintainers, root=ROOT):
    """Return (ok_message, None) or (None, violation) for one added submission directory."""
    p = sub_dir if os.path.isabs(sub_dir) else os.path.join(root, sub_dir)
    doc, why = load_envelope(os.path.join(p, ENVELOPE_FILE))
    if why:
        return None, why
    problem = attribution_violation(doc)
    if problem:
        return None, problem
    if "baseline" in doc:
        flag = doc["baseline"]
        if not isinstance(flag, bool):
            return None, f"baseline must be true or false, not {flag!r}"
        if flag and author not in maintainers:
            return None, (
                f'"baseline": true is reserved to maintainers, and @{author} is not one; '
                "remove the flag (a submission is not a baseline)"
            )
    hs = handles(doc)
    if author not in hs:
        return None, f"authors {['@' + h for h in hs]} do not include @{author}"
    kind = "baseline" if doc.get("baseline") is True else "submission"
    return f"PR author @{author} is listed ({kind})", None


NOTES = "notes"
NOTE_RE = re.compile(r"notes/([a-z0-9][a-z0-9-]{0,127})\.md")


def touched_notes(base, root=ROOT):
    """(notes, other) for the paths under notes/ the PR touches, or None when git cannot compute the diff.

    `notes` is the sorted (path, <id>) pairs of notes/<id>.md files the PR adds, modifies, deletes or
    retypes. No diff filter and --no-renames, so a rename is a deletion plus an addition, and both are
    bound. `other` is every other touched path under notes/.
    """
    try:
        out = _git(root, "diff", "-z", "--name-only", "--no-renames", f"{base}...HEAD", "--", NOTES)
    except subprocess.CalledProcessError as e:
        print(f"(could not diff {NOTES}/ vs {base}: {(e.stderr or str(e)).strip()})")
        return None
    except Exception as e:
        print(f"(could not diff {NOTES}/ vs {base}: {e})")
        return None
    found, other = [], []
    for rel in (p for p in out.split("\0") if p):
        m = NOTE_RE.fullmatch(rel)
        if m:
            found.append((rel, m.group(1)))
        else:
            other.append(rel)
    return sorted(found), sorted(other)


def check_note(rel, sid, author, maintainers=frozenset(), root=ROOT):
    """Return (ok_message, None) or (None, violation) for one touched notes/<id>.md.

    A maintainer may add, change or remove any note, for moderation; anyone else must be an author of the entry.
    """
    if author in maintainers:
        return f"rule: maintainer (PR author @{author} is a maintainer; may moderate any note)", None
    doc, why = load_envelope(os.path.join(root, SUBMISSIONS, sid, ENVELOPE_FILE))
    if why:
        return None, f"no entry {SUBMISSIONS}/{sid}/ to bind the note to ({why})"
    hs = handles(doc)
    if author not in hs:
        return None, (f"the note on {sid} may be added, changed or removed only by its authors "
                      f"{['@' + h for h in hs]}, not @{author}")
    return f"rule: author of {sid} (PR author @{author} is listed)", None


GITHUB_DIR = ".github"


def touched_github(base, root=ROOT):
    """Sorted paths under .github/ that the PR touches, or None when git cannot compute the diff.

    No diff filter and --no-renames, so a file moved out of .github/ still counts, as a deletion.
    """
    try:
        out = _git(root, "diff", "-z", "--name-only", "--no-renames", f"{base}...HEAD", "--", GITHUB_DIR)
    except subprocess.CalledProcessError as e:
        print(f"(could not diff {GITHUB_DIR}/ vs {base}: {(e.stderr or str(e)).strip()})")
        return None
    except Exception as e:
        print(f"(could not diff {GITHUB_DIR}/ vs {base}: {e})")
        return None
    return sorted(p for p in out.split("\0") if p)


def _login(value, flag):
    login = value.strip().lstrip("@").lower()
    if not HANDLE.fullmatch("@" + login):
        raise argparse.ArgumentTypeError(f"{flag}: {value!r} is not a GitHub login")
    return login


def _author(value):
    """The PR author: a person's login, or a GitHub App's (results pull requests are opened by one)."""
    login = value.strip().lstrip("@").lower()
    if BOT_LOGIN.fullmatch(login):
        return login
    return _login(value, "--author")


def parse_args(argv):
    ap = argparse.ArgumentParser(description="Bind added submissions to the PR author.")
    ap.add_argument("--author", required=True, type=_author,
                    help="GitHub login of the PR author (with or without @)")
    ap.add_argument("--root", default=ROOT, type=os.path.abspath, help="repository root (default: this checkout)")
    ap.add_argument("--base", default="origin/main", help="base revision to diff against (default: origin/main)")
    ap.add_argument("--maintainers", default="",
                    help="comma-separated logins allowed to add submissions marked \"baseline\": true")
    ap.add_argument("paths", nargs="*",
                    help="submission directories (or their submission.json) to check instead of the diff")
    args = ap.parse_args(argv)
    try:
        args.maintainers = {_login(m, "--maintainers") for m in args.maintainers.split(",") if m.strip()}
    except argparse.ArgumentTypeError as e:
        ap.error(str(e))
    return args


def main(argv):
    try:
        args = parse_args(argv)
    except SystemExit as e:
        return e.code if isinstance(e.code, int) else 2
    author, root = args.author, args.root

    notes, other_notes, workflows = [], [], []
    if args.paths:
        dirs = [os.path.dirname(p) if os.path.basename(p) == ENVELOPE_FILE else p for p in args.paths]
    else:
        changes = added_submissions(args.base, root)
        if changes is None:
            # A git failure means the check did not run; exit nonzero so a
            # broken diff cannot silently pass authorship.
            print("failing closed: authorship cannot be checked without the diff")
            return 1
        dirs, existing = changes
        for d in existing:
            print(f"skip  {d}: already on {args.base}; existing entries are not re-bound")
        touched = touched_notes(args.base, root)
        if touched is None:
            print("failing closed: note authorship cannot be checked without the diff")
            return 1
        notes, other_notes = touched
        workflows = touched_github(args.base, root)
        if workflows is None:
            print(f"failing closed: changes under {GITHUB_DIR}/ cannot be checked without the diff")
            return 1
    if not dirs and not notes and not other_notes and not workflows:
        print("no added submissions, notes or changes under .github/ to check")
        return 0

    violations = []
    for d in dirs:
        ok, why = check_submission(d, author, args.maintainers, root)
        if ok:
            print(f"ok    {d}: {ok}")
        else:
            violations.append((d, why))
    for rel, sid in notes:
        ok, why = check_note(rel, sid, author, args.maintainers, root)
        if ok:
            print(f"ok    {rel}: {ok}")
        else:
            violations.append((rel, why))
    for rel in other_notes:
        if author in args.maintainers:
            print(f"ok    {rel}: PR author @{author} is a maintainer")
        else:
            violations.append((rel, f"{NOTES}/ holds notes/<id>.md, <id> an entry's id; any other file there "
                                    "may be changed only by a maintainer"))
    for rel in workflows:
        if author in args.maintainers:
            print(f"ok    {rel}: PR author @{author} is a maintainer")
        else:
            violations.append((rel, (
                f"@{author} is not a maintainer, and a change under {GITHUB_DIR}/ can stub the tests, gonogo "
                "or build workflow that judges this pull request; a maintainer may merge it only after "
                "reading it, using the admin bypass")))

    if violations:
        print(
            "\nAuthorship mismatch: the PR author must be one of a new submission's "
            "@handle authors, and of the entry whose notes/<id>.md the PR touches; only a maintainer "
            "changes .github/; every author "
            "must be a person's GitHub @handle (models and tools go in provenance.agent_model "
            "and provenance.agent_harness), and "
            '"baseline": true is reserved to maintainers.'
        )
        for d, why in violations:
            print(f"  {d}: {why}")
        print("If you are submitting on someone's behalf, add yourself as a co-author, or have them open the PR.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
