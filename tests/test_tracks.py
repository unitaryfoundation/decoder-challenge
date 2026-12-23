"""TRACKS.md and README.md copy figures by hand from suite/suite.json, suite/tasks/MANIFEST.json,
freeze/main_run.json, board/results/ and the constants of evaluator/evaluate.py. These tests compare
these figures with those files, so the pages cannot drift from their sources when they move (at
freeze, or when a rerun replaces a result, say):

- TRACKS.md: every figure of the task, budget and best-baseline tables (and each task's code as
  `[[n,k,d]]`, not the circuit description); the baseline table's names, settings (word by word)
  and tasks; the single-fault row's model ids, code, p, rounds, detectors, observables, mechanisms
  and bar; the smoke row's shot count and models; the unseen model's distance and p; the cap
  paragraph's multiplier, ceiling and nominal cap, and the worker's CPU count and memory; the draft
  `max_iter` and the suite version; the rate the board commits its circuits at; the number of
  ranked tasks and the significance bar; and every count, shot total, rate and leader in the
  paragraph on the two BP baselines' board rows, while the board records are still the runs that
  paragraph names (after a rerun the test skips, see `test_the_bp_baseline_paragraph_matches_the_board_results`).
- README.md: the track, code, p, rounds, role, best baseline and shot budget of each ranked row of
  the task table; the correctness-gate row's single-fault code, smoke shot count and smoke code;
  the single-fault bar; `max_iter`; the draft cap and its multiplier; the family-wise and
  replication α, the number of ranked tasks and the reduction bar; and the size caps on modules and
  weights (from verify/check_submissions_format.py).

Prose, code names and the out-of-scope list are not checked."""

import ast
import json
import pathlib
import re
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
TRACKS = (ROOT / "TRACKS.md").read_text()
README = (ROOT / "README.md").read_text()
RULES = (ROOT / "RULES.md").read_text()
SUITE = json.loads((ROOT / "suite" / "suite.json").read_text())
MANIFEST = json.loads((ROOT / "suite" / "tasks" / "MANIFEST.json").read_text())["tasks"]
MAIN_RUN = json.loads((ROOT / "freeze" / "main_run.json").read_text())
RESULTS = ROOT / "board" / "results"
EVALUATE = ast.parse((ROOT / "evaluator" / "evaluate.py").read_text())
FORMAT_CHECK = ast.parse((ROOT / "verify" / "check_submissions_format.py").read_text())
BUILD = ast.parse((ROOT / "suite" / "build.py").read_text())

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


def code(task):
    """The code of a ranked task as the pages write it, ``[[n,k,d]]``."""
    return f"[[{suite_task(task)['code'].replace('-', ',')}]]"


def distance(code_id):
    return int(code_id.split("-")[-1])


def constant(name, tree=EVALUATE):
    """A module-level constant of a module (evaluator/evaluate.py by default), read without importing
    it (it needs stim). Accepts ``NAME = value`` and ``NAME: type = value``; other assignments, such
    as tuple unpacking, are skipped."""
    for n in tree.body:
        if isinstance(n, ast.Assign):
            targets = [t.id for t in n.targets if isinstance(t, ast.Name)]
        elif isinstance(n, ast.AnnAssign) and n.value is not None and isinstance(n.target, ast.Name):
            targets = [n.target.id]
        else:
            continue
        if name in targets:
            return ast.literal_eval(n.value)
    raise KeyError(f"no module-level constant {name}")


def unseen_model_call():
    """The keyword arguments of the stim.Circuit.generated call in evaluate.unseen_model()."""
    fn = next(n for n in EVALUATE.body if isinstance(n, ast.FunctionDef) and n.name == "unseen_model")
    call = next(n for n in ast.walk(fn) if isinstance(n, ast.Call) and getattr(n.func, "attr", "") == "generated")
    return ast.literal_eval(call.args[0]), {k.arg: ast.literal_eval(k.value) for k in call.keywords}


def paragraph(text, start):
    return next(line for line in text.splitlines() if line.startswith(start))


def result(entry):
    return json.loads((RESULTS / f"{entry}.json").read_text())


def percent(failures, shots):
    return f"{100 * failures / shots:.2f}%"


def test_the_task_table_matches_the_suite_and_the_manifest():
    rows = table(TRACKS, "Task")
    assert [task_id(r["Task"]) for r in rows] == RANKED
    for r in rows:
        task = task_id(r["Task"])
        x, z = models(task)
        assert number(r["p"]) == suite_task(task)["p"] == suite_task(task, "Z")["p"], task
        # The round count equals the code distance, the last figure of the code.
        assert int(r["Rounds"]) == distance(suite_task(task)["code"]), task
        assert r["Code"].startswith(f"`{code(task)}`"), task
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


def test_the_cap_paragraph_matches_the_evaluator_and_the_suite():
    text = paragraph(TRACKS, "The cap covers compile and decode")
    multiplier, ceiling = constant("CAP_MULTIPLIER"), constant("CAP_CEILING")
    (nominal,) = set(SUITE["cap_seconds"].values())
    assert f"as {multiplier}× the wall-clock of serial BP+LSD-0" in text
    assert f"held to at most {ceiling}× the nominal cap" in text
    assert f"what {multiplier}× serial BP+LSD-0 decodes in {nominal:,} s" in text


def test_the_correctness_gate_matches_the_suite_and_the_manifest():
    rows = {r["Check"]: r for r in table(TRACKS, "Check")}
    single = rows["Single faults"]["Model"]
    kx, kz = SUITE["known_answer_tasks"]
    assert f"`{kx}`" in single and f"`{kz}`" in single
    x, z = MANIFEST[kx], MANIFEST[kz]
    assert f"{x['detectors']} detectors" in single and x["detectors"] == z["detectors"]
    assert f"{x['observables']} observable" in single and x["observables"] == z["observables"]
    assert f"{x['mechanisms']:,} / {z['mechanisms']:,} mechanisms in X / Z" in single
    kxt, kzt = (next(t for t in SUITE["tasks"] if t["id"] == k) for k in (kx, kz))
    assert kxt["code"] == kzt["code"] and kxt["p"] == kzt["p"]
    assert single.startswith(f"`[[{kxt['code'].replace('-', ',')}]]` rotated surface code at p = {kxt['p']}, "
                             f"{distance(kxt['code'])} rounds, both bases"), single
    assert f"At least {SUITE['known_answer_bar']:.0%}" in rows["Single faults"]["What it asks"]
    smoke = rows["Smoke"]["Model"]
    assert smoke.startswith(f"{SUITE['smoke_shots']} shots of `{SUITE['smoke_task']}`")
    assert f"`{SUITE['surface_smoke_task']}`" in smoke
    family, kwargs = unseen_model_call()
    (p,) = {kwargs[k] for k in kwargs if k != "distance" and k != "rounds"}
    assert family == "surface_code:unrotated_memory_x"
    assert rows["Unseen model"]["Model"] == (f"a distance-{kwargs['distance']} unrotated surface code memory "
                                             f"at p = {p}, which no task contains")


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
        assert int(r["Rounds"]) == distance(suite_task(task)["code"]), task
        assert r["Code"].startswith(f"`{code(task)}`"), task
        assert r["Role"] == ("ranked, reference" if suite_task(task)["role"] == "reference" else "ranked"), task
        assert int(number(r["Shots per basis (draft)"])) == SUITE["shots_per_basis"][task], task
        label, lfr = r["Best baseline (draft)"].rsplit(", ", 1)
        assert label == _baseline_label(MAIN_RUN["best_baseline"][task]["baseline"]), task
        assert round(number(lfr) / 100, 6) == MAIN_RUN["best_baseline"][task]["lfr"], task


BP_PARAGRAPH = "The board can order the two BP baselines differently."
RUNS = "https://github.com/unitaryfoundation/decoder-challenge/actions/runs/"


def named_runs(text):
    """The official run the BP paragraph names for each of the two entries, as a run URL."""
    runs = {}
    for entry in ("baseline-bplsd0", "baseline-bposd0"):
        m = re.search(rf"`{entry}` from official run \[(\d+)\]\(({re.escape(RUNS)}(\d+))\)", text)
        assert m and m.group(1) == m.group(3), f"the paragraph must name the official run of {entry}"
        runs[entry] = m.group(2)
    return runs


def test_the_bp_baseline_paragraph_matches_the_board_results():
    text = paragraph(TRACKS, BP_PARAGRAPH)
    # The paragraph describes the records of the runs it names. A rerun (or the freeze) replaces a
    # record, and its results pull request must not fail on this page: skip, and say what to do.
    moved = {e: result(e)["run_url"] for e, url in named_runs(text).items() if result(e)["run_url"] != url}
    if moved:
        pytest.skip("TRACKS.md's paragraph on the two BP baselines describes superseded board records "
                    f"(now {', '.join(f'{e} from {u}' for e, u in sorted(moved.items()))}): update it to the "
                    "new records or remove it with this test (CONTRIBUTING.md, 'Results and reigning records')")
    lsd, osd = result("baseline-bplsd0")["envelope"]["tasks"], result("baseline-bposd0")["envelope"]["tasks"]
    qldpc = [t for t in RANKED if suite_task(t)["track"] == "qldpc-memory"]
    # Each entry on its own shots: BP+LSD-0 ahead, with the counts, shot totals and rates the page gives.
    figures = []
    for task in ("qldpc-memory.56-6-7", "qldpc-memory.48-4-7"):
        a, b = lsd[task]["claimant"]["pooled"], osd[task]["claimant"]["pooled"]
        assert a["shots"] == b["shots"] and a["failures"] < b["failures"], task
        figures.append((code(task), a, b))
    (c1, a1, b1), (c2, a2, b2) = figures
    assert (f"BP+LSD-0 comes out ahead on `{c1}` ({a1['failures']} failures of {a1['shots']:,} shots, "
            f"{percent(a1['failures'], a1['shots'])}, against {b1['failures']}, "
            f"{percent(b1['failures'], b1['shots'])}) and on `{c2}` ({a2['failures']} of {a2['shots']:,}, "
            f"{percent(a2['failures'], a2['shots'])}, against {b2['failures']}, "
            f"{percent(b2['failures'], b2['shots'])})") in text
    # On BP+OSD-0's shots the leader was BP+LSD-0, and the two fail exactly the same shots.
    pairs = []
    for task in qldpc:
        claimant, leader = osd[task]["claimant"], osd[task]["leader"]
        assert claimant["id"] == "baseline-bposd0" and leader["id"] == "baseline-bplsd0", task
        assert claimant["pooled"]["shots"] == leader["pooled"]["shots"], task
        assert claimant["pooled"]["failures"] == leader["pooled"]["failures"], task
        assert {b: v["mask_sha256"] for b, v in claimant["bases"].items()} == \
            {b: v["mask_sha256"] for b, v in leader["bases"].items()}, task
        pairs.append(f"{claimant['pooled']['failures']} and {leader['pooled']['failures']} on `{code(task)}`")
    assert "the reigning record on every qLDPC task was `baseline-bplsd0`" in text
    assert "they fail the same number of them: " + ", ".join(pairs) + "." in text
    assert "the two decoders fail on exactly the same shots" in text


def test_the_readme_figures_outside_the_tables_match_their_sources():
    gate = next(r for r in table(README, "Track") if r["Track"] == "correctness gate")
    kx = next(t for t in SUITE["tasks"] if t["id"] == SUITE["known_answer_tasks"][0])
    smoke = next(t for t in SUITE["tasks"] if t["id"] == SUITE["smoke_task"])
    out = next(t for t in SUITE["tasks"] if t["id"] == SUITE["out_of_suite_tasks"][0])
    known, extra, smoked = (f"`[[{t['code'].replace('-', ',')}]]`" for t in (kx, out, smoke))
    assert gate["Code"] == (f"single-fault checks on {known}, {extra} and the declared tasks, and a "
                            f"{SUITE['smoke_shots']}-shot {smoked} smoke check")
    assert (f"passes the single-fault gate (at least {SUITE['known_answer_bar']:.0%} in each of two groups") in README
    assert f"The single-fault gate runs on {known} and the declared `qldpc-memory` tasks" in README
    assert RULES.count(f"{SUITE['known_answer_sample']} faults per group") == 3
    assert f"{extra} twisted-torus bivariate bicycle code at p = {out['p']}" in RULES.replace("undecomposed ", "")
    assert f"on {constant('UNSEEN_SHOTS'):,} shots of a distance-3 unrotated surface code" in RULES
    assert f"(`max_iter` {MAIN_RUN['max_iter']}, both bases pooled)" in README
    (nominal,) = set(SUITE["cap_seconds"].values())
    assert f"The draft time cap is {nominal:,} s per task." in README
    assert f"the cap is {constant('CAP_MULTIPLIER')}× the wall-clock of serial BP+LSD-0" in README
    assert (f"family-wise α = {constant('FAMILY_ALPHA')} over the {len(RANKED)} ranked tasks. The relative LFR "
            f"reduction is at least {constant('BAR'):.0%} on seed A") in README
    assert f"rejects at one-sided α = {constant('REPLICATION_ALPHA')} on a second fresh seed" in README
    module, modules, weights = (constant(c, FORMAT_CHECK) / 1e6 for c in
                                ("MAX_MODULE_BYTES", "MAX_MODULES_BYTES", "MAX_WEIGHTS_BYTES"))
    assert (f"the decoder's `.py` modules (each at most {module:g} MB, at most {modules:g} MB in total) and optional "
            f"`.npz` or `.safetensors` weights (at most {weights:g} MB in total)") in README


def test_the_tracks_figures_outside_the_tables_match_their_sources():
    assert f"It is one of the {len(RANKED)} ranked tasks of the significance test" in TRACKS
    assert f"clears the {constant('BAR'):.0%} significance bar" in TRACKS
    assert f"The board commits its circuits at p = {constant('P_REF', BUILD)}," in TRACKS


def test_constant_skips_tuple_assignments_and_reads_annotated_ones():
    tree = ast.parse("LO, HI = 0, 1\nA = B = 2\nCAP: int = 10\nDECLARED: int\nFAMILY_ALPHA = 0.01\n")
    assert constant("FAMILY_ALPHA", tree) == 0.01
    assert constant("CAP", tree) == 10
    assert constant("B", tree) == 2
    with pytest.raises(KeyError):
        constant("DECLARED", tree)


def test_the_bp_paragraph_skips_once_the_board_records_are_rerun(tmp_path, monkeypatch):
    # A rerun's results pull request: a new run_url, and changed counts and leader. The test skips.
    for entry in ("baseline-bplsd0", "baseline-bposd0"):
        (tmp_path / f"{entry}.json").write_text((RESULTS / f"{entry}.json").read_text())
    rerun = json.loads((tmp_path / "baseline-bposd0.json").read_text())
    rerun["run_url"] = RUNS + "1"
    for task in rerun["envelope"]["tasks"].values():
        if task.get("leader"):
            task["leader"]["id"] = "baseline-bposd0"
        task["claimant"]["pooled"]["failures"] += 1
    (tmp_path / "baseline-bposd0.json").write_text(json.dumps(rerun))
    monkeypatch.setattr(sys.modules[__name__], "RESULTS", tmp_path)
    with pytest.raises(pytest.skip.Exception, match="superseded board records"):
        test_the_bp_baseline_paragraph_matches_the_board_results()
