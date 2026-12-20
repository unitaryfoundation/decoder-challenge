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


def adjudicate(tmp, stage, tasks=(TASK,), regime=None):
    claim = tmp / "claim.json"
    claim.write_text(json.dumps({"submission_id": "t", "tasks": list(tasks),
                                 **({"training_regime": regime} if regime else {})}))
    evaluate.main(["adjudicate", "--claim", str(claim), "--results", str(tmp), "--stage", stage, "--out", str(tmp)])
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


def with_is_leader(rec, leader_is_f, wins, losses):
    """A general claim's result with a separate instance_specific leader decoded on the same shots."""
    rec["leader"], rec["leader_is"] = "baseline", "is-entry"
    rec["decoders"]["leader_is"] = {"dnf": False, "pooled": {"failures": leader_is_f, "shots": 2 * rec["shots_per_basis"]}}
    rec["paired_is"] = {"wins": wins, "losses": losses}
    return rec


def test_general_record_with_a_shared_leader_replaces_both(tmp_path):
    write(tmp_path, result(TASK, "A", 900, 1000, wins=200, losses=100))
    write(tmp_path, result(TASK, "B", 450, 500, wins=100, losses=50))
    v = adjudicate(tmp_path, "final", regime="general")["verdicts"][TASK]
    assert v["significant_record"] and v["replaces_instance_specific"]


def test_general_record_replaces_a_separate_instance_specific_leader_only_if_it_beats_it(tmp_path):
    write(tmp_path, with_is_leader(result(TASK, "A", 900, 1000, wins=200, losses=100), 880, wins=110, losses=90))
    write(tmp_path, with_is_leader(result(TASK, "B", 450, 500, wins=100, losses=50), 440, wins=55, losses=45))
    v = adjudicate(tmp_path, "final", regime="general")["verdicts"][TASK]
    assert v["significant_record"] and not v["replaces_instance_specific"]
    for d in tmp_path.glob(f"{TASK}.*"):
        for f in d.iterdir():
            f.unlink()
        d.rmdir()
    write(tmp_path, with_is_leader(result(TASK, "A", 900, 1000, wins=200, losses=100), 1100, wins=300, losses=100))
    write(tmp_path, with_is_leader(result(TASK, "B", 450, 500, wins=100, losses=50), 550, wins=150, losses=50))
    v = adjudicate(tmp_path, "final", regime="general")["verdicts"][TASK]
    assert v["significant_record"] and v["replaces_instance_specific"]


def test_instance_specific_claim_never_touches_the_other_leader(tmp_path):
    rec = result(TASK, "A", 900, 1000, wins=200, losses=100)
    rec["regime"] = "instance_specific"
    write(tmp_path, rec)
    rb = result(TASK, "B", 450, 500, wins=100, losses=50)
    rb["regime"] = "instance_specific"
    write(tmp_path, rb)
    v = adjudicate(tmp_path, "final", regime="instance_specific")["verdicts"][TASK]
    assert v["significant_record"] and "replaces_instance_specific" not in v
