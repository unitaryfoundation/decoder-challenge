"""suite/chamon.py: the memory circuits of Chamon's code, which is not CSS of the
reported-only task noncss-memory.108-12-6 (issue #198)."""

import hashlib
import pathlib
import sys

import numpy as np
import pytest
import stim

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "evaluator"))
import reported  # noqa: E402
from test_suite_build import build  # noqa: E402  (puts suite/ on the path)

import chamon  # noqa: E402

# The circuits whose distance scouting/noncss/exact_distance.py and faults.cpp proved to be 6, at p = 0.001.
PROVEN = {"X": "8d3ee113f471be9411e129e6cee90c798ad282410f4e4274e639046c0fec861a",
          "Z": "9eeeca6d08f3b074f1ab8e9abb0e6a042b1ac76b4530a66c3694965d26d5db09"}


NAME = "noncss-memory.108-12-6"


def task(basis):
    return next(nominal for nominal, _ in reported.models(reported.entry_of(NAME)) if nominal["basis"] == basis)


def paulis(distance):
    """The checks as Pauli strings over the data qubits, from the definition alone."""
    data, checks = chamon.layout(distance)
    index = {s: i for i, s in enumerate(data)}
    out = []
    for s in checks:
        p = stim.PauliString(len(data))
        for axis in range(3):
            for sign in (1, -1):
                p[index[chamon.neighbour(s, axis, sign, distance)]] = chamon.AXES[axis]
        out.append(p)
    return out


def rank(rows):
    m, r = np.array(rows, dtype=np.uint8) % 2, 0
    for col in range(m.shape[1]):
        pivots = np.flatnonzero(m[r:, col])
        if len(pivots):
            m[[r, r + pivots[0]]] = m[[r + pivots[0], r]]
            others = np.flatnonzero(m[:, col])
            m[others[others != r]] ^= m[r]
            r += 1
            if r == len(m):
                break
    return r


@pytest.mark.parametrize("basis", ["X", "Z"])
def test_the_circuit_is_the_one_whose_distance_is_proven(basis):
    text = f"{chamon.memory(basis, build.P_REF, distance=6, rounds=6)}\n"
    assert hashlib.sha256(text.encode()).hexdigest() == PROVEN[basis]


@pytest.mark.parametrize("d, k", [(4, 8), (6, 12)])
def test_the_checks_commute_mix_the_paulis_and_encode_2d_qubits(d, k):
    checks = paulis(d)
    assert all(a.commutes(b) for i, a in enumerate(checks) for b in checks[:i])
    assert all(sorted(str(c)[1:].replace("_", "")) == list("XXYYZZ") for c in checks)
    n = len(chamon.layout(d)[0])
    assert (n, n - rank([np.concatenate(c.to_numpy()) for c in checks])) == (d ** 3 // 2, k)


@pytest.mark.parametrize("d", [4, 6])
def test_the_two_experiments_read_out_every_logical_operator(d):
    """Each reads 2d logical operators of its own basis. X ones against Z ones have a full-rank commutation matrix,
    so none is a stabilizer, all are independent, and together they generate the 4d logical classes."""
    data, _ = chamon.layout(d)
    ops = {b: [stim.PauliString("".join(b if s in set(v) else "_" for s in data)) for v in chamon.logicals(b, d)] for b in "XZ"}
    for v in ops["X"] + ops["Z"]:
        assert all(v.commutes(c) for c in paulis(d))
    assert rank([[not a.commutes(b) for b in ops["Z"]] for a in ops["X"]]) == len(ops["X"]) == len(ops["Z"]) == 2 * d


@pytest.mark.parametrize("basis", ["X", "Z"])
@pytest.mark.parametrize("d, rounds", [(4, 1), (4, 4), (6, 2)])
def test_a_round_measures_every_check_and_nothing_else(basis, d, rounds):
    """Without noise, no detector or observable fires. Stim also refuses a model whose detectors are random."""
    c = chamon.memory(basis, 0.001, distance=d, rounds=rounds)
    dets, obs = c.without_noise().compile_detector_sampler(seed=1).sample(64, separate_observables=True)
    assert not dets.any() and not obs.any() and obs.shape[1] == 2 * d
    c.detector_error_model()
    # From a state with a random sign for every check, one round reads all of them and keeps them.
    data, checks = chamon.layout(d)
    lines = str(c.without_noise().flattened()).split("TICK\n")[1:9]  # ancilla preparation, six gate layers, readout
    one = stim.Circuit("".join(lines)[:"".join(lines).index("DETECTOR")])
    sim = stim.TableauSimulator(seed=2)
    signs = [sim.measure_observable(p) for p in paulis(d)]
    sim.do(one)
    assert sim.current_measurement_record()[-len(checks):] == signs
    assert [sim.peek_observable_expectation(p) for p in paulis(d)] == [1 - 2 * s for s in signs]


@pytest.mark.parametrize("basis", ["X", "Z"])
def test_a_logical_error_of_six_faults_exists(basis):
    """The upper bound of the proof. The errors are Pauli flips of six data qubits just before the final readout."""
    c = chamon.memory(basis, 0.001, distance=6, rounds=6)
    data, _ = chamon.layout(6)
    index = {s: i for i, s in enumerate(data)}
    fixed = [chamon.support(product, basis, 6) for product in chamon.fixed_checks(basis, 6)]
    line = [(i, 0, i) for i in range(6)]
    assert all(len(set(line) & set(s)) % 2 == 0 for s in fixed)
    assert any(len(set(line) & set(v)) % 2 for v in chamon.logicals(basis, 6))
    faulty = c.without_noise()
    faulty.insert(len(faulty) - 1 - next(i for i, x in enumerate(reversed(list(faulty))) if x.name in ("M", "MX")),
                  stim.CircuitInstruction("X_ERROR" if basis == "Z" else "Z_ERROR", [index[s] for s in line], [1]))
    dets, obs = faulty.compile_detector_sampler(seed=1).sample(1, separate_observables=True)
    assert not dets.any() and obs.any()


@pytest.mark.parametrize("basis", ["X", "Z"])
def test_the_live_task_is_built_from_the_generator_and_emlint_passes_every_check(basis, tmp_path, monkeypatch):
    monkeypatch.setattr(build, "TASKS", tmp_path)
    entry = build.build(None, tasks=[task(basis)])["tasks"][task(basis)["id"]]
    pinned = reported.manifest()[task(basis)["id"]]
    assert entry["source_sha256"] == PROVEN[basis] == pinned["source_sha256"]
    assert all(entry[k] == pinned[k] for k in ("circuit_sha256", "dem_sha256"))
    assert (entry["detectors"], entry["observables"]) == (612, 12)
    lint = entry["emlint"]
    assert lint["context"]["expected_redundancy"] == lint["context"]["expected_observables"] == 12
    assert set({**lint["circuit"], **lint["dem"], **entry["emlint_provisional"]}.values()) == {"pass"}


def test_only_general_entries_of_the_qldpc_track_decode_the_live_task():
    assert NAME in reported.for_run(["qldpc-memory"], "general", [], "0.2.0")
    assert NAME not in reported.for_run(["surface-memory"], "general", [], "0.2.0")


def test_the_tracks_default_redundancy_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(build, "TASKS", tmp_path)
    # [[32,8,4]]: the default is k/2 = 4, and 8 detectors are combinations of others.
    small = {**task("Z"), "id": "noncss-memory.32-8-4-z-p0.003", "code": "32-8-4",
             "source": {"generator": "chamon:memory_z", "distance": 4, "rounds": 4}}
    assert build.build(None, tasks=[{**small, "redundancy": 8}])["tasks"]
    default = {k: v for k, v in small.items() if k != "redundancy"}
    with pytest.raises(SystemExit):
        build.build(None, tasks=[default])


@pytest.mark.parametrize("d, rounds", [(2, 2), (5, 5), (6, 0)])
def test_a_size_it_cannot_make_is_refused(d, rounds):
    with pytest.raises(ValueError, match="even distance"):
        chamon.memory("Z", 0.001, d, rounds)
