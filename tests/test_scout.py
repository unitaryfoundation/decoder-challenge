"""freeze/scout.py: the plan of the v0.2 scouting runs, and how its receipts are pooled."""

import json
import pathlib
import sys

import numpy as np
import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "freeze"))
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
    suite_ids = {t["id"].rsplit("-", 2)[0] for t in common.suite()["tasks"]}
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


def test_the_ranked_config_runs_the_next_versions_tasks(ranked):
    """The rates, codes and redundancy are suite/next.json's, so what is tuned is what will be ranked."""
    # The color code is tuned from its own config (issue #181), so only this config's codes are compared.
    tasks = {t["id"]: t for t in json.loads((ROOT / "suite" / "next.json").read_text())["tasks"]
             if t["code"] in ranked["codes"]}
    assert len(tasks) == 2 * len(ranked["codes"])
    for stage in ("scout", "timing"):
        cells = {(j["code"], j["p"]) for j in scout.plan(stage)}
        assert cells == {(t["code"], t["p"]) for t in tasks.values()}
        for code, p in cells:
            for basis in "XZ":
                t = scout.task(code, basis, p)
                ranked_task = {k: v for k, v in tasks[t["id"]].items() if k != "time_categories"}  # not the circuit's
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


def test_the_workflow_offers_every_stage_and_the_configs_it_checks():
    text = (ROOT / ".github" / "workflows" / "scout.yml").read_text()
    assert f"options: [{', '.join(scout.STAGES)}]" in text and f"in {'|'.join(scout.STAGES)})" in text
    for name in ("scout", "scout_ranked", "scout_color"):
        assert (ROOT / "freeze" / f"{name}.json").is_file()
    assert "options: [scout, scout_ranked, scout_color]" in text and "in scout|scout_ranked|scout_color)" in text
