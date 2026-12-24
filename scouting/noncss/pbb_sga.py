"""Screen two 2026 families of non-CSS codes. python pbb_sga.py NAME|FILE.json [T] [seconds]

Perturbed bivariate bicycle codes (Cruz-Benito, Cross, Kremer, Faro, arXiv:2606.02418, Eq. 2 and Table 2) are built from
the paper. Symplectic group-algebra codes (Yu et al., arXiv:2612.29199) are read from a file of the authors' data
(github.com/BuchouQuantum/sga-qldpc-codes, codes/), which is not copied here: its licence is CC BY-NC 4.0.

Prints the parameters, then whether a basis with d_ends >= T exists (T is the distance by default), and a second one."""
import json
import pathlib
import re
import sys
import time

from screen import Code, d_ends, reduce_rows, search


def pbb(l, m, A, B, C, D):
    """Checks (A B | C D) and (0 0 | B^T A^T): a row is a group element g, and a term t puts a Pauli on qubit g t."""
    def terms(text):
        out = []
        for t in text.replace(" ", "").split("+"):
            e = {"x": 0, "y": 0}
            for v, k in re.findall(r"([xy])(\d*)", t):
                e[v] += int(k or 1)
            out.append((e["x"] % l, e["y"] % m))
        return out
    A, B, C, D = map(terms, (A, B, C, D))
    q = lambda block, i, j: block * l * m + i % l * m + j % m
    checks = []
    for i in range(l):
        for j in range(m):
            x = z = w = 0
            for block, (P, Q) in enumerate(((A, C), (B, D))):
                for a, b in P:
                    x ^= 1 << q(block, i + a, j + b)
                for a, b in Q:
                    z ^= 1 << q(block, i + a, j + b)
                for a, b in (B, A)[block]:
                    w ^= 1 << q(block, i - a, j - b)
            checks += [(x, z), (0, w)]
    shift = lambda di, dj: tuple(q(k // (l * m), k % (l * m) // m + di, k % m + dj) for k in range(2 * l * m))
    return Code(2 * l * m, checks, [shift(1, 0), shift(0, 1)])


PBB = {  # Table 2: (l, m, A, B, C, D), the distance the paper gives
    "pbb-36-4-6-w8": ((3, 6, "xy3+xy5+x2", "xy2+x2y2+x2y3", "y4", "y"), 6),
    "pbb-36-4-6-w7": ((6, 3, "y+x3y2+x4y", "x3y+x4+x4y", "y", "xy"), 6),
    "pbb-72-12-6": ((6, 6, "xy2+x4y3+x4y4", "1+xy5+x5y4", "xy3+x4y3", "xy5+x4y5"), 6),
    "pbb-108-8-10": ((9, 6, "y+y2+x3", "y3+x+x2", "x6y4", "x6"), 10),
    "pbb-144-12-12": ((12, 6, "y+y2+x3", "y3+x+x2", "y+x3y", "y3+x3y3"), 12),
}


def load(name):
    if name in PBB:
        args, d = PBB[name]
        return pbb(*args), d
    doc = json.loads(pathlib.Path(name).read_text())
    rows = [r if isinstance(r, str) else "".join(r) for r in doc["pauli_rows"]]
    checks = [(sum(1 << i for i, c in enumerate(r) if c in "XY"), sum(1 << i for i, c in enumerate(r) if c in "ZY")) for r in rows]
    rows, kept = [], []  # independent checks only: the file has no signs, and dependent rows would need them to agree
    for x, z in checks:
        if len(reduce_rows([*rows, x | z << doc["n"]])) > len(rows):
            rows.append(x | z << doc["n"])
            kept.append((x, z))
    return Code(doc["n"], kept), doc["d"]


if __name__ == "__main__":
    name, t0 = sys.argv[1], time.time()
    code, d = load(name)
    t, budget = int(sys.argv[2]) if len(sys.argv) > 2 else d, float(sys.argv[3]) if len(sys.argv) > 3 else 50
    weights = sorted({(x | z).bit_count() for x, z in code.checks})
    head = f"{pathlib.Path(name).stem} [[{code.n},{code.k},{d}]] weights {weights}: d_ends >= {t}: "
    P, why = search(code, t, budget, seeds=code.light_logicals(t, 3000, budget / 4))
    if P is None:
        print(head + why, flush=True)
    else:
        print(head + f"{P} (d_ends {d_ends(code, P)}), {time.time() - t0:.0f} s", flush=True)
        Q, why = search(code, t, budget, avoid=["XZY".index(c) for c in P])
        print(f"   second basis: {Q or why}" + (f" (d_ends {d_ends(code, Q)})" if Q else ""), flush=True)
