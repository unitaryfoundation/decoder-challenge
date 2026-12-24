# Provenance: copied from unitaryfoundation/synthesis-challenge
#   path: verify/check_upstream_drift.py
#   commit: 07896f457333dfe81903334aed01090c5ecc182a
#   adapted: the request's User-Agent names this repository; in a git checkout only tracked files are read
"""Report copied files whose upstream source changed since the commit in their provenance header.

    python3 verify/check_upstream_drift.py [--root .] [--out report.md]

Every file copied from a public repository starts with a header:

    # Provenance: copied from unitaryfoundation/<repo>
    #   path: <path upstream>
    #   commit: <full commit>

For each one, this fetches the upstream file at that commit and at the
upstream default branch, from raw.githubusercontent.com, and lists the files
that differ, or that were moved or deleted upstream. It never changes a pin:
a maintainer reads the report and decides. Exit 0 if nothing drifted, 1 if
something did, 2 if upstream could not be read. Standard library only.
"""

import argparse
import pathlib
import re
import subprocess
import sys
import urllib.error
import urllib.request

HEADER = re.compile(r"^# Provenance: copied from (unitaryfoundation/[A-Za-z0-9_.-]+)\n#   path: (\S+)\n"
                    r"#   commit: ([0-9a-f]{40})", re.M)
SKIP = {".git", ".venv", "build", "__pycache__", "node_modules"}


def tree_files(root: pathlib.Path):
    """The files git tracks in a checkout, so that other worktrees and scratch directories inside it are
    left out; every file under a root that is not a checkout."""
    if not (root / ".git").exists():
        return sorted(root.rglob("*"))
    out = subprocess.run(["git", "-C", str(root), "ls-files", "-z"], check=True, capture_output=True, text=True).stdout
    return sorted(root / name for name in out.split("\0") if name)


def copied_files(root: pathlib.Path):
    for p in tree_files(root):
        if p.is_file() and not SKIP.intersection(p.relative_to(root).parts) and p.suffix in (".py", ".sh", ".yml", ""):
            try:
                head = p.read_text(errors="replace")[:2000]
            except OSError:
                continue
            m = HEADER.search(head)
            if m:
                yield p.relative_to(root).as_posix(), m.group(1), m.group(2), m.group(3)


def fetch(repo, ref, path):
    url = f"https://raw.githubusercontent.com/{repo}/{ref}/{path}"
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "decoder-drift-check"}),
                                    timeout=30) as r:
            return r.read()
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", default=".")
    ap.add_argument("--out")
    args = ap.parse_args(argv)
    drifted, checked = [], 0
    try:
        for local, repo, path, commit in copied_files(pathlib.Path(args.root)):
            checked += 1
            pinned, current = fetch(repo, commit, path), fetch(repo, "HEAD", path)
            if pinned is None:
                drifted.append(f"- `{local}`: `{path}` is missing upstream at the pinned commit `{commit[:12]}`")
            elif current is None:
                drifted.append(f"- `{local}`: `{path}` was moved or deleted upstream since `{commit[:12]}`")
            elif pinned != current:
                drifted.append(f"- `{local}`: `{repo}/{path}` changed upstream since `{commit[:12]}`")
    except (urllib.error.URLError, TimeoutError) as e:
        print(f"::error::could not read upstream ({e}); rerun later")
        return 2
    report = (f"{len(drifted)} of {checked} copied file(s) drifted from their upstream source.\n\n" + "\n".join(drifted)
              + "\n\nEach entry needs a decision: port the upstream change and update the header's commit, "
                "or record why the copy stays as it is.\n") if drifted else f"none of {checked} copied file(s) drifted\n"
    print(report)
    if args.out:
        pathlib.Path(args.out).write_text(report)
    return 1 if drifted else 0


if __name__ == "__main__":
    sys.exit(main())
