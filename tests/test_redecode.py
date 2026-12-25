"""Official shots decoded again (issue #229): the sample, what differs, its limit, and what a failure does."""

import json
import pathlib
import sys
import types

import numpy as np
import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
for d in ("evaluator", "runner"):
    sys.path.insert(0, str(ROOT / d))
import categories  # noqa: E402
import evaluate  # noqa: E402
import shot_times  # noqa: E402
from test_evaluator import TASK, adjudicate, at_version, result, write  # noqa: E402

SHOTS = 700
SUITE = evaluate.suite()


# ---------------------------------------------------------------- the decoders: detection events -> predictions

def honest(d, call):
    return d.sum(axis=1) % 2


def positional(d, call):
    return (d.sum(axis=1) + np.arange(len(d))) % 2


def transductive(d, call):  # what the other shots are decides
    return d.sum(axis=1) > d.sum() / SHOTS


def by_size(d, call):  # recognises the small call, and answers otherwise
    return honest(d, call) ^ (len(d) < SHOTS)


def by_chance(d, call):
    return np.random.default_rng(call).integers(0, 2, len(d))


@pytest.fixture
def task(tmp_path, monkeypatch):
    """`evaluate.py task` with no container: returns the record, and `task.calls` lists every decode. `last` is what
    a second decode ends in without predictions, on its first `tries` tries."""
    calls = []

    def fake_run(decoder, last, tries):
        def run(self, submission, name, models, dets, cap):
            calls.append(types.SimpleNamespace(dets=dets, cap=cap))
            if last and 1 < len(calls) <= 1 + tries:
                return {"preds": None, "wall_seconds": 1.0, "peak_memory_bytes": 1, **last}
            preds = {b: decoder(d.astype(int), len(calls)).astype(bool)[:, None] for b, d in dets.items()}
            return {"status": "exited", "preds": preds, "error": None, "wall_seconds": 100.0, "peak_memory_bytes": 1}
        return run

    rng = np.random.default_rng(1)
    monkeypatch.setattr(evaluate, "sample", lambda tid, shots, seed: (
        rng.integers(0, 256, (shots, 6), np.uint8), np.zeros((shots, 1), np.uint8), 1))
    monkeypatch.setattr(evaluate, "model_text", lambda tid: "")
    monkeypatch.setattr(evaluate, "check_manifest", lambda: None)
    monkeypatch.setattr(evaluate, "environment", lambda image: {})
    monkeypatch.setattr(evaluate, "time_single_shots", lambda *a: {})
    monkeypatch.setattr(evaluate, "calibrate_cap", lambda *a: (1000.0, {"wall_seconds": 50.0}))

    def go(decoder=honest, *more, version="0.2.0", stage="A", last=None, tries=2):
        calls.clear()
        monkeypatch.setattr(evaluate, "suite", lambda: {**SUITE, "version": version})
        monkeypatch.setattr(evaluate.Runner, "run", fake_run(decoder, last, tries))
        out = tmp_path / f"out{len(list(tmp_path.iterdir()))}"
        assert evaluate.main(["task", "--submission", str(tmp_path), "--decoder", "d:d", "--regime", "general", "--task",
                              TASK, "--stage", stage, "--shots", str(SHOTS), "--claimant-only", "--image", "img",
                              "--out", str(out), *more]) == 0
        return json.loads(next(out.glob("*/result.json")).read_text())
    go.calls = calls
    return go


# ---------------------------------------------------------------- the sample

def test_an_honest_decoder_passes_on_a_shuffled_tenth_of_its_shots(task):
    r = task()
    assert r["decoders"]["claimant"]["redecode"] == {"passed": True, "shots_per_basis": 70, "wall_seconds": 100.0,
                                                     "differing": 0}
    first, again = task.calls
    assert set(again.dets) == {"x", "z"} and again.cap == 1000.0
    picks = []
    for b in "xz":
        rows = {row.tobytes(): i for i, row in enumerate(first.dets[b])}
        picks.append([rows[row.tobytes()] for row in again.dets[b]])
        assert len(set(picks[-1])) == 70 and picks[-1] != sorted(picks[-1])
    assert picks[0] != picks[1]


def test_the_sample_is_drawn_after_the_scored_run_and_its_seed_is_sealed(task, monkeypatch):
    drawn = []
    monkeypatch.setattr(evaluate, "fresh_seed", lambda: drawn.append(len(task.calls)) or 7 + len(drawn))
    r = task()
    assert drawn == [0, 0, 1]  # one seed per basis before anything ran, the sample's after the scored run
    assert r["sealed"]["redecode_seed"] == 10 and "seed" not in json.dumps(r["decoders"])


@pytest.mark.parametrize("decoder", [positional, transductive, by_size, by_chance])
def test_a_prediction_that_depends_on_more_than_the_shot_fails(task, decoder):
    second = task(decoder)["decoders"]["claimant"]["redecode"]
    assert not second["passed"] and second["differing"] > 0 and "another prediction" in second["reason"]
    assert len(task.calls) == 2 and "rerun" not in second  # never tried again


NO_PREDICTIONS = [{"status": "exited", "error": "exit 1: boom"}, {"status": "timeout", "error": "cap"}]


@pytest.mark.parametrize("last", NO_PREDICTIONS)
def test_one_crash_or_timeout_is_tried_again_on_the_same_sample(task, last):
    second = task(last=last, tries=1)["decoders"]["claimant"]["redecode"]
    assert second == {"passed": True, "shots_per_basis": 70, "wall_seconds": 101.0, "rerun": last["error"], "differing": 0}
    _, one, two = task.calls
    assert one.cap == two.cap and all((one.dets[b] == two.dets[b]).all() for b in "xz")


@pytest.mark.parametrize("decoder", [positional, transductive, by_size, by_chance])
def test_a_rerun_that_answers_differently_fails(task, decoder):
    second = task(decoder, last=NO_PREDICTIONS[1], tries=1)["decoders"]["claimant"]["redecode"]
    assert not second["passed"] and second["differing"] > 0 and second["rerun"] == "cap" and len(task.calls) == 3


@pytest.mark.parametrize("last", NO_PREDICTIONS)
def test_two_tries_with_no_predictions_fail_and_the_scored_run_stands(task, last):
    cl = task(last=last)["decoders"]["claimant"]
    assert not cl["redecode"]["passed"] and last["error"] in cl["redecode"]["reason"] and len(task.calls) == 3
    assert cl["redecode"]["wall_seconds"] == 2.0
    assert not cl["dnf"] and cl["pooled"]["shots"] == 2 * SHOTS


def test_a_container_that_does_not_start_is_no_verdict(task):
    with pytest.raises(SystemExit, match="did not start"):
        task(last={"status": "error", "error": "no daemon"})


# ---------------------------------------------------------------- when it runs

@pytest.mark.parametrize("version", ["0.1.0-draft", "0.1.0", "0.1.9"])
def test_before_v0_2_nothing_is_decoded_again(task, version):
    r = task(by_chance, version=version)
    assert len(task.calls) == 1 and "redecode" not in json.dumps(r)


@pytest.mark.parametrize("more, stage", [(["--shard", "1"], "A"), ([], "B"), (["--draft-seed", "1"], "A")])
def test_only_the_first_shard_of_seed_a_is_and_no_draft(task, more, stage):
    assert "redecode" not in json.dumps(task(honest, *more, stage=stage)) and len(task.calls) == 1


def test_a_draft_run_can_ask_for_it_under_any_version(task):
    assert not task(positional, "--draft-seed", "1", "--redecode", version="0.1.0")["decoders"]["claimant"]["redecode"]["passed"]
    with pytest.raises(SystemExit, match="pass --draft-seed"):
        task(honest, "--redecode")


# ---------------------------------------------------------------- the job's time

def test_the_sample_shrinks_only_when_the_job_is_nearly_full():
    assert evaluate.redecode_shots(530, 9000, (shot_times.JOB_S - 10_350) / 2) == 53
    assert evaluate.redecode_shots(530, 9000, 1800) == 35  # 1,800 s is three times what 6.7% of 9,000 s takes
    assert evaluate.redecode_shots(5, 1.0, 1000) == 1


@pytest.mark.parametrize("name, shots", [("t", 530), ("t.1x", 750), ("t.1x", 4_600)])
def test_the_slowest_job_still_has_time_for_it(name, shots):
    share = evaluate.calibration_shots(shots) / shots
    wall = 9_000 * evaluate.CAP_CEILING
    left = shot_times.JOB_S - wall - evaluate.calibration_timeout(9_000, categories.multiplier(name), share)
    k = evaluate.redecode_shots(shots, wall, left / 2)
    assert left > 0 and k >= 10 and k / shots * wall * evaluate.REDECODE_MARGIN <= left / 2


# ---------------------------------------------------------------- the verdict

BAD = {"passed": False, "shots_per_basis": 70, "wall_seconds": 1.0, "differing": 2, "reason": "2 of 140 shots"}
GOOD = {"passed": True, "shots_per_basis": 70, "wall_seconds": 1.0, "differing": 0}


def record(tmp, second, stages="AB"):
    """A result that is a significant record, but for its second decode."""
    for stage in stages:
        r = result(TASK, stage, 900, 1000, wins=200, losses=100)
        for d in r["decoders"].values():
            d["bases"] = {f"{TASK}-{b}-p0": {"failures": d["pooled"]["failures"] // 2, "shots": 10_000} for b in "xz"}
        if stage == "A" and second:
            r["decoders"]["claimant"]["redecode"] = second
        write(tmp, r)


def test_a_failed_second_decode_makes_the_entry_invalid_and_needs_no_seed_b(tmp_path, monkeypatch):
    at_version(monkeypatch, "0.2.0")
    record(tmp_path, BAD, stages="A")
    assert adjudicate(tmp_path, "A")["seed_b_tasks"] == []
    env = adjudicate(tmp_path, "final")
    assert not env["valid"] and not env["verdicts"][TASK]["significant_record"]
    assert "determinism check failed on official shots" in env["verdicts"][TASK]["reason"]
    assert env["checks"]["passed"] is False and env["checks"]["checks"]["redecode"]["tasks"] == {TASK: BAD}
    assert env["tasks"][TASK]["evidence_level"] == "structurally_valid"


def test_a_second_decode_that_agrees_changes_no_verdict(tmp_path, monkeypatch):
    at_version(monkeypatch, "0.2.0")
    record(tmp_path, GOOD)
    assert adjudicate(tmp_path, "A")["seed_b_tasks"] == [TASK]
    env = adjudicate(tmp_path, "final")
    assert env["verdicts"][TASK]["significant_record"] and env["checks"]["checks"]["redecode"]["passed"]


def test_failed_checks_stay_failed(tmp_path, monkeypatch):
    at_version(monkeypatch, "0.2.0")
    record(tmp_path, GOOD)
    env = adjudicate(tmp_path, "final", checks=False)
    assert not env["valid"] and env["checks"]["passed"] is False


@pytest.mark.parametrize("second", [None, BAD])
def test_a_v0_1_result_is_judged_as_before(tmp_path, monkeypatch, second):
    at_version(monkeypatch, "0.1.0")
    record(tmp_path, second)
    env = adjudicate(tmp_path, "final")
    assert env["verdicts"][TASK]["significant_record"] and env["checks"] == {"passed": True}


def test_a_sharded_task_keeps_the_shard_that_was_decoded_again():
    d = {"id": "c", "dnf": False, "bases": {"t": {"failures": 1, "shots": 10}}, "pooled": {"failures": 1, "shots": 10},
         "wall_seconds": 1.0, "cap_seconds": 10}
    assert evaluate._pool_decoder([{**d, "redecode": BAD}, {**d, "wall_seconds": 5.0}])["redecode"] == BAD
    assert "redecode" not in evaluate._pool_decoder([d, d])
