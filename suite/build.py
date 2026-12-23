"""Build the task suite from the pinned qLDPC Code Challenge commit, and check it against MANIFEST.json.

    python suite/build.py --board /path/to/qldpc-challenge            # build, fail on any drift
    python suite/build.py --board /path/to/qldpc-challenge --update   # build and rewrite MANIFEST.json
    python suite/build.py --board /path/to/qldpc-challenge --held-out all|<track>.<code>...   # the held-out pool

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

--held-out builds codes of the held-out pool (held_out.json) instead of the tasks, the same way, and checks
them against HELD_OUT_MANIFEST.json. An official run builds only the codes it drew.
"""

import argparse
import hashlib
import json
import pathlib
import subprocess
import sys

import stim

HERE = pathlib.Path(__file__).resolve().parent
TASKS = HERE / "tasks"
sys.path.insert(0, str(HERE.parent / "evaluator"))
import held_out  # noqa: E402
P_REF = 0.001  # the rate the board commits its circuits at
NOISE = {"X_ERROR", "Z_ERROR", "DEPOLARIZE1", "DEPOLARIZE2"}
MEASURES = {"M", "MX", "MY", "MR", "MRX", "MRY", "MPP"}


# How emlint is run on each track. A profile also leaves out some of emlint's default checks, so
# extra_checks names the ones to run beside it. One default check is left out on both tracks:
# mechanism_time_span needs detector coordinates, which these circuits do not carry.
LINT = {
    # No profile is made for hypergraph decoders. strict-dem is the one that asks nothing of them:
    # graphlike warns on every mechanism with more than two detectors, which these models have by design.
    "qldpc-memory": {"profile": "strict-dem", "extra_checks": ["observable_independence", "detector_redundancy"]},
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


def decomposed(task):
    """Whether the task's model has its errors decomposed into edges, for matching decoders."""
    return task["track"] == "surface-memory"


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
    surface code has none. A qLDPC code of another family needs its own count.
    """
    k = int(task["code"].split("-")[1])
    redundancy = task.get("redundancy")  # a held-out code names its own (held_out.json)
    if redundancy is None and task["track"] == "qldpc-memory" and k % 2:
        raise SystemExit(f"{task['code']}: a two-block code has an even k; give this family its own expected_redundancy")
    return {
        **LINT[task["track"]],
        "context": {
            "circuit_role": "memory",
            "complete_syndrome": True,
            "expected_observables": k,
            "expected_redundancy": redundancy if redundancy is not None else k // 2 if task["track"] == "qldpc-memory" else 0,
        },
        # Applied to the circuit only: the options its shipped model was derived with.
        "dem_options": {"decompose_errors": decomposed(task)},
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
    for suffix, selection in (("", ["--profile", settings["profile"]]),
                              ("-extra", ["--only", ",".join(settings["extra_checks"])])):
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
        path = f"circuits/{task['code']}/memory_{task['basis'].lower()}.stim"
        text = subprocess.run(["git", "-C", str(board), "show", f"{commit}:{path}"],
                              check=True, capture_output=True, text=True).stdout
        circuit = rescale(stim.Circuit(text), task["p"])
        dem = circuit.detector_error_model(decompose_errors=decomposed(task))
        ctext, dtext = str(circuit) + "\n", dem_text(dem)
        if stim.DetectorErrorModel(dtext).approx_equals(dem, atol=1e-11) is False:
            raise SystemExit(f"{task['id']}: the written model does not match stim's")
        (TASKS / f"{task['id']}.stim").write_text(ctext)
        (TASKS / f"{task['id']}.dem").write_text(dtext)
        manifest["tasks"][task["id"]] = {
            "source_path": path,
            "source_sha256": sha256(text),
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
    """The held-out manifest's layout: a line for each model, so adding a code to the pool is a two-line diff."""
    head = json.dumps({k: v for k, v in manifest.items() if k != "tasks"}, indent=1).removesuffix("\n}")
    tasks = ",\n".join(f"  {json.dumps(t)}: {json.dumps(e)}" for t, e in manifest["tasks"].items())
    return f'{head},\n "tasks": {{\n{tasks}\n }}\n}}\n'


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--board", required=True, help="a clone of unitaryfoundation/qldpc-challenge")
    ap.add_argument("--update", action="store_true", help="rewrite MANIFEST.json instead of checking it")
    ap.add_argument("--write-built", metavar="PATH", help="also write the built manifest here")
    ap.add_argument("--no-lint", action="store_true", help="skip emlint (local use only; CI always lints)")
    ap.add_argument("--held-out", nargs="+", metavar="CODE",
                    help="build these codes of the held-out pool instead of the tasks, or `all` of them")
    args = ap.parse_args(argv)
    if args.held_out:
        pool = held_out.load()
        whole = args.held_out == ["all"]
        if args.update and not whole:
            raise SystemExit("--update rewrites the whole held-out manifest: pass --held-out all")
        entries = pool["codes"] if whole else [held_out.entry_of(c, pool) for c in args.held_out]
        tasks = [t for e in entries for t in held_out.tasks(e)]
        built, path = build(args.board, check_lint=not args.no_lint, tasks=tasks), held_out.MANIFEST
    else:
        built, path = build(args.board, check_lint=not args.no_lint), TASKS / "MANIFEST.json"
    if args.write_built:
        pathlib.Path(args.write_built).write_text(json.dumps(built, indent=1) + "\n")
    if args.update:
        path.write_text(one_line_per_task(built) if args.held_out else json.dumps(built, indent=1) + "\n")
        return 0
    pinned = json.loads(path.read_text())
    if args.held_out and not whole:  # only the codes asked for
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
    print(f"{'held-out codes match' if args.held_out else 'suite matches'} {path.name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
