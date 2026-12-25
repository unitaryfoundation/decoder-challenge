"""suite/next.json: the ranked tasks that wait for the next suite version (issues #215 and #218)."""

import importlib.util
import json
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "baselines"))
# Loaded by path: site/build.py is also imported as "build" by the site tests.
_spec = importlib.util.spec_from_file_location("suite_build", ROOT / "suite" / "build.py")
build = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(build)

NEXT = json.loads((ROOT / "suite" / "next.json").read_text())
SUITE = json.loads((ROOT / "suite" / "suite.json").read_text())
MANIFEST = ROOT / "suite" / "NEXT_MANIFEST.json"
PINNED = json.loads(MANIFEST.read_text())
NAMES = {t["id"].rsplit("-", 2)[0] for t in NEXT["tasks"]}


def test_the_manifest_pins_exactly_the_tasks_from_the_suites_source():
    assert set(PINNED["tasks"]) == {t["id"] for t in NEXT["tasks"]}
    assert PINNED["source"] == SUITE["source"]
    assert MANIFEST.read_text() == build.one_line_per_task(PINNED)


def test_every_circuit_and_model_passes_emlint_with_the_tasks_own_redundancy():
    for t in NEXT["tasks"]:
        build.check_task(t)
        e = PINNED["tasks"][t["id"]]
        assert e["emlint"]["context"] == build.lint_settings(t)["context"]
        assert e["emlint"]["context"]["expected_redundancy"] == t["redundancy"]
        assert e["observables"] == int(t["code"].split("-")[1])
        outcomes = {**e["emlint"]["circuit"], **e["emlint"]["dem"], **e["emlint_provisional"]}
        assert set(outcomes.values()) == {"pass"}, t["id"]


def test_the_tasks_can_move_into_the_suite_as_they_are():
    """Both bases of each code, under ids that say the code, basis and rate, and nothing already used elsewhere."""
    for t in NEXT["tasks"]:
        assert t["id"] == f"{t['track']}.{t['code']}-{t['basis'].lower()}-p{t['p']}" and t["role"] == "scored"
    assert len(NEXT["tasks"]) == 2 * len(NAMES)
    assert {(t["code"], t["basis"]) for t in NEXT["tasks"]} == {(n.split(".")[1], b) for n in NAMES for b in "XZ"}
    held_out = json.loads((ROOT / "suite" / "held_out.json").read_text())["codes"]
    reported = json.loads((ROOT / "suite" / "reported.json").read_text())["tasks"]
    assert not NAMES & {t["id"].rsplit("-", 2)[0] for t in SUITE["tasks"]}
    assert not NAMES & {f"{e['track']}.{e['code']}" for e in held_out}
    assert not NAMES & {e["name"] for e in reported}


def test_the_suite_in_force_is_still_the_frozen_one():
    assert SUITE["version"] == "0.1.0" and SUITE["frozen"] and NEXT["version"] != SUITE["version"]


def test_each_category_has_a_budget_cap_and_baseline_for_its_tasks():
    """The layout of suite.json from version 0.2 (issue #159): 10x at the top level, 1x under time_categories."""
    import baselines
    only = {"qldpc-memory.104-30-8", "qldpc-memory.90-4-9"}  # ranked at 1x only (#135, #215)
    for t in NEXT["tasks"]:
        assert t.get("time_categories") == (["1x"] if t["id"].rsplit("-", 2)[0] in only else None), t["id"]
    assert set(NEXT["time_categories"]) == {"1x"}
    ten, one = NEXT, NEXT["time_categories"]["1x"]
    assert set(ten["shots_per_basis"]) == set(ten["cap_seconds"]) == NAMES - only
    assert set(one["shots_per_basis"]) == set(one["cap_seconds"]) == NAMES
    # Under 650 per basis, the calibration (300 at least) and the decode do not fit in one 1x job.
    assert min(one["shots_per_basis"].values()) >= 650
    assert set(NEXT["baselines"]) == (NAMES - only) | {f"{n}.1x" for n in NAMES}
    assert all(isinstance(getattr(baselines, b), baselines.sinter.Decoder) for b in NEXT["baselines"].values())


def test_next_builds_these_tasks_against_their_own_manifest(monkeypatch, capsys):
    seen = {}

    def fake(board, check_lint=True, tasks=None):
        seen["tasks"] = tasks
        return json.loads(json.dumps(PINNED))
    monkeypatch.setattr(build, "build", fake)
    assert build.main(["--board", "unused", "--next"]) == 0
    assert seen["tasks"] == NEXT["tasks"] and "NEXT_MANIFEST.json" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        build.main(["--board", "unused", "--next", "--reported", "all"])


def test_the_picks_are_the_decoders_the_tuning_ran(monkeypatch):
    """What reaches relay-bp is the same for each pick here and for its name in freeze/scout_ranked.json."""
    import baselines
    import numpy as np
    import relay_bp
    sys.path.insert(0, str(ROOT / "freeze"))
    import sweep
    settings = json.loads((ROOT / "freeze" / "scout_ranked.json").read_text())["decoders"]
    seen = []
    monkeypatch.setattr(relay_bp, "RelayDecoderF64", lambda H, p, **kw: seen.append(kw))

    def reaches(decoder):
        decoder.make(np.eye(2, dtype=np.uint8), np.full(2, 0.01))
        return seen.pop()

    picks = {n.removesuffix(".1x"): b for n, b in NEXT["baselines"].items() if n.split(".")[1] != "37-1-7"}
    assert set(picks) == {n for n in NAMES if not n.endswith(".37-1-7")}
    for name in {b for n, b in NEXT["baselines"].items() if n.split(".")[1] != "37-1-7"} - {"relaybp"}:
        ran = settings[name]
        if isinstance(ran, str):
            assert ran == name  # the tuning took it from baselines.py by this name
            continue
        kw = {k: v for k, v in ran.items() if k != "interval"}
        want = sweep.make_decoder(name, dict(
            baselines.RELAY, **kw, gamma_dist_interval=baselines.RELAY_INTERVALS[ran["interval"]]))
        assert reaches(getattr(baselines, name)) == reaches(want), name
