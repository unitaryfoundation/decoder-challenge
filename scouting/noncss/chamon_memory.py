"""Memory circuits for Chamon's code on a 2a x 2b x 2c torus, one bare ancilla a check, six gate layers a round.

Qubits sit on the even sites, checks on the odd ones: X on the two x neighbours, Y on the y ones, Z on the z ones.
Every check applies its six gates in the same ORDER of directions. The data are prepared and measured in one basis,
X or Z, with noise. That fixes the products of checks whose other two Paulis cancel; the first and last layer of
detectors are a light generating set of them, relations between checks included. Noise as in memory.py.
"""
import functools
import itertools

import stim

from codes import chamon
from screen import parity, reduce_rows

DIRS = {"+x": (0, 1), "-x": (0, -1), "+y": (1, 1), "-y": (1, -1), "+z": (2, 1), "-z": (2, -1)}
ORDER = ("+x", "+y", "+z", "-z", "-y", "-x")


def sites(D):
    s = list(itertools.product(*map(range, D)))
    return [v for v in s if sum(v) % 2 == 0], [v for v in s if sum(v) % 2]


def step(v, d, D, sign=1):
    ax, s = DIRS[d]
    return tuple((x + sign * s * (i == ax)) % D[i] for i, x in enumerate(v))


def valid(order):
    """Whether interleaving by this order still measures the checks: checks at s and s + d - e meet at s + d and s - e."""
    t = {d: i for i, d in enumerate(order)}
    neg = lambda d: ("-" if d[0] == "+" else "+") + d[1]
    return all((t[d] < t[e]) == (t[neg(e)] < t[neg(d)]) for d in DIRS for e in DIRS if d[1] != e[1])


@functools.lru_cache
def fixed_sets(abc, basis, every=False):
    """Light sets of checks whose product is of type `basis` alone (or the identity), a basis of all such sets.

    With t the indicator of the set, the condition at each qubit is that the other two Paulis cancel or multiply to
    `basis`: t(q+u) + t(q-u) = t(q+v) + t(q-v) for the other two axes u and v. It splits into planes. With `every`, all sets of the
    weights used instead of a basis: more detectors with the same span, and symmetric under every translation."""
    D = tuple(2 * x for x in abc)
    even, odd = sites(D)
    ax = "XYZ".index(basis)
    u, v = [i for i in range(3) if i != ax]
    out = []
    for h in range(D[ax]):
        plane = [s for s in odd if s[ax] == h]
        ix = {s: i for i, s in enumerate(plane)}
        eqs = []
        for q in (q for q in even if q[ax] == h):
            m = 0
            for w in (u, v):
                for sg in (1, -1):
                    m ^= 1 << ix[tuple((x + sg * (i == w)) % D[i] for i, x in enumerate(q))]
            eqs.append(m)
        piv = reduce_rows(eqs)
        free = [i for i in range(len(plane)) if i + 1 not in piv]
        sols = []
        for f in free:  # back substitution, one free variable at a time
            t = 1 << f
            for b in sorted(piv):
                if parity(piv[b] & t):
                    t ^= 1 << b - 1
            sols.append(t)
        assert all(not parity(e & t) for e in eqs for t in sols)
        span = [0]
        for t in sols:
            span += [a ^ t for a in span]
        chosen, rows = [], []
        for t in sorted(span[1:], key=lambda t: (t.bit_count(), t)):
            if len(reduce_rows([*rows, t])) > len(rows):
                rows.append(t)
                chosen.append(t)
        if every:
            chosen = [t for t in span[1:] if t.bit_count() in {x.bit_count() for x in chosen}]
        out += [tuple(odd.index(plane[i]) for i in range(len(plane)) if t >> i & 1) for t in chosen]
    return out


@functools.lru_cache
def logicals(abc, basis):
    """The k fixed logical operators, as qubit masks, reduced to a light basis (deterministic)."""
    code = chamon(*abc)
    P = ["XZY".index(basis)] * code.n
    allv, stab = code.fixed(P)
    rows = list(reduce_rows(stab).values())
    out = []
    for v in sorted(allv, key=lambda v: (v.bit_count(), v)):
        if len(reduce_rows([*rows, v])) > len(rows):
            rows.append(v)
            better = True
            while better:  # lighten by the fixed stabilizers
                w = min((v ^ s for s in stab), key=lambda x: (x.bit_count(), x))
                better = w.bit_count() < v.bit_count()
                v = w if better else v
            out.append(v)
    assert len(out) == code.k
    return out


def memory(abc, rounds, basis, p, order=ORDER, every=False):
    assert valid(order)
    D = tuple(2 * x for x in abc)
    even, odd = sites(D)
    n, m = len(even), len(odd)
    ix = {s: i for i, s in enumerate(even)}
    anc = range(n, n + m)
    sets = fixed_sets(abc, basis, every)
    checks = chamon(*abc).checks
    c = stim.Circuit()
    c.append("R" if basis == "Z" else "RX", range(n))
    c.append("X_ERROR" if basis == "Z" else "Z_ERROR", range(n), p)
    rec = stim.target_rec
    for r in range(rounds):
        c.append("TICK")
        c.append("RX", anc)
        c.append("Z_ERROR", anc, p)
        c.append("DEPOLARIZE1", range(n), p)
        for d in order:
            c.append("TICK")
            t = [q for f, s in enumerate(odd) for q in (n + f, ix[step(s, d, D)])]
            c.append("C" + d[1].upper(), t)
            c.append("DEPOLARIZE2", t, p)
        c.append("TICK")
        c.append("MX", anc, p)
        c.append("DEPOLARIZE1", range(n), p)
        if r == 0:
            for s in sets:
                c.append("DETECTOR", [rec(f - m) for f in s])
        else:
            for f in range(m):
                c.append("DETECTOR", [rec(f - m), rec(f - 2 * m)])
    c.append("TICK")
    c.append("M" if basis == "Z" else "MX", range(n), p)
    for s in sets:
        x = z = 0
        for f in s:
            x, z = x ^ checks[f][0], z ^ checks[f][1]
        assert (z if basis == "X" else x) == 0
        c.append("DETECTOR", [rec(q - n) for q in range(n) if (x | z) >> q & 1] + [rec(f - m - n) for f in s])
    for i, v in enumerate(logicals(abc, basis)):
        c.append("OBSERVABLE_INCLUDE", [rec(q - n) for q in range(n) if v >> q & 1], i)
    return c
