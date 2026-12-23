"""Shot-budget measurements: baseline LFRs, discordance ratios and shot budgets.

    python freeze/d1.py pilot  --task qldpc-memory.72-12-6 --basis X --chunks 0:5 --max-iter 100 --out OUT
    python freeze/d1.py main   --task qldpc-memory.72-12-6 --basis X --chunks 0:25 --max-iter 30 --out OUT
    python freeze/d1.py merge  --phase pilot --out OUT
    python freeze/d1.py merge  --phase main --out OUT
    python freeze/d1.py derive --out OUT

Each `pilot` and `main` call is one shard, so the work spreads over many
machines (freeze/plan.py lists the shards). Decoders run in this process,
not in the container: nothing here measures time.

- pilot: serial BP+LSD-0 and BP+OSD-0 at one max_iter, on a range of the
  pilot chunks of one basis (the same shots for every max_iter). `merge --phase pilot` pools the bases and pins, for each
  decoder, the smallest max_iter whose pooled LFR is within 1% of the best.
- main: every pinned baseline of the task, at the pinned max_iter, on a range
  of main-run chunks of one basis. `merge --phase main` totals the shards.
  The run plan sizes the chunk ranges so the strongest baseline reaches
  about 8,000 failures pooled over both bases.
- derive: per-basis and pooled LFR with Wilson intervals; for every pair of
  baselines the discordance ratio r = (shots where exactly one fails) / (the
  leader's failures), F = 5,300 r, and the shots a significant-record claim
  needs at the leader's rate. The budget uses the two strongest baselines.

Every chunk archives its detection events, observables and each decoder's
per-shot failure mask as bit-packed .npy files, and the receipt records their
SHA-256, the seed and the sampling call.
"""

import argparse
import json
import math
import multiprocessing as mp
import pathlib

import numpy as np
import stim

import common

CHUNK = 2_000
PILOT_CHUNKS = 10  # 20,000 pilot shots per basis and max_iter value
F_FACTOR = 5_300  # F = 5,300 r baseline failures: 80% power at a 5% reduction, one-sided 0.0025


def task_entry(name, basis):
    return next(t for t in common.task_pair(name) if t["basis"] == basis.upper())


def decoders(track, max_iter, phase):
    import baselines as B
    ds = {"bplsd0": B.bp_post("lsd", max_iter=max_iter), "bposd0": B.bp_post("osd", max_iter=max_iter)}
    if phase == "main" and track == "surface-memory":
        ds.update(pymatching=B.pymatching, beliefmatching=B.beliefmatching, ebpmatching=B.ebp_pymatching)
    if phase == "main" and track == "qldpc-memory":
        ds.update(relaybp=B.relaybp)
    return ds


def _chunk(job):
    tid, track, idx, shots, max_iter, phase, outdir = job
    circuit = stim.Circuit.from_file(str(common.TASKS / f"{tid}.stim"))
    dem = stim.DetectorErrorModel.from_file(str(common.TASKS / f"{tid}.dem"))
    seed = common.seed_for(phase, tid, idx)
    dets, obs = circuit.compile_detector_sampler(seed=seed).sample(shots, separate_observables=True, bit_packed=True)
    rec = {"chunk": idx, "seed": seed, "shots": shots,
           "sampling": f"compile_detector_sampler(seed={seed}).sample({shots}, separate_observables=True, bit_packed=True)",
           "dets_sha256": common.sha_array(dets), "obs_sha256": common.sha_array(obs), "decoders": {}}
    cdir = pathlib.Path(outdir) / phase / tid
    cdir.mkdir(parents=True, exist_ok=True)
    if phase == "main":
        np.save(cdir / f"dets-{idx:05d}.npy", dets)
        np.save(cdir / f"obs-{idx:05d}.npy", obs)
    for name, dec in decoders(track, max_iter, phase).items():
        pred = dec.compile_decoder_for_dem(dem=dem).decode_shots_bit_packed(bit_packed_detection_event_data=dets)
        fail = np.any(pred != obs, axis=1)
        packed = np.packbits(fail, bitorder="little")
        tag = name if phase == "main" else f"{name}-iter{max_iter}"
        np.save(cdir / f"fail-{tag}-{idx:05d}.npy", packed)
        rec["decoders"][name] = {"failures": int(fail.sum()), "mask_sha256": common.sha_array(packed)}
    return rec


def run_shard(args, phase, chunk_ids):
    t = task_entry(args.task, args.basis)
    jobs = [(t["id"], t["track"], i, args.chunk, args.max_iter, phase, args.out) for i in chunk_ids]
    with mp.Pool(args.workers) as pool:
        chunks = pool.map(_chunk, jobs)
    rec = {"phase": phase, "task": args.task, "task_id": t["id"], "basis": t["basis"], "max_iter": args.max_iter,
           "environment": common.environment(), "chunks": chunks}
    out = pathlib.Path(args.out) / "shards"
    out.mkdir(parents=True, exist_ok=True)
    name = f"{phase}-{t['id']}-iter{args.max_iter}-c{chunk_ids[0]:05d}-{chunk_ids[-1]:05d}.json"
    (out / name).write_text(json.dumps(rec, indent=1) + "\n")
    tot = {n: sum(c["decoders"][n]["failures"] for c in chunks) for n in chunks[0]["decoders"]}
    print(json.dumps({"shard": name, "shots": sum(c["shots"] for c in chunks), "failures": tot}), flush=True)


def cmd_shard(args):
    start, count = (int(x) for x in args.chunks.split(":"))
    run_shard(args, args.cmd, list(range(start, start + count)))


def shards(out, phase):
    return [json.loads(p.read_text()) for p in sorted((pathlib.Path(out) / "shards").glob(f"{phase}-*.json"))]


def cmd_merge(args):
    out = pathlib.Path(args.out)
    recs = shards(out, args.phase)
    if args.phase == "pilot":
        lfr = {}
        for r in recs:
            for c in r["chunks"]:
                for n, d in c["decoders"].items():
                    cell = lfr.setdefault(r["task"], {}).setdefault(n, {}).setdefault(str(r["max_iter"]), [0, 0])
                    cell[0] += d["failures"]
                    cell[1] += c["shots"]
        summary = {"label": "draft", "phase": "pilot", "tasks": {}}
        for task, per in lfr.items():
            entry = {"pooled": {}, "pinned_max_iter": {}}
            for n, by_iter in per.items():
                rates = {k: f / s for k, (f, s) in by_iter.items()}
                entry["pooled"][n] = {k: {"failures": f, "shots": s, "lfr": f / s} for k, (f, s) in by_iter.items()}
                best = min(rates.values())
                entry["pinned_max_iter"][n] = min(int(k) for k, v in rates.items() if v <= best * 1.01)
            summary["tasks"][task] = entry
        (out / "pilot-summary.json").write_text(json.dumps(summary, indent=1) + "\n")
        print(json.dumps({t: e["pinned_max_iter"] for t, e in summary["tasks"].items()}, indent=1))
        return
    merged = {}
    for r in recs:
        m = merged.setdefault(r["task"], {"task": r["task"], "max_iter": r["max_iter"], "bases": {}})
        if m["max_iter"] != r["max_iter"]:
            raise SystemExit(f"{r['task']}: shards disagree on max_iter")
        b = m["bases"].setdefault(r["task_id"], {"chunks": []})
        b["chunks"] += r["chunks"]
    for m in merged.values():
        for b in m["bases"].values():
            b["chunks"].sort(key=lambda c: c["chunk"])
            idx = [c["chunk"] for c in b["chunks"]]
            if len(set(idx)) != len(idx):
                raise SystemExit(f"{m['task']}: a chunk appears in two shards")
            b["shots"] = sum(c["shots"] for c in b["chunks"])
            b["failures"] = {n: sum(c["decoders"][n]["failures"] for c in b["chunks"]) for n in b["chunks"][0]["decoders"]}
        (out / f"main-{m['task']}.json").write_text(json.dumps(m, indent=1) + "\n")
        print(m["task"], {tid: (b["shots"], b["failures"]) for tid, b in m["bases"].items()})


def wilson(f, n, z=1.959963984540054):
    if n == 0:
        return (0.0, 1.0)
    p = f / n
    den = 1 + z * z / n
    c = (p + z * z / (2 * n)) / den
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return (max(0.0, c - h), min(1.0, c + h))


def masks(out, tid, name, chunks):
    bits = [np.unpackbits(np.load(pathlib.Path(out) / "main" / tid / f"fail-{name}-{c['chunk']:05d}.npy"),
                          bitorder="little")[: c["shots"]] for c in chunks]
    return np.concatenate(bits).astype(bool)


def cmd_derive(args):
    out = pathlib.Path(args.out)
    summary = {"label": "draft", "tasks": {}}
    for path in sorted(out.glob("main-*.json")):
        rec = json.loads(path.read_text())
        names = sorted(next(iter(rec["bases"].values()))["failures"])
        per, pooled_f, pooled_n, fails = {}, {n: 0 for n in names}, 0, {n: [] for n in names}
        for tid, b in sorted(rec["bases"].items()):
            per[tid] = {n: {"failures": b["failures"][n], "shots": b["shots"], "lfr": b["failures"][n] / b["shots"],
                            "wilson95": wilson(b["failures"][n], b["shots"])} for n in names}
            pooled_n += b["shots"]
            for n in names:
                pooled_f[n] += b["failures"][n]
                fails[n].append(masks(out, tid, n, b["chunks"]))
        fails = {n: np.concatenate(v) for n, v in fails.items()}
        pooled = {n: {"failures": pooled_f[n], "shots": pooled_n, "lfr": pooled_f[n] / pooled_n,
                      "wilson95": wilson(pooled_f[n], pooled_n)} for n in names}
        pairs = {}
        for i, a in enumerate(names):
            for b2 in names[i + 1:]:
                leader = a if pooled_f[a] <= pooled_f[b2] else b2
                disc = int(np.sum(fails[a] != fails[b2]))
                r = disc / max(pooled_f[leader], 1)
                lfr = pooled[leader]["lfr"]
                pairs[f"{a}|{b2}"] = {"leader": leader, "discordant_shots": disc, "r": r, "F": F_FACTOR * r,
                                      "shots_per_claim": F_FACTOR * r / lfr if lfr else None}
        ranked = sorted(names, key=lambda n: pooled_f[n])
        key = "|".join(sorted(ranked[:2]))
        summary["tasks"][rec["task"]] = {"max_iter": rec["max_iter"], "per_basis": per, "pooled": pooled,
                                         "pairs": pairs, "best_baseline": ranked[0], "budget_pair": key,
                                         "budget": pairs.get(key)}
    (out / "summary.json").write_text(json.dumps(summary, indent=1) + "\n")
    print(json.dumps({t: {"best": s["best_baseline"], "lfr": s["pooled"][s["best_baseline"]]["lfr"],
                          "r": (s["budget"] or {}).get("r"), "F": (s["budget"] or {}).get("F"),
                          "shots_per_claim": (s["budget"] or {}).get("shots_per_claim")}
                      for t, s in summary["tasks"].items()}, indent=1))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("pilot", "main"):
        p = sub.add_parser(name)
        p.add_argument("--task", required=True, help="<track>.<code>, e.g. qldpc-memory.72-12-6")
        p.add_argument("--basis", required=True, choices=["X", "Z", "x", "z"])
        p.add_argument("--max-iter", type=int, required=True)
        p.add_argument("--out", required=True)
        p.add_argument("--workers", type=int, default=mp.cpu_count())
        p.add_argument("--chunk", type=int, default=CHUNK, help="shots per chunk")
        p.add_argument("--chunks", required=True, help="START:COUNT, the chunk indices of this shard")
    p = sub.add_parser("merge")
    p.add_argument("--phase", required=True, choices=["pilot", "main"])
    p.add_argument("--out", required=True)
    p = sub.add_parser("derive")
    p.add_argument("--out", required=True)
    args = ap.parse_args(argv)
    {"pilot": cmd_shard, "main": cmd_shard, "merge": cmd_merge, "derive": cmd_derive}[args.cmd](args)


if __name__ == "__main__":
    main()
