"""No model of the correctness gate has two single faults with the same syndrome and different answers.

No decoder could get both right, so the single-fault checks (runner/known_answer.py) would be unfair on such a model.
This reads every single fault of every model, today's and the next version's drafts (issue #401)."""

import hashlib
import importlib.util
import json
import pathlib
import sys

import pytest
import stim

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "runner"))
import known_answer  # noqa: E402

spec = importlib.util.spec_from_file_location("suite_build", ROOT / "suite" / "build.py")  # site/ has a build.py too
build = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build)
BUILT = ROOT / "suite" / "tasks"
SUITE, NEXT = (json.loads((ROOT / "suite" / f).read_text())["tasks"] for f in ("suite.json", "next.json"))
PINNED = {i: m for f in ("tasks/MANIFEST.json", "NEXT_MANIFEST.json")
          for i, m in json.loads((ROOT / "suite" / f).read_text())["tasks"].items()}


def ambiguous(dem):
    """How many syndromes come with more than one answer. The empty one counts too: no fault at all gives it, and flips nothing."""
    dets, obs = known_answer.single_fault_shots(dem)
    answers = {bytes(dets.shape[1]): {bytes(obs.shape[1])}}
    for d, o in zip(dets, obs):
        answers.setdefault(d.tobytes(), set()).add(o.tobytes())
    return sum(len(a) > 1 for a in answers.values())


def model(task, monkeypatch):
    """The text of the task's model: as built, or made here from its generator or from a built circuit of its code."""
    path = BUILT / f"{task['id']}.dem"
    if path.is_file():
        return path.read_text()
    if "source" in task:
        circuit = stim.Circuit(build.source_circuit(task, None, None)[0])
    else:
        same = [t for t in SUITE if (t["code"], t["basis"]) == (task["code"], task["basis"]) and not {"noise", "source"} & set(t)
                and (BUILT / f"{t['id']}.stim").is_file()]
        if not same:
            pytest.skip("no circuit of this code is built")
        circuit = stim.Circuit((BUILT / f"{same[0]['id']}.stim").read_text())
        monkeypatch.setattr(build, "P_REF", same[0]["p"])  # the rate its noise has, which the builder replaces
    circuit = build.noisy(circuit, task["p"], task["noise"]) if "noise" in task else build.rescale(circuit, task["p"])
    return build.dem_text(circuit.detector_error_model(**build.dem_options(task)))


@pytest.mark.parametrize("task", SUITE + NEXT, ids=lambda t: t["id"])
def test_every_single_fault_has_one_right_answer(task, monkeypatch):
    text = model(task, monkeypatch)
    assert hashlib.sha256(text.encode()).hexdigest() == PINNED[task["id"]]["dem_sha256"]
    assert ambiguous(stim.DetectorErrorModel(text)) == 0


@pytest.mark.parametrize("faults, count", [
    ("error(0.1) D0 L0\nerror(0.1) D1", 0),
    ("error(0.1) D0 L0\nerror(0.1) D0 L0\nerror(0.2) D1", 0),  # the same answer twice
    ("error(0.1) D0 L0\nerror(0.1) D0\nerror(0.2) D1", 1),
    ("error(0.1) D0 L0\nerror(0.1) D0 D1 ^ D1 L1", 1),  # decomposed: its detectors add up to D0
    ("error(0.1) D0\nerror(0.1) L0", 1),  # a flip that no detector sees
])
def test_an_ambiguous_syndrome_is_counted(faults, count):
    assert ambiguous(stim.DetectorErrorModel(faults)) == count
