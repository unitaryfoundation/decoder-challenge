"""Print the job matrix of one freeze phase, as JSON for a GitHub Actions matrix.

    python freeze/plan.py timing|pilot|main|sweep|tune|confirm

The matrix comes from freeze/params.json and suite.json only, so the jobs a
phase runs are fixed by the commit that runs it.
"""

import json
import pathlib
import re
import sys

import common

PARAMS = json.loads((pathlib.Path(__file__).parent / "params.json").read_text())


def shards(total, per):
    return [f"{s}:{min(per, total - s)}" for s in range(0, total, per)]


def tune_names(task, grid):
    """The settings of `grid` that `task` tunes: all but those tune.leave_out lists for it."""
    out = PARAMS["tune"].get("leave_out", {}).get(task, {}).get("settings", [])
    unknown = sorted(set(out) - set(grid))
    if unknown:
        raise SystemExit(f"tune.leave_out {task}: not in the tuning grid: {unknown}")
    return sorted(set(grid) - set(out))


def relay_grid_names():
    """The names of baselines.RELAY_GRID, without importing it: the plan job has no numpy or relay-bp.
    tests/test_sweep.py checks that the two agree."""
    return sorted(f"relay_n{n}_g{int(g * 100):03d}_{iv}" for n in (1, 3, 5, 10) for g in (0.1, 0.35, 0.65)
                  for iv in ("bb", "sf"))


def check_relay_names(names):
    """Stop before any job starts when a tuned Relay-BP name has no settings left to run: such a name is in
    baselines.RELAY_GRID or tune.grid, and sweep.variant_settings resolves it from there. Other names are
    decoders of baselines/baselines.py, which this job cannot import; tests/test_sweep.py checks them."""
    known = set(relay_grid_names()) | set(PARAMS["tune"].get("grid") or {})
    unknown = sorted({n for n in names if re.match(r"relay_n\d+_g", n)} - known)
    if unknown:
        raise SystemExit(f"{unknown}: neither in baselines/baselines.py nor in tune.grid of freeze/params.json; "
                         "add each to one of them")


def plan(phase):
    names = common.ranked_task_names()
    tracks = {n: common.task_pair(n)[0]["track"] for n in names}
    if phase == "timing":
        p = PARAMS["timing"]
        check_relay_names(d for ds in p["decoders"].values() for d in ds)
        return [{"task": n, "repeat": r, "decoders": " ".join(p["decoders"][tracks[n]])}
                for n in names if p["decoders"][tracks[n]] for r in range(p["repeats"])]
    if phase == "pilot":
        p = PARAMS["pilot"]
        return [{"task": n, "basis": b, "max_iter": it, "chunks": c}
                for n in names for b in ("X", "Z") for it in p["iters"]
                for c in shards(p["chunks"], p["chunks_per_shard"].get(n, p["chunks"]))]
    if phase == "main":
        p = PARAMS["main"]
        missing = [n for n in names if n not in p["chunks"] or n not in p["max_iter"]]
        if missing:
            raise SystemExit(f"params.json has no main-run size or max_iter for {missing}")
        return [{"task": n, "basis": b, "max_iter": p["max_iter"][n], "chunks": c}
                for n in names for b in ("X", "Z")
                for c in shards(p["chunks"][n], p["chunks_per_shard"].get(n, p["chunks"][n]))]
    if phase == "sweep":
        # One job per task, basis, variant and chunk range, on the first `chunks` chunks of the main run.
        # sweep.run_only, when present, lists the variants this run decodes; the others ran before.
        p = PARAMS["sweep"]
        variants = p.get("run_only") or p["variants"]
        missing = [n for n in names if n not in p["chunks"]]
        if missing:
            raise SystemExit(f"params.json has no sweep size for {missing}")
        check_relay_names(v for vs in variants.values() for v in vs)
        jobs = []
        for n in names:
            for v in variants.get(tracks[n], []):
                per = p["chunks_per_shard"].get(v, p["chunks"][n])
                jobs += [{"task": n, "basis": b, "variant": v, "chunks": c}
                         for b in ("X", "Z") for c in shards(p["chunks"][n], per)]
        return jobs
    if phase == "tune":
        # Relay-BP's grid on fresh shots: one job per task, basis and group of settings, or per chunk range
        # of those when tune.chunks_per_job is set. Only the tasks tune.chunks lists are tuned. The grid is
        # the names under tune.grid (sweep.tune_settings checks them), or else baselines.RELAY_GRID's.
        p = PARAMS["tune"]
        grid = relay_grid_names() if p.get("grid") is None else sorted(p["grid"])
        stray = [x for x in grid if sum(x.startswith(prefix) for prefix in p["groups"].values()) != 1]
        if stray:
            raise SystemExit(f"tune.groups must put each setting of the grid in exactly one group: {stray}")
        per = p.get("chunks_per_job")  # one number, or one per task
        per = per if isinstance(per, dict) else dict.fromkeys(names, per)
        return [{"task": n, "basis": b, "group": g,
                 "names": ",".join(x for x in tune_names(n, grid) if x.startswith(prefix)),
                 "chunks": c, "chunk": p["chunk"]}
                for n in names if n in p["chunks"] for b in ("X", "Z") for g, prefix in p["groups"].items()
                for c in shards(p["chunks"][n], per.get(n) or p["chunks"][n])]
    if phase == "confirm":
        # The screen's survivors and the tuned Relay-BP, on the held-out main-run chunks.
        p = PARAMS["confirm"]
        if not p["variants"]:
            raise SystemExit("params.json lists no confirm.variants yet: fill them from the screen and tune summaries")
        if not p.get("screen_run"):
            raise SystemExit("params.json has no confirm.screen_run: the confirm stage needs the screen's summary")
        check_relay_names(v for vs in p["variants"].values() for v in vs)
        jobs = []
        for n, variants in p["variants"].items():
            start, count = (int(x) for x in p["chunks"][n].split(":"))
            for v in variants:
                # A task may set its own shard size for every variant: surface chunks are short.
                cps = p["chunks_per_shard"]
                per = cps.get("by_task", {}).get(n) or cps["slow" if v in cps["slow_variants"] else "default"]
                jobs += [{"task": n, "basis": b, "variant": v, "chunks": f"{s}:{min(per, start + count - s)}"}
                         for b in ("X", "Z") for s in range(start, start + count, per)]
        return jobs
    raise SystemExit(f"unknown phase {phase!r}")


if __name__ == "__main__":
    m = plan(sys.argv[1])
    if len(m) > 256:
        raise SystemExit(f"{len(m)} jobs: over GitHub's 256-job matrix limit; raise chunks_per_shard")
    print(json.dumps({"include": m}))
