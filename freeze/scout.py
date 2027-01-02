"""v0.2 scouting: failure rates and decoding times on candidate codes that are not in the suite.

    python freeze/scout.py plan pilot|scout|confirm|timing
    python freeze/scout.py run  pilot|scout|confirm --code 102-8-6 --p 0.003 --basis X --chunks 0:2 --board CLONE --out OUT
    python freeze/scout.py time --code 102-8-6 --p 0.003 --repeat 0 --board CLONE --out OUT
    python freeze/scout.py merge --out OUT

Every value is a draft for deciding what v0.2 ranks (issues #186 and #135): nothing here is official, and
suite.json and params.json's own phases are untouched. freeze/scout.json fixes the codes, rates, shots and
decoders, so the jobs are fixed by the commit that runs them. `--config FILE`, before the command, reads
another file of the same form instead, for a candidate that needs its own rates and shots: scout_color.json
is the color code of issue #181, scout_ranked.json tunes Relay-BP on the four new ranked codes (issue #215), scout_v01.json times the
proposed 1x records of the v0.1 qLDPC tasks (issue #240), scout_v03.json times the candidate tasks of v0.3, and
scout_v03_90-4-9.json times one more of them, apart from the rest. scout_v03_longer.json times two slower settings on four of them.
scout_v03_112-6-8.json times the reference on a candidate for the held-out pool (issue #403).

A code of the file is one of the pinned qldpc-challenge commit, unless it has a `source` for each basis, which
suite/build.py then generates. `name` replaces the qldpc-memory in its task id. `code` is its [[n,k,d]] where the
file's key is something else, so that a file can have one code under two noise models. `bases` is "X" or "Z" for a
task with one basis. `track`, `noise`, `dem_options` and `emlint` are suite/build.py's own keys, for both bases.

- pilot: one decoder at every rate of every code, to pick the rates to scout.
- scout: every decoder on the same shots, at the rates picked from the pilot.
- confirm: the same, on fresh shots, for the decoders a scout stage picked: its own counts favour what it picks.
- timing: decoders in the worker container, both bases at once, as freeze/timing.py times the suite's tasks. Each
  repeat has its own shots, so the repeats also average over the shots. A decoder runs for about target_seconds,
  and at least 100 shots per basis after a probe of 50, or on the exact number of shots per basis that
  `shots_per_basis` gives it for that code, without a probe.

A file need not have every stage. A decoder is a name of baselines/baselines.py or of tune.grid in params.json, or
Relay-BP settings under the name sweep.tune_name gives them. A stage's `decoders`, if it has any, names the ones
each code gets beside the reference.

Each job builds its one model with suite/build.py, emlint included, and decodes in this process, one decoder
after another on one core. The time ratios to serial BP+LSD-0 are therefore from the same job and CPU, but
not from the worker container, so they are close to the ratio a cap would see and not equal to it. The
decoders are compiled once and that time is recorded apart. A receipt is written after every chunk, so a job
that hits its timeout keeps the chunks it finished.
"""

import argparse
import json
import os
import pathlib
import sys
import time

os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")  # as in the worker image; read when numpy is imported

import common  # noqa: E402

CONFIG = json.loads((pathlib.Path(__file__).parent / "scout.json").read_text())
FIRST_CHUNK = {"pilot": 0, "scout": 1_000, "confirm": 2_000}  # the stages never share a shot, also at one rate
STAGES = (*FIRST_CHUNK, "timing")
CAPS = (1, 10)  # the speed tiers of issue #159, in multiples of serial BP+LSD-0's time
SHARD_SECONDS = 9_000  # the nominal cap of an official shard, both bases together


def rates(stage, code):
    return CONFIG["codes"][code]["rates"] if stage == "pilot" else CONFIG[stage]["rates"].get(code, [])


def bases(code):
    return CONFIG["codes"][code].get("bases", "XZ")


def names(stage, code):
    """The decoders `code` gets at a stage that compares them, the reference first."""
    chosen = CONFIG[stage].get("decoders", {}).get(code, CONFIG["decoders"])
    unknown = set(chosen) - set(CONFIG["decoders"])
    if unknown:
        raise SystemExit(f"{stage}, {code}: not under decoders: {sorted(unknown)}")
    return [CONFIG["reference"], *(n for n in chosen if n != CONFIG["reference"])]


def plan(stage):
    s = CONFIG.get(stage, {"rates": {}})
    if stage == "timing":
        return [{"code": c, "p": p, "repeat": r}
                for c, ps in s["rates"].items() for p in ps for r in range(s["repeats"])]
    if stage not in CONFIG:
        return []
    per = s.get("chunks_per_job", s["chunks"])
    return [{"code": c, "p": p, "basis": b, "chunks": f"{i}:{min(per, s['chunks'] - i)}"}
            for c in CONFIG["codes"] for p in rates(stage, c) for b in bases(c) for i in range(0, s["chunks"], per)]


def task(code, basis, p):
    """The suite entry the candidate would have, for suite/build.py."""
    c = CONFIG["codes"][code]
    track = c.get("track", "qldpc-memory")
    code = c.get("code", code)
    return {"id": f"{c.get('name', track)}.{code}-{basis.lower()}-p{p}", "track": track,
            "code": code, "basis": basis, "p": p, "redundancy": c["redundancy"][basis],
            **({"source": c["source"][basis]} if "source" in c else {}),
            **{k: c[k] for k in ("noise", "dem_options", "emlint") if k in c}}


def resolve(name):
    """(the decoder's name in baselines.py or its Relay-BP one, its Relay-BP settings or None)."""
    import baselines
    import sweep
    target = CONFIG["decoders"][name]
    if isinstance(target, str):
        return target, sweep.variant_settings(target)
    if sweep.tune_name(target) != name:
        raise SystemExit(f"{name}: these settings are named {sweep.tune_name(target)}")
    kw = {k: v for k, v in target.items() if k != "interval"}
    return name, dict(baselines.RELAY, **kw, gamma_dist_interval=baselines.RELAY_INTERVALS[target["interval"]])


def decoder(name):
    import sweep
    return sweep.make_decoder(*resolve(name))


def run_timing(code, p, repeat, board, out):
    import build
    import timing
    if p not in rates("timing", code):
        raise SystemExit(f"{code} at p = {p} is not in the timing plan")
    tasks = [task(code, b, p) for b in bases(code)]
    build.build(board, tasks=tasks)
    s = CONFIG["timing"]
    name, timed = tasks[0]["id"].rsplit("-", 2)[0], names("timing", code)
    if len(rates("timing", code)) > 1:  # the receipts and the summary are named by this, so two rates need two names
        name += f"-p{p}"
    fixed = s.get("shots_per_basis", {}).get(code, {})
    if set(fixed) - set(timed):
        raise SystemExit(f"timing, {code}: shots_per_basis names a decoder it does not time: {sorted(set(fixed) - set(timed))}")
    timing.measure(name, tasks, dict(resolve(n) for n in timed), out, target_s=s["target_seconds"], tag=f"r{repeat}",
                   chunk=repeat, fixed_shots={resolve(n)[0]: k for n, k in fixed.items()})


def run_job(stage, code, basis, p, first, count, board, out):
    import build
    import numpy as np
    import stim
    if p not in rates(stage, code):
        raise SystemExit(f"{code} at p = {p} is not in the {stage} plan")
    t, s = task(code, basis, p), CONFIG[stage]
    if board is None and "source" not in t:
        raise SystemExit(f"{code} is read from qldpc-challenge: name a clone of it with --board")
    manifest = build.build(board, tasks=[t])
    circuit = stim.Circuit.from_file(str(common.TASKS / f"{t['id']}.stim"))
    dem = stim.DetectorErrorModel.from_file(str(common.TASKS / f"{t['id']}.dem"))
    # The shots each decoder gets of a chunk: in the pilot, the reference decodes only the first few, for its time.
    shots = ({CONFIG["reference"]: s["reference_shots"], s["decoder"]: s["chunk"]} if stage == "pilot"
             else {n: s["chunk"] for n in names(stage, code)})
    compiled, compile_seconds = {}, {}
    for n in shots:
        t0 = time.perf_counter()
        compiled[n] = decoder(n).compile_decoder_for_dem(dem=dem)
        compile_seconds[n] = time.perf_counter() - t0
    out = pathlib.Path(out)
    masks = out / stage / t["id"]
    for d in (masks, out / "shards"):
        d.mkdir(parents=True, exist_ok=True)
    rec = {"label": "draft", "stage": stage, "code": code, "p": p, "basis": basis, "task_id": t["id"],
           "environment": common.environment(), "model": manifest["tasks"][t["id"]], "compile_seconds": compile_seconds,
           "chunks": []}
    receipt = out / "shards" / f"{stage}-{t['id']}-c{first:05d}.json"
    for i in range(first, first + count):
        idx = FIRST_CHUNK[stage] + i
        seed = common.seed_for(CONFIG["seed_range"], t["id"], idx)
        dets, obs = circuit.compile_detector_sampler(seed=seed).sample(s["chunk"], separate_observables=True,
                                                                       bit_packed=True)
        c = {"chunk": idx, "seed": seed, "shots": s["chunk"], "dets_sha256": common.sha_array(dets),
             "obs_sha256": common.sha_array(obs), "decoders": {}}
        for n, k in shots.items():
            secs, fail = np.zeros(k), np.zeros(k, dtype=bool)
            for j in range(k):  # one shot at a time, for the slowest shots
                t0 = time.perf_counter()
                pred = compiled[n].decode_shots_bit_packed(bit_packed_detection_event_data=dets[j:j + 1])
                secs[j] = time.perf_counter() - t0
                fail[j] = np.any(pred != obs[j:j + 1])
            packed = np.packbits(fail, bitorder="little")
            np.save(masks / f"fail-{n}-{idx:05d}.npy", packed)
            np.save(masks / f"seconds-{n}-{idx:05d}.npy", secs)
            c["decoders"][n] = {"shots": k, "failures": int(fail.sum()), "seconds": float(secs.sum()),
                                "mask_sha256": common.sha_array(packed)}
        rec["chunks"].append(c)
        tmp = receipt.with_suffix(".tmp")
        tmp.write_text(json.dumps(rec, indent=1) + "\n")
        os.replace(tmp, receipt)  # a kill mid-write never leaves a truncated receipt
        print(json.dumps({"task": t["id"], "chunk": idx, **c["decoders"]}), flush=True)


def merge(out):
    """Pool the receipts per stage, code and rate, into out/<stage>-summary.json."""
    import numpy as np
    sys.path.insert(0, str(common.ROOT / "evaluator"))
    import stats
    out, cells = pathlib.Path(out), {}
    for f in sorted((out / "shards").glob("*.json")):
        r = json.loads(f.read_text())
        cells.setdefault((r["stage"], r["code"], r["p"]), []).append(r)
    summaries = {}
    for (stage, code, p), recs in cells.items():
        seen = [(r["basis"], c["chunk"]) for r in recs for c in r["chunks"]]
        if len(set(seen)) != len(seen):
            raise SystemExit(f"{code} at {p}: a chunk appears twice")
        load = lambda what, n: {(r["basis"], c["chunk"]): np.load(  # noqa: E731
            out / stage / r["task_id"] / f"{what}-{n}-{c['chunk']:05d}.npy") for r in recs for c in r["chunks"]}
        ran = list(recs[0]["chunks"][0]["decoders"])
        row, fails = {"code": code, "p": p, "decoders": {}}, {}
        planned = len(bases(code)) * CONFIG[stage]["chunks"]
        row["chunks"], row["chunks_planned"] = len(seen), planned
        by_chunk = [a.mean() for a in load("seconds", CONFIG["reference"]).values()]
        ref = np.concatenate(list(load("seconds", CONFIG["reference"]).values())).mean()
        for n in ran:
            secs = np.concatenate(list(load("seconds", n).values()))
            shots = {b: sum(c["decoders"][n]["shots"] for r in recs if r["basis"] == b for c in r["chunks"]) for b in "XZ"}
            bad = {b: sum(c["decoders"][n]["failures"] for r in recs if r["basis"] == b for c in r["chunks"]) for b in "XZ"}
            f, k = sum(bad.values()), sum(shots.values())
            row["decoders"][n] = {
                "failures": f, "shots": k, "lfr": f / k, "lfr_95": list(stats.wilson(f, k)),
                "by_basis": {b: {"failures": bad[b], "shots": shots[b]} for b in "XZ"},
                "seconds_per_shot": float(secs.mean()), "seconds_99th": float(np.quantile(secs, 0.99)),
                "seconds_max": float(secs.max()), "time_ratio": float(secs.mean() / ref)}
            masks = load("fail", n)
            fails[n] = np.concatenate([np.unpackbits(m, bitorder="little") for m in masks.values()])
        # The median chunk's time, so that one job on a slow runner does not set a shot budget.
        row["reference_seconds_per_shot"] = float(np.median(by_chunk))
        row["shots_per_basis_in_shard"] = {f"{c}x": int(SHARD_SECONDS / (2 * np.median(by_chunk) * c)) for c in CAPS}
        if stage != "pilot":  # the same shots, so the decoders can be compared shot by shot
            best = min(ran, key=lambda n: row["decoders"][n]["failures"])
            lead = row["decoders"][best]["failures"]
            row["leader"] = best
            row["discordance"] = {n: int((fails[n] != fails[best]).sum()) / lead if lead else None
                                  for n in ran if n != best}
        summaries.setdefault(stage, []).append(row)
    for stage, rows in summaries.items():
        (out / f"{stage}-summary.json").write_text(json.dumps({"label": "draft", "stage": stage, "rows": rows}, indent=1) + "\n")
        print(f"{stage}\n{'code':<10}{'p':>7}{'decoder':>20}{'failures':>14}{'LFR':>9}{'s/shot':>9}{'ratio':>7}  chunks")
        for r in rows:
            for n, d in r["decoders"].items():
                print(f"{r['code']:<10}{r['p']:>7}{n:>20}{d['failures']:>7}/{d['shots']:<6}{d['lfr']:>9.2%}"
                      f"{d['seconds_per_shot']:>9.3f}{d['time_ratio']:>7.2f}  {r['chunks']}/{r['chunks_planned']}")


def main(argv=None):
    pre = argparse.ArgumentParser(add_help=False)  # read first: the codes to choose from come from the file
    pre.add_argument("--config", type=pathlib.Path, help="read this file instead of freeze/scout.json")
    known, _ = pre.parse_known_args(argv)
    if known.config:
        CONFIG.clear()
        CONFIG.update(json.loads(known.config.read_text()))
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0], parents=[pre])
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("plan")
    a.add_argument("stage", choices=STAGES)
    a = sub.add_parser("time")
    a.add_argument("--code", required=True, choices=sorted(CONFIG["codes"]))
    a.add_argument("--p", required=True, type=float)
    a.add_argument("--repeat", required=True, type=int)
    a.add_argument("--board")
    a.add_argument("--out", required=True)
    a = sub.add_parser("run")
    a.add_argument("stage", choices=tuple(FIRST_CHUNK))
    a.add_argument("--code", required=True, choices=sorted(CONFIG["codes"]))
    a.add_argument("--p", required=True, type=float)
    a.add_argument("--basis", required=True, choices=("X", "Z"))
    a.add_argument("--chunks", required=True, help="first:count")
    a.add_argument("--board", help="a clone of unitaryfoundation/qldpc-challenge, for a code that has no source")
    a.add_argument("--out", required=True)
    a = sub.add_parser("merge")
    a.add_argument("--out", required=True)
    args = ap.parse_args(argv)
    if args.cmd == "plan":
        jobs = plan(args.stage)
        if not jobs:
            raise SystemExit(f"{args.config or 'freeze/scout.json'} plans no {args.stage} job")
        print(json.dumps({"include": jobs}))
    elif args.cmd == "time":
        run_timing(args.code, args.p, args.repeat, args.board, args.out)
    elif args.cmd == "run":
        first, count = (int(x) for x in args.chunks.split(":"))
        run_job(args.stage, args.code, args.basis, args.p, first, count, args.board, args.out)
    else:
        merge(args.out)


if __name__ == "__main__":
    main()
