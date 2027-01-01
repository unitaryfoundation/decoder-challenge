"""The baseline-strength check: its decoders, its plan, and its screen, tune and confirm stages."""

import hashlib
import json
import multiprocessing
import pathlib
import subprocess
import sys

import numpy as np
import pytest
import stim

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "freeze"))
sys.path.insert(0, str(ROOT / "baselines"))
import baselines as B  # noqa: E402
import d1  # noqa: E402
import plan  # noqa: E402
import sweep  # noqa: E402
import timing  # noqa: E402

TASK = "surface-memory.49-1-7"
BUILT = (ROOT / "suite" / "tasks" / f"{TASK}-x-p0.002.dem").exists()
needs_suite = pytest.mark.skipif(not BUILT, reason="the suite is not built")


# ---------------------------------------------------------------- decoders and plan


def with_picks(monkeypatch, *names):
    """params.json with `names` timed on the qLDPC track and confirmed on one of its tasks."""
    params = json.loads(json.dumps(plan.PARAMS))
    params["timing"]["decoders"]["qldpc-memory"] = ["bplsd", *names]
    params["confirm"].update(screen_run=1, variants={**params["confirm"]["variants"],
                                                     "qldpc-memory.72-12-6": list(names)})
    monkeypatch.setattr(plan, "PARAMS", params)
    monkeypatch.setattr(sweep, "PARAMS", params)
    return params


def test_every_planned_variant_and_timed_decoder_resolves(monkeypatch):
    settings = sweep.tune_settings()
    planned = {phase: plan.plan(phase) for phase in ("sweep", "timing")}
    with_picks(monkeypatch, *settings)  # any setting of the grid can be the pick
    planned.update({"timing with picks": plan.plan("timing"), "confirm": plan.plan("confirm")})
    for phase, jobs in planned.items():
        for job in jobs:
            for name in (job.get("variant") or job.get("decoders")).split():
                assert isinstance(sweep.make_decoder(name, sweep.variant_settings(name)), B.sinter.Decoder), name
    for name, kw in settings.items():  # and it runs as it was tuned
        assert sweep.variant_settings(name) == (None if name in B.RELAY_GRID else kw), name
    for job in plan.plan("tune"):
        for name in job["names"].split(","):
            if name in B.RELAY_GRID:  # a setting tune-1 ran keeps its meaning
                assert settings[name] == B.RELAY_GRID[name], name


def test_a_pick_with_no_settings_stops_the_plan_and_the_run(monkeypatch):
    params = with_picks(monkeypatch, "relay_n30_g010_bb")
    assert plan.plan("timing") and plan.plan("confirm")
    del params["tune"]["grid"]["relay_n30_g010_bb"]
    for phase in ("timing", "confirm"):
        with pytest.raises(SystemExit, match="relay_n30_g010_bb.*add each to one of them"):
            plan.plan(phase)
    for name in ("relay_n30_g010_bb", "np", "relay"):  # an attribute that is no decoder is not one either
        with pytest.raises(SystemExit, match="neither a decoder of baselines/baselines.py nor a setting"):
            sweep.variant_settings(name)


def test_the_timed_decoder_of_a_pick_is_the_tuned_one(tmp_path):
    """The container imports baselines from the directory timing.py mounts, so import it from there."""
    assert timing.submission_for("bplsd", None, tmp_path) == ROOT / "baselines"
    name = "relay_n30_g010_bb_l600"
    kw = sweep.variant_settings(name)
    d = timing.submission_for(name, kw, tmp_path)
    code = ("import sys, json; sys.path.insert(0, sys.argv[1]); import baselines as B; seen = {}\n"
            "B._RelayMember = lambda H, p, **kw: seen.update(kw)\n"
            "getattr(B, sys.argv[2]).make(None, None); print(json.dumps([B.__file__, seen]))")
    r = subprocess.run([sys.executable, "-c", code, str(d), name], capture_output=True, text=True, check=True)
    assert json.loads(r.stdout) == [str(d / "baselines.py"), json.loads(json.dumps(kw))]


@pytest.mark.parametrize("per", [None, 1, 3])
def test_a_tune_job_takes_at_most_chunks_per_job_chunks(monkeypatch, per):
    params = json.loads(json.dumps(plan.PARAMS))
    params["tune"].update(chunks={TASK: 7}, chunks_per_job=per)
    monkeypatch.setattr(plan, "PARAMS", params)
    want = {None: ["0:7"], 1: [f"{i}:1" for i in range(7)], 3: ["0:3", "3:3", "6:1"]}[per]
    for basis in ("X", "Z"):
        assert [j["chunks"] for j in plan.plan("tune") if j["basis"] == basis] == want


@pytest.mark.parametrize("groups", [{"n30": "relay_n30_"}, {"all": "relay_", "n30": "relay_n30_"}])
def test_groups_that_drop_or_repeat_a_setting_are_refused(monkeypatch, groups):
    params = json.loads(json.dumps(plan.PARAMS))
    params["tune"]["groups"] = groups
    monkeypatch.setattr(plan, "PARAMS", params)
    with pytest.raises(SystemExit, match="exactly one group"):
        plan.plan("tune")


def test_the_planner_knows_the_tuning_grid_without_importing_it(monkeypatch):
    assert plan.relay_grid_names() == sorted(B.RELAY_GRID)
    for grid in (plan.PARAMS["tune"].get("grid"), None):
        params = json.loads(json.dumps(plan.PARAMS))
        if grid is None:
            params["tune"].pop("grid", None)
            params["tune"].pop("leave_out", None)  # it names settings of the grid
        monkeypatch.setattr(plan, "PARAMS", params)
        monkeypatch.setattr(sweep, "PARAMS", params)
        jobs = plan.plan("tune")
        for task, n in params["tune"]["chunks"].items():
            for basis in ("X", "Z"):
                mine = [j for j in jobs if (j["task"], j["basis"]) == (task, basis)]
                # every chunk of each group runs once, and each group runs its settings on all of them
                for g in params["tune"]["groups"]:
                    spans = [j["chunks"] for j in mine if j["group"] == g]
                    covered = sorted(int(c.split(":")[0]) + k for c in spans for k in range(int(c.split(":")[1])))
                    assert covered == list(range(n))
                names = {x for j in mine for x in j["names"].split(",")}
                assert sorted(names) == sweep.tune_names(task)
                assert len(jobs) <= 256


def test_a_task_tunes_the_grid_without_the_settings_left_out_for_it(monkeypatch):
    grid = set(sweep.tune_settings())
    left = plan.PARAMS["tune"]["leave_out"]["qldpc-memory.72-12-6"]
    assert left["why"] and set(left["settings"]) == {n for n in grid if n.endswith("_i120")}
    assert set(sweep.tune_names("qldpc-memory.72-12-6")) == grid - set(left["settings"])
    assert set(sweep.tune_names("qldpc-memory.56-6-7")) == grid
    params = json.loads(json.dumps(plan.PARAMS))
    params["tune"]["leave_out"]["qldpc-memory.72-12-6"]["settings"] = ["relay_n9_g010_bb"]
    monkeypatch.setattr(plan, "PARAMS", params)
    with pytest.raises(SystemExit, match="not in the tuning grid.*relay_n9_g010_bb"):
        plan.plan("tune")


def test_the_extended_grid_starts_at_the_last_pick_on_unused_seeds():
    tune = plan.PARAMS["tune"]
    assert tune["seed_range"] == "cluster" and "relay_n30_g010_bb" in tune["grid"]
    assert {s["stop_nconv"] for s in tune["grid"].values()} == {30, 50, 80, 120}


def test_run_only_limits_the_screen_and_an_empty_timing_list_plans_no_job(monkeypatch):
    params = json.loads(json.dumps(plan.PARAMS))
    only = params["sweep"]["run_only"]
    for track, names in only.items():
        assert set(names) <= set(params["sweep"]["variants"][track])
    assert {j["variant"] for j in plan.plan("sweep")} == {v for vs in only.values() for v in vs}
    monkeypatch.setattr(plan, "PARAMS", params)
    params["timing"]["decoders"] = {"qldpc-memory": [], "surface-memory": ["bplsd"]}
    assert {j["task"] for j in plan.plan("timing")} == {TASK}
    del params["sweep"]["run_only"]
    assert {(j["task"], j["variant"]) for j in plan.plan("sweep")} == {
        (t, v) for t in params["sweep"]["chunks"] for v in params["sweep"]["variants"][t.rsplit(".", 1)[0]]}


def test_the_tuning_grid_is_named_by_what_it_runs_on_its_own_seeds(monkeypatch):
    params = json.loads(json.dumps(sweep.PARAMS))
    params["tune"]["grid"] = {"relay_n20_g010_bb_l600": {"stop_nconv": 20, "gamma0": 0.1, "interval": "bb",
                                                         "num_sets": 600}}
    monkeypatch.setattr(sweep, "PARAMS", params)
    kw = sweep.tune_settings()["relay_n20_g010_bb_l600"]
    assert kw == dict(B.RELAY, stop_nconv=20, gamma0=0.1, num_sets=600, gamma_dist_interval=B.RELAY_INTERVALS["bb"])
    params["tune"]["grid"] = {"relay_n20_g010_bb": {"stop_nconv": 20, "gamma0": 0.1, "interval": "bb",
                                                    "set_max_iter": 120}}
    with pytest.raises(SystemExit, match="named relay_n20_g010_bb_i120"):
        sweep.tune_settings()
    for n in B.RELAY_GRID:
        s = B.RELAY_GRID[n]
        assert sweep.tune_name(dict(s, interval=n[-2:])) == n
    # Every seed range of the freeze is apart from every other, task by task.
    starts = sorted(sweep.common.seed_for(r, t, 0) for r in sweep.common.SEED_RANGES
                    for t in json.loads((ROOT / "suite" / "tasks" / "MANIFEST.json").read_text())["tasks"])
    assert all(b - a >= 10_000_000 for a, b in zip(starts, starts[1:]))
    assert sweep.PARAMS["tune"].get("seed_range", "tune") in sweep.common.SEED_RANGES


@pytest.mark.parametrize("name, change, message", [
    ("relay_n10_g010_bb", {"gamma0": 0.104}, "at most two decimals"),
    ("relay_n10_g035_bb", {"gamma0": 0.354}, "at most two decimals"),
    ("relay_n10_g028_bb", {"gamma0": 0.29}, "named relay_n10_g029_bb"),
    ("relay_n10_g010_bb", {"gamma0": "0.1"}, "gamma0 must be a number"),
    ("relay_n10_g010_bb", {"gamma0": float("nan")}, "gamma0 must be a number"),
    ("relay_n10_g010_xx", {"interval": "xx"}, "interval must be one of"),
    ("relay_n10_g010_bb", {"interval": ["bb"]}, "interval must be one of"),
    ("relay_n10_g010_bb", {"stop_nconv": "10"}, "stop_nconv must be a positive integer"),
])
def test_a_setting_its_name_does_not_say_exactly_is_refused(monkeypatch, name, change, message):
    params = json.loads(json.dumps(sweep.PARAMS))
    params["tune"]["grid"] = {name: {"stop_nconv": 10, "gamma0": 0.1, "interval": "bb", **change}}
    monkeypatch.setattr(sweep, "PARAMS", params)
    with pytest.raises(SystemExit, match=message):
        sweep.tune_settings()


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


def test_the_pinned_relay_bp_is_the_setting_the_confirm_stage_judged():
    """The `relaybp` baseline has the settings of the name the tuning picked and the confirm run decoded."""
    import inspect
    import baselines as B
    (name,) = {v for vs in plan.PARAMS["confirm"]["variants"].values() for v in vs}
    kw = inspect.getclosurevars(B.relaybp.make).nonlocals["kw"]
    assert {**B.RELAY, **kw} == {**B.RELAY, **sweep.tune_settings()[name]}


def test_the_confirm_chunks_are_main_run_chunks_the_screen_did_not_use():
    assert set(plan.PARAMS["confirm"]["chunks"]) == set(plan.PARAMS["main"]["chunks"])
    for task, span in plan.PARAMS["confirm"]["chunks"].items():
        start, count = (int(x) for x in span.split(":"))
        assert start == plan.PARAMS["sweep"]["chunks"][task]  # the first held-out chunk: none is skipped
        assert 0 < start + count <= plan.PARAMS["main"]["chunks"][task]
        assert count >= 2 and count % 2 == 0  # the halves that stand for seeds A and B are equal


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
    params["confirm"].update(variants={TASK: ["relay_surface_nconv1"]}, screen_run=None)
    monkeypatch.setattr(plan, "PARAMS", params)
    with pytest.raises(SystemExit, match="no confirm.screen_run"):
        plan.plan("confirm")
    params["confirm"]["screen_run"] = 1
    jobs = plan.plan("confirm")
    # The surface task's 330 held-out chunks per basis run 33 to a job, whatever the variant.
    assert [j["chunks"] for j in jobs if j["basis"] == "X"] == [f"{s}:33" for s in range(20, 350, 33)]


def test_the_confirm_run_covers_each_candidates_held_out_chunks_once_and_times_them_all():
    p = plan.PARAMS["confirm"]
    jobs = plan.plan("confirm")
    assert len(jobs) <= 256 and {j["task"] for j in jobs} == set(p["variants"])
    for task, variants in p["variants"].items():
        track = plan.common.task_pair(task)[0]["track"]
        assert set(variants) <= set(plan.PARAMS["timing"]["decoders"][track])
        start, count = (int(x) for x in p["chunks"][task].split(":"))
        for v in variants:
            for b in ("X", "Z"):
                got = [int(j["chunks"].split(":")[0]) + k for j in jobs
                       if (j["task"], j["variant"], j["basis"]) == (task, v, b)
                       for k in range(int(j["chunks"].split(":")[1]))]
                assert got == list(range(start, start + count)), (task, v, b)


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


@pytest.mark.parametrize("name", ["pymatching_correlated", "ebp_pymatching"])
def test_the_matching_methods_are_screened_on_the_surface_task_only(name):
    assert name in plan.PARAMS["sweep"]["variants"]["surface-memory"]
    for lists in (plan.PARAMS["sweep"]["variants"], plan.PARAMS["timing"]["decoders"]):
        assert name not in lists["qldpc-memory"]


def test_extrinsic_bp_refuses_a_model_that_is_not_graphlike():
    with pytest.raises(ValueError, match="not graphlike"):
        B.ebp_pymatching.compile_decoder_for_dem(dem=stim.DetectorErrorModel("error(0.1) D0 D1 D2 L0"))


@pytest.mark.parametrize("name", ["pymatching_correlated", "ebp_pymatching"])
def test_the_matching_methods_beat_plain_matching_and_keep_the_output_contract(name):
    decoder = getattr(B, name)
    circuit = stim.Circuit.generated("surface_code:rotated_memory_x", distance=5, rounds=5,
                                     after_clifford_depolarization=0.008, before_measure_flip_probability=0.008,
                                     after_reset_flip_probability=0.008, before_round_data_depolarization=0.008)
    dem = circuit.detector_error_model(decompose_errors=True)
    dets, obs = circuit.compile_detector_sampler(seed=7).sample(20_000, separate_observables=True, bit_packed=True)

    def run(decoder, d):
        return decoder.compile_decoder_for_dem(dem=dem).decode_shots_bit_packed(bit_packed_detection_event_data=d)

    pred = run(decoder, dets)
    assert pred.dtype == np.uint8 and pred.shape == obs.shape
    assert run(decoder, dets[:0]).shape == (0, obs.shape[1])
    order = np.random.default_rng(0).permutation(len(dets))
    assert np.array_equal(run(decoder, dets[order]), pred[order])
    plain = run(B.pymatching, dets)
    assert np.any(pred != obs, axis=1).sum() < np.any(plain != obs, axis=1).sum()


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
])
def test_verdicts_separate_ruled_out_from_cannot_tell(monkeypatch, red, ci, ratio, stage, want):
    monkeypatch.setattr(sweep, "BAR", 0.05)
    assert sweep.verdict({"reduction": red, "reduction_ci95": ci}, ratio, stage) == want


@pytest.mark.parametrize("met, ratio, want", [
    (True, 0.6, "pin"), (True, None, "pin if timed"), (True, 12.0, "over cap"), (False, 0.6, "not confirmed"),
])
def test_the_confirm_verdict_follows_the_record_rule_and_not_the_interval(met, ratio, want):
    r = {"reduction": 0.06, "reduction_ci95": [0.02, 0.10], "record_rule": {"met": met}}
    assert sweep.verdict(r, ratio, "confirm") == want


def counts(wins, losses, both=1000):
    """The paired_reduction of a variant with these paired counts."""
    v = np.repeat([False, True, True], [wins, losses, both])
    b = np.repeat([True, False, True], [wins, losses, both])
    return sweep.paired_reduction(v, b)


@pytest.mark.parametrize("a, b, met", [
    ((400, 300), (400, 300), True),
    ((400, 330), (400, 300), False),  # seed A: a 5% cut, but p = 0.0053 is above 0.0025
    ((370, 308), (400, 340), False),  # seed A: 4.5%, whatever seed B shows
    ((400, 300), (400, 370), False),  # seed B: p = 0.15 is above 0.05
    ((2400, 2170, 2150), (2400, 2230, 4000), False),  # both tests reject, but the pooled cut is below 5%
])
def test_the_record_rule_needs_all_three_conditions(a, b, met):
    r = sweep.record_rule(counts(*a), counts(*b), sweep.rules.of("0.1.0"), 0.0025)
    assert r["met"] is met, (r["seed_a"]["p"], r["seed_a"]["reduction"], r["seed_b"]["p"], r["reduction_pooled"])


@pytest.mark.parametrize("a, b, met", [
    ((370, 308), (400, 300), True),  # seed A: 4.5% is enough, and so is p = 0.0095
    ((2400, 2170, 2150), (2400, 2230, 4000), True),  # the pooled cut is 3.6%
    ((2400, 2230, 4000), (2400, 2230, 4000), False),  # 2.7% pooled, though both tests reject
    ((400, 345), (400, 300), False),  # seed A: p = 0.024
    ((400, 300), (400, 370), False),
])
def test_from_0_3_the_bar_is_3_percent_and_on_both_halves_pooled_only(a, b, met):
    r = sweep.record_rule(counts(*a), counts(*b), sweep.rules.of("0.3.0"), 0.0125, bases={"X": (1, 1)})
    assert r["met"] is met, (r["seed_a"]["p"], r["seed_a"]["reduction"], r["seed_b"]["p"], r["reduction_pooled"])


def test_the_confirm_level_follows_the_suite_version():
    live = json.loads((sweep.common.ROOT / "suite" / "suite.json").read_text())
    for version, level in (("0.1.0", 0.01 / 4), ("0.2.0", 0.01 / 4), ("0.3.0", 0.05 / 7)):
        assert sweep.level_a(sweep.rules.of(version), dict(live, version=version)) == level


@pytest.mark.parametrize("bases, margin, met", [
    ({"X": (900, 1100), "Z": (1100, 1100)}, 0.05, True),
    ({"X": (800, 1100), "Z": (1200, 1100)}, 0.05, False),  # 9% worse in Z
    ({"X": (800, 1100), "Z": (1200, 1100)}, None, True),  # before suite version 0.2
])
def test_the_record_rule_also_reads_each_basis_from_0_2(bases, margin, met):
    r = sweep.record_rule(counts(400, 300), counts(400, 300), sweep.rules.of("0.1.0" if margin is None else "0.2.0"), 0.0025, bases=bases)
    assert r["met"] is met and ("per_basis" in r) is (margin is not None)


def test_a_confirm_with_missing_chunks_is_never_pinned():
    r = {"reduction": 0.20, "reduction_ci95": [0.10, 0.30], "record_rule": {"met": True}}
    assert sweep.verdict(r, 0.6, "confirm", complete=False) == "incomplete"
    assert sweep.verdict(r, None, "confirm", complete=False) == "incomplete"
    assert sweep.verdict({"reduction": 0.0, "reduction_ci95": [-0.1, 0.04], "record_rule": {"met": False}}, 0.6,
                         "confirm", complete=False) \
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
    params["sweep"].pop("run_only", None)
    params["sweep"]["over_cap_by_timing"] = {}
    params["confirm"]["variants"] = {TASK: ["relay_surface_nconv1"]}
    params["tune"]["chunks"] = {TASK: 2}
    params["tune"]["groups"] = {"n1": "relay_n1_", "n5": "relay_n5_"}
    params["tune"].pop("grid", None)  # baselines.RELAY_GRID, as tune-1 ran it
    params["tune"].pop("seed_range", None)
    monkeypatch.setattr(sweep, "PARAMS", params)
    monkeypatch.setattr(sweep.common, "ranked_task_names", lambda: [TASK])
    return mini


def screen(src, out, variants=("relay_surface_nconv1", "bplsd_cs7"), chunks="0:2", stage="screen"):
    for b in ("X", "Z"):
        for v in variants:
            sweep.main(["run", "--stage", stage, "--task", TASK, "--basis", b, "--variant", v, "--chunks", chunks,
                        "--source", str(src), "--out", str(out), "--workers", "2"])


@needs_suite
def test_a_screen_of_no_variant_still_names_the_best_pinned_baseline(pinned, tmp_path):
    sweep.PARAMS["sweep"]["run_only"] = {"qldpc-memory": ["bposd_cs7"]}
    sweep.main(["derive", "--stage", "screen", "--out", str(tmp_path), "--source", str(pinned)])
    entry = json.loads((tmp_path / "screen-summary.json").read_text())["tasks"][TASK]
    assert entry["best_pinned"] in entry["pinned"] and entry["variants"] == {}


@needs_suite
def test_screen_then_confirm_on_held_out_chunks(pinned, tmp_path, monkeypatch):
    out = tmp_path / "out"
    screen(pinned, out)
    sweep.main(["derive", "--stage", "screen", "--out", str(out), "--source", str(pinned)])
    s = json.loads((out / "screen-summary.json").read_text())
    entry = s["tasks"][TASK]
    assert entry["best_pinned"] in entry["pinned"] and set(entry["variants"]) == {"relay_surface_nconv1", "bplsd_cs7"}
    assert all(v["shots"] == 160 and v["missing_chunks"] == {} for v in entry["variants"].values())
    assert all(v["verdict"].endswith("(untimed)") or v["verdict"] == "over cap" for v in entry["variants"].values())
    screen(pinned, out, variants=("relay_surface_nconv1",), chunks="2:1", stage="confirm")
    monkeypatch.setattr(sweep.common, "suite", lambda s=dict(sweep.common.suite(), version="0.1.0"): s)
    sweep.main(["derive", "--stage", "confirm", "--out", str(out), "--source", str(pinned),
                "--screen", str(out / "screen-summary.json")])
    c = json.loads((out / "confirm-summary.json").read_text())["tasks"][TASK]
    v = c["variants"]["relay_surface_nconv1"]
    assert c["best_pinned"] == entry["best_pinned"] and v["shots"] == 80
    for key in ("failures", "baseline_failures", "wins", "losses"):  # the two halves are the held-out shots
        assert v["record_rule"]["seed_a"][key] + v["record_rule"]["seed_b"][key] == v[key]
    assert "per_basis" not in v["record_rule"]
    # The same receipts under suite version 0.2: each basis is read too, and the two make up the total.
    monkeypatch.setattr(sweep.common, "suite", lambda s=dict(sweep.common.suite(), version="0.2.0"): s)
    sweep.main(["derive", "--stage", "confirm", "--out", str(out), "--source", str(pinned),
                "--screen", str(out / "screen-summary.json")])
    v = json.loads((out / "confirm-summary.json").read_text())["tasks"][TASK]["variants"]["relay_surface_nconv1"]
    b = v["record_rule"]["per_basis"]["bases"]
    assert set(b) == {"X", "Z"} and sum(x["claimant_failures"] for x in b.values()) == v["failures"]
    assert sum(x["leader_failures"] for x in b.values()) == v["baseline_failures"]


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
def test_a_chunk_sampled_differently_across_groups_is_left_out_and_blocks_the_pick(pinned, tmp_path):
    out = tmp_path / "out"
    tune(out)
    shard = next((out / "shards").glob(f"tune-{TASK}-x-*n5*.json"))
    r = json.loads(shard.read_text())
    r["chunks"][0]["dets_sha256"] = "0" * 64
    shard.write_text(json.dumps(r))
    s = derive_tune(out)
    assert s["chunks_with_different_shots_across_groups"] == [f"{TASK}-x-p0.002:0"] and s["shots"] == 120
    assert s["pick"] is None


@needs_suite
@pytest.mark.parametrize("field, change", [
    ("seed range", lambda r: r.update(seed_range="tune2")),
    ("seed range", lambda r: r.pop("seed_range")),
    ("settings of relay_n5_g065_sf", lambda r: r["settings"]["relay_n5_g065_sf"].update(gamma0=0.99)),
    ("settings of relay_n5_g065_sf", lambda r: r.pop("settings")),
    ("sampled from its seed", lambda r: r["chunks"][1].update(seed=1)),
])
def test_a_tune_receipt_of_another_run_is_refused(pinned, tmp_path, field, change):
    out = tmp_path / "out"
    tune(out, {"n5": "relay_n5_g065_sf"})
    shard = next((out / "shards").glob("tune-*.json"))
    r = json.loads(shard.read_text())
    change(r)
    shard.write_text(json.dumps(r))
    with pytest.raises(SystemExit, match=field):
        derive_tune(out)


@needs_suite
def test_a_grid_from_params_runs_in_chunk_shards_and_a_lost_shard_blocks_the_pick(pinned, tmp_path, monkeypatch):
    # Under spawn a worker imports sweep afresh and sees the committed params.json, not this grid.
    monkeypatch.setattr(sweep, "mp", multiprocessing.get_context("spawn"))
    sweep.PARAMS["tune"].update(seed_range="tune2", groups={"all": "relay_"}, grid={
        "relay_n1_g065_sf": {"stop_nconv": 1, "gamma0": 0.65, "interval": "sf"},
        "relay_n1_g065_sf_i30": {"stop_nconv": 1, "gamma0": 0.65, "interval": "sf", "set_max_iter": 30}})
    out = tmp_path / "out"
    for b in ("X", "Z"):
        for c in ("0:1", "1:1"):
            sweep.main(["tune", "--task", TASK, "--basis", b, "--group", "all", "--chunks", c, "--chunk", "40",
                        "--names", "relay_n1_g065_sf,relay_n1_g065_sf_i30", "--out", str(out), "--workers", "2"])
    r = json.loads(next((out / "shards").glob(f"tune-{TASK}-x-*c00000-00000.json")).read_text())
    assert r["seed_range"] == "tune2" and r["chunks"][0]["seed"] == sweep.common.seed_for("tune2", r["task_id"], 0)
    assert r["settings"]["relay_n1_g065_sf_i30"]["set_max_iter"] == 30
    s = derive_tune(out)
    assert s["shots"] == 160 and s["pick"] in ("relay_n1_g065_sf", "relay_n1_g065_sf_i30") and not s["chunks_not_run"]
    next((out / "shards").glob(f"tune-{TASK}-z-*c00001-00001.json")).unlink()
    s = derive_tune(out)
    assert s["chunks_not_run"] == [f"{TASK}-z-p0.002:1"] and s["shots"] == 120 and s["pick"] is None
    assert s["failures"]["relay_n1_g065_sf"] <= 120  # the counts on the chunks left are still reported


@needs_suite
def test_a_pick_only_the_grid_has_can_be_confirmed_under_spawn(pinned, tmp_path, monkeypatch):
    name = "relay_n1_g065_sf_l20"
    sweep.PARAMS["tune"]["grid"] = {name: {"stop_nconv": 1, "gamma0": 0.65, "interval": "sf", "num_sets": 20}}
    monkeypatch.setattr(sweep, "mp", multiprocessing.get_context("spawn"))
    screen(pinned, tmp_path, variants=(name,), chunks="2:1", stage="confirm")
    r = json.loads(next((tmp_path / "shards").glob(f"confirm-{TASK}-x-*.json")).read_text())
    assert r["variant"] == name and r["settings"]["num_sets"] == 20 and r["chunks"][0]["shots"] == 40
