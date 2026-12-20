# Provenance: copied from unitaryfoundation/synthesis-challenge
#   path: verify/run_pr_checks.py
#   commit: 07896f457333dfe81903334aed01090c5ecc182a
#   adapted: the duplicate check dropped (it compares circuits); no --repo or --pr-number
"""Run every repository check on a pull request, from the trusted checkout.

CI checks out the pull request as submitted/ and the base branch as trusted/,
then runs this file from trusted/. Every check is the base branch's copy, run
against the submitted tree with --root, so a pull request cannot change a
check before it judges it. The list of checks is fixed here: a planned check
missing from the trusted checkout fails the run rather than being skipped, so
removing a check from main cannot quietly turn it off. Every check runs, so
one failure does not hide another.

    python3 verify/run_pr_checks.py --root ../submitted --base origin/main \\
        --author LOGIN --body-file PATH

Exit 0 if every check that ran passed, 1 otherwise. Standard library only.
"""

import argparse
import pathlib
import re
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent


def maintainers(codeowners_path):
    """GitHub logins named in CODEOWNERS: the only accounts that may add baselines."""
    logins = []
    for line in pathlib.Path(codeowners_path).read_text().splitlines():
        line = line.split("#", 1)[0].strip()
        for tok in line.split()[1:]:
            m = re.fullmatch(r"@([A-Za-z0-9](?:[A-Za-z0-9-]{0,38}))", tok)
            if m and m.group(1).lower() not in logins:
                logins.append(m.group(1).lower())
    return logins


def plan(args):
    root, base = args.root, args.base
    owners = ",".join(maintainers(HERE.parent / ".github" / "CODEOWNERS"))
    return [
        ("submission scope", "check_submission_scope.py", ["--root", root, "--base", base]),
        ("authorship", "check_authorship.py", ["--root", root, "--base", base, "--author", args.author,
                                               "--maintainers", owners]),
        ("size budget", "check_size_budget.py", ["--root", root]),
        ("added blobs", "check_added_blobs.py", ["--root", root, "--base", base]),
        ("submission format", "check_submissions_format.py", ["--root", root, "--base", base]),
        ("prose", "check_prose.py", ["--root", root, "--base", base, "--body-file", args.body_file,
                                     "--pr-author", args.author]),
        ("validator integrity", "check_validator_integrity.py", ["--root", root]),
        ("result bindings", "check_result_bindings.py", ["--root", root]),
    ]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", required=True)
    ap.add_argument("--base", default="origin/main")
    ap.add_argument("--author", required=True)
    ap.add_argument("--body-file", required=True)
    args = ap.parse_args(argv)
    results = []
    for name, script, extra in plan(args):
        path = HERE / script
        if not path.is_file():
            results.append((name, f"FAILED (verify/{script} is missing from the trusted checkout)"))
            continue
        print(f"::group::{name}", flush=True)
        code = subprocess.run([sys.executable, str(path), *extra]).returncode
        print("::endgroup::", flush=True)
        results.append((name, "ok" if code == 0 else f"FAILED (exit {code})"))
    width = max(len(n) for n, _ in results)
    print("\nRepository checks:")
    for name, outcome in results:
        print(f"  {name:<{width}}  {outcome}")
    return 1 if any(o.startswith("FAILED") for _, o in results) else 0


if __name__ == "__main__":
    sys.exit(main())
