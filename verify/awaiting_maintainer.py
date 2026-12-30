"""Keep one issue that lists the submissions waiting for a maintainer, with the next step for each.

    python3 verify/awaiting_maintainer.py --repo OWNER/NAME [--root .] [--dry-run]

Run by .github/workflows/awaiting.yml. Nothing else tells a maintainer that an
entry needs them: submissions/ has no code owner, a first-time contributor's
workflows wait for an approval, and an official run is started by hand. The
states, for an entry with no result on main:

- approve  an open pull request whose preflight has not run: its workflows
           may be waiting for a maintainer's approval;
- run      preflight passed, or the entry is already merged, and it has no
           official run: a maintainer starts one;
- result   its results pull request is open, opened with the workflow token: a
           maintainer closes and reopens it, then merges it;
- merge    its results pull request is open, opened by the results App, so its
           checks start by themselves: a maintainer merges it;
- running  an official run is queued or in progress;
- shared   a baseline with no result, while a shared run of baselines is queued or in
           progress whose title GitHub cut short: it may be in that run;
- author   preflight failed or is still running: nothing for a maintainer.

The issue is opened when an entry reaches one of the first four states,
edited in place, and closed when none is left. An edit notifies nobody, so an
entry that newly reaches one of them also gets a comment that mentions the
maintainers (the `*` line of .github/CODEOWNERS).

A pull request is untrusted data. Only its number, its head commit and the
submission id in its file paths are used, each matched against a strict
pattern; no title, body or branch name reaches the issue. Of a results pull
request, whether github-actions[bot] opened it is read too. Only an issue opened
by github-actions[bot] is read back. Standard library and the gh CLI only.
"""

import argparse
import json
import pathlib
import re
import subprocess
import sys

TITLE = "Submissions waiting for a maintainer"
BOT = "github-actions[bot]"
ID = r"[a-z0-9][a-z0-9-]{0,127}"
MARKER = re.compile(r"<!-- awaiting: ([a-z0-9:,-]*) -->")
_FILE = re.compile(rf"submissions/({ID})/submission\.json")
_RESULTS = re.compile(rf"results/({ID})-[0-9]+")
_RUN = re.compile(rf"official ({ID})")
_SHARED = re.compile(rf"(?<=:)({ID})(?= |$)")  # an entry of "official baselines <pull request>:<commit>:<id> ..."
_SHA = re.compile(r"[0-9a-f]{40}")
ACTION = ("approve", "run", "result", "merge")


def gh(*args, data=None):
    """One gh call's output; a dict in `data` is sent as the JSON request body."""
    extra = ["--input", "-"] if data is not None else []
    return subprocess.run(["gh", *args, *extra], check=True, capture_output=True, text=True,
                          input=None if data is None else json.dumps(data)).stdout


def rows(path, jq):
    """The JSON lines a paginated GET yields through `jq`."""
    return [json.loads(line) for line in gh("api", "--paginate", path, "--jq", jq).splitlines() if line.strip()]


def merged_ids(root):
    """The entries on main with no result there."""
    root = pathlib.Path(root)
    return sorted(d.name for d in (root / "submissions").iterdir()
                  if d.is_dir() and re.fullmatch(ID, d.name) and not (root / "board" / "results" / f"{d.name}.json").exists())


def is_baseline(root, sid):
    """Whether the merged entry is a pinned baseline, the only kind a shared run takes."""
    try:
        return json.loads((pathlib.Path(root) / "submissions" / sid / "submission.json").read_text()).get("baseline") is True
    except (OSError, ValueError, AttributeError):
        return False


def source_pull(repo, sid):
    """(number, head commit) of the pull request that merged submissions/<sid>/, or None."""
    commits = rows(f"repos/{repo}/commits?path=submissions/{sid}&per_page=1", ".[:1][] | {sha}")
    for c in commits[:1]:
        for pr in rows(f"repos/{repo}/commits/{c['sha']}/pulls", ".[] | {number, head: .head.sha, merged: .merged_at}"):
            if pr["merged"] and _SHA.fullmatch(pr["head"] or ""):
                return pr["number"], pr["head"]
    return None


def entries(repo, root):
    """[(id, state, pull request number or None, head commit or None)], sorted by id.

    A results pull request is ``result`` when the workflow token opened it, since GitHub starts no checks for
    it, and ``merge`` when an App did."""
    done = {p.stem for p in (pathlib.Path(root) / "board" / "results").glob("*.json")}
    results, found = {}, {}
    pulls = rows(f"repos/{repo}/pulls?state=open&per_page=100",
                 ".[] | {number, draft, head: .head.sha, branch: .head.ref, from: .head.repo.full_name, by: .user.login}")
    active, cut = set(), False
    for status in ("queued", "in_progress", "pending", "waiting"):
        for run in rows(f"repos/{repo}/actions/workflows/official.yml/runs?status={status}&per_page=100",
                        ".workflow_runs[] | {title: .display_title}"):
            m = _RUN.fullmatch(run["title"] or "")
            if m:
                active.add(m.group(1))
        for run in rows(f"repos/{repo}/actions/workflows/official-baselines.yml/runs?status={status}&per_page=100",
                        ".workflow_runs[] | {title: .display_title}"):
            title = run["title"] or ""
            if title.endswith(("...", "\u2026")):  # GitHub cuts a long title: the last entry may be half a name
                title, cut = title.rpartition(" ")[0], True
            active.update(_SHARED.findall(title))
    for pr in pulls:
        # Only the official run pushes results/ branches here; a fork's branch of that name says nothing.
        m = _RESULTS.fullmatch(pr["branch"] or "")
        if m and pr["from"] == repo:
            results[m.group(1)] = ("result" if pr["by"] == BOT else "merge", pr["number"], None)
            continue
        if pr["draft"] or not _SHA.fullmatch(pr["head"] or ""):
            continue
        added = rows(f"repos/{repo}/pulls/{pr['number']}/files?per_page=100",
                     '.[] | select(.status == "added") | {name: .filename}')
        ids = {m.group(1) for f in added if (m := _FILE.fullmatch(f["name"]))}
        for sid in ids - done:
            checks = rows(f"repos/{repo}/commits/{pr['head']}/check-runs?check_name=preflight&filter=latest",
                          ".check_runs[] | {conclusion}")
            passed = any(c["conclusion"] == "success" for c in checks)
            found[sid] = ("run" if passed else "author" if checks else "approve", pr["number"], pr["head"])
    for sid in merged_ids(root):
        found[sid] = ("run", *(source_pull(repo, sid) or (None, None)))
    if cut:
        for sid in merged_ids(root):
            if is_baseline(root, sid):
                found[sid] = ("shared", *found[sid][1:])
    for sid in active & set(found):
        found[sid] = ("running", *found[sid][1:])
    found.update(results)
    return [(sid, *found[sid]) for sid in sorted(found)]


def step(repo, sid, state, number, head):
    """What the maintainer does next, in Markdown."""
    if state == "approve":
        return (f"Preflight has not run on #{number}. Read its diff, which must touch only `submissions/{sid}/`, "
                "then approve its workflow runs if they are waiting.")
    if state == "result":
        return f"Its results pull request is #{number}. Close and reopen it, then merge it once its checks are green."
    if state == "merge":
        return (f"Its results pull request is #{number}. Merge it once its checks are green, and after the "
                "submission's own pull request if its description says so.")
    if state == "running":
        return "An official run is queued or in progress. Nothing to do yet."
    if state == "shared":
        return ("A shared run of baselines is queued or in progress, and this one may be in it: GitHub cuts the run's "
                "title short. Look at its `plan` job before starting anything.")
    if state == "author":
        return f"Preflight failed or is still running on #{number}. Nothing for a maintainer yet."
    if number is None:
        return "Merged with no official run, and its pull request was not found. Start the run by hand."
    return (f"No official run yet (#{number}). Start it:\n\n  ```sh\n  gh workflow run official.yml --repo {repo} --ref main \\\n"
            f"    -f pr_number={number} -f commit_sha={head} -f submission_id={sid}\n  ```\n\n"
            "  If the entry claims no task and is not a baseline, add `-f unclaimed=true`: the run then does not "
            "wait for the claiming runs.")


def keys(found):
    return [f"{sid}:{state}" for sid, state, _, _ in found if state in ACTION]


def report(repo, found):
    """The issue's body. The marker on its last line is what the next run compares with."""
    lines = ["Submissions with no result on the board yet, and the next step for each. This issue is rewritten "
             "by `.github/workflows/awaiting.yml` and closes itself when no entry needs a maintainer. "
             "CONTRIBUTING.md, \"Handling a submission\", describes every step.", ""]
    for sid, state, number, head in found:
        lines.append(f"- **`{sid}`**: {step(repo, sid, state, number, head)}")
    return "\n".join([*lines, "", f"<!-- awaiting: {','.join(keys(found))} -->"]) + "\n"


def maintainers(root):
    """The @handles of CODEOWNERS' `*` line."""
    for line in (pathlib.Path(root) / ".github" / "CODEOWNERS").read_text().splitlines():
        if line.split()[:1] == ["*"]:
            return [h for h in line.split()[1:] if re.fullmatch(r"@[A-Za-z0-9-]+", h)]
    return []


def ping(root, new):
    names = ", ".join(f"`{k.split(':')[0]}`" for k in new)
    return f"{' '.join(maintainers(root))} waiting for a maintainer: {names}. The steps are in this issue's description.\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--repo", required=True)
    ap.add_argument("--root", default=".")
    ap.add_argument("--dry-run", action="store_true", help="print the report and change nothing")
    args = ap.parse_args(argv)
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", args.repo):
        ap.error("--repo takes OWNER/NAME")
    found = entries(args.repo, args.root)
    body, now = report(args.repo, found), keys(found)
    print(body)
    if args.dry_run:
        return 0
    mine = [i for i in rows(f"repos/{args.repo}/issues?state=open&creator=github-actions%5Bbot%5D&per_page=100",
                            ".[] | {number, title, body, by: .user.login, pull: (.pull_request != null)}")
            if i["title"] == TITLE and i["by"] == BOT and not i["pull"]]
    if not mine:
        if now:
            gh("api", "-X", "POST", f"repos/{args.repo}/issues",
               data={"title": TITLE, "body": ping(args.root, now) + "\n" + body})
        return 0
    issue, m = mine[0], MARKER.search(mine[0]["body"] or "")
    path = f"repos/{args.repo}/issues/{issue['number']}"
    before = set(m.group(1).split(",")) if m else set()
    gh("api", "-X", "PATCH", path, data={"body": body, "state": "open" if now else "closed"})
    new = [k for k in now if k not in before]
    if new:
        gh("api", "-X", "POST", f"{path}/comments", data={"body": ping(args.root, new)})
    return 0


if __name__ == "__main__":
    sys.exit(main())
