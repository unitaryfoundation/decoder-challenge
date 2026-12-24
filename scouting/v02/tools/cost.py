"""Core-hours of the scouting plan from the draft laptop timings: python scouting/v02/tools/cost.py

A laptop time is turned into a runner time through the [[72,12,6]] task, which was timed the same way:
runner seconds = REF * (laptop CPU time) / (laptop CPU time of serial BP+LSD-0 on [[72,12,6]]).
"""
import collections
import json
import pathlib

HERE = pathlib.Path(__file__).resolve().parent.parent
REF = 0.7  # s per shot, serial BP+LSD-0 on qldpc-memory.72-12-6: 0.53 to 0.90 on the official runners (issue #159)
N30_GUESS = 7.5  # relay_n30 over serial BP+LSD-0 where it was not timed: about the ratio on [[90,4,9]] ([[128,8,6]] gave 15.5, on 3 shots)
N1_GUESS = 1.0  # relay_nconv1, the same, where fewer than 5 shots were timed
SAFETY = 2  # on the total: the samples are small, and the slow shots carry most of the time
cfg = json.loads((HERE / "proposed_config.json").read_text())
cell, ref = {}, {}  # ref: the laptop time of [[72,12,6]] in each timing session, since the load differed
for line in (HERE / "laptop_timings.jsonl").read_text().splitlines():
    r = json.loads(line)
    code, session = r["model"].rsplit("-", 2)[0], r.get("session", 1)
    if (code, r["dec"]) == ("72-12-6", "bplsd0"):
        ref[session] = r["cpu_ms"]
    cell.setdefault((code, r["dec"]), r)
run = {}
print("| Code | p | Serial BP+LSD-0, laptop CPU s (shots) | Serial, runner s | relay_n1 / serial (shots) | relay_n30 / serial (shots) | Shots per basis in 9,000 s at 1x / 10x | Relay n1 failures |")
print("| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |")
for code in ["72-12-6", *cfg["codes"]]:
    b, one, many = (cell.get((code, d)) for d in ("bplsd0", "relay_n1", "relay_n30"))
    s = REF * b["cpu_ms"] / ref[b.get("session", 1)]
    r1 = one["cpu_ms"] / b["cpu_ms"] if one and one["shots"] >= 5 else None
    r30 = many["cpu_ms"] / b["cpu_ms"] if many else None
    run[code] = (s, s * (r1 or N1_GUESS), s * (r30 or N30_GUESS))
    n, k, d = code.split("-")
    print(f"| `[[{n},{k},{d}]]` | {b['model'].rsplit('-p', 1)[1]} | {b['cpu_ms'] / 1e3:.1f} ({b['shots']}) | {s:.1f} | {f"{r1:.2f} ({one['shots']})" if r1 else 'too few shots'} | "
          f"{f'{r30:.1f} ({many['shots']})' if many else 'not timed'} | {4500 / s:,.0f} / {450 / s:,.0f} | {f"{one['fail']}/{one['shots']}" if one else '-'} |")
n, pn = cfg["scout"]["shots_per_basis"], cfg["rate_pilot"]["shots_per_basis"]
total = collections.Counter()
print("\n| Code | Wave | Rate pilot, core-h | Scout at one rate, core-h |\n| --- | ---: | ---: | ---: |")
for code, c in cfg["codes"].items():
    pilot, scout = 3 * 2 * pn * run[code][1] / 3600, 2 * n * sum(run[code]) / 3600
    total[c["wave"], "pilot"] += pilot
    total[c["wave"], "scout"] += scout
    print(f"| `[[{code.replace('-', ',')}]]` | {c['wave']} | {pilot:.1f} | {scout:.0f} |")
print("\n| Wave | Pilot + one rate, core-h | With a second rate | Budget to ask for (x2 margin) |\n| --- | ---: | ---: | ---: |")
for w in (1, 2, 3):
    a, b = total[w, "pilot"], total[w, "scout"]
    print(f"| {w} | {a + b:.0f} | {a + 2 * b:.0f} | {SAFETY * (a + 2 * b):.0f} |")
