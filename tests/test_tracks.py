"""TRACKS.md copies its figures by hand from suite/suite.json, suite/tasks/MANIFEST.json and
freeze/main_run.json. These tests parse its tables and compare every figure with those files, so
the page cannot drift from its sources when they move (at freeze, say)."""

import json
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parent.parent
TRACKS = (ROOT / "TRACKS.md").read_text()
README = (ROOT / "README.md").read_text()
SUITE = json.loads((ROOT / "suite" / "suite.json").read_text())
MANIFEST = json.loads((ROOT / "suite" / "tasks" / "MANIFEST.json").read_text())["tasks"]
MAIN_RUN = json.loads((ROOT / "freeze" / "main_run.json").read_text())

RANKED = list(SUITE["shots_per_basis"])


def table(text, first_header):
    """The rows of the markdown table whose header row starts with ``| <first_header> |``, as cell lists."""
    lines = text.splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith(f"| {first_header} |"))
    header = [c.strip() for c in lines[start].strip("|").split("|")]
    rows = []
    for line in lines[start + 2:]:
        if not line.startswith("|"):
            break
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        assert len(cells) == len(header), line
        rows.append(dict(zip(header, cells)))
    return rows


def number(cell):
    return float(cell.replace(",", "").replace(" s", "").replace("%", ""))


def task_id(cell):
    return cell.strip("`")


def models(task):
    """The manifest entries of a ranked task's two models, X then Z."""
    ids = sorted(t["id"] for t in SUITE["tasks"] if t["id"].startswith(task + "-"))
    assert [i.split("-")[-2] for i in ids] == ["x", "z"], ids
    return [MANIFEST[i] for i in ids]


def suite_task(task, basis="X"):
    return next(t for t in SUITE["tasks"] if t["id"].startswith(task + "-") and t["basis"] == basis)


def test_the_task_table_matches_the_suite_and_the_manifest():
    rows = table(TRACKS, "Task")
    assert [task_id(r["Task"]) for r in rows] == RANKED
    for r in rows:
        task = task_id(r["Task"])
        x, z = models(task)
        assert number(r["p"]) == suite_task(task)["p"] == suite_task(task, "Z")["p"], task
        # The round count equals the code distance, the last figure of the code.
        assert int(r["Rounds"]) == int(suite_task(task)["code"].split("-")[-1]), task
        assert r["Code"].startswith(f"`[[{suite_task(task)['code'].replace('-', ',')}]]`"), task
        assert int(number(r["Detectors"])) == x["detectors"] == z["detectors"], task
        assert int(number(r["Observables"])) == x["observables"] == z["observables"], task
        mx, mz = (int(number(m)) for m in r["Mechanisms (X / Z)"].split("/"))
        assert (mx, mz) == (x["mechanisms"], z["mechanisms"]), task


def test_the_budget_table_matches_the_suite():
    rows = table(TRACKS, "Task | Shots per basis")
    assert [task_id(r["Task"]) for r in rows] == RANKED
    for r in rows:
        task = task_id(r["Task"])
        assert int(number(r["Shots per basis"])) == SUITE["shots_per_basis"][task], task
        assert int(number(r["Nominal time cap"])) == SUITE["cap_seconds"][task], task
    assert f"one CPU with {SUITE['worker']['memory_mb']:,} MB of memory" in TRACKS
    assert SUITE["worker"]["cpus"] == 1


def test_the_correctness_gate_matches_the_suite_and_the_manifest():
    rows = {r["Check"]: r for r in table(TRACKS, "Check")}
    single = rows["Single faults"]["Model"]
    kx, kz = SUITE["known_answer_tasks"]
    assert f"`{kx}`" in single and f"`{kz}`" in single
    x, z = MANIFEST[kx], MANIFEST[kz]
    assert f"{x['detectors']} detectors" in single and x["detectors"] == z["detectors"]
    assert f"{x['observables']} observable" in single and x["observables"] == z["observables"]
    assert f"{x['mechanisms']:,} / {z['mechanisms']:,} mechanisms in X / Z" in single
    assert f"At least {SUITE['known_answer_bar']:.0%}" in rows["Single faults"]["What it asks"]
    smoke = rows["Smoke"]["Model"]
    assert smoke.startswith(f"{SUITE['smoke_shots']} shots of `{SUITE['smoke_task']}`")
    assert f"`{SUITE['surface_smoke_task']}`" in smoke


def test_the_baselines_match_the_suite():
    rows = table(TRACKS, "Baseline")
    names = [re.search(r"\(`(\w+)`\)", r["Baseline"]).group(1) for r in rows]
    assert names == list(SUITE["baselines"])
    tracks = sorted({t["track"] for t in SUITE["tasks"]})
    for name, r in zip(names, rows):
        b = SUITE["baselines"][name]
        # Every word of the recorded settings appears in the row; the row may add context.
        words = set(re.split(r"[\s,]+", r["Settings"]))
        assert set(re.split(r"[\s,]+", b["settings"])) <= words, name
        if sorted(b["tracks"]) == tracks:
            assert r["Tasks"] == "all four", name
        else:
            assert r["Tasks"] == " ".join(f"`{t}`" for t in RANKED if suite_task(t)["track"] in b["tracks"]), name
    assert f"its draft value is {SUITE['max_iter']}" in TRACKS
    assert f"`max_iter` {MAIN_RUN['max_iter']}" in TRACKS and MAIN_RUN["max_iter"] == SUITE["max_iter"]
    assert f"(`{SUITE['version']}`)" in TRACKS


def _baseline_label(name):
    row = next(r for r in table(TRACKS, "Baseline") if f"(`{name}`)" in r["Baseline"])
    return row["Baseline"].split(" (`")[0]


def test_the_best_baseline_table_matches_the_main_run():
    rows = table(TRACKS, "Task | Best baseline (draft)")
    best = MAIN_RUN["best_baseline"]
    assert [task_id(r["Task"]) for r in rows] == list(best) == RANKED
    for r in rows:
        task = task_id(r["Task"])
        assert r["Best baseline (draft)"] == _baseline_label(best[task]["baseline"]), task
        assert round(number(r["LFR (draft)"]) / 100, 6) == best[task]["lfr"], task


def test_the_readme_task_table_matches_the_suite_and_the_main_run():
    rows = [r for r in table(README, "Track") if r["Role"].startswith("ranked")]
    assert len(rows) == len(RANKED)
    for task, r in zip(RANKED, rows):
        assert r["Track"] == f"`{suite_task(task)['track']}`", task
        assert number(r["p"]) == suite_task(task)["p"], task
        assert int(number(r["Shots per basis (draft)"])) == SUITE["shots_per_basis"][task], task
        label, lfr = r["Best baseline (draft)"].rsplit(", ", 1)
        assert label == _baseline_label(MAIN_RUN["best_baseline"][task]["baseline"]), task
        assert round(number(lfr) / 100, 6) == MAIN_RUN["best_baseline"][task]["lfr"], task
