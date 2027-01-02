"""Baseline-strength check: does any retuned baseline or known method clear the effect-size bar within the cap?

    python freeze/sweep.py run    --stage screen  --task T --basis X --variant V --chunks 0:10 --source MAIN --out OUT
    python freeze/sweep.py run    --stage confirm --task T --basis X --variant V --chunks 10:32 --source MAIN --out OUT
    python freeze/sweep.py tune   --task T --basis X --chunks 0:8 --names relay_n1_g010_bb,... --out OUT
    python freeze/sweep.py merge  --out OUT
    python freeze/sweep.py derive --stage screen  --out OUT --source MAIN [--timing TIMING]
    python freeze/sweep.py derive --stage confirm --out OUT --source MAIN --screen SCREEN.json [--timing TIMING]
    python freeze/sweep.py derive --stage tune    --out OUT

RULES.md ("Baselines"): before the freeze, no retuned baseline (higher OSD or
LSD order, more iterations, another scaling factor) and no known method
(Relay-BP, PanDEMonium and, on the surface task, correlated matching and
matching with extrinsic BP weights) may clear the significance bar within the time cap.
One that does becomes a pinned baseline, or the bar is revised. The check has
three stages, so that what picks a variant never also measures it:

- screen: every variant decodes the main run's own shots, the first
  ``sweep.chunks`` chunks of each basis. MAIN holds that run's artifacts:
  main/<task id>/dets-*.npy, obs-*.npy and the pinned baselines' failure masks,
  and main-<task>.json, the merged receipt whose SHA-256 freeze/params.json
  pins (``sweep.source_receipts``), so a rewritten array and receipt are
  refused together. Every array and every failure mask is checked against its
  receipt before use. The variants and the pinned baselines are compared on
  exactly the same shots, and ``max_iter`` must equal the main run's.
- confirm: the variants the screen could not rule out, and the tuned Relay-BP,
  decode held-out main-run chunks the screen never saw (``confirm.chunks``),
  against the best pinned baseline the screen chose. Only this stage decides.
- tune: Relay-BP's grid decodes fresh shots of a seed range of its own
  (common.SEED_RANGES[tune.seed_range], "tune" by default), with serial
  BP+LSD-0 as the reference in every job. The grid is baselines.RELAY_GRID, or
  the settings params.json lists under tune.grid (see tune_settings). Each task
  picks the setting with the fewest failures among those no slower than
  TUNE_RATIO_LIMIT times the reference in this process, and only among settings
  with every planned chunk of both bases, on shots every group sampled alike. A
  planned chunk that no job ran, or that groups sampled differently, leaves the
  task without a pick until its job is rerun. The pick then goes through the
  container timing and the confirm stage like any variant, under its name in
  the grid (see variant_settings).

derive reports, per variant, its pooled failures, the paired wins and losses
against the best pinned baseline, and the relative reduction 1 - f_variant /
f_best with an approximate 95% interval: conditional on the shots both fail
and on the discordant shots, losses ~ Binomial(wins + losses, pi), and the
Wilson interval of pi maps monotonically onto the ratio. Coverage is close to
95% near zero reduction and drops below it for large reductions; with no
losses the upper end equals the point estimate. With --timing (the timing
phase's receipts), the time ratio to serial BP+LSD-0 in the worker container:
the median over repeats of each repeat's own ratio, so each ratio comes from
one CPU. Each variant on each task gets one verdict:

  over cap     its time ratio is above the cap multiplier (10);
  ruled out    within the cap, and the interval's upper end is below the bar
               of a significant record (5% before suite version 0.3, 3% from it on);
  clears       within the cap, and the point estimate is at the bar or above;
  can't tell   within the cap, and neither of the above.

A variant with no timing receipt gets its statistical verdict followed by
"(untimed)". At the screen, "clears" and "can't tell" go on to the confirm
stage, timed or not. The confirm stage judges a variant as an entry would be
judged against the reigning record (RULES.md, "Significant records"), so a
method that could take a record is a baseline first. The first half of the
planned held-out chunks of each basis stands for seed A and the second half for
seed B (see record_rule). From suite version 0.2 a record must also hold up in
each basis, and so must a variant here. A variant that meets every condition is pinned
("pin") when a timing receipt puts it within the cap ("pin if timed" when only
the timing is missing), and its held-out count is the one published.
A variant run on fewer chunks than planned (a lost job) is reported on the
chunks it has, with the missing ones listed; one with none is reported as "no
results". At the confirm stage a variant with missing chunks is "incomplete",
never "pin". A variant the timing run already puts over the cap on a track
(params.json ``sweep.over_cap_by_timing``) is not decoded at the screen, and is
reported as "over cap". When params.json has ``sweep.run_only``, the screen decodes
only the variants it lists (the others ran before, in the run whose summary
issue #21 reports), and still names every task's best pinned baseline.
"""

import argparse
import hashlib
import json
import math
import multiprocessing as mp
import numbers
import os
import pathlib
import statistics
import sys
import time

import numpy as np
import stim

import common

sys.path.insert(0, str(common.ROOT / "evaluator"))
import categories  # noqa: E402
import record_rule as rules  # noqa: E402
import stats  # noqa: E402

BAR = rules.of(common.suite()["version"]).bar  # the effect-size bar of a significant record: 5% before 0.3
V01_FAMILY = 4  # the ranked tasks of v0.1
CAP_MULTIPLIER = 10
TUNE_RATIO_LIMIT = 8  # in-process screening only, with margin; the container timing decides the cap
REFERENCE = "bplsd"  # serial BP+LSD-0, the cap's reference, in baselines/baselines.py
Z95 = 1.959963984540054
PARAMS = json.loads((pathlib.Path(__file__).parent / "params.json").read_text())


# ---------------------------------------------------------------- the main run's shots


def source_receipt(source, task, expected=None):
    """The main run's merged receipt of `task` (main-<task>.json under `source`), checked against the
    SHA-256 pinned in params.json (or `expected`)."""
    p = pathlib.Path(source) / f"main-{task}.json"
    raw = p.read_bytes()
    want = expected or PARAMS["sweep"]["source_receipts"].get(task)
    if not want:
        raise SystemExit(f"params.json pins no main-run receipt for {task} (sweep.source_receipts)")
    if hashlib.sha256(raw).hexdigest() != want:
        raise SystemExit(f"{p.name} does not match the SHA-256 pinned in params.json: not the main run's receipt")
    return json.loads(raw)


def source_chunks(source, task, tid, expected=None):
    """{chunk index: chunk receipt} of task id `tid` in the main run's pinned receipt."""
    rec = source_receipt(source, task, expected)
    return {c["chunk"]: c for c in rec["bases"][tid]["chunks"]}


def load_chunk(source, tid, chunk):
    """The detection events and observables of one main-run chunk, checked against its receipt."""
    d = pathlib.Path(source) / "main" / tid
    dets = np.load(d / f"dets-{chunk['chunk']:05d}.npy")
    obs = np.load(d / f"obs-{chunk['chunk']:05d}.npy")
    if common.sha_array(dets) != chunk["dets_sha256"] or common.sha_array(obs) != chunk["obs_sha256"]:
        # ValueError, not SystemExit: a worker that raises SystemExit dies and leaves pool.map waiting.
        raise ValueError(f"{tid} chunk {chunk['chunk']}: arrays do not match the main-run receipt")
    return dets, obs


def load_mask(directory, name, tid, chunk, want):
    """One chunk's per-shot failure mask, checked against the SHA-256 its receipt records."""
    packed = np.load(pathlib.Path(directory) / tid / f"fail-{name}-{chunk['chunk']:05d}.npy")
    if common.sha_array(packed) != want:
        raise SystemExit(f"{tid} chunk {chunk['chunk']}: the {name} failure mask does not match its receipt")
    return np.unpackbits(packed, bitorder="little")[: chunk["shots"]].astype(bool)


# ---------------------------------------------------------------- names and decoders


def variant_settings(name):
    """What the screen, the confirm stage and freeze/timing.py run under `name`: None for a decoder of
    baselines/baselines.py, or the Relay-BP settings of a name only params.json's tune.grid has."""
    import baselines as B
    if isinstance(getattr(B, name, None), B.sinter.Decoder):
        return None
    grid = tune_settings()
    if name not in grid:
        raise SystemExit(f"{name!r} is neither a decoder of baselines/baselines.py nor a setting of tune.grid in "
                         "freeze/params.json: add it to one of them")
    return grid[name]


def make_decoder(name, settings):
    """The decoder of `name`: Relay-BP with `settings`, or, when they are None, the one in baselines."""
    import baselines as B
    return getattr(B, name) if settings is None else B.relay(**settings)


# ---------------------------------------------------------------- screen and confirm: decoding


def _decode(job):
    tid, variant, settings, chunk, source, outdir, stage = job
    dets, obs = load_chunk(source, tid, chunk)
    dem = stim.DetectorErrorModel.from_file(str(common.TASKS / f"{tid}.dem"))
    t0 = time.perf_counter()
    pred = make_decoder(variant, settings).compile_decoder_for_dem(dem=dem).decode_shots_bit_packed(
        bit_packed_detection_event_data=dets)
    seconds = time.perf_counter() - t0
    fail = np.any(pred != obs, axis=1)
    packed = np.packbits(fail, bitorder="little")
    d = pathlib.Path(outdir) / stage / tid
    d.mkdir(parents=True, exist_ok=True)
    np.save(d / f"fail-{variant}-{chunk['chunk']:05d}.npy", packed)
    return {"chunk": chunk["chunk"], "shots": chunk["shots"], "failures": int(fail.sum()),
            "mask_sha256": common.sha_array(packed), "dets_sha256": chunk["dets_sha256"], "seconds": seconds}


def check_max_iter(source, task, expected=None):
    """Every variant inherits baselines.BP's max_iter unless it sets its own; the pinned baselines'
    masks in the main run were made at the main run's max_iter. The two must agree."""
    import baselines as B
    main_iter = source_receipt(source, task, expected)["max_iter"]
    if B.BP["max_iter"] != main_iter:
        raise SystemExit(f"{task}: baselines.BP max_iter {B.BP['max_iter']} differs from the main run's {main_iter}")
    return main_iter


def cmd_run(args):
    settings = variant_settings(args.variant)
    t = next(t for t in common.task_pair(args.task) if t["basis"] == args.basis.upper())
    max_iter = check_max_iter(args.source, args.task)
    have = source_chunks(args.source, args.task, t["id"])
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
    jobs = [(t["id"], args.variant, settings, have[i], args.source, args.out, args.stage) for i in ids]
    with mp.Pool(args.workers) as pool:
        chunks = pool.map(_decode, jobs)
    rec = {"phase": args.stage, "task": args.task, "task_id": t["id"], "basis": t["basis"], "variant": args.variant,
           "main_max_iter": max_iter, "environment": common.environment(), "chunks": chunks}
    if settings is not None:
        rec["settings"] = settings
    out = pathlib.Path(args.out) / "shards"
    out.mkdir(parents=True, exist_ok=True)
    name = f"{args.stage}-{t['id']}-{args.variant}-c{ids[0]:05d}-{ids[-1]:05d}.json"
    (out / name).write_text(json.dumps(rec, indent=1) + "\n")
    print(json.dumps({"shard": name, "shots": sum(c["shots"] for c in chunks),
                      "failures": sum(c["failures"] for c in chunks)}), flush=True)


# ---------------------------------------------------------------- tune: Relay-BP on fresh shots

TUNE_KEYS = ("stop_nconv", "gamma0", "interval", "num_sets", "set_max_iter")


def tune_name(s):
    """relay_n<stop_nconv>_g<gamma0 x 100>_<interval>, as in baselines.RELAY_GRID, then _l<num_sets> and
    _i<set_max_iter> where they differ from baselines.RELAY's (300 legs of 60 iterations). ValueError for
    settings no name says exactly, such as a gamma0 of more than two decimals."""
    import baselines as B
    for k in ("stop_nconv", "num_sets", "set_max_iter"):
        if k in s and (type(s[k]) is not int or s[k] < 1):
            raise ValueError(f"{k} must be a positive integer, not {s[k]!r}")
    g = s["gamma0"]
    if isinstance(g, bool) or not isinstance(g, numbers.Real) or not 0 <= g < 10 or round(g * 100) / 100 != g:
        raise ValueError(f"gamma0 must be a number of at most two decimals, not {g!r}: the name holds no more")
    if not isinstance(s["interval"], str) or s["interval"] not in B.RELAY_INTERVALS:
        raise ValueError(f"interval must be one of {sorted(B.RELAY_INTERVALS)}, not {s['interval']!r}")
    name = f"relay_n{s['stop_nconv']}_g{round(g * 100):03d}_{s['interval']}"
    if s.get("num_sets", B.RELAY["num_sets"]) != B.RELAY["num_sets"]:
        name += f"_l{s['num_sets']}"
    if s.get("set_max_iter", B.RELAY["set_max_iter"]) != B.RELAY["set_max_iter"]:
        name += f"_i{s['set_max_iter']}"
    return name


def tune_settings():
    """{name: Relay-BP keyword arguments} of the tuning grid. params.json tune.grid, when present, lists
    each setting as overrides of baselines.RELAY (stop_nconv, gamma0, interval "bb" or "sf", num_sets,
    set_max_iter) under the name tune_name gives it, so a name always says what it runs; otherwise the
    grid is baselines.RELAY_GRID, whose settings are also attributes of baselines."""
    import baselines as B
    grid = PARAMS["tune"].get("grid")
    if grid is None:
        return dict(B.RELAY_GRID)
    out = {}
    for name, s in grid.items():
        if set(s) - set(TUNE_KEYS) or not {"stop_nconv", "gamma0", "interval"} <= set(s):
            raise SystemExit(f"tune.grid {name}: give stop_nconv, gamma0 and interval, and only {TUNE_KEYS}")
        try:
            want = tune_name(s)
        except ValueError as e:
            raise SystemExit(f"tune.grid {name}: {e}")
        if want != name:
            raise SystemExit(f"tune.grid {name}: these settings are named {want}")
        kw = {k: v for k, v in s.items() if k != "interval"}
        out[name] = dict(B.RELAY, **kw, gamma_dist_interval=B.RELAY_INTERVALS[s["interval"]])
    return out


def tune_names(task):
    """The settings `task` tunes: the grid without those tune.leave_out lists for it, each task's with a
    reason (see plan.tune_names, which the job matrix uses)."""
    out = PARAMS["tune"].get("leave_out", {}).get(task, {}).get("settings", [])
    return sorted(set(tune_settings()) - set(out))


def tune_seed_range():
    return PARAMS["tune"].get("seed_range", "tune")


def _tune_one(job):
    """One grid setting (or the reference) on one chunk of the tune seed range; the chunk is sampled
    from its own seed, so every setting of every job decodes the same shots. The job carries the seed and
    the settings, so a worker process reads nothing from PARAMS."""
    tid, idx, seed, shots, name, settings, group, outdir = job
    circuit = stim.Circuit.from_file(str(common.TASKS / f"{tid}.stim"))
    dem = stim.DetectorErrorModel.from_file(str(common.TASKS / f"{tid}.dem"))
    dets, obs = circuit.compile_detector_sampler(seed=seed).sample(shots, separate_observables=True, bit_packed=True)
    t0 = time.perf_counter()
    pred = make_decoder(name, settings).compile_decoder_for_dem(dem=dem).decode_shots_bit_packed(
        bit_packed_detection_event_data=dets)
    seconds = time.perf_counter() - t0
    fail = np.any(pred != obs, axis=1)
    packed = np.packbits(fail, bitorder="little")
    # Each group's job writes under its own directory: every job decodes the reference, and jobs on
    # different CPUs may not sample the same shots.
    d = pathlib.Path(outdir) / "tune" / tid / group
    d.mkdir(parents=True, exist_ok=True)
    np.save(d / f"fail-{name}-{idx:05d}.npy", packed)
    return idx, seed, shots, common.sha_array(dets), name, {
        "failures": int(fail.sum()), "mask_sha256": common.sha_array(packed), "seconds": seconds}


def cmd_tune(args):
    t = next(t for t in common.task_pair(args.task) if t["basis"] == args.basis.upper())
    group = [n for n in args.names.split(",") if n]
    settings = tune_settings()
    unknown = [n for n in group if n not in settings]
    if unknown:
        raise SystemExit(f"not in the tuning grid: {unknown}")
    # The reference decodes in every job, so each setting's time ratio comes from the CPU it ran on.
    names = [REFERENCE] + group
    start, count = (int(x) for x in args.chunks.split(":"))
    seed_range = tune_seed_range()
    jobs = [(t["id"], i, common.seed_for(seed_range, t["id"], i), args.chunk, n, settings.get(n), args.group, args.out)
            for i in range(start, start + count) for n in names]
    with mp.Pool(args.workers) as pool:
        done = pool.map(_tune_one, jobs)
    chunks = {}
    for idx, seed, shots, dets_sha, name, d in done:
        c = chunks.setdefault(idx, {"chunk": idx, "seed": seed, "shots": shots, "dets_sha256": dets_sha, "decoders": {}})
        c["decoders"][name] = d
    rec = {"phase": "tune", "task": args.task, "task_id": t["id"], "basis": t["basis"], "group": args.group,
           "seed_range": seed_range,
           "settings": {n: settings[n] for n in group}, "environment": common.environment(),
           "chunks": [chunks[i] for i in sorted(chunks)]}
    out = pathlib.Path(args.out) / "shards"
    out.mkdir(parents=True, exist_ok=True)
    name = f"tune-{t['id']}-{args.group}-c{start:05d}-{start + count - 1:05d}.json"
    (out / name).write_text(json.dumps(rec, indent=1) + "\n")
    print(json.dumps({"shard": name, "shots": sum(c["shots"] for c in rec["chunks"])}), flush=True)


# ---------------------------------------------------------------- merge and statistics


def merged(out, stage):
    """{task: {variant: {task id: [chunk receipts, sorted]}}} over every receipt of `stage` under `out`."""
    m = {}
    for p in sorted((pathlib.Path(out) / "shards").glob(f"{stage}-*.json")):
        r = json.loads(p.read_text())
        cell = m.setdefault(r["task"], {}).setdefault(r["variant"], {}).setdefault(r["task_id"], [])
        cell += r["chunks"]
    for task in m.values():
        for per in task.values():
            for tid, chunks in per.items():
                chunks.sort(key=lambda c: c["chunk"])
                idx = [c["chunk"] for c in chunks]
                if len(set(idx)) != len(idx):
                    raise SystemExit(f"{tid}: a chunk appears in two {stage} receipts")
    return m


def cmd_merge(args):
    for stage in ("screen", "confirm"):
        for task, per in merged(args.out, stage).items():
            print(stage, task, {v: sum(c["failures"] for cs in b.values() for c in cs) for v, b in per.items()})


def wilson(k, n, z=Z95):
    if n == 0:
        return 0.0, 1.0
    p = k / n
    den = 1 + z * z / n
    c = (p + z * z / (2 * n)) / den
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return max(0.0, c - h), min(1.0, c + h)


def paired_reduction(variant_fail, best_fail):
    """Point estimate and approximate 95% interval of 1 - f_v / f_b from paired per-shot failure masks."""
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


def level_a(rule, suite):
    """The seed-A level of one claimed 10x task. Before 0.3 this stage kept v0.1's family of 4."""
    family = V01_FAMILY if rule.since < (0, 3) else len(categories.families(categories.ranked(suite))[categories.DEFAULT])
    return rule.family_alpha / family


def record_rule(a, b, rule, alpha_a, bases=None):
    """The conditions of a significant record (RULES.md), on two disjoint sets of held-out shots.
    `a` and `b` are paired_reduction results: `a` stands for seed A and `b` for seed B. `rule` is that of the
    suite version (evaluator/record_rule.py) and `alpha_a` the level of seed A's test (level_a). Where the rule
    has a per-basis condition, `bases` gives the counts it reads, over both sets: {basis: (variant failures,
    baseline failures)}."""
    p_a, p_b = (stats.mcnemar_one_sided(x["wins"], x["losses"]) for x in (a, b))
    pooled = stats.relative_reduction(a["failures"] + b["failures"], a["baseline_failures"] + b["baseline_failures"])
    met = (p_a <= alpha_a and p_b <= rule.replication_alpha
           and (not rule.bar_on_seed_a or (a["reduction"] is not None and a["reduction"] >= rule.bar))
           and pooled is not None and pooled >= rule.bar)
    out = {"seed_a": {**a, "p": p_a}, "seed_b": {**b, "p": p_b}, "reduction_pooled": pooled, "met": bool(met)}
    if rule.basis_margin is not None:
        out["per_basis"] = stats.basis_condition({k: v for k, (v, _) in bases.items()},
                                                 {k: b for k, (_, b) in bases.items()}, rule.basis_margin)
        out["met"] = out["met"] and out["per_basis"]["met"]
    return out


def verdict(r, ratio, stage, complete=True):
    """One word for a variant on a task (see the module docstring). The statistics and the cap are
    judged apart: an untimed variant gets its statistical verdict with "(untimed)" after it, and can
    go on to the confirm stage, but is never pinned until a timing receipt puts it within the cap."""
    if ratio is not None and ratio > CAP_MULTIPLIER:
        return "over cap"
    lo, hi = r["reduction_ci95"]
    if r["reduction"] is None:
        word = "can't tell"
    elif stage == "confirm":
        word = "not confirmed" if not r["record_rule"]["met"] else "incomplete" if not complete \
            else "pin" if ratio is not None else "pin if timed"
    elif hi < BAR:
        word = "ruled out"
    else:
        word = "clears" if r["reduction"] >= BAR else "can't tell"
    return word if ratio is not None or word in ("pin if timed", "incomplete") else f"{word} (untimed)"


def planned_chunks(task, stage):
    """The chunk indices a stage plans for each basis of `task`."""
    if stage == "screen":
        return list(range(PARAMS["sweep"]["chunks"][task]))
    start, count = (int(x) for x in PARAMS["confirm"]["chunks"][task].split(":"))
    return list(range(start, start + count))


def cmd_derive(args):
    if args.stage == "tune":
        return derive_tune(args)
    m = merged(args.out, args.stage)
    ratios = time_ratios(args.timing) if args.timing else {}
    screen = json.loads(pathlib.Path(args.screen).read_text())["tasks"] if args.stage == "confirm" else {}
    summary = {"label": "draft", "stage": args.stage, "bar": BAR, "cap_multiplier": CAP_MULTIPLIER, "tasks": {},
               "to_confirm": {}}
    title = {"screen": "screen (main-run chunks that also choose the best pinned baseline)",
             "confirm": "confirm (held-out main-run chunks: this stage decides)"}[args.stage]
    lines = [f"## Baseline-strength check, {title} (draft)", "",
             "| Task | Variant | vs | Failures | Reduction | 95% interval | Time ratio | Verdict | Missing chunks |",
             "| --- | --- | --- | ---: | ---: | ---: | ---: | --- | --- |"]
    pct = lambda x: "-" if x is None else f"{100 * x:.1f}%"  # noqa: E731
    tracks = {n: common.task_pair(n)[0]["track"] for n in common.ranked_task_names()}
    ran = PARAMS["sweep"].get("run_only") or PARAMS["sweep"]["variants"]
    planned_variants = ({n: ran.get(tracks[n], []) for n in tracks} if args.stage == "screen"
                        else PARAMS["confirm"]["variants"])
    # The screen names the best pinned baseline of every task, even one this run decodes no variant on: the
    # confirm stage reads it from one screen summary.
    every = set(tracks) if args.stage == "screen" else {n for n, vs in planned_variants.items() if vs}
    for task in sorted(set(m) | every):
        per = m.get(task, {})
        tids = sorted(t["id"] for t in common.task_pair(task))
        src = {t: source_chunks(args.source, task, t) for t in tids}
        plan = planned_chunks(task, args.stage)
        pinned = sorted(next(iter(src[tids[0]].values()))["decoders"])
        base_dir = pathlib.Path(args.source) / "main"

        def base_mask(name, t, ids):
            return np.concatenate([load_mask(base_dir, name, t, src[t][i], src[t][i]["decoders"][name]["mask_sha256"])
                                   for i in ids])

        # The baseline the variants are measured against: chosen on the screen's planned chunks, or, at the
        # confirm stage, the one the screen chose (so the held-out shots pick nothing).
        if args.stage == "confirm":
            best = screen[task]["best_pinned"]
        else:
            best = min(pinned, key=lambda n: sum(int(base_mask(n, t, [i for i in plan if i in src[t]]).sum())
                                                 for t in tids))
        entry = {"best_pinned": best, "planned_chunks_per_basis": len(plan), "variants": {}}
        if args.stage == "screen":
            entry["pinned"] = {n: sum(int(base_mask(n, t, [i for i in plan if i in src[t]]).sum()) for t in tids)
                               for n in pinned}
        for v in sorted(set(per) | set(planned_variants.get(task, []))):
            by_tid = per.get(v, {})
            got = {t: [c for c in by_tid.get(t, []) if c["chunk"] in src[t]] for t in tids}
            for t in tids:
                for c in got[t]:
                    if c["dets_sha256"] != src[t][c["chunk"]]["dets_sha256"]:
                        raise SystemExit(f"{t} chunk {c['chunk']}: the {args.stage} decoded other shots than the main run")
            missing = {t: sorted(set(plan) - {c["chunk"] for c in got[t]}) for t in tids}
            if not any(got.values()):
                entry["variants"][v] = {"shots": 0, "verdict": "no results", "missing_chunks": missing}
                lines.append(f"| {task} | {v} | {best} | - | - | - | - | no results | every chunk |")
                continue
            fail = np.concatenate([load_mask(pathlib.Path(args.out) / args.stage, v, t, c, c["mask_sha256"])
                                   for t in tids for c in got[t]])
            base = np.concatenate([base_mask(best, t, [c["chunk"] for c in got[t]]) for t in tids if got[t]])
            r = paired_reduction(fail, base)
            if args.stage == "confirm":
                first = np.concatenate([np.full(c["shots"], c["chunk"] in plan[:len(plan) // 2])
                                        for t in tids for c in got[t]])
                basis = np.concatenate([np.full(c["shots"], t.split("-")[-2].upper()) for t in tids for c in got[t]])
                suite = common.suite()
                rule = rules.of(suite["version"])
                r["record_rule"] = record_rule(
                    paired_reduction(fail[first], base[first]), paired_reduction(fail[~first], base[~first]), rule, level_a(rule, suite),
                    bases={b: (int(fail[basis == b].sum()), int(base[basis == b].sum())) for b in np.unique(basis).tolist()})
            ratio = ratios.get(task, {}).get(v)
            r.update(shots=int(len(fail)), time_ratio=ratio, within_cap=None if ratio is None else ratio <= CAP_MULTIPLIER,
                     verdict=verdict(r, ratio, args.stage, complete=not any(missing.values())), missing_chunks={t: ids for t, ids in missing.items() if ids})
            entry["variants"][v] = r
            if args.stage == "screen" and r["verdict"].split(" (")[0] in ("clears", "can't tell"):
                summary["to_confirm"].setdefault(task, []).append(v)
            ci = r["reduction_ci95"]
            miss = "; ".join(f"{t.rsplit('-', 2)[1].upper()}: {len(ids)} of {len(plan)}" for t, ids in missing.items() if ids)
            lines.append(f"| {task} | {v} | {best} | {r['failures']:,} / {r['shots']:,} "
                         f"| {pct(r['reduction'])} | {pct(ci[0])} – {pct(ci[1])} "
                         f"| {'-' if ratio is None else f'{ratio:.2f}×'} | {r['verdict']} | {miss or '-'} |")
        if args.stage == "screen":
            # Variants the timing run already puts over the cap on this track: not decoded at all.
            for v, why in sorted(PARAMS["sweep"].get("over_cap_by_timing", {}).get(tracks[task], {}).items()):
                ratio = ratios.get(task, {}).get(v)
                entry["variants"][v] = {"verdict": "over cap", "not_run": why, "time_ratio": ratio}
                lines.append(f"| {task} | {v} | {best} | not run | - | - "
                             f"| {'-' if ratio is None else f'{ratio:.2f}×'} | over cap | - |")
        summary["tasks"][task] = entry
    lines += ["", f"Verdicts: *ruled out*, the interval's upper end is below {BAR:.0%}; *clears*, the point estimate is {BAR:.0%} or "
              "more; *can't tell*, neither; *pin*, at the confirm stage it meets the conditions of a "
              "significant record; *over cap*, the time "
              "ratio is above 10; *(untimed)*, no timing receipt yet, so the cap is unchecked. The intervals are "
              "approximate (freeze/sweep.py). "
              "PanDEMonium's ensembles use its own per-case settings; on these models an ensemble can be worse than "
              "its member, which is a result at these settings, not a verdict on the method."]
    out = pathlib.Path(args.out)
    (out / f"{args.stage}-summary.json").write_text(json.dumps(summary, indent=1) + "\n")
    emit("\n".join(lines) + "\n")


def check_tune_receipt(name, r, grid):
    """Refuse a tune receipt that is not of the run params.json describes: another seed range, a setting
    outside the grid or with other values, or a chunk sampled from another seed."""
    want = tune_seed_range()
    if r.get("seed_range") != want:
        raise SystemExit(f"{name}: seed range {r.get('seed_range')!r}, but params.json tunes on {want!r}")
    ran = r.get("settings", {})
    for n in sorted(set(ran) | {n for c in r["chunks"] for n in c["decoders"]} - {REFERENCE}):
        # The grid goes through JSON, as the receipt did: an interval is a tuple here and a list there.
        if n not in ran or n not in grid or ran[n] != json.loads(json.dumps(grid[n])):
            raise SystemExit(f"{name}: the settings of {n} are not those of the tuning grid in params.json")
    for c in r["chunks"]:
        if c["seed"] != common.seed_for(want, r["task_id"], c["chunk"]):
            raise SystemExit(f"{name}: chunk {c['chunk']} was not sampled from its seed in the {want!r} range")


def derive_tune(args):
    """Per task: each grid setting's pooled failures and in-process time ratio, and the pick.

    Only settings with every planned chunk of both bases can be picked, all on the same shots. A chunk
    whose groups sampled different detection events (jobs on different CPUs), or that no job ran (a lost
    job when the grid is one group), is left out for every setting and listed; the task then gets its
    counts on the chunks left, but no pick. Missing settings and chunks are reported, never silently
    pooled, and a receipt of another run is refused (check_tune_receipt)."""
    p = PARAMS["tune"]
    grid = tune_settings()
    summary = {"label": "draft", "stage": "tune", "ratio_limit": TUNE_RATIO_LIMIT,
               "seed_range": tune_seed_range(), "tasks": {}}
    lines = ["## Relay-BP tuning (draft, fresh shots of the tune seed range)", "",
             "| Task | Pick | Failures | Reference failures | Ratio (in process) | Complete settings | Left out |",
             "| --- | --- | ---: | ---: | ---: | ---: | --- |"]
    by_task = {}
    for f in sorted((pathlib.Path(args.out) / "shards").glob("tune-*.json")):
        r = json.loads(f.read_text())
        check_tune_receipt(f.name, r, grid)
        by_task.setdefault(r["task"], []).append(r)
    for task in sorted(p["chunks"]):
        tids = [t["id"] for t in common.task_pair(task)]
        planned = {(t, i) for t in tids for i in range(p["chunks"][task])}
        settings = sorted(n for n in tune_names(task) if any(n.startswith(x) for x in p["groups"].values()))
        got, ref, dets = {}, {}, {}  # setting -> {(tid, chunk): receipt}; the reference; dets SHA-256 per group
        for r in by_task.get(task, []):
            for c in r["chunks"]:
                key = (r["task_id"], c["chunk"])
                dets.setdefault(key, {})[r["group"]] = c["dets_sha256"]
                for name, d in c["decoders"].items():
                    load_mask(pathlib.Path(args.out) / "tune", name, f"{r['task_id']}/{r['group']}", c, d["mask_sha256"])
                ref_s = c["decoders"][REFERENCE]["seconds"]
                ref.setdefault(key, c["decoders"][REFERENCE]["failures"])
                for name, d in c["decoders"].items():
                    if name != REFERENCE:
                        got.setdefault(name, {})[key] = dict(d, ratio=d["seconds"] / ref_s)
        mixed = sorted(k for k, g in dets.items() if len(set(g.values())) > 1)
        not_run = sorted(planned - set(dets))
        usable = planned - set(mixed) - set(not_run)
        complete = [n for n in settings if usable <= set(got.get(n, {}))]
        fails = {n: sum(got[n][k]["failures"] for k in usable) for n in complete}
        ratio = {n: statistics.median(got[n][k]["ratio"] for k in usable) for n in complete} if usable else {}
        eligible = [n for n in complete if ratio.get(n, float("inf")) <= TUNE_RATIO_LIMIT]
        pick = min(eligible, key=lambda n: (fails[n], ratio[n])) if eligible and usable == planned else None
        missing = {n: sorted(f"{t}:{i}" for t, i in usable - set(got.get(n, {}))) for n in settings if n not in complete}
        summary["tasks"][task] = {
            "shots": sum(c for t, i in usable for c in [chunk_shots(by_task.get(task, []), t, i)]),
            "pick": pick, "failures": {REFERENCE: sum(ref.get(k, 0) for k in usable), **fails},
            "ratio_in_process": ratio, "incomplete_settings": missing,
            "chunks_with_different_shots_across_groups": [f"{t}:{i}" for t, i in mixed],
            "chunks_not_run": [f"{t}:{i}" for t, i in not_run]}
        left = ([f"{len(missing)} incomplete setting(s)"] if missing else []) + \
               ([f"{len(mixed)} chunk(s) sampled differently across groups"] if mixed else []) + \
               ([f"{len(not_run)} chunk(s) no job ran"] if not_run else [])
        lines.append(f"| {task} | {pick or '-'} | {f'{fails[pick]:,}' if pick else '-'} "
                     f"| {summary['tasks'][task]['failures'][REFERENCE]:,} "
                     f"| {f'{ratio[pick]:.2f}×' if pick else '-'} | {len(complete)} of {len(settings)} "
                     f"| {'; '.join(left) or '-'} |")
    lines += ["", "Each pick still needs the container timing and the confirm stage before it can be pinned. "
              "A setting missing any planned chunk is not picked; rerun its group to include it. A task with a chunk "
              "no job ran, or sampled differently across groups, gets no pick; rerun that chunk's jobs."]
    (pathlib.Path(args.out) / "tune-summary.json").write_text(json.dumps(summary, indent=1) + "\n")
    emit("\n".join(lines) + "\n")


def chunk_shots(recs, tid, idx):
    """The shots of chunk `idx` of `tid` in the tune receipts (the same in every group)."""
    return next(c["shots"] for r in recs if r["task_id"] == tid for c in r["chunks"] if c["chunk"] == idx)


def emit(text):
    print(text)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as f:
            f.write(text)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("run")
    p.add_argument("--stage", required=True, choices=["screen", "confirm"])
    p.add_argument("--task", required=True)
    p.add_argument("--basis", required=True, choices=["X", "Z", "x", "z"])
    p.add_argument("--variant", required=True, help="a decoder of baselines/baselines.py or a setting of tune.grid")
    p.add_argument("--chunks", required=True, help="START:COUNT of the main run's chunk indices")
    p.add_argument("--source", required=True, help="the main run's artifacts (main/ and main-<task>.json)")
    p.add_argument("--out", required=True)
    p.add_argument("--workers", type=int, default=mp.cpu_count())
    p = sub.add_parser("tune")
    p.add_argument("--task", required=True)
    p.add_argument("--basis", required=True, choices=["X", "Z", "x", "z"])
    p.add_argument("--chunks", required=True, help="START:COUNT of the tune seed range's chunk indices")
    p.add_argument("--names", required=True, help="comma-separated settings of the tuning grid (tune_settings)")
    p.add_argument("--group", default="all", help="a label for this subset of the grid")
    p.add_argument("--chunk", type=int, default=500, help="shots per chunk")
    p.add_argument("--out", required=True)
    p.add_argument("--workers", type=int, default=mp.cpu_count())
    p = sub.add_parser("merge")
    p.add_argument("--out", required=True)
    p = sub.add_parser("derive")
    p.add_argument("--stage", required=True, choices=["screen", "confirm", "tune"])
    p.add_argument("--out", required=True)
    p.add_argument("--source", help="the main run's artifacts (screen and confirm)")
    p.add_argument("--screen", help="the screen stage's screen-summary.json (confirm)")
    p.add_argument("--timing", help="the timing phase's receipts, for each variant's time ratio")
    args = ap.parse_args(argv)
    if args.cmd == "derive" and args.stage != "tune" and not args.source:
        ap.error("--source is required for the screen and confirm stages")
    if args.cmd == "derive" and args.stage == "confirm" and not args.screen:
        ap.error("--screen is required for the confirm stage")
    {"run": cmd_run, "tune": cmd_tune, "merge": cmd_merge, "derive": cmd_derive}[args.cmd](args)


if __name__ == "__main__":
    main()
