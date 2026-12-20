"""Print the job matrix of one freeze phase, as JSON for a GitHub Actions matrix.

    python freeze/plan.py timing|pilot|main|sweep

The matrix comes from freeze/params.json and suite.json only, so the jobs a
phase runs are fixed by the commit that runs it.
"""

import json
import pathlib
import sys

import common

PARAMS = json.loads((pathlib.Path(__file__).parent / "params.json").read_text())


def shards(total, per):
    return [f"{s}:{min(per, total - s)}" for s in range(0, total, per)]


def plan(phase):
    names = common.ranked_task_names()
    tracks = {n: common.task_pair(n)[0]["track"] for n in names}
    if phase == "timing":
        p = PARAMS["timing"]
        return [{"task": n, "repeat": r, "decoders": " ".join(p["decoders"][tracks[n]])}
                for n in names for r in range(p["repeats"])]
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
        p = PARAMS["sweep"]
        missing = [n for n in names if n not in p["chunks"]]
        if missing:
            raise SystemExit(f"params.json has no sweep size for {missing}")
        jobs = []
        for n in names:
            for v in p["variants"][tracks[n]]:
                per = p["chunks_per_shard"].get(v, p["chunks"][n])
                jobs += [{"task": n, "basis": b, "variant": v, "chunks": c}
                         for b in ("X", "Z") for c in shards(p["chunks"][n], per)]
        return jobs
    raise SystemExit(f"unknown phase {phase!r}")


if __name__ == "__main__":
    m = plan(sys.argv[1])
    if len(m) > 256:
        raise SystemExit(f"{len(m)} jobs: over GitHub's 256-job matrix limit; raise chunks_per_shard")
    print(json.dumps({"include": m}))
