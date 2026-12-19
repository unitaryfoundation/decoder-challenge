"""Summarize the timing receipts: fixed cost and time per shot, per task and decoder.

    python freeze/timing_summary.py --out OUT

Reads every timing-*.json under OUT (one per task and repeat, each from a
fresh runner) and writes OUT/timing-summary.json and a Markdown table to the
job summary. Across repeats it reports the median and the range, since one
image label covers several CPU models. The per-task cap for a budget of N
shots per basis is 10 * (fixed + 2 N * per_shot) of serial BP+LSD.
"""

import argparse
import json
import os
import pathlib
import statistics


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", required=True)
    args = ap.parse_args(argv)
    out = pathlib.Path(args.out)
    cells, cpus, failures = {}, set(), []
    for path in sorted(out.rglob("timing-*.json")):
        if path.name == "timing-summary.json":
            continue
        rec = json.loads(path.read_text())
        cpus.add(rec["environment"]["cpu_model"])
        for d in rec["decoders"]:
            if d.get("seconds_per_shot") is None:
                failures.append({"task": rec["task"], "tag": rec["tag"], "decoder": d["decoder"],
                                 "error": d.get("error"), "zero": d.get("zero"), "probe": d.get("probe")})
                continue
            c = cells.setdefault(rec["task"], {}).setdefault(d["decoder"], [])
            c.append({"cpu": rec["environment"]["cpu_model"], "fixed": d["fixed_seconds"],
                      "per_shot": d["seconds_per_shot"], "peak_mb": (d["main"]["peak_memory_bytes"] or 0) / 2**20,
                      "shots": d["main"]["shots_per_basis"], "lfr": d["lfr_pooled"]})
    summary = {"label": "draft", "cpu_models": sorted(cpus), "failures": failures, "tasks": {}}
    lines = ["## Runner timing (draft)", "", f"CPU models seen: {', '.join(sorted(cpus))}", "",
             "| Task | Decoder | Fixed s (median) | ms/shot (median) | ms/shot (range) | Peak MB | LFR (pooled) | Runs |",
             "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for task, decs in cells.items():
        summary["tasks"][task] = {}
        for name, runs in decs.items():
            per = [r["per_shot"] for r in runs]
            s = {"runs": runs, "fixed_seconds_median": statistics.median(r["fixed"] for r in runs),
                 "seconds_per_shot_median": statistics.median(per), "seconds_per_shot_range": [min(per), max(per)],
                 "peak_mb_max": max(r["peak_mb"] for r in runs)}
            summary["tasks"][task][name] = s
            lines.append(f"| {task} | {name} | {s['fixed_seconds_median']:.1f} | {1e3 * s['seconds_per_shot_median']:.3f} "
                         f"| {1e3 * min(per):.3f}–{1e3 * max(per):.3f} | {s['peak_mb_max']:.0f} "
                         f"| {statistics.median(r['lfr'] for r in runs):.2e} | {len(runs)} |")
    if failures:
        lines += ["", f"**{len(failures)} runs failed**; see timing-summary.json."]
    (out / "timing-summary.json").write_text(json.dumps(summary, indent=1) + "\n")
    text = "\n".join(lines) + "\n"
    print(text)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as f:
            f.write(text)


if __name__ == "__main__":
    main()
