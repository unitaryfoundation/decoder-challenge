"""The ranked tasks that suite version 0.2 added (issues #215, #218 and #278), and the 1x budgets and first records
of the v0.1 tasks, which stay ranked (issue #240)."""

import importlib.util
import json
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "baselines"), str(ROOT / "evaluator")]
import categories  # noqa: E402

# Loaded by path: site/build.py is also imported as "build" by the site tests.
_spec = importlib.util.spec_from_file_location("suite_build", ROOT / "suite" / "build.py")
build = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(build)

SUITE = json.loads((ROOT / "suite" / "suite.json").read_text())
V01 = json.loads((ROOT / "tests" / "data" / "suite-0.1.0.json").read_text())
MANIFEST = ROOT / "suite" / "tasks" / "MANIFEST.json"
PINNED = json.loads(MANIFEST.read_text())
KEPT = set(V01["shots_per_basis"])  # the v0.1 tasks
# Without their version, which says under which suite version a task was last changed, and nothing of its circuits.
TASKS = [{k: v for k, v in t.items() if k != "version"} for t in SUITE["tasks"]]
ADDED = [t for t in TASKS if t not in V01["tasks"]]
RANKED = [t for t in ADDED if t["role"] == "scored"]
NAMES = {t["id"].rsplit("-", 2)[0] for t in RANKED}
COLOR = "color-memory.37-1-7"
LEADERS = json.loads((ROOT / "board" / "leaders.json").read_text())["leaders"]
FIRST = {k.removesuffix("|initial"): v["decoder"].removeprefix("baselines:") for k, v in LEADERS.items() if k.endswith("|initial")}


def test_nothing_of_v0_1_changed():
    """A v0.1 task keeps its circuits, its 10x budget and cap, and its first record."""
    assert TASKS[:len(V01["tasks"])] == V01["tasks"] and SUITE["frozen"] and SUITE["source"] == V01["source"]
    for k in ("shots_per_basis", "cap_seconds"):
        assert {n: SUITE[k][n] for n in KEPT} == V01[k]
    before = json.loads((ROOT / "tests" / "data" / "leaders-0.1.0.json").read_text())["leaders"]
    # The same decoders, under the ids of their v0.2 entries.
    assert {k: LEADERS[k] for k in before} == {k: {**v, "id": v["id"] + "-v02"} for k, v in before.items()}


def test_every_ranked_task_states_its_version_and_no_other_does():
    for t in SUITE["tasks"]:
        assert t.get("version") == ("0.2.0" if t["role"] in ("scored", "reference") else None), t["id"]


def test_the_manifest_pins_exactly_the_tasks_from_the_suites_source():
    assert set(PINNED["tasks"]) == {t["id"] for t in SUITE["tasks"]}
    assert PINNED["source"] == SUITE["source"]
    assert MANIFEST.read_text() == json.dumps(PINNED, indent=1) + "\n"


def test_every_circuit_and_model_passes_emlint_with_the_tasks_own_redundancy():
    for t in ADDED:
        build.check_task(t)
        e = PINNED["tasks"][t["id"]]
        assert e["emlint"]["context"] == build.lint_settings(t)["context"]
        assert e["emlint"]["context"]["expected_redundancy"] == t["redundancy"]
        assert e["observables"] == int(t["code"].split("-")[1])
        outcomes = {**e["emlint"]["circuit"], **e["emlint"]["dem"], **e["emlint_provisional"]}
        assert set(outcomes.values()) == {"pass"}, t["id"]


def test_the_ids_say_the_code_basis_and_rate():
    """Both bases of each code, under ids that say the code, basis and rate, and nothing already used elsewhere."""
    for t in ADDED:
        assert t["id"] == f"{t['track']}.{t['code']}-{t['basis'].lower()}-p{t['p']}"
    assert [t["id"] for t in ADDED if t["role"] == "out_of_suite"] == SUITE["out_of_suite_color_tasks"]
    assert len(RANKED) == 2 * len(NAMES) == len(ADDED) - 2
    assert {(t["code"], t["basis"]) for t in RANKED} == {(n.split(".")[1], b) for n in NAMES for b in "XZ"}
    held_out = json.loads((ROOT / "suite" / "held_out.json").read_text())["codes"]
    reported = json.loads((ROOT / "suite" / "reported.json").read_text())["tasks"]
    assert not NAMES & {t["id"].rsplit("-", 2)[0] for t in V01["tasks"]}
    assert not NAMES & {f"{e['track']}.{e['code']}" for e in held_out}
    assert not NAMES & {e["name"] for e in reported}


def test_each_category_has_a_budget_cap_and_baseline_for_its_tasks():
    """The layout of suite.json from version 0.2 (issue #159): 10x at the top level, 1x under time_categories."""
    import baselines
    only = {"qldpc-memory.104-30-8", "qldpc-memory.90-4-9"}  # ranked at 1x only (#135, #215)
    for t in RANKED:
        assert t.get("time_categories") == (["1x"] if t["id"].rsplit("-", 2)[0] in only else None), t["id"]
    assert set(SUITE["time_categories"]) == {"1x"}
    ten, one = SUITE, SUITE["time_categories"]["1x"]
    assert set(ten["shots_per_basis"]) == set(ten["cap_seconds"]) == (NAMES | KEPT) - only
    assert set(one["shots_per_basis"]) == set(one["cap_seconds"]) == NAMES | KEPT
    # Under 650 per basis, the calibration (300 at least) and the decode do not fit in one 1x job.
    assert min(one["shots_per_basis"].values()) >= 650
    assert set(FIRST) == ((NAMES | KEPT) - only) | {f"{n}.1x" for n in NAMES | KEPT}
    assert all(isinstance(getattr(baselines, b), baselines.sinter.Decoder) for b in FIRST.values())


def test_every_ranked_name_has_what_an_official_run_asks_for():
    """evaluator/official.py's prepare refuses a run on a ranked name without a budget, a cap or a first record."""
    ranked = categories.ranked(SUITE)
    assert KEPT | {f"{n}.1x" for n in KEPT} <= set(ranked)  # the v0.1 tasks are ranked in both categories
    for name in ranked:
        assert None not in categories.budget(SUITE, name) and f"{name}|initial" in LEADERS, name
    assert {k.removesuffix("|initial") for k in LEADERS if k.endswith("|initial")} == set(ranked)
    for name in KEPT:
        assert categories.budget(SUITE, name) == categories.budget(V01, name)
    assert set(categories.ranked(V01)) == KEPT  # and v0.1 itself still has one category


def test_the_color_code_is_alone_on_its_track_with_a_smaller_one_to_check_general_entries():
    """Issue #278. TRACKS.md copies the smaller code's figures."""
    color = [t for t in SUITE["tasks"] if t["track"] == "color-memory"]
    assert {t["code"] for t in color if t["role"] == "scored"} == {"37-1-7"} == {COLOR.split(".")[1]}
    small = {t["basis"]: t for t in color if t["role"] == "out_of_suite"}
    assert set(small) == {"X", "Z"} and {(t["code"], t["p"], t["source"]["rounds"]) for t in small.values()} == {("19-1-5", 0.003, 5)}
    x, z = (PINNED["tasks"][small[b]["id"]] for b in "XZ")
    row = next(r for r in (ROOT / "TRACKS.md").read_text().splitlines() if r.startswith("| Out-of-suite color code"))
    assert f"`{small['X']['id']}`, `{small['Z']['id']}`; {x['detectors']} detectors, {x['observables']} observable; " \
           f"{x['mechanisms']:,} / {z['mechanisms']:,} mechanisms in X / Z" in row


def test_the_1x_budgets_of_the_v01_tasks_follow_from_the_measured_times():
    """What serial BP+LSD-0 decodes in 6,000 s, both bases together, at the median official job's rate."""
    one, measured = SUITE["time_categories"]["1x"], SUITE["_serial_seconds_v01"]
    assert set(measured) == KEPT
    for name, seconds in measured.items():
        budget, fits = one["shots_per_basis"][name], 6_000 / (2 * seconds["median"])
        assert 0.99 * fits < budget <= fits, name
        assert 2 * budget * seconds["slowest"] < one["cap_seconds"][name]  # so 1.5 times it is under the ceiling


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

    # The color code (#181) and the v0.1 tasks (#240) were not in that run.
    picks = {n: b for n, b in FIRST.items()
             if categories.task_of(n) in NAMES - {COLOR}}
    assert set(categories.tasks_of(picks)) == NAMES - {COLOR}
    for name in set(picks.values()) - {"relaybp"}:
        ran = settings[name]
        if isinstance(ran, str):
            assert ran == name  # the tuning took it from baselines.py by this name
            continue
        kw = {k: v for k, v in ran.items() if k != "interval"}
        want = sweep.make_decoder(name, dict(
            baselines.RELAY, **kw, gamma_dist_interval=baselines.RELAY_INTERVALS[ran["interval"]]))
        assert reaches(getattr(baselines, name)) == reaches(want), name


def test_the_next_versions_draft_builds_apart_from_the_suite(monkeypatch, capsys):
    """suite/next.json holds what waits for the next version. It never lists a task already in force."""
    draft = json.loads((ROOT / "suite" / "next.json").read_text())
    pinned = json.loads((ROOT / "suite" / "NEXT_MANIFEST.json").read_text())
    ids = [t["id"] for t in draft["tasks"]]
    assert tuple(map(int, draft["version"].split("."))) > tuple(map(int, SUITE["version"].split(".")))
    assert set(pinned["tasks"]) == set(ids) and not set(ids) & {t["id"] for t in SUITE["tasks"]}
    seen = {}

    def fake(board, check_lint=True, tasks=None):
        seen["tasks"] = tasks
        return json.loads(json.dumps(pinned))
    monkeypatch.setattr(build, "build", fake)
    assert build.main(["--board", "unused", "--next"]) == 0
    assert seen["tasks"] == draft["tasks"] and "NEXT_MANIFEST.json" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        build.main(["--board", "unused", "--next", "--reported", "all"])
