"""Check the implementation against the paper's code-capacity figures for the Gross code (Section IV.2, Fig. 3):
fFTFM needs about 140 cycles on average at p = 0.06 and has LER about 3e-4 at p = 0.02."""
import sys, pathlib, time
import numpy as np, scipy.sparse as sp
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from ftfm import FTFM
l, m = 12, 6
S = lambda k: np.roll(np.eye(k, dtype=int), 1, axis=1)
x, y = np.kron(S(l), np.eye(m, dtype=int)), np.kron(np.eye(l, dtype=int), S(m))
P = np.linalg.matrix_power
A, B = (P(x, 3) + y + P(y, 2)) % 2, (P(y, 3) + x + P(x, 2)) % 2
HX, HZ = np.hstack([A, B]), np.hstack([B.T, A.T])
assert not (HX @ HZ.T % 2).any()
def rows(M):
    M = M.copy() % 2; r = 0; piv = []
    for c in range(M.shape[1]):
        q = np.flatnonzero(M[r:, c])
        if len(q):
            M[[r, r + q[0]]] = M[[r + q[0], r]]
            for i in np.flatnonzero(M[:, c]):
                if i != r: M[i] ^= M[r]
            piv.append(c); r += 1
            if r == len(M): break
    return M[:r], piv
R, piv = rows(HX)                       # kernel of HX, then the part outside the row space of HZ
free = [c for c in range(144) if c not in piv]
K = np.zeros((len(free), 144), int)
for i, c in enumerate(free):
    K[i, c] = 1; K[i, piv] = R[:, c]
RZ, pz = rows(HZ)
K2 = K.copy()
for r, c in zip(RZ, pz): K2[K2[:, c] == 1] ^= r
LZ, _ = rows(K2)
assert len(LZ) == 12 and not (HX @ LZ.T % 2).any()
rng = np.random.default_rng(5)
for p, nds, n in ((0.06, 0.75, 4000), (0.04, 0.625, 10000), (0.02, 0.425, 40000)):
    # X errors: HZ sees them, and the logical Z operators LZ judge the residual
    dec = FTFM(sp.csr_matrix(HZ), sp.csr_matrix(LZ), np.full(144, p), edge=(9, 1.5), marg=(9, 5), nds=nds, sat=2,
               cycles=700, attempts=1, stop=1)
    E = (rng.random((n, 144)) < p).astype(int); s = E @ HZ.T % 2
    ob = ((E @ LZ.T % 2).astype(np.uint64) << np.arange(12, dtype=np.uint64)).sum(1, dtype=np.uint64)
    f = cy = nc = 0; t = time.time()
    for i in range(n):
        c, o, _, _, tot, _ = dec.solutions(s[i]); cy += tot; nc += not len(c); f += not len(c) or o[0] != ob[i]
    print(f"p={p} LER {f/n:.2e} ({f}) not converged {nc} mean cycles {cy/n:.0f} [{time.time()-t:.0f}s]", flush=True)
