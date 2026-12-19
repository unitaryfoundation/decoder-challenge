"""The board builds from an empty board and from one result, and labels itself draft until the freeze."""

import json
import pathlib
import shutil
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "site"))
import build  # noqa: E402


def tree(tmp):
    (tmp / "suite").mkdir()
    shutil.copy(ROOT / "suite" / "suite.json", tmp / "suite" / "suite.json")
    (tmp / "board" / "results").mkdir(parents=True)
    shutil.copy(ROOT / "board" / "leaders.json", tmp / "board" / "leaders.json")
    return tmp


def test_empty_board(tmp_path):
    root = tree(tmp_path)
    build.build(tmp_path / "out", root=root)
    index = (tmp_path / "out" / "index.html").read_text()
    assert "Draft." in index and "taskcard" in index and "Unitary Foundation" in index
    task = (tmp_path / "out" / "tasks" / "qldpc-memory.72-12-6.html").read_text()
    assert "No valid entries yet." in task and "best pinned baseline" in task
    for page in ("rules.html", "references.html", "attempts.html", "significant-records.html", "leaderboard.json"):
        assert (tmp_path / "out" / page).exists()


def test_one_valid_entry(tmp_path):
    root = tree(tmp_path)
    task = "surface-memory.49-1-7"
    pooled = {"failures": 12, "shots": 2000, "lfr": 0.006, "wilson95": [0.003, 0.01], "cp_upper95": None}
    env = {"valid_tasks": {task: True}, "verdicts": {task: {"significant_record": True, "reduction_pooled": 0.08}},
           "tasks": {task: {"claimant": {"pooled": pooled, "wall_seconds": 30.0, "peak_memory_bytes": 2**27,
                                         "bases": {f"{task}-x-p0.002": {"failures": 5, "shots": 1000},
                                                   f"{task}-z-p0.002": {"failures": 7, "shots": 1000}}},
                            "derived": {"per_round_failure_rate": 8.6e-4, "memory_quop_proxy": 1163.0}}}}
    (root / "board" / "results" / "e1.json").write_text(json.dumps({
        "submission_id": "e1", "decoder": "m:d", "training_regime": "general", "authors": ["@a"],
        "baseline": False, "run_url": "https://example.org/r", "envelope": env}))
    (root / "board" / "attempts.json").write_text(json.dumps({"attempts": [
        {"submission_id": "e1", "authors": ["@a"], "claims": [task], "training_regime": "general",
         "significant_records": [task], "run_url": "https://example.org/r"}]}))
    build.build(tmp_path / "out", root=root)
    task = (tmp_path / "out" / "tasks" / f"{task}.html").read_text()
    assert "6.00e-03" in task and "X 5.00e-03" in task and "1 attempt<" in task
    assert (tmp_path / "out" / "entries" / "e1.html").exists()
    assert "e1" in (tmp_path / "out" / "significant-records.html").read_text()
