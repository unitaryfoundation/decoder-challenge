"""Every triangle-by-triangle schedule of a given depth, and the circuit distance of a sample.

python schedules.py DEPTH [L]        list and sample
python schedules.py pick I M         the choice memory.py pins, over the I-th of M shares of the depth-7 schedules
"""
import collections
import itertools
import random
import sys

from memory import GATES, distance_bound, memory

CH = list(GATES)


def orders(c, depth):
    """The layers of each gate of c: one triangle after the other. The shared Y gate of the mixed check is in the middle."""
    if c == "Y":
        seqs = [(*a, 2, *b) for x, y in (((0, 1), (3, 4)), ((3, 4), (0, 1))) for a in itertools.permutations(x) for b in itertools.permutations(y)]
    else:
        seqs = [a + b for x, y in (((0, 1, 2), (3, 4, 5)), ((3, 4, 5), (0, 1, 2))) for a in itertools.permutations(x) for b in itertools.permutations(y)]
    for seq in seqs:
        for slots in itertools.combinations(range(depth), len(seq)):
            t = [0] * len(seq)
            for g, s in zip(seq, slots):
                t[g] = s
            yield tuple(t)


def meetings(a, b):
    """For each shift between a face's check a and another's check b: the gate pairs on a shared qubit, and if they anticommute."""
    out = collections.defaultdict(list)
    for x, (p, (i, j, k)) in enumerate(GATES[a]):
        for y, (q, (u, v, l)) in enumerate(GATES[b]):
            if k == l:
                out[i - u, j - v].append((x, y, p != q))
    if a == b:
        del out[0, 0]
    return list(out.values())


MEET = {(a, b): meetings(a, b) for a in CH for b in CH}


def fits(a, ta, b, tb):
    for pairs in MEET[a, b]:
        if any(ta[x] == tb[y] for x, y, _ in pairs) or sum(ta[x] < tb[y] for x, y, anti in pairs if anti) % 2:
            return False
    return True


def all_schedules(depth):
    own = {c: [t for t in orders(c, depth) if fits(c, t, c, t)] for c in CH}
    ok = {b: {t: {u for u in own[b] if fits("SX", t, b, u)} for t in own["SX"]} for b in ("SZ", "Y")}
    zy = {t: {u for u in own["Y"] if fits("SZ", t, "Y", u)} for t in own["SZ"]}
    return [{"SX": a, "SZ": b, "Y": c} for a in own["SX"] for b in sorted(ok["SZ"][a]) for c in sorted(ok["Y"][a] & zy[b])]


def pick(i, m):
    count = lambda s: sum(memory(3, 2, b, 1e-3, s).detector_error_model().num_errors for b in "XZ")
    return min((count(s), tuple(s.values())) for s in sorted(all_schedules(7), key=lambda s: tuple(s.values()))[i::m])


if __name__ == "__main__":
    if sys.argv[1] == "pick":
        sys.exit(print(pick(int(sys.argv[2]), int(sys.argv[3]))))
    depth, L = int(sys.argv[1]), int(sys.argv[2]) if len(sys.argv) > 2 else 3
    found = all_schedules(depth)
    print("depth", depth, "schedules", len(found), flush=True)
    random.Random(0).shuffle(found)
    tally = collections.Counter()
    for s in found[:12]:
        r = tuple(distance_bound(memory(L, L, b, 1e-3, s, pure_only=True)) for b in "ZX")
        tally[r] += 1
        if tally[r] == 1:
            print(r, s, flush=True)
    print(tally)
