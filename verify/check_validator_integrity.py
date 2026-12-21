# Provenance: copied from unitaryfoundation/synthesis-challenge
#   path: verify/check_validator_integrity.py
#   commit: 07896f457333dfe81903334aed01090c5ecc182a
#   adapted: decoder-challenge's trusted closure: evaluator, runner, container, hostile suite, suite build, pins and build requirements, test requirements, freeze tooling, baselines, the board and the main freeze run;
#     compiled bytecode that Git tracks fails the check, and so does a Git checkout whose index cannot be read
"""Integrity check for the repo-local production verdict/policy closure (CI).

Validation is only as trustworthy as the entrypoints, local dependencies, schema,
build inputs, and workflow definitions that produce its verdicts. If one of those
could change without appearing in the manifest, a later submission would inherit a
different trusted gate with no re-pin to call attention to the change. This pins the
SHA-256 of the current repo-local production closure and fails if any of it drifts.

Effect: a change to the trusted stack cannot be silent. It must re-pin the manifest
(`--update`), and that manifest diff is a small line in the PR that the maintainer
who merges reads. Code submissions are still judged by the base branch's trusted
checkout; the manifest is the durable record of deliberate changes to that checkout.

  python verify/check_validator_integrity.py             # verify; exit 1 on drift
  python verify/check_validator_integrity.py --update     # re-pin a deliberate change
  python verify/check_validator_integrity.py --update --only board/leaders.json
                                                          # re-pin these files, keep every other pin
  python verify/check_validator_integrity.py --root PATH  # check another tree
"""

import argparse
import glob
import hashlib
import json
import os
import subprocess
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)

# Explicit repo-relative production closure: every local source or setting
# that can change a verdict or a check's outcome. The globs below add every
# file of the trusted directories, so a new trusted file must be pinned before
# it can run. Tests, submissions and generated output are not verdict
# dependencies. validator_manifest.json cannot hash itself without recursion.
TRUSTED = (
    # The maintainers, who merge changes to the trusted paths.
    ".github/CODEOWNERS",
    # The suite: what is built, from which upstream commit, and the SHA-256 of
    # every built circuit and model.
    "suite/suite.json",
    "suite/tasks/MANIFEST.json",
    "suite/build.py",
    # The build requirements the host runner installs, hash-locked, outside the
    # container in every workflow that builds the suite or runs the evaluator.
    "suite/requirements-build.in",
    "suite/requirements-build.txt",
    # The test requirements, which tests.yml installs on the host runner by the
    # same hash-locked line. tests/conftest.py is not pinned: the tests job runs
    # the pull request's own code by design, conftest.py included.
    "tests/requirements.in",
    "tests/requirements.txt",
    # The freeze parameters, which measure.yml reads on the host to plan its jobs.
    "freeze/params.json",
    # What every claim is tested against. board/attempts.json is not pinned:
    # the official publish job updates it on every results pull request, and a
    # pin there would force a re-pin on each one.
    "baselines/baselines.py",
    "board/leaders.json",
    # The main freeze run's draft baseline figures, which the site build shows.
    "freeze/main_run.json",
    # The bibliography the site build reads for the references page.
    "refs.bib",
    # The Makefile; see TRUSTED_GLOBS for the other names GNU make reads.
    "Makefile",
)

# Everything under .github/ (workflows in either extension, local actions,
# CODEOWNERS, templates), verify/ (every repository check and any data they
# read), schemas/ (the vendored envelope schema and its pin) and .githooks/
# (the hooks contributors install), recursively; the evaluator and the runner
# (sandbox, harness, output contract); the worker image's definition and
# hash-locked requirements; the hostile decoders the go/no-go check must
# contain; every file of the site build that renders the board; and the
# baselines; the suite (its pins, config and builder) and the freeze tooling
# measure.yml runs on the host to produce the board's draft figures. Each is
# recursive, so a helper module or package in a subdirectory is pinned too: a
# planted suite/json/ or freeze/json/ package would otherwise shadow the standard
# library for suite/build.py or freeze/plan.py, whose directory is first on
# sys.path. Only the circuits and models suite/build.py writes into suite/tasks/
# are left out (see GENERATED); suite/tasks/MANIFEST.json stays pinned.
TRUSTED_GLOBS = (".github/**", ".githooks/**", "schemas/**", "verify/**", "evaluator/**", "runner/**",
                 "container/**", "hostile/**", "site/**", "baselines/**", "suite/**", "freeze/**",
                 # The contributor CLI, every file of it: .githooks/pre-push runs it, and a module beside
                 # it is importable from it. With the makefiles, it runs on the machine of whoever checks
                 # out a branch, so it is pinned like the hooks.
                 "cli/**",
                 # Every makefile GNU make reads, in its order: GNUmakefile, makefile, then Makefile. The
                 # bracket makes each a pattern, matched case-sensitively against the directory listing,
                 # so a case-insensitive file system does not report Makefile under the other names.
                 "GNUmakefil[e]", "[m]akefile", "[M]akefile")
# Never pinned: the manifest itself, and caches and compiled bytecode. A cache
# in a local checkout is skipped, but bytecode Git tracks fails the check (see
# tracked_bytecode), since Python would import it in place of the pinned source.
UNTRACKED = ("verify/validator_manifest.json",)
UNTRACKED_PARTS = ("__pycache__",)
UNTRACKED_SUFFIXES = (".pyc",)
# The build output suite/build.py writes, and .gitignore ignores: a circuit, a
# model and their emlint reports, each directly in suite/tasks/. Nothing else
# under suite/ is left out, so a file in a subdirectory of suite/tasks/, or of
# any other kind there, is pinned like the rest of the suite.
GENERATED_DIR = "suite/tasks/"
GENERATED_SUFFIXES = (".stim", ".dem", ".emlint.json")


def _is_bytecode(relative):
    return relative.endswith(UNTRACKED_SUFFIXES) or any(part in UNTRACKED_PARTS for part in relative.split("/"))


def _is_generated(relative):
    if not relative.startswith(GENERATED_DIR):
        return False
    name = relative[len(GENERATED_DIR):]
    return "/" not in name and name.endswith(GENERATED_SUFFIXES)


def tracked_bytecode(root=_ROOT):
    """Return the .pyc files and __pycache__ entries Git tracks outside submissions/.

    .gitignore does not stop `git add -f`, and a tracked `__pycache__/x.<tag>.pyc` or a sourceless
    `x.pyc` is imported in place of (or without) a pinned source. Only Git's index counts, so the
    untracked caches of a local checkout never fail the check. A tree with no `.git` is not a Git
    checkout and tracks nothing. A tree with one whose index cannot be read (Git missing, or the
    repository broken) returns None: the caller fails closed rather than report no bytecode.
    Submissions are left to the pull-request checks, which refuse bytecode there."""
    try:
        out = subprocess.run(["git", "-C", root, "ls-files", "-z"], capture_output=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        return None if os.path.lexists(os.path.join(root, ".git")) else []
    paths = (p.decode("utf-8", "surrogateescape") for p in out.split(b"\0") if p)
    return sorted(p for p in paths if _is_bytecode(p) and not p.startswith("submissions/"))


def trusted_files(root=_ROOT):
    files = list(TRUSTED)
    for pattern in TRUSTED_GLOBS:
        for path in sorted(glob.glob(os.path.join(root, pattern), recursive=True, include_hidden=True)):
            if not os.path.isfile(path):
                continue
            relative = os.path.relpath(path, root).replace(os.sep, "/")
            if relative in UNTRACKED or _is_bytecode(relative) or _is_generated(relative):
                continue
            if relative not in files:
                files.append(relative)
    return tuple(files)


def _manifest_path(root):
    return os.path.join(root, "verify", "validator_manifest.json")


def _sha256(root, filename):
    with open(os.path.join(root, filename), "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def current_hashes(root=_ROOT):
    return {fn: _sha256(root, fn) for fn in trusted_files(root) if os.path.isfile(os.path.join(root, fn))}


def update_only(root, names):
    """Re-pin only ``names``, keeping every other pin as it is, so drift elsewhere still fails the check.

    The official run's publish job uses this after it moves a record: it changes board/leaders.json
    and nothing else, so re-pinning the whole closure there could absorb a change on main."""
    expected = trusted_files(root)
    manifest_path = _manifest_path(root)
    try:
        with open(manifest_path) as f:
            manifest = json.load(f)
    except (OSError, ValueError) as e:
        print(f"FAIL: could not read integrity manifest: {e}")
        return 1
    files = manifest.get("files") if isinstance(manifest, dict) else None
    if not isinstance(files, dict):
        print("FAIL: integrity manifest 'files' must be an object")
        return 1
    for fn in names:
        if fn not in expected:
            print(f"FAIL: {fn} is not a trusted file; --only re-pins trusted files only")
            return 1
        if not os.path.isfile(os.path.join(root, fn)):
            print(f"FAIL: {fn} is missing from the tree")
            return 1
    for fn in names:
        files[fn] = _sha256(root, fn)
    with open(manifest_path, "w") as f:
        json.dump(manifest, f, indent=2)
        f.write("\n")
    print(f"re-pinned {', '.join(names)} -> {os.path.relpath(manifest_path, root)}")
    return 0


def update(root=_ROOT):
    expected = trusted_files(root)
    hashes = current_hashes(root)
    missing = [fn for fn in expected if fn not in hashes]
    if missing:
        print("FAIL: cannot re-pin an incomplete trusted validation closure:")
        for fn in missing:
            print(f"  - {fn}: missing from tree")
        return 1
    manifest = {
        "_comment": (
            "Pinned SHA-256 of every trusted file: the evaluator, the runner, "
            "the worker image, the hostile suite, the repository checks, the workflows, "
            "the suite pins and build requirements, the test requirements, the freeze "
            "tooling, the baselines, the board, the main "
            "freeze run's figures, the site build and refs.bib. "
            "CI (check_validator_integrity.py) fails if any of these files "
            "drifts from this pin. Re-pin deliberately with "
            "`python verify/check_validator_integrity.py --update`; the "
            "maintainer who merges reads the manifest diff."
        ),
        "files": hashes,
    }
    manifest_path = _manifest_path(root)
    with open(manifest_path, "w") as f:
        json.dump(manifest, f, indent=2)
        f.write("\n")
    print(f"re-pinned {len(expected)} files -> {os.path.relpath(manifest_path, root)}")
    return 0


def check(root=_ROOT):
    manifest_path = _manifest_path(root)
    if not os.path.exists(manifest_path):
        print(f"FAIL: no manifest at {manifest_path}; run --update to create it")
        return 1
    try:
        with open(manifest_path) as f:
            pinned = json.load(f).get("files", {})
    except (OSError, ValueError) as e:
        print(f"FAIL: could not read integrity manifest: {e}")
        return 1
    if not isinstance(pinned, dict):
        print("FAIL: integrity manifest 'files' must be an object")
        return 1
    cur = current_hashes(root)
    expected = trusted_files(root)
    # Checking another tree (--root) means this checker's trusted list is the
    # base branch's and the manifest is the other tree's. A change that grows
    # or shrinks the list re-pins in its own tree, which this list cannot see
    # yet, so the two may differ by exactly that change: a file the other tree
    # pins at its present hash, or a file it neither carries nor pins. Every
    # other mismatch still fails, and the maintainer who merges reads the manifest diff.
    foreign = os.path.abspath(root) != os.path.abspath(_ROOT)
    drift, notes = [], []
    if foreign:
        # The trusted checkout's own trusted files are expected too, so a change
        # cannot delete one and unpin it in the same diff. A file the change adds
        # to the trusted set is reported, so a grown closure is never silent.
        base_files = trusted_files(_ROOT)
        for fn in expected:
            if fn not in base_files:
                notes.append(f"{fn}: added to the trusted files by this change; it must be pinned, and the maintainer who merges reads the manifest diff")
        expected = tuple(dict.fromkeys(expected + base_files))
    for fn in expected:
        if fn not in cur:
            # Removing a trusted file is never silent: it fails here, and a
            # maintainer who wants it merges past this check deliberately.
            drift.append(f"{fn}: missing from tree (removing a trusted file needs a maintainer's override)")
        elif fn not in pinned:
            drift.append(f"{fn}: not pinned (new trusted file)")
        elif pinned[fn] != cur[fn]:
            drift.append(f"{fn}: changed (pinned {pinned[fn][:12]}..., now {cur[fn][:12]}...)")
    stale = [fn for fn in pinned if fn not in expected]
    for fn in stale:
        path = os.path.join(root, fn)
        if foreign and os.path.isfile(path) and _sha256(root, fn) == pinned[fn]:
            notes.append(f"{fn}: added to the trusted list by this change")
        else:
            drift.append(f"{fn}: pinned but no longer in the trusted list")
    tracked = tracked_bytecode(root)
    if tracked is None:
        drift.append(".git: could not list the files Git tracks (`git ls-files` failed), "
                     "so tracked bytecode cannot be ruled out")
    for fn in tracked or ():
        drift.append(f"{fn}: compiled bytecode tracked by Git (Python can import it in place of a pinned source)")
    for n in notes:
        print(f"note: {n}")
    if drift:
        print("FAIL: the trusted validation stack drifted from its pin:")
        for d in drift:
            print(f"  - {d}")
        print(
            "\nIf this change is intended, re-pin with "
            "`python verify/check_validator_integrity.py --update` and commit the "
            "manifest; the maintainer who merges reads its diff (these files gate "
            "what the board accepts)."
        )
        return 1
    print(f"ok: trusted validation stack matches the pin ({len(expected)} files)")
    return 0


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=_ROOT, help="repository tree to check (default: this checkout)")
    ap.add_argument("--update", action="store_true", help="replace the manifest with hashes from the selected tree")
    ap.add_argument("--only", nargs="+", metavar="PATH",
                    help="with --update: re-pin only these repo-relative files and keep every other pin")
    args = ap.parse_args(argv)
    root = os.path.abspath(args.root)
    if args.only and not args.update:
        ap.error("--only goes with --update")
    if args.only:
        return update_only(root, args.only)
    return update(root) if args.update else check(root)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
