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


def test_merge_refuses_a_chunk_decoded_twice(tmp_path):
    receipt(tmp_path, "X", 1000, {"bplsd0": [0] * 8}, {"bplsd0": 1.0})
    f = tmp_path / "shards" / "X-1000.json"
    f.with_name("again.json").write_text(f.read_text())
    with pytest.raises(SystemExit, match="twice"):
        scout.merge(tmp_path)
