"""Can the [[36,6,6]] mirror code be prepared and read out with noisy single-qubit operations? python product_basis.py [seconds] [seed] [periodic]

Preparing or measuring every data qubit in its own X, Y or Z basis P fixes the stabilizers that are products of
the P_q (s independent ones) and always exactly k logical operators. Flips of the readout that no fixed stabilizer
sees but some fixed logical does have a smallest weight, d_ends: the experiment cannot have a larger fault distance,
whatever the circuit in between. A CSS code read in its Z basis has s = (number of independent Z checks) and d_ends = d_X.
This searches P for a large d_ends: hill climbing on s, then the exact d_ends up to weight 6.
With `periodic` it draws P constant on the cosets of a random subgroup of Z6 x Z6 of index 2 to 12 instead.
"""
import itertools
import random
import sys
import time

L, A, B = 6, [(1, 2), (4, 3), (4, 4)], [(2, 4), (3, 1), (4, 1)]  # as mirror_prototype.py builds it
n, k = L * L, 6
G = list(itertools.product(range(L), repeat=2))
ix = {g: i for i, g in enumerate(G)}
SX, SZ = [0] * n, [0] * n  # bit c of SX[q]: check c has an X part on qubit q
for c, (i, j) in enumerate(G):
    for a in A:
        SZ[ix[(a[0] + i) % L, (a[1] + j) % L]] ^= 1 << c
    for b in B:
        SX[ix[(b[0] - i) % L, (b[1] - j) % L]] ^= 1 << c
# row q of M for basis P_q: the checks that anticommute with P_q there
ROWS = [(SZ[q], SX[q], SX[q] ^ SZ[q]) for q in range(n)]  # P_q = X, Z, Y


def rank(rows):
    piv = []
    for x in rows:
        for y in piv:
            x = min(x, x ^ y)
        if x:
            piv.append(x)
    return len(piv)


def kernel(rows):
    """Subsets v (bit masks over the rows) whose rows sum to zero."""
    piv, out = [], []
    for i, x in enumerate(rows):
        t = 1 << i
        for y, u in piv:
            if x ^ y < x:
                x, t = x ^ y, t ^ u
        if x:
            piv.append((x, t))
        else:
            out.append(t)
    return out


CHECKS = [(sum(((SX[q] >> c) & 1) << q for q in range(n)), sum(((SZ[q] >> c) & 1) << q for q in range(n))) for c in range(n)]


def fixed(P):
    """(basis of all fixed operators, basis of the fixed stabilizers), as qubit subsets."""
    allv = kernel([ROWS[q][P[q]] for q in range(n)])
    # stabilizers that agree with P on every qubit: combinations of checks with no component off P
    off = [sum((((x >> q & 1), (z >> q & 1), (x >> q & 1) ^ (z >> q & 1))[{0: 1, 1: 0, 2: 2}[P[q]]]) << q for q in range(n)) for x, z in CHECKS]
    stab = []
    for comb in kernel(off):
        x = z = 0
        for c in range(n):
            if comb >> c & 1:
                x, z = x ^ CHECKS[c][0], z ^ CHECKS[c][1]
        stab.append(x | z)
    return allv, [v for v in stab if v]


def d_ends(P, top=6):
    allv, stab = fixed(P)
    syn = [(sum((v >> q & 1) << i for i, v in enumerate(stab)), sum((v >> q & 1) << i for i, v in enumerate(allv))) for q in range(n)]
    half = [{(0, 0)}]
    for w in range(1, 4):  # (syndrome, full) of every set of w flips
        s = set()
        for c in itertools.combinations(syn, w):
            a = b = 0
            for x, y in c:
                a, b = a ^ x, b ^ y
            s.add((a, b))
        half.append(s)
    for w in range(1, top + 1):
        i, j = w // 2, w - w // 2
        by = {}
        for a, b in half[i]:
            by.setdefault(a, set()).add(b)
        if any(by.get(a, set()) - {b} for a, b in half[j]):
            return w
    return top + 1


def cosets():
    """The coset label of every qubit, for each subgroup of index 2 to 12."""
    subs = set()
    for a, b in itertools.product(G, repeat=2):
        subs.add(frozenset(((i * a[0] + j * b[0]) % L, (i * a[1] + j * b[1]) % L) for i in range(L) for j in range(L)))
    for H in subs:
        if 2 <= n // len(H) <= 12:
            reps = [min(((g[0] + h[0]) % L, (g[1] + h[1]) % L) for h in H) for g in G]
            yield [sorted(set(reps)).index(x) for x in reps]


def periodic(budget, rg):
    lab, best, seen, t0 = sorted(cosets()), {}, set(), time.time()
    while time.time() - t0 < budget:
        c = rg.choice(lab)
        v = [rg.randrange(3) for _ in range(max(c) + 1)]
        P = tuple(v[x] for x in c)
        if P in seen:
            continue
        seen.add(P)
        s = n - k - rank([ROWS[q][P[q]] for q in range(n)])
        if s < 3:
            continue
        d = d_ends(P)
        if d > best.get(s, 0):
            best[s] = d
            print(f"s={s} d_ends={'>6' if d > 6 else d} {''.join('XZY'[a] for a in P)}", flush=True)
    print("subgroups", len(lab), "bases tried", len(seen), "best d_ends", max(best.values()))


if __name__ == "__main__":
    assert rank([x | z << n for x, z in CHECKS]) == n - k
    budget, rg = float(sys.argv[1]) if len(sys.argv) > 1 else 45, random.Random(int(sys.argv[2]) if len(sys.argv) > 2 else 0)
    if "periodic" in sys.argv:
        sys.exit(periodic(budget, rg))
    t0, best, seen, tries = time.time(), {}, set(), 0
    while time.time() - t0 < budget:
        P = [rg.randrange(3) for _ in range(n)]
        r = rank([ROWS[q][P[q]] for q in range(n)])
        for step in range(1500):
            Q = P[:]
            for q in rg.sample(range(n), rg.choice((1, 1, 2, 3))):
                Q[q] = rg.randrange(3)
            rq = rank([ROWS[q][Q[q]] for q in range(n)])
            if rq <= r or rg.random() < 0.02 * (1 - step / 1500):
                P, r = Q, rq
        tries += 1
        if tuple(P) in seen:
            continue
        seen.add(tuple(P))
        s, d = n - k - r, d_ends(P)
        assert len(fixed(P)[0]) == s + k
        if d > best.get(s, (0,))[0]:
            best[s] = (d, "".join("XZY"[a] for a in P))
            print(f"s={s} d_ends={'>6' if d > 6 else d} {best[s][1]}", flush=True)
    for a, name in enumerate(("all X", "all Z", "all Y")):
        print(name, "s =", n - k - rank([ROWS[q][a] for q in range(n)]), "d_ends =", d_ends([a] * n))
    print("climbs", tries, "most fixed stabilizers", max(best))
