"""What the record rule of suite version 0.3 can detect, next to that of 0.2 (evaluator/record_rule.py; issue #393).

    uv run python freeze/record_rule_sim.py

Seeded, and about two minutes long. The model is freeze/early_stop_sim.py's: the shots of one seed on which only the
leader fails, only the entry fails or both do are Poisson counts, split evenly over the two bases. F is the number of
failures expected of the leader on one seed, and r the discordance ratio. The early stop is left out: early_stop_sim.py
gives what it costs.

It prints:

1. the chance of a record by simulation, every condition of RULES.md included, for one claimed task in a category of
   12 (10x in 0.3) or 19 (1x);
2. how many failures 80% power takes, from site/site_limits.py;
3. each ranked task's minimum detectable effect, from site/site_limits.py, and the simulated chance of a record there,
   which should be 80%.

It is for information. No verdict reads it.
"""

import json
import sys

import numpy as np

import early_stop_sim as model

sys.path.insert(0, str(model.ROOT / "site"))
import record_rule  # noqa: E402
import site_data  # noqa: E402
import site_limits  # noqa: E402

SEED = 20270101
OLD, NEW = record_rule.of("0.2.0"), record_rule.of("0.3.0")
# The failure rate of each proposed first record of 0.3 (suite/next.json), as (failures, shots) of the largest local
# run at the task's own rate. The notes of 2026-12-29 in fieldnotes/ have them. Some are few failures, so these are rough.
DRAFT_RATES = {
    "surface-memory.49-1-7-erasure": (27, 800), "surface-memory.49-1-7-xzzx": (426, 20_000),
    "logical-gates.50-2-5": (364, 3_000), "qldpc-memory.30-4-6-si1000": (101, 2_400),
    "qldpc-memory.48-4-7-biased": (223, 4_000),
    "surface-memory.49-1-7-erasure.1x": (27, 800), "surface-memory.49-1-7-xzzx.1x": (426, 20_000),
    "logical-gates.50-2-5.1x": (403, 3_000), "qldpc-memory.30-4-6-si1000.1x": (67, 1_200),
    "qldpc-memory.108-12-6.1x": (28, 800), "qldpc-memory.48-4-7-biased.1x": (333, 6_000),
    "qldpc-memory.30-4-6-erasure.1x": (25, 1_200), "qldpc-memory.150-30-8.1x": (39, 1_200),
    "qldpc-memory.72-12-6-low-rate.1x": (15, 2_000), "surface-memory.49-1-7-low-rate.1x": (19, 20_000)}


def chance(rng, F, r, reduction, alpha, rule, n=200_000):
    return model.records(rng, n, F, r, reduction, alpha, rule)[1].mean()


def expected():
    """{ranked name: expected failures of its first record on one seed}, in the 10x category and then in the 1x one."""
    board = site_data.load_board(model.ROOT)
    out = {n: site_limits.expected_failures(board, n) for n in board["tasks"]}
    draft = json.loads((model.ROOT / "suite" / "next.json").read_text())
    shards, bases = board["suite"]["shards"], {}
    for t in draft["tasks"]:
        bases.setdefault(t["id"].rsplit("-", 2)[0], set()).add(t["basis"])
    for name, (failures, shots) in DRAFT_RATES.items():
        per_basis = site_data.categories.budget(draft, name)[0]
        out[name] = len(bases[site_data.categories.task_of(name)]) * per_basis * shards * failures / shots
    return {n: F for c in site_data.categories.families(out).values() for n in c for F in [out[n]]}


def main():
    rng = np.random.default_rng(SEED)
    tasks = expected()
    family = {c: len(n) for c, n in site_data.categories.families(tasks).items()}
    print("1. The chance of a record, rule of 0.2 -> rule of 0.3")
    cuts = (0.0, 0.03, 0.05, 0.07, 0.10, 0.15, 0.20)
    print("| Tasks in the category | r | F | " + " | ".join(f"{d:.0%}" for d in cuts) + " |")
    for K in family.values():
        for r in site_limits.DISCORDANCE:
            for F in (150, 400, 1000, 3000, 10000):
                cells = []
                for d in cuts:
                    n = 200_000 if d else 3_000_000
                    was, now = (chance(rng, F, r, d, rule.family_alpha / K, rule, n) for rule in (OLD, NEW))
                    cells.append(f"{100 * was:.1f} -> {100 * now:.1f}" if d else f"{100 * was:.4f} -> {100 * now:.4f}")
                print(f"| {K} | {r:g} | {F:,} | " + " | ".join(cells) + " |")
    print("\n2. Failures of the leader per seed that give 80% power under the rule of 0.3, divided by r")
    for K in family.values():
        row = []
        for d in (0.04, 0.05, 0.07, 0.10):
            lo, hi = 1.0, 1e6  # mde falls as F grows. At r = 1 and F this large the normal approximation holds
            for _ in range(60):
                mid = (lo * hi) ** 0.5
                m = site_limits.mde(mid, 1.0, NEW.family_alpha / K, NEW)
                lo, hi = (lo, mid) if m is not None and m <= d else (mid, hi)
            row.append(f"{d:.0%}: {hi:,.0f}")
        print(f"   {K} tasks: " + ", ".join(row))
    print("\n3. Each task's minimum detectable effect, and the simulated chance of a record there under the rule of 0.3")
    print("| Task | F per seed | 0.2, r = 0.3 | 0.2, r = 1 | 0.3, r = 0.3 | 0.3, r = 1 | simulated |")
    off = 0
    for name, F in tasks.items():
        K = family[site_data.categories.category_of(name)]
        was, now = ([site_limits.mde(F, r, rule.family_alpha / K, rule) for r in site_limits.DISCORDANCE] for rule in (OLD, NEW))
        sim = [chance(rng, F, r, m, NEW.family_alpha / K, NEW) for r, m in zip(site_limits.DISCORDANCE, now)]
        off = max(off, *(abs(x - site_limits.POWER) for x in sim))
        print(f"| `{name}` | {F:,.0f} | " + " | ".join(f"{m:.1%}" for m in was + now) + f" | {sim[0]:.1%}, {sim[1]:.1%} |")
    print(f"   The largest gap between the simulated chance and {site_limits.POWER:.0%} is {100 * off:.1f} points.")


if __name__ == "__main__":
    main()
