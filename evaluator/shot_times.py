"""The time a decoder takes on single shots: which shots, how many, and which figures (RULES.md, "Single-shot times").

A task's wall-clock is that of one call per basis with every shot, so it says nothing of the slowest ones. From suite
version 0.2, an official run also gives the entry some of the same shots one at a time. The figures are
reported and never ranked.

The pass runs in a container of its own, in the claimant's stage-A job of each task's first shard, after that
job's result is written. So it is on the CPU the wall-clock was measured on, and it cannot touch the time cap,
the predictions or the failure counts. It is held to its own time limit. A pass that fails leaves the reason
in place of the figures, and nothing else.

runner/shot_worker.py takes the times in the process that runs the submission: they are self-reported. The
evaluator measures the container's wall-clock from outside, and refuses times that add up to more than it.
"""

import numpy as np

BASES = ("x", "z")
SHOTS_PER_BASIS = 500  # timed in a task with two bases, twice as many with one: p99 needs 1,000 in all, below
WARMUP = 5  # untimed shots before them in each basis: caches, lazy set-up, numba's compilation
# Serial BP+LSD-0 took 0.4 to 0.5 s per qLDPC shot in its official run (0.85 s would be the nominal cap's), so 1,000
# shots take it 7 to 15 minutes. A decoder near the cap, ten times slower, is timed on some 140 to 290 shots.
BUDGET_S = 1200  # no new shot starts after this
GRACE_S = 120  # then the last shot may finish; the container is killed at the end of it
# A stage-A job has 350 minutes (official.yml): 15 are kept for the image, the sampling and the upload. In the 1x
# category a slow runner's calibration and decode can take most of the rest, and the pass then gets what is left.
JOB_S = (350 - 15) * 60
# A percentile is published only with at least this many timed shots above it. With fewer, it is hardly
# different from the maximum: p50 needs 20 shots, p95 200 and p99 1,000.
MIN_ABOVE = 10
PERCENTILES = (50, 95, 99)


def budget(used_s):
    """The pass's limit in seconds, in a job whose calibration and decode took `used_s`."""
    return int(max(0, min(BUDGET_S, JOB_S - GRACE_S - used_s)))


def shots(dets, bases=2):
    """The first shots of a basis with a detection event, WARMUP + SHOTS_PER_BASIS of them at most, or more when the
    task has one of the `bases` alone. An empty syndrome is left out: decoders answer it without decoding."""
    return dets[np.flatnonzero(dets.any(axis=1))[:WARMUP + SHOTS_PER_BASIS * len(BASES) // bases]]


def batch(self_reported, shots, bases=BASES):
    """The decode time per shot of the run that held every shot, `shots` in each of `bases`, from the worker's own
    timings: to read next to the figures. Its wall-clock would not do: for a fast decoder that is mostly the
    container's start. Empty where the submission left no usable timings."""
    decode = [(self_reported or {}).get(f"{b}_decode_seconds", 0) for b in bases]
    return {"batch_seconds_per_shot": sum(decode) / (len(bases) * shots)} if min(decode) > 0 else {}


def figures(times):
    """The figures of {basis: seconds per shot}, pooled over the bases, or {"missing": why}.

    A percentile is the nearest rank, so it is a time one shot really took."""
    pooled = np.sort(np.concatenate([times[b] for b in sorted(times)]))
    n = len(pooled)
    out = {f"p{p}_seconds": float(pooled[-(-n * p // 100) - 1])
           for p in PERCENTILES if n * (100 - p) >= 100 * MIN_ABOVE}
    if not out:
        return {"missing": f"only {n} shots were timed within the limit"}
    return {"shots": {b: len(times[b]) for b in sorted(times)}, **out, "max_seconds": float(pooled[-1])}
