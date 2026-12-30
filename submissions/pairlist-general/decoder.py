"""BP and OSD candidate lists in each check sector, combined through the faults they share."""

import numpy as np
import scipy.sparse as sp
import sinter
import stim
from numba import njit
from scipy.special import expit

from sectors import split


class UnsupportedModelError(ValueError):
    """The detector error model does not split into two check sectors (non-CSS, erasure, ...)."""


def make(cols, n):
    rows = [[] for _ in range(n)]
    for j, col in enumerate(cols):
        for h in col:
            rows[h].append(j)
    return np.cumsum([0] + list(map(len, rows))).astype(np.int32), np.array(
        sum(rows, []), np.int32
    )


def columns(cols):
    a = np.full((len(cols), 1 + max(map(len, cols))), -1, np.int32)
    for j, c in enumerate(cols):
        a[j, : len(c)] = c
    return a


@njit(cache=True)
def transfer(i, j, g, h, post, base):
    q = 1 - 2 * base
    for a in range(len(i)):
        q[j[a]] *= 1 - 2 * (g[a] + (h[a] - g[a]) * post[i[a]])
    return 0.5 * (1 - q)


@njit(cache=True)
def bp(H, s, pr, steps, damp=0.8, stop=True):
    """Damped sum-product. Prefix and suffix products avoid dividing by zero."""
    ptr, idx = H
    ll = np.log((1 - pr) / pr)
    y = ll.copy()
    msg = np.zeros(len(idx))
    tmp = np.empty(len(idx))
    part = np.empty(len(idx))
    ok = False
    for k in range(steps):
        for a in range(len(s)):
            u = -1.0 if s[a] else 1.0
            for e in range(ptr[a], ptr[a + 1]):
                v = min(36.0, max(-36.0, y[idx[e]] - msg[e]))
                w = 2 / (1 + np.exp(-v)) - 1
                tmp[e] = w
                part[e] = u
                u *= w
            u = 1.0
            for e in range(ptr[a + 1] - 1, ptr[a] - 1, -1):
                r = min(0.9999999999, max(-0.9999999999, part[e] * u))
                msg[e] += damp * (np.log((1 + r) / (1 - r)) - msg[e])
                u *= tmp[e]
        y[:] = ll
        for e in range(len(idx)):
            y[idx[e]] += msg[e]
        ok = True
        for a in range(len(s)):
            bit = int(s[a])
            for e in range(ptr[a], ptr[a + 1]):
                bit ^= int(y[idx[e]] < 0)
            if bit:
                ok = False
                break
        if stop and ok:
            break
    return y, ok, k + 1, msg


@njit(cache=True)
def low(x):
    return int(np.log2(float(x & (np.uint64(0) - x))))


def cost(p):
    return np.log((1 - p) / p)


def odds(p):
    return p / (1 - p)


def rawcost(A, w):
    return np.r_[w, 0][A].sum(1)


def marginal(M, d):
    a, b = d[M.ix], d[~M.ix]
    x, c, _, _ = bp(M.H[0], a, M.P[0], 20)
    r = M.cond(0, expit(-x))
    z, e, _, _ = bp(M.H[1], b, r, 20)
    p = M.cond(1, expit(-z))
    y, f, t, m = bp(M.H[0], a, p, 24)
    return y, f, p, z, e, r


ONE = np.uint64(1)


@njit(cache=True)
def rank_of(cols, n):
    W = (n + 63) // 64
    B = np.zeros((n, W), np.uint64); has = np.zeros(n, np.bool_); r = 0
    v = np.zeros(W, np.uint64)
    for j in range(len(cols)):
        v[:] = 0
        for k in cols[j]:
            if k < 0: break
            v[k // 64] ^= ONE << np.uint64(k % 64)
        for m in range(n):
            if (v[m // 64] >> np.uint64(m % 64)) & ONE:
                if has[m]: v ^= B[m]
                else:
                    B[m] = v; has[m] = True; r += 1
                    break
    return r


@njit(cache=True)
def pivot(cols, s, idx, w, K, top, limit, rank, cap):
    n = len(s); W = (n + 63) // 64
    B = np.zeros((n, W), np.uint64); used = np.zeros(W, np.uint64)
    select = np.full(n, -1, np.int32); nx = 0
    free = np.empty(K + 1, np.int32); free[0] = -1
    tr = np.zeros((K + 1, W), np.uint64); f = 0
    v = np.zeros(W, np.uint64)
    for j in idx:
        v[:] = 0
        for k in cols[j]:
            if k < 0: break
            for h in range(W): v[h] ^= B[k, h]
            v[k // 64] ^= ONE << np.uint64(k % 64)
        m = -1
        for h in range(W):
            u = v[h] & ~used[h]
            if u != 0:
                m = h * 64 + low(u); break
        if m < 0:
            if f < K:
                f += 1; free[f] = j; tr[f] = v
        else:
            a = m // 64; b = ONE << np.uint64(m % 64)
            select[m] = j; used[a] |= b; v[a] ^= b
            for r in range(n):
                if ((B[r, a] & b) != 0) != (r == m):
                    for h in range(W): B[r, h] ^= v[h]
            nx += 1
        if nx == rank and f == K: break
    y = np.zeros(W, np.uint64)
    for r in range(n):
        if s[r]:
            for h in range(W): y[h] ^= B[r, h]
            y[r // 64] ^= ONE << np.uint64(r % 64)
    for h in range(W):
        if y[h] & ~used[h]: return np.empty((0, cap), np.int32), np.empty(0)
    ans = np.full((top, cap), -1, np.int32); costs = np.full(top, 1.0e8)
    row = np.empty(cap, np.int32); worst = 0; best = 1.0e8
    for i in range(f + 1):
        for j in range(i if i > 0 and i <= limit else 1):
            c = 0.0; t = 0
            if i: row[t] = free[i]; t += 1; c += w[free[i]]
            if j: row[t] = free[j]; t += 1; c += w[free[j]]
            for h in range(W):
                bits = y[h] ^ tr[i, h] ^ tr[j, h]
                while bits and t < cap:
                    z = select[h * 64 + low(bits)]
                    row[t] = z; t += 1; c += w[z]
                    bits = bits & (bits - ONE)
                if t >= cap: break
            if t >= cap or c >= costs[worst] or c > best + 16: continue
            best = min(c, best); ans[worst, :] = -1; ans[worst, :t] = row[:t]
            costs[worst] = c; worst = np.argmax(costs)
    keep = (costs < best + 14) & (costs < 1.0e8)
    return ans[keep], costs[keep]


@njit(cache=True)
def shortlist(lists, w, cap, span):
    K = np.zeros_like(lists); costs = np.zeros(len(lists)); seen = set(); n = 0
    for z in lists:
        v = np.uint64(0); c = 0.0
        for j in z:
            if j < 0: break
            h = np.uint64(j + 1) * np.uint64(0x9E3779B97F4A7C15)
            h = (h ^ (h >> np.uint64(30))) * np.uint64(0xBF58476D1CE4E5B9)
            v ^= h ^ (h >> np.uint64(27)); c += w[j]
        if v in seen: continue
        seen.add(v); K[n] = z; costs[n] = c; n += 1
    idx = np.argsort(costs[:n])[:cap]
    idx = idx[costs[idx] <= costs[idx[0]] + span]
    return K[idx], costs[idx]


@njit(cache=True)
def matchings(ea, eb, ew, m, steps):
    """Sum over matchings of one connected group: product of edge weights over disjoint edges."""
    na = 0; ia = np.empty(m, np.int64); ib = np.empty(m, np.int64)
    ua = np.empty(m, np.int64); ub = np.empty(m, np.int64); nb = 0
    for e in range(m):
        k = -1
        for q in range(na):
            if ua[q] == ea[e]: k = q
        if k < 0: ua[na] = ea[e]; k = na; na += 1
        ia[e] = k; k = -1
        for q in range(nb):
            if ub[q] == eb[e]: k = q
        if k < 0: ub[nb] = eb[e]; k = nb; nb += 1
        ib[e] = k
    if na > 63 or nb > 63: return 1.0
    mass = 1.0; nxt = np.zeros(m + 1, np.int64); A = np.zeros(m + 1, np.int64); B = np.zeros(m + 1, np.int64)
    W = np.ones(m + 1); d = 0; c = 0
    while d >= 0 and c < steps:
        c += 1; e = nxt[d]
        if e >= m: d -= 1; continue
        nxt[d] += 1
        if (A[d] >> ia[e]) & 1 or (B[d] >> ib[e]) & 1: continue
        W[d + 1] = W[d] * ew[e]; mass += W[d + 1]
        A[d + 1] = A[d] | (1 << ia[e]); B[d + 1] = B[d] | (1 << ib[e]); nxt[d + 1] = e + 1; d += 1
    return mass


@njit(cache=True)
def match(A, B, T, U, ptr, nbr, val, nv):
    """log likelihood of each pair of candidate lists. Joint faults are edges between the two lists;
    groups of edges that share no fault are independent, so the sum over matchings is a product."""
    out = np.zeros((len(A), len(B))); pos = np.full(nv, -1, np.int64)
    E = 4096; ea = np.empty(E, np.int64); eb = np.empty(E, np.int64); ew = np.empty(E)
    sa = np.empty(E, np.int64); sb = np.empty(E, np.int64); sw = np.empty(E)
    la = np.empty(A.shape[1], np.int64); lb = np.empty(B.shape[1], np.int64)
    for j in range(len(B)):
        for b in range(B.shape[1]):
            if B[j, b] < 0: break
            pos[B[j, b]] = b
        for i in range(len(A)):
            m = 0
            for a in range(A.shape[1]):
                u = A[i, a]
                if u < 0: break
                for q in range(ptr[u], ptr[u + 1]):
                    b = pos[nbr[q]]
                    if b >= 0 and m < E: ea[m] = a; eb[m] = b; ew[m] = val[q]; m += 1
            for a in range(len(la)): la[a] = a
            for b in range(len(lb)): lb[b] = len(la) + b
            moved = True
            while moved:
                moved = False
                for e in range(m):
                    x = min(la[ea[e]], lb[eb[e]])
                    if la[ea[e]] != x or lb[eb[e]] != x: la[ea[e]] = x; lb[eb[e]] = x; moved = True
            s = 0.0
            for a in range(len(la)):
                k = 0
                for e in range(m):
                    if la[ea[e]] == a: sa[k] = ea[e]; sb[k] = eb[e]; sw[k] = ew[e]; k += 1
                if k == 1: s += np.log1p(sw[0])
                elif k: s += np.log(matchings(sa, sb, sw, k, 32768))
            out[i, j] = s - T[i] - U[j]
        for b in range(B.shape[1]):
            if B[j, b] < 0: break
            pos[B[j, b]] = -1
    return out


def argbest(lab, q):
    u, inv = np.unique(lab, return_inverse=True)
    return int(u[np.argmax(np.bincount(inv, weights=np.exp(q - q.max())))])


class CompiledPairListDecoder(sinter.CompiledDecoder):
    """Decoder for one detector error model. Build it with `compile_decoder_for_dem`.

    `stats` counts shots, shots that needed the full search, and shots for which no explanation
    of the detection events was found. The prediction for the last kind is "no flips".
    """

    def cond(self, b, post):
        i, j, g, h = self.maps[b]
        return transfer(i, j, g, h, post, self.single[1 - b])

    def __init__(self, dem):
        if dem.num_observables > 63:
            raise UnsupportedModelError("At most 63 logical observables are supported.")
        if any(i.type == "error" and i.args_copy()[0] >= 0.5 for i in dem.flattened()):
            raise UnsupportedModelError("Error probabilities must be below 0.5.")
        ix, info = split(dem)
        if ix is None: raise UnsupportedModelError(f"This model does not split into two check sectors, so this decoder cannot handle it: {info}")
        self.info, self.ix, self.nd, self.no = info, ix, dem.num_detectors, dem.num_observables
        self._stat = [0, 0, 0]
        E = []
        for ins in dem.flattened():
            if ins.type != "error": continue
            d, l = set(), 0
            for t in ins.targets_copy():
                if t.is_relative_detector_id(): d ^= {t.val}
                if t.is_logical_observable_id(): l ^= 1 << t.val
            p = ins.args_copy()[0]
            if p > 0:
                E.append((sorted(d), l, p))
        self.J, self.P, self.C, self.H = [], [], [], []
        for side, keep in enumerate([ix, ~ix]):
            a = np.cumsum(keep) - 1; ids = {((), 0): 0}; col = []; logs = [0.0]; obs = []
            for d, l, p in E:
                key = tuple(int(a[j]) for j in d if keep[j]), (l if side == 0 else 0)
                k = ids.setdefault(key, len(ids))
                if k == len(logs): logs.append(0.0); obs.append(key[1])
                logs[k] += np.log1p(-2 * p); col.append(k - 1)
            self.J.append(np.array(col, np.int32)); self.P.append(-0.5 * np.expm1(logs[1:]))
            self.C.append([c for c, _ in list(ids)[1:]]); self.H.append(make(self.C[-1], int(keep.sum())))
            if side == 0: self.labels = np.array(obs + [0], np.int64)
        self.p = np.array([p for _, _, p in E])
        self.single = [np.full(len(x), 1e-12) for x in self.P]; self.maps = []
        for b in (0, 1):
            u, v = self.J[b], self.J[1 - b]; only = (v < 0) & (u >= 0)
            q = np.ones(len(self.P[b])); np.multiply.at(q, u[only], 1 - 2 * self.p[only])
            self.single[b] = np.maximum(0.5 * (1 - q), 1e-12)
            m = (v >= 0) & (u >= 0); i, j, p = u[m], v[m], self.p[m]; r = self.P[b][i]
            wo = (r - p) / (1 - 2 * p)
            self.maps.append((i, j, p * wo / (1 - r), p * (1 - wo) / r))
        self.cols = [columns(c) for c in self.C]; self.w = [cost(x) for x in self.single]
        a, b = self.J; m = (a >= 0) & (b >= 0)
        v = odds(self.p[m]) / (odds(self.single[0][a[m]]) * odds(self.single[1][b[m]]))
        C = sp.coo_matrix((v, (a[m], b[m])), shape=(len(self.P[0]), len(self.P[1]))).tocsr(); C.sum_duplicates()
        self.W = (C.indptr.astype(np.int64), C.indices.astype(np.int64), C.data)
        # room for the largest fault count expected in either sector (mean + 8 sigma), at least 64
        self.cap = max(64, int(max(x.sum() + 8 * np.sqrt(x.sum()) for x in self.P)) + 1)
        self.rank = [rank_of(self.cols[b], len(self.H[b][0]) - 1) for b in (0, 1)]
        n = len(self.H[0][0]) - 1; self.win = ((0, round(n * 5 / 7)), (round(n * 2 / 7), n))
        self.left = np.array([(min(c) + max(c) < n) if c else True for c in self.C[0]])

    def pv(self, m, s, v, w, K, top, lim):
        return pivot(self.cols[m], s, np.argsort(v), w, K, top, lim, self.rank[m], self.cap)[0]

    def window(self, s, p):
        ptr, idx = self.H[0]; out = []
        for lo, hi in self.win:
            q = ptr[lo:hi + 1]; out.append(bp((q - q[0], idx[q[0]:q[-1]]), s[lo:hi], p, 13, 0.78)[0])
        return np.where(self.left, *out)

    def diversify(self, m, s, prior, y, w, rng, n):
        ans = []; order = np.argsort(abs(y))
        for j in range(n):
            if j % 3 == 2: q = expit(-cost(prior) * rng.uniform(.86, 1.2) + rng.normal(0, .85, len(prior)))
            else:
                q = prior.copy(); a = order[j - j // 3]; q[a] = 1 - 1e-6 if y[a] >= 0 else 1e-6
            g, f, _, _ = bp(self.H[m], s, q, 22, .72)
            ans.append(self.pv(m, s, g, w, 420, 32, 92))
            if not f: ans.append(self.pv(m, s, g + rng.normal(0, 1.65, len(g)), w, 320, 32, 72))
        return ans

    def exchange(self, b, X, s, w, n):
        out, tried = [], []
        for row in X:
            pat = np.zeros(len(self.P[b])); pat[row[row >= 0]] = 1; q = np.clip(self.cond(b, pat), 1e-12, 1 - 1e-12)
            if any(np.max(np.abs(q - o)) < .015 for o in tried): continue
            tried.append(q); g = bp(self.H[1 - b], s, q, 20, .8)[0]
            out.append(self.pv(1 - b, s, g, w, 350, 40, 80))
            if len(out) == n: break
        return out

    def analyze(self, d):
        rng = np.random.default_rng(31); a, b = d[self.ix], d[~self.ix]
        y, f, p, z, e, r = marginal(self, d); w = cost(p)
        u = p

        def add(m, s, v, weights, jit=0.0):
            return self.pv(m, s, v + rng.normal(0, jit, len(v)) if jit else v, weights, 360, 64, 100)
        C = [add(0, a, y, w)] + [add(0, a, y, w, j) for j in (1.0, 2.3, 3.2)]
        wn = self.window(a, u); C.append(add(0, a, wn, cost(u)))
        yy, fc, _, _ = bp(self.H[0], a, u, 20, .68)
        C += [add(0, a, yy, cost(u)), add(0, a, .55 * wn + .45 * yy, cost(u), 1.3)]
        P = np.vstack(C); self._stat[0] += 1
        if not len(P): self._stat[2] += 1; return 0  # counted: no valid explanation found
        l0 = np.bitwise_xor.reduce(self.labels[P], axis=1)
        if f and fc and (l0 == l0[0]).all(): return int(l0[0])
        self._stat[1] += 1; side = [add(1, b, z, cost(r))]
        zi = bp(self.H[1], b, self.P[1], 28, .72)[0]; pi = self.cond(1, expit(-zi)); yi = bp(self.H[0], a, pi, 28, .75)[0]
        ri = self.cond(0, expit(-yy)); zr = bp(self.H[1], b, ri, 32, .63)[0]
        pr = self.cond(1, expit(-zr)); yr = bp(self.H[0], a, pr, 32, .63)[0]
        for v, h in ((yi, pi), (yr, pr), (yy, u), (y, p)): C += [add(0, a, v, cost(h), j) for j in (0., 1.3, 2.4, 3.4)]
        for v, h in ((zi, self.P[1]), (zr, ri), (z, r)): side += [add(1, b, v, cost(h), j) for j in (0., 1.3, 2.4, 3.4)]
        if not f or not fc: C += self.diversify(0, a, p, y, w, rng, 14)
        if not e: side += self.diversify(1, b, r, z, cost(r), rng, 5)
        side += self.exchange(0, shortlist(np.vstack(C), w, 28, 12.)[0], b, cost(r), 4)
        if not any(map(len, side)): return int(l0[0])
        C += self.exchange(1, shortlist(np.vstack(side), cost(r), 28, 12.)[0], a, w, 5)
        A = shortlist(np.vstack(C), w, 96, 18.)[0]; B = shortlist(np.vstack(side), cost(r), 72, 17.)[0]
        m = match(A, B, rawcost(A, self.w[0]), rawcost(B, self.w[1]), *self.W, len(self.P[1]))
        return argbest(np.bitwise_xor.reduce(self.labels[A], axis=1), np.log(np.exp(m - m.max()).sum(1)))

    def decode_shots_bit_packed(self, *, bit_packed_detection_event_data):
        S = np.unpackbits(bit_packed_detection_event_data, axis=1, bitorder="little")[:, :self.nd]
        L = [self.analyze(d) for d in S]
        bits = np.array([[l >> k & 1 for k in range(self.no)] for l in L], np.uint8).reshape(len(L), self.no)
        return np.packbits(bits, axis=1, bitorder="little")

    @property
    def stats(self):
        return dict(zip(("shots", "searched", "unexplained"), self._stat))


class PairListDecoder(sinter.Decoder):
    """sinter interface. Works on detector error models of CSS circuits; refuses others."""

    def compile_decoder_for_dem(self, *, dem: stim.DetectorErrorModel) -> CompiledPairListDecoder:
        return CompiledPairListDecoder(dem)


decoder = PairListDecoder()
