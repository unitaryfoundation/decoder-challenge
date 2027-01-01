"""Gap sweep: fast matching decides the clear shots, a near-maximum-likelihood sweep the close ones.

1. Matching, for models whose errors are decomposed into edges and whose observable is crossed only by boundary edges
   (rotated surface codes). Extrinsic belief propagation sets the edge weights of each shot, as in Tobias and Placke,
   arXiv:2612.29412, Algorithm 1; that part is this repository's submissions/ebp-pymatching/decoder.py. The observable
   is then one more detector, and matching with its parity at 0 and at 1 gives the best solution of each logical class.
   If their weights differ by GAP or more, the lighter one decides.
2. The sweep, for the other shots, and for every shot of any other model. It takes the errors of the full model in the
   order of their first detector and keeps a set of states: which open detectors are still wrong, and the observables.
   Patterns that reach one state are merged by adding their probabilities. States that leave a closed detector wrong are
   dropped, and only the best BEAM states are kept. The class with the largest total wins. Decoders of this kind are in
   Leverrier, "Guided Frontier", arXiv:2612.15295; this one is written from scratch.

It uses the detector error model alone. Every shot is swept on its own, so its prediction depends on no other shot.
"""

import numba as nb
import numpy as np
import pymatching
import scipy.sparse as sp
import sinter

ITERS, DAMPING = 20, 0.5  # the paper's surface-code settings
WMAX, BATCH = 30.0, 256
P_MIN, P_MAX = 1e-12, 0.5 - 1e-9
GAP = 6.0  # shots whose classes are closer than this, in log-likelihood, are swept
BEAM_MATCHED, GUIDE_MATCHED = 400, 2.0  # the sweep behind matching
BEAM, GUIDE = 300, 2.5  # the sweep alone


def components(dem):
    """Errors of a decomposed model: a list of (probability, [(detectors, observables), ...])."""
    errors = []
    for inst in dem.flattened():
        if inst.type != "error":
            continue
        comps, dets, obs = [], set(), set()
        for t in inst.targets_copy():
            if t.is_separator():
                comps.append((frozenset(dets), frozenset(obs)))
                dets, obs = set(), set()
            elif t.is_relative_detector_id():
                dets ^= {t.val}
            elif t.is_logical_observable_id():
                obs ^= {t.val}
        comps.append((frozenset(dets), frozenset(obs)))
        p = min(max(inst.args_copy()[0], P_MIN), P_MAX)
        errors.append((p, [c for c in comps if c[0] or c[1]]))
    return errors


class _EBP:
    """Per-shot weights from extrinsic BP. Raises ValueError if the model is not graphlike."""

    def __init__(self, dem):
        self.nd, self.no = dem.num_detectors, dem.num_observables
        errors = [e for e in components(dem) if e[1]]
        edge_id, self.edges = {}, []
        for _, comps in errors:
            for c in comps:
                if c not in edge_id:
                    edge_id[c] = len(self.edges)
                    self.edges.append(c)
        E, D = len(self.edges), self.nd
        if E == 0 or any(not 1 <= len(d) <= 2 for d, _ in self.edges):
            raise ValueError("the model is not graphlike")
        self.E = E
        chk, var, map_edge = [], [], np.zeros(E, dtype=np.int64)
        for e, (dets, _) in enumerate(self.edges):
            for d in dets:
                chk.append(d), var.append(e)
            map_edge[e] = len(chk)
            chk.append(D + e), var.append(e)
        # constant factor tanh(prior / 2) of the single-component errors, per map check
        self.K = np.zeros(D + E)
        zprior, zi = [], 0
        for p, comps in errors:
            cs = set(comps)
            llr = np.log((1 - p) / p)
            if len(cs) == 1:
                self.K[D + edge_id[next(iter(cs))]] += np.log(np.tanh(0.5 * llr))
                continue
            for c in cs:
                chk.append(D + edge_id[c]), var.append(E + zi)
            zprior.append(llr)
            zi += 1
        order = np.argsort(np.array(chk), kind="stable")  # edges grouped by check, for reduceat
        self.chk, self.var = np.array(chk)[order], np.array(var)[order]
        self.map_edge = np.argsort(order)[map_edge]
        self.starts = np.flatnonzero(np.r_[True, np.diff(self.chk) != 0])
        if len(self.starts) != D + E:
            raise ValueError("a detector is in no component")
        n = len(self.chk)
        self.Sv = sp.csr_matrix((np.ones(n, np.float32), (self.var, np.arange(n))), (E + zi, n))
        self.prior = np.concatenate([np.zeros(E), zprior]).astype(np.float32)[self.var][:, None]
        self.kfac = np.exp(self.K).astype(np.float32)[:, None]
        cols = [e for e, (dets, _) in enumerate(self.edges) for _ in dets]
        rows = [d for dets, _ in self.edges for d in sorted(dets)]
        self.Hm = sp.csc_matrix((np.ones(len(rows), np.uint8), (rows, cols)), (D, E))
        orow = [o for _, obs in self.edges for o in sorted(obs)]
        ocol = [e for e, (_, obs) in enumerate(self.edges) for _ in obs]
        self.Lm = sp.csc_matrix((np.ones(len(orow), np.uint8), (orow, ocol)), (self.no, E))

    def weights(self, dets):
        """dets: (B, num_detectors) 0/1. Returns (E, B) extrinsic LLRs of the target edges."""
        B = len(dets)
        f32 = np.float32
        sgn = np.ones((self.nd + self.E, B), f32)
        sgn[: self.nd] = 1 - 2 * dets.T.astype(f32)  # a violated detector flips its check
        sgn *= self.kfac
        tiny, top, alpha = f32(1e-6), f32(1 - 6e-8), f32(DAMPING)
        c2v = np.zeros((len(self.chk), B), f32)
        for _ in range(ITERS):
            v2c = np.clip(self.prior + (self.Sv @ c2v)[self.var] - c2v, -30, 30)
            t = np.tanh(v2c * f32(0.5))
            t = np.where(np.abs(t) < tiny, np.where(t < 0, -tiny, tiny), t)  # keeps the division defined
            y = (np.multiply.reduceat(t, self.starts, axis=0) * sgn)[self.chk] / t
            y = np.clip(y, -top, top)
            c2v = alpha * c2v + (1 - alpha) * np.log((1 + y) / (1 - y))
        return c2v[self.map_edge]


# Odd 64-bit constants that hash a state.
M1, M2 = np.uint64(0x9E3779B97F4A7C15), np.uint64(0xC2B2AE3D27D4EB4F)


@nb.njit(cache=True)
def run(s, start, bits, p1, last, guide, beam, W):
    """The sweep of one syndrome s. Error j flips bits[start[j]:start[j + 1]]: detectors first, then observables.

    A state is W words: a detector's bit says that its parity is still wrong. pa is each state's probability, up to a
    common factor, and ga the guess of what its wrong detectors will cost. A and pa hold the states before an error, B
    and pb those after it, and T is the hash table that merges equal ones. Returns the final states and probabilities.
    """
    K = 2 * beam + 2
    tab = 1
    one = np.uint64(1)
    while tab < 4 * K:
        tab *= 2
    A = np.zeros((K, W), np.uint64)
    B = np.zeros((K, W), np.uint64)
    pa = np.zeros(K)
    pb = np.zeros(K)
    ga = np.zeros(K)
    gb = np.zeros(K)
    T = np.full(tab, -1, np.int32)
    used = np.zeros(K, np.int64)
    n = 1
    pa[0] = 1.0
    for d in range(len(s)):
        if s[d]:
            A[0, d >> 6] |= one << np.uint64(d & 63)
            ga[0] += guide[d]
    fw = np.zeros(W, np.uint64)
    for j in range(len(start) - 1):
        ds = bits[start[j] : start[j + 1]]
        m = 0
        odds = p1[j] / (1 - p1[j])
        closes = False
        fw[:] = np.uint64(0)
        for d in ds:
            fw[d >> 6] ^= one << np.uint64(d & 63)
            if last[d] == j:
                closes = True
        for i in range(n):
            for z in (0, 1):
                g = ga[i]
                r = B[m]
                for w in range(W):
                    r[w] = A[i, w]
                if z:
                    for d in ds:
                        g += -guide[d] if (A[i, d >> 6] >> np.uint64(d & 63)) & one else guide[d]
                    for w in range(W):
                        r[w] ^= fw[w]
                if closes:
                    ok = True
                    for d in ds:
                        if last[d] == j and (r[d >> 6] >> np.uint64(d & 63)) & one:
                            ok = False
                    if not ok:
                        continue
                p = pa[i] * odds if z else pa[i]
                h = np.uint64(0)
                for w in range(W):
                    h = (h ^ r[w]) * M1
                    h ^= h >> np.uint64(29)
                k = np.int64((h * M2) >> np.uint64(20)) & (tab - 1)
                while True:
                    t = T[k]
                    if t < 0:
                        T[k] = m
                        used[m] = k
                        pb[m] = p
                        gb[m] = g
                        m += 1
                        break
                    same = True
                    for w in range(W):
                        if B[t, w] != r[w]:
                            same = False
                            break
                    if same:
                        pb[t] += p
                        break
                    k = (k + 1) & (tab - 1)
        for i in range(m):
            T[used[i]] = -1
        if m == 0:
            return B[:0], pb[:0]
        if m > beam:
            sc = np.log(pb[:m]) + gb[:m]
            cut = np.partition(sc, m - beam)[m - beam]
            n = 0
            for i in range(m):
                if sc[i] >= cut and n < beam:
                    for w in range(W):
                        A[n, w] = B[i, w]
                    pa[n] = pb[i]
                    ga[n] = gb[i]
                    n += 1
        else:
            A, B = B, A
            pa, pb = pb, pa
            ga, gb = gb, ga
            n = m
        if pa[:n].max() < 1e-100:
            pa[:n] *= 1e100
    return A[:n], pa[:n]


class Sweep:
    """Sums the probability of the error patterns behind one syndrome, per logical class, within a beam of states."""

    def __init__(self, dem, gscale):
        nd = self.nd = dem.num_detectors
        self.no = dem.num_observables
        err = {}
        for i in dem.flattened():
            if i.type != "error":
                continue
            b = set()
            for t in i.targets_copy():
                if t.is_relative_detector_id():
                    b ^= {t.val}
                elif t.is_logical_observable_id():
                    b ^= {nd + t.val}
            k = tuple(sorted(b))
            p = i.args_copy()[0]
            a = err.get(k, 0.0)
            err[k] = a * (1 - p) + p * (1 - a)
        key = sorted((k, p) for k, p in err.items() if k and k[0] < nd)
        self.start = np.r_[0, np.cumsum([len(k) for k, _ in key])]
        self.bits = np.array([b for k, _ in key for b in k])
        self.p = np.array([p for _, p in key])
        self.last = np.full(nd + self.no, -1)
        g = np.zeros(nd + self.no)
        for j, (k, p) in enumerate(key):
            ds = [b for b in k if b < nd]
            for d in ds:
                self.last[d] = j
                g[d] = max(g[d], p ** (1 / len(ds)))
        self.guide = np.where(g > 0, gscale * np.log(np.where(g > 0, g, 1)), 0.0)
        self.W = (nd + self.no - 1) // 64 + 1

    def __call__(self, s, beam):
        """{observable mask as an int: probability}, normalised."""
        A, p = run(s, self.start, self.bits, self.p, self.last, self.guide, beam, self.W)
        out = {}
        for a, x in zip(A, p):
            v = sum(int(w) << (64 * i) for i, w in enumerate(a)) >> self.nd
            out[v] = out.get(v, 0.0) + x
        t = sum(out.values())
        return {k: v / t for k, v in out.items()} if t > 0 else {}


class Gap(_EBP):
    """Matching in each logical class. Raises ValueError if the model does not allow it."""

    def __init__(self, dem):
        super().__init__(dem)
        if self.no != 1 or any(len(d) != 1 for d, o in self.edges if o):
            raise ValueError("the observable is not crossed by boundary edges alone")
        self.Hc = sp.vstack([self.Hm, self.Lm]).tocsc()

    def gaps(self, dets):
        """Weight of class 0 minus that of class 1, per shot."""
        w = np.clip(self.weights(dets), 0.0, WMAX).astype(np.float64)
        out = np.empty(len(dets))
        for j, s in enumerate(dets):
            m = pymatching.Matching.from_check_matrix(self.Hc, weights=w[:, j], merge_strategy="smallest-weight")
            a, b = (m.decode(np.append(s, c).astype(np.uint8), return_weight=True)[1] for c in (0, 1))
            out[j] = a - b
        return out


class Compiled(sinter.CompiledDecoder):
    def __init__(self, dem):
        self.nd, self.no = dem.num_detectors, dem.num_observables
        try:
            self.gap, self.beam = Gap(dem), BEAM_MATCHED
        except ValueError:
            self.gap, self.beam = None, BEAM
        self.sweep = Sweep(dem, GUIDE_MATCHED if self.gap else GUIDE)
        self.sweep(np.zeros(self.nd, np.uint8), 1)  # compiles the kernel

    def decode_shots_bit_packed(self, *, bit_packed_detection_event_data):
        dets = np.unpackbits(bit_packed_detection_event_data, axis=1, bitorder="little")[:, : self.nd]
        out = np.zeros((len(dets), self.no), dtype=np.uint8)
        todo = np.flatnonzero(dets.any(axis=1))  # an empty syndrome decodes to no flip
        for i in range(0, len(todo), BATCH):
            idx = todo[i : i + BATCH]
            gaps = self.gap.gaps(dets[idx]) if self.gap else np.zeros(len(idx))
            for k, g in zip(idx, gaps):
                best = int(g > 0)
                if abs(g) < GAP:
                    q = self.sweep(dets[k], self.beam)
                    best = max(sorted(q), key=q.get) if q else best
                out[k] = [best >> o & 1 for o in range(self.no)]
        return np.packbits(out, axis=1, bitorder="little")


class GapSweep(sinter.Decoder):
    def compile_decoder_for_dem(self, *, dem):
        return Compiled(dem)


decoder = GapSweep()
