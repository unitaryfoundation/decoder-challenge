"""Shots with two faults at once (evaluate.py two_fault_check), from suite version 0.3 (issue #395).

The table decoder of test_validity_checks.py holds every single fault and decodes nothing else. It passes every other
check, and must fail this one. PyMatching, a real decoder, must pass.
"""

import json
import pathlib
import sys

import numpy as np
import pytest
import stim

ROOT = pathlib.Path(__file__).resolve().parent.parent
for part in ("evaluator", "runner", "site"):
    sys.path.insert(0, str(ROOT / part))
import evaluate  # noqa: E402
import known_answer  # noqa: E402
import sandbox  # noqa: E402
import site_pages  # noqa: E402
import test_validity_checks as gate  # noqa: E402

SUITE = json.loads((ROOT / "suite" / "suite.json").read_text())
SURFACE, SMALL = "surface-memory.49-1-7", "surface-memory.25-1-5"
MATCHING = "import sinter\n\ndecoder = sinter.BUILT_IN_DECODERS['pymatching']\n"


@pytest.fixture
def v03(monkeypatch):
    monkeypatch.setattr(evaluate, "suite", lambda: {**SUITE, "version": "0.3.0"})


def checks(tmp_path, source, regime="general", *extra):
    sub = tmp_path / "sub"
    sub.mkdir(exist_ok=True)
    (sub / "decoder.py").write_text(source)
    code = evaluate.main(["checks", "--submission", str(sub), "--decoder", "decoder:decoder", "--regime", regime, "--image",
                          sandbox.UNSANDBOXED, "--out", str(tmp_path / "out"), "--tasks", SURFACE, *extra])
    return code, json.loads((tmp_path / "out" / "checks.json").read_text())


def test_a_table_of_single_faults_passes_everything_else_and_fails_here(tmp_path, v03):
    code, rec = checks(tmp_path, f"READS, BROKEN = None, []\n{gate.TABLE}")
    assert code == 1 and [k for k, v in rec["checks"].items() if not v["passed"]] == ["two_faults"]
    two = rec["checks"]["two_faults"]
    assert list(two["models"]) == [SMALL] and two["shots_per_basis"] == 500 and two["bar"] == 0.98
    assert max(two["models"][SMALL]["correct"].values()) < 450 and SMALL in two["reason"]
    assert "two faults at once" in site_pages.checklist({"two_faults": two})


def test_a_real_decoder_passes_and_its_seed_draws_the_same_shots(tmp_path, v03):
    code, rec = checks(tmp_path, MATCHING)
    two = rec["checks"]["two_faults"]
    assert code == 0, rec["checks"]
    assert set(two["models"][SMALL]["correct"]) == {"x", "z"}
    _, again = checks(tmp_path, MATCHING, "general", "--two-fault-seed", str(two["seed"]))
    strip = [{**c, "models": {k: {**m, "wall_seconds": 0} for k, m in c["models"].items()}}
             for c in (two, again["checks"]["two_faults"])]
    assert strip[0] == strip[1]
    _, other = checks(tmp_path, MATCHING)
    assert other["checks"]["two_faults"]["seed"] != two["seed"]  # a fresh one for each run


def test_v0_2_does_not_ask(tmp_path):
    code, rec = checks(tmp_path, MATCHING)
    assert SUITE["version"].startswith("0.2") and code == 0 and "two_faults" not in rec["checks"]


def test_a_decoder_that_gives_no_answer_fails_with_its_reason(monkeypatch, v03):
    class Run:
        def run(self, *a):
            return {"preds": None, "error": "no result within the 3600 s cap", "wall_seconds": 3600.0}
    args = type("A", (), {"regime": "general", "two_fault_seed": 1, "submission": None, "decoder": None})
    two = evaluate.two_fault_check(Run(), evaluate.suite(), args, [SURFACE])
    assert not two["passed"] and "no result" in two["reason"] and "no result" in site_pages.checklist({"two_faults": two})


def test_the_bar_allows_ten_mistakes_in_a_basis(monkeypatch, v03):
    def passed(wrong):
        class Run:
            def run(self, submission, decoder, models, dets, cap):
                preds = {b: known_answer.two_fault_shots(stim.DetectorErrorModel(t), 500, 1)[1] for b, t in models.items()}
                preds["x"][:wrong] ^= True
                return {"preds": preds, "error": None, "wall_seconds": 1.0}
        args = type("A", (), {"regime": "general", "two_fault_seed": 1, "submission": None, "decoder": None})
        return evaluate.two_fault_check(Run(), evaluate.suite(), args, [SURFACE])["passed"]
    assert passed(0) and passed(10) and not passed(11)


def models(regime, *tasks):
    return list(evaluate.two_fault_models(SUITE, type("A", (), {"regime": regime}), list(tasks)))


def test_one_code_per_track():
    color, q = "color-memory.37-1-7", "qldpc-memory."
    assert models("general", q + "72-12-6", q + "48-4-7") == [SMALL, q + "30-4-6"]
    assert models("general", SURFACE, color) == [SMALL, "color-memory.19-1-5"]
    assert models("general", color) == ["color-memory.19-1-5"]  # no surface code for an entry on color codes only
    assert models("instance_specific", q + "102-8-6", q + "72-12-6", q + "72-12-6.1x") == [q + "72-12-6"]
    assert set(models("instance_specific", q + "130-14-6", SURFACE, color)) == {q + "130-14-6", SURFACE, color}


def test_the_shots_are_two_different_faults_drawn_by_their_probability():
    dem = stim.DetectorErrorModel("error(0.3) D0 L0\nerror(0.3) D1\nerror(0.0001) D2")
    dets, obs = known_answer.two_fault_shots(dem, 300, 5)
    bits = np.unpackbits(dets, axis=1, bitorder="little")[:, :3]
    assert (bits.sum(axis=1) == 2).all()  # never the same fault twice
    assert np.array_equal(obs[:, 0], bits[:, 0] == 1) and bits[:, 2].sum() < 10
