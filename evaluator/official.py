"""Bookkeeping for an official run: what to run before it starts, and what to record after.

    python evaluator/official.py prepare --candidate DIR --id ID --commit SHA --out PLAN.json
    python evaluator/official.py dnf     --results DIR --stage A|B           # prints a job matrix
    python evaluator/official.py publish --envelope ENV.json --plan PLAN.json --run-url URL

- prepare reads the candidate's submission.json (already extracted with git
  archive onto the trusted checkout), checks the attempt cap against
  board/attempts.json, and writes the plan: decoder, training regime, the
  tasks to run (every task the entry names) and the tasks it claims, plus the
  pull-request commit it was extracted from and the tree digest of
  submissions/<id>/ (verify/check_result_bindings.py). A claim is fixed here,
  before any shot is drawn.
- dnf lists the tasks whose claimant was DNF at a stage, as a job matrix for
  the rerun on the same inputs on a fresh runner.
- publish writes board/results/<id>.json, bound to the evaluated commit and
  tree digest, appends the attempt to the public ledger, and moves the
  reigning record of each task the entry won. Only an official result moves a
  reigning record: a draft one (any run before the freeze) is recorded and
  shown, but the leaders stay as they are.
"""

import argparse
import json
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "verify"))
from check_result_bindings import tree_sha256  # noqa: E402  one digest for the run and the check on main
BOARD = ROOT / "board"
SUITE = ROOT / "suite" / "suite.json"
MAX_ATTEMPTS = 3


def load_suite():
    return json.loads(SUITE.read_text())


def suite_version():
    return load_suite()["version"]


def task_version(task, suite=None):
    """A task's own `version` in suite.json when set, otherwise the suite's (evaluate.py task_version)."""
    suite = suite or load_suite()
    own = {t["version"] for t in suite["tasks"] if t["id"].rsplit("-", 2)[0] == task and t.get("version")}
    if len(own) > 1:
        raise SystemExit(f"{task}: its two bases carry different versions in suite.json")
    return own.pop() if own else suite["version"]


def row_version(row, task):
    """The version of `task` that a ledger row's attempt counted against. Rows written before per-task
    versions carry only the suite version; rows with no version at all count against none."""
    return (row.get("task_versions") or {}).get(task) or row.get("task_version")


def ranked_tasks():
    suite = load_suite()
    out = []
    for t in suite["tasks"]:
        name = t["id"].rsplit("-", 2)[0]
        if t["role"] in ("scored", "reference") and name not in out:
            out.append(name)
    return out


def load(path, default):
    p = pathlib.Path(path)
    return json.loads(p.read_text()) if p.exists() else default


def cmd_prepare(args):
    if not re.fullmatch(r"[0-9a-f]{40}", args.commit):
        raise SystemExit("--commit must be a full 40-hex commit SHA")
    d = pathlib.Path(args.candidate) / "submissions" / args.id
    sub = json.loads((d / "submission.json").read_text())
    tasks = [t.split("@", 1)[0] for t in sub["task_ids"]]
    if not tasks:
        raise SystemExit("task_ids is empty: an entry names at least one task")
    if len(set(tasks)) != len(tasks):
        raise SystemExit("task_ids names a task twice")
    unknown = sorted(set(tasks) - set(ranked_tasks()))
    if unknown:
        raise SystemExit(f"unknown tasks: {unknown}")
    claims = sub.get("claims", [])
    if not set(claims) <= set(tasks):
        raise SystemExit("every claimed task must be one of the entry's tasks")
    version = suite_version()
    suite = load_suite()
    versions = {t: task_version(t, suite) for t in tasks}
    ledger = load(BOARD / "attempts.json", {"attempts": []})["attempts"]
    authors = [a.strip().lower() for a in sub["authors"]]
    for task in claims:
        for a in authors:
            used = sum(
                1 for e in ledger
                if row_version(e, task) == versions[task]
                and task in e.get("claims", [])
                and a in [x.strip().lower() for x in e.get("authors", [])]
            )
            if used >= MAX_ATTEMPTS:
                raise SystemExit(
                    f"{a} has used all {MAX_ATTEMPTS} significant-record attempts on {task} ({versions[task]})"
                )
    plan = {"submission_id": args.id, "task_version": version, "task_versions": versions, "decoder": sub["decoder"],
            "training_regime": sub["training_regime"], "authors": sub["authors"],
            "baseline": bool(sub.get("baseline")), "tasks": tasks, "claims": claims,
            "tracks": sorted({t.split(".", 1)[0] for t in tasks}),
            "submission_commit": args.commit, "submission_tree_sha256": tree_sha256(d)}
    pathlib.Path(args.out).write_text(json.dumps(plan, indent=1) + "\n")
    print(json.dumps({"include": [{"task": t} for t in tasks]}))


def cmd_dnf(args):
    out = []
    for p in sorted(pathlib.Path(args.results).glob(f"*.{args.stage}/result.json")):
        r = json.loads(p.read_text())
        if r["decoders"]["claimant"]["dnf"]:
            out.append({"task": r["task"]})
    print(json.dumps({"include": out}))


def cmd_leader_is(args):
    """Tasks of a general claim whose instance_specific leader is a different entry, and so needs its
    own decode on the stage's shots. Seed B: only tasks that passed seed A against that leader too."""
    out = []
    keep = None
    if args.stage == "B":
        sa = pathlib.Path(args.results) / "stage-a.json"
        keep = set(json.loads(sa.read_text()).get("seed_b_leader_is_tasks", [])) if sa.exists() else set()
    for p in sorted(pathlib.Path(args.results).glob(f"*.{args.stage}/result.json")):
        r = json.loads(p.read_text())
        if r.get("regime") != "general" or r.get("leader_is") in (None, r.get("leader")):
            continue
        if keep is not None and r["task"] not in keep:
            continue
        out.append({"task": r["task"]})
    print(json.dumps({"include": out}))


def cmd_publish(args):
    env = json.loads(pathlib.Path(args.envelope).read_text())
    plan = json.loads(pathlib.Path(args.plan).read_text())
    sid = plan["submission_id"]
    version = plan.get("task_version") or env.get("task_version") or suite_version()
    results = BOARD / "results"
    results.mkdir(parents=True, exist_ok=True)
    rec = {"submission_id": sid, "task_version": version, "decoder": plan["decoder"],
           "training_regime": plan["training_regime"], "authors": plan["authors"],
           "baseline": plan["baseline"], "run_url": args.run_url,
           "submission_commit": plan["submission_commit"], "submission_tree_sha256": plan["submission_tree_sha256"],
           "valid": env.get("valid", True), "envelope": env}
    (results / f"{sid}.json").write_text(json.dumps(rec, indent=1) + "\n")
    won = [t for t, v in env.get("verdicts", {}).items() if v.get("significant_record") and t in plan["claims"]]
    label = env.get("label", "draft")
    if plan["claims"]:
        ledger = load(BOARD / "attempts.json", {"attempts": []})
        versions = plan.get("task_versions") or {t: task_version(t) for t in plan["claims"]}
        ledger["attempts"].append({"submission_id": sid, "task_version": version,
                                   "task_versions": {t: versions[t] for t in plan["claims"]}, "label": label,
                                   "authors": plan["authors"], "claims": plan["claims"], "training_regime": plan["training_regime"],
                                   "significant_records": won, "run_url": args.run_url})
        (BOARD / "attempts.json").write_text(json.dumps(ledger, indent=1) + "\n")
    moved = won if label == "official" else []
    if moved:
        leaders = json.loads((BOARD / "leaders.json").read_text())
        for t in moved:
            new = {"id": sid, "submission": f"submissions/{sid}", "decoder": plan["decoder"]}
            leaders["leaders"][f"{t}|{plan['training_regime']}"] = new
            # A general record that also beat the instance_specific leader replaces it too.
            if plan["training_regime"] == "general" and env["verdicts"][t].get("replaces_instance_specific"):
                leaders["leaders"][f"{t}|instance_specific"] = dict(new)
        (BOARD / "leaders.json").write_text(json.dumps(leaders, indent=1) + "\n")
    print(json.dumps({"submission_id": sid, "label": label, "significant_records": won, "leaders_moved": moved}))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("prepare")
    p.add_argument("--candidate", required=True)
    p.add_argument("--id", required=True)
    p.add_argument("--commit", required=True, help="the pull-request commit the candidate was extracted from")
    p.add_argument("--out", required=True)
    p = sub.add_parser("dnf")
    p.add_argument("--results", required=True)
    p.add_argument("--stage", required=True, choices=["A", "B"])
    p = sub.add_parser("leader-is")
    p.add_argument("--results", required=True)
    p.add_argument("--stage", required=True, choices=["A", "B"])
    p = sub.add_parser("publish")
    p.add_argument("--envelope", required=True)
    p.add_argument("--plan", required=True)
    p.add_argument("--run-url", required=True)
    args = ap.parse_args(argv)
    {"prepare": cmd_prepare, "dnf": cmd_dnf, "leader-is": cmd_leader_is, "publish": cmd_publish}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
