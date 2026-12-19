# Provenance: copied from unitaryfoundation/synthesis-challenge
#   path: verify/check_submission_tree.py
#   commit: 07896f457333dfe81903334aed01090c5ecc182a
#   adapted: a decoder submission's file rules from check_submission_scope.py; the duplicate-circuit rule dropped
"""Sweep submissions/ for stray files: every entry is a flat directory of allowed submission files.

    python3 verify/check_submission_tree.py [--root .]

Every entry holds submission.json and at least one .py module, optionally
.npz or .safetensors weights, and nothing else: no other file type, no
subdirectory, no symlink. The pull-request scope check already enforces this
for each new entry; this sweep runs on main, so a direct push or a bad merge
is caught as well. Exit 0 if the tree is clean, 1 otherwise. Standard library
only.
"""

import argparse
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from check_submission_scope import ENVELOPE_FILE, MODULE_FILE_RE, SUBMISSION_ID_RE, is_submission_file  # noqa: E402


def problems(root: pathlib.Path):
    sub = root / "submissions"
    out = []
    if not sub.is_dir():
        return []  # no submission has been merged yet
    for p in sorted(sub.iterdir()):
        rel = p.relative_to(root).as_posix()
        if p.is_symlink():
            out.append(f"{rel}: a symlink")
        elif not p.is_dir():
            out.append(f"{rel}: a file directly under submissions/")
        elif not SUBMISSION_ID_RE.fullmatch(p.name):
            out.append(f"{rel}: not a valid submission id")
        else:
            children = sorted(p.iterdir())
            names = {q.name for q in children}
            if ENVELOPE_FILE not in names:
                out.append(f"{rel}: missing {ENVELOPE_FILE}")
            if not any(MODULE_FILE_RE.fullmatch(n) for n in names):
                out.append(f"{rel}: no .py module")
            for q in children:
                qrel = q.relative_to(root).as_posix()
                if q.is_symlink():
                    out.append(f"{qrel}: a symlink")
                elif q.is_dir():
                    out.append(f"{qrel}: a subdirectory; a submission is one flat directory")
                elif not q.is_file():
                    out.append(f"{qrel}: not a regular file")
                elif not is_submission_file(q.name):
                    out.append(f"{qrel}: not a file a submission may hold")
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", default=".")
    args = ap.parse_args(argv)
    found = problems(pathlib.Path(args.root))
    for f in found:
        print(f"::error::{f}")
    print("submission tree ok" if not found else f"{len(found)} problem(s) in submissions/")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
