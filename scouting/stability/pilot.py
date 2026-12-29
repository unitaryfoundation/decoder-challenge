"""Does a stability experiment separate decoders differently from a memory experiment? A pilot for issue #281.

    python scouting/stability/pilot.py lint --board CLONE        # emlint, with the suite's settings
    python scouting/stability/pilot.py run --board CLONE         # decode; finished chunks are kept, so it can restart
    python scouting/stability/pilot.py show                      # the tables, from results.jsonl
    python scouting/stability/pilot.py sources --board CLONE     # which noise the failures come from

`--noise si1000` does the first three with the SI1000 noise of the suite's reported task si1000.30-4-6, at its rate,
with sizes of its own and results in results-si1000.jsonl.

PAIRS sets a stability experiment beside a memory experiment of the suite's noise, rate and round structure, chosen
with PyMatching alone to have about as many detectors and failures. Every decoder of an experiment gets the same
shots. The seeds are fixed and public: draft numbers, not the evaluator's shots. Times are CPU time in this process,
on whatever machine runs it, not in the worker container.
"""

import argparse
import json
import math
import os
import pathlib
import sys
import tempfile
import time

os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")  # read when numpy is imported

ROOT = pathlib.Path(__file__).resolve().parents[2]
for d in ("suite", "baselines"):
    sys.path.insert(0, str(ROOT / d))
import numpy as np  # noqa: E402
import stim  # noqa: E402

import baselines  # noqa: E402
import build  # noqa: E402
import stability  # noqa: E402

HERE = pathlib.Path(__file__).parent
CHUNK = 500
REFERENCE = "bplsd"
DECODERS = {"bplsd": "serial BP+LSD-0", "pymatching": "PyMatching", "beliefmatching": "BeliefMatching",
            "ebp_pymatching": "EBP + PyMatching", "relay_nconv1": "fast Relay-BP"}
# noise: (rate, {name: (what it is, shots per basis)}, pairs, first seed, results with one line per finished chunk)
UNIFORM = {"memory-49-1-7": ({"code": "49-1-7"}, 4_000), "stability-8-5": ({"size": 8, "rounds": 5}, 4_000),
           "memory-25-1-5": ({"code": "25-1-5"}, 10_000), "stability-6-4": ({"size": 6, "rounds": 4}, 10_000)}
SI1000 = {"memory-49-1-7": ({"code": "49-1-7"}, 8_000), "stability-8-6": ({"size": 8, "rounds": 6}, 8_000),
          "memory-25-1-5": ({"code": "25-1-5"}, 20_000), "stability-6-5": ({"size": 6, "rounds": 5}, 20_000)}
SETS = {"uniform": (0.003, UNIFORM, [("stability-8-5", "memory-49-1-7"), ("stability-6-4", "memory-25-1-5")],
                    281_000_000, HERE / "results.jsonl"),
        "si1000": (0.0025, SI1000, [("stability-8-6", "memory-49-1-7"), ("stability-6-5", "memory-25-1-5")],
                   282_000_000, HERE / "results-si1000.jsonl")}
NOISE = "uniform"
P, EXPERIMENTS, PAIRS, SEED, RESULTS = SETS[NOISE]


def choose(noise):
    global NOISE, P, EXPERIMENTS, PAIRS, SEED, RESULTS
    NOISE = noise
    P, EXPERIMENTS, PAIRS, SEED, RESULTS = SETS[noise]


def circuit(name, basis, board):
    """The experiment's circuit at the reference rate."""
    what = EXPERIMENTS[name][0]
    if "size" in what:
        return stability.stability(basis, build.P_REF, **what)
    commit = json.loads((ROOT / "suite" / "suite.json").read_text())["source"]["commit"]
    return stim.Circuit(build.source_circuit({"id": name, "basis": basis, **what}, board, commit)[0])


def at_rate(c):
    """The circuit with the chosen noise at the rate P."""
    if NOISE == "uniform":
        return build.rescale(c, P)
    tasks = json.loads((ROOT / "suite" / "reported.json").read_text())["tasks"]
    return build.noisy(c, P, next(t["noise"] for t in tasks if t["name"] == "si1000.30-4-6"))


def seed(name, basis, chunk):
    return SEED + 100_000 * list(EXPERIMENTS).index(name) + 1_000 * "XZ".index(basis) + chunk


def finished():
    return [json.loads(line) for line in RESULTS.read_text().splitlines()] if RESULTS.exists() else []


def lint(board):
    for name, (what, _) in EXPERIMENTS.items():
        for basis in "XZ":
            # A patch with no logical qubit has no [[n, k, d]]: the 1 is the number of observables emlint expects.
            code = what.get("code", f"{what.get('size', 0) ** 2}-1-{what.get('rounds')}")
            settings = build.lint_settings({"id": name, "track": "surface-memory", "code": code,
                                            "emlint": {"circuit_role": name.split("-")[0]}})
            c = at_rate(circuit(name, basis, board))
            with tempfile.TemporaryDirectory() as tmp:
                path = pathlib.Path(tmp) / "x.stim"
                path.write_text(f"{c}\n")
                path.with_suffix(".dem").write_text(build.dem_text(c.detector_error_model(**settings["dem_options"])))
                for layer, suffix in (("circuit", ".stim"), ("dem", ".dem")):
                    out = build.lint(path.with_suffix(suffix), layer, settings)
                    odd = {k: v for part in out.values() for k, v in part.items() if v != "pass"}
                    print(name, basis, layer, "no errors or warnings;", f"not a plain pass: {odd}")


def run(board):
    done = {(c["experiment"], c["basis"], c["chunk"]) for c in finished()}
    for name, (_, shots) in EXPERIMENTS.items():
        for basis in "XZ":
            c = at_rate(circuit(name, basis, board))
            dem = c.detector_error_model(decompose_errors=True)
            compiled = None
            for chunk in range(shots // CHUNK):
                if (name, basis, chunk) in done:
                    continue
                compiled = compiled or {k: getattr(baselines, k).compile_decoder_for_dem(dem=dem) for k in DECODERS}
                dets, obs = c.compile_detector_sampler(seed=seed(name, basis, chunk)).sample(
                    CHUNK, separate_observables=True, bit_packed=True)
                out = {"experiment": name, "basis": basis, "p": P, "chunk": chunk, "seed": seed(name, basis, chunk),
                       "shots": CHUNK, "dem_sha256": build.sha256(build.dem_text(dem)), "decoders": {}}
                for k, decoder in compiled.items():
                    start = time.process_time()
                    guess = decoder.decode_shots_bit_packed(bit_packed_detection_event_data=dets)
                    spent = time.process_time() - start
                    failed = np.flatnonzero((guess != obs).any(axis=1))
                    out["decoders"][k] = {"cpu_seconds": round(spent, 4), "failed_shots": failed.tolist()}
                with RESULTS.open("a") as f:
                    f.write(json.dumps(out) + "\n")
                print(name, basis, chunk, {k: len(v["failed_shots"]) for k, v in out["decoders"].items()}, flush=True)


def wilson(k, n, z=1.959964):
    p, w = k / n, 1 + z * z / n
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / w
    return (p + z * z / (2 * n)) / w - half, (p + z * z / (2 * n)) / w + half


def load(name):
    """{decoder: (failure mask over all shots, CPU seconds per shot)}, both bases pooled."""
    chunks = [c for c in finished() if c["experiment"] == name]
    want = 2 * EXPERIMENTS[name][1]
    if sum(c["shots"] for c in chunks) != want:
        raise SystemExit(f"{name}: {sum(c['shots'] for c in chunks)} of {want} shots are done")
    out = {}
    for k in DECODERS:
        mask = np.zeros((len(chunks), CHUNK), dtype=bool)
        for i, c in enumerate(chunks):
            mask[i, c["decoders"][k]["failed_shots"]] = True
        out[k] = mask.ravel(), sum(c["decoders"][k]["cpu_seconds"] for c in chunks) / want
    return out


def mcnemar(a, b):
    """Two-sided exact p-value from the shots that only one of the two failed."""
    x, n = min(a, b), a + b
    return min(1.0, 2 * sum(math.comb(n, i) for i in range(x + 1)) / 2 ** n) if n else 1.0


def log_ratio(mask, reference):
    """The log of a decoder's failure rate over the reference's, and its variance, on shared shots.

    The delta method: with a and b failures, j of them shared, the variance is 1/a + 1/b - 2j/(ab)."""
    a, b, j = int(mask.sum()), int(reference.sum()), int((mask & reference).sum())
    return math.log(a / b), 1 / a + 1 / b - 2 * j / (a * b)


def interval(log, variance):
    half = 1.959964 * math.sqrt(variance)
    return f"{math.exp(log):.2f} ({math.exp(log - half):.2f} to {math.exp(log + half):.2f})"


def show():
    data = {name: load(name) for name in EXPERIMENTS}
    for name, rows in data.items():
        ref = rows[REFERENCE][0]
        print(f"\n{name}, {len(ref)} shots\ndecoder | failures | rate (95%) | only it / only {REFERENCE} failed, p | s/shot")
        for k, (mask, seconds) in rows.items():
            low, high = wilson(int(mask.sum()), len(mask))
            only, other = int((mask & ~ref).sum()), int((ref & ~mask).sum())
            print(f"{DECODERS[k]} | {mask.sum()} | {100 * mask.mean():.2f}% ({100 * low:.2f} to {100 * high:.2f}) | "
                  f"{only} / {other}, {mcnemar(only, other):.2g} | {seconds:.5f}")
    for stab, mem in PAIRS:
        print(f"\nfailures relative to {DECODERS[REFERENCE]}: {stab} | {mem} | the first over the second")
        for k in DECODERS:
            if k != REFERENCE:
                (s, vs), (m, vm) = (log_ratio(data[n][k][0], data[n][REFERENCE][0]) for n in (stab, mem))
                print(f"{DECODERS[k]} | {interval(s, vs)} | {interval(m, vm)} | {interval(s - m, vs + vm)}")


def without(c, names):
    """The circuit without the noise of the named kinds: reset and readout flips, idling or gates."""
    out = stim.Circuit()
    for inst in c:
        flips = inst.name in ("X_ERROR", "Z_ERROR") or inst.name in build.MEASURES and inst.gate_args_copy()
        if flips and "flips" in names:
            if inst.name in build.MEASURES:
                out.append(inst.name, inst.targets_copy())
        elif not (inst.name == "DEPOLARIZE1" and "idle" in names or inst.name == "DEPOLARIZE2" and "gates" in names):
            out.append(inst)
    return out


def sources(board, shots=100_000):
    """PyMatching's failure rate with one kind of noise turned off, against the rate with all of it."""
    import pymatching
    for name in EXPERIMENTS:
        rates = {}
        for off in ("nothing", "flips", "idle", "gates"):
            failed = 0
            for basis in "XZ":
                c = without(build.rescale(circuit(name, basis, board), P), [off])
                dets, obs = c.compile_detector_sampler(seed=281).sample(shots, separate_observables=True)
                matching = pymatching.Matching.from_detector_error_model(c.detector_error_model(decompose_errors=True))
                failed += int((matching.decode_batch(dets) != obs).any(axis=1).sum())
            rates[off] = failed / (2 * shots)
        print(name, {k: f"{100 * v:.3f}% ({v / rates['nothing']:.2f})" for k, v in rates.items()}, flush=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("what", choices=["lint", "run", "show", "sources"])
    ap.add_argument("--board", help="a clone of unitaryfoundation/qldpc-challenge")
    ap.add_argument("--noise", choices=list(SETS), default="uniform")
    args = ap.parse_args()
    if args.what == "sources" and args.noise != "uniform":
        ap.error("sources knows the uniform noise only")
    choose(args.noise)
    if args.what == "show":
        return show()
    if not args.board:
        ap.error("--board is needed")
    {"lint": lint, "run": run, "sources": sources}[args.what](args.board)


if __name__ == "__main__":
    main()
