"""suite/color_code.py: the superdense color code circuit of a ranked task of v0.2 (issue #181)."""

import json
import pathlib
import sys

import numpy as np
import pytest
import stim

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "freeze"))
import scout  # noqa: E402  (puts suite/ on the path)
from test_suite_build import build  # noqa: E402

import color_code  # noqa: E402

CANDIDATE = json.loads((ROOT / "freeze" / "scout_color.json").read_text())


def task(basis, d=5, **changes):
    n = (3 * d * d + 1) // 4
    return {"id": f"color-memory.{n}-1-{d}-{basis.lower()}-p0.002", "track": "qldpc-memory", "code": f"{n}-1-{d}",
            "basis": basis, "p": 0.002, "role": "candidate", "redundancy": 0,
            "source": {"generator": f"color_code:superdense_memory_{basis.lower()}", "distance": d, "rounds": d}, **changes}


@pytest.mark.parametrize("d", [3, 5, 7, 9])
def test_the_checks_are_those_of_the_triangular_code(d):
    tiles = color_code.layout(d)
    data = sorted({q for qs in tiles.values() for q in qs})
    n = (3 * d * d + 1) // 4
    assert len(data) == n and len(tiles) == (n - 1) // 2  # as many X checks as Z checks, so k = 1
    assert {len(qs) for qs in tiles.values()} == ({4} if d == 3 else {4, 6})
    H = np.array([[q in qs for q in data] for qs in tiles.values()], dtype=int)
    assert not (H @ H.T % 2).any()  # the X and Z checks are the same sets of qubits, and commute
    for a, qa in tiles.items():  # each data qubit is in at most one check of each color
        assert not any(a != b and a[1] % 3 == b[1] % 3 and set(qa) & set(qb) for b, qb in tiles.items())


@pytest.mark.parametrize("basis", ["X", "Z"])
def test_it_builds_under_the_settings_of_the_qldpc_track(basis, tmp_path, monkeypatch):
    monkeypatch.setattr(build, "TASKS", tmp_path)
    t = task(basis)
    entry = build.build(None, tasks=[t])["tasks"][t["id"]]
    assert entry["generator"] == t["source"] and entry["observables"] == 1
    assert entry["detectors"] == 2 * 9 * 5  # 9 checks a basis, with one detector each per round
    lint = entry["emlint"]
    assert lint["profile"] == "strict-dem" and lint["context"]["expected_redundancy"] == 0
    assert set(lint["circuit"].values()) == set(lint["dem"].values()) == {"pass"}


def test_the_noise_is_the_uniform_recipe_and_only_data_qubits_idle():
    c = color_code.superdense("Z", 0.001, distance=5, rounds=3)
    seen = {i.name for i in c if i.gate_args_copy() and i.name not in build.ANNOTATIONS}
    assert seen == {"X_ERROR", "Z_ERROR", "DEPOLARIZE1", "DEPOLARIZE2", "M", "MX"}
    assert {t.value for i in c if i.name == "DEPOLARIZE1" for t in i.targets_copy()} == set(range(19))
    build.rescale(c, 0.004)  # refuses any other channel or rate
    for layer in build._layers(c.without_noise()):  # no qubit is used twice between two TICKs
        used = [q for i in layer for q in build._qubits(i)]
        assert len(used) == len(set(used))


@pytest.mark.parametrize("basis", ["X", "Z"])
@pytest.mark.parametrize("d", [3, 5, 7])
def test_no_graphlike_fault_set_is_shorter_than_the_distance(d, basis):
    c = color_code.superdense(basis, 0.001, distance=d, rounds=d)
    assert len(c.shortest_graphlike_error(ignore_ungraphlike_errors=True)) == d


@pytest.mark.parametrize("basis", ["X", "Z"])
def test_detectors_carry_their_place_round_and_color(basis):
    c = color_code.superdense(basis, 0.001, distance=5, rounds=4)
    coords = [tuple(int(x) for x in v) for v in c.get_detector_coordinates().values()]
    assert len(set(coords)) == len(coords) == 2 * 9 * 4
    tiles = color_code.layout(5)
    for x, y, r, color in coords:
        assert (x - (color >= 3), y) in tiles and y % 3 == color % 3 and 0 <= r <= 4
    first = {color >= 3 for *_, r, color in coords if r in (0, 4)}
    assert first == {basis == "Z"}  # only the memory basis is known before the first round and after the last


@pytest.mark.parametrize("d, rounds", [(4, 4), (1, 3), (5, 1)])
def test_a_size_it_cannot_make_is_refused(d, rounds):
    with pytest.raises(ValueError, match="odd distance"):
        color_code.superdense("Z", 0.001, distance=d, rounds=rounds)


# ---------------------------------------------------------------- the ranked task: freeze/scout_color.json and suite/suite.json

@pytest.fixture
def color():
    """scout.CONFIG as `--config freeze/scout_color.json` leaves it, and scout.json's again afterwards."""
    default = dict(scout.CONFIG)
    scout.CONFIG.clear()
    scout.CONFIG.update(json.loads(json.dumps(CANDIDATE)))
    yield scout.CONFIG
    scout.CONFIG.clear()
    scout.CONFIG.update(default)


def test_what_is_tuned_and_timed_is_the_task_of_the_suite(color):
    tasks = {t["id"]: t for t in json.loads((ROOT / "suite" / "suite.json").read_text())["tasks"] if t["code"] == "37-1-7"}
    assert len(tasks) == 2
    for stage in ("scout", "timing"):
        cells = {(j["code"], j["p"]) for j in scout.plan(stage)}
        assert cells == {("37-1-7", t["p"]) for t in tasks.values()}
        for code, p in cells:
            for basis in "XZ":
                t = scout.task(code, basis, p)
                ranked = {k: v for k, v in tasks[t["id"]].items() if k != "version"}  # it says nothing of the circuit
                assert {**t, "role": "scored"} == ranked
    assert scout.plan("confirm") == []  # until the scout stage has picked


def test_every_decoder_of_the_config_exists_under_its_name(color):
    for name, target in color["decoders"].items():
        resolved, _ = scout.resolve(name)  # refuses settings under another name
        assert scout.decoder(name) is not None and (isinstance(target, str) or resolved == name)
    assert set(color["timing"]["decoders"]["37-1-7"]) <= set(color["decoders"])


def test_only_a_generated_code_does_without_the_board(color):
    del color["codes"]["37-1-7"]["source"]
    with pytest.raises(SystemExit, match="--board"):
        scout.run_job("scout", "37-1-7", "X", color["scout"]["rates"]["37-1-7"][0], 0, 1, None, "unused")


@pytest.mark.parametrize("basis", ["X", "Z"])
def test_the_candidate_circuit_is_the_pinned_one(basis):
    code = CANDIDATE["codes"]["37-1-7"]
    text, _ = build.source_circuit({"id": "c", "basis": basis, "source": code["source"][basis]}, None, None)
    assert build.sha256(text) == code["source_sha256"][basis]
    dem = stim.Circuit(text).detector_error_model()
    assert (dem.num_detectors, dem.num_observables, dem.num_errors) == (252, 1, {"X": 9941, "Z": 9143}[basis])
