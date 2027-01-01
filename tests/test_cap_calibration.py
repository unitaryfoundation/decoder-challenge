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
import initial_leaders  # noqa: E402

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
def initial_records(monkeypatch):
    monkeypatch.setattr(evaluate, "leader_for", initial_leaders.leader_for)


@pytest.fixture(autouse=True)
def no_models(monkeypatch):
    monkeypatch.setattr(evaluate, "model_text", lambda tid: "error(0.1) D0 L0\n")


def dets(shots):
    return {t: np.zeros((shots, 1), np.uint8) for t in TIDS}


def test_calibration_uses_a_tenth_of_the_budget_and_at_least_300_shots():
    assert evaluate.CALIBRATION_MIN_SHOTS == 300
    assert evaluate.calibration_shots(660) == 300
    assert evaluate.calibration_shots(9_400) == 940
    assert evaluate.calibration_shots(3_001) == 301
    assert evaluate.calibration_shots(200) == 200
    assert evaluate.calibration_shots(40) == 40


@pytest.mark.parametrize("version, few", [("0.1.0", 300), ("0.2.0", 300), ("0.3.0", 100)])
def test_from_v0_3_a_small_1x_budget_calibrates_on_100_shots(monkeypatch, version, few):
    monkeypatch.setattr(evaluate, "suite", lambda: {"version": version})
    assert evaluate.calibration_shots(350, 1.5) == few
    assert evaluate.calibration_shots(80, 1.5) == 80
    assert evaluate.calibration_shots(650, 1.5) == evaluate.calibration_shots(740, 1.5) == 300
    assert evaluate.calibration_shots(4_250, 1.5) == 425
    assert evaluate.calibration_shots(530, 10) == evaluate.calibration_shots(530) == 300  # the 10x cap keeps its 300
    run = FakeRunner()
    evaluate.calibrate_cap(run, TIDS, dets(350), 350, nominal=9_000, multiplier=1.5)
    assert run.calls[0]["shots"] == {"x": few, "z": few}


def test_the_cap_is_ten_times_the_predicted_serial_wall_clock():
    run = FakeRunner(per_shot=0.5, compile_s=2.0, fixed=1.0)
    cap, cal = evaluate.calibrate_cap(run, TIDS, dets(5_000), 5_000, nominal=100_000)
    # fixed 1 + compile 2 x 2 + decode 0.5 s x 5,000 shots x 2 bases
    assert cal["predicted_serial_seconds"] == pytest.approx(1 + 4 + 5_000)
    assert cap == pytest.approx(10 * 5_005)
    # The calibration decode's own timeout is the serial time at the ceiling, not the ceiling.
    assert run.calls == [{"decoder": "baselines:bplsd", "shots": {"x": 500, "z": 500}, "cap": 15_000}]
    assert cal["shots_per_basis"] == 500 and cal["clamped"] is False


def test_the_calibration_decode_times_out_near_the_nominal_serial_time():
    # 9,000 s nominal cap: the serial time it stands for is 900 s, and the calibration may take 1.5x that.
    assert evaluate.calibration_timeout(9_000) == pytest.approx(1_350)
    run = FakeRunner()
    evaluate.calibrate_cap(run, TIDS, dets(530), 530, nominal=9_000)
    assert run.calls[0]["cap"] == pytest.approx(1_350) and run.calls[0]["shots"] == {"x": 300, "z": 300}


@pytest.mark.parametrize("bad", [0.0, -1.0, float("nan"), float("inf")])
def test_a_baseline_reporting_no_decode_time_is_an_evaluator_error(bad):
    class Broken(FakeRunner):
        def run(self, *a, **k):
            r = super().run(*a, **k)
            r["self_reported"]["z_decode_seconds"] = bad
            return r

    with pytest.raises(SystemExit, match="every decode time must be positive"):
        evaluate.calibrate_cap(Broken(), TIDS, dets(1_000), 1_000, nominal=9_000)


def test_a_negative_compile_time_is_an_evaluator_error():
    class Broken(FakeRunner):
        def run(self, *a, **k):
            r = super().run(*a, **k)
            r["self_reported"]["x_compile_seconds"] = -5.0
            return r

    with pytest.raises(SystemExit, match="cap calibration failed"):
        evaluate.calibrate_cap(Broken(), TIDS, dets(1_000), 1_000, nominal=9_000)


def test_a_slower_runner_gets_a_proportionally_longer_cap():
    fast, _ = evaluate.calibrate_cap(FakeRunner(slowdown=1.0), TIDS, dets(1_000), 1_000, nominal=100_000)
    slow, _ = evaluate.calibrate_cap(FakeRunner(slowdown=1.8), TIDS, dets(1_000), 1_000, nominal=100_000)
    assert slow / fast == pytest.approx(1.8)


def test_an_entry_at_9x_bplsd_finishes_on_every_runner():
    """The issue's criterion: under 10x serial BP+LSD-0 on one runner is under the cap on any other."""
    for slowdown in (0.8, 1.0, 1.4, 1.8):
        run = FakeRunner(slowdown=slowdown)
        cap, cal = evaluate.calibrate_cap(run, TIDS, dets(1_000), 1_000, nominal=100_000)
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
    # Without --claimant-only (development): the calibration, then the claimant and the reigning record
    # (here Relay-BP) in one job, under one cap. Official runs split them (see the test below).
    assert [c["decoder"] for c in runs[-1].calls] == ["baselines:bplsd", "d:x", "baselines:relaybp"]
    assert runs[-1].calls[0]["shots"] == {"x": 200, "z": 200}
    assert runs[-1].calls[1]["cap"] == runs[-1].calls[2]["cap"] == rec_cap(tmp_path)
    cal = rec["decoders"]["claimant"]["cap_calibration"]
    assert "cap_calibration" not in rec and rec["decoders"]["leader"]["cap_calibration"] == cal
    assert rec["cap_seconds"] == pytest.approx(10 * cal["predicted_serial_seconds"])
    assert rec["decoders"]["claimant"]["cap_seconds"] == rec["cap_seconds"]
    assert rec["decoders"]["leader"]["cap_seconds"] == rec["cap_seconds"]
    assert rec["decoders"]["claimant"]["cpu_model"] == "Test CPU"
    evaluate.main(base + ["--shots", "200", "--cap-seconds", "900", "--out", str(tmp_path / "draft")])
    rec = json.loads((tmp_path / "draft" / f"{TASK}.A" / "result.json").read_text())
    assert "cap_calibration" not in rec["decoders"]["claimant"] and rec["cap_seconds"] == 900
    assert [c["decoder"] for c in runs[-1].calls] == ["d:x", "baselines:relaybp"]


def rec_cap(tmp_path):
    return json.loads((tmp_path / "official" / f"{TASK}.A" / "result.json").read_text())["cap_seconds"]


def _task_env(monkeypatch, runs, slowdown=lambda n: 1.0):
    class Recording(FakeRunner):
        def __init__(self, image, wd):
            super().__init__(slowdown=slowdown(len(runs)))
            runs.append(self)

    monkeypatch.setattr(evaluate, "Runner", Recording)
    monkeypatch.setattr(evaluate, "check_manifest", lambda: None)
    monkeypatch.setattr(evaluate, "sample", lambda tid, shots, seed: (np.zeros((shots, 1), np.uint8),
                                                                       np.zeros((shots, 1), np.uint8), 1))
    monkeypatch.setattr(evaluate, "environment", lambda image: {"cpu_model": "Test CPU"})
    monkeypatch.setattr(evaluate, "environment_cpu", lambda: "Test CPU")
    return ["task", "--submission", "x", "--decoder", "d:x", "--regime", "instance_specific", "--task", TASK,
            "--image", "img", "--shots", "200"]


def test_the_claimant_and_the_leader_run_in_separate_jobs_each_under_its_own_cap(tmp_path, monkeypatch):
    runs = []
    # The leader's job lands on a runner 1.8x slower than the claimant's.
    base = _task_env(monkeypatch, runs, slowdown=lambda n: 1.0 if n == 0 else 1.8)
    evaluate.main(base + ["--stage", "A", "--draft-seed", "1", "--claimant-only", "--out", str(tmp_path)])
    evaluate.main(base + ["--stage", "A", "--leader-only", "--inputs-from", str(tmp_path / f"{TASK}.A"),
                          "--out", str(tmp_path)])
    assert [c["decoder"] for c in runs[0].calls] == ["baselines:bplsd", "d:x"]
    assert [c["decoder"] for c in runs[1].calls] == ["baselines:bplsd", "baselines:relaybp"]
    merged = evaluate.load_results(tmp_path, "A")[TASK]
    cl, ld = merged["decoders"]["claimant"], merged["decoders"]["leader"]
    assert ld["cap_seconds"] == pytest.approx(1.8 * cl["cap_seconds"])
    assert merged["paired"] == {"wins": 0, "losses": 0}


def test_a_dnf_rerun_keeps_its_own_calibration(tmp_path, monkeypatch):
    runs = []
    base = _task_env(monkeypatch, runs, slowdown=lambda n: 1.0 if n == 0 else 1.5)
    evaluate.main(base + ["--stage", "A", "--draft-seed", "1", "--out", str(tmp_path)])
    first = json.loads((tmp_path / f"{TASK}.A" / "result.json").read_text())
    first["decoders"]["claimant"].update(dnf=True, pooled=None)
    (tmp_path / f"{TASK}.A" / "result.json").write_text(json.dumps(first))
    evaluate.main(base + ["--stage", "A", "--claimant-only", "--inputs-from", str(tmp_path / f"{TASK}.A"),
                          "--out", str(tmp_path)])
    merged = evaluate.load_results(tmp_path, "A")[TASK]
    cl = merged["decoders"]["claimant"]
    rerun = json.loads((tmp_path / f"{TASK}.A-rerun" / "result.json").read_text())["decoders"]["claimant"]
    assert cl["cap_calibration"] == rerun["cap_calibration"]
    assert cl["cap_seconds"] == pytest.approx(10 * cl["cap_calibration"]["predicted_serial_seconds"])
    assert cl["cap_calibration"] != first["decoders"]["claimant"]["cap_calibration"]


def test_a_bad_leader_is_invocation_fails_before_calibrating(tmp_path, monkeypatch):
    runs = []
    base = _task_env(monkeypatch, runs)
    with pytest.raises(SystemExit, match="instance_specific leader is the claim's own leader"):
        evaluate.main([*base[:6], "general", *base[7:], "--stage", "A", "--leader-is-only",
                       "--inputs-from", str(tmp_path), "--out", str(tmp_path)])
    assert runs == []
    with pytest.raises(SystemExit, match="--leader-only decodes the reigning record on archived inputs"):
        evaluate.main(base + ["--stage", "A", "--leader-only", "--out", str(tmp_path)])
    assert runs == []


def test_a_task_without_a_budget_names_the_task(tmp_path, monkeypatch):
    runs = []
    base = _task_env(monkeypatch, runs)
    argv = [a if a != TASK else "surface-memory.25-1-5" for a in base if a not in ("--shots", "200")]
    with pytest.raises(SystemExit, match="surface-memory.25-1-5 has no budget in suite/suite.json"):
        evaluate.main(argv + ["--stage", "A", "--out", str(tmp_path)])


@pytest.mark.parametrize("status, timed_out", [("timeout", True), ("exited", False)])
def test_a_dnf_records_whether_the_decoder_timed_out(tmp_path, monkeypatch, status, timed_out):
    # Preflight warns on a timeout under its short fixed cap, and fails on any other DNF.
    runs = []
    base = _task_env(monkeypatch, runs)

    def dnf(self, submission, decoder, models, dets, cap_s):
        return {"status": status, "preds": None, "error": "no result" if timed_out else "exit 1: boom",
                "wall_seconds": cap_s, "peak_memory_bytes": 1, "self_reported": None}

    monkeypatch.setattr(FakeRunner, "run", dnf)
    evaluate.main(base + ["--stage", "A", "--draft-seed", "1", "--claimant-only", "--cap-seconds", "900",
                          "--out", str(tmp_path)])
    cl = json.loads((tmp_path / f"{TASK}.A" / "result.json").read_text())["decoders"]["claimant"]
    assert cl["dnf"] and cl["timed_out"] is timed_out
