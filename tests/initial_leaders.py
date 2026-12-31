"""board/leaders.json with its initial records only.

A test that reads the live file depends on who holds a record today, and fails when an official run moves one."""

import json
import pathlib

ROOT = pathlib.Path(__file__).resolve().parent.parent


def text():
    doc = json.loads((ROOT / "board" / "leaders.json").read_text())
    doc["leaders"] = {k: v for k, v in doc["leaders"].items() if k.endswith("|initial")}
    return json.dumps(doc)


def leader_for(task, regime):
    """evaluate.leader_for on these records."""
    lead = json.loads(text())["leaders"][f"{task}|initial"]
    return {"submission": str(ROOT / lead["submission"]), "decoder": lead["decoder"], "id": lead["id"]}
