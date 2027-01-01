"""suite/next.json as the next version's suite: the switch is done here in memory, so a draft that would not work is
found before it is in force. Right after a switch the draft has no ranked task, and only the empty lists are checked."""

import importlib.util
import json
import pathlib
import shutil
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
for d in ("baselines", "evaluator", "runner"):
    sys.path.insert(0, str(ROOT / d))
import baselines  # noqa: E402
import categories  # noqa: E402
import early_stop  # noqa: E402
import reported  # noqa: E402

SUITE = json.loads((ROOT / "suite" / "suite.json").read_text())
NEXT = json.loads((ROOT / "suite" / "next.json").read_text())
SCORED = [t for t in NEXT["tasks"] if t["role"] == "scored"]
NEW = categories.ranked({"version": NEXT["version"], "tasks": SCORED})


def switched():
    """suite.json with the draft moved into it, as the switch does."""
    s = json.loads(json.dumps(SUITE))
    s["version"], s["tasks"] = NEXT["version"], s["tasks"] + NEXT["tasks"]
    for to, new in ((s, NEXT), (s["time_categories"]["1x"], NEXT["time_categories"]["1x"])):
        for key in ("shots_per_basis", "cap_seconds"):
            to[key].update(new[key])
    s.update({k: v for k, v in NEXT.items() if k.startswith("out_of_suite")})
    gate = {i for k, v in s.items() if k.startswith("out_of_suite") for i in v}
    s["tasks"] = [t for t in s["tasks"] if t["role"] != "out_of_suite" or t["id"] in gate]
    return s


def leaders():
    doc = json.loads((ROOT / "board" / "leaders.json").read_text())
    for name, decoder in NEXT["baselines"].items():
        doc["leaders"][f"{name}|initial"] = {"id": f"baseline-{decoder.replace('_', '-')}", "submission": "baselines",
                                             "decoder": f"baselines:{decoder}"}
    return doc


def test_the_draft_adds_its_ranked_names_to_todays():
    names = categories.ranked(switched())
    assert set(names) == set(categories.ranked(SUITE)) | set(NEW) and len(names) == len(set(names))
    assert not set(NEW) & set(categories.ranked(SUITE))


def test_an_unchanged_task_keeps_its_version_and_its_record_stays_known():
    """So at the switch no baseline has to run again on today's tasks for a claim on them to stop early."""
    s, first = switched(), leaders()["leaders"]
    for name in categories.ranked(s):
        version = categories.task_version(s, name)
        assert version == (NEXT["version"] if name in NEW else "0.2.0"), name
        for regime in ("general", "instance_specific") if name not in NEW else ():
            lead = first.get(f"{name}|{regime}") or first.get(f"{name}|general") or first[f"{name}|initial"]
            path = ROOT / "board" / "results" / f"{lead['id']}.json"
            rate = early_stop.known_rate(json.loads(path.read_text()) if path.is_file() else None, lead, name, version)
            assert "missing" not in rate, (name, rate)


def test_every_ranked_name_has_a_budget_a_cap_and_a_first_record_and_nothing_else_does():
    s, first = switched(), leaders()["leaders"]
    for name in categories.ranked(s):
        assert None not in categories.budget(s, name) and f"{name}|initial" in first, name
    assert set(NEXT["baselines"]) == set(NEW) and all(hasattr(baselines, d) for d in NEXT["baselines"].values())
    for category, source in (("10x", NEXT), ("1x", NEXT["time_categories"]["1x"])):
        tasks = {categories.task_of(n) for n in NEW if categories.category_of(n) == category}
        assert set(source["shots_per_basis"]) == set(source["cap_seconds"]) == tasks


def test_no_model_is_both_ranked_and_reported():
    """An official run would decode it twice: a reported-only task that becomes a ranked one is retired."""
    tasks = ROOT / "suite"
    ranked = {r["dem_sha256"] for f in ("NEXT_MANIFEST.json",) for r in json.loads((tasks / f).read_text())["tasks"].values()}
    names = reported.for_run(sorted({t["track"] for t in switched()["tasks"]}), "general", [], NEXT["version"])
    for e in map(reported.entry_of, names):
        for _, sampled in reported.models(e):
            assert reported.manifest()[sampled["id"]]["dem_sha256"] not in ranked, e["name"]


def test_no_out_of_suite_code_is_ranked_or_held_out():
    """Or an entry made for the ranked codes alone could pass its check. A decoder can tell a model by its size, so that
    must be a new one too."""
    s, sizes = switched(), {}
    for f in ("tasks/MANIFEST.json", "NEXT_MANIFEST.json", "HELD_OUT_MANIFEST.json"):
        sizes.update({i: (m["detectors"], m["observables"]) for i, m in
                      json.loads((ROOT / "suite" / f).read_text())["tasks"].items()})
    gate = [t for t in s["tasks"] if t["role"] == "out_of_suite"]
    ranked = [t for t in s["tasks"] if t["role"] in ("scored", "reference")]
    held_out = {c["code"] for c in json.loads((ROOT / "suite" / "held_out.json").read_text())["codes"]}
    assert {t["id"] for t in gate} == {i for k, v in s.items() if k.startswith("out_of_suite") for i in v}
    assert not {t["code"] for t in gate} & ({t["code"] for t in ranked} | held_out)
    known = {t["id"] for t in gate}
    assert not {sizes[i] for i in known} & {size for i, size in sizes.items() if i in {t["id"] for t in ranked} or
                                            i.split(".", 1)[1].rsplit("-", 2)[0] in held_out}


@pytest.mark.parametrize("name", NEW)
def test_a_budget_is_what_the_measured_time_allows(name):
    """CONTRIBUTING.md: 900 s of serial BP+LSD-0 for 10x and 6,000 s for 1x, and no 1x job over the nominal cap."""
    shots, cap = categories.budget(switched(), name)
    seconds = NEXT["_serial_seconds"][categories.task_of(name)]
    fast = categories.category_of(name) == "1x"
    allowed = min(6000 / seconds["median"], cap / seconds["slowest"]) if fast else 900 / seconds["median"]
    assert 0.98 * allowed < shots <= 1.001 * allowed


@pytest.mark.skipif(not NEW, reason="the draft has no ranked task")
def test_the_board_builds_with_the_draft_in_force(tmp_path):
    spec = importlib.util.spec_from_file_location("site_build", ROOT / "site" / "build.py")  # suite/ has a build.py too
    build = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(build)
    root = tmp_path / "root"
    for d in ("board", "submissions", "freeze", "notes", "fieldnotes", "suite"):
        if (ROOT / d).is_dir():
            shutil.copytree(ROOT / d, root / d, ignore=shutil.ignore_patterns("*.stim", "*.dem", "*.npz", "__pycache__"))
    (root / "suite" / "suite.json").write_text(json.dumps(switched()))
    (root / "board" / "leaders.json").write_text(json.dumps(leaders()))
    build.build(tmp_path / "out", root=root)
    home = (tmp_path / "out" / "index.html").read_text()
    for name in NEW:
        assert (tmp_path / "out" / "tasks" / f"{name}.html").is_file() and f"tasks/{name}.html" in home
