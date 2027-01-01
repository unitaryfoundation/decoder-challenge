# Provenance: copied from unitaryfoundation/synthesis-challenge
#   path: verify/check_pr_duplicates.py
#   commit: f1db4f9bdf684a7c9e82f06eed2b4baf9b363f89
#   adapted: the identity is a decoder's entry-point attribute, the SHA-256 of its entry module (contents, not name) and of its other modules and weights (names and contents), and a match counts only on a shared task and task version;
#     only regular files are read, and another PR's unreadable entry is a warning; the open-PR comparison is skipped, with a warning, when CI gives it no token; a local run skips its own open PR; --candidate for the official run's prepare job
"""Refuse a submission whose decoder is already on the board or in another open PR, on the same tasks.

A decoder's identity is the attribute its entry point names (`decoder` in
submission.json, after the colon), the SHA-256 of the module that entry point
names, by content and not by file name, and the name and SHA-256 of every
other module and weights file in its directory. Renaming decoder.py to dec.py,
with the entry point to match, is the same decoder; two helper modules, or two
weights files, that exchange contents are a different one. Two submissions
with the same identity are one decoder filed twice. That is a
duplicate when they also share a task at the same version (a `task_ids`
entry): the second official run would spend compute measuring the same
decoder on the same task again, and under a new id it would open a fresh row
of attempts. RULES.md counts attempts per author, task and task version, and
AGENTS.md forbids splitting one decoder into near-identical pull requests to
get more tries. The same decoder on disjoint tasks, or on a later task
version, is a new measurement, and only noted. A task that keeps its version
across suite versions (`version` in suite/suite.json) is the same measurement
under both, whichever one an entry declares. So is the same decoder on a
task's other time category (`<task>` and `<task>.1x`), which has shots, a
record and attempts of its own.

This runs on a submission PR and compares the identity of every
submissions/<id>/ the PR adds or changes with:

- every entry on the base branch, baselines included. A duplicate is always
  refused: that decoder is already on the board for that task.
- every entry another open PR adds or changes. The later PR, the higher
  number, is the one refused, so exactly one of the pair can merge and the
  other waits until the first has landed or been withdrawn; the earlier PR
  gets a warning naming the later one. A PR number is not filing order: an
  older PR can push a copy of a newer one's decoder. The warning asks the
  maintainer to check which head carried the decoder first.

The official run's prepare job runs this check again with --candidate, on the
extracted submission, with --repo and the run's PR number. It refuses a
decoder that reached main in the meantime, and a decoder that any other open
PR also carries on a shared task, whatever the PR numbers: a maintainer picks
one of the two before any compute is spent.

The open PRs are listed with `gh` and their heads fetched with --depth=1
from refs/pull/<n>/head into a throwaway bare repository that is deleted
before exit, so the checkout's own objects, refs and shallow file are never
written. Nothing from another PR is executed: only its regular files are
read, never a symbolic link or a submodule, its files are hashed and its
submission.json parsed as JSON. A listing or fetch that fails is refused:
the check fails closed rather than pass a PR whose comparison did not run.
Another PR's entry that cannot be read is a warning on this PR, not a
failure, so no PR can hold every other one red; this PR's own entry that
cannot be read fails closed.
The open-PR comparison needs a repository (--repo) and, in CI, a token
(GH_TOKEN or GITHUB_TOKEN). Without a token it is skipped with a warning, and
the base comparison still runs; with --candidate it fails closed. A local
preflight run without --repo compares with the base only. A local run with
--repo and no --pr-number takes this branch's own open PR for this one, skips
it and takes its number: the PR whose head is the checked-out commit, else a
PR from this repository whose head branch has the checked-out branch's name,
else the one PR whose head is an ancestor of the checked-out commit.

This is hygiene against wasted compute and accidental re-filing, not a
security boundary. Appending a comment to a module, or adding an unused
module, changes the identity and passes; those are left to review.

Standard library only: it runs with plain python3 before anything is installed.

    python3 verify/check_pr_duplicates.py --root PATH --base origin/main [--repo OWNER/NAME --pr-number N]
    python3 verify/check_pr_duplicates.py --root . --base HEAD --candidate candidate/submissions/<id> [--repo OWNER/NAME --pr-number N]

Exit 0 if no duplicate (warnings may be printed), 1 if a duplicate this PR
must not merge with, or if a comparison could not run.
"""

import argparse
import concurrent.futures
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [_HERE, os.path.join(os.path.dirname(_HERE), "evaluator")]
import categories  # noqa: E402
from check_submission_scope import ENVELOPE_FILE, MODULE_FILE_RE, SUBMISSION_ID_RE, WEIGHTS_FILE_RE  # noqa: E402

_ENTRY_FILE = re.compile(r"submissions/(" + SUBMISSION_ID_RE.pattern + r")/([^/]+)")

# Where the other PRs' heads are fetched to, inside a throwaway bare
# repository that is deleted again before exit.
_REF_PREFIX = "refs/pr-dup/"

# Variables git sets for hooks and worktrees that would point a git command at
# the caller's repository instead of the throwaway one.
_GIT_LOCATION_VARS = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY",
                      "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_COMMON_DIR", "GIT_NAMESPACE")


def _run(cmd, cwd=None, data=None, env=None):
    """Return the stdout of `cmd` as bytes, raising CalledProcessError with its stderr on failure."""
    try:
        return subprocess.run(cmd, cwd=cwd, input=data, check=True, capture_output=True, env=env).stdout
    except subprocess.CalledProcessError as e:
        e.stderr = (e.stderr or b"").decode("utf-8", "replace")
        raise


def _run_text(cmd, cwd=None, env=None):
    return _run(cmd, cwd=cwd, env=env).decode("utf-8")


def _clean_env():
    """The environment without the variables that point git at a particular repository."""
    return {k: v for k, v in os.environ.items() if k not in _GIT_LOCATION_VARS}


def is_code(name):
    """A file that is part of what the decoder computes: a module or a weights file."""
    return bool(MODULE_FILE_RE.fullmatch(name) or WEIGHTS_FILE_RE.fullmatch(name))


def entry_of(path):
    """The submission id of submissions/<id>/<file>, or None."""
    m = _ENTRY_FILE.fullmatch(path)
    return m.group(1) if m else None


def identity(files):
    """The decoder identity of one entry, and its task ids.

    `files` maps a file name in the entry's directory to its bytes. Returns
    (identity, tasks): identity is None when the entry has no module, and
    tasks is a frozenset of `task_ids`, empty when submission.json does not
    parse. The entry point is part of the identity, by its attribute and the
    contents of the module it names: two attributes of the same modules, or
    the same attribute of two different modules of one set, are two decoders.
    The entry module counts by its contents only, so renaming it with the entry
    point to match is the same decoder. Every other module and weights file
    counts by its name and contents, so two helper modules or two weights files
    that exchange contents make a different decoder.
    """
    try:
        doc = json.loads(files.get(ENVELOPE_FILE, b"").decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        doc = None
    doc = doc if isinstance(doc, dict) else {}
    tasks = doc.get("task_ids")
    tasks = frozenset(t for t in tasks if isinstance(t, str)) if isinstance(tasks, list) else frozenset()
    if not any(MODULE_FILE_RE.fullmatch(name) for name in files):
        return None, tasks
    decoder = doc.get("decoder") if isinstance(doc.get("decoder"), str) else ""
    module, _, attribute = decoder.partition(":")
    entry_name = module + ".py" if MODULE_FILE_RE.fullmatch(module + ".py") and module + ".py" in files else None
    entry = hashlib.sha256(files[entry_name]).hexdigest() if entry_name else ""
    code = sorted([name, hashlib.sha256(data).hexdigest()] for name, data in files.items()
                  if is_code(name) and name != entry_name)
    blob = json.dumps({"attribute": attribute, "entry": entry, "files": code}, sort_keys=True).encode()
    return hashlib.sha256(blob).hexdigest(), tasks


def kept_versions(path=os.path.join(os.path.dirname(_HERE), "suite", "suite.json")):
    """{task: its own version} of the tasks that have one, from the trusted checkout's suite/suite.json."""
    with open(path, encoding="utf-8") as f:
        return {t["id"].rsplit("-", 2)[0]: t["version"] for t in json.load(f)["tasks"] if t.get("version")}


def measured(tasks, kept):
    """The task ids with the task version they are measured under: an entry declares the suite version, and a task
    that kept an earlier version is still that one (evaluator/categories.py, task_version)."""
    def parts(version):
        return tuple(int(x) for x in re.findall(r"\d+", version)[:3])

    out = set()
    for tid in tasks:
        name, _, version = tid.partition("@")
        own = kept.get(categories.task_of(name))
        out.add(f"{name}@{own}" if own and parts(version) >= parts(own) else tid)
    return frozenset(out)


def changed_entries(root, base):
    """The submission ids whose directory the PR adds or modifies relative to `base` (three-dot)."""
    out = _run_text(["git", "diff", "-z", "--name-only", "--no-renames", "--diff-filter=AM", f"{base}...HEAD",
                     "--", "submissions"], cwd=root)
    return sorted({e for e in map(entry_of, out.split("\0")) if e})


def read_worktree_entry(root, entry):
    return read_dir(os.path.join(root, "submissions", entry))


def read_dir(d):
    """{name: bytes} for the regular files directly in directory `d`.

    Raises ValueError when submission.json, a module or a weights file is not
    a regular file (a symbolic link, a directory or a submodule's empty
    directory): such an entry cannot be read the way it would run.
    """
    files = {}
    for name in sorted(os.listdir(d)):
        p = os.path.join(d, name)
        if os.path.isfile(p) and not os.path.islink(p):
            with open(p, "rb") as f:
                files[name] = f.read()
        elif name == ENVELOPE_FILE or is_code(name):
            raise ValueError(f"{name} is not a regular file")
    return files


# The tree modes of a regular file; 120000 (a symbolic link) and 160000 (a
# submodule's commit) are not, and are never read.
_REGULAR = ("100644", "100755")


def _read_blobs(git, shas, cwd=None, env=None):
    """Return the bytes of each blob in `shas`, in one `git cat-file --batch`.

    Raises ValueError when an object is missing, is not a blob, or the output
    cannot be parsed.
    """
    if not shas:
        return []
    out = _run([*git, "cat-file", "--batch"], cwd=cwd, data=("\n".join(shas) + "\n").encode(), env=env)
    blobs, pos = [], 0
    for sha in shas:
        try:
            nl = out.index(b"\n", pos)
            header = out[pos:nl].decode("utf-8", "replace").split(" ")
            if len(header) != 3 or header[1] != "blob":
                raise ValueError(" ".join(header))
            size = int(header[2])
        except ValueError as e:
            raise ValueError(f"{sha}: unexpected object ({e})") from None
        if nl + 1 + size > len(out):
            raise ValueError(f"{sha}: truncated")
        blobs.append(out[nl + 1: nl + 1 + size])
        pos = nl + 1 + size + 1  # the blob is followed by a newline
    return blobs


def tree_entries(git, rev, entries=None, cwd=None, env=None):
    """The submissions at `rev`, every one or only `entries`: ({id: {name: bytes}}, {id: reason}).

    Only regular files are read. An entry with a file that is not one (a
    symbolic link or a submodule), or whose blobs cannot be read, is left out
    of the first dict and named in the second, with the reason.
    """
    paths = ["submissions/"] if entries is None else [f"submissions/{e}/" for e in entries]
    out = _run([*git, "ls-tree", "-z", "-r", rev, "--", *paths], cwd=cwd, env=env)
    listed, unreadable = {}, {}
    for record in out.split(b"\0"):
        if not record:
            continue
        meta, _, path = record.partition(b"\t")
        path = path.decode("utf-8", "replace")
        entry = entry_of(path)
        if not entry:
            continue
        mode, kind, sha = (meta.decode("ascii", "replace").split(" ") + ["", "", ""])[:3]
        if mode not in _REGULAR or kind != "blob":
            unreadable.setdefault(entry, f"{path.rsplit('/', 1)[1]} has mode {mode}, not a regular file")
            continue
        listed.setdefault(entry, []).append((path.rsplit("/", 1)[1], sha))
    found = {}
    for entry, items in sorted(listed.items()):
        if entry in unreadable:
            continue
        try:
            blobs = _read_blobs(git, [sha for _, sha in items], cwd=cwd, env=env)
        except ValueError as e:
            unreadable[entry] = str(e)
            continue
        found[entry] = {name: data for (name, _), data in zip(items, blobs)}
    return found, unreadable


def open_prs(repo, exclude):
    """Return the other open PRs of `repo` as {number: {"author", "title", "head", "branch", "same_repo"}}.

    `head` is the head commit, `branch` the head branch's name and `same_repo`
    whether that branch is in `repo` itself rather than in a fork.
    """
    out = _run_text(["gh", "api", "--paginate", f"repos/{repo}/pulls?state=open&per_page=100",
                     "--jq", ".[] | {number: .number, author: .user.login, title: .title, head: .head.sha, "
                             "branch: .head.ref, head_repo: .head.repo.full_name}"])
    prs = {}
    for line in out.splitlines():
        if line.strip():
            pr = json.loads(line)
            if pr["number"] != exclude:
                prs[pr["number"]] = {"author": pr["author"], "title": pr["title"], "head": pr.get("head"),
                                     "branch": pr.get("branch"),
                                     "same_repo": str(pr.get("head_repo") or "").lower() == repo.lower()}
    return prs


def own_pr(prs, root):
    """The number of the open PR that is the branch checked out at `root`, or 0.

    In order: the PR whose head is the checked-out commit; a PR from this
    repository whose head branch has the checked-out branch's name; the one PR
    whose head is an ancestor of the checked-out commit (a local commit on top
    of the pushed head). Two or more such ancestors match none.
    """
    try:
        head = _run_text(["git", "rev-parse", "HEAD"], cwd=root).strip()
    except (subprocess.CalledProcessError, OSError):
        return 0
    exact = [n for n, pr in sorted(prs.items()) if pr.get("head") == head]
    if exact:
        return exact[0]
    try:
        branch = _run_text(["git", "symbolic-ref", "--quiet", "--short", "HEAD"], cwd=root).strip()
    except (subprocess.CalledProcessError, OSError):
        branch = ""
    named = [n for n, pr in sorted(prs.items()) if branch and pr.get("same_repo") and pr.get("branch") == branch]
    if named:
        return named[0]
    ancestors = []
    for n, pr in sorted(prs.items()):
        sha = pr.get("head") or ""
        if not re.fullmatch(r"[0-9a-f]{40}", sha):
            continue
        r = subprocess.run(["git", "merge-base", "--is-ancestor", sha, head], cwd=root, capture_output=True)
        if r.returncode == 0:
            ancestors.append(n)
    return ancestors[0] if len(ancestors) == 1 else 0


def pr_entries(repo, number):
    """The submission ids whose directory PR `number` adds or modifies."""
    out = _run_text(["gh", "api", "--paginate", f"repos/{repo}/pulls/{number}/files?per_page=100",
                     "--jq", '.[] | select(.status != "removed") | .filename'])
    return sorted({e for e in map(entry_of, out.splitlines()) if e})


def _list_touched(repo, numbers, max_workers=8):
    """Map each PR number in `numbers` that adds or modifies a submission to its entry ids.

    Fetches per-PR file lists concurrently with a bounded thread pool and checks
    results in sorted PR order so errors remain deterministic and fail closed.
    """
    def _one(number):
        try:
            return pr_entries(repo, number), None
        except (subprocess.CalledProcessError, OSError) as e:
            return None, e

    if len(numbers) <= 1:
        results = [_one(n) for n in numbers]
    else:
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(max_workers, len(numbers))) as pool:
            results = list(pool.map(_one, numbers))
    touched = {}
    for number, (entries, err) in zip(numbers, results):
        if err is not None:
            return None, (number, err)
        if entries:
            touched[number] = entries
    return touched, None


def _remote_matches_repo(url, repo):
    """True when a git remote URL points at GitHub repository `owner/name`."""
    low = url.strip().lower()
    if low.endswith(".git"):
        low = low[:-4]
    target = repo.lower()
    return low.endswith(f"github.com/{target}") or low.endswith(f"github.com:{target}")


def fetch_remote(root, repo):
    """Remote or URL serving refs/pull/<n>/head for `repo`.

    `origin` when it points at `repo` (or at a local path, in tests), then any
    other remote pointing at `repo`, and GitHub's HTTPS URL for `repo` when
    `origin` is a contributor's fork.
    """
    try:
        out = _run_text(["git", "remote", "-v"], cwd=root)
    except subprocess.CalledProcessError:
        return "origin"
    remotes = {}
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 3 and parts[2] == "(fetch)":
            remotes[parts[0]] = parts[1]
    origin_url = remotes.get("origin", "")
    if _remote_matches_repo(origin_url, repo):
        return "origin"
    for name in ("upstream", *sorted(remotes)):
        if name in remotes and _remote_matches_repo(remotes[name], repo):
            return name
    if origin_url and "github.com" not in origin_url.lower():
        return "origin"
    return f"https://github.com/{repo}.git"


def _fetch_url(root, remote):
    """The URL behind `remote` (a remote name or a URL), usable from any directory."""
    if "://" in remote:
        return remote
    url = _run_text(["git", "remote", "get-url", remote], cwd=root).strip()
    if "://" in url or re.match(r"^[^/]+@[^/:]+:", url):
        return url
    return os.path.abspath(os.path.join(root, url))  # a local path (tests), relative to the checkout


def fetch_heads(root, numbers, repo):
    """Fetch refs/pull/<n>/head of each PR into a new throwaway bare repository; return its path.

    Nothing is written to the repository at `root`: --depth=1 there would
    write its .git/shallow and could cut the checked-out branch off from the
    base. The caller removes the store with drop_heads.
    """
    store = tempfile.mkdtemp(prefix="pr-dup-")
    try:
        env = _clean_env()
        git = ["git", f"--git-dir={store}"]
        _run([*git, "init", "--quiet", "--bare"], env=env)
        if numbers:
            url = _fetch_url(root, fetch_remote(root, repo))
            specs = [f"+refs/pull/{n}/head:{_REF_PREFIX}{n}" for n in numbers]
            _run([*git, "fetch", "--quiet", "--no-tags", "--depth=1", url, *specs], env=env)
    except BaseException:
        shutil.rmtree(store, ignore_errors=True)
        raise
    return store


def drop_heads(store):
    """Delete the throwaway repository fetch_heads made; never fails."""
    if store:
        shutil.rmtree(store, ignore_errors=True)


def pr_head_entries(store, number, entries):
    """`entries` in PR `number`'s head, fetched into `store`, as tree_entries returns them."""
    return tree_entries(["git", f"--git-dir={store}"], f"{_REF_PREFIX}{number}", entries, env=_clean_env())


def matches(mine, others):
    """Pair each of this PR's entries with every other entry of the same identity.

    `mine` maps an id to (identity, tasks); `others` is a list of (where, id,
    identity, tasks), `where` being None for the base branch or a PR number.
    An entry at the PR's own id on the base branch is the version the PR
    replaces, not a duplicate (the scope check refuses that change anyway).
    Returns (entry, where, other id, shared tasks) for each pair.
    """
    found = []
    for entry, (ident, tasks) in sorted(mine.items()):
        if ident is None:
            continue
        for where, other, oident, otasks in others:
            if oident == ident and not (where is None and other == entry):
                found.append((entry, where, other, sorted(tasks & otasks)))
    return found


def verdict(found, pr_number, prs, candidate=False):
    """Return (exit code, lines to print) for the matches found.

    A duplicate, that is the same decoder on a shared task, refuses this PR
    (exit 1) when the other entry is on the base branch or in a
    lower-numbered open PR (or in any open PR when this PR's number is
    unknown); one in a higher-numbered PR is a warning. With `candidate` (the
    official run's prepare job), a duplicate in any other open PR refuses the
    run, whatever the numbers, until a maintainer picks one of the two. The
    same decoder on disjoint tasks is a note. The lines carry GitHub's
    ::error:: and ::warning:: prefixes so they surface as annotations on the run.
    """
    lines, code = [], 0
    order = sorted(found, key=lambda f: (f[1] is not None, f[1] or 0, f[0], f[2]))
    for entry, where, other, shared in order:
        mine = f"submissions/{entry}/"
        if where is None:
            what = f"{mine} has the same decoder entry point, modules and weights as submissions/{other}/ on the board"
        else:
            who = prs.get(where, {}).get("author", "?")
            what = (f"{mine} has the same decoder entry point, modules and weights as submissions/{other}/ "
                    f"in open PR #{where} by {who}")
        if not shared:
            lines.append(f"note: {what}, on other tasks or task versions only; it is a new measurement")
            continue
        tasks = ", ".join(shared)
        if where is None:
            code = 1
            lines.append(f"::error::{what}, on {tasks}: that decoder is already measured on that task and "
                         "version. Drop those tasks, or file a changed decoder")
        elif candidate:
            code = 1
            lines.append(f"::error::{what}, on {tasks}: two open pull requests carry this decoder, and only one "
                         f"may be run. A maintainer picks one (the commit history of both shows which head carried "
                         f"it first), closes or holds the other, and starts the official run again")
        elif pr_number <= 0 or where < pr_number:
            code = 1
            lines.append(f"::error::{what}, on {tasks}: one decoder is filed once per task; this PR waits "
                         f"until #{where} has merged or been withdrawn, then re-run this check")
        else:
            lines.append(f"::warning::{what}, on {tasks}; this PR has the lower number, so this check lets it "
                         f"merge and holds #{where}. A PR number is not filing order: before merging either, "
                         f"a maintainer checks which head carried this decoder first (the commit history of "
                         f"both pull requests)")
    return code, lines


def _token_missing():
    return os.environ.get("GITHUB_ACTIONS") == "true" and not (os.environ.get("GH_TOKEN")
                                                               or os.environ.get("GITHUB_TOKEN"))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--root", default=os.path.dirname(_HERE), help="the submitted checkout")
    ap.add_argument("--base", default="origin/main")
    ap.add_argument("--repo", default="", help="OWNER/NAME; without it, only the base branch is compared")
    ap.add_argument("--pr-number", type=int, default=0, help="this PR's number; 0 if it has none yet")
    ap.add_argument("--candidate", default="",
                    help="a submission directory to compare, in place of the entries the checked-out PR adds "
                         "(the official run's prepare job); with --repo and --pr-number, a duplicate in any other "
                         "open PR also refuses it")
    args = ap.parse_args(argv)

    mine = {}
    if args.candidate:
        entry = os.path.basename(os.path.normpath(args.candidate))
        try:
            mine[entry] = identity(read_dir(args.candidate))
        except (OSError, ValueError) as e:
            print(f"::error::could not read {args.candidate} ({e}); failing closed")
            return 1
    else:
        try:
            changed = changed_entries(args.root, args.base)
        except subprocess.CalledProcessError as e:
            print(f"could not diff against {args.base}: {e.stderr.strip()}; failing closed")
            return 1
        if not changed:
            print("no submission added or changed; nothing to compare")
            return 0
        for entry in changed:
            try:
                mine[entry] = identity(read_worktree_entry(args.root, entry))
            except (OSError, ValueError) as e:
                print(f"::error::could not read submissions/{entry}/ ({e}); failing closed")
                return 1

    others = []
    try:
        base, unreadable = tree_entries(["git"], args.base, cwd=args.root)
    except (subprocess.CalledProcessError, ValueError) as e:
        print(f"could not read the entries on {args.base} ({getattr(e, 'stderr', '') or e}); failing closed")
        return 1
    if unreadable:
        for entry, why in sorted(unreadable.items()):
            print(f"::error::could not read submissions/{entry}/ on {args.base} ({why}); failing closed")
        return 1
    for entry, files in base.items():
        others.append((None, entry, *identity(files)))

    prs, compared, pr_number, warnings, compare_open = {}, False, args.pr_number, [], False
    if args.candidate and not args.repo:
        print(f"comparing {args.candidate} with the entries on {args.base} only")
    elif args.candidate and args.pr_number <= 0:
        print("::error::--candidate with --repo needs --pr-number, so the candidate's own pull request is not "
              "taken for another; failing closed")
        return 1
    elif args.candidate and _token_missing():
        print("::error::no GH_TOKEN or GITHUB_TOKEN in this job, so the candidate could not be compared with the "
              "other open pull requests; failing closed")
        return 1
    elif args.candidate:
        print(f"comparing {args.candidate} with the entries on {args.base} and in the other open PRs")
        compare_open = True
    elif not args.repo:
        print("note: no --repo given, so this run compares with the base branch only, not with open PRs")
    elif _token_missing():
        print("::warning::no GH_TOKEN or GITHUB_TOKEN in this job, so the comparison with the other open "
              "pull requests did not run; only the base branch was compared")
    else:
        compare_open = True
    if compare_open:
        try:
            prs = open_prs(args.repo, args.pr_number)
        except (subprocess.CalledProcessError, OSError, ValueError, KeyError) as e:
            detail = getattr(e, "stderr", None) or str(e)
            print(f"::error::could not list the open pull requests of {args.repo} ({str(detail).strip()}); "
                  "the comparison against open PRs did not run. Failing closed: rerun this check once GitHub answers")
            return 1
        if not pr_number:
            # A local run on a branch whose PR is already open: that PR is this one, not another filing.
            pr_number = own_pr(prs, args.root)
            if pr_number:
                prs.pop(pr_number)
                print(f"note: open PR #{pr_number} is the checked-out branch (its head, its branch name, or an "
                      "ancestor of the checked-out commit), so it is this PR; the other open PRs are compared with it")
        touched, failed = _list_touched(args.repo, sorted(prs))
        if failed is not None:
            number, e = failed
            print(f"::error::could not list the files of #{number} "
                  f"({str(getattr(e, 'stderr', '') or e).strip()}); failing closed")
            return 1
        compared = True
        print(f"{len(prs)} other open PR(s), {len(touched)} of them adding or changing submissions")
        if touched:
            try:
                store = fetch_heads(args.root, sorted(touched), args.repo)
            except (subprocess.CalledProcessError, OSError) as e:
                print(f"::error::could not fetch the heads of the open PRs "
                      f"({str(getattr(e, 'stderr', '') or e).strip()}); failing closed, rerun this check once "
                      "GitHub answers")
                return 1
            try:
                for number, entries in sorted(touched.items()):
                    try:
                        head, unreadable = pr_head_entries(store, number, entries)
                    except subprocess.CalledProcessError as e:
                        print(f"::error::could not read the head of #{number} ({e.stderr.strip()}); failing closed")
                        return 1
                    # Another PR's unreadable entry is that PR's problem, its own checks refuse it; it must
                    # not hold this one. It is named so a maintainer can see it was not compared.
                    for entry, why in sorted(unreadable.items()):
                        warnings.append(f"::warning::submissions/{entry}/ in open PR #{number} could not be read "
                                        f"({why}), so it was not compared with this PR")
                    for entry, files in head.items():
                        others.append((number, entry, *identity(files)))
            finally:
                drop_heads(store)

    for line in warnings:
        print(line)
    kept = kept_versions()
    mine = {entry: (ident, measured(tasks, kept)) for entry, (ident, tasks) in mine.items()}
    others = [(where, entry, ident, measured(tasks, kept)) for where, entry, ident, tasks in others]
    code, lines = verdict(matches(mine, others), pr_number, prs, candidate=bool(args.candidate))
    for line in lines:
        print(line)
    if code == 0:
        print(f"no decoder of this PR duplicates an entry on {args.base}"
              + (f" or in the {len(prs)} other open PR(s)" if compared else ""))
    return code


if __name__ == "__main__":
    sys.exit(main())
