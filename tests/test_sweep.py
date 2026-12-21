"""The baseline-strength check: its decoders, its plan, and its screen, tune and confirm stages."""

import hashlib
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
needs_suite = pytest.mark.skipif(not BUILT, reason="the suite is not built")


# ---------------------------------------------------------------- decoders and plan


def test_every_planned_variant_and_timed_decoder_is_a_baseline():
    for phase in ("sweep", "timing", "tune"):
        for job in plan.plan(phase):
            names = job.get("variant") or job.get("decoders") or job.get("names").replace(",", " ")
            for name in names.split():
                assert isinstance(getattr(B, name), B.sinter.Decoder), name


def test_the_planner_knows_the_tuning_grid_without_importing_it():
    assert plan.relay_grid_names() == sorted(B.RELAY_GRID)
    jobs = plan.plan("tune")
    for task in {j["task"] for j in jobs}:
        for basis in ("X", "Z"):
            names = [n for j in jobs if (j["task"], j["basis"]) == (task, basis) for n in j["names"].split(",")]
            assert sorted(names) == sorted(B.RELAY_GRID)


def test_the_screen_plan_fits_one_matrix_and_covers_both_bases():
    jobs = plan.plan("sweep")
    assert len(jobs) <= 256
    for task in {j["task"] for j in jobs}:
        for v in {j["variant"] for j in jobs if j["task"] == task}:
            for basis in ("X", "Z"):
                covered = sorted(int(c.split(":")[0]) + k for j in jobs
                                 if (j["task"], j["variant"], j["basis"]) == (task, v, basis)
                                 for c in [j["chunks"]] for k in range(int(c.split(":")[1])))
                assert covered == list(range(plan.PARAMS["sweep"]["chunks"][task])), (task, v, basis)


def test_the_confirm_chunks_are_held_out_from_the_screen_and_inside_the_main_run():
    for task, span in plan.PARAMS["confirm"]["chunks"].items():
        start, count = (int(x) for x in span.split(":"))
        assert start >= plan.PARAMS["sweep"]["chunks"][task]
        assert start + count <= plan.PARAMS["main"]["chunks"][task]


def test_the_main_run_parameters_are_on_this_branch():
    assert plan.PARAMS["main"]["max_iter"] and set(plan.PARAMS["main"]["max_iter"].values()) == {B.BP["max_iter"]}
    assert set(plan.PARAMS["sweep"]["source_receipts"]) == set(plan.PARAMS["main"]["chunks"])


def test_a_members_seed_never_replaces_the_ensembles(monkeypatch):
    seen = []
    monkeypatch.setattr(B, "_Ensemble", lambda H, p, make, size, delta, seed: seen.append((delta, seed)))
    monkeypatch.setattr(B, "_RelayMember", lambda H, p, **kw: seen.append(kw.get("seed")))
    for name in ("pdm_relay_nconv1", "pdm_relay_surface_nconv1", "pdm_relay_surface_nconv5"):
        getattr(B, name).make(None, None)
    assert seen == [(1e-4, 1), (1e-3, 1), (1e-3, 1)]
    assert "seed" in B.RELAY_SURFACE  # the member's own seed is still there, and still reaches the member
    B.pandemonium("relay", **B.RELAY_SURFACE).make(None, None)
    assert seen[-1] == (1e-4, 1)


def test_the_tune_jobs_get_the_chunk_size_and_confirm_needs_the_screen_run(monkeypatch):
    assert {j["chunk"] for j in plan.plan("tune")} == {plan.PARAMS["tune"]["chunk"]}
    params = json.loads(json.dumps(plan.PARAMS))
    params["confirm"]["variants"] = {TASK: ["relay_surface_nconv1"]}
    monkeypatch.setattr(plan, "PARAMS", params)
    with pytest.raises(SystemExit, match="no confirm.screen_run"):
        plan.plan("confirm")
    params["confirm"]["screen_run"] = 1
    jobs = plan.plan("confirm")
    # The surface task's 100 held-out chunks per basis run 20 to a job, whatever the variant.
    assert [j["chunks"] for j in jobs if j["basis"] == "X"] == ["20:20", "40:20", "60:20", "80:20", "100:20"]


def test_variants_the_timing_puts_over_the_cap_are_not_screened():
    over = plan.PARAMS["sweep"]["over_cap_by_timing"]
    for track, names in over.items():
        assert not set(names) & set(plan.PARAMS["sweep"]["variants"][track])
    assert "pdm_bposd_cs7" in over["qldpc-memory"]


def test_the_surface_task_gets_upstreams_surface_settings():
    assert B.RELAY_SURFACE["gamma0"] == 0.65 and B.RELAY_SURFACE["gamma_dist_interval"][1] == pytest.approx(0.7154, 1e-3)
    surface = plan.PARAMS["sweep"]["variants"]["surface-memory"]
    assert "relay_surface_nconv1" in surface and "relay_nconv1" not in surface
    assert B.PDM_LDPC_DELTA == pytest.approx(2.154e-3, 1e-3)


# ---------------------------------------------------------------- statistics and verdicts


def test_paired_reduction_counts_and_brackets_the_point_estimate():
    rng = np.random.default_rng(0)
    best = rng.random(100_000) < 0.05
    variant = best & (rng.random(100_000) < 0.8)
    r = sweep.paired_reduction(variant, best)
    assert r["losses"] == 0 and r["wins"] == int(best.sum()) - int(variant.sum())
    lo, hi = r["reduction_ci95"]
    assert lo < r["reduction"] <= hi and 0.15 < lo and hi < 0.25


def test_identical_decoders_have_zero_reduction():
    m = np.zeros(1000, bool)
    m[:50] = True
    r = sweep.paired_reduction(m, m)
    assert r["reduction"] == 0 and r["wins"] == r["losses"] == 0


@pytest.mark.parametrize("red, ci, ratio, stage, want", [
    (0.20, [0.10, 0.30], 0.6, "screen", "clears"),
    (0.03, [-0.02, 0.08], 0.6, "screen", "can't tell"),
    (0.00, [-0.03, 0.03], 0.6, "screen", "ruled out"),
    (0.20, [0.10, 0.30], 12.0, "screen", "over cap"),
    (0.20, [0.10, 0.30], None, "screen", "clears (untimed)"),
    (0.00, [-0.03, 0.03], None, "screen", "ruled out (untimed)"),
    (0.20, [0.10, 0.30], 0.6, "confirm", "pin"),
    (0.06, [0.02, 0.10], 0.6, "confirm", "not confirmed"),
    (0.20, [0.10, 0.30], None, "confirm", "pin if timed"),
])
def test_verdicts_separate_ruled_out_from_cannot_tell(red, ci, ratio, stage, want):
    assert sweep.verdict({"reduction": red, "reduction_ci95": ci}, ratio, stage) == want


def test_a_confirm_with_missing_chunks_is_never_pinned():
    r = {"reduction": 0.20, "reduction_ci95": [0.10, 0.30]}
    assert sweep.verdict(r, 0.6, "confirm", complete=False) == "incomplete"
    assert sweep.verdict(r, None, "confirm", complete=False) == "incomplete"
    assert sweep.verdict({"reduction": 0.0, "reduction_ci95": [-0.1, 0.04]}, 0.6, "confirm", complete=False) \
        == "not confirmed"


def test_time_ratios_are_per_repeat_then_median(tmp_path):
    for tag, ref, v in (("r0", 1.0, 2.0), ("r1", 2.0, 5.0), ("r2", 1.0, 3.0)):
        (tmp_path / f"timing-{TASK}-{tag}.json").write_text(json.dumps({"task": TASK, "decoders": [
            {"decoder": "bplsd", "seconds_per_shot": ref}, {"decoder": "relay_nconv1", "seconds_per_shot": v}]}))
    assert sweep.time_ratios(tmp_path)[TASK] == {"bplsd": 1.0, "relay_nconv1": 2.5}


# ---------------------------------------------------------------- the PanDEMonium port


class _Fixed:
    def __init__(self, corr, iters):
        self.corr, self.iters = np.array(corr, np.uint8), iters

    def decode(self, s):
        return self.corr, self.iters


def test_the_ensemble_keeps_the_valid_member_with_fewest_iterations():
    import scipy.sparse as sp
    H = sp.csr_matrix(np.array([[1, 1, 0], [0, 1, 1]], np.uint8))
    s = np.array([1, 0], np.uint8)
    members = iter([_Fixed([0, 1, 0], 1), _Fixed([1, 0, 0], 9), _Fixed([0, 1, 1], 3), _Fixed([1, 0, 0], 4)])
    e = B._Ensemble(H, np.full(3, 0.01), lambda H, p: next(members), size=4, delta=1e-4, seed=1)
    assert e.decode(s).tolist() == [0, 1, 1]
    members = iter([_Fixed([0, 1, 0], 1), _Fixed([0, 0, 1], 2)])
    e = B._Ensemble(H, np.full(3, 0.01), lambda H, p: next(members), size=2, delta=1e-4, seed=1)
    assert e.decode(s).tolist() == [0, 1, 0]


def test_the_ensemble_perturbs_priors_like_pandemonium():
    seen = []
    B._Ensemble(np.zeros((1, 4)), np.full(4, 0.01), lambda H, p: seen.append(p) or _Fixed([0] * 4, 1), 3, 1e-3, 1)
    rng = np.random.default_rng(1)
    for p in seen:
        assert np.allclose(p, 0.01 + 1e-3 * rng.uniform(-1, 1, 4))


# ---------------------------------------------------------------- end to end on a mini main run


@pytest.fixture(scope="module")
def mini(tmp_path_factory):
    """A two-chunk-per-basis main run of the surface task, merged as the main run's receipt is."""
    src = tmp_path_factory.mktemp("src")
    for b in ("X", "Z"):
        d1.main(["main", "--task", TASK, "--basis", b, "--max-iter", "30", "--chunk", "40", "--chunks", "0:3",
                 "--workers", "2", "--out", str(src)])
    d1.main(["merge", "--phase", "main", "--out", str(src)])
    return src


@pytest.fixture
def pinned(mini, monkeypatch):
    receipt = mini / f"main-{TASK}.json"
    params = json.loads(json.dumps(sweep.PARAMS))
    params["sweep"]["source_receipts"][TASK] = hashlib.sha256(receipt.read_bytes()).hexdigest()
    params["sweep"]["chunks"][TASK] = 2
    params["confirm"]["chunks"][TASK] = "2:1"
    params["sweep"]["variants"] = {"surface-memory": ["relay_surface_nconv1", "bplsd_cs7"]}
    params["sweep"]["over_cap_by_timing"] = {}
    params["confirm"]["variants"] = {TASK: ["relay_surface_nconv1"]}
    params["tune"]["chunks"] = {TASK: 2}
    params["tune"]["groups"] = {"n1": "relay_n1_", "n5": "relay_n5_"}
    monkeypatch.setattr(sweep, "PARAMS", params)
    monkeypatch.setattr(sweep.common, "ranked_task_names", lambda: [TASK])
    return mini


def screen(src, out, variants=("relay_surface_nconv1", "bplsd_cs7"), chunks="0:2", stage="screen"):
    for b in ("X", "Z"):
        for v in variants:
            sweep.main(["run", "--stage", stage, "--task", TASK, "--basis", b, "--variant", v, "--chunks", chunks,
                        "--source", str(src), "--out", str(out), "--workers", "2"])


@needs_suite
def test_screen_then_confirm_on_held_out_chunks(pinned, tmp_path):
    out = tmp_path / "out"
    screen(pinned, out)
    sweep.main(["derive", "--stage", "screen", "--out", str(out), "--source", str(pinned)])
    s = json.loads((out / "screen-summary.json").read_text())
    entry = s["tasks"][TASK]
    assert entry["best_pinned"] in entry["pinned"] and set(entry["variants"]) == {"relay_surface_nconv1", "bplsd_cs7"}
    assert all(v["shots"] == 160 and v["missing_chunks"] == {} for v in entry["variants"].values())
    assert all(v["verdict"].endswith("(untimed)") or v["verdict"] == "over cap" for v in entry["variants"].values())
    screen(pinned, out, variants=("relay_surface_nconv1",), chunks="2:1", stage="confirm")
    sweep.main(["derive", "--stage", "confirm", "--out", str(out), "--source", str(pinned),
                "--screen", str(out / "screen-summary.json")])
    c = json.loads((out / "confirm-summary.json").read_text())["tasks"][TASK]
    assert c["best_pinned"] == entry["best_pinned"] and c["variants"]["relay_surface_nconv1"]["shots"] == 80


@needs_suite
def test_a_tampered_pinned_or_variant_mask_is_refused(pinned, tmp_path):
    out = tmp_path / "out"
    screen(pinned, out, variants=("relay_surface_nconv1",))
    tid = f"{TASK}-x-p0.002"
    victim = out / "screen" / tid / "fail-relay_surface_nconv1-00000.npy"
    good = np.load(victim)
    np.save(victim, np.full_like(good, 255))
    with pytest.raises(SystemExit, match="relay_surface_nconv1 failure mask does not match its receipt"):
        sweep.main(["derive", "--stage", "screen", "--out", str(out), "--source", str(pinned)])
    np.save(victim, good)
    base = pinned / "main" / tid / "fail-beliefmatching-00000.npy"
    keep = np.load(base)
    np.save(base, np.full_like(keep, 255))
    try:
        with pytest.raises(SystemExit, match="beliefmatching failure mask does not match its receipt"):
            sweep.main(["derive", "--stage", "screen", "--out", str(out), "--source", str(pinned)])
    finally:
        np.save(base, keep)


@needs_suite
def test_a_lost_job_is_reported_not_fatal(pinned, tmp_path):
    out = tmp_path / "out"
    screen(pinned, out)
    lost = out / "shards" / f"screen-{TASK}-z-p0.002-bplsd_cs7-c00000-00001.json"
    lost.unlink()
    sweep.main(["derive", "--stage", "screen", "--out", str(out), "--source", str(pinned)])
    v = json.loads((out / "screen-summary.json").read_text())["tasks"][TASK]["variants"]
    assert v["bplsd_cs7"]["shots"] == 80 and v["bplsd_cs7"]["missing_chunks"] == {f"{TASK}-z-p0.002": [0, 1]}
    assert v["relay_surface_nconv1"]["shots"] == 160
    for f in (out / "shards").glob(f"screen-{TASK}-*-bplsd_cs7-*.json"):
        f.unlink()  # every job of a planned variant lost: it still gets a row
    sweep.main(["derive", "--stage", "screen", "--out", str(out), "--source", str(pinned)])
    v = json.loads((out / "screen-summary.json").read_text())["tasks"][TASK]["variants"]
    assert v["bplsd_cs7"]["verdict"] == "no results"
    assert v["bplsd_cs7"]["missing_chunks"] == {f"{TASK}-x-p0.002": [0, 1], f"{TASK}-z-p0.002": [0, 1]}


@needs_suite
def test_a_receipt_that_is_not_the_pinned_one_is_refused(pinned, tmp_path):
    receipt = pinned / f"main-{TASK}.json"
    keep = receipt.read_bytes()
    receipt.write_bytes(keep.replace(b'"max_iter": 30', b'"max_iter": 31', 1))
    try:
        with pytest.raises(SystemExit, match="does not match the SHA-256 pinned in params.json"):
            screen(pinned, tmp_path / "out", variants=("bplsd_cs7",))
    finally:
        receipt.write_bytes(keep)


@needs_suite
def test_a_max_iter_that_differs_from_the_main_run_is_refused(pinned, tmp_path, monkeypatch):
    monkeypatch.setitem(B.BP, "max_iter", 100)
    with pytest.raises(SystemExit, match="differs from the main run's 30"):
        screen(pinned, tmp_path / "out", variants=("bplsd_cs7",))


@needs_suite
def test_a_tampered_main_run_array_is_refused_before_decoding(pinned, tmp_path):
    victim = pinned / "main" / f"{TASK}-x-p0.002" / "dets-00000.npy"
    keep = np.load(victim)
    np.save(victim, np.zeros_like(keep))
    try:
        with pytest.raises(SystemExit, match="do not match the main-run receipt"):
            screen(pinned, tmp_path / "out", variants=("bplsd_cs7",))
    finally:
        np.save(victim, keep)


def tune(out, groups={"n1": "relay_n1_g035_sf,relay_n1_g065_sf", "n5": "relay_n5_g065_sf"}):
    for b in ("X", "Z"):
        for g, names in groups.items():
            sweep.main(["tune", "--task", TASK, "--basis", b, "--group", g, "--names", names, "--chunks", "0:2",
                        "--chunk", "40", "--out", str(out), "--workers", "2"])


def derive_tune(out):
    sweep.main(["derive", "--stage", "tune", "--out", str(out)])
    return json.loads((out / "tune-summary.json").read_text())["tasks"][TASK]


@needs_suite
def test_tune_picks_per_task_from_groups_that_each_carry_the_reference(pinned, tmp_path):
    out = tmp_path / "out"
    tune(out)
    # Each group's reference mask has its own path, so the groups never overwrite each other's.
    assert len(list((out / "tune").rglob("fail-bplsd-*.npy"))) == 2 * 2 * 2
    s = derive_tune(out)
    assert s["shots"] == 160  # the reference decodes each chunk in both groups but is counted once
    assert set(s["failures"]) == {"bplsd", "relay_n1_g035_sf", "relay_n1_g065_sf", "relay_n5_g065_sf"}
    assert s["pick"] in s["failures"] and s["pick"] != "bplsd"
    # The grid settings no job ran are reported, not silently dropped.
    assert "relay_n1_g010_bb" in s["incomplete_settings"] and len(s["incomplete_settings"]) == 9


@needs_suite
def test_a_lost_tune_job_takes_its_settings_out_of_the_pick(pinned, tmp_path):
    out = tmp_path / "out"
    tune(out)
    next((out / "shards").glob(f"tune-{TASK}-z-*n1*.json")).unlink()
    s = derive_tune(out)
    assert s["pick"] == "relay_n5_g065_sf" and s["shots"] == 160
    assert s["incomplete_settings"]["relay_n1_g035_sf"] == [f"{TASK}-z-p0.002:0", f"{TASK}-z-p0.002:1"]


@needs_suite
def test_a_chunk_sampled_differently_across_groups_is_left_out(pinned, tmp_path):
    out = tmp_path / "out"
    tune(out)
    shard = next((out / "shards").glob(f"tune-{TASK}-x-*n5*.json"))
    r = json.loads(shard.read_text())
    r["chunks"][0]["dets_sha256"] = "0" * 64
    shard.write_text(json.dumps(r))
    s = derive_tune(out)
    assert s["chunks_with_different_shots_across_groups"] == [f"{TASK}-x-p0.002:0"] and s["shots"] == 120
