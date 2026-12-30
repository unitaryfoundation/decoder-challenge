"""Split a detector error model into its two check sectors, from the model alone.

With depolarizing noise, a fault that touches both check types is the combination of two faults
that touch one type each, and those two also occur alone. Two rules follow for the right split:
faults that are no combination of two others stay inside a sector, and every fault that is cut by
the split leaves two known faults. The first rule ties detectors into groups. Groups are then
moved between the sectors until the second rule holds, preferring few distinct partial faults.
"""

import numpy as np


def faults(dem):
    """Merge the model's error instructions by symptom: {(detectors, observables): probability}."""
    out = {}
    for ins in dem.flattened():
        if ins.type != "error":
            continue
        d, l = set(), 0
        for t in ins.targets_copy():
            if t.is_relative_detector_id():
                d ^= {t.val}
            elif t.is_logical_observable_id():
                l ^= 1 << t.val
        p, k = ins.args_copy()[0], (frozenset(d), l)
        q = out.get(k, 0.0)
        out[k] = p + q - 2 * p * q
    return out


# Cost of a cut fault whose halves are not both known. A higher cost traps the search; the final
# answer is accepted only if no such fault is left.
BROKEN = 1


class _Count:
    """Cost of a labelling: broken rules first, then distinct partial faults."""

    def __init__(self, keys, touch, side):
        self.known = set(keys)
        self.broken = 0
        self.keys, self.touch, self.side = keys, touch, side.copy()
        self.seen = ({}, {})
        self.parts = [None] * len(keys)
        self.bad = [False] * len(keys)
        self.total = 0
        for i in range(len(keys)):
            self._add(i)

    def _add(self, i):
        d, l = self.keys[i]
        s = self.side
        # the observables travel with sector 0
        a = (frozenset(x for x in d if s[x] == 0), l)
        b = frozenset(x for x in d if s[x] == 1)
        bad = bool(a[0] and b and not (a in self.known and (b, 0) in self.known))
        self.parts[i] = (a, b)
        self.bad[i] = bad
        self.broken += bad
        self.total += BROKEN * bad
        for seen, k in zip(self.seen, (a, b)):
            n = seen.get(k, 0)
            seen[k] = n + 1
            self.total += n == 0

    def _remove(self, i):
        self.broken -= self.bad[i]
        self.total -= BROKEN * self.bad[i]
        for seen, k in zip(self.seen, self.parts[i]):
            seen[k] -= 1
            if not seen[k]:
                del seen[k]
                self.total -= 1

    def flip(self, xs):
        hit = set().union(*(self.touch[x] for x in xs))
        for i in hit:
            self._remove(i)
        for x in xs:
            self.side[x] ^= 1
        for i in hit:
            self._add(i)
        return self.total


def _descend(count, groups, rounds=30):
    best = count.total
    for _ in range(rounds):
        start = best
        for g in groups:
            now = count.flip(g)
            if now < best:
                best = now
            else:
                count.flip(g)
        if best == start:
            break
    return best


def _settle(count, moves, pairs):
    while moves:
        before = count.total
        _descend(count, moves)
        if _descend(count, pairs) == before:
            break


def _groups(keys, n):
    """Detectors tied together by faults that are no combination of two others."""
    known = set(keys)
    by = [[] for _ in range(n)]
    for d, l in keys:
        for x in d:
            by[x].append((d, l))
    par = list(range(n))

    def find(x):
        while par[x] != x:
            par[x] = par[par[x]]
            x = par[x]
        return x

    for d, l in keys:
        if len(d) > 1:
            x0 = min(d)
            if not any(e < d and (d - e, l ^ m) in known for e, m in by[x0]):
                for x in d:
                    par[find(x)] = find(x0)
    out = {}
    for x in range(n):
        out.setdefault(find(x), []).append(x)
    return sorted(out.values(), key=len, reverse=True)


def split(dem, seed=0):
    """Return (mask of the sector that carries the observables, info), or (None, info)."""
    F = faults(dem)
    n = dem.num_detectors
    keys = [k for k in F if k[0]]
    touch = [[] for _ in range(n)]
    for i, (d, _) in enumerate(keys):
        for x in d:
            touch[x].append(i)
    groups = _groups(keys, n)
    where = np.empty(n, int)
    for i, g in enumerate(groups):
        where[g] = i
    # Large groups touch much of the model, so moving them is slow. The largest one stays put, and
    # the two largest are tried on every side that matters.
    reach = [sum(len(touch[x]) for x in g) for g in groups]
    small = [i for i in range(1, len(groups)) if n <= 150 or reach[i] < 0.1 * sum(reach)]
    movable = set(small)
    moves = [groups[i] for i in small]
    pairs = {frozenset(where[x] for x in d) for d, _ in keys}
    pairs = [[x for i in p for x in groups[i]] for p in pairs if len(p) == 2 and p <= movable]
    rng = np.random.default_rng(seed)
    starts = []
    for one, two in ((0, 1), (1, 0), (0, 0)):  # the observables go with sector 0
        for k in range(1 + (6 if n <= 150 else 1) * bool(small)):
            s = np.ones(len(groups), int) if k == 0 else rng.integers(0, 2, len(groups))
            s[0] = one
            if len(groups) > 1:
                s[1] = two
            starts.append(s)
    best = None
    for s in starts:
        c = _Count(keys, touch, s[where])
        _settle(c, moves, pairs)
        if best is None or c.total < best.total:
            best = c
        if moves:
            # one-by-one moves cannot undo a start that has all small groups on the wrong side
            c = _Count(keys, touch, best.side)
            c.flip([x for g in moves for x in g])
            _settle(c, moves, pairs)
            if c.total < best.total:
                best = c
    side = best.side
    # the sector without observables must never flip one on its own
    carries = [any(l and d and all(side[x] == s for x in d) for d, l in keys) for s in (0, 1)]
    if carries == [False, True]:
        side = side ^ 1
        carries = [True, False]
    info = dict(detectors=n, faults=len(keys), partial_faults=best.total - BROKEN * best.broken, broken=best.broken, groups=len(groups),
                sizes=[int((side == 0).sum()), int((side == 1).sum())])
    ok = sum(carries) == 1 or not any(carries)
    if not ok or best.broken or min(info["sizes"]) == 0:
        return None, info
    return side == 0, info
