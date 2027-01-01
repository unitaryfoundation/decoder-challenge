"""A ranked task with one memory basis (RULES.md, "Both memory bases"), from the decode to the verdict and the board."""

import json
import pathlib
import sys

import numpy as np
import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
for d in ("evaluator", "runner", "site"):
    sys.path.insert(0, str(ROOT / d))
import categories  # noqa: E402
import evaluate  # noqa: E402
import shot_times  # noqa: E402
import site_data  # noqa: E402
import site_limits  # noqa: E402
import site_pages  # noqa: E402

SUITE = json.loads((ROOT / "suite" / "suite.json").read_text())
ONE, TWO = "qldpc-memory.40-4-4", "qldpc-memory.72-12-6"
TID = f"{ONE}-x-p0.003"
SHOTS = 1000
MODEL = "error(0.1) D0 L0\n"


def entry(basis="X", **extra):
    return {"id": f"{ONE}-{basis.lower()}-p0.003", "track": "qldpc-memory", "code": "40-4-4", "basis": basis, "p": 0.003,
            "role": "scored", **extra}


def suite(*models):
    s = json.loads(json.dumps(SUITE))
    s["tasks"] += models or [entry(only_basis=True)]
    s["version"], s["shards"] = "0.3.0", 1
    for source in (s, s["time_categories"]["1x"]):
        source["shots_per_basis"][ONE], source["cap_seconds"][ONE] = SHOTS, 9000
    return s


class Runner:
    """Stands in for the container. An entry fails on the first `wrong[decoder]` shots of each basis."""

    wrong = {"d:x": 50, "baselines:relaybp": 100}

    def __init__(self, image, wd):
        pass

    def run(self, submission, decoder, models, dets, cap_s):
        assert set(models) == set(dets)
        meta = {f"{b}_{k}_seconds": 1.0 for b in dets for k in ("compile", "decode")}
        preds = {b: (np.arange(len(d)) < self.wrong.get(decoder, 0))[:, None] for b, d in dets.items()}
        return {"preds": preds, "error": None, "status": "exited", "wall_seconds": 1.0 + 2 * len(dets), "peak_memory_bytes": 1,
                "self_reported": meta}


@pytest.fixture
def world(tmp_path, monkeypatch):
    s = suite()
    observables = np.zeros((SHOTS, 1), np.uint8)
    observables[-400:] = 1  # what the all-zeros decoder gets wrong; the entries below are told apart by their own failures

    class Truthful(Runner):
        def run(self, submission, decoder, models, dets, cap_s):
            r = super().run(submission, decoder, models, dets, cap_s)
            r["preds"] = {b: p ^ (dets[b] > 0) for b, p in r["preds"].items()}
            return r

    (tmp_path / "models").mkdir()
    (tmp_path / "models" / "MANIFEST.json").write_text(json.dumps({"tasks": {TID: {"observables": 4}}}))
    for name, value in {"suite": lambda: s, "TASKS": tmp_path / "models", "Runner": Truthful, "check_manifest": lambda: None,
                        "model_text": lambda tid: MODEL, "environment": lambda image: {"cpu_model": "Test CPU"},
                        "environment_cpu": lambda: "Test CPU", "sample": lambda tid, shots, seed: (observables, observables, 1),
                        "leader_for": lambda task, regime: {"submission": "b", "decoder": "baselines:relaybp", "id": "record"}
                        }.items():
        monkeypatch.setattr(evaluate, name, value)
    return tmp_path


def decode(out, stage, *extra):
    evaluate.main(["task", "--submission", "x", "--decoder", "d:x", "--regime", "general", "--submission-id", "t", "--task", ONE,
                   "--stage", stage, "--draft-seed", "1", "--image", "img", "--out", str(out), *extra])
    return json.loads((out / f"{ONE}.{stage}" / "result.json").read_text())


# ---------------------------------------------------------------- the suite


def test_one_basis_must_be_declared_and_two_may_not_be():
    assert {ONE, f"{ONE}.1x"} < set(categories.ranked(suite()))
    assert ONE in categories.ranked(suite(entry("Z", only_basis=True)))
    assert ONE in categories.ranked(suite(entry("X"), entry("Z")))
    for models in ([entry("X")], [entry("X"), entry("X")], [entry("X", only_basis=True), entry("Z")],
                   [entry("X", only_basis=True), entry("Z", only_basis=True)]):
        with pytest.raises(SystemExit, match="an X and a Z model, or one model with|would both be named"):
            categories.ranked(suite(*models))


def test_every_live_task_still_has_both_bases():
    for name in evaluate.ranked_tasks():
        assert [t["basis"] for t in evaluate.task_pair(name)] == ["X", "Z"]


def test_an_unknown_task_is_named(world):
    with pytest.raises(SystemExit, match="no-such.task: no such task"):
        evaluate.task_pair("no-such.task")


# ---------------------------------------------------------------- the evaluator


def test_the_rate_is_over_the_shots_of_the_one_basis(world):
    r = decode(world, "A")
    got = r["decoders"]["claimant"]
    assert list(got["bases"]) == [TID] == list(r["arrays"]) and r["shots_per_basis"] == SHOTS
    assert got["pooled"]["failures"] == 50 and got["pooled"]["shots"] == SHOTS and got["pooled"]["lfr"] == 0.05
    low, high = got["pooled"]["wilson95"]
    assert low < 0.05 < high
    assert r["paired"] == {"wins": 50, "losses": 0} and r["all_zeros_failures"] == 400
    # Serial BP+LSD-0 in that basis alone sets the cap.
    assert got["cap_calibration"]["decode_seconds"] == 1.0


def test_a_claim_on_it_can_become_a_reproduced_record(world):
    for stage in ("A", "B"):
        decode(world, stage)
    (world / "claim.json").write_text(json.dumps({"submission_id": "t", "tasks": [ONE], "claims": [ONE], "training_regime": "general"}))
    (world / "checks.json").write_text(json.dumps({"passed": True}))
    evaluate.main(["adjudicate", "--claim", str(world / "claim.json"), "--results", str(world), "--stage", "final", "--checks",
                   str(world / "checks.json"), "--out", str(world)])
    env = json.loads((world / "envelope.json").read_text())
    v, row = env["verdicts"][ONE], env["tasks"][ONE]
    assert v["significant_record"] and v["reduction_pooled"] == 0.5
    assert list(v["per_basis"]["bases"]) == ["X"] and v["per_basis"]["met"]
    assert row["evidence_level"] == "reproduced" and row["derived"]["per_round_failure_rate"] == pytest.approx(1 - 0.95 ** (1 / 4))
    # The board derives the same level from the counts, and shows the one basis.
    assert row.pop("evidence_level") == site_data.evidence_level({"envelope": env}, ONE)
    assert "in its only basis" in site_pages.basis_facts(v) and "both" not in site_pages.basis_facts(v)
    assert site_pages.per_basis(row).count("class=basis") == 1
    # Short of its declared shots, it is not validated.
    row["claimant"]["pooled"]["shots"] -= 1
    assert site_data.evidence_level({"envelope": env}, ONE) == evaluate.evidence_level(env, ONE) == "correctness_checked"


def test_the_gate_cap_counts_the_bases_of_the_task():
    s = suite()
    s["cap_seconds"][ONE] = 90_000
    # The same number of faults takes the same share of a task's cap, whichever way its shots are split.
    assert evaluate.task_gate_cap(s, ONE, 400, bases=1) == 2 * evaluate.task_gate_cap(s, ONE, 400, bases=2)


def test_the_checks_use_its_only_basis(world):
    class Args:
        regime = "instance_specific"

    assert evaluate.smoke_task(SUITE, Args, [ONE]) == TID
    assert evaluate.smoke_task(SUITE, Args, [TWO]).startswith(f"{TWO}-z-")


def test_a_second_decode_counts_one_basis(world):
    dets = {TID: np.zeros((SHOTS, 1), np.uint8)}
    first = {"preds": {"x": np.ones((SHOTS, 1), bool)}, "wall_seconds": 1.0}  # differs everywhere
    got = evaluate.redecode(Runner("", ""), {"submission": "x", "decoder": "other"}, [TID], dets, first, 900, 0, 1)
    k = got["shots_per_basis"]
    assert got["differing"] == k and got["reason"].startswith(f"{k} of {k} shots")


def test_the_single_shot_times_take_as_many_shots_from_one_basis():
    d = np.ones((5000, 1), np.uint8)
    assert len(shot_times.shots(d, 1)) - shot_times.WARMUP == 2 * (len(shot_times.shots(d)) - shot_times.WARMUP) == 1000
    assert "p99_seconds" in shot_times.figures({"x": np.ones(1000)})
    assert shot_times.batch({"x_decode_seconds": 5.0}, 100, ["x"]) == {"batch_seconds_per_shot": 0.05}


# ---------------------------------------------------------------- the board


def test_the_expected_failures_count_its_bases(monkeypatch):
    monkeypatch.setattr(site_limits, "leader_rate", lambda *a: (0.1, "draft"))
    s = suite()
    board = {"suite": s, "tasks": {ONE: {"bases": {"X": {}}}, TWO: {"bases": {"X": {}, "Z": {}}}}}
    assert site_limits.expected_failures(board, ONE) == pytest.approx(0.1 * SHOTS)
    assert site_limits.expected_failures(board, TWO) == pytest.approx(0.1 * 2 * s["shots_per_basis"][TWO])


def test_its_card_and_page_say_which_basis_it_has():
    import importlib.util
    import shutil
    import tempfile

    spec = importlib.util.spec_from_file_location("site_build", ROOT / "site" / "build.py")  # suite/ has a build.py too
    build = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(build)
    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp) / "root"
        for d in ("board", "submissions", "freeze", "notes", "fieldnotes", "suite"):
            if (ROOT / d).is_dir():
                shutil.copytree(ROOT / d, root / d, ignore=shutil.ignore_patterns("*.stim", "*.dem", "*.npz", "__pycache__"))
        (root / "suite" / "suite.json").write_text(json.dumps(suite()))
        build.build(pathlib.Path(tmp) / "out", root=root)
        home, page, glossary = ((pathlib.Path(tmp) / "out" / f).read_text()
                                for f in ("index.html", f"tasks/{ONE}.html", "glossary.html"))
    assert "4 rounds, X memory only." in home and "6 rounds, X and Z memory." in home
    assert "X memory</dt>" in page and "Z memory</dt>" not in page
    assert "unless its page says it has one" in glossary
