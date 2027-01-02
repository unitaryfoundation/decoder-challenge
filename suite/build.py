"""Build the task suite from the pinned qLDPC Code Challenge commit, and check it against MANIFEST.json.

    python suite/build.py --board /path/to/qldpc-challenge            # build, fail on any drift
    python suite/build.py --board /path/to/qldpc-challenge --update   # build and rewrite MANIFEST.json
    python suite/build.py --board /path/to/qldpc-challenge --held-out all|<track>.<code>...   # the held-out pool
    python suite/build.py --board /path/to/qldpc-challenge --reported all|<name>...   # the reported-only tasks
    python suite/build.py --board /path/to/qldpc-challenge --next     # the ranked tasks of the next version

For each task it reads `circuits/<code>/memory_<basis>.stim` at the commit
pinned in suite.json (with `git show`, so the clone's checkout does not
matter), rescales the board's noise recipe from its reference rate to the
task's rate, and writes the circuit and its detector error model under
suite/tasks/. The model is written by dem_text, not stim, so its text and
hash are the same on every platform. Surface-memory models have their errors decomposed into edges
so matching decoders can read them; qLDPC models are not decomposed. Every
built circuit, and the model written next to it, must pass emlint with no
errors or warnings, under its track's settings in LINT. emlint's full JSON
reports go next to them, two for each file: <task>.<layer>.emlint.json for the
profile's checks and <task>.<layer>-extra.emlint.json for the extra ones, where
<layer> is circuit or dem.

Only MANIFEST.json is committed. It pins the SHA-256 of every upstream file,
built circuit and model, the emlint version, and each task's emlint settings
and check outcomes. Without --update, any difference from it is an error, so
the official evaluator and the drift check rebuild the same bytes and the same
lint verdicts. emlint does not promise its circuit checks (the CIRC* rules)
stable between releases, so their outcomes are recorded apart, under
emlint_provisional, and compared only when the emlint version is the pinned one.

A task may also carry these optional keys. One that leaves them out builds as
described above, and every v0.1 task does. The color codes set source and redundancy, and the four qLDPC
codes added in v0.2 set redundancy.

    noise        a recipe other than the uniform one: see noisy(). Its rates are multiples of the task's p.
    source       {"generator": <a name in GENERATORS>, "distance": d, "rounds": r} instead of the pinned commit.
    dem_options  {"approximate_disjoint_errors": true}: stim builds no model from HERALDED_ERASE or
                 PAULI_CHANNEL_2 without it. emlint is given the same option.
    redundancy   the number of redundant detectors, for a code whose track does not imply it.
    emlint       circuit_role, profile or extra_checks, each replacing the track's own.

--held-out builds codes of the held-out pool (held_out.json) instead of the tasks, the same way, and checks
them against HELD_OUT_MANIFEST.json. An official run builds only the codes it drew. --reported does the same
for the reported-only tasks (reported.json, REPORTED_MANIFEST.json). One that samples its shots from another
circuit than the decoder's model describes has both built, linted and pinned. --next does it for the ranked
tasks that wait for the next suite version (next.json, NEXT_MANIFEST.json), when there are any.
"""

import argparse
import functools
import hashlib
import json
import math
import pathlib
import subprocess
import sys
from statistics import NormalDist

import stim

HERE = pathlib.Path(__file__).resolve().parent
TASKS = HERE / "tasks"
sys.path.insert(0, str(HERE.parent / "evaluator"))
sys.path.append(str(HERE))  # for whoever loads this file by its path, as the tests do
import categories  # noqa: E402
import chamon  # noqa: E402
import color_code  # noqa: E402
import held_out  # noqa: E402
import reported  # noqa: E402
import transversal_cnot  # noqa: E402
import xzzx  # noqa: E402
P_REF = 0.001  # the rate the board commits its circuits at
NOISE = {"X_ERROR", "Z_ERROR", "DEPOLARIZE1", "DEPOLARIZE2"}
MEASURES = {"M", "MX", "MY", "MR", "MRX", "MRY", "MPP"}


# How emlint is run on each track. A profile also leaves out some of emlint's default checks, so
# extra_checks names the ones to run beside it. One default check is left out on every track:
# mechanism_time_span needs detector coordinates, which the circuits of the qLDPC board do not carry.
LINT = {
    # No profile is made for hypergraph decoders. strict-dem is the one that asks nothing of them:
    # graphlike warns on every mechanism with more than two detectors, which these models have by design.
    "qldpc-memory": {"profile": "strict-dem", "extra_checks": ["observable_independence", "detector_redundancy"]},
    # A color code's model has errors with more than two detectors too. Its tasks name their own redundancy.
    "color-memory": {"profile": "strict-dem", "extra_checks": ["observable_independence", "detector_redundancy"]},
    # So has a gate between two surface codes: an error can flip detectors of both. Its tasks name their circuit role.
    "logical-gates": {"profile": "strict-dem", "extra_checks": ["observable_independence", "detector_redundancy"]},
    # graphlike adds mechanism_arity: at most two detectors per component, which matching decoders need.
    "surface-memory": {"profile": "graphlike", "extra_checks": ["null_mechanism"]},
}


def rescale(circuit, p):
    """The board's recipe uses one rate for every channel, so rescaling is a
    substitution. Anything else that carries a probability is refused."""
    out = stim.Circuit()
    for inst in circuit.flattened():
        args = inst.gate_args_copy()
        if inst.name in NOISE or (inst.name in MEASURES and args):
            if args != [P_REF]:
                raise ValueError(f"{inst.name}{args}: not the reference recipe")
            out.append(inst.name, inst.targets_copy(), p)
        elif stim.gate_data(inst.name).is_noisy_gate and inst.name not in MEASURES:
            raise ValueError(f"unexpected noise channel {inst.name}")
        else:
            out.append(inst)
    return out


# The rates every recipe but the uniform one names, each a multiple of the task's p. A gate's rate is its
# total error probability. idle is for a live qubit no operation touches between two TICKs, and
# idle_readout is a second error, on top of it, where another qubit is measured or reset in that time.
RATES = {"gate1", "gate2", "reset", "measure", "idle", "idle_readout"}
RECIPES = {"si1000": set(), "biased": {"bias"}, "heralded_erasure": {"erasure_fraction"}}  # what each adds
UNEVEN = {"model", "sigma", "seed"}  # the one recipe that keeps the reference channels, so it names no rates
OUTLIERS = {"share", "factors"}  # what its optional `outliers` names
ANNOTATIONS = {"DETECTOR", "OBSERVABLE_INCLUDE", "QUBIT_COORDS", "TICK"}
RESETS = {"R", "RX", "RY"}
ARG_DIGITS = 6  # stim writes a circuit's arguments with no more significant digits than this


def _arg(x):
    return float(f"{x:.{ARG_DIGITS}g}")


def check_recipe(noise):
    """Refuse a recipe that leaves a parameter out, names an unknown one, or gives one a value it cannot take."""
    model = noise.get("model")
    if model == "uneven":
        sigma, seed = noise.get("sigma"), noise.get("seed")
        if set(noise) - {"outliers"} != UNEVEN:
            raise ValueError(f"uneven: noise must name exactly {sorted(UNEVEN)}, not {sorted(noise)}")
        if type(sigma) not in (int, float) or not 0 < sigma < math.inf or type(seed) is not int:
            raise ValueError(f"uneven: sigma must be a number above 0 and seed a whole number, not {sigma!r} and {seed!r}")
        if "outliers" in noise:
            outliers = noise["outliers"]
            if not isinstance(outliers, dict) or set(outliers) != OUTLIERS:
                raise ValueError(f"uneven: outliers must name exactly {sorted(OUTLIERS)}")
            share, factors = outliers["share"], outliers["factors"]
            if type(share) not in (int, float) or not 0 < share < 1:
                raise ValueError(f"uneven: the outliers' share must be between 0 and 1, not {share!r}")
            if (not isinstance(factors, list) or len(factors) != 2 or any(type(x) not in (int, float) for x in factors)
                    or not 1 <= factors[0] < factors[1] < math.inf):
                raise ValueError(f"uneven: the outliers' factors must be two rising numbers, 1 or more, not {factors!r}")
        return
    if model not in RECIPES:
        raise ValueError(f"unknown noise model {model!r}: use one of {sorted([*RECIPES, 'uneven'])}, "
                         "or leave noise out for the uniform one")
    for what, got, want in (("noise", set(noise), {"model", "rates"} | RECIPES[model]),
                            ("noise rates", set(noise.get("rates", {})), RATES)):
        if got != want:
            raise ValueError(f"{model}: {what} must name exactly {sorted(want)}, not {sorted(got)}")
    for key, x in [*noise["rates"].items(), *((k, noise[k]) for k in RECIPES[model])]:
        if isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x) or x < 0:
            raise ValueError(f"{model}: {key} must be a number, 0 or more, not {x!r}")
    if noise.get("erasure_fraction", 0) > 1:
        raise ValueError(f"{model}: erasure_fraction must be at most 1")


def _channels(noise, rate, width):
    """The channels for an error of total probability `rate` on one qubit (width 1) or a gate's pair (width 2)."""
    if not _arg(rate):
        return []
    if noise["model"] == "biased":
        # A share bias/(bias + 1) of the errors is dephasing, spread evenly over Z, or over IZ, ZI and ZZ.
        # The other Paulis share the rest evenly.
        z, other = rate * noise["bias"] / (noise["bias"] + 1), rate / (noise["bias"] + 1)
        if width == 1:
            return [("PAULI_CHANNEL_1", [_arg(other / 2), _arg(other / 2), _arg(z)])]
        paulis = [a + b for a in "IXYZ" for b in "IXYZ"][1:]  # stim's order
        return [("PAULI_CHANNEL_2", [_arg(z / 3 if set(q) <= set("IZ") else other / 12) for q in paulis])]
    erased = rate * noise.get("erasure_fraction", 0)
    return [(name, _arg(p)) for name, p in
            (("HERALDED_ERASE", erased), (f"DEPOLARIZE{width}", rate - erased)) if _arg(p) > 0]


def _layers(circuit):
    """The circuit's instructions, in a list for each stretch between TICKs. Refuses what noisy() has no rate for."""
    layers = [[]]
    for inst in circuit:
        gate = stim.gate_data(inst.name)
        known = (inst.name in ANNOTATIONS or inst.name in RESETS or inst.name in MEASURES - {"MPP"}
                 or gate.is_unitary and all(t.is_qubit_target for t in inst.targets_copy()))
        if not known:
            raise ValueError(f"{inst}: no recipe covers this instruction")
        if inst.name == "TICK":
            layers.append([])
        else:
            layers[-1].append(inst)
    return layers


def _qubits(inst):
    return [] if inst.name in ANNOTATIONS else [t.value for t in inst.targets_copy()]


def _uneven(circuit, sigma, seed, outliers=None):
    """The circuit with every channel's rate multiplied by a fixed factor of its own qubit, or pair of qubits.

    The factors are log-normal with mean 1: exp(sigma z - sigma^2 / 2), with z a standard normal number drawn
    from the SHA-256 of the seed, the channel's name and its qubits. So a qubit keeps its factor for a channel in
    every round, and a pair in either order. stim refuses a rate that this takes past a channel's limit.

    With `outliers`, about the `share` of the factors are also multiplied by a number between the two `factors`,
    drawn evenly in its logarithm. Every factor is then divided by the mean this gives, so the mean is 1 again."""
    def uniform(*key):
        return (int(hashlib.sha256(json.dumps(key).encode()).hexdigest()[:12], 16) + 0.5) / 16 ** 12

    if outliers:
        share, (low, high) = outliers["share"], outliers["factors"]
        mean = 1 - share + share * (high - low) / math.log(high / low)
    out = stim.Circuit()
    for inst in circuit:
        gate, args = stim.gate_data(inst.name), inst.gate_args_copy()
        if not gate.is_noisy_gate or not args:
            out.append(inst)
            continue
        targets, width = inst.targets_copy(), 2 if gate.is_two_qubit_gate else 1
        for i in range(0, len(targets), width):
            qubits = targets[i:i + width]
            key = [seed, inst.name, sorted(t.value for t in qubits)]
            factor = math.exp(sigma * NormalDist().inv_cdf(uniform(*key)) - sigma ** 2 / 2)
            if outliers:
                if uniform(*key, "outlier") < share:
                    factor *= low * (high / low) ** uniform(*key, "factor")
                factor /= mean
            out.append(stim.CircuitInstruction(inst.name, qubits, [_arg(a * factor) for a in args], tag=inst.tag))
    return out


def noisy(circuit, p, noise):
    """The circuit with its reference noise replaced by the recipe `noise`, at the physical rate p.

    The circuit must carry the reference recipe, as rescale() demands. That noise is removed, and the recipe
    is put on every operation by its kind, so a recipe can tell a gate from an idle qubit, which the
    reference channels do not. {"model": ..., "rates": {...}} gives RATES; the models are:

    si1000            depolarizing gates and idling, and flips on resets and measurements. SI1000 as
                      published (arXiv:2108.10457) has gate1 0.1, gate2 1, reset 2, measure 5, idle 0.1 and idle_readout 2. The
                      circuit is not recompiled to SI1000's own gates (CZ and Z-basis readout): a CX counts
                      as one two-qubit gate, and an X-basis reset or measurement as one operation.
    biased            the same places, with Z errors favoured on gates and idling: `bias` is the ratio of the
                      probability of an error of Z and I alone to that of any other. Flips keep their rates.
    heralded_erasure  the share `erasure_fraction` of a gate or idling error is a HERALDED_ERASE, and the rest
                      depolarizes. After a two-qubit gate each of its qubits is erased independently, with
                      that probability. Resets and measurements only flip.

    uneven            {"model": "uneven", "sigma": ..., "seed": ...}, with no rates: the reference channels where
                      they are, at a mean rate of p, uneven from one qubit or pair to the next. An optional
                      "outliers": {"share": ..., "factors": [low, high]} makes a few far worse. See _uneven().

    An erasure's herald is a measurement record, so every later record index is rewritten. Each herald is
    also a detector, after all the circuit's own, whose numbers stay the same.
    """
    check_recipe(noise)
    if noise["model"] == "uneven":
        return _uneven(rescale(circuit, p), noise["sigma"], noise["seed"], noise.get("outliers"))
    circuit = rescale(circuit, P_REF).without_noise()  # rescale only checks here
    rate = {k: x * p for k, x in noise["rates"].items()}
    layers = _layers(circuit)
    # Per layer, the qubits whose next operation reads or uses their state: a reset discards it.
    needed, after = set(), []
    for layer in reversed(layers):
        after.append(set(needed))
        for inst in reversed(layer):
            needed = needed - set(_qubits(inst)) if inst.name in RESETS else needed | set(_qubits(inst))
    after.reverse()

    out, touched = stim.Circuit(), set()
    records, heralds, n = [], [], 0  # where each of the circuit's own records is now, the heralds, and the total

    def add(channels, qubits):
        nonlocal n
        for name, arg in channels:
            out.append(name, qubits, arg)
            if name == "HERALDED_ERASE":
                heralds.extend(range(n, n + len(qubits)))
                n += len(qubits)

    for i, layer in enumerate(layers):
        if i:
            out.append("TICK")
        busy, readout = set(), False
        for inst in layer:
            qubits, targets, tag = _qubits(inst), inst.targets_copy(), inst.tag
            busy |= set(qubits)
            if inst.name in ANNOTATIONS:
                moved = [stim.target_rec(records[t.value] - n) if t.is_measurement_record_target else t for t in targets]
                out.append(stim.CircuitInstruction(inst.name, moved, inst.gate_args_copy(), tag=tag))
                continue
            gate = stim.gate_data(inst.name)
            readout |= gate.is_reset or gate.produces_measurements
            flip = _arg(rate["measure"]) if gate.produces_measurements else 0
            out.append(stim.CircuitInstruction(inst.name, targets, [flip] if flip else [], tag=tag))
            if gate.produces_measurements:
                records.extend(range(n, n + len(targets)))
                n += len(targets)
            if gate.is_reset and _arg(rate["reset"]) > 0:
                out.append("Z_ERROR" if inst.name.endswith("X") else "X_ERROR", qubits, _arg(rate["reset"]))
            if gate.is_unitary:
                width = 2 if gate.is_two_qubit_gate else 1
                add(_channels(noise, rate[f"gate{width}"], width), qubits)
        idle = sorted((touched & after[i]) - busy)
        if busy and idle:
            for kind in ("idle", "idle_readout") if readout else ("idle",):
                add(_channels(noise, rate[kind], 1), idle)
        touched |= busy
    for h in heralds:
        out.append("DETECTOR", [stim.target_rec(h - n)])
    return out


def _stim_generated(name, distance, rounds):
    return stim.Circuit.generated(name, distance=distance, rounds=rounds, **dict.fromkeys(
        ("after_clifford_depolarization", "before_round_data_depolarization",
         "before_measure_flip_probability", "after_reset_flip_probability"), P_REF))


# The generated sources: the memory basis of each one's logical observable, and a function that returns
# the circuit at the reference rate from the source's other parameters. A generator makes one basis only,
# and there may be none for the other: stim's colour code comes in Z alone, while
# color_code.py makes the superdense circuit in both. Add a function here for another family. The same
# parameters must always give the same circuit: the pinned stim (requirements-build.txt) and the manifest's
# hash of the generated text hold it to that.
GENERATORS = {f"stim:{name}": (basis, functools.partial(_stim_generated, name)) for name, basis in (
    ("surface_code:rotated_memory_x", "X"), ("surface_code:rotated_memory_z", "Z"),
    ("surface_code:unrotated_memory_x", "X"), ("surface_code:unrotated_memory_z", "Z"),
    ("color_code:memory_xyz", "Z"))}
GENERATORS.update({f"color_code:superdense_memory_{basis.lower()}": (
    basis, functools.partial(color_code.superdense, basis, P_REF)) for basis in "XZ"})
GENERATORS.update({f"transversal_cnot:surface_{basis.lower()}": (
    basis, functools.partial(transversal_cnot.surface, basis, P_REF)) for basis in "XZ"})
GENERATORS.update({f"chamon:memory_{basis.lower()}": (
    basis, functools.partial(chamon.memory, basis, P_REF)) for basis in "XZ"})
GENERATORS.update({f"xzzx:memory_{basis.lower()}": (
    basis, functools.partial(xzzx.memory, basis, P_REF)) for basis in "XZ"})


def source_circuit(task, board, commit):
    """The text of a task's source circuit, and the manifest's record of where it came from."""
    source = task.get("source")
    if source is None:
        path = f"circuits/{task['code']}/memory_{task['basis'].lower()}.stim"
        text = subprocess.run(["git", "-C", str(board), "show", f"{commit}:{path}"],
                              check=True, capture_output=True, text=True).stdout
        return text, {"source_path": path}
    params = dict(source)
    name = params.pop("generator", None)
    if name not in GENERATORS:
        raise SystemExit(f"{task['id']}: unknown generator {name!r}; one of {sorted(GENERATORS)}")
    basis, make = GENERATORS[name]
    if basis != task["basis"]:
        raise SystemExit(f"{task['id']}: {name} makes a {basis}-basis circuit, not {task['basis']}")
    return f"{make(**params)}\n", {"generator": source}


# Every key a task may have. The last ones are optional: see the module docstring.
TASK_KEYS = {"id", "track", "code", "basis", "p", "role", "redundancy", "noise", "source", "dem_options", "emlint",
             "time_categories", "only_basis", "version"}  # the last three are the evaluator's (evaluator/categories.py), not the builder's
OVERRIDES = {"circuit_role", "profile", "extra_checks"}


def check_task(task):
    """Refuse a key the builder does not read, so a misspelled one never builds the default instead."""
    for what, got, known in (("", task, TASK_KEYS), ("emlint ", task.get("emlint", {}), OVERRIDES),
                             ("dem_options ", task.get("dem_options", {}), {"approximate_disjoint_errors"})):
        if set(got) - known:
            raise SystemExit(f"{task['id']}: unknown {what}key {sorted(set(got) - known)}")
    if any(not isinstance(x, bool) for x in task.get("dem_options", {}).values()):
        raise SystemExit(f"{task['id']}: a dem_options value must be true or false")


def decomposed(task):
    """Whether the task's model has its errors decomposed into edges, for matching decoders."""
    return task["track"] == "surface-memory"


def dem_options(task):
    """The options stim derives the task's model with. emlint derives the circuit's model with the same ones."""
    return {"decompose_errors": decomposed(task), **task.get("dem_options", {})}


DIGITS = 12  # significant digits kept in each mechanism's probability


def _target(t):
    if t.is_separator():
        return "^"
    if t.is_relative_detector_id():
        return f"D{t.val}"
    if t.is_logical_observable_id():
        return f"L{t.val}"
    raise ValueError(f"unexpected target {t}")


def _num(x):
    return repr(float(f"{x:.{DIGITS}g}"))


def dem_text(dem):
    """The model's text, written the same way on every platform.

    Stim prints the same probability with different digits on Linux and
    macOS, and its last digits also depend on the CPU, so `str(dem)` gives a
    different text, and hash, on each. This writes the flattened model with
    every number rounded to DIGITS significant digits and printed by
    Python's shortest round-trip repr, which is platform-independent.
    """
    lines = []
    for inst in dem.flattened():
        args = inst.args_copy()
        head = inst.type + (f"({', '.join(_num(a) for a in args)})" if args else "")
        if inst.type not in ("error", "detector", "logical_observable"):
            raise ValueError(f"unexpected instruction {inst.type}")
        lines.append(" ".join([head, *(_target(t) for t in inst.targets_copy())]))
    return "\n".join(lines) + "\n"


def emlint_command():
    """The pinned emlint: the one installed next to this Python, else the first on PATH.

    The workflows run this script as .venv/bin/python without .venv/bin on PATH (a step's own
    $GITHUB_PATH entry only applies to later steps), so a bare "emlint" is not found there."""
    here = pathlib.Path(sys.executable).parent / "emlint"
    return str(here) if here.is_file() else "emlint"


def _outcome(result):
    if result["status"] != "verdict":
        return result["status"]  # skipped or inconclusive
    return "pass" if result["passed"] else f"fail ({result['severity']})"


def lint_settings(task):
    """The emlint settings of a task, as MANIFEST.json records them.

    The two counts come from the code's [[n,k,d]], never from the built
    circuit, so emlint checks the circuit against them. expected_observables
    is a minimum: emlint refuses fewer, not more. expected_redundancy
    is how many detectors are combinations of the others: the redundant
    checks of the memory basis, (checks) - (n - k)/2. A two-block code (every
    qldpc-memory code) has n/2 checks per basis, so k/2 of them; the rotated
    surface code has none. A code of another family names its own count, as
    "redundancy": each held-out code does (held_out.json), and a code with an
    odd k or on a track that LINT does not list must. Heralds add none: each
    is a detector that an error can set off alone. The task's "emlint"
    replaces the track's profile, extra checks or circuit role.
    """
    k = int(task["code"].split("-")[1])
    redundancy, override = task.get("redundancy"), task.get("emlint", {})
    if redundancy is None:
        if task["track"] not in LINT:
            raise SystemExit(f"{task['code']}: the track {task['track']} implies no redundancy; give the task its own")
        if task["track"] == "qldpc-memory" and k % 2:
            raise SystemExit(f"{task['code']}: a two-block code has an even k; give this family its own redundancy")
        redundancy = k // 2 if task["track"] == "qldpc-memory" else 0
    chosen = {**LINT.get(task["track"], {}), **override}
    if not {"profile", "extra_checks"} <= set(chosen):
        raise SystemExit(f"{task['code']}: the track {task['track']} has no emlint settings; "
                         "give the task its own profile and extra_checks")
    return {
        "profile": chosen["profile"],
        "extra_checks": chosen["extra_checks"],
        "context": {
            "circuit_role": chosen.get("circuit_role", "memory"),
            "complete_syndrome": True,
            "expected_observables": k,
            "expected_redundancy": redundancy,
        },
        # Applied to the circuit only: the options its shipped model was derived with.
        "dem_options": dem_options(task),
    }


def _emlint_report(path, args):
    """emlint's JSON report on the file; refuses the file on any error, warning or inconclusive check."""
    cmd = [emlint_command(), "check", *args, "--severity", "info", str(path)]
    r = subprocess.run([*cmd, "--format", "json"], capture_output=True, text=True)
    if r.returncode != 0:
        text = subprocess.run(cmd, capture_output=True, text=True)
        raise SystemExit(f"emlint refused {path.name} (exit {r.returncode}):\n{text.stdout}{text.stderr}")
    return json.loads(r.stdout)


def lint(path, layer, settings):
    """emlint must report no errors or warnings on the file (RULES.md).

    `layer` is "circuit" for a .stim file, which emlint lints with its circuit
    checks and the model it derives, or "dem" for the model file that is
    shipped. `settings` is lint_settings(task). emlint refuses a check outside
    the profile it runs under, so the extra checks are a second run. Writes
    both of emlint's full JSON reports next to the file and returns the
    outcome of every check, by rule id: the model checks under "checks" and
    the circuit checks under "provisional". Reports keep info findings, which
    never change emlint's exit code: on a decomposed model, signature
    collisions are reported at info.
    """
    common = []
    if layer == "circuit":
        common.append("--circuit")
        for key, value in settings["dem_options"].items():
            common += ["--dem-option", f"{key}={json.dumps(value)}"]
    for key, value in settings["context"].items():
        common += ["--context", f"{key}={value if isinstance(value, str) else json.dumps(value)}"]
    out = {"checks": {}, "provisional": {}}
    runs = [("", ["--profile", settings["profile"]])]
    if settings["extra_checks"]:
        runs.append(("-extra", ["--only", ",".join(settings["extra_checks"])]))
    for suffix, selection in runs:
        report = _emlint_report(path, common + selection)
        path.with_name(f"{path.stem}.{layer}{suffix}.emlint.json").write_text(json.dumps(report, indent=1) + "\n")
        for x in report["results"]:
            out["checks" if x["rule_id"].startswith("DEM") else "provisional"][x["rule_id"]] = _outcome(x)
    return {part: dict(sorted(outcomes.items())) for part, outcomes in out.items()}


def emlint_version():
    """The version line of the pinned emlint. Fails if emlint does, or if it prints nothing."""
    r = subprocess.run([emlint_command(), "--version"], capture_output=True, text=True)
    if r.returncode != 0 or not r.stdout.strip():
        raise SystemExit(f"emlint --version failed (exit {r.returncode}):\n{r.stdout}{r.stderr}")
    return r.stdout.strip()


def sha256(text):
    return hashlib.sha256(text.encode()).hexdigest()


def build(board, check_lint=True, tasks=None):
    """Build suite.json's tasks, or `tasks`, and return their manifest."""
    suite = json.loads((HERE / "suite.json").read_text())
    commit = suite["source"]["commit"]
    TASKS.mkdir(exist_ok=True)
    emlint = emlint_version() if check_lint else None
    manifest = {"source": suite["source"], "stim_version": stim.__version__, "emlint": emlint, "tasks": {}}
    for task in suite["tasks"] if tasks is None else tasks:
        check_task(task)
        text, origin = source_circuit(task, board, commit)
        circuit = stim.Circuit(text)
        circuit = noisy(circuit, task["p"], task["noise"]) if "noise" in task else rescale(circuit, task["p"])
        dem = circuit.detector_error_model(**dem_options(task))
        ctext, dtext = str(circuit) + "\n", dem_text(dem)
        if stim.Circuit(ctext) != circuit:
            raise SystemExit(f"{task['id']}: the written circuit is not the one the model was derived from; "
                             f"stim writes {ARG_DIGITS} significant digits, so give p no more")
        if stim.DetectorErrorModel(dtext).approx_equals(dem, atol=1e-11) is False:
            raise SystemExit(f"{task['id']}: the written model does not match stim's")
        (TASKS / f"{task['id']}.stim").write_text(ctext)
        (TASKS / f"{task['id']}.dem").write_text(dtext)
        manifest["tasks"][task["id"]] = {
            **origin,
            "source_sha256": sha256(text),
            **({"noise": task["noise"]} if "noise" in task else {}),
            "circuit_sha256": sha256(ctext),
            "dem_sha256": sha256(dtext),
            "detectors": dem.num_detectors,
            "observables": dem.num_observables,
            "mechanisms": dem.num_errors,
        }
        if check_lint:
            settings = lint_settings(task)
            circuit_lint = lint(TASKS / f"{task['id']}.stim", "circuit", settings)
            dem_lint = lint(TASKS / f"{task['id']}.dem", "dem", settings)
            manifest["tasks"][task["id"]]["emlint"] = {
                **settings, "circuit": circuit_lint["checks"], "dem": dem_lint["checks"]}
            manifest["tasks"][task["id"]]["emlint_provisional"] = circuit_lint["provisional"]
        print(task["id"], dem.num_detectors, dem.num_observables, dem.num_errors, flush=True)
    return manifest


def check_files():
    """Check the built files on disk against MANIFEST.json. Returns the manifest."""
    manifest = json.loads((TASKS / "MANIFEST.json").read_text())
    for tid, entry in manifest["tasks"].items():
        for ext, key in ((".stim", "circuit_sha256"), (".dem", "dem_sha256")):
            path = TASKS / f"{tid}{ext}"
            if not path.exists() or hashlib.sha256(path.read_bytes()).hexdigest() != entry[key]:
                raise SystemExit(f"{path.name}: missing or not the pinned bytes; run suite/build.py")
    return manifest


def drift(built, pinned):
    """Every difference between the built and the pinned manifest, one line each."""
    out = []
    # Under another emlint version, only the version and the model checks count: see the module docstring.
    skip = {"emlint_provisional"} if built.get("emlint") != pinned.get("emlint") else set()
    for tid in sorted(set(built["tasks"]) | set(pinned["tasks"])):
        b, q = built["tasks"].get(tid) or {}, pinned["tasks"].get(tid) or {}
        for k in sorted((set(b) | set(q)) - skip):
            if b.get(k) != q.get(k):
                out.append(f"drift: {tid} {k}: built {b.get(k)!r}, pinned {q.get(k)!r}")
    for key in sorted((set(built) | set(pinned)) - {"tasks"}):
        if built.get(key) != pinned.get(key):
            out.append(f"drift: {key}: built {built.get(key)!r}, pinned {pinned.get(key)!r}")
    return out


def one_line_per_task(manifest):
    """The layout of every manifest but the suite's own: a line for each model, so adding a code to the pool is a two-line diff."""
    head = json.dumps({k: v for k, v in manifest.items() if k != "tasks"}, indent=1).removesuffix("\n}")
    tasks = ",\n".join(f"  {json.dumps(t)}: {json.dumps(e)}" for t, e in manifest["tasks"].items())
    return f'{head},\n "tasks": {{\n{tasks}\n }}\n}}\n'


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--board", required=True, help="a clone of unitaryfoundation/qldpc-challenge")
    ap.add_argument("--update", action="store_true", help="rewrite MANIFEST.json instead of checking it")
    ap.add_argument("--write-built", metavar="PATH", help="also write the built manifest here")
    ap.add_argument("--no-lint", action="store_true", help="skip emlint (local use only; CI always lints)")
    which = ap.add_mutually_exclusive_group()
    which.add_argument("--held-out", nargs="+", metavar="CODE",
                       help="build these codes of the held-out pool instead of the tasks, or `all` of them")
    which.add_argument("--reported", nargs="+", metavar="NAME",
                       help="build these reported-only tasks instead of the ranked ones, or `all` of them")
    which.add_argument("--next", action="store_true",
                       help="build the ranked tasks of the next suite version instead of the ones in force")
    args = ap.parse_args(argv)
    chosen = args.held_out or args.reported or (["all"] if args.next else None)
    whole = chosen in (None, ["all"])
    if args.update and not whole:
        raise SystemExit("--update rewrites the whole manifest: pass `all`")
    if args.held_out:
        pool = held_out.load()
        entries = pool["codes"] if whole else [held_out.entry_of(c, pool) for c in chosen]
        tasks, path = [t for e in entries for t in held_out.tasks(e)], held_out.MANIFEST
    elif args.reported:
        doc = reported.load()
        entries = doc["tasks"] if whole else [reported.entry_of(n, doc) for n in chosen]
        tasks, path = [t for e in entries for t in reported.tasks(e)], reported.MANIFEST
    elif args.next:
        tasks, path = json.loads((HERE / "next.json").read_text())["tasks"], HERE / "NEXT_MANIFEST.json"
        # They join the ones in force when the version switches, so no name may be taken already.
        categories.check_names(json.loads((HERE / "suite.json").read_text())["tasks"] + tasks)
    else:
        tasks, path = None, TASKS / "MANIFEST.json"
    built = build(args.board, check_lint=not args.no_lint, tasks=tasks)
    for e in entries if args.reported else ():
        for nominal, sampled in reported.models(e):
            reported.check_pair(e["name"], built["tasks"][nominal["id"]], built["tasks"][sampled["id"]])
    if args.write_built:
        pathlib.Path(args.write_built).write_text(json.dumps(built, indent=1) + "\n")
    if args.update:
        path.write_text(one_line_per_task(built) if chosen else json.dumps(built, indent=1) + "\n")
        return 0
    pinned = json.loads(path.read_text())
    if not whole:  # only what was asked for
        pinned["tasks"] = {t: e for t, e in pinned["tasks"].items() if t in built["tasks"]}
    if args.no_lint:  # nothing was linted, so take the pinned lint record as it is
        built["emlint"] = pinned.get("emlint")
        for tid, entry in built["tasks"].items():
            for key in ("emlint", "emlint_provisional"):
                if key in (pinned["tasks"].get(tid) or {}):
                    entry[key] = pinned["tasks"][tid][key]
    differences = drift(built, pinned)
    if differences:
        print("\n".join(differences), file=sys.stderr)
        return 1
    what = "held-out codes match" if args.held_out else "reported-only tasks match" if args.reported else \
        "next version's tasks match" if args.next else "suite matches"
    print(f"{what} {path.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
