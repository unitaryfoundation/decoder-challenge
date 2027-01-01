"""Check that every official result on the board is bound to the submission it evaluated.

An official run (.github/workflows/official.yml) evaluates submissions/<id>/ as
it stood at a pinned pull-request commit, and its results pull request adds
board/results/<id>.json. The submission itself merges through the
contributor's pull request. Later official runs load a reigning record from
submissions/<id>/ on main, so the directory on main must be the one that was
evaluated. Each result record carries ``submission_commit`` and
``submission_tree_sha256``, the digest below of the evaluated directory. It
runs on every pull request (verify/run_pr_checks.py) and on every push to main
(the sweep in pr-checks.yml), and checks, on the tree at --root:

1. every board/results/<id>.json names its submission's commit (40 hex
   digits) and tree digest (64 hex digits), and when it carries its envelope,
   the same two values as the plan inside it (envelope.claim, covered by
   envelope_sha256); and each run appended after the first, a fresh seed
   pair of the same attempt (``fresh_seed_pair_runs``), names its own commit
   and the record's tree digest, and its own envelope.claim matches them;
2. when submissions/<id>/ is present, its digest equals the recorded one;
3. every reigning record in board/leaders.json is either the pinned
   ``baselines`` module or exactly ``submissions/<id>`` with a matching
   ``id``, and in the second case that directory is on the tree (merge the
   submission's pull request before the results pull request that moves the
   record) and has a bound result record;
4. every board/extras/<id>.json (the run's held-out codes and reported-only
   tasks, published after its result) matches its own extras_sha256, and the
   result it was measured with, if that one is on the tree: the same commit and
   tree digest, and exactly the codes and tasks its envelope lists. It names the
   result by envelope_sha256. Beside any other result, or none yet, the board
   does not show it, so the two pull requests can merge in any order.

A result counts as bound only when every check in 1 holds.

The tree digest of a directory is the SHA-256 of the lines
``<sha256 of file>  <path>\\n``, one per regular file, sorted by path, where
the path is relative to the directory with ``/`` separators. It is what

    cd submissions/<id> && find . -type f | sed 's|^\\./||' | LC_ALL=C sort | xargs sha256sum | sha256sum

prints. File modes, timestamps and git metadata do not enter it. A path that is
a symlink or not a directory, and any symlink inside it, is refused.

    python3 verify/check_result_bindings.py              # this tree
    python3 verify/check_result_bindings.py --root PATH  # another tree
    python3 verify/check_result_bindings.py --digest submissions/<id>

Exit 0 when every binding holds, 1 otherwise. Standard library only.
"""

import argparse
import hashlib
import json
import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_COMMIT = re.compile(r"[0-9a-f]{40}")
_DIGEST = re.compile(r"[0-9a-f]{64}")


def tree_sha256(path):
    """The tree digest of the directory at ``path`` (see the module docstring).

    Raises ValueError for anything but a real directory of regular files: ``path`` itself a symlink
    or not a directory, or a symlink anywhere inside (os.walk lists a symlinked directory among the
    directories and never enters it, so it is refused there rather than skipped)."""
    if os.path.islink(path) or not os.path.isdir(path):
        raise ValueError(f"{path} is not a directory")
    lines = []
    for dirpath, dirs, files in os.walk(path):
        for name in dirs:
            if os.path.islink(os.path.join(dirpath, name)):
                raise ValueError(f"{os.path.join(dirpath, name)} is a symlink")
        dirs.sort()
        for name in files:
            full = os.path.join(dirpath, name)
            if os.path.islink(full) or not os.path.isfile(full):
                raise ValueError(f"{full} is not a regular file")
            with open(full, "rb") as f:
                digest = hashlib.sha256(f.read()).hexdigest()
            rel = os.path.relpath(full, path).replace(os.sep, "/")
            lines.append((rel.encode("utf-8"), digest))
    body = b"".join(f"{d}  ".encode() + rel + b"\n" for rel, d in sorted(lines))
    return hashlib.sha256(body).hexdigest()


def envelope_problems(env, where):
    """Problems with an envelope's integrity and its bound plan (envelope.claim).

    ``envelope_sha256`` covers every other field of the envelope, including the
    plan. The canonical form is what evaluator/evaluate.py checks in `rescore`.
    """
    if not isinstance(env, dict):
        return [f"{where}: no hashed envelope"]
    body = {k: v for k, v in env.items() if k != "envelope_sha256"}
    want = hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    out = []
    if env.get("envelope_sha256") != want:
        out.append(f"{where}: envelope_sha256 does not match its contents")
    if not isinstance(env.get("claim"), dict):
        out.append(f"{where}: no hashed envelope with its plan (envelope.claim)")
    return out


def extras_problems(root):
    """Problems with the records under board/extras/ (4 in the module docstring)."""
    out, d = [], os.path.join(root, "board", "extras")
    for name in sorted(os.listdir(d)) if os.path.isdir(d) else []:
        rel, sid = f"board/extras/{name}", name.removesuffix(".json")
        try:
            with open(os.path.join(d, name), encoding="utf-8") as f:
                rec = json.load(f)
            path = os.path.join(root, "board", "results", f"{sid}.json")
            result = {}
            if os.path.exists(path):
                with open(path, encoding="utf-8") as f:
                    result = json.load(f)
        except (OSError, ValueError) as e:
            out.append(f"{rel}: it or its result is not readable JSON ({e})")
            continue
        if not isinstance(rec, dict) or rec.get("submission_id") != sid:
            out.append(f"{rel}: its submission_id does not match the file name")
            continue
        body = {k: v for k, v in rec.items() if k != "extras_sha256"}
        want = hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        if rec.get("extras_sha256") != want:
            out.append(f"{rel}: extras_sha256 does not match its contents")
        env = result.get("envelope") or {}
        if not env or env.get("envelope_sha256") != rec.get("envelope_sha256"):
            continue
        for key in ("submission_commit", "submission_tree_sha256"):
            if rec.get(key) != result.get(key):
                out.append(f"{rel}: {key} differs from the one in board/results/{name}")
        names = {k: sorted(rec[k]) for k in ("held_out", "reported") if k in rec}
        if names != {k: sorted(v) for k, v in (env.get("extras") or {}).items()}:
            out.append(f"{rel}: its codes and tasks are not the ones the result's envelope lists")
    return out


def problems(root):
    out = extras_problems(root)
    results_dir = os.path.join(root, "board", "results")
    recorded = {}
    names = sorted(os.listdir(results_dir)) if os.path.isdir(results_dir) else []
    for name in names:
        if not name.endswith(".json"):
            continue
        rel = f"board/results/{name}"
        try:
            with open(os.path.join(results_dir, name), encoding="utf-8") as f:
                rec = json.load(f)
        except (OSError, ValueError) as e:
            out.append(f"{rel}: not readable JSON ({e})")
            continue
        sid = name[:-len(".json")]
        if rec.get("submission_id") != sid:
            out.append(f"{rel}: submission_id {rec.get('submission_id')!r} does not match the file name")
            continue
        commit, digest = rec.get("submission_commit"), rec.get("submission_tree_sha256")
        good = True
        if not isinstance(commit, str) or not _COMMIT.fullmatch(commit):
            out.append(f"{rel}: no submission_commit (the 40-hex commit the official run evaluated)")
            good = False
        if not isinstance(digest, str) or not _DIGEST.fullmatch(digest):
            out.append(f"{rel}: no submission_tree_sha256 (the digest of the evaluated submissions/{sid}/)")
            good = False
        # The top-level fields sit outside envelope_sha256; the plan inside the envelope is hashed.
        env = rec.get("envelope")
        for why in envelope_problems(env, rel):
            out.append(why)
            good = False
        claim = env.get("claim") if isinstance(env, dict) else None
        if isinstance(claim, dict):
            for key, value in (("submission_commit", commit), ("submission_tree_sha256", digest)):
                if claim.get(key) != value:
                    out.append(f"{rel}: {key} differs from the one in its hashed envelope (envelope.claim)")
                    good = False
        runs = rec.get("fresh_seed_pair_runs", [])
        if not isinstance(runs, list):
            out.append(f"{rel}: fresh_seed_pair_runs is not a list")
            good = False
            runs = []
        for i, run in enumerate(runs, 1):
            where = f"{rel}: fresh_seed_pair_runs[{i - 1}]"
            if not isinstance(run, dict):
                out.append(f"{where} is not an object")
                good = False
                continue
            rc = run.get("submission_commit")
            if not isinstance(rc, str) or not _COMMIT.fullmatch(rc):
                out.append(f"{where}: no submission_commit (the 40-hex commit that run evaluated)")
                good = False
            # The same attempt is the same submission: an unchanged tree (official.py owed_fresh_pair).
            if run.get("submission_tree_sha256") != digest:
                out.append(f"{where}: submission_tree_sha256 differs from the record's: a fresh seed pair "
                           "is owed only to the unchanged submission")
                good = False
            renv = run.get("envelope")
            for why in envelope_problems(renv, where):
                out.append(why)
                good = False
            rclaim = renv.get("claim") if isinstance(renv, dict) else None
            if isinstance(rclaim, dict):
                for key, value in (("submission_commit", rc), ("submission_tree_sha256", run.get("submission_tree_sha256"))):
                    if rclaim.get(key) != value:
                        out.append(f"{where}: {key} differs from the one in its hashed envelope (envelope.claim)")
                        good = False
        if not good:
            continue
        recorded[sid] = digest
        sub = os.path.join(root, "submissions", sid)
        if os.path.isdir(sub):
            try:
                actual = tree_sha256(sub)
            except (OSError, ValueError) as e:
                out.append(f"submissions/{sid}/: could not hash ({e})")
                continue
            if actual != digest:
                out.append(f"submissions/{sid}/ has tree digest {actual}, but {rel} records {digest} from commit "
                           f"{commit}: the merged submission is not the one the official run evaluated")
    leaders_path = os.path.join(root, "board", "leaders.json")
    try:
        with open(leaders_path, encoding="utf-8") as f:
            leaders = json.load(f).get("leaders", {})
    except (OSError, ValueError, AttributeError) as e:
        return out + [f"board/leaders.json: not readable ({e})"]
    for key, entry in sorted(leaders.items()):
        where = entry.get("submission") if isinstance(entry, dict) else None
        if where == "baselines":
            continue  # the pinned baselines/ module, part of the trusted tree
        m = re.fullmatch(r"submissions/([a-z0-9][a-z0-9-]{0,127})", where) if isinstance(where, str) else None
        if not m:
            out.append(f"board/leaders.json: {key} has submission {where!r}; a reigning record is either "
                       "'baselines' or exactly 'submissions/<id>'")
            continue
        sid = m.group(1)
        if entry.get("id") != sid:
            out.append(f"board/leaders.json: {key} has id {entry.get('id')!r} but lives in {where}")
        if not os.path.isdir(os.path.join(root, where)):
            out.append(f"board/leaders.json: {key} is {where}, which is not on this tree: merge the submission's "
                       "pull request (at the evaluated commit) before the results pull request that moves the record")
        elif sid not in recorded:
            out.append(f"board/leaders.json: {key} is {where}, which has no bound board/results/{sid}.json")
    return out


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", default=ROOT)
    ap.add_argument("--digest", help="print the tree digest of this directory and exit")
    args = ap.parse_args(argv)
    if args.digest:
        print(tree_sha256(args.digest))
        return 0
    bad = problems(os.path.abspath(args.root))
    if not bad:
        print("result bindings ok")
        return 0
    print("Result binding check failed:\n")
    for why in bad:
        print(f"  {why}")
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
