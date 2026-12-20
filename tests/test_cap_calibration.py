"""The time cap is 10x serial BP+LSD-0 measured in the same job, so it scales with the runner's speed."""

import json
import pathlib
import sys

import numpy as np
import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "evaluator"))
sys.path.insert(0, str(ROOT / "runner"))
import evaluate  # noqa: E402

TASK = "qldpc-memory.72-12-6"
TIDS = [f"{TASK}-x-p0.004", f"{TASK}-z-p0.004"]


class FakeRunner:
    """Stands in for the container: BP+LSD-0 at `per_shot` s/shot and `compile_s` per basis, times `slowdown`."""

    def __init__(self, per_shot=0.5, compile_s=2.0, fixed=1.0, slowdown=1.0, fail=False):
        self.per_shot, self.compile_s, self.fixed, self.slowdown, self.fail = per_shot, compile_s, fixed, slowdown, fail
        self.calls = []

    def run(self, submission, decoder, models, dets, cap_s):
        self.calls.append({"decoder": decoder, "shots": {b: len(d) for b, d in dets.items()}, "cap": cap_s})
        if self.fail:
            return {"preds": None, "error": "exit 1: boom", "wall_seconds": 3.0, "self_reported": None}
        meta, wall = {}, self.fixed * self.slowdown
        for b, d in dets.items():
            meta[f"{b}_compile_seconds"] = self.compile_s * self.slowdown
            meta[f"{b}_decode_seconds"] = self.per_shot * len(d) * self.slowdown
            wall += meta[f"{b}_compile_seconds"] + meta[f"{b}_decode_seconds"]
        return {"preds": {b: np.zeros((len(d), 1), bool) for b, d in dets.items()}, "error": None,
                "wall_seconds": wall, "peak_memory_bytes": 1, "self_reported": meta}


@pytest.fixture(autouse=True)
def no_models(monkeypatch):
    monkeypatch.setattr(evaluate, "model_text", lambda tid: "error(0.1) D0 L0\n")


def dets(shots):
    return {t: np.zeros((shots, 1), np.uint8) for t in TIDS}


def test_calibration_uses_a_tenth_of_the_budget_and_at_least_100_shots():
    assert evaluate.calibration_shots(660) == 100
    assert evaluate.calibration_shots(8_300) == 830
    assert evaluate.calibration_shots(1_001) == 101
    assert evaluate.calibration_shots(40) == 40


def test_the_cap_is_ten_times_the_predicted_serial_wall_clock():
    run = FakeRunner(per_shot=0.5, compile_s=2.0, fixed=1.0)
    cap, cal = evaluate.calibrate_cap(run, TIDS, dets(1_000), 1_000, nominal=20_000)
    # fixed 1 + compile 2 x 2 + decode 0.5 s x 1,000 shots x 2 bases
    assert cal["predicted_serial_seconds"] == pytest.approx(1 + 4 + 1_000)
    assert cap == pytest.approx(10 * 1_005)
    assert run.calls == [{"decoder": "baselines:bplsd", "shots": {"x": 100, "z": 100}, "cap": 30_000}]
    assert cal["shots_per_basis"] == 100 and cal["clamped"] is False


def test_a_slower_runner_gets_a_proportionally_longer_cap():
    fast, _ = evaluate.calibrate_cap(FakeRunner(slowdown=1.0), TIDS, dets(1_000), 1_000, nominal=20_000)
    slow, _ = evaluate.calibrate_cap(FakeRunner(slowdown=1.8), TIDS, dets(1_000), 1_000, nominal=20_000)
    assert slow / fast == pytest.approx(1.8)


def test_an_entry_at_9x_bplsd_finishes_on_every_runner():
    """The issue's criterion: under 10x serial BP+LSD-0 on one runner is under the cap on any other."""
    for slowdown in (0.8, 1.0, 1.4, 1.8):
        run = FakeRunner(slowdown=slowdown)
        cap, cal = evaluate.calibrate_cap(run, TIDS, dets(1_000), 1_000, nominal=20_000)
        entry_wall = 9 * cal["predicted_serial_seconds"]
        assert entry_wall < cap


def test_the_cap_is_held_to_the_ceiling_and_flagged():
    cap, cal = evaluate.calibrate_cap(FakeRunner(per_shot=5.0), TIDS, dets(1_000), 1_000, nominal=9_000)
    assert cap == 9_000 * evaluate.CAP_CEILING and cal["clamped"] is True


def test_a_failed_calibration_is_an_evaluator_error_not_a_dnf():
    with pytest.raises(SystemExit, match="cap calibration failed"):
        evaluate.calibrate_cap(FakeRunner(fail=True), TIDS, dets(1_000), 1_000, nominal=9_000)


def test_cmd_task_calibrates_unless_a_cap_is_given(tmp_path, monkeypatch):
    runs = []

    class Recording(FakeRunner):
        def __init__(self, image, wd):
            super().__init__()
            runs.append(self)

    monkeypatch.setattr(evaluate, "Runner", Recording)
    monkeypatch.setattr(evaluate, "check_manifest", lambda: None)
    monkeypatch.setattr(evaluate, "sample", lambda tid, shots, seed: (np.zeros((shots, 1), np.uint8),
                                                                       np.zeros((shots, 1), np.uint8), 1))
    monkeypatch.setattr(evaluate, "environment", lambda image: {"cpu_model": "Test CPU"})
    monkeypatch.setattr(evaluate, "environment_cpu", lambda: "Test CPU")
    base = ["task", "--submission", "x", "--decoder", "d:x", "--regime", "instance_specific", "--task", TASK,
            "--stage", "A", "--draft-seed", "1", "--image", "img"]
    evaluate.main(base + ["--shots", "200", "--out", str(tmp_path / "official")])
    rec = json.loads((tmp_path / "official" / f"{TASK}.A" / "result.json").read_text())
    # The calibration, then the claimant and the reigning record (here also BP+LSD-0), all under one cap.
    assert [c["decoder"] for c in runs[-1].calls] == ["baselines:bplsd", "d:x", "baselines:bplsd"]
    assert runs[-1].calls[0]["shots"] == {"x": 100, "z": 100}
    assert runs[-1].calls[1]["cap"] == runs[-1].calls[2]["cap"] == rec_cap(tmp_path)
    assert rec["cap_seconds"] == pytest.approx(10 * rec["cap_calibration"]["predicted_serial_seconds"])
    assert rec["decoders"]["claimant"]["cap_seconds"] == rec["cap_seconds"]
    assert rec["decoders"]["leader"]["cap_seconds"] == rec["cap_seconds"]
    assert rec["decoders"]["claimant"]["cpu_model"] == "Test CPU"
    evaluate.main(base + ["--shots", "200", "--cap-seconds", "900", "--out", str(tmp_path / "draft")])
    rec = json.loads((tmp_path / "draft" / f"{TASK}.A" / "result.json").read_text())
    assert "cap_calibration" not in rec and rec["cap_seconds"] == 900
    assert [c["decoder"] for c in runs[-1].calls] == ["d:x", "baselines:bplsd"]


def rec_cap(tmp_path):
    return json.loads((tmp_path / "official" / f"{TASK}.A" / "result.json").read_text())["cap_seconds"]
