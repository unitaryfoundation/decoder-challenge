"""BP+LSD-0 followed by a class-likelihood vote over the logical classes.

1. Serial min-sum BP+LSD-0 (the bplsd0 baseline's settings) decodes the syndrome s into e0, which
   is in logical class o0 = L e0.
2. The mechanisms are ordered by BP's posterior log-likelihood ratio, most likely flipped first.
   The augmented columns [H; L] are eliminated over GF(2) in that order until they span every
   detector and observable; the chosen columns form an OSD basis.
3. On the basis, each logical class o has one solution x(o) of H x = s, L x = o. The next LAM
   columns in the order give class-preserving moves g (a column plus the basis columns that
   cancel its detectors and observables), and the pairs of them give order-2 moves.
4. A class scores logsumexp(-w(x(o) + g)) over g in {0} and every order-1 and order-2 move, with
   w the sum of log((1 - p) / p) over the flipped mechanisms. This approximates the class's total
   probability rather than the probability of its single best correction. The decoder predicts
   the highest-scoring class among the TOP_CLASSES lightest x(o) and o0.

The candidate structure follows the forced-logical candidates of the logical-gap literature
(Akiyama and Fujii, arXiv:2612.31036), with the decision made by summed class likelihood rather
than by minimum weight. Everything depends only on the detector error model and the shot, so the
predictions are deterministic and independent of shot order.
"""

import itertools

import numpy as np
import scipy.sparse as sp
import sinter
from ldpc import BpLsdDecoder

BP = dict(bp_method="minimum_sum", ms_scaling_factor=0.625, max_iter=30, schedule="serial")
LAM = 300           # columns outside the basis that give moves
TOP_CLASSES = 64    # classes scored: the lightest x(o), plus o0
MAX_ALL_CLASSES = 12  # enumerate all 2^k classes up to this k; beyond, o0 and its k neighbours


def dem_matrices(dem):
    """Check matrix, observable matrix and priors, one column per error mechanism."""
    rows, cols, orows, ocols, probs = [], [], [], [], []
    j = 0
    for inst in dem.flattened():
        if inst.type != "error":
            continue
        dets, obs = set(), set()
        for t in inst.targets_copy():
            if t.is_relative_detector_id():
                dets ^= {t.val}
            elif t.is_logical_observable_id():
                obs ^= {t.val}
        rows += sorted(dets)
        cols += [j] * len(dets)
        orows += sorted(obs)
        ocols += [j] * len(obs)
        probs.append(inst.args_copy()[0])
        j += 1
    H = sp.csr_matrix((np.ones(len(rows), np.uint8), (rows, cols)), (dem.num_detectors, j))
    L = sp.csr_matrix((np.ones(len(orows), np.uint8), (orows, ocols)), (dem.num_observables, j))
    return H, L, np.array(probs, dtype=np.float64)


def _bits(v, n):
    """The low n bits of a Python int as a uint8 vector."""
    raw = np.frombuffer(v.to_bytes((n + 7) // 8, "little"), np.uint8)
    return np.unpackbits(raw, bitorder="little")[:n]


class _Compiled(sinter.CompiledDecoder):
    def __init__(self, dem):
        H, L, p = dem_matrices(dem)
        self.L = L
        self.nd, self.no = dem.num_detectors, dem.num_observables
        p = np.clip(p, 1e-15, 0.5 - 1e-12)
        self.w = np.log((1 - p) / p)
        self.base = BpLsdDecoder(H, error_channel=list(p), **BP, lsd_method="lsd_0", lsd_order=0)
        # Each augmented column as a Python int: detector bits, then the observable bits above them.
        Hc, Lc = H.tocsc(), L.tocsc()
        self.col = []
        for c in range(H.shape[1]):
            v = 0
            for r in Hc.indices[Hc.indptr[c]:Hc.indptr[c + 1]]:
                v |= 1 << int(r)
            for r in Lc.indices[Lc.indptr[c]:Lc.indptr[c + 1]]:
                v |= 1 << (self.nd + int(r))
            self.col.append(v)
        self.rank = self._rank()
        if self.no <= MAX_ALL_CLASSES:
            self.combos = np.array(list(itertools.product((0, 1), repeat=self.no)), dtype=np.uint8)
        else:
            self.combos = None

    def _rank(self):
        basis = {}
        for v in self.col:
            while v:
                b = basis.get(v.bit_length() - 1)
                if b is None:
                    basis[v.bit_length() - 1] = v
                    break
                v ^= b
        return len(basis)

    def _basis(self, order):
        """Eliminate columns in `order` until full rank: {leading bit: (vector, combination)}, chosen columns."""
        basis, sel = {}, []
        for c in order:
            v, comp = self.col[c], 0
            while v:
                b = basis.get(v.bit_length() - 1)
                if b is None:
                    break
                v ^= b[0]
                comp ^= b[1]
            if v:
                basis[v.bit_length() - 1] = (v, comp ^ (1 << len(sel)))
                sel.append(int(c))
                if len(sel) == self.rank:
                    break
        return basis, sel

    @staticmethod
    def _solve(basis, t):
        comp = 0
        while t:
            b = basis.get(t.bit_length() - 1)
            if b is None:
                return None
            t ^= b[0]
            comp ^= b[1]
        return comp

    def decode_one(self, s):
        if not s.any():
            return np.zeros(self.no, np.uint8)
        e0 = np.asarray(self.base.decode(s), np.uint8)
        o0 = ((self.L @ e0) % 2).astype(np.uint8)
        llr = np.asarray(self.base.log_prob_ratios, dtype=np.float64)
        order = np.argsort(llr, kind="stable")
        basis, sel = self._basis(order)
        m = len(sel)
        sint = int.from_bytes(np.packbits(s, bitorder="little").tobytes(), "little")
        x0 = self._solve(basis, sint)
        if x0 is None or m < self.rank:
            return o0
        chosen = set(sel)
        extra = []
        for c in order:
            if len(extra) == LAM:
                break
            if int(c) not in chosen:
                extra.append(int(c))
        cols = np.array(sel + extra, dtype=np.int64)
        n = len(cols)
        wv = self.w[cols]

        Z = np.zeros((self.no, n), np.float64)
        for j in range(self.no):
            Z[j, :m] = _bits(self._solve(basis, 1 << (self.nd + j)), m)
        xs = np.zeros(n, np.float64)
        xs[:m] = _bits(x0, m)

        combos = self.combos if self.combos is not None else np.vstack(
            [o0, o0 ^ np.eye(self.no, dtype=np.uint8)])
        X = (xs[None, :] + combos.astype(np.float64) @ Z) % 2
        wx = X @ wv
        i0 = int(np.flatnonzero((combos == o0).all(axis=1))[0])
        idx = np.unique(np.append(np.argsort(wx, kind="stable")[:TOP_CLASSES], i0))
        X, wx, combos = X[idx], wx[idx], combos[idx]
        Xw = X * wv

        G1 = np.zeros((len(extra), n), np.float64)
        for a, c in enumerate(extra):
            G1[a, :m] = _bits(self._solve(basis, self.col[c]), m)
            G1[a, m + a] = 1.0

        def move_weights(G):
            return wx[:, None] + (G @ wv)[None, :] - 2.0 * (Xw @ G.T)

        score = np.logaddexp(-wx, _lse(-move_weights(G1)))
        for a in range(len(extra) - 1):
            G2 = np.abs(G1[a + 1:] - G1[a])  # XOR of 0/1 rows
            score = np.logaddexp(score, _lse(-move_weights(G2)))
        return combos[int(np.argmax(score))]

    def decode_shots_bit_packed(self, *, bit_packed_detection_event_data):
        dets = np.unpackbits(bit_packed_detection_event_data, axis=1, bitorder="little")[:, : self.nd]
        out = np.zeros((len(dets), self.no), dtype=np.uint8)
        for i, s in enumerate(dets):
            out[i] = self.decode_one(np.ascontiguousarray(s, dtype=np.uint8))
        return np.packbits(out, axis=1, bitorder="little")


def _lse(a):
    """logsumexp over the last axis; -inf for an empty axis."""
    if a.shape[-1] == 0:
        return np.full(a.shape[:-1], -np.inf)
    mx = a.max(axis=-1)
    return mx + np.log(np.exp(a - mx[..., None]).sum(axis=-1))


class ClassLikelihood(sinter.Decoder):
    def compile_decoder_for_dem(self, *, dem):
        return _Compiled(dem)


decoder = ClassLikelihood()
