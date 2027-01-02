"""The logical-gates track, from suite version 0.3: its checks, its envelope and its pages, on a transversal CNOT task."""

import importlib.util
import json
import pathlib
import shutil
import sys
import types

import numpy as np
import pytest
import stim

ROOT = pathlib.Path(__file__).resolve().parent.parent
for d in ("baselines", "evaluator", "runner", "site", "suite"):
    sys.path.insert(0, str(ROOT / d))
import baselines  # noqa: E402
import check_submissions_format  # noqa: E402  (verify/ is on the path, see conftest.py)
import evaluate  # noqa: E402
import held_out  # noqa: E402
import known_answer  # noqa: E402
import site_data  # noqa: E402
import site_pages  # noqa: E402
import test_validity_checks as gate  # noqa: E402



def by_path(name, path):
    """suite/build.py and site/build.py share a module name, so each is loaded from its own file."""
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


suite_build = by_path("suite_build", "suite/build.py")
SUITE = json.loads((ROOT / "suite" / "suite.json").read_text())
NEXT = json.loads((ROOT / "suite" / "next.json").read_text())
TRACK = "logical-gates"
CNOT, LARGER, QLDPC = f"{TRACK}.50-2-5", f"{TRACK}.98-2-7", "qldpc-memory.48-4-7"
SIZES = {CNOT: (480, 2), LARGER: (576, 2)}
LARGER_MODELS = [t for t in NEXT["tasks"] + SUITE["tasks"] if t["id"].startswith(LARGER)]
RANKED = [{"id": f"{CNOT}-{b.lower()}-p0.003", "track": TRACK, "code": "50-2-5", "basis": b, "p": 0.003, "role": "scored",
           "source": {"generator": f"transversal_cnot:surface_{b.lower()}", "distance": 5, "before": 5, "after": 5},
           "emlint": {"circuit_role": "transversal_cnot"}} for b in "XZ"]


def suite():
    """The suite as version 0.3 will have it: with a ranked transversal CNOT, and the gate's larger one."""
    s = json.loads(json.dumps(SUITE))
    s["version"], s["out_of_suite_gate_tasks"] = "0.3.0", [t["id"] for t in LARGER_MODELS]
    known = {t["id"] for t in s["tasks"]}
    s["tasks"] += [t for t in RANKED + LARGER_MODELS if t["id"] not in known]
    for source in (s, s["time_categories"]["1x"]):
        source["shots_per_basis"][CNOT], source["cap_seconds"][CNOT] = 1000, 9000
    return s


@pytest.fixture(scope="module")
def models(tmp_path_factory):
    """The CNOT circuits and models, built here, next to the suite's."""
    tasks, was = tmp_path_factory.mktemp("tasks"), suite_build.TASKS
    suite_build.TASKS = tasks
    try:
        built = suite_build.build(None, check_lint=False, tasks=RANKED + LARGER_MODELS)
    finally:
        suite_build.TASKS = was
    for path in (ROOT / "suite" / "tasks").glob("*"):
        if (path.suffix in (".stim", ".dem") or path.name == "MANIFEST.json") and not (tasks / path.name).exists():
            (tasks / path.name).symlink_to(path)
    return types.SimpleNamespace(path=tasks, built=built["tasks"])


@pytest.fixture
def world(monkeypatch, models):
    s = suite()
    monkeypatch.setattr(evaluate, "suite", lambda: s)
    monkeypatch.setattr(evaluate, "check_manifest", lambda: None)
    monkeypatch.setattr(evaluate, "TASKS", models.path)
    monkeypatch.setattr(evaluate, "TWO_FAULT_SINCE", (9, 0))  # the table decoder here fails it: test_two_faults.py
    monkeypatch.setattr(gate, "size", lambda t, was=gate.size: SIZES.get(t) or was(t))


# ---------------------------------------------------------------- the checks


def test_a_sound_general_entry_is_checked_on_its_task_a_larger_cnot_and_the_surface_codes(tmp_path, world):
    code, rec = gate.checks(tmp_path, [CNOT, f"{CNOT}.1x"], "general")
    assert code == 0, rec["checks"]
    assert set(rec["checks"]) == {"known_answer", "smoke", "unseen_model", "out_of_suite_gate"} and rec["tracks"] == [TRACK]
    assert rec["checks"]["out_of_suite_gate"]["model"] == LARGER
    assert rec["checks"]["out_of_suite_gate"]["single_faults"] == {"correct": 200, "faults": 200}
    assert set(rec["checks"]["known_answer"]["bases"]) == {"x", "z"}  # [[25,1,5]]
    assert list(rec["checks"]["known_answer"]["tasks"]) == [CNOT]
    assert rec["checks"]["known_answer"]["pooled"][TRACK]["faults"] == 200


@pytest.mark.parametrize("broken, failed", [(LARGER, "out_of_suite_gate"), (CNOT, "known_answer")])
def test_a_general_entry_must_decode_the_task_and_the_larger_cnot(tmp_path, world, broken, failed):
    code, rec = gate.checks(tmp_path, [CNOT], "general", broken=[broken])
    assert code == 1 and [k for k, v in rec["checks"].items() if not v["passed"]] == [failed]


def test_an_instance_specific_entry_is_checked_on_its_task_only(tmp_path, world):
    code, rec = gate.checks(tmp_path, [CNOT], "instance_specific", reads=[CNOT])
    assert code == 0 and set(rec["checks"]) == {"known_answer", "smoke"}
    assert rec["checks"]["smoke"]["task"] == f"{CNOT}-z-p0.003"


def test_an_entry_on_another_track_never_meets_a_gate(tmp_path, world):
    code, rec = gate.checks(tmp_path, [QLDPC], "general", broken=[CNOT, LARGER])
    assert code == 0 and "out_of_suite_gate" not in rec["checks"]


def test_the_planned_first_records_pass_the_larger_cnot(models):
    """Serial BP+LSD-0 fails the bar on a distance-3 CNOT, so the check must be on a model it is sound on."""
    for task in LARGER_MODELS:
        dem = stim.DetectorErrorModel((models.path / f"{task['id']}.dem").read_text())
        dets, truth = known_answer.single_fault_shots(dem)
        keep = known_answer.sample_faults(truth, SUITE["known_answer_sample"], 1)
        for decoder in (baselines.bplsd, baselines.relay_n20_g010_sf):
            out = decoder.compile_decoder_for_dem(dem=dem).decode_shots_bit_packed(bit_packed_detection_event_data=dets[keep])
            pred = np.unpackbits(out, axis=1, bitorder="little")[:, :dem.num_observables].astype(bool)
            assert np.all(pred == truth[keep], axis=1).mean() >= known_answer.BAR


def test_the_larger_cnot_is_pinned_undecomposed_and_ranked_nowhere(models):
    assert sorted(NEXT.get("out_of_suite_gate_tasks") or SUITE["out_of_suite_gate_tasks"]) == sorted(t["id"] for t in LARGER_MODELS)
    pinned = {}
    for f in ("NEXT_MANIFEST.json", "tasks/MANIFEST.json"):
        pinned.update(json.loads((ROOT / "suite" / f).read_text())["tasks"])
    for t in LARGER_MODELS:
        assert t["role"] == "out_of_suite" and models.built[t["id"]]["dem_sha256"] == pinned[t["id"]]["dem_sha256"]
        assert pinned[t["id"]]["emlint"]["dem_options"] == {"decompose_errors": False}
    assert not any(n.startswith(LARGER) for n in evaluate.ranked_tasks())


def test_no_held_out_code_is_drawn_for_the_track():
    assert held_out.draw([TRACK], "0.3.0") == []


# ---------------------------------------------------------------- the envelope and the submission


@pytest.mark.parametrize("task, derived", [(CNOT, False), (QLDPC, True)])
def test_a_gate_has_no_figures_of_a_memory(tmp_path, world, task, derived):
    side = lambda f: {"dnf": False, "pooled": {"failures": f, "shots": 2000, "lfr": f / 2000}, "bases": {}}  # noqa: E731
    d = tmp_path / f"{task}.A"
    d.mkdir()
    (d / "result.json").write_text(json.dumps({
        "label": "draft", "task": task, "stage": "A", "regime": "general", "shots_per_basis": 1000, "cap_seconds": 100,
        "rerun_of_dnf": False, "all_zeros_failures": 900, "arrays": {}, "sealed": {"seeds": {}}, "environment": {}, "evaluator": {},
        "decoders": {"claimant": side(90), "leader": side(100)}, "paired": {"wins": 30, "losses": 20}}))
    (tmp_path / "claim.json").write_text(json.dumps({"submission_id": "t", "tasks": [task], "claims": []}))
    evaluate.main(["adjudicate", "--claim", str(tmp_path / "claim.json"), "--results", str(tmp_path), "--stage", "final",
                   "--out", str(tmp_path)])
    row = json.loads((tmp_path / "envelope.json").read_text())["tasks"][task]
    assert ("derived" in row) is derived


def test_every_list_of_tracks_has_the_same_ones():
    assert set(check_submissions_format.TRACKS) == set(site_data.TRACKS) == set(site_data.TRACK_TITLES) == set(suite_build.LINT)
    assert {t["track"] for t in SUITE["tasks"] + NEXT["tasks"]} <= set(check_submissions_format.TRACKS)
    assert all(f'"{t}"' in (ROOT / "cli" / "decoder.py").read_text() for t in check_submissions_format.TRACKS)


# ---------------------------------------------------------------- the board


def test_its_card_and_page_speak_of_a_gate(tmp_path):
    root = tmp_path / "root"
    for d in ("board", "submissions", "freeze", "notes", "fieldnotes", "suite"):
        if (ROOT / d).is_dir():
            shutil.copytree(ROOT / d, root / d, ignore=shutil.ignore_patterns("*.stim", "*.dem", "*.npz", "__pycache__"))
    (root / "suite" / "suite.json").write_text(json.dumps(suite()))
    by_path("site_build", "site/build.py").build(tmp_path / "out", root=root)
    home, page = ((tmp_path / "out" / f).read_text() for f in ("index.html", f"tasks/{CNOT}.html"))
    assert "<h2>Logical gates</h2>" in home and "5 rounds before the gate and 5 after, X and Z bases." in home
    assert "5 before the gate and 5 after" in page and "<dt>X basis</dt>" in page and "memory</dt>" not in page
    assert "Transversal CNOT between two distance-5" in page and "qecchallenge.com/codes/50-2-5" not in page
    assert "6 rounds, X and Z memory." in home  # the other tasks read as before


def test_its_check_is_named_on_an_entrys_page():
    assert site_pages.CHECK_NAMES["out_of_suite_gate"] == "out-of-suite transversal CNOT"
    assert "98.0%" in site_pages._check_rates("out_of_suite_gate", {"bar": 0.98, "bases": {
        "x": {"fraction_correct": {"no_flip": 1.0, "flip": 1.0}}}})
