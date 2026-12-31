# Provenance: copied from unitaryfoundation/synthesis-challenge
#   path: verify/check_added_blobs.py
#   commit: f1db4f9bdf684a7c9e82f06eed2b4baf9b363f89
#   adapted: per-name caps for a submission's submission.json, .py modules and weights; .npz and .safetensors weights in a submission directory are the one binary exception;
#     upstream's 32 KiB cap on notes/ and fieldnotes/ not ported (both are trusted paths here)
"""Refuse the blobs a pull request must not add: any binary or archive, and any file over a size cap.

A deleted file never leaves the Git history, so a blob a PR adds is carried by
every later clone. Every file this repository takes is plain text, with one
exception: a submission's weights, as .npz or .safetensors files directly in
submissions/<id>/. A decoder module is a .py source file and an envelope is
JSON, and a compressed, pickled or compiled copy of either is never accepted.

    python3 verify/check_added_blobs.py --base origin/main
    python3 verify/check_added_blobs.py --base origin/main --max-bytes 1000000 --allow 'suite/data/*.json'

Checks every file the diff against ``--base`` adds or modifies (a modified
file that grew past the cap counts; a deletion never does):

  1. No path has a binary or archive extension (BINARY_EXTENSIONS: zip, gz,
     tar, npz, pickle, images, ...), wherever it is, except weights
     (``submissions/<id>/*.npz`` and ``submissions/<id>/*.safetensors``), whose
     structure the format check reads (verify/weights_format.py).
  2. No file other than those weights contains a NUL byte or is not valid UTF-8.
  3. No file is larger than its cap, unless its path matches an ``--allow``
     glob: MAX_ENVELOPE_BYTES for ``submissions/<id>/submission.json``,
     MAX_MODULE_BYTES for ``submissions/<id>/*.py``, MAX_WEIGHTS_BYTES for a
     weights file (the 10 MB total per submission is the format check's), and
     ``--max-bytes`` (default MAX_BLOB_BYTES) for every other file. An
     ``--allow`` glob never exempts checks 1 and 2, nor a submission file.
  4. No added or modified entry is a symlink (mode 120000) or a gitlink
     (mode 160000, a submodule): the repository takes regular files only.
     A symlink is a tiny blob whose target the checks would otherwise follow
     into a file the PR never added.

Renames are not detected (``--no-renames``): a renamed file is an added file.

The default cap is set from the tree: the largest committed file is well under
0.1 MB, so 2 MB leaves room for anything else a PR legitimately adds.
Exit status is 0 when nothing is refused, 1 otherwise, and 2 when the diff
could not be computed (fail closed).
"""

import argparse
import fnmatch
import os
import re
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MAX_BLOB_BYTES = 2_000_000
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
# One rule for every check: the caps, the file names and the mode of a submission file.
from check_submissions_format import MAX_ENVELOPE_BYTES, MAX_MODULE_BYTES, MAX_WEIGHTS_BYTES  # noqa: E402
from check_submission_scope import REGULAR_MODE as SUBMISSION_FILE_MODE  # noqa: E402

ENVELOPE_PATH = re.compile(r"submissions/[^/]+/submission\.json")
MODULE_PATH = re.compile(r"submissions/[^/]+/[^/]+\.py")
WEIGHTS_PATH = re.compile(r"submissions/[^/]+/[^/]+\.(?:npz|safetensors)")
FIELDNOTE_PATH = re.compile(r"fieldnotes/[^/]+\.md")
MAX_FIELDNOTE_BYTES = 32 * 1024

REGULAR_MODES = (SUBMISSION_FILE_MODE, "100755")
# Compressed, archive, serialized and image formats. Matched case-insensitively on the path suffix.
BINARY_EXTENSIONS = (
    ".zip", ".gz", ".tgz", ".tar", ".bz2", ".tbz2", ".xz", ".txz", ".zst", ".lz4", ".lzma", ".7z", ".rar",
    ".npz", ".npy", ".pkl", ".pickle", ".joblib", ".h5", ".hdf5", ".parquet", ".feather", ".arrow", ".safetensors",
    ".pt", ".pth", ".onnx",
    ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".tif", ".tiff", ".webp", ".ico", ".pdf",
    ".whl", ".egg", ".so", ".dylib", ".dll", ".exe", ".pyc", ".o", ".a", ".bin",
)  # fmt: skip


def changed_paths(base, root):
    """Paths the tree adds, modifies, or changes the type of against ``base``.

    Two-dot, so a shallow fetch of the base works. A type change (T) is a
    regular file replaced by a symlink or a gitlink, or the reverse, so it is
    listed with the additions and modifications.
    """
    try:
        out = subprocess.check_output(
            ["git", "diff", "-z", "--name-only", "--no-renames", "--diff-filter=AMT", base, "HEAD"], cwd=root, text=True
        )
    except Exception as e:  # noqa: BLE001 - an uncomputable diff is a refusal, not a pass
        print(f"could not diff against {base}: {e}")
        return None
    return [p for p in out.split("\0") if p]


def non_regular_problems(paths, root):
    """Return (path, reason) pairs for added or modified entries that are not regular files.

    ``git ls-tree`` reports the mode and object of each path at HEAD: 100644
    and 100755 are regular files, 120000 is a symlink and 160000 a gitlink
    (submodule). Only regular files are accepted. Return None when git cannot
    report the entries, so the caller fails closed.
    """
    if not paths:
        return []
    try:
        out = subprocess.check_output(["git", "ls-tree", "-z", "HEAD", "--", *sorted(paths)], cwd=root, text=True)
    except Exception as e:  # noqa: BLE001 - an unreadable tree is a refusal, not a pass
        print(f"could not read entry modes from HEAD: {e}")
        return None
    entries = {}
    for record in out.split("\0"):
        if not record:
            continue
        meta, sep, rel = record.partition("\t")
        parts = meta.split()
        if sep and len(parts) >= 3:
            entries[rel] = (parts[0], parts[2])
    problems = []
    for rel in sorted(paths):
        mode, oid = entries.get(rel, ("", ""))
        if rel.startswith("submissions/") and mode in REGULAR_MODES and mode != SUBMISSION_FILE_MODE:
            # The scope check's rule: a submission file is a plain, non-executable file.
            problems.append((rel, f"an executable file in submissions/; submission files are mode {SUBMISSION_FILE_MODE}"))
            continue
        if mode in REGULAR_MODES:
            continue
        if mode == "120000":
            try:
                target = subprocess.check_output(["git", "cat-file", "blob", oid], cwd=root, text=True).strip()
            except Exception as e:  # noqa: BLE001 - an unreadable link is a refusal, not a pass
                print(f"could not read symlink {rel} from HEAD: {e}")
                return None
            problems.append((rel, f"a symlink to {target!r}; the repository takes regular files only"))
        elif mode == "160000":
            problems.append((rel, "a gitlink (submodule); the repository takes regular files only"))
        else:
            problems.append((rel, f"an entry of mode {mode or 'unknown'}; the repository takes regular files only"))
    return problems


def size_cap(rel, max_bytes):
    """Return the size cap for ``rel``, a short name for it, and whether ``--allow`` may lift it."""
    if ENVELOPE_PATH.fullmatch(rel):
        return MAX_ENVELOPE_BYTES, "submission.json", False
    if MODULE_PATH.fullmatch(rel):
        return MAX_MODULE_BYTES, "submission module", False
    if WEIGHTS_PATH.fullmatch(rel):
        return MAX_WEIGHTS_BYTES, "weights file", False
    if FIELDNOTE_PATH.fullmatch(rel):
        return MAX_FIELDNOTE_BYTES, "fieldnote", False
    return max_bytes, "file a PR adds", True


def content_problem(full):
    """None when the file is UTF-8 text without NUL bytes, else a short reason."""
    with open(full, "rb") as f:
        data = f.read()
    if b"\0" in data:
        return "contains NUL bytes; the repository takes plain-text files only"
    try:
        data.decode("utf-8")
    except UnicodeDecodeError as e:
        return f"not valid UTF-8 (byte {e.start}); the repository takes plain-text files only"
    return None


def audit(paths, root, *, max_bytes=MAX_BLOB_BYTES, allow=()):
    """Return (path, reason) pairs for the paths this check refuses."""
    problems = []
    for rel in sorted(paths):
        weights = bool(WEIGHTS_PATH.fullmatch(rel))
        if rel.lower().endswith(BINARY_EXTENSIONS) and not weights:
            problems.append((rel, "a binary or archive format; the repository takes plain-text files only"))
            continue
        full = os.path.join(root, rel)
        if os.path.islink(full) or not os.path.isfile(full):
            continue
        size = os.path.getsize(full)
        cap, what, liftable = size_cap(rel, max_bytes)
        allowed = liftable and any(fnmatch.fnmatch(rel, g) for g in allow)
        if size > cap and not allowed:
            problems.append((rel, f"{size:,} bytes, over the {cap:,}-byte cap for a {what}"))
            continue
        why = None if weights else content_problem(full)
        if why:
            problems.append((rel, why))
    return problems


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--base", default="origin/main", help="the ref the PR is diffed against")
    ap.add_argument("--root", default=ROOT)
    ap.add_argument("--max-bytes", type=int, default=MAX_BLOB_BYTES)
    ap.add_argument("--allow", action="append", default=[], help="a path glob exempt from the size caps (repeatable)")
    a = ap.parse_args(argv)
    paths = changed_paths(a.base, a.root)
    if paths is None:
        return 2
    mode_problems = non_regular_problems(paths, a.root)
    if mode_problems is None:
        return 2
    try:
        problems = audit(paths, a.root, max_bytes=a.max_bytes, allow=a.allow)
    except Exception as e:  # noqa: BLE001 - an unreadable file is a refusal, not a pass
        print(f"could not read an added file: {e}")
        return 2
    problems = sorted(mode_problems + problems)
    if not problems:
        print(f"added blobs ok ({len(paths)} added or modified file(s) checked against {a.base})")
        return 0
    print("This PR adds files the repository does not take:")
    for rel, why in problems:
        print(f"  {rel}: {why}")
    print(
        "\nEvery committed file is plain text, except a submission's .npz or .safetensors weights: "
        "commit a decoder as .py source and its envelope as submission.json, never a compressed, "
        "pickled or compiled copy. A symlink or a gitlink is not a file the repository takes: add the real file."
    )
    return 1


if __name__ == "__main__":
    sys.exit(main())
