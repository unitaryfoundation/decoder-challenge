"""Exact screen of a stabilizer code for noisy single-qubit preparation and readout (issue #198).

Preparing and measuring data qubit q in the Pauli basis P_q fixes the stabilizers and logical operators that are
products of the P_q. An error E is a problem if it commutes with every fixed stabilizer and anticommutes with a
fixed logical operator; it needs one flip for each qubit where E is neither I nor P_q. d_ends(P) is the smallest
number of flips, and bounds the fault distance of the experiment, whatever the circuit in between.

Every problem flip set extends to a logical operator E of the code, so d_ends(P) >= t exactly when, for each
logical operator E, either E's class lies in the Lagrangian subspace Lam that P fixes, or E differs from P on at
least t qubits of its support. search() asks a SAT solver for such a P, adding the constraints of E as
counterexamples turn up. A model is checked exactly by d_ends; UNSAT is a proof that no P reaches t, because every
constraint is a necessary condition (of Lam only isotropy, and the classes P is seen to fix, are imposed).

A Pauli is a pair of bit masks (x, z). Bases are strings over XYZ.
"""
import itertools
import time

import numpy as np
import stim
from pysat.card import CardEnc, EncType
from pysat.solvers import Solver

PX, PZ, PY = 0, 1, 2
NAME = "XZY"


def parity(x):
    return x.bit_count() & 1


def anti(a, b):
    return parity(a[0] & b[1]) ^ parity(a[1] & b[0])


def mul(a, b):
    return a[0] ^ b[0], a[1] ^ b[1]


def reduce_rows(rows):
    """Echelon basis {leading bit: row} of integer rows."""
    piv = {}
    for x in rows:
        while x:
            h = x.bit_length()
            if h not in piv:
                piv[h] = x
                break
            x ^= piv[h]
    return piv


def kernel(rows):
    """Bit masks v over the rows, a basis of those whose rows sum to zero."""
    piv, out = {}, []
    for i, x in enumerate(rows):
        t = 1 << i
        while x:
            h = x.bit_length()
            if h not in piv:
                piv[h] = (x, t)
                break
            x, t = x ^ piv[h][0], t ^ piv[h][1]
        if not x:
            out.append(t)
    return out


class Code:
    def __init__(self, n, checks, perms=()):
        """checks: (x, z) masks. perms: qubit permutations that map the code to itself (generators of a group)."""
        self.n, self.checks = n, [c for c in checks if c != (0, 0)]
        assert not any(anti(a, b) for a, b in itertools.combinations(self.checks, 2)), "checks do not commute"
        T = stim.Tableau.from_stabilizers([self.pauli(c) for c in self.checks], allow_redundant=True, allow_underconstrained=True)
        self.r = len(reduce_rows([x | z << n for x, z in self.checks]))
        self.k = n - self.r
        un = lambda ps: tuple(sum(1 << int(i) for i in np.flatnonzero(v)) for v in ps.to_numpy())
        self.LX = [un(T.x_output(self.r + i)) for i in range(self.k)]
        self.LZ = [un(T.z_output(self.r + i)) for i in range(self.k)]
        self.logicals = self.LX + self.LZ
        self.perms = self._group(perms)

    def pauli(self, c):
        return stim.PauliString("".join("_XZY"[(c[0] >> q & 1) | (c[1] >> q & 1) << 1] for q in range(self.n)))

    def _group(self, gens):
        seen = {tuple(range(self.n))}
        todo = list(seen)
        while todo:
            g = todo.pop()
            for h in gens:
                c = tuple(h[i] for i in g)
                if c not in seen:
                    seen.add(c)
                    todo.append(c)
        S = reduce_rows([x | z << self.n for x, z in self.checks])
        for h in gens:  # each one must preserve the stabilizer group
            for c in self.checks:
                y = self.move(c, h)
                assert len(reduce_rows([*S.values(), y[0] | y[1] << self.n])) == self.r
        return sorted(seen)

    def move(self, e, g):
        return tuple(sum(1 << g[q] for q in range(self.n) if v >> q & 1) for v in e)

    def cls(self, e):
        """The logical class of e in N(S), as a mask over the 2k logicals it anticommutes with."""
        return sum(anti(e, l) << i for i, l in enumerate(self.logicals))

    def cls_anti(self, a, b):
        m = (1 << self.k) - 1
        return parity((a & m) & (b >> self.k)) ^ parity((a >> self.k) & (b & m))

    def syndrome(self, e):
        return sum(anti(e, c) << i for i, c in enumerate(self.checks))

    # -- a product basis ------------------------------------------------------------------------------------
    def single(self, q, p):
        return ((1 << q) if p != PZ else 0, (1 << q) if p != PX else 0)

    def fixed(self, P):
        """(fixed logical and stabilizer operators, fixed stabilizers), each a basis of qubit masks."""
        allv = kernel([self.syndrome(self.single(q, P[q])) for q in range(self.n)])
        ops = [self.prod(v, P) for v in allv]
        stab = []
        for comb in kernel([self.cls(o) for o in ops]):
            v = 0
            for i, a in enumerate(allv):
                if comb >> i & 1:
                    v ^= a
            stab.append(v)
        assert len(allv) == len(stab) + self.k
        return allv, stab

    def prod(self, v, P):
        e = (0, 0)
        for q in range(self.n):
            if v >> q & 1:
                e = mul(e, self.single(q, P[q]))
        return e

    def flips(self, P, top):
        """(w, the flip sets of the smallest weight w <= top that change a fixed logical unseen), or (top + 1, [])."""
        allv, stab = self.fixed(P)
        syn = [(sum((v >> q & 1) << i for i, v in enumerate(stab)), sum((v >> q & 1) << i for i, v in enumerate(allv))) for q in range(self.n)]
        half = [{(0, 0): 0}]
        for w in range(1, top + 1):
            i, j = w // 2, w - w // 2
            if j == len(half):
                new = {}
                for c in itertools.combinations(range(self.n), j):
                    a = b = 0
                    for q in c:
                        a ^= syn[q][0]
                        b ^= syn[q][1]
                    new.setdefault((a, b), sum(1 << q for q in c))
                half.append(new)
            by = {}
            for (a, b), F in half[i].items():
                by.setdefault(a, {})[b] = F
            out = [F ^ F2 for (a, b), F in half[j].items() for b2, F2 in by.get(a, {}).items() if b2 != b]
            if out:
                return w, out
        return top + 1, []

    def lift(self, F, P, rng=None, tries=20):
        """A light logical operator that differs from P exactly on F: solve for a P-type factor that fixes the syndrome."""
        off = [(p + 1) % 3 for p in P]
        rows = [self.syndrome(self.single(q, P[q])) for q in range(self.n)]
        base = self.prod(F, off)
        target, best = self.syndrome(base), None
        for _ in range(tries):
            order = list(range(self.n))
            if rng:
                rng.shuffle(order)
            order.sort(key=lambda q: not F >> q & 1)  # factors inside F are free: they do not add weight
            piv = {}
            for q in order:
                x, t = rows[q], 1 << q
                while x:
                    h = x.bit_length()
                    if h not in piv:
                        piv[h] = (x, t)
                        break
                    x, t = x ^ piv[h][0], t ^ piv[h][1]
            x, t = target, 0
            while x:
                h = x.bit_length()
                x, t = x ^ piv[h][0], t ^ piv[h][1]
            e = mul(base, self.prod(t, P))
            if best is None or (e[0] | e[1]).bit_count() < (best[0] | best[1]).bit_count():
                best = e
        assert self.syndrome(best) == 0
        return best

    def distance(self, top=12):
        """The exact code distance by SAT (None if above top)."""
        for w in range(1, top + 1):
            if self.light_logicals(w, 1):
                return w
        return None

    def light_logicals(self, w, limit, budget=1e9):
        """Up to `limit` logical operators of weight at most w (all of them if fewer are returned in time)."""
        n, t0 = self.n, time.time()
        top = [3 * n]
        X, Z, W = (lambda q: 1 + q), (lambda q: 1 + n + q), (lambda q: 1 + 2 * n + q)
        with Solver(name="cadical153") as s:
            def xor(lits, val):
                """Tseitin chain of a parity constraint (val None: return the parity's literal)."""
                acc = lits[0]
                for l in lits[1:]:
                    top[0] += 1
                    o = top[0]
                    for c in ((-acc, -l, -o), (acc, l, -o), (acc, -l, o), (-acc, l, o)):
                        s.add_clause(c)
                    acc = o
                if val is None:
                    return acc
                s.add_clause([acc if val else -acc])
            sup = lambda e: [Z(q) for q in range(n) if e[0] >> q & 1] + [X(q) for q in range(n) if e[1] >> q & 1]
            for c in self.checks:
                xor(sup(c), 0)
            s.add_clause([xor(sup(l), None) for l in self.logicals])
            for q in range(n):
                s.add_clause([-X(q), W(q)])
                s.add_clause([-Z(q), W(q)])
                s.add_clause([-W(q), X(q), Z(q)])
            for c in CardEnc.atmost([W(q) for q in range(n)], w, top_id=top[0], encoding=EncType.seqcounter).clauses:
                s.add_clause(c)
            out, seen = [], set()
            while len(out) < limit and time.time() - t0 < budget and s.solve():
                m = s.get_model()
                e = (sum(1 << q for q in range(n) if m[X(q) - 1] > 0), sum(1 << q for q in range(n) if m[Z(q) - 1] > 0))
                for g in self.perms:
                    f = self.move(e, g)
                    if f not in seen:
                        seen.add(f)
                        out.append(f)
                        s.add_clause([-X(q) if f[0] >> q & 1 else X(q) for q in range(n)] + [-Z(q) if f[1] >> q & 1 else Z(q) for q in range(n)])
            return out


def search(code, t, budget=600, seed=0, avoid=None, seeds=(), log=None):
    """A basis P with d_ends(P) >= t, as (P, None); or (None, "none exists") if proven, (None, "timeout") if not.

    avoid: another basis P0. The logical operators P fixes must then share no class with those of P0, so that the
    two experiments between them test every logical operator. seeds: logical operators to start the constraints from.
    """
    import random
    rng, t0, n = random.Random(seed), time.time(), code.n
    var = lambda q, p: 1 + 3 * q + p
    top, esc, seen, real = [3 * n], {}, set(), set()
    solver = Solver(name="cadical153")
    for q in range(n):
        solver.add_clause([var(q, p) for p in range(3)])
        for a, b in itertools.combinations(range(3), 2):
            solver.add_clause([-var(q, a), -var(q, b)])
    banned = set()
    if avoid is not None:
        ops = [code.cls(code.prod(v, avoid)) for v in code.fixed(avoid)[0]]
        span = {0}
        for c in ops:
            span |= {a ^ c for a in span}
        banned = span - {0}

    def escape(c):
        if c not in esc:
            top[0] += 1
            for d, v in esc.items():
                if code.cls_anti(c, d):
                    solver.add_clause([-v, -top[0]])
            esc[c] = top[0]
            if c in banned:
                solver.add_clause([-top[0]])
        return esc[c]

    def add(e):
        if e in seen:
            return
        seen.add(e)
        v = escape(code.cls(e))
        lits = [-var(q, {1: PX, 2: PZ, 3: PY}[(e[0] >> q & 1) | (e[1] >> q & 1) << 1]) for q in range(n) if (e[0] | e[1]) >> q & 1]
        if len(lits) <= t:
            for l in lits if len(lits) == t else [None]:
                solver.add_clause([v] + ([l] if l else []))
            return
        enc = CardEnc.atleast(lits, t, top_id=top[0], encoding=EncType.seqcounter)
        top[0] = max(top[0], enc.nv)
        for c in enc.clauses:
            solver.add_clause([v, *c])

    def realize(M):
        """If P agrees with the logical operator M everywhere, M's class is in Lam."""
        if M not in real:
            real.add(M)
            v = escape(code.cls(M))
            solver.add_clause([v] + [-var(q, {1: PX, 2: PZ, 3: PY}[(M[0] >> q & 1) | (M[1] >> q & 1) << 1]) for q in range(n) if (M[0] | M[1]) >> q & 1])

    perms = code.perms
    for e in seeds:
        add(e)
    rounds = 0
    while solver.solve():
        if time.time() - t0 > budget:
            return None, f"timeout after {rounds} candidates, {len(seen)} constraints"
        rounds += 1
        m = solver.get_model()
        P = [next(p for p in range(3) if m[var(q, p) - 1] > 0) for q in range(n)]
        w, sets = code.flips(P, t - 1)
        if w >= t:
            bad = [e for v in _span([v for v in code.fixed(P)[0]], 14) if code.cls(e := code.prod(v, P)) in banned] if banned else []
            if not bad:
                return "".join(NAME[p] for p in P), None
            for e in bad[:50]:
                solver.add_clause([-var(q, P[q]) for q in range(n) if (e[0] | e[1]) >> q & 1])
            continue
        rng.shuffle(sets)
        basis = code.fixed(P)[0]
        fixed = sorted({*_span(basis, 12), *basis}, key=int.bit_count)  # the whole basis, so some element sees each F
        for F in sets[:6]:
            e = code.lift(F, P, rng)
            # the lightest fixed logical that e flips: it rules out the solver's claim that e is itself fixed
            M = code.prod(next(v for v in fixed if parity(v & F)), P)
            for g in perms:
                realize(code.move(M, g))
            for g in perms:
                add(code.move(e, g))
        if log and rounds % 50 == 0:
            log(f"  t={t} {rounds} candidates {len(seen)} constraints {time.time() - t0:.0f} s")
    return None, f"none exists (proof: {rounds} candidates, {len(seen)} constraints, {time.time() - t0:.0f} s)"


def _span(vs, most):
    out = [0]
    for v in vs[:most]:
        out += [a ^ v for a in out]
    return out[1:]


def d_ends(code, basis, top=9):
    return code.flips([NAME.index(c) for c in basis], top)[0]
