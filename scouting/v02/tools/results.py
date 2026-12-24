"""Print the scouting result tables of REPORT.md from results/*.json: python scouting/v02/tools/results.py"""
import json
import math
import pathlib

HERE = pathlib.Path(__file__).resolve().parent.parent / "results"
SHARDS, Z = 16, 2.807 + 0.842  # one-sided level 0.0025 and 80% power, which gives F = 5,300 r at a 5% reduction


def rows(stage):
    return sorted(json.loads((HERE / f"{stage}-summary.json").read_text())["rows"], key=lambda r: (r["code"], r["p"]))


def mde(lfr, shots, r=1.0):
    """The smallest detectable relative reduction: 2 bases, SHARDS shards, `shots` per basis and shard."""
    return Z * math.sqrt(r / (lfr * shots * 2 * SHARDS))


def paired(lead, other, d):
    """Exact two-sided test on the d shots where only one of the two decoders fails."""
    k = (d - (other - lead)) // 2
    return min(1, 2 * sum(math.comb(d, i) for i in range(k + 1)) / 2**d)


for stage in ("pilot", "scout"):
    print(stage)
    for r in rows(stage):
        for n, d in r["decoders"].items():
            lo, hi = d["lfr_95"]
            line = f"{r['code']:<9} {r['p']:<7} {n:<18} {d['failures']:>4}/{d['shots']}  {d['lfr']:.2%} ({lo:.2%} to {hi:.2%})"
            line += f"  {d['seconds_per_shot']:.2f} s  {d['time_ratio']:.2f}x"
            if stage == "scout" and n != r["leader"]:
                diff = round(r["discordance"][n] * r["decoders"][r["leader"]]["failures"])
                line += f"  against {r['leader']}: p = {paired(r['decoders'][r['leader']]['failures'], d['failures'], diff):.2g}"
            print(line)

print("smallest detectable reduction at r = 1, for the best decoder within each cap")
for stage, r in [("scout", r) for r in rows("scout")] + [("pilot", r) for r in rows("pilot") if (r["code"], r["p"]) == ("104-30-8", 0.003)]:
    for cap in (1, 10):
        fit = {n: d["lfr"] for n, d in r["decoders"].items() if d["time_ratio"] <= cap}
        # The pilot's reference decoded too few shots to rank, and `relay_n30_g010_bb` none.
        if stage == "pilot":
            fit.pop("bplsd0")
        n, shots = min(fit, key=fit.get), r["shots_per_basis_in_shard"][f"{cap}x"]
        print(f"{r['code']:<9} {r['p']:<7} {cap:>2}x  {shots:>5} shots  {n:<18} {mde(fit[n], shots):.0%}  ({stage})")
