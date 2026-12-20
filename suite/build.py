"""Build the task suite from the pinned qLDPC Code Challenge commit, and check it against MANIFEST.json.

    python suite/build.py --board /path/to/qldpc-challenge            # build, fail on any drift
    python suite/build.py --board /path/to/qldpc-challenge --update   # build and rewrite MANIFEST.json

For each task it reads `circuits/<code>/memory_<basis>.stim` at the commit
pinned in suite.json (with `git show`, so the clone's checkout does not
matter), rescales the board's noise recipe from its reference rate to the
task's rate, and writes the circuit and its detector error model under
suite/tasks/. The model is written by dem_text, not stim, so its text and
hash are the same on every platform. Surface-memory models have their errors decomposed into edges
so matching decoders can read them; qLDPC models are not decomposed. Every
built circuit, and the model written next to it, must pass emlint with no
errors or warnings. emlint's full JSON reports go next to them as
<task>.circuit.emlint.json and <task>.dem.emlint.json.

Only MANIFEST.json is committed. It pins the SHA-256 of every upstream file,
built circuit and model, the emlint version, and each emlint check's outcome
per task. Without --update, any difference from it is an error, so the
official evaluator and the drift check rebuild the same bytes and the same
lint verdicts.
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
P_REF = 0.001  # the rate the board commits its circuits at
NOISE = {"X_ERROR", "Z_ERROR", "DEPOLARIZE1", "DEPOLARIZE2"}
MEASURES = {"M", "MX", "MY", "MR", "MRX", "MRY", "MPP"}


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


def lint(path, layer):
    """emlint must report no errors or warnings on the file (RULES.md).

    `layer` is "circuit" for a .stim file, which emlint lints with its circuit
    checks and the model it derives, or "dem" for the model file that is
    shipped. Writes emlint's full JSON report next to the file and returns
    the outcome of every check, by rule id, for MANIFEST.json. Reports keep
    info findings, which never change emlint's exit code: on a decomposed
    model, signature collisions are reported at info.
    """
    cmd = [emlint_command(), "check", "--severity", "info", "--format", "json", str(path)]
    if layer == "circuit":
        cmd.insert(2, "--circuit")
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        text = subprocess.run([c for c in cmd if c not in ("--format", "json")], capture_output=True, text=True)
        raise SystemExit(f"emlint refused {path.name} (exit {r.returncode}):\n{text.stdout}{text.stderr}")
    report = json.loads(r.stdout)
    path.with_name(f"{path.stem}.{layer}.emlint.json").write_text(json.dumps(report, indent=1) + "\n")
    return {"exit": r.returncode, "checks": {x["rule_id"]: _outcome(x) for x in report["results"]}}


def sha256(text):
    return hashlib.sha256(text.encode()).hexdigest()


def build(board, check_lint=True):
    suite = json.loads((HERE / "suite.json").read_text())
    commit = suite["source"]["commit"]
    TASKS.mkdir(exist_ok=True)
    emlint = subprocess.run([emlint_command(), "--version"], capture_output=True, text=True).stdout.strip() \
        if check_lint else None
    manifest = {"source": suite["source"], "stim_version": stim.__version__, "emlint": emlint, "tasks": {}}
    for task in suite["tasks"]:
        path = f"circuits/{task['code']}/memory_{task['basis'].lower()}.stim"
        text = subprocess.run(["git", "-C", str(board), "show", f"{commit}:{path}"],
                              check=True, capture_output=True, text=True).stdout
        circuit = rescale(stim.Circuit(text), task["p"])
        dem = circuit.detector_error_model(decompose_errors=task["track"] == "surface-memory")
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
            manifest["tasks"][task["id"]]["emlint"] = {
                "circuit": lint(TASKS / f"{task['id']}.stim", "circuit"),
                "dem": lint(TASKS / f"{task['id']}.dem", "dem"),
            }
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


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--board", required=True, help="a clone of unitaryfoundation/qldpc-challenge")
    ap.add_argument("--update", action="store_true", help="rewrite MANIFEST.json instead of checking it")
    ap.add_argument("--write-built", metavar="PATH", help="also write the built manifest here")
    ap.add_argument("--no-lint", action="store_true", help="skip emlint (local use only; CI always lints)")
    args = ap.parse_args(argv)
    built = build(args.board, check_lint=not args.no_lint)
    path = TASKS / "MANIFEST.json"
    if args.write_built:
        pathlib.Path(args.write_built).write_text(json.dumps(built, indent=1) + "\n")
    if args.update:
        path.write_text(json.dumps(built, indent=1) + "\n")
        return 0
    pinned = json.loads(path.read_text())
    if args.no_lint:  # nothing was linted, so take the pinned lint record as it is
        built["emlint"] = pinned.get("emlint")
        for tid, entry in built["tasks"].items():
            if "emlint" in (pinned["tasks"].get(tid) or {}):
                entry["emlint"] = pinned["tasks"][tid]["emlint"]
    if built != pinned:
        for tid in sorted(set(built["tasks"]) | set(pinned["tasks"])):
            b, q = built["tasks"].get(tid) or {}, pinned["tasks"].get(tid) or {}
            for k in sorted(set(b) | set(q)):
                if b.get(k) != q.get(k):
                    print(f"drift: {tid} {k}: built {b.get(k)!r}, pinned {q.get(k)!r}", file=sys.stderr)
        for key in ("source", "stim_version", "emlint"):
            if built[key] != pinned[key]:
                print(f"drift: {key}: built {built[key]!r}, pinned {pinned[key]!r}", file=sys.stderr)
        return 1
    print("suite matches MANIFEST.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
