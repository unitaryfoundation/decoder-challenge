"""Memory circuits for the Y-fixed subsystem toric code [[3 L^2, 2, L]] (codes.y_fixed_subsystem), one bare ancilla a check.

memory(L, rounds, basis, p): every data qubit is prepared and measured in `basis` (X or Z), with noise. The logical
operators are the products of `basis` over v and h of row 0 (observable 0) and over v and w of column 0 (observable 1):
the same supports in both bases, and the two of one basis anticommute crosswise with those of the other.

Noise is the board's uniform recipe: a flip after each reset and before each measurement, two-qubit depolarizing after
each gate, one-qubit depolarizing on every idle live qubit in each layer, all at rate p.

A round is one reset layer, DEPTH gate layers and one measurement layer. Each check is measured triangle by triangle, so
a fault on its ancilla leaves at most one X and one Z data error, up to the code's gauge operators.
"""
import stim

# A gate of face (i, j): (check, Pauli, corner's or edge's offset, kind). Order as in codes.y_fixed_subsystem.
TRI = {"UL": [(0, 0, "v"), (0, 0, "h"), (0, 0, "w")], "LR": [(1, 1, "v"), (1, 0, "h"), (0, 1, "w")],
       "UR": [(0, 1, "v"), (0, 0, "h"), (0, 1, "w")], "LL": [(1, 0, "v"), (1, 0, "h"), (0, 0, "w")]}
GATES = {
    "SX": [("X", q) for q in TRI["UL"]] + [("X", q) for q in TRI["LR"]],
    "SZ": [("Z", q) for q in TRI["UR"]] + [("Z", q) for q in TRI["LL"]],
    "Y": [("X", TRI["UL"][0]), ("X", TRI["UL"][2]), ("Y", TRI["UL"][1]), ("Z", TRI["UR"][0]), ("Z", TRI["UR"][2])],
}
# {check: the layer of each of its GATES}. Of the 196 triangle-by-triangle schedules of depth 7 (there is none of depth 6),
# the one whose L = 3, two-round models have the fewest mechanisms, ties broken by the smallest tuple (schedules.py pick).
SCHEDULE = {"SX": (1, 2, 3, 6, 5, 4), "SZ": (3, 4, 5, 0, 1, 2), "Y": (2, 0, 3, 4, 6)}


def data(L, i, j, kind):
    return 3 * (i % L * L + j % L) + "vhw".index(kind)


def memory(L, rounds, basis, p, schedule=None, pure_only=False):
    """pure_only: keep only the detectors of the checks of type `basis`, for the distance proof."""
    sched = schedule or SCHEDULE
    depth = 1 + max(max(s) for s in sched.values())
    F, n = L * L, 3 * L * L
    anc = {c: [n + F * k + f for f in range(F)] for k, c in enumerate(GATES)}
    alla = [a for c in GATES for a in anc[c]]
    layers = []
    for t in range(depth):
        g = {"X": [], "Y": [], "Z": []}
        for c, gates in GATES.items():
            for (pauli, (di, dj, kind)), s in zip(gates, sched[c]):
                if s == t:
                    for f in range(F):
                        g[pauli] += [anc[c][f], data(L, f // L + di, f % L + dj, kind)]
        used = [q for v in g.values() for q in v]
        assert len(set(used)) == len(used), "a qubit is used twice in a layer"
        layers.append((g, sorted(set(range(n + 3 * F)) - set(used))))
    flip = "X_ERROR" if basis == "Z" else "Z_ERROR"
    c = stim.Circuit()
    c.append("R" if basis == "Z" else "RX", range(n))
    c.append(flip, range(n), p)
    m = 3 * F
    pure = {"X": "SX", "Z": "SZ"}[basis]
    support = lambda f: [data(L, f // L + di, f % L + dj, kind) for _, (di, dj, kind) in GATES[pure]]
    for r in range(rounds):
        c.append("TICK")
        c.append("RX", alla)
        c.append("Z_ERROR", alla, p)
        c.append("DEPOLARIZE1", range(n), p)
        for g, idle in layers:
            c.append("TICK")
            for pauli, t in g.items():
                if t:
                    c.append("C" + pauli, t)
                    c.append("DEPOLARIZE2", t, p)
            if idle:
                c.append("DEPOLARIZE1", idle, p)
        c.append("TICK")
        c.append("MX", alla, p)
        c.append("DEPOLARIZE1", range(n), p)
        for k, chk in enumerate(GATES):
            if (pure_only or r == 0) and chk != pure:
                continue
            for f in range(F):
                rec = k * F + f - m
                c.append("DETECTOR", [stim.target_rec(rec)] + ([stim.target_rec(rec - m)] if r else []))
    c.append("TICK")
    c.append("M" if basis == "Z" else "MX", range(n), p)
    k = list(GATES).index(pure)
    for f in range(F):
        c.append("DETECTOR", [stim.target_rec(q - n) for q in support(f)] + [stim.target_rec(k * F + f - m - n)])
    c.append("OBSERVABLE_INCLUDE", [stim.target_rec(data(L, 0, j, x) - n) for j in range(L) for x in "vh"], 0)
    c.append("OBSERVABLE_INCLUDE", [stim.target_rec(data(L, i, 0, x) - n) for i in range(L) for x in "vw"], 1)
    return c


def distance_bound(circuit_pure):
    """(d, exact): the circuit distance as seen by the pure checks alone, a lower bound on the full circuit's.

    Dropping detectors can only lower the distance. If every mechanism flips at most two of those left, a shortest
    path finds the true minimum; otherwise exact is False and the number is only an upper bound for this projection."""
    dem = circuit_pure.detector_error_model()
    arity = max(sum(t.is_relative_detector_id() for t in e.targets_copy()) for e in dem.flattened() if e.type == "error")
    return len(dem.shortest_graphlike_error(ignore_ungraphlike_errors=arity > 2)), arity <= 2
