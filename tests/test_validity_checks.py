"""The validity checks (evaluate.py checks) test an entry on what it declares.

Each test runs the real command on a small decoder written here, without a container: these decoders
are trusted. TABLE looks a syndrome up among the model's single faults, so it is right on nearly all of
them at no cost, and it stands in for a sound decoder.
"""

import json
import pathlib
import sys

import numpy as np
import pytest
import stim

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "evaluator"))
sys.path.insert(0, str(ROOT / "runner"))
import evaluate  # noqa: E402
import known_answer  # noqa: E402
import sandbox  # noqa: E402

SUITE = json.loads((ROOT / "suite" / "suite.json").read_text())
MANIFEST = json.loads((ROOT / "suite" / "tasks" / "MANIFEST.json").read_text())["tasks"]
QLDPC = ["qldpc-memory.72-12-6", "qldpc-memory.56-6-7", "qldpc-memory.48-4-7"]
SURFACE = "surface-memory.49-1-7"

TABLE = '''
import numpy as np
import sinter


class Compiled(sinter.CompiledDecoder):
    def __init__(self, dem, broken):
        nd, self.no, self.table = dem.num_detectors, dem.num_observables, {}
        for inst in dem.flattened():
            if inst.type == "error" and not broken:
                d, o = np.zeros(nd, np.uint8), np.zeros(self.no, np.uint8)
                for t in inst.targets_copy():
                    if t.is_relative_detector_id():
                        d[t.val] ^= 1
                    elif t.is_logical_observable_id():
                        o[t.val] ^= 1
                key, p = np.packbits(d, bitorder="little").tobytes(), inst.args_copy()[0]
                if p > self.table.get(key, (0, None))[0]:
                    self.table[key] = (p, o)

    def decode_shots_bit_packed(self, *, bit_packed_detection_event_data):
        none = (0, np.zeros(self.no, np.uint8))
        out = [self.table.get(s.tobytes(), none)[1] for s in bit_packed_detection_event_data]
        return np.packbits(np.array(out, np.uint8), axis=1, bitorder="little")


class Table(sinter.Decoder):
    """READS and BROKEN hold (detectors, observables) of models: it raises on one outside READS, and predicts
    no flip on one in BROKEN."""

    def compile_decoder_for_dem(self, *, dem):
        size = (dem.num_detectors, dem.num_observables)
        if READS is not None and size not in READS:
            raise ValueError(f"this decoder has no weights for a model of size {size}")
        return Compiled(dem, size in BROKEN)


decoder = Table()
'''


def size(task):
    e = next(e for t, e in MANIFEST.items() if t.startswith(task + "-"))
    return (e["detectors"], e["observables"])


def checks(tmp, tasks, regime, reads=None, broken=(), flag=True):
    """(exit code, checks.json) of the checks on a table decoder that reads and breaks on the named codes."""
    sub = tmp / "sub"
    sub.mkdir()
    (sub / "decoder.py").write_text(f"READS = {None if reads is None else [size(t) for t in reads]}\n"
                                    f"BROKEN = {[size(t) for t in broken]}\n{TABLE}")
    (sub / "submission.json").write_text(json.dumps({"task_ids": [f"{t}@0.1.0" for t in tasks]}))
    code = evaluate.main(["checks", "--submission", str(sub), "--decoder", "decoder:decoder", "--regime", regime,
                          "--image", sandbox.UNSANDBOXED, "--out", str(tmp / "out"),
                          *(["--tasks", *tasks] if flag else [])])
    return code, json.loads((tmp / "out" / "checks.json").read_text())


def test_an_instance_specific_qldpc_decoder_need_not_decode_the_surface_code(tmp_path):
    code, rec = checks(tmp_path, QLDPC[:1], "instance_specific", reads=QLDPC[:1])
    assert code == 0 and rec["passed"]
    gate = rec["checks"]["known_answer"]
    assert list(gate["tasks"]) == QLDPC[:1] and "bases" not in gate  # [[25,1,5]] was never run
    assert set(gate["tasks"][QLDPC[0]]["bases"]) == {"x", "z"}
    assert set(rec["checks"]) == {"known_answer", "smoke"}  # the out-of-suite checks are for general entries


@pytest.mark.parametrize("task", [QLDPC[2], SURFACE])
def test_an_instance_specific_entry_is_checked_on_no_code_it_does_not_declare(tmp_path, task):
    # The decoder raises on any other model, the smoke check's usual one included.
    code, rec = checks(tmp_path, [task], "instance_specific", reads=[task])
    assert code == 0, rec["checks"]
    assert rec["checks"]["smoke"]["task"].startswith(task + "-z-")


def test_an_instance_specific_entry_that_cannot_decode_a_declared_task_fails(tmp_path):
    code, rec = checks(tmp_path, QLDPC[:2], "instance_specific", broken=QLDPC[1:2])
    gate = rec["checks"]["known_answer"]
    assert code == 1 and not gate["passed"] and QLDPC[1] in gate["reason"]
    assert gate["tasks"][QLDPC[0]]["passed"] and not gate["tasks"][QLDPC[1]]["passed"]


def test_a_broken_qldpc_decoder_with_a_surface_fallback_fails(tmp_path):
    code, rec = checks(tmp_path, QLDPC, "general", broken=QLDPC)
    gate = rec["checks"]["known_answer"]
    assert code == 1 and not rec["passed"] and not gate["passed"]
    assert all(b["passed"] for b in gate["bases"].values())  # the gate before this one: [[25,1,5]] alone
    for task in QLDPC:
        for b in gate["tasks"][task]["bases"].values():
            assert b["fraction_correct"] == {"no_flip": 1.0, "flip": 0.0} and not b["passed"]


def test_a_general_qldpc_entry_that_only_reads_the_tasks_fails_out_of_suite(tmp_path):
    # Right on every ranked qLDPC task and on every surface code, wrong on a qLDPC code in no task.
    code, rec = checks(tmp_path, QLDPC, "general", broken=["qldpc-memory.30-4-6"])
    assert code == 1
    assert {k: v["passed"] for k, v in rec["checks"].items()} == {
        "known_answer": True, "smoke": True, "unseen_model": True, "out_of_suite_qldpc": False}


def test_a_sound_general_qldpc_entry_passes_with_its_tasks_read_from_submission_json(tmp_path):
    code, rec = checks(tmp_path, QLDPC, "general", flag=False)
    assert code == 0 and rec["tasks"] == QLDPC and rec["tracks"] == ["qldpc-memory"]
    assert rec["checks"]["out_of_suite_qldpc"]["model"] == "qldpc-memory.30-4-6"


def test_a_general_surface_entry_is_asked_what_it_was_asked_before(tmp_path):
    code, rec = checks(tmp_path, [SURFACE], "general")
    assert code == 0 and set(rec["checks"]) == {"known_answer", "smoke", "unseen_model"}
    assert set(rec["checks"]["known_answer"]) == {"passed", "wall_seconds", "bases", "bar"}
    assert rec["checks"]["smoke"]["task"] == SUITE["surface_smoke_task"]


@pytest.mark.parametrize("tasks, reason", [(["qldpc-memory.30-4-6"], "unknown tasks"), ([], "declares no task")])
def test_undeclared_or_unknown_tasks_stop_the_checks(tmp_path, tasks, reason):
    with pytest.raises(SystemExit, match=reason):
        checks(tmp_path, tasks, "general", flag=False)


def test_a_submission_without_declared_tasks_is_refused(tmp_path):
    with pytest.raises(SystemExit, match="pass --tasks"):
        evaluate.main(["checks", "--submission", str(tmp_path), "--decoder", "d:d", "--regime", "general",
                       "--image", sandbox.UNSANDBOXED, "--out", str(tmp_path)])


def test_the_out_of_suite_model_is_undecomposed_and_in_no_task():
    tids = SUITE["out_of_suite_tasks"]
    assert {t["id"] for t in SUITE["tasks"] if t["role"] == "out_of_suite"} == set(tids)
    assert not {t.rsplit("-", 2)[0] for t in tids} & set(evaluate.ranked_tasks())
    for tid in tids:
        text = evaluate.model_text(tid)
        assert "^" not in text
        assert max(len([t for t in line.split() if t.startswith("D")]) for line in text.splitlines()) > 2


def test_the_fault_sample_is_fixed_and_split_by_group():
    _, obs = known_answer.single_fault_shots(stim.DetectorErrorModel(evaluate.model_text(QLDPC[0] + "-x-p0.004")))
    keep = known_answer.sample_faults(obs, 50, 1)
    assert np.array_equal(keep, known_answer.sample_faults(obs, 50, 1)) and len(set(keep)) == 100
    assert obs[keep].any(axis=1).sum() == 50
    assert len(known_answer.sample_faults(obs[:7], 50, 1)) == 7  # a small group is taken whole


def test_the_gate_never_allows_less_time_per_shot_than_the_task():
    shots = 2 * (2 * SUITE["known_answer_sample"] + 1)
    for task in evaluate.ranked_tasks():
        cap = evaluate.task_gate_cap(SUITE, task, shots)
        slowest = SUITE["cap_seconds"][task] * evaluate.CAP_CEILING / (2 * SUITE["shots_per_basis"][task])
        assert cap >= evaluate.GATE_CAP_S and cap >= shots * slowest
    assert evaluate.task_gate_cap({**SUITE, "shots_per_basis": {}}, QLDPC[0], shots) == evaluate.GATE_CAP_S


def test_every_workflow_that_runs_the_checks_passes_the_declared_tasks():
    calls = []
    for wf in sorted((ROOT / ".github" / "workflows").glob("*.yml")):
        text = wf.read_text().replace("\\\n", " ")
        calls += [(wf.name, line) for line in text.splitlines() if "evaluate.py checks" in line]
    assert {name for name, _ in calls} >= {"official.yml", "preflight.yml", "tests.yml"}
    assert not [c for c in calls if " --tasks " not in c[1]]
