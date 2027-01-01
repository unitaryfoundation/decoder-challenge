"""suite/transversal_cnot.py: the transversal CNOT of the reported-only task transversal-cnot.50-2-5 (issue #182)."""

import json
import pathlib
import sys

import numpy as np
import pytest
import stim

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "evaluator"))
import reported  # noqa: E402
from test_suite_build import build  # noqa: E402  (puts suite/ on the path)

import transversal_cnot  # noqa: E402

NAME = "transversal-cnot.50-2-5"
ENTRY = reported.entry_of(NAME)
# The block whose errors of the other type the gate copies to the other block: X errors in basis Z.
SOURCE = {"Z": 0, "X": 1}


def surface(basis, d=5, before=5, after=5):
    return transversal_cnot.surface(basis, 0.001, distance=d, before=before, after=after)


def errors(dem):
    """[(detectors, observables)] of every error of the model."""
    return [({t.val for t in e.targets_copy() if t.is_relative_detector_id()},
             {t.val for t in e.targets_copy() if t.is_logical_observable_id()}) for e in dem.flattened() if e.type == "error"]


def own_checks(circuit, basis, before, block):
    """The checks of `basis` of one block, each round against the block's own last one: sets of detectors.

    The first ones after the gate compare the receiving block with both. Adding every earlier detector of the
    source's check leaves the receiving block's outcomes alone."""
    kind, source = "XZ".index(basis), SOURCE[basis]
    at = {(x, y, r, int(c)): i for i, (x, y, r, c) in circuit.get_detector_coordinates().items()}
    return [{i} | ({at[x, y, q, 2 * source + kind] for q in range(before)} if r == before and block != source else set())
            for (x, y, r, c), i in at.items() if c == 2 * block + kind]


def alone(errs, checks, observable):
    """The errors as the given checks and one observable see them, without the invisible ones."""
    out = {(tuple(j for j, c in enumerate(checks) if len(c & dets) % 2), observable in obs) for dets, obs in errs}
    return out - {((), False)}


@pytest.mark.parametrize("basis", ["X", "Z"])
@pytest.mark.parametrize("d, before, after", [(3, 3, 3), (3, 1, 2), (5, 5, 5), (7, 3, 3)])
def test_the_circuit_distance_is_the_code_distance(basis, d, before, after):
    """Exact, although the model has hyperedges. A logical error flips observable 0 or 1. Seen through the checks
    of that observable's own block, in the basis read out, every error flips at most two detectors, and stim's
    search is exact there. Leaving detectors out can only shorten the shortest logical error, so it is a lower
    bound for the full model, and an explicit one of weight d meets it."""
    c = surface(basis, d, before, after)
    errs = errors(c.detector_error_model())
    for block in (0, 1):
        seen = alone(errs, own_checks(c, basis, before, block), block)
        assert max(len(dets) for dets, _ in seen) == 2
        dem = stim.DetectorErrorModel("\n".join(
            " ".join(["error(0.001)", *(f"D{i}" for i in dets), *(["L0"] if flips else [])]) for dets, flips in seen))
        assert len(dem.shortest_graphlike_error(ignore_ungraphlike_errors=False)) == d
    assert len(c.shortest_graphlike_error(ignore_ungraphlike_errors=True)) == d


@pytest.mark.parametrize("basis", ["X", "Z"])
def test_each_block_alone_is_the_memory_circuit_of_the_suite(basis):
    """Without the gate, a block is the suite's [[25,1,5]] circuit, instruction by instruction."""
    d = 5
    ours = build.rescale(surface(basis, d, 2, 3), 0.001).flattened()
    known = stim.Circuit.from_file(str(ROOT / "suite" / "tasks" / f"surface-memory.25-1-5-{basis.lower()}-p0.001.stim"))
    checks = (d * d - 1) // 2
    # Ours lists the data, X ancillas and Z ancillas of both blocks, one kind after another. The suite's, of one.
    starts = [(0, d * d, 0), (2 * d * d, checks, d * d), (2 * (d * d + checks), checks, d * d + checks)]
    for block in (0, 1):
        number = {first + block * n + i: own + i for first, n, own in starts for i in range(n)}
        lines, gates = [], 0
        for inst in ours:
            if inst.name in ("DETECTOR", "OBSERVABLE_INCLUDE", "QUBIT_COORDS"):
                continue
            qubits = [t.value for t in inst.targets_copy()]
            if len(qubits) == 2 * d * d and inst.name in ("CX", "DEPOLARIZE2"):  # the gate, and its noise
                assert all((a, b) == (i, d * d + i) for i, (a, b) in enumerate(zip(qubits[::2], qubits[1::2])))
                gates += 1
                continue
            lines.append((inst.name, inst.gate_args_copy(), [number[q] for q in qubits if q in number]))
        assert gates == 2
        cut = next(i for i, (a, b) in enumerate(zip(lines, lines[1:])) if a[0] == b[0] == "TICK")
        del lines[cut]  # the layer the gate left empty
        want = [(i.name, i.gate_args_copy(), [t.value for t in i.targets_copy()]) for i in known
                if i.name not in ("DETECTOR", "OBSERVABLE_INCLUDE")]
        # A layer's pairs may come in another order.
        same = [(n, a, sorted(zip(q[::2], q[1::2])) if n in ("CX", "DEPOLARIZE2") else sorted(q)) for n, a, q in lines]
        assert same == [(n, a, sorted(zip(q[::2], q[1::2])) if n in ("CX", "DEPOLARIZE2") else sorted(q)) for n, a, q in want]


@pytest.mark.parametrize("basis", ["X", "Z"])
def test_errors_span_both_blocks_and_the_model_has_no_decomposition(basis):
    c = surface(basis)
    where = {i: (r, int(kind)) for i, (*_, r, kind) in c.get_detector_coordinates().items()}
    across = [dets for dets, _ in errors(c.detector_error_model()) if len({where[i][1] // 2 for i in dets}) == 2]
    assert len(across) == 633  # of 7,671
    # A measurement error in the last round before the gate: one check, twice in its own block and once in the other.
    assert any(len(dets) == 3 and sorted(where[i][0] for i in dets) == [4, 5, 5] for dets in across)
    with pytest.raises(ValueError, match="Failed to decompose"):
        c.detector_error_model(decompose_errors=True)


@pytest.mark.parametrize("basis", ["X", "Z"])
def test_the_gate_copies_the_errors_of_one_block_only(basis):
    """An X error on every qubit of the control's logical X before the gate flips both logical Zs. On the target,
    it flips its own alone. In basis X, the same with the blocks and the error types swapped."""
    d, ours = 5, surface(basis).without_noise()
    layers = [i for i, inst in enumerate(ours) if inst.name == "CX" and len(inst.targets_copy()) == 2 * d * d]
    assert len(layers) == 1
    line = [d * (d - 1) + i for i in range(d)] if basis == "Z" else [d * i + d - 1 for i in range(d)]
    for block in (0, 1):
        faulty = ours[:layers[0]]
        faulty.append("X" if basis == "Z" else "Z", [q + block * d * d for q in line])
        faulty += ours[layers[0]:]
        flips = faulty.reference_sample() ^ ours.reference_sample()
        dets, obs = ours.compile_m2d_converter().convert(measurements=flips[None], separate_observables=True)
        assert not dets.any()
        assert obs[0].tolist() == ([True, True] if block == SOURCE[basis] else [bool(block == 0), bool(block == 1)])


@pytest.mark.parametrize("basis", ["X", "Z"])
def test_the_live_task_is_built_from_the_generator_and_passes_every_check(basis, tmp_path, monkeypatch):
    monkeypatch.setattr(build, "TASKS", tmp_path)
    task = next(n for n, _ in reported.models(ENTRY) if n["basis"] == basis)
    built = build.build(None, tasks=[task])["tasks"][task["id"]]
    pinned = reported.manifest()[task["id"]]
    assert {k: built[k] for k in ("source_sha256", "circuit_sha256", "dem_sha256")} == {
        k: pinned[k] for k in ("source_sha256", "circuit_sha256", "dem_sha256")}
    assert (pinned["detectors"], pinned["observables"]) == (480, 2)  # 24 checks a block and 10 rounds
    lint = pinned["emlint"]
    assert lint["profile"] == "strict-dem" and lint["dem_options"] == {"decompose_errors": False}
    assert lint["context"] == {"circuit_role": "transversal_cnot", "complete_syndrome": True,
                               "expected_observables": 2, "expected_redundancy": 0}
    assert set(lint["circuit"].values()) == set(lint["dem"].values()) == {"pass"}


def test_general_entries_of_the_qldpc_track_and_from_v0_3_of_the_surface_track_decode_the_live_task():
    for version in ("0.2.0", "0.3.0"):
        assert NAME in reported.for_run(["qldpc-memory"], "general", [], version)
        assert (NAME in reported.for_run(["surface-memory"], "general", [], version)) is (version == "0.3.0")
        assert reported.for_run(["qldpc-memory", "surface-memory"], "general", [], version).count(NAME) == 1
        assert NAME not in reported.for_run(["color-memory"], "general", [], version)
    declared = [t["id"].rsplit("-", 2)[0] for t in json.loads(reported.SUITE.read_text())["tasks"]]
    assert NAME not in reported.for_run(["qldpc-memory", "surface-memory"], "instance_specific", declared, "0.3.0")


@pytest.mark.parametrize("d, before, after", [(4, 4, 4), (1, 1, 1), (5, 0, 5), (5, 5, 0)])
def test_a_size_it_cannot_make_is_refused(d, before, after):
    with pytest.raises(ValueError, match="odd distance"):
        surface("Z", d, before, after)


def test_the_matching_baselines_refuse_the_model_or_ignore_its_hyperedges():
    sys.path.insert(0, str(ROOT / "baselines"))
    import baselines
    dem = surface("Z").detector_error_model()
    for decoder in (baselines.beliefmatching, baselines.ebp_pymatching):
        with pytest.raises(ValueError, match="hyperedge|not graphlike"):
            decoder.compile_decoder_for_dem(dem=dem)
    dets = np.zeros((3, dem.num_detectors // 8), np.uint8)
    for decoder in (baselines.pymatching, baselines.bplsd, baselines.bposd):  # PyMatching says nothing
        out = decoder.compile_decoder_for_dem(dem=dem).decode_shots_bit_packed(bit_packed_detection_event_data=dets)
        assert not np.asarray(out).any()


def test_every_surface_baseline_is_known_to_read_the_live_task_or_refuse_it():
    # The two lists above. A new surface baseline has to be tried on this model too.
    suite = json.loads(reported.SUITE.read_text())
    assert {b["module"].split(":")[1] for b in suite["baselines"].values() if "surface-memory" in b["tracks"]} == {
        "pymatching", "bplsd", "bposd", "beliefmatching", "ebp_pymatching"}
