"""Single-shot times: the figures, the pass, when it runs, and that nothing judged can see them (RULES.md)."""

import json
import pathlib
import re
import sys
import types

import numpy as np
import pytest
import sinter
import stim

ROOT = pathlib.Path(__file__).resolve().parent.parent
for d in ("evaluator", "runner"):
    sys.path.insert(0, str(ROOT / d))
import contract  # noqa: E402
import evaluate  # noqa: E402
import sandbox  # noqa: E402
import shot_times  # noqa: E402
import shot_worker  # noqa: E402

TASK = "surface-memory.49-1-7"
TIDS = [f"{TASK}-{b}-p0.002" for b in "xz"]


# ---------------------------------------------------------------- the figures

def test_percentiles_are_nearest_ranks_pooled_over_the_bases():
    t = np.arange(1, 1001) / 1000
    f = shot_times.figures({"x": t[::2], "z": t[1::2]})
    assert f == {"shots": {"x": 500, "z": 500}, "p50_seconds": 0.5, "p95_seconds": 0.95, "p99_seconds": 0.99,
                 "max_seconds": 1.0}


@pytest.mark.parametrize("n, have", [(19, []), (20, [50]), (199, [50]), (200, [50, 95]), (999, [50, 95]),
                                     (1000, [50, 95, 99])])
def test_a_percentile_needs_ten_shots_above_it(n, have):
    f = shot_times.figures({"x": np.ones(n), "z": np.ones(0)})
    assert [p for p in shot_times.PERCENTILES if f"p{p}_seconds" in f] == have
    assert ("missing" in f) is (not have) and ("max_seconds" in f) is bool(have)


def test_the_full_pass_supports_every_percentile_and_fits_every_budget():
    full = shot_times.figures({b: np.ones(shot_times.SHOTS_PER_BASIS) for b in shot_times.BASES})
    assert all(f"p{p}_seconds" in full for p in shot_times.PERCENTILES)
    budgets = evaluate.suite()["shots_per_basis"].values()
    assert shot_times.WARMUP + shot_times.SHOTS_PER_BASIS <= min(budgets)


def test_the_first_shots_with_a_detection_event_are_taken_in_order():
    d = np.zeros((2000, 2), np.uint8)
    d[1::2, 1] = np.arange(1000) % 255 + 1
    got = shot_times.shots(d)
    assert len(got) == shot_times.WARMUP + shot_times.SHOTS_PER_BASIS and np.array_equal(got, d[1::2][:len(got)])


def test_the_pass_fits_the_official_job_beside_the_longest_decode():
    job = (ROOT / ".github" / "workflows" / "official.yml").read_text().split("\n  stage-a:\n", 1)[1]
    minutes = int(re.search(r"timeout-minutes: (\d+)", job)[1])
    nominal = max(evaluate.suite()["cap_seconds"].values())
    longest = evaluate.calibration_timeout(nominal) + nominal * evaluate.CAP_CEILING
    assert longest + shot_times.BUDGET_S + shot_times.GRACE_S <= (minutes - 30) * 60


@pytest.mark.parametrize("shots", [650, 750, 5_000])
def test_the_pass_fits_the_job_in_the_1x_category_too(shots):
    import categories
    job = (ROOT / ".github" / "workflows" / "official.yml").read_text().split("\n  stage-a:\n", 1)[1]
    assert shot_times.JOB_S == (int(re.search(r"timeout-minutes: (\d+)", job)[1]) - 15) * 60
    share = evaluate.calibration_shots(shots) / shots
    used = 9_000 * evaluate.CAP_CEILING + evaluate.calibration_timeout(9_000, categories.multiplier(f"{TASK}.1x"), share)
    limit = shot_times.budget(used)
    assert 0 < limit <= shot_times.BUDGET_S and used + limit + shot_times.GRACE_S <= shot_times.JOB_S
    assert shot_times.budget(9_500) == shot_times.BUDGET_S  # an ordinary job
    assert shot_times.budget(30_000) == 0


# ---------------------------------------------------------------- the output contract

def save(out, value, name="z_times.npy"):
    np.save(out / name, value)


@pytest.mark.parametrize("value, why", [
    (np.ones(6), "at most 5 times"), (np.ones((2, 2)), "at most 5 times"), (np.ones(3, np.float32), "at most 5 times"),
    (np.array([1.0, np.nan]), "not a positive"), (np.array([1.0, np.inf]), "not a positive"),
    (np.array([-1.0]), "not a positive"), (np.array([0.0]), "not a positive"), (np.ones(10_000), "over the")])
def test_malformed_times_are_refused(tmp_path, value, why):
    save(tmp_path, value)
    times, reason = contract.check_times(tmp_path, {"z": 5})
    assert times is None and why in reason


def test_links_missing_and_unexpected_files_are_refused(tmp_path):
    assert contract.check_times(tmp_path, {"z": 5})[0] is None
    (tmp_path / "z_times.npy").symlink_to("/dev/zero")
    assert "symbolic link" in contract.check_times(tmp_path, {"z": 5})[1]
    (tmp_path / "z_times.npy").unlink()
    save(tmp_path, np.ones(5))
    assert contract.check_times(tmp_path, {"z": 5})[1] is None
    (tmp_path / "meta.json").write_text("{}")
    assert "unexpected files" in contract.check_times(tmp_path, {"z": 5})[1]


def test_the_container_is_the_workers_with_another_script(tmp_path):
    kw = dict(decoder="m:d", submission=tmp_path, inputs=tmp_path, out_volume="v", name="n")
    plain, timed = sandbox.docker_args(**kw), sandbox.docker_args(**kw, shot_worker=["--warmup", "5"])
    assert plain[-3:] == ["/runner/worker.py", "--decoder", "m:d"] and "shot_worker" not in " ".join(plain)
    mount = f"{sandbox.SHOT_WORKER}:/runner/shot_worker.py:ro"
    assert timed[-5:] == ["/runner/shot_worker.py", "--decoder", "m:d", "--warmup", "5"]
    i = timed.index(mount)
    assert timed[:i - 1] + timed[i + 1:-5] == plain[:-3]  # every limit is the same


# ---------------------------------------------------------------- the pass, with no container

DECODER = """
import time
import sinter
inner = sinter.BUILT_IN_DECODERS["pymatching"]

class C(sinter.CompiledDecoder):
    def __init__(self, dem): self.c = inner.compile_decoder_for_dem(dem=dem)
    def decode_shots_bit_packed(self, *, bit_packed_detection_event_data):
        if len(bit_packed_detection_event_data) == 1:
            {single}
        return self.c.decode_shots_bit_packed(bit_packed_detection_event_data=bit_packed_detection_event_data)

class D(sinter.Decoder):
    def compile_decoder_for_dem(self, *, dem): return C(dem)

decoder = D()
"""


@pytest.fixture
def small(tmp_path, monkeypatch):
    """The surface task's two models replaced by distance-3 ones, and a suite under a version of choice."""
    tasks = tmp_path / "tasks"
    tasks.mkdir()
    for tid, b in zip(TIDS, "xz"):
        c = stim.Circuit.generated(f"surface_code:rotated_memory_{b}", distance=3, rounds=3,
                                   after_clifford_depolarization=0.02, before_measure_flip_probability=0.02)
        (tasks / f"{tid}.stim").write_text(str(c))
        (tasks / f"{tid}.dem").write_text(str(c.detector_error_model(decompose_errors=True)))
    monkeypatch.setattr(evaluate, "TASKS", tasks)
    monkeypatch.setattr(evaluate, "check_manifest", lambda: None)
    monkeypatch.setattr(evaluate, "refuse_unsandboxed", lambda *a: None)
    monkeypatch.setattr(evaluate, "calibrate_cap", lambda *a: (60.0, {"predicted_serial_seconds": 6.0}))
    live = evaluate.suite()
    live_manifest = json.loads((ROOT / "suite" / "tasks" / "MANIFEST.json").read_text())
    (tasks / "MANIFEST.json").write_text(json.dumps(live_manifest))

    def run(version="0.2.0", single="pass", *more, stage="A", out="results"):
        monkeypatch.setattr(evaluate, "suite", lambda: {**live, "version": version, "frozen": True})
        sub = tmp_path / "sub"
        sub.mkdir(exist_ok=True)
        (sub / "decoder.py").write_text(DECODER.replace("{single}", single))
        assert evaluate.main(["task", "--submission", str(sub), "--decoder", "decoder:decoder", "--regime", "general",
                              "--task", TASK, "--stage", stage, "--shots", "700", "--claimant-only",
                              "--image", "none", "--out", str(tmp_path / out), *more]) == 0
        return json.loads(next((tmp_path / out).glob(f"{TASK}.{stage}*/result.json")).read_text())
    return run


@pytest.fixture
def quick(monkeypatch):
    """The batch decode answered at once, so that only the single-shot pass starts a process."""
    monkeypatch.setattr(evaluate.Runner, "run", lambda self, sub, dec, models, dets, cap: {
        "preds": {b: np.zeros((len(d), 1), bool) for b, d in dets.items()}, "error": None, "wall_seconds": 1.0,
        "peak_memory_bytes": 1, "self_reported": {}})


@pytest.fixture
def no_pass(quick, monkeypatch):
    monkeypatch.setattr(evaluate, "time_single_shots", lambda *a: pytest.fail("the pass ran"))


def test_an_official_run_times_single_shots_from_v0_2(small):
    cl = small()["decoders"]["claimant"]
    st = cl["shot_times"]
    assert st["shots"] == {"x": 500, "z": 500}
    assert 0 < st["p50_seconds"] <= st["p95_seconds"] <= st["p99_seconds"] <= st["max_seconds"] < st["wall_seconds"]
    own = cl["self_reported"]
    assert st["batch_seconds_per_shot"] == pytest.approx((own["x_decode_seconds"] + own["z_decode_seconds"]) / 1400)


@pytest.mark.parametrize("own", [None, {}, {"x_decode_seconds": 1.0}, {"x_decode_seconds": 1.0, "z_decode_seconds": -1.0}])
def test_the_batch_figure_is_left_out_without_usable_timings(own):
    assert shot_times.batch(own, 100) == {}


@pytest.mark.parametrize("version", ["0.1.0-draft", "0.1.0", "0.1.9"])
def test_before_v0_2_nothing_runs_and_no_field_is_added(small, no_pass, version):
    assert "shot_times" not in small(version)["decoders"]["claimant"]


@pytest.mark.parametrize("more, stage", [(["--shard", "1"], "A"), ([], "B"), (["--draft-seed", "1"], "A")])
def test_only_the_first_shard_of_seed_a_is_timed_and_no_draft(small, no_pass, more, stage):
    assert "shot_times" not in small("0.2.0", "pass", *more, stage=stage)["decoders"]["claimant"]


def test_a_draft_run_can_ask_for_it_under_any_version(small, quick):
    assert "p99_seconds" in small("0.1.0", "pass", "--draft-seed", "1", "--shot-times")["decoders"]["claimant"]["shot_times"]
    with pytest.raises(SystemExit, match="pass --draft-seed"):
        small("0.1.0", "pass", "--shot-times")


def test_a_decoder_that_fails_on_single_shots_keeps_its_result(small, quick, monkeypatch):
    seeds = ("--draft-seed", "1", "--shot-times")
    good = small("0.2.0", "pass", *seeds[:2], out="good")
    bad = small("0.2.0", "raise ValueError('one')", *seeds, out="bad")
    monkeypatch.setattr(shot_times, "BUDGET_S", 10)  # the worker's start on a busy machine must fit in half of it
    monkeypatch.setattr(shot_times, "GRACE_S", 1)
    hung = small("0.2.0", "time.sleep(60)", *seeds, out="hung")
    monkeypatch.setattr(sandbox, "work_dir", work_dir_that_fails_second(sandbox.work_dir))
    broken = small("0.2.0", "pass", *seeds, out="broken")
    st = [r["decoders"]["claimant"]["shot_times"] for r in (bad, hung, broken)]
    assert "ValueError" in st[0]["missing"] and st[1]["missing"] == "not finished within 11 s"
    assert st[2]["missing"] == "the timing pass failed: OSError"
    for r in (bad, hung, broken):
        assert not r["decoders"]["claimant"]["dnf"]
        for key in ("pooled", "bases", "cap_seconds"):
            assert r["decoders"]["claimant"][key] == good["decoders"]["claimant"][key]


def work_dir_that_fails_second(real):
    calls = []

    def work_dir(*a, **k):
        calls.append(1)
        if len(calls) > 1:
            raise OSError("no space")
        return real(*a, **k)
    return work_dir


def test_a_slow_decoder_is_timed_on_fewer_shots(tmp_path, monkeypatch):
    # The worker in this process on a clock of its own: compiling takes 100 s a basis and a shot 10 s.
    now = [0.0]

    class Slow(sinter.Decoder, sinter.CompiledDecoder):
        def compile_decoder_for_dem(self, *, dem):
            now[0] += 100
            return self

        def decode_shots_bit_packed(self, *, bit_packed_detection_event_data):
            assert bit_packed_detection_event_data.shape == (1, 1)
            now[0] += 10

    monkeypatch.setitem(sys.modules, "slow_decoder", types.SimpleNamespace(decoder=Slow()))
    monkeypatch.setattr(shot_worker.time, "perf_counter", lambda: now[0])
    monkeypatch.setattr(sys, "path", list(sys.path))
    monkeypatch.setattr(sys, "argv", ["w", "--decoder", "slow_decoder:decoder", "--inputs", str(tmp_path), "--out",
                                      str(tmp_path / "out"), "--warmup", "5", "--budget", "1200"])
    (tmp_path / "out").mkdir()
    for b in "xz":
        (tmp_path / f"{b}.dem").write_text("error(0.1) D0 L0")
        np.save(tmp_path / f"{b}_dets.npy", np.ones((505, 1), np.uint8))
    shot_worker.main()
    times, why = contract.check_times(tmp_path / "out", {"x": 500, "z": 500})
    assert why is None and now[0] == 1200
    # Half the time each: 50 shots after compiling, of which 5 are the warm-up.
    assert {b: t.tolist() for b, t in times.items()} == {b: [10.0] * 45 for b in "xz"}
    assert set(shot_times.figures(times)) == {"shots", "p50_seconds", "max_seconds"}


def test_times_longer_than_the_container_ran_are_refused(small, quick, monkeypatch):
    monkeypatch.setattr(contract, "check_times", lambda out, want: ({b: np.full(n, 9.0) for b, n in want.items()}, None))
    assert "more than the container's" in small()["decoders"]["claimant"]["shot_times"]["missing"]


def test_a_dnf_entry_is_not_timed(small, monkeypatch):
    monkeypatch.setattr(evaluate.Runner, "run", lambda *a: {"preds": None, "error": "x", "wall_seconds": 1.0,
                                                            "peak_memory_bytes": 1})
    assert "shot_times" not in small()["decoders"]["claimant"]


# ---------------------------------------------------------------- never judged

def test_the_verdict_is_the_same_and_the_envelope_rescores(small, quick, tmp_path, capsys):
    small()
    results = tmp_path / "results"
    (results / "checks.json").write_text('{"passed": true}')
    claim = tmp_path / "claim.json"
    claim.write_text(json.dumps({"tasks": [TASK], "claims": [], "training_regime": "instance_specific",
                                 "shards": {TASK: 1}}))

    def adjudicate():
        evaluate.main(["adjudicate", "--claim", str(claim), "--results", str(results), "--stage", "final",
                       "--checks", str(results / "checks.json"), "--out", str(results)])
        capsys.readouterr()
        assert evaluate.main(["rescore", "--archive", str(results), "--envelope", str(results / "envelope.json")]) == 0
        assert json.loads(capsys.readouterr().out)["envelope_sha256_matches"] is True
        return json.loads((results / "envelope.json").read_text())

    timed = adjudicate()
    assert "p99_seconds" in timed["tasks"][TASK]["claimant"].pop("shot_times")
    p = results / f"{TASK}.A" / "result.json"
    rec = json.loads(p.read_text())
    del rec["decoders"]["claimant"]["shot_times"]
    p.write_text(json.dumps(rec))
    plain = adjudicate()
    timed.pop("envelope_sha256"), plain.pop("envelope_sha256")
    assert timed == plain


def test_a_sharded_task_shows_the_shard_that_was_timed():
    d = {"id": "c", "dnf": False, "bases": {"t": {"failures": 1, "shots": 10}}, "pooled": {"failures": 1, "shots": 10},
         "wall_seconds": 1.0, "cap_seconds": 10}
    st = {"shots": {"x": 1}, "p50_seconds": 1.0}
    assert evaluate._pool_decoder([{**d, "shot_times": st}, {**d, "wall_seconds": 5.0}])["shot_times"] == st
    assert "shot_times" not in evaluate._pool_decoder([d, d])
