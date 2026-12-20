"""The adjudication rule on synthetic results, and the output contract on bad arrays."""

import json
import pathlib
import sys

import numpy as np
import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "evaluator"))
sys.path.insert(0, str(ROOT / "runner"))
import contract  # noqa: E402
import evaluate  # noqa: E402

TASK = "qldpc-memory.72-12-6"


def result(task, stage, claimant_f, leader_f, wins, losses, shots=10_000, dnf=False):
    return {"label": "draft", "task": task, "stage": stage, "regime": "general", "shots_per_basis": shots,
            "cap_seconds": 100, "rerun_of_dnf": False, "all_zeros_failures": shots,
            "arrays": {}, "sealed": {"seeds": {}}, "environment": {}, "evaluator": {},
            "decoders": {"claimant": {"dnf": dnf, "pooled": None if dnf else {"failures": claimant_f, "shots": 2 * shots}},
                         "leader": {"dnf": False, "pooled": {"failures": leader_f, "shots": 2 * shots}}},
            "paired": {"wins": wins, "losses": losses}}


def write(tmp, rec):
    d = tmp / f"{rec['task']}.{rec['stage']}"
    d.mkdir(parents=True)
    (d / "result.json").write_text(json.dumps(rec))


def adjudicate(tmp, stage, tasks=(TASK,), claims=None, checks=True):
    """Adjudicate a plan evaluated on `tasks` that claims `claims` (default: every task)."""
    claim = tmp / "claim.json"
    claim.write_text(json.dumps({"submission_id": "t", "tasks": list(tasks),
                                 "claims": list(tasks if claims is None else claims)}))
    argv = ["adjudicate", "--claim", str(claim), "--results", str(tmp), "--stage", stage, "--out", str(tmp)]
    if stage == "final" and checks is not None:
        (tmp / "checks.json").write_text(json.dumps({"passed": checks}))
        argv += ["--checks", str(tmp / "checks.json")]
    evaluate.main(argv)
    return json.loads((tmp / ("stage-a.json" if stage == "A" else "envelope.json")).read_text())


def test_clear_improvement_becomes_a_significant_record(tmp_path):
    write(tmp_path, result(TASK, "A", 900, 1000, wins=200, losses=100))
    assert adjudicate(tmp_path, "A")["seed_b_tasks"] == [TASK]
    write(tmp_path, result(TASK, "B", 450, 500, wins=100, losses=50))
    env = adjudicate(tmp_path, "final")
    assert env["verdicts"][TASK]["significant_record"]
    assert len(env["envelope_sha256"]) == 64


def test_significant_but_below_the_bar_stops_at_seed_a(tmp_path):
    # 3% fewer failures, highly significant: the 5% bar still refuses it.
    write(tmp_path, result(TASK, "A", 9700, 10000, wins=1300, losses=1000))
    rows = adjudicate(tmp_path, "A")
    assert rows["stage_a"][TASK]["holm_rejects"]
    assert rows["seed_b_tasks"] == []


def test_unclaimed_and_dnf_tasks_enter_holm_with_p_one(tmp_path):
    write(tmp_path, result(TASK, "A", 900, 1000, wins=200, losses=100))
    write(tmp_path, result("qldpc-memory.56-6-7", "A", 0, 1000, wins=1000, losses=0, dnf=True))
    rows = adjudicate(tmp_path, "A", tasks=(TASK, "qldpc-memory.56-6-7"))["stage_a"]
    assert rows["qldpc-memory.56-6-7"]["p"] == 1.0
    assert rows["qldpc-memory.48-4-7"]["p"] == 1.0 and not rows["qldpc-memory.48-4-7"]["claimed"]


def test_failed_replication_is_not_a_record(tmp_path):
    write(tmp_path, result(TASK, "A", 900, 1000, wins=200, losses=100))
    write(tmp_path, result(TASK, "B", 500, 500, wins=60, losses=60))
    assert not adjudicate(tmp_path, "final")["verdicts"][TASK]["significant_record"]


def save(out, name, arr):
    np.save(out / name, arr, allow_pickle=False)


@pytest.mark.parametrize("bad, reason", [
    (np.zeros((5, 1), dtype=np.int64), "uint8"),
    (np.zeros((4, 1), dtype=np.uint8), "shape"),
    (np.full((5, 1), 2, dtype=np.uint8), "padding"),
])
def test_contract_refuses_malformed_predictions(tmp_path, bad, reason):
    save(tmp_path, "z_pred.npy", bad)
    preds, why = contract.check_outputs(tmp_path, {"z": (5, 1)})
    assert preds is None and (reason in why or "shape" in why)


def test_contract_refuses_extra_files_and_missing_bases(tmp_path):
    save(tmp_path, "z_pred.npy", np.zeros((5, 1), dtype=np.uint8))
    assert contract.check_outputs(tmp_path, {"x": (5, 1), "z": (5, 1)})[1] == "no x_pred.npy"
    (tmp_path / "notes.txt").write_text("hi")
    assert "unexpected files" in contract.check_outputs(tmp_path, {"z": (5, 1)})[1]


def test_unclaimed_tasks_enter_holm_with_p_one_and_never_become_records(tmp_path):
    other = "qldpc-memory.56-6-7"
    for t in (TASK, other):
        write(tmp_path, result(t, "A", 900, 1000, wins=200, losses=100))
        write(tmp_path, result(t, "B", 450, 500, wins=100, losses=50))
    a = adjudicate(tmp_path, "A", tasks=(TASK, other), claims=[TASK])
    assert a["stage_a"][other]["p"] == 1.0 and not a["stage_a"][other]["claimed"]
    assert a["seed_b_tasks"] == [TASK]
    v = adjudicate(tmp_path, "final", tasks=(TASK, other), claims=[TASK])["verdicts"]
    assert v[TASK]["significant_record"] and not v[other]["significant_record"]


def test_an_entry_without_claims_is_only_listed(tmp_path):
    write(tmp_path, result(TASK, "A", 900, 1000, wins=200, losses=100))
    a = adjudicate(tmp_path, "A", claims=[])
    assert a["seed_b_tasks"] == [] and a["stage_a"][TASK]["p"] == 1.0
    env = adjudicate(tmp_path, "final", claims=[])
    assert not env["verdicts"][TASK]["significant_record"] and env["valid_tasks"][TASK]


@pytest.mark.parametrize("checks, reason", [(False, "the validity checks failed"), (None, "the validity checks failed")])
def test_an_entry_that_fails_the_checks_is_never_a_record(tmp_path, checks, reason):
    write(tmp_path, result(TASK, "A", 900, 1000, wins=200, losses=100))
    write(tmp_path, result(TASK, "B", 450, 500, wins=100, losses=50))
    env = adjudicate(tmp_path, "final", checks=checks)
    v = env["verdicts"][TASK]
    assert not v["significant_record"] and v["reason"] == reason and not env["valid"]


def test_no_better_than_all_zeros_is_never_a_record(tmp_path):
    ra = result(TASK, "A", 900, 1000, wins=200, losses=100)
    ra["all_zeros_failures"] = 900
    write(tmp_path, ra)
    write(tmp_path, result(TASK, "B", 450, 500, wins=100, losses=50))
    v = adjudicate(tmp_path, "final")["verdicts"][TASK]
    assert not v["significant_record"]
