"""suite/build.py beyond the v0.1 tasks: noise recipes, emlint overrides and generated sources (issue #180).

The fixtures are small and need no clone of qldpc-challenge: stim's own distance-3 circuits, and a ring
repetition code, whose three checks have one that is the product of the other two. That is a redundancy no
track implies. Two rings with a transversal CNOT between them give a circuit that is not a memory.
The last tests pin that a v0.1 task goes through none of this."""

import importlib.util
import json
import math
import pathlib
import statistics
import subprocess

import pytest
import stim

ROOT = pathlib.Path(__file__).resolve().parent.parent
# Loaded by path: site/build.py is also imported as "build" by the site tests.
_spec = importlib.util.spec_from_file_location("suite_build", ROOT / "suite" / "build.py")
build = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(build)

SUITE = json.loads((ROOT / "suite" / "suite.json").read_text())
SI1000 = {"model": "si1000", "rates": {"gate1": 0.1, "gate2": 1, "reset": 2, "measure": 5, "idle": 0.1, "idle_readout": 2}}
EVEN = dict.fromkeys(SI1000["rates"], 1)
BIASED = {"model": "biased", "bias": 100, "rates": EVEN}
ERASURE = {"model": "heralded_erasure", "erasure_fraction": 0.9, "rates": EVEN}
UNEVEN = {"model": "uneven", "sigma": 0.5, "seed": 3}
OUTLIERS = {"share": 0.03, "factors": [5, 50]}
DISJOINT = {"approximate_disjoint_errors": True}
SURFACE = {"id": "surface-memory.9-1-3-x-p0.002", "track": "surface-memory", "code": "9-1-3", "basis": "X", "p": 0.002,
           "role": "candidate", "source": {"generator": "stim:surface_code:rotated_memory_x", "distance": 3, "rounds": 3}}
RING = {"id": "qldpc-memory.3-1-3-z-p0.002", "track": "qldpc-memory", "code": "3-1-3", "basis": "Z", "p": 0.002,
        "role": "candidate", "redundancy": 1, "source": {"generator": "test:ring", "rounds": 3}}
CNOT = {"id": "logical-gate.6-2-3-z-p0.002", "track": "logical-gate", "code": "6-2-3", "basis": "Z", "p": 0.002,
        "role": "candidate", "redundancy": 2, "source": {"generator": "test:ring", "rounds": 4, "cnot_after": 2},
        "emlint": {"profile": "strict-dem", "extra_checks": ["detector_redundancy"], "circuit_role": "logical_gate"}}


def ring(rounds, cnot_after=None):
    """Z-basis memory of the 3-bit repetition code on a ring, at the reference rate. With cnot_after, two
    blocks, and a transversal CNOT from the first to the second after that many rounds."""
    p, blocks = build.P_REF, 1 if cnot_after is None else 2
    data = [6 * b + i for b in range(blocks) for i in range(3)]
    checks = [6 * b + 3 + i for b in range(blocks) for i in range(3)]
    c = stim.Circuit()
    c.append("R", data + checks)
    c.append("X_ERROR", data + checks, p)
    n = len(checks)
    for r in range(rounds):
        for step in (0, 1):
            c.append("TICK")
            pairs = [q for b in range(blocks) for i in range(3) for q in (6 * b + (i + step) % 3, 6 * b + 3 + i)]
            c.append("CX", pairs)
            c.append("DEPOLARIZE2", pairs, p)
        c.append("TICK")
        c.append("MR", checks, p)
        c.append("X_ERROR", checks, p)
        c.append("DEPOLARIZE1", data, p)
        for j in range(n):
            back = [j - n] + ([j - 2 * n] if r else [])
            if r and r == cnot_after and j >= 3:
                back.append(j - 3 - 2 * n)  # the target's checks pick up the control's
            c.append("DETECTOR", [stim.target_rec(k) for k in back])
        if r + 1 == cnot_after:
            c.append("TICK")
            c.append("CX", [q for i in range(3) for q in (i, 6 + i)])
            c.append("DEPOLARIZE2", [q for i in range(3) for q in (i, 6 + i)], p)
    c.append("TICK")
    c.append("M", data, p)
    m = len(data)
    for j in range(n):
        b, i = divmod(j, 3)
        c.append("DETECTOR", [stim.target_rec(k) for k in (3 * b + i - m, 3 * b + (i + 1) % 3 - m, j - n - m)])
    for b in range(blocks):
        c.append("OBSERVABLE_INCLUDE", [stim.target_rec(3 * b - m)], b)
    return c


@pytest.fixture(autouse=True)
def scratch(tmp_path, monkeypatch):
    """Build into a scratch directory, with the ring code as a generator, as a later family would add its own."""
    monkeypatch.setattr(build, "TASKS", tmp_path)
    monkeypatch.setitem(build.GENERATORS, "test:ring", ("Z", ring))


def make(task, **changes):
    task = {**task, **changes}
    return build.build(None, tasks=[task])["tasks"][task["id"]]


def reference(task):
    return stim.Circuit(build.source_circuit(task, None, None)[0])


def channels(circuit):
    """Every noise rate of the circuit, by instruction name."""
    out = {}
    for inst in circuit:
        if inst.name not in build.ANNOTATIONS and inst.gate_args_copy():
            out.setdefault(inst.name, set()).add(tuple(inst.gate_args_copy()))
    return out


# ---------------------------------------------------------------- codes that are not two-block, other roles

def test_a_code_that_is_not_two_block_builds_with_its_own_redundancy():
    entry = make(RING)
    assert entry["emlint"]["context"]["expected_redundancy"] == 1
    assert entry["emlint"]["dem"]["DEM011"] == "pass" == entry["emlint"]["circuit"]["DEM011"]


@pytest.mark.parametrize("wrong", [0, 2])
def test_a_wrong_redundancy_is_refused(wrong):
    with pytest.raises(SystemExit, match="detector_redundancy"):
        make(RING, redundancy=wrong)


def test_a_circuit_that_is_not_a_memory_builds_under_its_own_role_and_track():
    entry = make(CNOT)
    assert entry["emlint"]["context"]["circuit_role"] == "logical_gate"
    assert entry["emlint"]["profile"] == "strict-dem" and entry["emlint"]["extra_checks"] == ["detector_redundancy"]
    assert entry["observables"] == 2 and entry["emlint"]["dem"]["DEM011"] == "pass"


def test_a_track_without_settings_must_name_them():
    for key, says in (("redundancy", "implies no redundancy"), ("emlint", "no emlint settings")):
        with pytest.raises(SystemExit, match=says):
            build.lint_settings({k: v for k, v in CNOT.items() if k != key})


def test_the_profile_and_extra_checks_can_be_overridden(tmp_path):
    entry = make(SURFACE, emlint={"profile": "strict-dem", "extra_checks": []})
    assert entry["emlint"]["profile"] == "strict-dem" and entry["emlint"]["extra_checks"] == []
    assert "DEM009" not in entry["emlint"]["dem"]  # mechanism_arity, which graphlike runs
    assert not list(tmp_path.glob("*-extra.emlint.json"))


# ---------------------------------------------------------------- noise recipes

@pytest.mark.parametrize("task", [SURFACE, RING, CNOT], ids=["surface", "ring", "cnot"])
@pytest.mark.parametrize("noise, options", [(SI1000, {}), (BIASED, DISJOINT), (ERASURE, DISJOINT), (UNEVEN, {}),
                                            ({**UNEVEN, "outliers": OUTLIERS}, {})],
                         ids=["si1000", "biased", "heralded_erasure", "uneven", "outliers"])
def test_each_recipe_builds_and_passes_emlint(task, noise, options):
    entry = make(task, noise=noise, dem_options=options)
    assert entry["noise"] == noise
    assert entry["emlint"]["dem_options"] == {"decompose_errors": task is SURFACE, **options}
    assert entry["emlint"]["circuit"] == entry["emlint"]["dem"]  # emlint derived the model that ships


def test_si1000_puts_each_rate_on_its_own_kind_of_operation():
    got = channels(build.noisy(reference(SURFACE), 0.001, SI1000))
    assert got == {"DEPOLARIZE2": {(0.001,)}, "DEPOLARIZE1": {(0.0001,), (0.002,)}, "MR": {(0.005,)}, "MX": {(0.005,)},
                   "X_ERROR": {(0.002,)}, "Z_ERROR": {(0.002,)}}


def test_only_live_qubits_idle_and_readout_adds_its_own_error():
    circuit = stim.Circuit("R 0 1 2\nTICK\nH 0\nTICK\nCX 0 1\nTICK\nM 1\nTICK\nR 1\nTICK\nCX 0 1\nTICK\nM 0 1")
    noise = {"model": "si1000", "rates": {**EVEN, "gate1": 0, "gate2": 0, "reset": 0, "measure": 0, "idle_readout": 2}}
    # Qubit 2 is never used again. Qubit 1 is dead between its measurement and its reset.
    assert build.noisy(circuit, 0.001, noise) == stim.Circuit(
        "R 0 1 2\nTICK\nH 0\nDEPOLARIZE1(0.001) 1\nTICK\nCX 0 1\nTICK\nM 1\nDEPOLARIZE1(0.001) 0\nDEPOLARIZE1(0.002) 0\nTICK\n"
        "R 1\nDEPOLARIZE1(0.001) 0\nDEPOLARIZE1(0.002) 0\nTICK\nCX 0 1\nTICK\nM 0 1")


def test_bias_is_the_ratio_of_dephasing_to_every_other_error():
    got = channels(build.noisy(reference(SURFACE), 0.001, BIASED))
    (one,), (two,) = got["PAULI_CHANNEL_1"], got["PAULI_CHANNEL_2"]
    assert one[2] / (one[0] + one[1]) == pytest.approx(100, rel=1e-4)
    z = two[2] + two[11] + two[14]  # IZ, ZI and ZZ, in stim's order
    assert z / (sum(two) - z) == pytest.approx(100, rel=1e-4)
    assert sum(one) == pytest.approx(0.001, rel=1e-4) and sum(two) == pytest.approx(0.001, rel=1e-4)
    # stim agrees which entries are the Z-type ones: a measurement in Z sees none of them.
    noise = ",".join(str(x if i in (2, 11, 14) else 0) for i, x in enumerate(two))
    quiet = stim.Circuit(f"R 0 1\nPAULI_CHANNEL_2({noise}) 0 1\nM 0 1\nDETECTOR rec[-1]\nDETECTOR rec[-2]")
    assert quiet.detector_error_model(approximate_disjoint_errors=True).num_errors == 0


def _own_mechanisms(circuit, detectors):
    """The model's error probabilities on the circuit's own detectors, with every herald left out."""
    out = {}
    for inst in circuit.detector_error_model(approximate_disjoint_errors=True).flattened():
        if inst.type == "error":
            key = tuple(str(t) for t in inst.targets_copy() if t.is_logical_observable_id() or t.val < detectors)
            p, q = out.get(key, 0), inst.args_copy()[0]
            out[key] = p * (1 - q) + q * (1 - p)
    out.pop((), None)  # an erasure that did nothing
    return out


@pytest.mark.parametrize("task", [SURFACE, RING, CNOT], ids=["surface", "ring", "cnot"])
def test_heralds_are_detectors_after_the_circuits_own_and_move_no_record(task):
    circuit = reference(task)
    # An erased qubit is left in an even mixture of I, X, Y and Z: depolarizing at three quarters of the rate.
    # So with its heralds ignored, the erased circuit must have the model of the depolarized one, in which no
    # record moved. Two-qubit gates are left out, since their two erasures are not a two-qubit depolarization.
    rates = {**EVEN, "gate2": 0}
    erased = build.noisy(circuit, 1e-4, {**ERASURE, "erasure_fraction": 1, "rates": rates})
    plain = build.noisy(circuit, 1e-4, {"model": "si1000", "rates": {
        **rates, **{k: 0.75 for k in ("gate1", "idle", "idle_readout")}}})
    heralds = sum(len(i.targets_copy()) for i in erased if i.name == "HERALDED_ERASE")
    assert heralds and erased.num_detectors == circuit.num_detectors + heralds
    got, want = (_own_mechanisms(c, circuit.num_detectors) for c in (erased, plain))
    assert want and got == pytest.approx(want, rel=1e-3)


def test_each_qubit_of_an_erased_gate_has_its_own_herald():
    noise = {**ERASURE, "rates": {**dict.fromkeys(EVEN, 0), "gate2": 1}}
    assert build.noisy(stim.Circuit("R 0 1\nTICK\nCX 0 1\nTICK\nM 0 1\nDETECTOR rec[-1]"), 0.01, noise) == stim.Circuit(
        "R 0 1\nTICK\nCX 0 1\nHERALDED_ERASE(0.009) 0 1\nDEPOLARIZE2(0.001) 0 1\nTICK\nM 0 1\nDETECTOR rec[-1]\n"
        "DETECTOR rec[-4]\nDETECTOR rec[-3]")


def test_uneven_noise_gives_each_qubit_and_pair_one_fixed_factor_and_changes_nothing_else():
    even = build.rescale(reference(SURFACE), 0.001)
    uneven = build.noisy(reference(SURFACE), 0.001, UNEVEN)
    assert uneven.without_noise() == even.without_noise()

    def places(circuit):
        """Every noisy place in order: the channel, its qubits and its rate."""
        for inst in circuit:
            if stim.gate_data(inst.name).is_noisy_gate and inst.gate_args_copy():
                pairs = stim.gate_data(inst.name).is_two_qubit_gate
                for group in inst.target_groups() if pairs else [[t] for t in inst.targets_copy()]:
                    yield inst.name, tuple(t.value for t in group), inst.gate_args_copy()[0]
    assert [x[:2] for x in places(uneven)] == [x[:2] for x in places(even)]
    factors = {}
    for name, qubits, rate in places(uneven):
        factors.setdefault((name, frozenset(qubits)), set()).add(rate)
    assert all(len(f) == 1 for f in factors.values())  # the same in every round
    assert len(set.union(*factors.values())) > 0.9 * len(factors)


def test_the_uneven_factors_have_mean_one_the_asked_width_and_pinned_values():
    n = 20000
    out = build._uneven(stim.Circuit("X_ERROR(0.001) " + " ".join(map(str, range(n)))), 0.5, 3)
    logs = [math.log(i.gate_args_copy()[0] / 0.001) for i in out for _ in i.targets_copy()]
    assert len(logs) == n and sum(map(math.exp, logs)) / n == pytest.approx(1, abs=0.02)
    assert statistics.stdev(logs) == pytest.approx(0.5, abs=0.02)
    # Another draw would be another task. The pair's order does not matter.
    for pair in ("0 1", "1 0"):
        assert build._uneven(stim.Circuit(f"CX 0 1\nDEPOLARIZE2(0.001) {pair} 3 2\nM(0.001) 2"), 0.5, 3) == stim.Circuit(
            f"CX 0 1\nDEPOLARIZE2(0.000619865) {pair}\nDEPOLARIZE2(0.000975701) 3 2\nM(0.000813637) 2")


def test_outliers_make_a_few_places_far_worse_and_keep_the_mean_and_every_other_factor():
    n, line = 20000, stim.Circuit("X_ERROR(0.001) " + " ".join(map(str, range(20000))))
    plain, out = ([i.gate_args_copy()[0] for i in build._uneven(line, 0.5, 3, o).flattened() for _ in i.targets_copy()]
                  for o in (None, OUTLIERS))
    assert len(out) == n and sum(out) / n == pytest.approx(0.001, rel=0.06)
    ratios = [b / a for a, b in zip(plain, out, strict=True)]
    usual = min(ratios)  # what the mean of the outliers leaves the others
    worse = [x / usual for x in ratios if x > 1.01 * usual]
    assert len(worse) / n == pytest.approx(0.03, abs=0.004)
    assert 4.9 < min(worse) and max(worse) < 50.1
    assert statistics.median(worse) == pytest.approx(math.sqrt(5 * 50), rel=0.15)  # evenly drawn in the logarithm
    # A pair keeps its factor in either order, as without outliers.
    a, b = (build._uneven(stim.Circuit(f"DEPOLARIZE2(0.001) {p}"), 0.5, 3, OUTLIERS) for p in ("0 1", "1 0"))
    assert a[0].gate_args_copy() == b[0].gate_args_copy()


def test_an_erasure_model_needs_the_explicit_option():
    with pytest.raises(ValueError, match="approximate_disjoint_errors"):
        make(SURFACE, noise=ERASURE)


@pytest.mark.parametrize("noise, says", [
    ({**SI1000, "model": "sd6"}, "unknown noise model"),
    ({**SI1000, "bias": 2}, "must name exactly"),
    ({"model": "biased", "rates": EVEN}, "must name exactly"),
    ({**SI1000, "rates": {k: v for k, v in EVEN.items() if k != "idle"}}, "must name exactly"),
    ({**SI1000, "rates": {**EVEN, "idle": -1}}, "0 or more"),
    ({**SI1000, "rates": {**EVEN, "idle": "1"}}, "0 or more"),
    ({**ERASURE, "erasure_fraction": 1.5}, "at most 1"),
    ({**UNEVEN, "rates": EVEN}, "must name exactly"),
    ({"model": "uneven", "sigma": 0.5}, "must name exactly"),
    ({**UNEVEN, "sigma": 0}, "above 0"),
    ({**UNEVEN, "sigma": True}, "above 0"),
    ({**UNEVEN, "seed": 1.5}, "whole number"),
    ({**UNEVEN, "outliers": None}, "must name exactly"),
    ({**UNEVEN, "outliers": {"share": 0.03}}, "must name exactly"),
    ({**UNEVEN, "outliers": {**OUTLIERS, "share": 0}}, "between 0 and 1"),
    ({**UNEVEN, "outliers": {**OUTLIERS, "factors": [50, 5]}}, "two rising numbers"),
    ({**UNEVEN, "outliers": {**OUTLIERS, "factors": [0.5, 5]}}, "two rising numbers"),
    ({**UNEVEN, "outliers": {**OUTLIERS, "factors": 5}}, "two rising numbers"),
])
def test_an_incomplete_or_impossible_recipe_is_refused(noise, says):
    with pytest.raises(ValueError, match=says):
        build.noisy(reference(SURFACE), 0.001, noise)


@pytest.mark.parametrize("line", ["MPP Z0*Z1", "MXX 0 1", "MPAD 0", "CX rec[-1] 0"])
def test_a_recipe_refuses_an_instruction_it_has_no_rate_for(line):
    with pytest.raises(ValueError, match="no recipe covers|unexpected noise channel"):
        build.noisy(stim.Circuit(f"R 0 1\nM 0\n{line}\nM 1"), 0.001, SI1000)


def test_a_recipe_still_demands_the_reference_noise():
    with pytest.raises(ValueError, match="not the reference recipe"):
        build.noisy(stim.Circuit("R 0\nX_ERROR(0.002) 0\nM 0"), 0.001, SI1000)


def test_a_rate_the_circuit_file_cannot_hold_is_refused():
    with pytest.raises(SystemExit, match="significant digits"):
        make(SURFACE, p=0.00123456789)
    make(SURFACE, p=0.00123456789, noise=SI1000)  # a recipe rounds its rates to what the file holds


# ---------------------------------------------------------------- sources

def test_a_generated_source_is_recorded_and_deterministic():
    a, b = make(SURFACE), make(SURFACE)
    assert a == b and a["generator"] == SURFACE["source"] and "source_path" not in a


def test_a_generator_makes_one_basis_only():
    colour = {**RING, "id": "c", "code": "19-1-5", "redundancy": 0,
              "source": {"generator": "stim:color_code:memory_xyz", "distance": 5, "rounds": 3}}  # at 3, one fault can be a hidden logical error
    assert make(colour)["emlint"]["dem"]["DEM011"] == "pass"
    with pytest.raises(SystemExit, match="makes a Z-basis circuit, not X"):
        make(colour, basis="X")


def test_an_unknown_generator_or_key_is_refused():
    with pytest.raises(SystemExit, match="unknown generator"):
        make(SURFACE, source={"generator": "stim:nothing"})
    for key, value in (("nosie", SI1000), ("emlint", {"role": "x"}), ("dem_options", {"decompose_errors": True})):
        with pytest.raises(SystemExit, match="unknown .*key"):
            make(SURFACE, **{key: value})
    with pytest.raises(SystemExit, match="true or false"):
        make(SURFACE, dem_options={"approximate_disjoint_errors": 0.1})


# ---------------------------------------------------------------- v0.1

def test_no_task_of_v0_1_uses_an_optional_key():
    first = json.loads((ROOT / "tests" / "data" / "suite-0.1.0.json").read_text())["tasks"]
    # `version` is the evaluator's, not the builder's.
    assert [{k: v for k, v in t.items() if k != "version"} for t in SUITE["tasks"][:len(first)]] == first
    for task in first:
        assert set(task) == {"id", "track", "code", "basis", "p", "role"}, task["id"]


def test_a_plain_task_is_read_from_the_pinned_commit_and_substituted_uniformly(tmp_path, monkeypatch):
    board, text = tmp_path / "board", str(reference(SURFACE).flattened()) + "\n"
    (board / "circuits" / "9-1-3").mkdir(parents=True)
    (board / "circuits" / "9-1-3" / "memory_x.stim").write_text(text)
    git = ["git", "-C", str(board), "-c", "user.name=t", "-c", "user.email=t@example.org", "-c", "commit.gpgsign=false"]
    for cmd in (["init", "-q"], ["add", "."], ["commit", "-q", "-m", "x"]):
        subprocess.run([*git, *cmd], check=True)
    commit = subprocess.run([*git, "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()
    (tmp_path / "suite.json").write_text(json.dumps({"source": {"commit": commit}, "tasks": []}))
    monkeypatch.setattr(build, "HERE", tmp_path)
    task = {k: v for k, v in SURFACE.items() if k != "source"}
    entry = build.build(board, tasks=[task])["tasks"][task["id"]]
    pinned = json.loads((ROOT / "suite" / "tasks" / "MANIFEST.json").read_text())["tasks"]
    assert list(entry) == list(next(iter(pinned.values())))  # the same fields, in the same order
    assert entry["source_path"] == "circuits/9-1-3/memory_x.stim" and entry["source_sha256"] == build.sha256(text)
    assert (tmp_path / f"{task['id']}.stim").read_text() == text.replace("(0.001)", "(0.002)")


def test_the_uniform_substitution_stays_strict():
    for line in ("DEPOLARIZE1(0.002) 0", "HERALDED_ERASE(0.001) 0", "PAULI_CHANNEL_1(0.001,0.001,0.001) 0"):
        with pytest.raises(ValueError, match="reference recipe|unexpected noise channel"):
            build.rescale(stim.Circuit(line), 0.004)
