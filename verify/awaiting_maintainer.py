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
- preflight preflight is queued or in progress on an open pull request: nothing
            for a maintainer yet; previously seen ping keys are kept so a re-run
            does not re-ping;
- author   preflight failed: nothing for a maintainer.

The issue is opened once when an entry reaches one of the first four states,
edited in place, and kept open with an empty-queue message when none is left so
a single stable issue number is reused. An edit notifies nobody, so an entry
that newly reaches one of them also gets a comment that mentions the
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
STAGE_LABELS = {
    "approve": "awaiting preflight approval",
    "preflight": "preflight running",
    "author": "preflight failed",
    "run": "awaiting official run",
    "running": "official run in progress",
    "shared": "official run in progress (shared baseline run)",
    "result": "awaiting results PR reopen and merge",
    "merge": "awaiting results PR merge",
}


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


def classify_preflight(checks):
    """Return 'run', 'preflight', 'author', or 'approve' from latest preflight check runs.

    A missing status field is treated as 'completed' for compatibility with minimal stubs.
    """
    if not checks:
        return "approve"
    if any(c.get("conclusion") == "success" for c in checks):
        return "run"
    if any(c.get("status", "completed") != "completed" for c in checks):
        return "preflight"
    return "author"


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
                          ".check_runs[] | {status, conclusion}")
            found[sid] = (classify_preflight(checks), pr["number"], pr["head"])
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


def pending_payload(repo, root, found):
    """Build a JSON-serializable dict for board/pending.json from tracked entries.

    Metadata (authors, training_regime, claims, task_ids) is read only from merged
    submissions/<id>/submission.json on main, never from untrusted PR files."""
    root = pathlib.Path(root)
    merged = set(merged_ids(root))
    items = []
    for sid, state, number, head in found:
        sub = {}
        if sid in merged:
            try:
                loaded = json.loads((root / "submissions" / sid / "submission.json").read_text())
                if isinstance(loaded, dict):
                    sub = loaded
            except (OSError, ValueError):
                sub = {}
        items.append({
            "submission_id": sid,
            "state": state,
            "stage": STAGE_LABELS.get(state, state),
            "merged": sid in merged,
            "pr_number": number,
            "pr_url": f"https://github.com/{repo}/pull/{number}" if number is not None else None,
            "head_sha": head,
            "authors": [str(a) for a in sub.get("authors", [])] if isinstance(sub.get("authors"), list) else [],
            "training_regime": sub.get("training_regime"),
            "claims": sub.get("claims") if isinstance(sub.get("claims"), list) else [],
            "task_ids": sub.get("task_ids") if isinstance(sub.get("task_ids"), list) else [],
            "baseline": sub.get("baseline") is True,
        })
    return {"entries": items}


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
    if state == "preflight":
        return f"Preflight is queued or running on #{number}. Nothing for a maintainer yet."
    if state == "author":
        return f"Preflight failed on #{number}. Nothing for a maintainer yet."
    if number is None:
        return "Merged with no official run, and its pull request was not found. Start the run by hand."
    return (f"No official run yet (#{number}). Start it:\n\n  ```sh\n  gh workflow run official.yml --repo {repo} --ref main \\\n"
            f"    -f pr_number={number} -f commit_sha={head} -f submission_id={sid}\n  ```\n\n"
            "  If the entry claims no task and is not a baseline, add `-f unclaimed=true`: the run then does not "
            "wait for the claiming runs.")


def keys(found):
    return [f"{sid}:{state}" for sid, state, _, _ in found if state in ACTION]


def marker_keys(found, before=()):
    """Compute marker keys to write back, preserving prior keys for entries whose preflight is re-running."""
    out = set(keys(found))
    running_preflight = {sid for sid, state, _, _ in found if state == "preflight"}
    for k in before:
        if ":" in k and k.split(":", 1)[0] in running_preflight:
            out.add(k)
    return sorted(out)


def report(repo, found, seen=None):
    """The issue's body. The marker on its last line is what the next run compares with."""
    lines = ["Submissions with no result on the board yet, and the next step for each. This issue is rewritten "
             "in place by `.github/workflows/awaiting.yml` so one stable issue tracks the queue. "
             "CONTRIBUTING.md, \"Handling a submission\", describes every step.", ""]
    if found:
        for sid, state, number, head in found:
            lines.append(f"- **`{sid}`**: {step(repo, sid, state, number, head)}")
    else:
        lines.append("Nothing is waiting for a maintainer right now.")
    mk = keys(found) if seen is None else list(seen)
    return "\n".join([*lines, "", f"<!-- awaiting: {','.join(mk)} -->"]) + "\n"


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
    ap.add_argument("--pending-out", help="write pending entries JSON to this path")
    args = ap.parse_args(argv)
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", args.repo):
        ap.error("--repo takes OWNER/NAME")
    found = entries(args.repo, args.root)
    if args.pending_out:
        out_path = pathlib.Path(args.pending_out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(pending_payload(args.repo, args.root, found), indent=1, sort_keys=True) + "\n")
    now = keys(found)
    if args.dry_run:
        print(report(args.repo, found))
        return 0
    mine = [i for i in rows(f"repos/{args.repo}/issues?state=open&creator=github-actions%5Bbot%5D&per_page=100",
                            ".[] | {number, title, body, by: .user.login, pull: (.pull_request != null)}")
            if i["title"] == TITLE and i["by"] == BOT and not i["pull"]]
    if not mine:
        body = report(args.repo, found)
        print(body)
        if now:
            gh("api", "-X", "POST", f"repos/{args.repo}/issues",
               data={"title": TITLE, "body": ping(args.root, now) + "\n" + body})
        return 0
    issue, m = mine[0], MARKER.search(mine[0]["body"] or "")
    path = f"repos/{args.repo}/issues/{issue['number']}"
    before = {k for k in (m.group(1).split(",") if m else ()) if k}
    kept = marker_keys(found, before)
    body = report(args.repo, found, seen=kept)
    print(body)
    # Reuse the single stable issue even when the queue is empty.
    gh("api", "-X", "PATCH", path, data={"body": body, "state": "open"})
    new = [k for k in now if k not in before]
    if new:
        gh("api", "-X", "POST", f"{path}/comments", data={"body": ping(args.root, new)})
    return 0


if __name__ == "__main__":
    sys.exit(main())
