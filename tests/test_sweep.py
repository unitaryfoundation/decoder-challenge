"""The baseline-strength sweep: its decoders, its plan, and its paired comparison on the main run's shots."""

import json
import pathlib
import sys

import numpy as np
import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "freeze"))
sys.path.insert(0, str(ROOT / "baselines"))
import baselines as B  # noqa: E402
import d1  # noqa: E402
import plan  # noqa: E402
import sweep  # noqa: E402

TASK = "surface-memory.49-1-7"
BUILT = (ROOT / "suite" / "tasks" / f"{TASK}-x-p0.002.dem").exists()


def test_every_planned_variant_and_timed_decoder_is_a_baseline():
    for phase in ("sweep", "timing"):
        for job in plan.plan(phase):
            for name in job.get("variant", job.get("decoders", "")).split():
                assert isinstance(getattr(B, name), B.sinter.Decoder), name


def test_the_sweep_plan_fits_one_matrix_and_covers_both_bases():
    jobs = plan.plan("sweep")
    assert len(jobs) <= 256
    for task in {j["task"] for j in jobs}:
        for v in {j["variant"] for j in jobs if j["task"] == task}:
            for basis in ("X", "Z"):
                covered = sorted(int(c.split(":")[0]) + k for j in jobs
                                 if (j["task"], j["variant"], j["basis"]) == (task, v, basis)
                                 for c in [j["chunks"]] for k in range(int(c.split(":")[1])))
                assert covered == list(range(plan.PARAMS["sweep"]["chunks"][task])), (task, v, basis)


def test_paired_reduction_counts_and_brackets_the_point_estimate():
    rng = np.random.default_rng(0)
    best = rng.random(100_000) < 0.05
    variant = best & (rng.random(100_000) < 0.8)  # fails on 80% of the baseline's failures, never elsewhere
    r = sweep.paired_reduction(variant, best)
    assert r["losses"] == 0 and r["wins"] == int(best.sum()) - int(variant.sum())
    assert r["reduction"] == pytest.approx(1 - variant.sum() / best.sum())
    lo, hi = r["reduction_ci95"]
    # No losses: the most favourable split is the one observed, so the upper end is the point estimate.
    assert lo < r["reduction"] <= hi and 0.15 < lo and hi < 0.25


def test_identical_decoders_have_zero_reduction():
    m = np.zeros(1000, bool)
    m[:50] = True
    r = sweep.paired_reduction(m, m)
    assert r["reduction"] == 0 and r["wins"] == r["losses"] == 0


def test_time_ratios_are_per_repeat_then_median(tmp_path):
    for tag, ref, v in (("r0", 1.0, 2.0), ("r1", 2.0, 5.0), ("r2", 1.0, 3.0)):
        (tmp_path / f"timing-{TASK}-{tag}.json").write_text(json.dumps({"task": TASK, "decoders": [
            {"decoder": "bplsd", "seconds_per_shot": ref}, {"decoder": "relay_nconv1", "seconds_per_shot": v}]}))
    assert sweep.time_ratios(tmp_path)[TASK] == {"bplsd": 1.0, "relay_nconv1": 2.5}


class _Fixed:
    """A member that returns a fixed correction after a fixed number of iterations."""

    def __init__(self, corr, iters):
        self.corr, self.iters = np.array(corr, np.uint8), iters

    def decode(self, s):
        return self.corr, self.iters


def test_the_ensemble_keeps_the_valid_member_with_fewest_iterations():
    import scipy.sparse as sp
    H = sp.csr_matrix(np.array([[1, 1, 0], [0, 1, 1]], np.uint8))
    s = np.array([1, 0], np.uint8)  # reproduced by flipping bit 0 only
    members = iter([_Fixed([0, 1, 0], 1), _Fixed([1, 0, 0], 9), _Fixed([0, 1, 1], 3), _Fixed([1, 0, 0], 4)])
    e = B._Ensemble(H, np.full(3, 0.01), lambda H, p: next(members), size=4, delta=1e-4, seed=1)
    assert e.decode(s).tolist() == [0, 1, 1]  # valid, 3 iterations, beats the valid ones at 4 and 9
    members = iter([_Fixed([0, 1, 0], 1), _Fixed([0, 0, 1], 2)])
    e = B._Ensemble(H, np.full(3, 0.01), lambda H, p: next(members), size=2, delta=1e-4, seed=1)
    assert e.decode(s).tolist() == [0, 1, 0]  # none valid: the first member's correction


def test_the_ensemble_perturbs_priors_like_pandemonium():
    seen = []
    B._Ensemble(np.zeros((1, 4)), np.full(4, 0.01), lambda H, p: seen.append(p) or _Fixed([0] * 4, 1), 3, 1e-3, 1)
    rng = np.random.default_rng(1)
    for p in seen:
        assert np.allclose(p, 0.01 + 1e-3 * rng.uniform(-1, 1, 4))


@pytest.mark.skipif(not BUILT, reason="the suite is not built")
def test_sweep_end_to_end_on_the_main_runs_own_shots(tmp_path, capsys):
    src, out = tmp_path / "src", tmp_path / "out"
    for b in ("X", "Z"):
        d1.main(["main", "--task", TASK, "--basis", b, "--max-iter", "30", "--chunk", "40", "--chunks", "0:2",
                 "--workers", "2", "--out", str(src)])
        for v in ("relay_nconv1", "pdm_relay_nconv1"):
            sweep.main(["run", "--task", TASK, "--basis", b, "--variant", v, "--chunks", "0:2", "--source", str(src),
                        "--out", str(out), "--workers", "2"])
    sweep.main(["derive", "--out", str(out), "--source", str(src)])
    s = json.loads((out / "sweep-summary.json").read_text())["tasks"][TASK]
    assert s["shots"] == 160 and set(s["variants"]) == {"relay_nconv1", "pdm_relay_nconv1"}
    assert s["best_pinned"] in s["pinned"]
    # A tampered main-run array is refused before anything is decoded.
    victim = src / "main" / f"{TASK}-x-p0.002" / "dets-00000.npy"
    np.save(victim, np.zeros_like(np.load(victim)))
    with pytest.raises(SystemExit, match="do not match the main-run receipt"):
        sweep.main(["run", "--task", TASK, "--basis", "X", "--variant", "relay_nconv1", "--chunks", "0:1",
                    "--source", str(src), "--out", str(tmp_path / "again"), "--workers", "1"])
