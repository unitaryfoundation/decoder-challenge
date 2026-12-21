# Provenance: copied from unitaryfoundation/synthesis-challenge
#   path: verify/check_size_budget.py
#   commit: 07896f457333dfe81903334aed01090c5ecc182a
#   adapted: per-file caps and the per-submission weights cap follow check_submissions_format.py; the built suite models are skipped
"""Size budget audit for the working tree.

Ratchets the cost of the repository so a PR cannot silently grow it.
Thresholds are deliberately generous today and should be tightened as the
board fills.

    python3 verify/check_size_budget.py              # report + verdict
    python3 verify/check_size_budget.py --root PATH  # another tree
    python3 verify/check_size_budget.py --quiet      # counts only

Checks:
  1. No submission.json under submissions/ exceeds MAX_ENVELOPE_BYTES, no .py
     module exceeds MAX_MODULE_BYTES, no submission's modules exceed
     MAX_MODULES_BYTES in total, no submission's weights (.npz,
     .safetensors) exceed MAX_WEIGHTS_BYTES in total, and no other file under
     submissions/ exceeds MAX_OTHER_FILE_BYTES.
  2. Total size of submissions/ does not exceed SUBMISSIONS_BUDGET_BYTES.
  3. Total size of suite/ does not exceed SUITE_BUDGET_BYTES.
  4. Total size of the tree (hidden directories and build output excluded)
     does not exceed TREE_BUDGET_BYTES.

The committed tree is about 0.3 MB. The circuits and models suite/build.py
writes into suite/tasks/ are gitignored build output and are not counted.

Exit status is 0 on a clean tree, 1 otherwise.
"""

import argparse
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from check_submissions_format import (  # noqa: E402  one set of caps for every check
    MAX_ENVELOPE_BYTES, MAX_MODULE_BYTES, MAX_MODULES_BYTES, MAX_WEIGHTS_BYTES, WEIGHTS_SUFFIXES,
)

# The scope check admits no other file; one that slips in by a direct push stays small.
MAX_OTHER_FILE_BYTES = 2_000_000
# Generous today; tighten as the board fills. The tree holds submissions/ and
# suite/, so its budget must exceed both together, or it trips first.
SUBMISSIONS_BUDGET_BYTES = 200_000_000
SUITE_BUDGET_BYTES = 10_000_000
TREE_BUDGET_BYTES = 250_000_000

# Directories that are never committed (see .gitignore): skipped at the root of the tree only, so
# a submission with the id "build" is still counted. Hidden directories are skipped at every depth,
# and __pycache__ (never a valid submission id) too.
SKIP_DIRS = {"__pycache__", "_site", "build"}
SKIP_EVERYWHERE = {"__pycache__"}
# The circuits and models suite/build.py writes next to MANIFEST.json (see .gitignore).
BUILT_SUFFIXES = (".stim", ".dem")


def _walk(path, root):
    """Yield every file under ``path``, skipping hidden and build directories and the built suite.

    SKIP_DIRS applies to the directories directly under ``root``, the repository root."""
    top = os.path.abspath(root)
    for dirpath, dirs, files in os.walk(path):
        skip = SKIP_DIRS if os.path.abspath(dirpath) == top else SKIP_EVERYWHERE
        dirs[:] = [d for d in dirs if not d.startswith(".") and d not in skip]
        built = os.path.basename(dirpath) == "tasks" and os.path.basename(os.path.dirname(dirpath)) == "suite"
        for fn in files:
            if not (built and fn.endswith(BUILT_SUFFIXES)):
                yield os.path.join(dirpath, fn)


def dir_size(path, root):
    total = 0
    if not os.path.isdir(path):
        return 0
    for full in _walk(path, root):
        try:
            total += os.path.getsize(full)
        except OSError:
            pass
    return total


def file_cap(fn):
    """Return the per-file cap for a file named ``fn`` under submissions/."""
    if fn == "submission.json":
        return MAX_ENVELOPE_BYTES
    if fn.endswith(".py"):
        return MAX_MODULE_BYTES
    if fn.endswith(WEIGHTS_SUFFIXES):
        return MAX_WEIGHTS_BYTES
    return MAX_OTHER_FILE_BYTES


def _submission_dir(rel):
    """submissions/<id> for a file anywhere under it, so files in subdirectories count toward the
    submission's own totals (the scope check refuses subdirectories on a pull request, but this
    budget also runs on direct pushes)."""
    parts = rel.split(os.sep)
    return os.path.join(*parts[:2]) if len(parts) > 2 else os.path.dirname(rel)


def audit(root, quiet=False):
    problems = []
    submissions_dir = os.path.join(root, "submissions")
    suite_dir = os.path.join(root, "suite")

    # 1. per-file caps, and each submission's weights in total
    weights, modules = {}, {}
    if os.path.isdir(submissions_dir):
        for full in _walk(submissions_dir, root):
            try:
                sz = os.path.getsize(full)
            except OSError:
                continue
            cap = file_cap(os.path.basename(full))
            rel = os.path.relpath(full, root)
            if sz > cap:
                problems.append(f"oversized submission file: {rel} ({sz} > {cap})")
            if full.endswith(WEIGHTS_SUFFIXES):
                d = _submission_dir(rel)
                weights[d] = weights.get(d, 0) + sz
            if full.endswith(".py"):
                d = _submission_dir(rel)
                modules[d] = modules.get(d, 0) + sz
    for d, total in sorted(modules.items()):
        if total > MAX_MODULES_BYTES:
            problems.append(f"oversized modules: {d} ({total} > {MAX_MODULES_BYTES} in total)")
    for d, total in sorted(weights.items()):
        if total > MAX_WEIGHTS_BYTES:
            problems.append(f"oversized weights: {d} ({total} > {MAX_WEIGHTS_BYTES} in total)")

    # 2. submissions budget
    ssz = dir_size(submissions_dir, root)
    if ssz > SUBMISSIONS_BUDGET_BYTES:
        problems.append(f"submissions/ exceeds budget: {ssz} > {SUBMISSIONS_BUDGET_BYTES} bytes")

    # 3. suite budget
    usz = dir_size(suite_dir, root)
    if usz > SUITE_BUDGET_BYTES:
        problems.append(f"suite/ exceeds budget: {usz} > {SUITE_BUDGET_BYTES} bytes")

    # 4. tree budget
    tsz = dir_size(root, root)
    if tsz > TREE_BUDGET_BYTES:
        problems.append(f"tree exceeds budget: {tsz} > {TREE_BUDGET_BYTES} bytes")

    if quiet:
        print(f"size problems: {len(problems)}")
    else:
        for p in problems:
            print(p)
        if not problems:
            print(f"ok: submissions={ssz} bytes, suite={usz} bytes, tree={tsz} bytes")
    return 0 if not problems else 1


def main(argv):
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", default=ROOT)
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)
    return audit(args.root, quiet=args.quiet)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
