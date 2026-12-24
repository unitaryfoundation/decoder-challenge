"""The codes screened for issue #198, each a function that returns a screen.Code."""
import itertools

from screen import Code


def group(orders):
    G = list(itertools.product(*map(range, orders)))
    return G, {g: i for i, g in enumerate(G)}


def shifts(orders):
    G, ix = group(orders)
    e = [tuple(int(i == j) for j in range(len(orders))) for i in range(len(orders))]
    return [tuple(ix[tuple((a + b) % m for a, b, m in zip(g, s, orders))] for g in G) for s in e]


def mirror(orders, A, B):
    """Khesin and Lu, arXiv:2603.05496: check g is Z on A + g and X on B - g. Written from the definition."""
    G, ix = group(orders)
    at = lambda a, g, s: ix[tuple((x + s * y) % m for x, y, m in zip(a, g, orders))]
    checks = []
    for g in G:
        x = z = 0
        for a in A:
            z ^= 1 << at(a, g, 1)
        for b in B:
            x ^= 1 << at(b, g, -1)
        checks.append((x, z))
    # g -> g + s maps check g to Z on A + g + s, X on B - g + s: a symmetry of the code only if 2s = 0
    perms = [p for s in G if any(s) and all(2 * y % m == 0 for y, m in zip(s, orders))
             for p in [tuple(ix[tuple((a + b) % m for a, b, m in zip(g, s, orders))] for g in G)]]
    return Code(len(G), checks, perms)


def cyclic(orders, X, Z):
    """Translation-invariant code: check g is X on X + g and Z on Z + g."""
    G, ix = group(orders)
    at = lambda a, g: ix[tuple((x + y) % m for x, y, m in zip(a, g, orders))]
    checks = []
    for g in G:
        x = z = 0
        for a in X:
            x ^= 1 << at(a, g)
        for a in Z:
            z ^= 1 << at(a, g)
        checks.append((x, z))
    return Code(len(G), checks, shifts(orders))


CODES = {
    "mirror [[36,6,6]] fig. 1": lambda: mirror((6, 6), [(1, 2), (4, 3), (4, 4)], [(2, 4), (3, 1), (4, 1)]),
    "mirror [[36,6,6]] table": lambda: mirror((2, 2, 3, 3), [(0, 0, 0, 0), (0, 1, 0, 1), (1, 0, 0, 2)], [(0, 0, 0, 0), (0, 1, 1, 0), (1, 1, 2, 0)]),
    "mirror [[48,8,6]]": lambda: mirror((2, 2, 2, 2, 3), [(0, 0, 0, 0, 0), (0, 0, 0, 1, 1), (0, 0, 1, 0, 2)], [(0, 0, 1, 1, 0), (0, 1, 0, 0, 1), (1, 0, 0, 0, 2)]),
    "mirror [[36,3,7]]": lambda: mirror((4, 9), [(0, 0), (0, 1)], [(0, 0), (1, 1), (2, 3), (3, 2)]),
    "mirror [[60,4,10]]": lambda: mirror((2, 2, 3, 5), [(0, 0, 0, 0), (0, 0, 1, 0), (0, 0, 2, 1)], [(0, 1, 0, 0), (1, 0, 1, 1), (1, 1, 2, 2)]),
    "mirror [[85,8,9]]": lambda: mirror((5, 17), [(0, 0), (0, 1), (1, 9)], [(0, 0), (0, 4), (1, 2)]),
    # XZZX on the torus Z[i]/(a + bi), a^2 + b^2 odd: the checkerboard cannot be 2-coloured, so it is not CSS
    "twisted toric [[5,1,3]]": lambda: cyclic((5,), [(0,), (3,)], [(1,), (2,)]),
    "twisted toric [[13,1,5]]": lambda: cyclic((13,), [(0,), (6,)], [(1,), (5,)]),
    "twisted toric [[25,1,7]]": lambda: cyclic((25,), [(0,), (8,)], [(1,), (7,)]),
}


def y_fixed_subsystem(L):
    """The subsystem surface code with 3-body gauge operators (Bravyi, Duclos-Cianci, Poulin, Suchara, arXiv:1207.1443)
    on an L x L torus, every gauge qubit fixed in its Y basis.

    Face (i, j) has corners UL (i, j), UR (i, j+1), LL (i+1, j), LR (i+1, j+1). Qubits: v (vertex), h (edge to the
    right of a vertex) and w (edge below it). Gauge operators of a face: X on the triangles at UL and LR, Z on those
    at UR and LL. Checks of a face: both X triangles (weight 6), both Z triangles (weight 6), and the product of the
    UL X triangle and the UR Z triangle, X X Y Z Z.
    Returns (code, faces), a face being its four triangles as qubit lists [corner, horizontal edge, vertical edge].
    """
    v = lambda i, j: 3 * (i % L * L + j % L)
    h, w = (lambda i, j: v(i, j) + 1), (lambda i, j: v(i, j) + 2)
    faces, checks = [], []
    mask = lambda t: sum(1 << q for q in t)
    for i in range(L):
        for j in range(L):
            f = {"UL": [v(i, j), h(i, j), w(i, j)], "LR": [v(i + 1, j + 1), h(i + 1, j), w(i, j + 1)],
                 "UR": [v(i, j + 1), h(i, j), w(i, j + 1)], "LL": [v(i + 1, j), h(i + 1, j), w(i, j)]}
            faces.append(f)
            checks += [(mask(f["UL"]) ^ mask(f["LR"]), 0), (0, mask(f["UR"]) ^ mask(f["LL"])), (mask(f["UL"]), mask(f["UR"]))]
    perms = [tuple(3 * ((q // 3 // L + di) % L * L + (q // 3 % L + dj) % L) + q % 3 for q in range(3 * L * L)) for di, dj in ((1, 0), (0, 1))]
    return Code(3 * L * L, checks, perms), faces


for _L in (3, 4, 5, 6):
    CODES[f"Y-fixed subsystem toric [[{3 * _L * _L},2,{_L}]]"] = lambda L=_L: y_fixed_subsystem(L)[0]


def xyz2_torus(L, M):
    """The XYZ^2 hexagonal code (Srivastava, Kockum, Granath, arXiv:2112.06036) on an L x M torus: XX on one link type
    of the honeycomb, and on each hexagon the Pauli of the link that leaves it, X Y Z X Y Z."""
    A = lambda i, j: 2 * (i % L * M + j % M)
    B = lambda i, j: A(i, j) + 1
    P = {"X": (1, 0), "Z": (0, 1), "Y": (1, 1)}
    checks = []
    for i in range(L):
        for j in range(M):
            checks.append(((1 << A(i, j)) | (1 << B(i, j)), 0))
            x = z = 0
            for q, p in ((A(i, j), "Y"), (B(i, j), "Z"), (A(i + 1, j), "X"), (B(i + 1, j - 1), "Y"), (A(i + 1, j - 1), "Z"), (B(i, j - 1), "X")):
                x, z = x ^ P[p][0] << q, z ^ P[p][1] << q
            checks.append((x, z))
    perms = [tuple(2 * ((q // 2 // M + a) % L * M + (q // 2 % M + b) % M) + q % 2 for q in range(2 * L * M)) for a, b in ((1, 0), (0, 1))]
    return Code(2 * L * M, checks, perms)


def chamon(a, b, c):
    """Chamon's code (Bravyi, Leemhuis, Terhal, arXiv:1006.4871) on a 2a x 2b x 2c torus: qubits on the even sites, and on
    each odd site X on its two x neighbours, Y on the y ones, Z on the z ones."""
    D = (2 * a, 2 * b, 2 * c)
    even = [s for s in itertools.product(*map(range, D)) if sum(s) % 2 == 0]
    ix = {s: i for i, s in enumerate(even)}
    checks = []
    for s in itertools.product(*map(range, D)):
        if sum(s) % 2:
            x = z = 0
            for ax, (px, pz) in enumerate(((1, 0), (1, 1), (0, 1))):
                for sg in (1, -1):
                    q = ix[tuple((v + sg * (i == ax)) % D[i] for i, v in enumerate(s))]
                    x, z = x ^ px << q, z ^ pz << q
            checks.append((x, z))
    perms = [tuple(ix[tuple((v + t) % m for v, t, m in zip(s, g, D))] for s in even) for g in ((1, 1, 0), (0, 1, 1), (2, 0, 0))]
    return Code(len(even), checks, perms)


for _s in ((3, 3), (4, 4), (4, 5), (5, 5)):
    CODES["XYZ^2 torus %dx%d" % _s] = lambda s=_s: xyz2_torus(*s)
for _s in ((1, 2, 3), (2, 2, 2), (1, 3, 4), (2, 2, 3), (2, 3, 3), (3, 3, 3)):
    CODES["Chamon %d,%d,%d" % _s] = lambda s=_s: chamon(*s)
