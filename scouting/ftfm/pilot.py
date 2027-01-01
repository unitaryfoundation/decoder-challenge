"""The stochastic decoder fFTFM against Relay-BP on qldpc-memory.72-12-6: the runs behind
fieldnotes/2027-01-01-stochastic-decoding.md. Build the suite first (`uv run cli/decoder.py setup`).

    uv run python scouting/ftfm/pilot.py show              # the note's tables, from results.jsonl
    uv run python scouting/ftfm/pilot.py check --count 40  # decode shots again and compare with results.jsonl
    uv run python scouting/ftfm/pilot.py tune              # the settings comparison, on tuning.jsonl (minutes)
    uv run python scouting/ftfm/pilot.py timing            # CPU time, decoders taking turns on the same shots

The files hold the shots themselves, as bit-packed hex, because Stim's samples for a seed depend on the processor.
results.jsonl has 500 shots per basis. Its relaybp, bplsd and gf (Guided Frontier) outcomes come from the run in
fieldnotes/2026-12-29-guided-frontier.md. `solved_at` is the running cycle count at each solution of fFTFM, which had
at most 100 attempts of 768 cycles and stopped at 10 solutions. tuning.jsonl has 40 hard shots of a separate sample: the
paper's settings needed over 1,500 cycles for a first solution, or found none in 20 attempts.
All numbers are draft numbers from local machines, not the evaluator's.
"""

import argparse
import json
import math
import os
import pathlib
import sys
import time
from concurrent.futures import ProcessPoolExecutor

os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")  # read when numpy is imported
import numpy as np  # noqa: E402

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parents[1]
for d in (HERE, ROOT / "baselines", ROOT / "evaluator"):
    sys.path.insert(0, str(d))

SIZES = (1, 2, 3, 5, 10)  # solutions to stop at
ATTEMPTS = 100
BUDGET = 6000  # tuning: cycles per shot and setting
SETTINGS = {
    "paper": {}, "slow": dict(edge=(2, 6), marg=(3, 7)), "slower": dict(edge=(0, 3), marg=(0, 4)),
    "fast": dict(edge=(4, 12), marg=(5, 13)), "marginal fast": dict(marg=(15, 15)), "256 cycles": dict(cycles=256),
    "3000 cycles": dict(cycles=3000), "counter 2": dict(sat=2), "counter 12": dict(sat=12),
    "prior 0.85": dict(nds=0.85), "prior 1.2": dict(nds=1.2), "prior 1.4": dict(nds=1.4),
}


def read(name):
    return [json.loads(line) for line in (HERE / name).read_text().splitlines()]


def model(basis):
    import stim
    from baselines import dem_matrices
    dem = stim.DetectorErrorModel.from_file(str(ROOT / f"suite/tasks/qldpc-memory.72-12-6-{basis}-p0.004.dem"))
    return dem, dem_matrices(dem)


def bits(row, dem):
    """A shot's detectors, and its observables as one integer."""
    d = np.unpackbits(np.frombuffer(bytes.fromhex(row["dets"]), np.uint8), bitorder="little")[:dem.num_detectors]
    return d, int.from_bytes(bytes.fromhex(row["obs"]), "little")


def two_sided(x, y):
    n = x + y
    return min(1.0, 2 * sum(math.comb(n, i) for i in range(min(x, y) + 1)) / 2 ** n)


def show(_):
    import stats
    rows = read("results.jsonl")
    n = len(rows)
    fail = {k: np.array([r["fail"][k] for r in rows], bool) for k in rows[0]["fail"]}
    solved = np.array([bool(r["solved_at"]) for r in rows])
    print(f"{n} shots; fFTFM solved {solved.sum()}")
    print("decoder   failures  95% interval      on solved  on unsolved   only it : only relaybp     p")
    for k, f in fail.items():
        lo, hi = stats.wilson(int(f.sum()), n)
        x, y = int((f & ~fail["relaybp"]).sum()), int((fail["relaybp"] & ~f).sum())
        print(f"{k:9} {f.sum():8}  {lo:6.2%} to {hi:6.2%}  {(f & solved).sum():9}  {(f & ~solved).sum():11}"
              f"   {x:7} : {y:<12} {two_sided(x, y):.1g}")
    h = np.where(solved, fail["ftfm3"], fail["bplsd"])
    x, y = int((h & ~fail["relaybp"]).sum()), int((fail["relaybp"] & ~h).sum())
    print(f"ftfm3, unsolved shots to bplsd: {h.sum()} failures, {x} : {y} against relaybp, p = {two_sided(x, y):.1g}")
    print("solved within attempts:", {a: sum(bool(r["solved_at"]) and r["solved_at"][0] <= 768 * a for r in rows)
                                      for a in (1, 5, 20, 100)})
    for s in SIZES:
        c = [r["solved_at"][s - 1] if len(r["solved_at"]) >= s else r["cycles"] for r in rows]
        print(f"cycles for {s} solutions: mean {np.mean(c):.0f}, median {np.median(c):.0f}")


def check_rows(a):
    from ftfm import FTFM
    basis, rows = a
    dem, (H, L, p) = model(basis)
    dec, bad = FTFM(H, L, p, attempts=ATTEMPTS, stop=max(SIZES)), []
    for r in rows:
        syn, true = bits(r, dem)
        cost, obs, cyc, _, total, fallback = dec.solutions(syn)
        fail = {f"ftfm{s}": int(int(obs[cost[:s].argmin()] if len(cost) else fallback) != true) for s in SIZES}
        if list(cyc) != r["solved_at"] or total != r["cycles"] or any(r["fail"][k] != v for k, v in fail.items()):
            bad.append((basis, r["shot"]))
    return len(rows), bad


def check(a):
    rows = read("results.jsonl")
    jobs = []
    for b in "xz":
        mine = [r for r in rows if r["basis"] == b][:a.count]
        jobs += [(b, mine[i::3]) for i in range(3) if mine[i::3]]
    with ProcessPoolExecutor(a.jobs) as ex:
        out = list(ex.map(check_rows, jobs))
    bad = [x for _, b in out for x in b]
    print(f"{sum(n for n, _ in out)} shots decoded again, {len(bad)} differ from results.jsonl {bad or ''}")
    return bool(bad)


def tune_job(a):
    from ftfm import FTFM
    name, basis = a
    dem, (H, L, p) = model(basis)
    cfg = SETTINGS[name]
    dec = FTFM(H, L, p, **cfg, stop=1000, attempts=BUDGET // cfg.get("cycles", 768))
    shots = solved = right = solutions = cycles = 0
    for r in read("tuning.jsonl"):
        if r["basis"] == basis:
            syn, true = bits(r, dem)
            cost, obs, _, _, total, _ = dec.solutions(syn)
            shots, solved, solutions, cycles = shots + 1, solved + bool(len(cost)), solutions + len(cost), cycles + total
            right += bool(len(cost)) and int(obs[cost.argmin()]) == true
    return name, np.array([shots, solved, right, solutions, cycles])


def tune(a):
    with ProcessPoolExecutor(a.jobs) as ex:
        out = list(ex.map(tune_job, [(n, b) for n in SETTINGS for b in "xz"]))
    for name in SETTINGS:
        shots, solved, right, solutions, cycles = sum(v for n, v in out if n == name)
        print(f"{name:14} solved {solved}/{shots}, right {right}, solutions per 10,000 cycles {1e4 * solutions / cycles:.2f}")


def timing(a):
    import baselines
    from ftfm import FTFM
    for b in "xz":
        dem, (H, L, p) = model(b)
        rows = [r for r in read("results.jsonl") if r["basis"] == b][:a.count]
        run = {}
        for k, d in (("bplsd", baselines.bplsd), ("relaybp", baselines.relaybp)):
            c = d.compile_decoder_for_dem(dem=dem)
            run[k] = lambda row, c=c: c.decode_shots_bit_packed(
                bit_packed_detection_event_data=np.frombuffer(bytes.fromhex(row["dets"]), np.uint8)[None])
        for s in (3, 10):
            f = FTFM(H, L, p, attempts=ATTEMPTS, stop=s)
            f.solutions(np.zeros(dem.num_detectors, np.uint8))  # compile
            run[f"ftfm{s}"] = lambda row, f=f: f.solutions(bits(row, dem)[0])
        secs = {k: [] for k in run}
        for r in rows:
            for k, go in run.items():
                t = time.process_time()
                go(r)
                secs[k].append(time.process_time() - t)
        print(b, len(rows), "shots, mean CPU seconds:", {k: round(float(np.mean(v)), 3) for k, v in secs.items()}, flush=True)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=("show", "check", "tune", "timing"))
    ap.add_argument("--count", type=int, default=20, help="check, timing: shots per basis")
    ap.add_argument("--jobs", type=int, default=4)
    args = ap.parse_args()
    sys.exit({"show": show, "check": check, "tune": tune, "timing": timing}[args.command](args))
