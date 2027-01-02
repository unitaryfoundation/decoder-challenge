"""freeze/scout.py: the plan of the v0.2 scouting runs, and how its receipts are pooled."""

import contextlib
import json
import pathlib
import sys

import numpy as np
import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "freeze"))
sys.path.insert(0, str(ROOT / "evaluator"))
import common  # noqa: E402
import scout  # noqa: E402


def test_the_pilot_covers_every_code_rate_and_basis_once():
    jobs = scout.plan("pilot")
    cells = {(j["code"], j["p"], j["basis"]) for j in jobs}
    assert len(cells) == len(jobs) == sum(2 * len(c["rates"]) for c in scout.CONFIG["codes"].values()) <= 256


def test_the_scout_plan_covers_every_chunk_of_the_rates_the_config_picks(monkeypatch):
    monkeypatch.setitem(scout.CONFIG["scout"], "rates", {c: [] for c in scout.CONFIG["codes"]} | {"90-4-9": [0.004]})
    s, got = scout.CONFIG["scout"], []
    for j in scout.plan("scout"):
        first, count = map(int, j["chunks"].split(":"))
        assert (j["code"], j["p"]) == ("90-4-9", 0.004)
        got += [(j["basis"], i) for i in range(first, first + count)]
    assert sorted(got) == [(b, i) for b in "XZ" for i in range(s["chunks"])]


def test_the_config_is_consistent():
    c = scout.CONFIG
    assert set(c["scout"]["rates"]) == set(c["codes"])
    assert {c["reference"], c["pilot"]["decoder"]} <= set(c["decoders"]) and c["seed_range"] in common.SEED_RANGES
    assert len(set(common.SEED_RANGES.values())) == len(common.SEED_RANGES)
    # The stages' chunks never overlap, so a rate chosen from the pilot is scouted on fresh shots.
    assert c["pilot"]["chunks"] <= scout.FIRST_CHUNK["scout"]
    # The codes scouted for v0.2 were not in v0.1. Four of them are tasks now.
    first = json.loads((ROOT / "tests" / "data" / "suite-0.1.0.json").read_text())["tasks"]
    suite_ids = {t["id"].rsplit("-", 2)[0] for t in first}
    assert not suite_ids & {f"qldpc-memory.{x}" for x in c["codes"]}
    for name in c["decoders"]:
        assert scout.decoder(name) is not None


def receipt(out, basis, chunk, fails, secs):
    tid = scout.task("90-4-9", basis, 0.004)["id"]
    d = out / "scout" / tid
    d.mkdir(parents=True, exist_ok=True)
    (out / "shards").mkdir(exist_ok=True)
    dec = {}
    for n, f in fails.items():
        np.save(d / f"fail-{n}-{chunk:05d}.npy", np.packbits(np.array(f, dtype=bool), bitorder="little"))
        np.save(d / f"seconds-{n}-{chunk:05d}.npy", np.full(8, secs[n]))
        dec[n] = {"shots": 8, "failures": sum(f)}
    (out / "shards" / f"{basis}-{chunk}.json").write_text(json.dumps(
        {"stage": "scout", "code": "90-4-9", "p": 0.004, "basis": basis, "task_id": tid,
         "chunks": [{"chunk": chunk, "decoders": dec}]}))


def test_merge_pools_the_bases_and_compares_shot_by_shot(tmp_path):
    secs = {"bplsd0": 1.0, "relay_nconv1": 0.5}
    receipt(tmp_path, "X", 1000, {"bplsd0": [1, 1, 0, 0, 0, 0, 0, 0], "relay_nconv1": [1, 0, 0, 0, 0, 0, 0, 0]}, secs)
    receipt(tmp_path, "Z", 1000, {"bplsd0": [0, 0, 1, 0, 0, 0, 0, 0], "relay_nconv1": [0, 0, 0, 1, 0, 0, 0, 0]}, secs)
    scout.merge(tmp_path)
    row, = json.loads((tmp_path / "scout-summary.json").read_text())["rows"]
    assert [row["decoders"][n]["failures"] for n in secs] == [3, 2] and row["decoders"]["bplsd0"]["shots"] == 16
    assert row["leader"] == "relay_nconv1" and row["discordance"] == {"bplsd0": 1.5}
    assert row["decoders"]["relay_nconv1"]["time_ratio"] == 0.5
    assert row["shots_per_basis_in_shard"] == {"1x": 4500, "10x": 450}


def test_one_slow_runner_does_not_set_the_shards_shots(tmp_path):
    for chunk, seconds in ((1000, 1.0), (1001, 1.0), (1002, 10.0)):
        receipt(tmp_path, "X", chunk, {"bplsd0": [0] * 8}, {"bplsd0": seconds})
    scout.merge(tmp_path)
    row, = json.loads((tmp_path / "scout-summary.json").read_text())["rows"]
    assert row["reference_seconds_per_shot"] == 1.0 and row["shots_per_basis_in_shard"] == {"1x": 4500, "10x": 450}
    assert row["decoders"]["bplsd0"]["seconds_per_shot"] == 4.0  # the mean still says what ran


def test_merge_refuses_a_chunk_decoded_twice(tmp_path):
    receipt(tmp_path, "X", 1000, {"bplsd0": [0] * 8}, {"bplsd0": 1.0})
    f = tmp_path / "shards" / "X-1000.json"
    f.with_name("again.json").write_text(f.read_text())
    with pytest.raises(SystemExit, match="twice"):
        scout.merge(tmp_path)


# ---------------------------------------------------------------- tuning on the new ranked codes (issue #215)

RANKED = ROOT / "freeze" / "scout_ranked.json"


@pytest.fixture
def ranked(monkeypatch):
    """scout.CONFIG as `--config freeze/scout_ranked.json` leaves it, and scout.json's again afterwards."""
    default = dict(scout.CONFIG)
    scout.CONFIG.clear()
    scout.CONFIG.update(json.loads(RANKED.read_text()))
    yield scout.CONFIG
    scout.CONFIG.clear()
    scout.CONFIG.update(default)


def test_the_ranked_config_ran_the_tasks_of_v0_2(ranked):
    """The rates, codes and redundancy are the suite's, so what was tuned is what is ranked. [[90,4,9]] is
    the exception: it was tuned at p = 0.004 and is ranked at 0.0045, where its record was timed again (issue #285)."""
    # The color code is tuned from its own config (issue #181), so only this config's codes are compared.
    tasks = {t["id"]: t for t in json.loads((ROOT / "suite" / "suite.json").read_text())["tasks"]
             if t["code"] in ranked["codes"]}
    assert len(tasks) == 2 * len(ranked["codes"])
    for stage in ("scout", "timing"):
        cells = {(j["code"], j["p"]) for j in scout.plan(stage)}
        assert ("90-4-9", 0.004) in cells
        cells = cells - {("90-4-9", 0.004)} | {("90-4-9", 0.0045)}
        assert cells == {(t["code"], t["p"]) for t in tasks.values()}
        for code, p in cells:
            for basis in "XZ":
                t = scout.task(code, basis, p)
                ranked_task = {k: v for k, v in tasks[t["id"]].items() if k not in ("time_categories", "version")}  # not the circuit's
                assert {**t, "role": "scored"} == ranked_task
    assert ranked["seed_range"] == "v02_tune" != json.loads((ROOT / "freeze" / "scout.json").read_text())["seed_range"]


def test_every_setting_has_the_name_of_what_it_runs(ranked):
    import baselines
    for name, target in ranked["decoders"].items():
        resolved, settings = scout.resolve(name)
        assert scout.decoder(name) is not None
        if isinstance(target, dict):  # its name says its settings
            assert resolved == name and set(settings) == set(baselines.RELAY)
    assert scout.resolve("relay_n30_g010_bb")[0] == "relaybp" and scout.resolve("relay_n1_g035_bb")[1] is None
    ranked["decoders"]["relay_n7_g010_bb"] = {"stop_nconv": 8, "gamma0": 0.1, "interval": "bb"}
    with pytest.raises(SystemExit, match="are named relay_n8_g010_bb"):
        scout.resolve("relay_n7_g010_bb")


def test_a_stage_gives_each_code_its_own_decoders_with_the_reference_first(ranked):
    listed = ranked["scout"]["decoders"].pop("102-8-6")
    assert scout.names("scout", "102-8-6") == list(ranked["decoders"])  # no list: every one
    ranked["scout"]["decoders"]["102-8-6"] = listed
    assert scout.names("scout", "102-8-6") == ["bplsd0", *listed]
    only = scout.names("scout", "104-30-8")
    assert only[0] == "bplsd0" and "relay_n30_g010_bb" in only and "relay_n50_g010_bb" not in only
    ranked["confirm"]["decoders"]["90-4-9"] = ["relay_n9_g010_bb"]
    with pytest.raises(SystemExit, match="not under decoders"):
        scout.names("confirm", "90-4-9")


def test_the_confirm_stage_plans_nothing_before_the_picks_and_fresh_shots_after(ranked, capsys):
    ranked["confirm"].update(rates={}, decoders={})
    assert scout.plan("confirm") == []
    ranked["confirm"]["rates"] = {"90-4-9": [0.004]}
    s = ranked["confirm"]
    assert {(j["code"], j["p"], j["basis"]) for j in scout.plan("confirm")} == {("90-4-9", 0.004, b) for b in "XZ"}
    first = scout.FIRST_CHUNK
    assert first["pilot"] < first["scout"] and first["scout"] + ranked["scout"]["chunks"] <= first["confirm"]
    assert s["chunks"] % s["chunks_per_job"] == 0


def test_timing_builds_the_pair_and_uses_the_freezes_container_timing(ranked, monkeypatch, tmp_path):
    import build
    import timing
    calls = {}
    monkeypatch.setattr(build, "build", lambda board, tasks: calls.update(built=[t["id"] for t in tasks]))
    monkeypatch.setattr(timing, "measure", lambda name, tasks, settings, out, **kw: calls.update(
        name=name, settings=settings, **kw))
    ranked["timing"]["decoders"]["90-4-9"] = ["relay_n5_g010_bb_l30"]
    scout.main(["--config", str(RANKED), "plan", "timing"])  # reads the file again
    ranked["timing"]["decoders"]["90-4-9"] = ["relay_n5_g010_bb_l30"]
    scout.run_timing("90-4-9", 0.004, 3, None, tmp_path)
    assert calls["built"] == ["qldpc-memory.90-4-9-x-p0.004", "qldpc-memory.90-4-9-z-p0.004"]
    assert calls["name"] == "qldpc-memory.90-4-9" and calls["tag"] == "r3"
    assert calls["settings"]["bplsd"] is None and calls["settings"]["relay_n5_g010_bb_l30"]["num_sets"] == 30
    with pytest.raises(SystemExit, match="not in the timing plan"):
        scout.run_timing("90-4-9", 0.005, 0, None, tmp_path)


def test_the_v01_config_times_the_proposed_1x_records_on_the_tasks_of_the_suite(ranked):
    """Issue #240: only the timing stage, on the circuits v0.1 ranks, with each qLDPC task's proposed record."""
    import baselines
    path = ROOT / "freeze" / "scout_v01.json"
    ranked.clear()
    ranked.update(json.loads(path.read_text()))
    pinned = json.loads((ROOT / "suite" / "tasks" / "MANIFEST.json").read_text())["tasks"]
    first = json.loads((ROOT / "board" / "leaders.json").read_text())["leaders"]
    assert not any(scout.plan(s) for s in scout.FIRST_CHUNK)
    cells = {(j["code"], j["p"]) for j in scout.plan("timing")}
    assert {c for c, _ in cells} == {t["code"] for t in json.loads(
        (ROOT / "tests" / "data" / "suite-0.1.0.json").read_text())["tasks"]
                                     if t["role"] == "scored" and t["track"] == "qldpc-memory"}
    for code, p in cells:
        for basis in "XZ":
            t = scout.task(code, basis, p)
            assert t["redundancy"] == pinned[t["id"]]["emlint"]["context"]["expected_redundancy"]
        timed = {scout.resolve(n)[0] for n in scout.names("timing", code)}
        assert {"bplsd", "relay_nconv5", first[f"qldpc-memory.{code}.1x|initial"]["decoder"].split(":")[1]} <= timed
    # Two names of one setting: the tuning's results on relay_n5_g035_bb are relay_nconv5's.
    assert baselines.RELAY_GRID["relay_n5_g035_bb"] == dict(baselines.RELAY, stop_nconv=5)


# ---------------------------------------------------------------- timing the candidates of v0.3

V03 = {"erasure.49-1-7": {0.02}, "erasure.30-4-6": {0.01}, "si1000.30-4-6": {0.0025}, "noncss-memory.108-12-6": {0.0035},
       "biased.48-4-7": {0.003},
       "transversal-cnot.50-2-5": {0.003}, "qldpc-memory.72-12-6": {0.003}, "qldpc-memory.102-8-6": {0.003},
       "qldpc-memory.144-12-12": {0.003}, "qldpc-memory.150-30-10": {0.002}, "qldpc-memory.150-30-8": {0.0025},
       "xzzx-memory.49-1-7": {0.007},
       "surface-memory.49-1-7": {0.0015, 0.0012},
       "surface-memory.25-1-5": {0.001}}


V03_LONGER = {k: V03[k] for k in ("erasure.30-4-6", "si1000.30-4-6", "noncss-memory.108-12-6", "biased.48-4-7")}


def load_v03(name):
    scout.CONFIG.clear()
    scout.CONFIG.update(json.loads((ROOT / "freeze" / f"{name}.json").read_text()))


@pytest.mark.parametrize("name, tasks", [("scout_v03", V03), ("scout_v03_90-4-9", {"qldpc-memory.90-4-9": {0.0045}}),
                                         ("scout_v03_longer", V03_LONGER),
                                         ("scout_v03_112-6-8", {"qldpc-memory.112-6-8": {0.004}})])
def test_the_v03_configs_time_every_candidate_five_times(ranked, name, tasks):
    load_v03(name)
    assert not any(scout.plan(s) for s in scout.FIRST_CHUNK)
    jobs = scout.plan("timing")
    assert sorted((j["code"], j["p"], j["repeat"]) for j in jobs) == sorted(
        (c, p, r) for c, ps in tasks.items() for p in ps for r in range(5))
    assert set(ranked["codes"]) == set(ranked["timing"]["decoders"]) == set(tasks)
    for code, ps in tasks.items():
        assert scout.names("timing", code)[0] == "bplsd0"
        assert all(scout.decoder(n) is not None for n in scout.names("timing", code))
        assert {scout.task(code, b, p)["id"] for b in scout.bases(code) for p in ps} == {
            f"{code}-{b.lower()}-p{p}" for b in scout.bases(code) for p in ps}


def test_the_longer_searches_are_timed_on_the_same_tasks_with_fixed_shots(ranked, monkeypatch):
    load_v03("scout_v03")
    before = json.loads(json.dumps(ranked["codes"]))
    load_v03("scout_v03_longer")
    for code, ps in V03_LONGER.items():
        assert ranked["codes"][code] == before[code]
        call = measured(monkeypatch, code, *ps, 0)
        assert set(call["fixed_shots"]) == set(call["settings"]) == {"bplsd", "relay_n3_g035_bb", "relay_nconv5"}


def test_the_v03_tasks_that_are_reported_today_are_built_the_same_way(ranked):
    """Their noise, generators and lint settings are suite/reported.json's, so what is timed is what was scouted. The
    non-CSS code alone is timed at a higher rate than the one reported today (issue #280)."""
    import importlib.util
    import reported
    spec = importlib.util.spec_from_file_location("suite_build", ROOT / "suite" / "build.py")  # not site/build.py
    build = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(build)
    load_v03("scout_v03")
    entries = {e["name"]: e for e in json.loads((ROOT / "suite" / "reported.json").read_text())["tasks"]}
    shared = set(V03) & set(entries)
    assert shared == {"erasure.49-1-7", "si1000.30-4-6", "noncss-memory.108-12-6", "biased.48-4-7", "transversal-cnot.50-2-5"}
    for name in shared:
        want = {t["id"]: t for t in reported.tasks(entries[name])}
        got = {t["id"]: t for t in (scout.task(name, b, p) for b in scout.bases(name) for p in V03[name])}
        if name == "noncss-memory.108-12-6":
            assert entries[name]["p"] == 0.003
            want = {tid.replace("p0.003", "p0.0035"): {**t, "p": 0.0035} for tid, t in want.items()}
        assert set(got) == set(want)
        for tid, t in got.items():
            build.check_task(t)
            assert build.lint_settings(t) == build.lint_settings(want[tid])
            assert [t.get(k) for k in ("track", "code", "basis", "p", "noise", "source", "dem_options")] == [
                want[tid].get(k) for k in ("track", "code", "basis", "p", "noise", "source", "dem_options")]


def measured(monkeypatch, code, p, repeat):
    import build
    import timing
    calls = {}
    monkeypatch.setattr(build, "build", lambda board, tasks: calls.update(built=[t["id"] for t in tasks]))
    monkeypatch.setattr(timing, "measure", lambda name, tasks, settings, out, **kw: calls.update(
        name=name, settings=settings, **kw))
    scout.run_timing(code, p, repeat, None, None)
    return calls


def test_two_rates_of_one_task_have_receipts_of_their_own_and_a_repeat_its_own_shots(ranked, monkeypatch):
    load_v03("scout_v03")
    calls = [measured(monkeypatch, "surface-memory.49-1-7", p, r) for p in (0.0015, 0.0012) for r in (0, 1)]
    assert [(c["name"], c["tag"], c["chunk"]) for c in calls] == [
        ("surface-memory.49-1-7-p0.0015", "r0", 0), ("surface-memory.49-1-7-p0.0015", "r1", 1),
        ("surface-memory.49-1-7-p0.0012", "r0", 0), ("surface-memory.49-1-7-p0.0012", "r1", 1)]
    one_basis = measured(monkeypatch, "biased.48-4-7", 0.003, 0)
    assert one_basis["built"] == ["biased.48-4-7-x-p0.003"] and one_basis["name"] == "biased.48-4-7"


def test_a_slow_decoder_gets_the_shots_the_config_fixes(ranked, monkeypatch):
    load_v03("scout_v03")
    assert measured(monkeypatch, "qldpc-memory.144-12-12", 0.003, 0)["fixed_shots"] == {"bplsd": 20}
    assert measured(monkeypatch, "qldpc-memory.72-12-6", 0.003, 0)["fixed_shots"] == {}
    load_v03("scout_v03_90-4-9")
    calls = measured(monkeypatch, "qldpc-memory.90-4-9", 0.0045, 0)
    assert set(calls["fixed_shots"]) == set(calls["settings"])  # every decoder there
    ranked["timing"]["shots_per_basis"]["qldpc-memory.90-4-9"]["relaybp"] = 40
    with pytest.raises(SystemExit, match="does not time"):
        measured(monkeypatch, "qldpc-memory.90-4-9", 0.0045, 0)


@pytest.mark.parametrize("bases", ["XZ", "X"])
@pytest.mark.parametrize("shots", [None, 20])
def test_the_time_per_shot_counts_the_bases_that_ran(monkeypatch, bases, shots):
    """A decoder that takes 2 s a shot after 5 s of start-up, on one basis or two, with a probe or without."""
    import timing
    runs = []

    def run_once(tasks, decoder, n, image, wd, label, timeout_s, sub, chunk):
        runs.append((label, n, chunk))
        return {"wall_seconds": 5 + 2 * n * len(tasks), "failures": {t["basis"].lower(): n // 10 for t in tasks}}
    monkeypatch.setattr(timing, "run_once", run_once)
    monkeypatch.setattr(timing.sandbox, "work_dir", lambda image, dir: contextlib.nullcontext("unused"))
    r = timing.time_decoder([{"basis": b} for b in bases], "bplsd", None, "image", 2000, 20_000, 60, chunk=3, shots=shots)
    n = shots or 1000 // len(bases)
    assert runs == [("zero", 0, 3), *([] if shots else [("probe", 50, 3)]), ("main", n, 3)]
    assert r["seconds_per_shot"] == 2 and r["lfr_pooled"] == 0.1 and (r["probe"] is None) == bool(shots)


def test_the_workflow_offers_every_stage_and_the_configs_it_checks():
    text = (ROOT / ".github" / "workflows" / "scout.yml").read_text()
    assert f"options: [{', '.join(scout.STAGES)}]" in text and f"in {'|'.join(scout.STAGES)})" in text
    for name in ("scout", "scout_ranked", "scout_color", "scout_v01", "scout_v03", "scout_v03_90-4-9", "scout_v03_longer",
                 "scout_v03_112-6-8"):
        assert (ROOT / "freeze" / f"{name}.json").is_file()
    assert "options: [scout, scout_ranked, scout_color, scout_v01, scout_v03, scout_v03_90-4-9, scout_v03_longer, scout_v03_112-6-8]" in text
    assert "in scout|scout_ranked|scout_color|scout_v01|scout_v03|scout_v03_90-4-9|scout_v03_longer|scout_v03_112-6-8)" in text
    assert "      max-parallel: 10\n" in text and "max-parallel: 20" not in text
