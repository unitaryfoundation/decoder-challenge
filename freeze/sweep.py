"""Baseline-strength check: does any retuned baseline or known method clear the 5% bar within the cap?

    python freeze/sweep.py run    --task qldpc-memory.72-12-6 --basis X --variant relay_nconv1 --chunks 0:10 \\
                                  --source MAIN --out OUT
    python freeze/sweep.py merge  --out OUT
    python freeze/sweep.py derive --out OUT --source MAIN [--timing TIMING]

RULES.md ("Baselines"): before the freeze, no retuned baseline (higher OSD or
LSD order, more iterations, another scaling factor) and no known method
(Relay-BP, PanDEMonium) may clear the significance bar within the time cap.
One that does becomes a pinned baseline, or the bar is revised.

- run: decodes the main run's own shots (MAIN holds that run's artifacts:
  main/<task id>/dets-*.npy, obs-*.npy and the pinned baselines' failure
  masks, and shards/main-*.json, the receipts with their SHA-256). Every array
  is checked against its receipt before use, so the variants and the pinned
  baselines are compared on exactly the same shots. One variant of
  baselines/baselines.py per call, on a range of chunks of one basis, in this
  process (nothing here measures time). Writes the variant's per-shot failure
  masks and a receipt.
- merge: totals the receipts per task and variant.
- derive: for each task, the best pinned baseline on the same chunks (fewest
  pooled failures over both bases), and for each variant its pooled failures,
  the paired wins and losses against that baseline, and the relative
  reduction 1 - f_variant / f_best with a 95% interval. The interval is exact
  given the discordant shots: losses ~ Binomial(wins + losses, pi), and the
  Wilson interval of pi maps monotonically onto the ratio. With --timing (the
  timing phase's receipts), the time ratio to serial BP+LSD-0, measured on the
  pinned runner in the worker container: the median over repeats of each
  repeat's own ratio, so each ratio comes from one CPU. A variant clears the
  bar when its time ratio is at most the cap multiplier (10) and its
  reduction is at least 5%; it clears it significantly when the interval's
  lower end is above 5%.
"""

import argparse
import json
import math
import multiprocessing as mp
import os
import pathlib
import statistics

import numpy as np
import stim

import common

BAR = 0.05
CAP_MULTIPLIER = 10
REFERENCE = "bplsd"  # serial BP+LSD-0, the cap's reference, in baselines/baselines.py
Z95 = 1.959963984540054


def source_chunks(source, tid):
    """{chunk index: chunk receipt} of task id `tid` in the main run's receipts under `source`."""
    out = {}
    for p in sorted((pathlib.Path(source) / "shards").glob(f"main-{tid}-*.json")):
        rec = json.loads(p.read_text())
        if rec["task_id"] != tid:
            continue
        for c in rec["chunks"]:
            if c["chunk"] in out:
                raise SystemExit(f"{tid}: chunk {c['chunk']} appears in two main-run receipts")
            out[c["chunk"]] = c
    return out


def load_chunk(source, tid, chunk):
    """The detection events and observables of one main-run chunk, checked against its receipt."""
    d = pathlib.Path(source) / "main" / tid
    dets = np.load(d / f"dets-{chunk['chunk']:05d}.npy")
    obs = np.load(d / f"obs-{chunk['chunk']:05d}.npy")
    if common.sha_array(dets) != chunk["dets_sha256"] or common.sha_array(obs) != chunk["obs_sha256"]:
        # ValueError, not SystemExit: a worker that raises SystemExit dies and leaves pool.map waiting.
        raise ValueError(f"{tid} chunk {chunk['chunk']}: arrays do not match the main-run receipt")
    return dets, obs


def _decode(job):
    tid, variant, chunk, source, outdir = job
    import baselines as B
    dets, obs = load_chunk(source, tid, chunk)
    dem = stim.DetectorErrorModel.from_file(str(common.TASKS / f"{tid}.dem"))
    pred = getattr(B, variant).compile_decoder_for_dem(dem=dem).decode_shots_bit_packed(
        bit_packed_detection_event_data=dets)
    fail = np.any(pred != obs, axis=1)
    packed = np.packbits(fail, bitorder="little")
    d = pathlib.Path(outdir) / "sweep" / tid
    d.mkdir(parents=True, exist_ok=True)
    np.save(d / f"fail-{variant}-{chunk['chunk']:05d}.npy", packed)
    return {"chunk": chunk["chunk"], "shots": chunk["shots"], "failures": int(fail.sum()),
            "mask_sha256": common.sha_array(packed), "dets_sha256": chunk["dets_sha256"]}


def cmd_run(args):
    import baselines as B
    if not hasattr(B, args.variant):
        raise SystemExit(f"baselines/baselines.py has no {args.variant!r}")
    t = next(t for t in common.task_pair(args.task) if t["basis"] == args.basis.upper())
    have = source_chunks(args.source, t["id"])
    start, count = (int(x) for x in args.chunks.split(":"))
    ids = list(range(start, start + count))
    missing = [i for i in ids if i not in have]
    if missing:
        raise SystemExit(f"{t['id']}: the main run has no chunks {missing}")
    for i in ids:  # every array is checked before anything is decoded
        try:
            load_chunk(args.source, t["id"], have[i])
        except (OSError, ValueError) as e:
            raise SystemExit(str(e))
    jobs = [(t["id"], args.variant, have[i], args.source, args.out) for i in ids]
    with mp.Pool(args.workers) as pool:
        chunks = pool.map(_decode, jobs)
    rec = {"phase": "sweep", "task": args.task, "task_id": t["id"], "basis": t["basis"], "variant": args.variant,
           "environment": common.environment(), "chunks": chunks}
    out = pathlib.Path(args.out) / "shards"
    out.mkdir(parents=True, exist_ok=True)
    name = f"sweep-{t['id']}-{args.variant}-c{ids[0]:05d}-{ids[-1]:05d}.json"
    (out / name).write_text(json.dumps(rec, indent=1) + "\n")
    print(json.dumps({"shard": name, "shots": sum(c["shots"] for c in chunks),
                      "failures": sum(c["failures"] for c in chunks)}), flush=True)


def merged(out):
    """{task: {variant: {task id: [chunk receipts, sorted]}}} over every sweep receipt under `out`."""
    m = {}
    for p in sorted((pathlib.Path(out) / "shards").glob("sweep-*.json")):
        r = json.loads(p.read_text())
        cell = m.setdefault(r["task"], {}).setdefault(r["variant"], {}).setdefault(r["task_id"], [])
        cell += r["chunks"]
    for task in m.values():
        for per in task.values():
            for tid, chunks in per.items():
                chunks.sort(key=lambda c: c["chunk"])
                idx = [c["chunk"] for c in chunks]
                if len(set(idx)) != len(idx):
                    raise SystemExit(f"{tid}: a chunk appears in two sweep receipts")
    return m


def cmd_merge(args):
    m = merged(args.out)
    for task, per in m.items():
        print(task, {v: sum(c["failures"] for cs in b.values() for c in cs) for v, b in per.items()})


def masks(directory, name, tid, chunks):
    d = pathlib.Path(directory) / tid
    bits = [np.unpackbits(np.load(d / f"fail-{name}-{c['chunk']:05d}.npy"), bitorder="little")[: c["shots"]]
            for c in chunks]
    return np.concatenate(bits).astype(bool)


def wilson(k, n, z=Z95):
    if n == 0:
        return 0.0, 1.0
    p = k / n
    den = 1 + z * z / n
    c = (p + z * z / (2 * n)) / den
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return max(0.0, c - h), min(1.0, c + h)


def paired_reduction(variant_fail, best_fail):
    """Point estimate and 95% interval of 1 - f_v / f_b from paired per-shot failure masks."""
    both = int(np.sum(variant_fail & best_fail))
    losses = int(np.sum(variant_fail & ~best_fail))  # the variant fails, the baseline does not
    wins = int(np.sum(~variant_fail & best_fail))
    n = wins + losses
    fv, fb = both + losses, both + wins

    def reduction(pi):  # losses = n * pi, wins = n * (1 - pi)
        den = both + n * (1 - pi)
        return 1 - (both + n * pi) / den if den else float("-inf")

    lo_pi, hi_pi = wilson(losses, n)
    if not fb:  # the baseline never fails on these shots: no reduction is defined
        return {"failures": fv, "baseline_failures": fb, "wins": wins, "losses": losses,
                "reduction": None, "reduction_ci95": [None, None]}
    return {"failures": fv, "baseline_failures": fb, "wins": wins, "losses": losses,
            "reduction": 1 - fv / fb, "reduction_ci95": [reduction(hi_pi), reduction(lo_pi)]}


def time_ratios(timing):
    """{task: {decoder: median over repeats of (s/shot of decoder) / (s/shot of serial BP+LSD-0)}}."""
    ratios = {}
    for p in sorted(pathlib.Path(timing).rglob("timing-*.json")):
        if p.name == "timing-summary.json":
            continue
        rec = json.loads(p.read_text())
        per = {d["decoder"]: d.get("seconds_per_shot") for d in rec["decoders"]}
        ref = per.get(REFERENCE)
        if not ref:
            continue
        for name, s in per.items():
            if s:
                ratios.setdefault(rec["task"], {}).setdefault(name, []).append(s / ref)
    return {t: {n: statistics.median(v) for n, v in d.items()} for t, d in ratios.items()}


def cmd_derive(args):
    m = merged(args.out)
    ratios = time_ratios(args.timing) if args.timing else {}
    summary = {"label": "draft", "bar": BAR, "cap_multiplier": CAP_MULTIPLIER, "tasks": {}}
    lines = ["## Baseline-strength check (draft)", "",
             "| Task | Variant | vs | Failures | Reduction | 95% interval | Time ratio | Clears 5% |",
             "| --- | --- | --- | ---: | ---: | ---: | ---: | --- |"]
    for task, per in sorted(m.items()):
        first = per[sorted(per)[0]]
        tids = sorted(first)
        chunks = {t: first[t] for t in tids}
        ids = {t: [c["chunk"] for c in chunks[t]] for t in tids}
        for v, by_tid in per.items():
            if sorted(by_tid) != tids or any([c["chunk"] for c in by_tid[t]] != ids[t] for t in tids):
                raise SystemExit(f"{task}: variant {v} was not run on the same chunks as the others")
        src = {t: source_chunks(args.source, t) for t in tids}
        pinned = sorted(src[tids[0]][chunks[tids[0]][0]["chunk"]]["decoders"])
        for t in tids:
            for c in chunks[t]:
                if c["dets_sha256"] != src[t][c["chunk"]]["dets_sha256"]:
                    raise SystemExit(f"{t} chunk {c['chunk']}: the sweep decoded other shots than the main run")
        base = {n: np.concatenate([masks(pathlib.Path(args.source) / "main", n, t, chunks[t]) for t in tids])
                for n in pinned}
        best = min(pinned, key=lambda n: int(base[n].sum()))
        entry = {"best_pinned": best, "shots": int(len(base[best])),
                 "pinned": {n: int(base[n].sum()) for n in pinned}, "variants": {}}
        for v in sorted(per):
            fail = np.concatenate([masks(pathlib.Path(args.out) / "sweep", v, t, chunks[t]) for t in tids])
            r = paired_reduction(fail, base[best])
            ratio = ratios.get(task, {}).get(v)
            within = None if ratio is None else ratio <= CAP_MULTIPLIER
            r.update(time_ratio=ratio, within_cap=within,
                     clears_bar=bool(within) and r["reduction"] is not None and r["reduction"] >= BAR,
                     clears_bar_significantly=bool(within) and r["reduction_ci95"][0] is not None
                     and r["reduction_ci95"][0] > BAR)
            entry["variants"][v] = r
            ci = r["reduction_ci95"]
            pct = lambda x: "-" if x is None else f"{100 * x:.1f}%"
            lines.append(f"| {task} | {v} | {best} | {r['failures']:,} / {entry['shots']:,} "
                         f"| {pct(r['reduction'])} | {pct(ci[0])} – {pct(ci[1])} "
                         f"| {'-' if ratio is None else f'{ratio:.2f}×'} "
                         f"| {'**yes**' if r['clears_bar'] else 'no'}{' (significant)' if r['clears_bar_significantly'] else ''} |")
        summary["tasks"][task] = entry
    out = pathlib.Path(args.out)
    (out / "sweep-summary.json").write_text(json.dumps(summary, indent=1) + "\n")
    text = "\n".join(lines) + "\n"
    print(text)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as f:
            f.write(text)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("run")
    p.add_argument("--task", required=True)
    p.add_argument("--basis", required=True, choices=["X", "Z", "x", "z"])
    p.add_argument("--variant", required=True, help="an attribute of baselines/baselines.py")
    p.add_argument("--chunks", required=True, help="START:COUNT of the main run's chunk indices")
    p.add_argument("--source", required=True, help="the main run's artifacts (main/ and shards/)")
    p.add_argument("--out", required=True)
    p.add_argument("--workers", type=int, default=mp.cpu_count())
    p = sub.add_parser("merge")
    p.add_argument("--out", required=True)
    p = sub.add_parser("derive")
    p.add_argument("--out", required=True)
    p.add_argument("--source", required=True)
    p.add_argument("--timing", help="the timing phase's receipts, for each variant's time ratio")
    args = ap.parse_args(argv)
    {"run": cmd_run, "merge": cmd_merge, "derive": cmd_derive}[args.cmd](args)


if __name__ == "__main__":
    main()
