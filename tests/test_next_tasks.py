"""suite/next.json: the ranked tasks that wait for the next suite version (issues #215 and #218)."""

import json
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "suite"))
sys.path.insert(0, str(ROOT / "baselines"))
import build  # noqa: E402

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
    import baselines
    cats = {k: v for k, v in NEXT["categories"].items() if not k.startswith("_")}
    assert {k: v["cap_multiplier"] for k, v in cats.items()} == {"1x": 1, "10x": 10}
    assert set(cats["1x"]["shots_per_basis"]) == NAMES
    assert set(cats["10x"]["shots_per_basis"]) == NAMES - {"qldpc-memory.104-30-8"}  # ranked at 1x only (#135)
    for c in cats.values():
        assert set(c["shots_per_basis"]) == set(c["cap_seconds"]) == set(c["baselines"])
        assert all(isinstance(getattr(baselines, b), baselines.sinter.Decoder) for b in c["baselines"].values())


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
