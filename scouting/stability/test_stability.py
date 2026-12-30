"""python -m pytest -q scouting/stability"""

import pathlib
import sys

import numpy as np
import pytest
import stim

ROOT = pathlib.Path(__file__).resolve().parents[2]
for d in (ROOT / "suite", pathlib.Path(__file__).parent):
    sys.path.insert(0, str(d))
import build  # noqa: E402
import pilot  # noqa: E402
import stability  # noqa: E402
import transversal_cnot  # noqa: E402

CASES = [(b, s, r) for b in "XZ" for s, r in ((2, 3), (4, 3), (6, 4), (8, 5))]


def paulis(size, basis):
    out = []
    for kind, tiles in stability.layout(size, basis).items():
        for r, c in tiles:
            p = stim.PauliString(size * size)
            for i in (0, 1):
                for j in (0, 1):
                    if 0 <= r + i < size and 0 <= c + j < size:
                        p[(r + i) * size + c + j] = kind
            out.append((kind, p))
    return out


@pytest.mark.parametrize("basis", ["X", "Z"])
@pytest.mark.parametrize("size", [2, 4, 6, 8])
def test_the_patch_holds_no_qubit_and_the_checks_of_one_type_multiply_to_the_identity(basis, size):
    checks = paulis(size, basis)
    assert all(a.commutes(b) for _, a in checks for _, b in checks)
    product = stim.PauliString(size * size)
    for kind, p in checks:
        assert p.weight == 4 or p.weight == 2 and kind == basis
        if kind == basis:
            product *= p
    assert product.weight == 0 and product.sign == 1
    tableau = stim.Tableau.from_stabilizers([p for _, p in checks], allow_redundant=True)  # refuses too few checks
    assert len(checks) == len(tableau) + 1  # and that product is the only relation


@pytest.mark.parametrize("basis, size, rounds", CASES)
def test_the_distance_is_exactly_the_number_of_rounds(basis, size, rounds):
    """Exact: as the detectors of the boundary's own check type have it, every error flips two at most, so the
    shortest path there is a lower bound, and stim finds a set of the full model's errors of that size."""
    c = stability.stability(basis, build.P_REF, size, rounds)
    dem = c.detector_error_model()
    seen = {i for i, (*_, kind) in c.get_detector_coordinates().items() if kind == "XZ".index(basis)}
    lines = []
    for e in dem.flattened():
        if e.type == "error":
            dets = [t for t in e.targets_copy() if t.is_relative_detector_id() and t.val in seen]
            assert len(dets) <= 2
            obs = [t for t in e.targets_copy() if t.is_logical_observable_id()]
            lines.append(" ".join(["error(0.001)", *map(str, dets + obs)]))
    projected = stim.DetectorErrorModel("\n".join(x for x in lines if " " in x))
    assert len(projected.shortest_graphlike_error(ignore_ungraphlike_errors=False)) == rounds
    assert len(c.shortest_graphlike_error(ignore_ungraphlike_errors=True)) == rounds


@pytest.mark.parametrize("basis", ["X", "Z"])
def test_misreading_one_check_in_every_round_is_a_logical_error_and_in_all_but_one_is_seen(basis):
    size, rounds = 4, 3
    clean = stability.stability(basis, build.P_REF, size, rounds).without_noise()
    kinds = stability.layout(size, basis)
    gate = "MX" if basis == "X" else "M"
    first = [i for i, inst in enumerate(clean) if inst.name == gate and len(inst.targets_copy()) == len(kinds[basis])]
    assert len(first) == rounds
    for wrong in ([0, 1, 2], [0, 1], [1, 2], [0]):
        c = stim.Circuit()
        for i, inst in enumerate(clean):
            if i in [first[r] for r in wrong]:
                c.append("Z_ERROR" if basis == "X" else "X_ERROR", inst.targets_copy()[:1], 1)
            c.append(inst)
        dets, obs = c.compile_detector_sampler(seed=1).sample(1, separate_observables=True)
        assert obs[0, 0] == (0 in wrong) and dets.any() == (len(wrong) < rounds)


@pytest.mark.parametrize("basis", ["X", "Z"])
def test_a_round_has_the_layers_and_noise_of_the_suites_surface_code(basis):
    """Same instruction names in the same order, and the same noise after each, as the suite's memory rounds."""
    c = stability.stability(basis, build.P_REF, 6, 4)
    known = transversal_cnot.surface("Z" if basis == "X" else "X", build.P_REF, 5, 2, 2)
    shape = lambda circuit: [i.name for i in circuit if i.name not in  # noqa: E731
                             ("DETECTOR", "OBSERVABLE_INCLUDE", "QUBIT_COORDS")]
    ours, gate = shape(c), ["TICK", "CX", "DEPOLARIZE2"]
    theirs = shape(known)
    assert len(theirs) == len(ours) + len(gate)  # the transversal gate, a layer of its own between rounds 2 and 3
    at = next(i for i in range(len(theirs)) if theirs[:i] + theirs[i + 3:] == ours and theirs[i:i + 3] == gate)
    assert at
    build.rescale(c, 0.003)  # one rate for every channel, or this refuses it
    dets, obs = c.without_noise().compile_detector_sampler(seed=1).sample(64, separate_observables=True)
    assert not dets.any() and not np.any(obs)


@pytest.mark.parametrize("basis, size, rounds", [("Y", 4, 4), ("X", 5, 5), ("X", 0, 3), ("X", 4, 1)])
def test_a_size_it_cannot_make_is_refused(basis, size, rounds):
    with pytest.raises(ValueError, match="stability experiment needs"):
        stability.stability(basis, 0.001, size, rounds)


@pytest.mark.parametrize("basis", ["X", "Z"])
@pytest.mark.parametrize("name", ["stability-8-6", "stability-6-5"])
def test_si1000_noise_keeps_the_experiment_and_its_distance(name, basis, monkeypatch):
    for key in ("NOISE", "P", "EXPERIMENTS", "PAIRS", "SEED", "RESULTS"):
        monkeypatch.setattr(pilot, key, getattr(pilot, key))
    pilot.choose("si1000")
    plain = pilot.circuit(name, basis, None)
    c = pilot.at_rate(plain)
    assert c.without_noise() == plain.flattened().without_noise()
    assert len(c.shortest_graphlike_error(ignore_ungraphlike_errors=True)) == pilot.EXPERIMENTS[name][0]["rounds"]
    flips = {inst.gate_args_copy()[0] for inst in c if inst.name in ("M", "MX")}
    assert flips == {5 * pilot.P}
