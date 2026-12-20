"""Board data: the official results, the reigning records and the attempt ledger, read from board/.

Every figure shown as measured comes from an official result envelope, which
the trusted evaluator wrote; a submission's own submission.json supplies only
who submitted it and the declared method and provenance, which the pages
label as such. Entries are listed in the order their results reached main.
"""

import json
import pathlib
import subprocess

ROOT = pathlib.Path(__file__).resolve().parent.parent
REGIMES = ("general", "instance_specific")
TRACKS = {
    "qldpc-memory": "Curated qLDPC codes under circuit-level noise. The flagship ranked track.",
    "surface-memory": "The rotated surface code, a ranked reference: correlated matching is close to optimal "
                      "here, so significant records are expected to be rare.",
}


CODE_TEXT = {
    "72-12-6": "Bivariate bicycle code, unflagged syndrome circuit.",
    "56-6-7": "Two-block group-algebra (coset) code, unflagged syndrome circuit.",
    "48-4-7": "Generalized bicycle code, one-flag syndrome circuit.",
    "49-1-7": "Rotated surface code, decomposed model so matching decoders apply.",
}


def _results_order(root):
    """Result ids in the order their files first appeared on main's first-parent history."""
    if not (root / ".git").exists():
        return []
    out = subprocess.run(
        ["git", "-C", str(root), "log", "--first-parent", "--diff-merges=first-parent", "--no-renames", "--reverse",
         "--diff-filter=A", "--name-only", "--format=", "--", "board/results/*.json"],
        check=True, capture_output=True, text=True).stdout
    order = []
    for line in out.splitlines():
        name = pathlib.Path(line.strip()).stem
        if line.startswith("board/results/") and name not in order:
            order.append(name)
    return order


def _json(path, default):
    """Parse a JSON file; a missing file gives ``default``, a malformed or unreadable one ``{}``."""
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text())
    except (ValueError, RecursionError, OSError):
        return {}


def _handles(authors):
    return {str(a).strip().lower() for a in authors or []}


def attempts_used(attempts, sid, authors, task):
    """Official attempts on ``task`` by any of ``authors``, up to and including ``sid``'s own ledger row.

    RULES.md: each author has at most three attempts per task and task
    version, shared across both regimes. Handles compare case-insensitively.
    """
    mine, n = _handles(authors), 0
    for a in attempts:
        if task in (a.get("claims") or []) and mine & _handles(a.get("authors")):
            n += 1
        if a.get("submission_id") == sid:
            break
    return n


def load_board(root=ROOT):
    root = pathlib.Path(root)
    suite = json.loads((root / "suite" / "suite.json").read_text())
    manifest = _json(root / "suite" / "tasks" / "MANIFEST.json", {}).get("tasks", {})
    leaders = json.loads((root / "board" / "leaders.json").read_text())["leaders"]
    attempts = _json(root / "board" / "attempts.json", {}).get("attempts", [])
    tasks = {}
    for t in suite["tasks"]:
        name = t["id"].rsplit("-", 2)[0]
        if t["role"] not in ("scored", "reference"):
            continue
        entry = tasks.setdefault(name, {"name": name, "track": t["track"], "code": t["code"], "p": t["p"],
                                        "role": t["role"], "bases": {}})
        entry["bases"][t["basis"]] = {"id": t["id"], **manifest.get(t["id"], {})}
    entries = {}
    for p in sorted((root / "board" / "results").glob("*.json")) if (root / "board" / "results").exists() else []:
        r = json.loads(p.read_text())
        sub = _json(root / "submissions" / r["submission_id"] / "submission.json", {})
        r["declared"] = sub if isinstance(sub, dict) else {}
        r["attempts"] = {t: attempts_used(attempts, r["submission_id"], r.get("authors"), t)
                         for t in (r["envelope"].get("tasks") or {})}
        entries[r["submission_id"]] = r
    order = [s for s in _results_order(root) if s in entries]
    order += [s for s in sorted(entries) if s not in order]
    return {"suite": suite, "tasks": tasks, "entries": entries, "order": order, "leaders": leaders,
            "attempts": attempts, "status": "frozen" if suite.get("frozen") else "draft"}


def task_result(entry, task):
    """The entry's official result on one task, or None."""
    return (entry["envelope"].get("tasks") or {}).get(task)


def is_valid(entry, task):
    return bool((entry["envelope"].get("valid_tasks") or {}).get(task))


def is_record(entry, task):
    return bool(((entry["envelope"].get("verdicts") or {}).get(task) or {}).get("significant_record"))


def replaces_instance_specific(entry, task):
    """A general significant record that also replaced the instance_specific leader (RULES.md)."""
    v = (entry["envelope"].get("verdicts") or {}).get(task) or {}
    return bool(entry["training_regime"] == "general" and v.get("significant_record")
                and v.get("replaces_instance_specific"))


def in_regime(entry, task, regime):
    """An entry is listed under its own regime, and a general record that replaced the
    instance_specific leader is listed under instance_specific too."""
    return entry["training_regime"] == regime or (regime == "instance_specific"
                                                  and replaces_instance_specific(entry, task))


def valid_rows(board, task, regime):
    """(entry, result) for valid entries on a task and regime, by pooled LFR."""
    rows = [(e, task_result(e, task)) for s, e in ((s, board["entries"][s]) for s in board["order"])
            if in_regime(e, task, regime) and is_valid(e, task)]
    return sorted(rows, key=lambda er: er[1]["claimant"]["pooled"]["lfr"])


def leader(board, task, regime):
    """(leader entry dict from leaders.json, is_initial)."""
    own = board["leaders"].get(f"{task}|{regime}")
    return (own, False) if own else (board["leaders"].get(f"{task}|initial"), True)
