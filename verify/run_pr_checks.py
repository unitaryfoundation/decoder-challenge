# Provenance: copied from unitaryfoundation/synthesis-challenge
#   path: verify/run_pr_checks.py
#   commit: 07896f457333dfe81903334aed01090c5ecc182a
#   adapted: the duplicate check compares decoders; --repo and --pr-number default to the Actions environment
"""Run every repository check on a pull request, from the trusted checkout.

CI checks out the pull request as submitted/ and the base branch as trusted/,
then runs this file from trusted/. Every check is the base branch's copy, run
against the submitted tree with --root, so a pull request cannot change a
check before it judges it. The list of checks is fixed here: a planned check
missing from the trusted checkout fails the run rather than being skipped, so
removing a check from main cannot quietly turn it off. Every check runs, so
one failure does not hide another.

    python3 verify/run_pr_checks.py --root ../submitted --base origin/main \\
        --author LOGIN --body-file PATH [--repo OWNER/NAME --pr-number N]

In Actions, --repo defaults to $GITHUB_REPOSITORY and --pr-number to the
pull request of the triggering event, read from $GITHUB_EVENT_PATH (a file
GitHub writes, not the pull request).

Exit 0 if every check that ran passed, 1 otherwise. Standard library only.
"""

import argparse
import json
import os
import pathlib
import re
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent


# A GitHub login: 1-39 letters, digits or single hyphens, not starting or ending with a hyphen.
LOGIN = re.compile(r"@([A-Za-z0-9](?:[A-Za-z0-9]|-(?=[A-Za-z0-9])){0,38})")


def maintainers(codeowners_path):
    """The owners of the catch-all `*` line of CODEOWNERS: the only accounts that may add baselines.

    Only that line counts (the last one, if there are several, as later lines take precedence in
    CODEOWNERS), so an owner of one path, such as `/docs/ @someone`, is not a maintainer. A team
    (`@org/team`) or an email address cannot be resolved to logins without the API, so it makes
    nobody a maintainer: name each maintainer on the `*` line. A token that is not a valid login
    (`@a-`) is skipped too, rather than handed to the authorship check, which would refuse it.
    """
    owners = None
    for line in pathlib.Path(codeowners_path).read_text().splitlines():
        tokens = line.split("#", 1)[0].split()
        if tokens and tokens[0] == "*":
            owners = tokens[1:]
    logins = []
    for tok in owners or []:
        m = LOGIN.fullmatch(tok)
        if not m:
            print(f"note: CODEOWNERS owner {tok!r} is not a person's GitHub login; it adds no maintainer",
                  file=sys.stderr)
        elif m.group(1).lower() not in logins:
            logins.append(m.group(1).lower())
    return logins


def event_pr_number(path):
    """The pull request number of the triggering event: a pull request event's, or a dispatch's input; 0 if none."""
    try:
        event = json.loads(pathlib.Path(path).read_text())
    except (OSError, ValueError, TypeError):
        return 0
    if not isinstance(event, dict):
        return 0
    number = (event.get("pull_request") or {}).get("number")
    if number is None:
        number = (event.get("inputs") or {}).get("pr_number")
    number = str(number) if isinstance(number, (int, str)) else ""
    return int(number) if number.isdigit() else 0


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
        ("duplicates", "check_pr_duplicates.py", ["--root", root, "--base", base,
                                                  "--repo", getattr(args, "repo", "") or "",
                                                  "--pr-number", str(getattr(args, "pr_number", 0) or 0)]),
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
    ap.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", ""),
                    help="OWNER/NAME, for the comparison with open pull requests")
    ap.add_argument("--pr-number", type=int, default=None, help="this pull request's number")
    args = ap.parse_args(argv)
    if args.pr_number is None:
        args.pr_number = event_pr_number(os.environ.get("GITHUB_EVENT_PATH", ""))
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
