"""The reported-only tasks: their definition, the plan, the decode, and that nothing ranked can see them (RULES.md).

The fixture tasks are stim's distance-3 surface codes: one with an ordinary model, one whose shots come from a
noisier circuit than the decoder's model describes, and one with heralded erasures. suite/build.py builds and
lints them, as it would a real one."""

import importlib.util
import json
import pathlib
import re
import shutil
import sys

import numpy as np
import pytest
import stim

ROOT = pathlib.Path(__file__).resolve().parent.parent
for d in ("evaluator", "runner", "freeze", "cli", "site", "verify"):
    sys.path.insert(0, str(ROOT / d))
import check_submissions_format  # noqa: E402
import evaluate  # noqa: E402
import initial_leaders  # noqa: E402
import official  # noqa: E402
from test_official import redeclare  # noqa: E402
import reported  # noqa: E402
import site_data  # noqa: E402


def by_path(name, path):
    """Loaded under a name of its own: the tests import other modules called build, common and decoder."""
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


build = by_path("suite_build", "suite/build.py")
SUITE = json.loads((ROOT / "suite" / "suite.json").read_text())
LIVE = json.loads((ROOT / "suite" / "reported.json").read_text())
EVEN = dict.fromkeys(("gate1", "gate2", "reset", "measure", "idle", "idle_readout"), 1)


def source(basis):
    return {"source": {"generator": f"stim:surface_code:rotated_memory_{basis.lower()}", "distance": 3, "rounds": 3}}


def entry(name, track="surface-memory", **more):
    return {"name": name, "about": f"about <{name}>", "track": track, "code": "9-1-3", "p": 0.004,
            "shots_per_basis": 300, "bases": {b: source(b) for b in "XZ"}, **more}


PLAIN = entry("plain.9-1-3")
DRIFT = entry("drift.9-1-3", sampling={"p": 0.02})
HERALDED = entry("erasure.9-1-3", track="qldpc-memory", redundancy=0, bases={"Z": source("Z")},
                 noise={"model": "heralded_erasure", "erasure_fraction": 0.9, "rates": EVEN},
                 dem_options={"approximate_disjoint_errors": True})
ENTRIES = [PLAIN, DRIFT, HERALDED]
NAMES = [e["name"] for e in ENTRIES]


@pytest.fixture(scope="session")
def built(tmp_path_factory):
    """The fixture tasks, built and linted once: a directory with tasks/, reported.json and MANIFEST.json."""
    root = tmp_path_factory.mktemp("reported")
    (root / "tasks").mkdir()
    keep, build.TASKS = build.TASKS, root / "tasks"
    try:
        manifest = build.build(None, tasks=[t for e in ENTRIES for t in reported.tasks(e)])
    finally:
        build.TASKS = keep
    (root / "MANIFEST.json").write_text(build.one_line_per_task(manifest))
    (root / "reported.json").write_text(json.dumps({**LIVE, "tasks": ENTRIES}))
    return root


@pytest.fixture
def tiny(built, tmp_path, monkeypatch):
    root = tmp_path / "tiny"
    shutil.copytree(built, root)
    monkeypatch.setattr(reported, "TASKS", root / "reported.json")
    monkeypatch.setattr(reported, "MANIFEST", root / "MANIFEST.json")
    monkeypatch.setattr(evaluate, "TASKS", root / "tasks")
    return root


# ---------------------------------------------------------------- the definition

def test_the_live_file_is_well_formed_and_its_manifest_pins_exactly_its_models():
    doc = reported.load()
    text = reported.MANIFEST.read_text()
    pinned = json.loads(text)
    assert set(pinned["tasks"]) == {t["id"] for e in doc["tasks"] for t in reported.tasks(e)}
    assert pinned["source"] == SUITE["source"] and text == build.one_line_per_task(pinned)
    assert doc["reference"]["decoder"] in {b["module"] for b in SUITE["baselines"].values()}
    assert (ROOT / "submissions" / doc["reference"]["id"]).is_dir()


def test_the_reference_and_the_entry_fit_the_official_job():
    job = (ROOT / ".github" / "workflows" / "official.yml").read_text().split("\n  reported:\n", 1)[1]
    minutes = int(re.search(r"timeout-minutes: (\d+)", job)[1])
    caps = [reported.budget(e, v, LIVE)[1] for e in LIVE["tasks"] for v in ("0.2.0", "0.3.0")]
    assert max(caps) * (1 + evaluate.CAP_MULTIPLIER) <= (minutes - 15) * 60


def test_a_budget_changes_only_from_the_version_it_names():
    e = {**PLAIN, "budgets": {"0.3": {"shots_per_basis": 7}, "0.10": {"reference_cap_seconds": 9}}}
    doc = {"reference_cap_seconds": 600}
    for version, want in (("0.2.0", (300, 600)), ("0.3.0", (7, 600)), ("0.4.1", (7, 600)), ("0.10.0", (300, 9))):
        assert reported.budget(e, version, doc) == want  # the last version reached replaces the task's own keys
    assert reported.budget({**e, "reference_cap_seconds": 60}, "0.2.0", doc) == (300, 60)
    # Every live task has the budget it was reviewed with.
    assert {n["name"]: reported.budget(n, "0.2.0", LIVE) for n in LIVE["tasks"] if "starts_from" not in n} == {
        n["name"]: (n["shots_per_basis"], 600) for n in LIVE["tasks"] if "starts_from" not in n}
    assert {n["name"]: reported.budget(n, "0.3.0", LIVE) for n in LIVE["tasks"] if "starts_from" in n} == {
        "uneven-known.30-4-6": (1000, 1800), "uneven-average.30-4-6": (1000, 1800),
        "outliers-average.30-4-6": (1000, 1800)}


def test_a_retired_task_leaves_new_runs_and_keeps_its_definition_and_pins():
    tracks = sorted({t["id"].split(".")[0] for t in SUITE["tasks"]})
    every = [e["name"] for e in LIVE["tasks"]]
    old = [e["name"] for e in LIVE["tasks"] if "starts_from" not in e]
    assert reported.for_run(tracks, "general", [], "0.2.0") == old and len(old) == 7  # v0.2 runs are as before
    for version in ("0.3.0", "0.10.0", "1.0.0"):
        assert reported.for_run(tracks, "general", [], version) == [
            "uneven-rates.49-1-7", "low-rate.25-1-5", "uneven-known.30-4-6", "uneven-average.30-4-6",
            "outliers-average.30-4-6"]
    # A re-score of an old result looks up each of its models here (evaluate.py, _check_archive).
    pinned, looked_up = reported.manifest(), set()
    for path in (ROOT / "board" / "results").glob("*.json"):
        for name, r in (json.loads(path.read_text())["envelope"].get("reported") or {}).items():
            assert name in every
            for pair in r["models"].values():
                for model, key in ((pair["sampled_from"], "circuit_sha256"), (pair["decoded_with"], "dem_sha256")):
                    assert pinned[model["id"]][key] == model[key], (path.name, model["id"])
                    looked_up.add(name)
    assert {e["name"] for e in LIVE["tasks"] if "retired_from" in e} <= looked_up


def test_the_decode_takes_the_budget_of_the_suite_version(tiny, monkeypatch):
    doc = json.loads((tiny / "reported.json").read_text())
    doc["tasks"][0]["budgets"] = {"0.3": {"shots_per_basis": 40, "reference_cap_seconds": 900}}
    (tiny / "reported.json").write_text(json.dumps(doc))
    for version, shots, cap in (("0.2.0", 300, 600), ("0.3.0", 40, 900)):
        monkeypatch.setattr(evaluate, "suite", lambda version=version: {**SUITE, "version": version})
        r = decode(tiny, "plain.9-1-3")
        assert r["shots_per_basis"] == shots and r["decoders"]["reference"]["cap_seconds"] == cap


def test_a_task_with_one_model_is_sampled_from_it_and_a_drifted_one_is_not():
    for nominal, sampled in reported.models(PLAIN):
        assert nominal is sampled
    assert [(n["id"], s["id"]) for n, s in reported.models(DRIFT)] == [
        (f"drift.9-1-3-{b}-p0.004", f"drift.9-1-3.sampled-{b}-p0.02") for b in "xz"]
    # The shots' noise is spelled out in full: nothing is taken over from the task's own.
    e = {**HERALDED, "sampling": {"p": 0.01}}
    ((nominal, sampled),) = reported.models(e)
    assert "noise" in nominal and not {"noise", "dem_options"} & set(sampled) and sampled["redundancy"] == 0


@pytest.mark.parametrize("change, why", [
    ({"name": "qldpc-memory.72-12-6"}, "is a task of suite.json"), ({"name": "x.A"}, "bad task name"),
    ({"nosie": {}}, "unknown keys"), ({"bases": {}}, "bases must hold"), ({"bases": {"Z": {"p": 1}}}, "bases must hold"),
    ({"sampling": {"noise": {}}}, "sampling needs p"), ({"sampling": {"p": 0.1, "source": {}}}, "may add only"),
    ({"budgets": {"0.3": {"p": 0.1}}}, "budgets maps"), ({"budgets": {"0.3.0": {"shots_per_basis": 1}}}, "budgets maps"),
    ({"budgets": {"0.3": {}}}, "budgets maps"),
    ({"starts_from": "0.3.0"}, "starts_from must be"), ({"starts_from": 0.3}, "starts_from must be"),
    ({"retired_from": "0.3.0"}, "retired_from must be"), ({"retired_from": 0.3}, "retired_from must be"),
    ({"more_tracks": {"surface-memory": "0.3"}}, "more_tracks must give"), ({"more_tracks": {"qldpc-memory": 0.3}}, "more_tracks must give")])
def test_a_malformed_task_is_refused(tmp_path, monkeypatch, change, why):
    (tmp_path / "r.json").write_text(json.dumps({**LIVE, "tasks": [{**PLAIN, **change}]}))
    monkeypatch.setattr(reported, "TASKS", tmp_path / "r.json")
    with pytest.raises(SystemExit, match=why):
        reported.load()


def test_a_name_used_twice_or_unknown_is_refused(tmp_path, monkeypatch):
    (tmp_path / "r.json").write_text(json.dumps({**LIVE, "tasks": [PLAIN, PLAIN]}))
    monkeypatch.setattr(reported, "TASKS", tmp_path / "r.json")
    with pytest.raises(SystemExit, match="twice"):
        reported.load()
    with pytest.raises(SystemExit, match="is not a reported-only task"):
        reported.entry_of("no.such", {"tasks": [PLAIN]})


def test_shots_with_other_detectors_than_the_model_are_refused(tiny):
    pinned = reported.manifest()
    plain, heralded = pinned["plain.9-1-3-z-p0.004"], pinned["erasure.9-1-3-z-p0.004"]
    assert heralded["detectors"] > plain["detectors"]  # one more for every herald
    with pytest.raises(SystemExit, match="cannot be decoded with a model"):
        reported.check_pair("x", plain, heralded)


def test_the_builder_builds_checks_and_pins_the_named_tasks(tiny, monkeypatch, capsys):
    monkeypatch.setattr(build, "TASKS", tiny / "tasks")
    monkeypatch.setattr(build.reported, "TASKS", tiny / "reported.json")
    monkeypatch.setattr(build.reported, "MANIFEST", tiny / "MANIFEST.json")
    (tiny / "tasks" / "drift.9-1-3.sampled-x-p0.02.stim").unlink()
    args = ["--board", "unused", "--no-lint", "--reported"]
    assert build.main([*args, "drift.9-1-3"]) == 0 and "reported-only tasks match" in capsys.readouterr().out
    assert (tiny / "tasks" / "drift.9-1-3.sampled-x-p0.02.stim").exists()
    with pytest.raises(SystemExit, match="pass `all`"):
        build.main([*args, "drift.9-1-3", "--update"])
    m = json.loads((tiny / "MANIFEST.json").read_text())
    m["tasks"]["plain.9-1-3-x-p0.004"]["dem_sha256"] = "0" * 64
    (tiny / "MANIFEST.json").write_text(json.dumps(m))
    assert build.main([*args, "all"]) == 1 and "plain.9-1-3-x-p0.004 dem_sha256" in capsys.readouterr().err


def test_the_live_erasure_task_gives_the_decoder_one_detector_for_every_flag():
    e = reported.entry_of("erasure.49-1-7")
    ranked = json.loads(reported.SUITE_MANIFEST.read_text())["tasks"]
    for nominal, sampled in reported.models(e):
        assert nominal is sampled
        b = nominal["basis"].lower()
        # Seven rounds of 168 CX, and a flag for each qubit of each.
        assert reported.manifest()[nominal["id"]]["detectors"] == ranked[f"surface-memory.49-1-7-{b}-p0.002"]["detectors"] + 2 * 7 * 168


def test_the_live_uneven_task_decodes_with_the_ranked_model_and_samples_another():
    e, pinned = reported.entry_of("uneven-rates.49-1-7"), reported.manifest()
    ranked = json.loads(reported.SUITE_MANIFEST.read_text())["tasks"]
    for nominal, sampled in reported.models(e):
        own = ranked[f"surface-memory.49-1-7-{nominal['basis'].lower()}-p0.002"]
        assert pinned[nominal["id"]]["dem_sha256"] == own["dem_sha256"] != pinned[sampled["id"]]["dem_sha256"]
    # So an entry made for the ranked surface task decodes it, and never the erasure one.
    assert reported.for_run(["surface-memory"], "instance_specific", ["surface-memory.49-1-7"], "0.2.0") == [e["name"]]
    assert reported.for_run(["qldpc-memory"], "instance_specific", ["qldpc-memory.72-12-6"], "0.2.0") == []


def test_a_task_is_decoded_only_from_the_version_it_starts_from():
    doc = {"tasks": [{**PLAIN, "starts_from": "0.3", "retired_from": "0.5", "more_tracks": {"qldpc-memory": "0.4"}}]}
    for version, tracks in (("0.2.9", set()), ("0.3.0", {"surface-memory"}), ("0.4.0", {"surface-memory", "qldpc-memory"}),
                            ("0.5.0", set())):
        assert reported.tracks_of(doc["tasks"][0], version) == tracks
        assert reported.for_run(["surface-memory"], "general", [], version, doc) == ([PLAIN["name"]] if tracks else [])


def test_the_two_live_uneven_qldpc_tasks_differ_only_in_what_the_decoder_knows():
    known, average = (reported.entry_of(f"uneven-{n}.30-4-6") for n in ("known", "average"))
    pinned = reported.manifest()
    for (own, same), (nominal, sampled) in zip(reported.models(known), reported.models(average), strict=True):
        assert own is same
        assert pinned[own["id"]]["circuit_sha256"] == pinned[sampled["id"]]["circuit_sha256"]  # one circuit for both
        assert pinned[own["id"]]["dem_sha256"] != pinned[nominal["id"]]["dem_sha256"]
        assert "noise" not in nominal and nominal["p"] == sampled["p"] == own["p"]  # the ranked noise at the mean rate
    assert all(known[k] == average[k] for k in ("starts_from", "track", "code", "p", "shots_per_basis", "reference_cap_seconds"))


def test_the_live_outlier_task_gives_the_decoder_the_even_model_of_the_uneven_one():
    e, average = (reported.entry_of(f"{n}-average.30-4-6") for n in ("outliers", "uneven"))
    pinned = reported.manifest()
    for (nominal, sampled), (other, _) in zip(reported.models(e), reported.models(average), strict=True):
        assert pinned[nominal["id"]]["dem_sha256"] == pinned[other["id"]]["dem_sha256"]  # the same model of even noise
        assert pinned[sampled["id"]]["noise"] == e["sampling"]["noise"] and sampled["p"] == nominal["p"]


def test_every_surface_baseline_reads_a_decomposed_erasure_model_and_belief_propagation_uses_the_flags():
    sys.path.insert(0, str(ROOT / "baselines"))
    import baselines
    task = {**reported.tasks(HERALDED)[0], "track": "surface-memory", "p": 0.03,
            "noise": reported.entry_of("erasure.49-1-7")["noise"]}
    circuit = build.noisy(stim.Circuit(build.source_circuit(task, None, None)[0]), task["p"], task["noise"])
    dem = stim.DetectorErrorModel(build.dem_text(circuit.detector_error_model(**build.dem_options(task))))
    dets, obs = circuit.compile_detector_sampler(seed=5).sample(400, separate_observables=True, bit_packed=True)
    failures = {}
    for b in (b for b in SUITE["baselines"].values() if "surface-memory" in b["tracks"]):
        decoder = getattr(baselines, b["module"].split(":")[1]).compile_decoder_for_dem(dem=dem)
        failures[b["module"]] = int((decoder.decode_shots_bit_packed(bit_packed_detection_event_data=dets) != obs).sum())
    matching = failures.pop("baselines:pymatching")  # it reads the flags as detectors of their own, linked to nothing
    assert len(failures) == 4 and max(failures.values()) < 0.7 * matching, (failures, matching)


def test_the_live_si1000_task_has_the_published_rates():
    e = reported.entry_of("si1000.30-4-6")
    assert e["noise"]["rates"] == {"gate1": 0.1, "gate2": 1, "reset": 2, "measure": 5, "idle": 0.1, "idle_readout": 2}
    assert [n["basis"] for n, s in reported.models(e) if n is s] == ["X", "Z"]
    # It is not the smoke check's model of the same code, so passing that check says nothing about it.
    ranked = {r["dem_sha256"] for r in json.loads(reported.SUITE_MANIFEST.read_text())["tasks"].values()}
    assert not ranked & {reported.manifest()[t["id"]]["dem_sha256"] for t in reported.tasks(e)}


def test_the_live_biased_task_runs_on_the_memory_that_its_favoured_errors_break():
    e = reported.entry_of("biased.48-4-7")
    ((nominal, sampled),) = reported.models(e)
    assert nominal is sampled and nominal["basis"] == "X" and e["noise"]["bias"] == 10
    # Z errors flip an X observable. On one qubit, 10 of 11 errors are Z.
    x, y, z = build._channels(e["noise"], 0.011, 1)[0][1]
    assert z == pytest.approx(10 * (x + y))


def test_the_live_low_rate_task_is_the_ranked_noise_at_half_the_ranked_rate():
    e, ranked = reported.entry_of("low-rate.25-1-5"), json.loads(reported.SUITE_MANIFEST.read_text())["tasks"]
    assert "noise" not in e and e["p"] == next(t["p"] for t in SUITE["tasks"] if t["code"] == "49-1-7") / 2
    # The circuit the single-fault gate uses.
    for t in reported.tasks(e):
        assert reported.manifest()[t["id"]]["dem_sha256"] == ranked[f"surface-memory.25-1-5-{t['basis'].lower()}-p0.001"]["dem_sha256"]


# ---------------------------------------------------------------- never ranked

def test_no_reader_of_the_ranked_tasks_takes_a_reported_one(tmp_path, monkeypatch):
    # Even one put into suite.json by mistake, under its own role.
    common, cli = by_path("freeze_common", "freeze/common.py"), by_path("cli_decoder", "cli/decoder.py")
    baselines = by_path("freeze_make_baselines", "freeze/make_baselines.py")
    ranked = evaluate.ranked_tasks()
    doc = {**SUITE, "tasks": SUITE["tasks"] + [t for e in ENTRIES for t in reported.tasks(e)]}
    (tmp_path / "suite").mkdir()
    (tmp_path / "suite" / "suite.json").write_text(json.dumps(doc))
    shutil.copytree(ROOT / "board", tmp_path / "board")
    monkeypatch.setattr(evaluate, "suite", lambda: doc)
    monkeypatch.setattr(official, "SUITE", tmp_path / "suite" / "suite.json")
    monkeypatch.setattr(common, "suite", lambda: doc)
    assert evaluate.ranked_tasks() == official.ranked_tasks() == ranked and set(common.ranked_task_names()) <= set(ranked)
    assert [t for t, _ in cli.ranked_tasks(doc)] == ranked == check_submissions_format.ranked_tasks(str(tmp_path))
    assert list(site_data.load_board(tmp_path)["tasks"]) == ranked
    source_text = pathlib.Path(baselines.__file__).read_text()
    assert 't["role"] in ("scored", "reference")' in source_text and "reported" not in source_text


# ---------------------------------------------------------------- the plan

@pytest.fixture
def prepare(tiny, tmp_path, monkeypatch):
    board = tmp_path / "board"
    (board / "results").mkdir(parents=True)
    (board / "attempts.json").write_text('{"attempts": []}')
    (board / "leaders.json").write_text(initial_leaders.text())
    monkeypatch.setattr(official, "BOARD", board)
    monkeypatch.setattr(official, "SUBMISSIONS", tmp_path / "submissions")
    monkeypatch.setattr(official, "SUITE", tmp_path / "suite.json")

    def run(version, regime="general", tracks=("qldpc-memory", "surface-memory")):
        (tmp_path / "suite.json").write_text(json.dumps({**SUITE, "version": version}))
        shutil.rmtree(tmp_path / "cand", ignore_errors=True)
        cand = tmp_path / "cand" / "submissions" / "my-decoder"
        shutil.copytree(ROOT / "submissions" / "baseline-bplsd0", cand)
        doc = json.loads((cand / "submission.json").read_text())
        doc.pop("baseline")
        tasks = [t for t in doc["task_ids"] if t.startswith(tuple(tracks))]
        doc.update(submission_id="my-decoder", authors=["@alice"], training_regime=regime, task_ids=tasks,
                   track_id="all" if len(tracks) > 1 else tracks[0])
        (cand / "submission.json").write_text(json.dumps(doc, indent=1, ensure_ascii=False) + "\n")
        redeclare(cand, version)
        out = tmp_path / "plan.json"
        official.main(["prepare", "--candidate", str(tmp_path / "cand"), "--id", "my-decoder", "--commit", "ab" * 20,
                       "--out", str(out)])
        return out
    return run


@pytest.mark.parametrize("version", ["0.1.0-draft", "0.1.0", "0.1.9"])
def test_nothing_is_planned_before_v0_2(prepare, capsys, version):
    out = prepare(version)
    assert "reported" not in json.loads(out.read_text())
    capsys.readouterr()
    official.main(["reported", "--plan", str(out)])
    assert json.loads(capsys.readouterr().out) == {"include": []}


def test_from_v0_2_a_general_entry_gets_the_tasks_of_its_tracks(prepare, capsys):
    out = prepare("0.2.0")
    plan = json.loads(out.read_text())
    assert plan["reported"] == NAMES
    assert not set(NAMES) & (set(plan["tasks"]) | set(plan["claims"]) | set(plan["shards"]))
    capsys.readouterr()
    official.main(["reported", "--plan", str(out)])
    assert json.loads(capsys.readouterr().out) == {"include": [{"task": n} for n in NAMES]}
    assert json.loads(prepare("0.2.0", tracks=["surface-memory"]).read_text())["reported"] == NAMES[:2]


def test_a_task_is_open_to_another_track_from_the_version_it_names(prepare, tiny):
    doc = json.loads((tiny / "reported.json").read_text())
    doc["tasks"] = [PLAIN, {**HERALDED, "more_tracks": {"surface-memory": "0.3"}}]
    (tiny / "reported.json").write_text(json.dumps(doc))
    for version, names in (("0.2.9", [NAMES[0]]), ("0.3.0", [NAMES[0], NAMES[2]]), ("0.10.0", [NAMES[0], NAMES[2]])):
        assert json.loads(prepare(version, tracks=["surface-memory"]).read_text())["reported"] == names
        assert json.loads(prepare(version, tracks=["qldpc-memory"]).read_text())["reported"] == [NAMES[2]]
        assert json.loads(prepare(version).read_text())["reported"] == [NAMES[0], NAMES[2]]  # once, for both tracks


def test_an_instance_specific_entry_gets_only_tasks_with_the_model_of_one_it_declares(prepare, tiny, monkeypatch):
    assert "reported" not in json.loads(prepare("0.2.0", "instance_specific").read_text())
    # DRIFT's model, as if it were the declared surface task's own.
    pinned = reported.manifest()
    (tiny / "suite-manifest.json").write_text(json.dumps({"tasks": {
        f"surface-memory.49-1-7-{b}-p0.002": pinned[f"drift.9-1-3-{b}-p0.004"] for b in "xz"}}))
    doc = json.loads((tiny / "reported.json").read_text())
    doc["tasks"] = [DRIFT, HERALDED]
    (tiny / "reported.json").write_text(json.dumps(doc))
    monkeypatch.setattr(reported, "SUITE_MANIFEST", tiny / "suite-manifest.json")
    assert json.loads(prepare("0.2.0", "instance_specific").read_text())["reported"] == ["drift.9-1-3"]
    assert "reported" not in json.loads(prepare("0.2.0", "instance_specific", ["qldpc-memory"]).read_text())


# ---------------------------------------------------------------- the decode, the envelope and the re-score

def decode(root, name, submission=ROOT / "baselines", decoder="baselines:bplsd"):
    out = root / "results"
    evaluate.main(["reported", "--submission", str(submission), "--submission-id", "me", "--decoder", decoder,
                   "--task", name, "--image", "none", "--draft-seed", "3", "--out", str(out)])
    return json.loads((out / reported.unit(name) / "result.json").read_text())


def adjudicate(root, names, checks=True, **claim):
    results = root / "results"
    results.mkdir(exist_ok=True)
    (results / "checks.json").write_text(json.dumps({"passed": checks}))
    (root / "claim.json").write_text(json.dumps({"submission_id": "me", "tasks": [], "claims": [],
                                                 "training_regime": "general", "reported": list(names), **claim}))
    evaluate.main(["adjudicate", "--claim", str(root / "claim.json"), "--results", str(results), "--stage", "final",
                   "--checks", str(results / "checks.json"), "--out", str(results)])
    return json.loads((results / "envelope.json").read_text())


def rescore(root, capsys, archive=None):
    capsys.readouterr()
    code = evaluate.main(["rescore", "--archive", str(archive or root / "results"),
                          "--envelope", str(root / "results" / "envelope.json")])
    return code, json.loads(capsys.readouterr().out)["problems"]


def test_every_kind_of_task_is_decoded_reported_archived_and_rescored(tiny, capsys):
    results = {n: decode(tiny, n) for n in NAMES}
    pinned = reported.manifest()
    for name, r in results.items():
        own, ref = r["decoders"]["claimant"], r["decoders"]["reference"]
        # The same decoder on the same shots.
        assert own["pooled"] == ref["pooled"] and r["paired"] == {"wins": 0, "losses": 0}, name
        assert own["pooled"]["shots"] == 300 * len(r["models"]) and ref["id"] == LIVE["reference"]["id"]
        assert ref["cap_seconds"] == LIVE["reference_cap_seconds"]
        for tid, m in r["models"].items():
            src = m["sampled_from"]["id"]
            assert (src == tid) is (name != "drift.9-1-3") and r["mismatched"] is (src != tid)
            assert m["sampled_from"]["circuit_sha256"] == pinned[src]["circuit_sha256"]
            assert m["decoded_with"] == {"id": tid, "dem_sha256": pinned[tid]["dem_sha256"]}

    env = adjudicate(tiny, NAMES)
    assert env["reported"] == results
    official.main(["archive", "--results", str(tiny / "results"), "--out", str(tiny / "a.tar.gz")])
    assert rescore(tiny, capsys, tiny / "a.tar.gz") == (0, [])


def test_a_mismatched_task_samples_the_drifted_circuit_and_decodes_with_the_nominal_model(tiny, monkeypatch):
    given = []
    real = evaluate.Runner.run

    def spy(self, submission, decoder, models, dets, cap):
        given.append(models)
        return real(self, submission, decoder, models, dets, cap)
    monkeypatch.setattr(evaluate.Runner, "run", spy)
    decode(tiny, "drift.9-1-3")
    for models in given:  # the reference and the entry alike
        assert models == {b: (tiny / "tasks" / f"drift.9-1-3-{b}-p0.004.dem").read_text() for b in "xz"}
    assert len(given) == 2
    arrays = tiny / "results" / "reported.drift.9-1-3" / "arrays"
    for i, b in enumerate("xz"):
        circuit = stim.Circuit.from_file(str(tiny / "tasks" / f"drift.9-1-3.sampled-{b}-p0.02.stim"))
        want, _ = circuit.compile_detector_sampler(seed=3 + i).sample(300, separate_observables=True, bit_packed=True)
        assert np.array_equal(np.load(arrays / f"drift.9-1-3-{b}-p0.004.dets.npy"), want)


def test_a_model_or_sampling_circuit_that_is_not_the_pinned_one_is_refused(tiny):
    for name in ("drift.9-1-3-x-p0.004.dem", "drift.9-1-3.sampled-x-p0.02.stim"):
        path = tiny / "tasks" / name
        text = path.read_text()
        path.write_text(text + "\n")
        with pytest.raises(SystemExit, match="not the pinned bytes"):
            decode(tiny, "drift.9-1-3")
        path.write_text(text)


def test_the_rescore_finds_a_changed_mask_and_a_changed_pin(tiny, capsys):
    decode(tiny, "drift.9-1-3")
    adjudicate(tiny, ["drift.9-1-3"])
    assert rescore(tiny, capsys) == (0, [])
    text = (tiny / "MANIFEST.json").read_text()
    m = json.loads(text)
    m["tasks"]["drift.9-1-3.sampled-x-p0.02"]["circuit_sha256"] = "0" * 64
    (tiny / "MANIFEST.json").write_text(json.dumps(m))
    code, problems = rescore(tiny, capsys)
    assert code == 1 and "REPORTED_MANIFEST" in problems[0]
    (tiny / "MANIFEST.json").write_text(text)
    mask = tiny / "results" / "reported.drift.9-1-3" / "arrays" / "drift.9-1-3-x-p0.004.fail-claimant.npy"
    np.save(mask, np.load(mask) ^ 1)
    code, problems = rescore(tiny, capsys)
    assert code == 1 and any("does not match its hash" in p for p in problems)


def crash(root):
    (root / "crash").mkdir()
    (root / "crash" / "decoder.py").write_text("raise RuntimeError('no')\n")
    return root / "crash"


def test_an_entry_or_a_reference_that_fails_is_dnf_and_the_job_still_ends(tiny, monkeypatch, capsys):
    r = decode(tiny, "plain.9-1-3", crash(tiny), "decoder:d")
    assert r["decoders"]["claimant"]["dnf"] and not r["decoders"]["reference"]["dnf"] and "paired" not in r
    real = evaluate.decode_entry
    for status in ("timeout", "exited"):
        def fake(run, e, tids, dets, cap, status=status):
            if not calls:  # the reference runs first
                calls.append(1)
                return {"preds": None, "error": status, "status": status, "wall_seconds": 1.0, "peak_memory_bytes": None}
            return real(run, e, tids, dets, cap)
        calls = []
        monkeypatch.setattr(evaluate, "decode_entry", fake)
        r = decode(tiny, "plain.9-1-3")
        own, ref = r["decoders"]["claimant"], r["decoders"]["reference"]
        assert ref["dnf"] and ref["timed_out"] is (status == "timeout") and not own["dnf"] and "paired" not in r
        assert own["cap_seconds"] == evaluate.CAP_MULTIPLIER * LIVE["reference_cap_seconds"]
        adjudicate(tiny, ["plain.9-1-3"])
        assert rescore(tiny, capsys) == (0, [])


# ---------------------------------------------------------------- the verdict does not move

T = "qldpc-memory.72-12-6"


def ranked_result(root, stage, claimant, leader):
    """A ranked result of T with the given failures per basis, as the claimant's job writes it."""
    n, tids = 1000, [f"{T}-{b}-p0.004" for b in "xz"]
    d = root / "results" / f"{T}.{stage}" / "arrays"
    d.mkdir(parents=True, exist_ok=True)
    r = {"label": "draft", "task": T, "stage": stage, "regime": "instance_specific", "shots_per_basis": n, "cap_seconds": 1.0,
         "rerun_of_dnf": False, "leader_is_only": False, "leader_only": False, "leader_rerun_of_dnf": False,
         "claimant": "me", "leader": "best", "leader_is": None, "arrays": {}, "decoders": {}, "sealed": {"seeds": {}},
         "environment": {}, "evaluator": {}, "all_zeros_failures": 2 * n}
    dets, obs = np.zeros((n, 1), np.uint8), np.full((n, 2), 255, np.uint8)
    for tid in tids:
        np.save(d / f"{tid}.dets.npy", dets)
        np.save(d / f"{tid}.obs.npy", obs)
        r["arrays"][tid] = {"dets_sha256": evaluate.sha_array(dets), "obs_sha256": evaluate.sha_array(obs)}
    for role, k in (("claimant", claimant), ("leader", leader)):
        mask = np.packbits(np.arange(n) < k, bitorder="little")
        bases = {}
        for tid in tids:
            np.save(d / f"{tid}.fail-{role}.npy", mask)
            bases[tid] = {"failures": k, "shots": n, "mask_sha256": evaluate.sha_array(mask)}
        r["decoders"][role] = {"id": {"claimant": "me", "leader": "best"}[role], "dnf": False, "error": None, "bases": bases,
                               "wall_seconds": 1.0, "peak_memory_bytes": 1,
                               "pooled": {"failures": 2 * k, "shots": 2 * n, "lfr": k / n, "wilson95": [0, 1], "cp_upper95": None}}
    r["paired"] = {"wins": 2 * (leader - claimant), "losses": 0}
    (d.parent / "result.json").write_text(json.dumps(r))


@pytest.mark.parametrize("claimant, wins", [(50, True), (195, False)])
def test_a_ranked_verdict_is_the_same_whatever_the_reported_tasks_did(tiny, capsys, claimant, wins):
    live = ROOT / "suite" / "tasks"
    for f in live.glob(f"{T}-*"):
        shutil.copy(f, tiny / "tasks")
    shutil.copy(live / "MANIFEST.json", tiny / "tasks")
    if not (tiny / "tasks" / f"{T}-x-p0.004.dem").exists():
        pytest.skip("the suite is not built")
    for stage in "AB":
        ranked_result(tiny, stage, claimant, 200)
    claim = {"tasks": [T], "claims": [T], "training_regime": "instance_specific", "shards": {T: 1}}
    adjudicate(tiny, [], **claim)
    base = json.loads((tiny / "results" / "envelope.json").read_text())
    assert base["verdicts"][T]["significant_record"] is wins and "reported" not in base
    assert rescore(tiny, capsys) == (0, [])
    # One finished, one crashed and one lost.
    decode(tiny, "plain.9-1-3")
    decode(tiny, "drift.9-1-3", crash(tiny), "decoder:d")
    refused = tiny / "results" / "reported.drift.9-1-3" / "result.json"
    assert "RuntimeError" in json.loads(refused.read_text())["decoders"]["claimant"]["error"]  # the board shows it
    env = adjudicate(tiny, NAMES, **claim)
    assert "missing" in env["reported"]["erasure.9-1-3"] and env["reported"]["drift.9-1-3"]["decoders"]["claimant"]["dnf"]
    assert env["family"] == evaluate.ranked_tasks() and not set(NAMES) & set(env["stage_a"])
    skip = {"reported", "claim", "envelope_sha256"}
    assert {k: v for k, v in env.items() if k not in skip} == {k: v for k, v in base.items() if k not in skip}
    assert rescore(tiny, capsys) == (0, [])
    # What stage A decides reads none of it either, and no stage's job list does.
    evaluate.main(["adjudicate", "--claim", str(tiny / "claim.json"), "--results", str(tiny / "results"), "--stage", "A",
                   "--out", str(tiny / "a")])
    assert "reported" not in json.loads((tiny / "a" / "stage-a.json").read_text())
    capsys.readouterr()
    official.main(["dnf", "--results", str(tiny / "results"), "--stage", "A"])
    assert json.loads(capsys.readouterr().out) == {"include": []}


def test_reported_results_make_nothing_valid_and_failed_checks_report_none(tiny):
    decode(tiny, "plain.9-1-3")
    env = adjudicate(tiny, ["plain.9-1-3"])
    assert env["valid"] is False and env["valid_tasks"] == {} and env["tasks"] == {}
    assert "reported" not in adjudicate(tiny, ["plain.9-1-3"], checks=False)
