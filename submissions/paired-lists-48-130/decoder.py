"""Paired fault lists for qldpc-memory.48-4-7 (p=0.0035) and qldpc-memory.130-14-6 (p=0.003).

Instance-specific. The decoder sees only its detector model and ordered
packed detector rows. SETTINGS holds the detector layout and the fitted prior
correction of each circuit, chosen by its number of detectors.
Notation: target = stored memory sector, side = complementary checks.
"""

import numpy as np, sinter
from numba import njit
from scipy.special import expit


def make(cols, n):
    rows = [[] for _ in range(n)]
    for j, col in enumerate(cols):
        for h in col:
            rows[h].append(j)
    return np.cumsum([0] + list(map(len, rows))).astype(np.int32), np.array(
        sum(rows, []), np.int32
    )


class Model:
    def __init__(self, dem):
        if (dem.num_detectors, dem.num_observables) not in ((672, 4), (720, 14)):
            raise ValueError("this decoder knows only the [[48,4,7]] and [[130,14,6]] memory circuits")
        self.set = SETTINGS[dem.num_detectors]
        # The first error that flips an observable tells the X circuit from the Z circuit.
        first = next(tuple(t.val for t in i.targets_copy() if t.is_relative_detector_id()) for i in dem.flattened() if i.type=="error" and any(t.is_logical_observable_id() for t in i.targets_copy()))
        # Runs of detectors: (belongs to the stored sector, length).
        runs = self.set["runs"][first]
        ix = np.concatenate([np.full(q, keep, bool) for keep, q in runs])
        E = []
        for ins in dem.flattened():
            if ins.type != "error":
                continue
            d = []
            l = 0
            for t in ins.targets_copy():
                if t.is_relative_detector_id():
                    d.append(t.val)
                if t.is_logical_observable_id():
                    l ^= 1 << t.val
            E.append((d, l, ins.args_copy()[0]))
        self.ix = ix
        self.J = []
        self.P = []
        self.C = []
        self.H = []
        for keep in [ix, ~ix]:
            a = np.cumsum(keep) - 1
            ids = {((), 0): 0}
            col = []
            logs = [0.0]
            obs = []
            for d, l, p in E:
                key = tuple(int(a[j]) for j in d if keep[j]), l if keep is ix else 0
                k = ids.setdefault(key, len(ids))
                if k == len(logs):
                    logs.append(0.0)
                    obs.append(key[1])
                logs[k] += np.log1p(-2 * p)
                col.append(k - 1)
            self.J.append(np.array(col, np.int32))
            self.P.append(-0.5 * np.expm1(logs[1:]))
            self.C.append([c for c, l in list(ids)[1:]])
            self.H.append(make(self.C[-1], int(keep.sum())))
            if keep is ix:
                self.L = np.array(obs, np.int32)
        self.p = np.array([p for d, l, p in E])
        self.single = [np.zeros(len(x)) for x in self.P]
        self.maps = []
        for b in [0, 1]:
            u, v = self.J[b], self.J[1 - b]
            mask = (v >= 0) & (u >= 0)
            self.single[b][u[v < 0]] = self.p[v < 0]
            i = u[mask]
            j = v[mask]
            p = self.p[mask]
            r = self.P[b][i]
            without = (r - p) / (1 - 2 * p)
            self.maps.append((i, j, p * without / (1 - r), p * (1 - without) / r))

    def cond(self, b, post):
        i, j, g, h = self.maps[b]
        return transfer(i, j, g, h, post, self.single[1 - b])


@njit(cache=False)
def transfer(i, j, g, h, post, base):
    q = 1 - 2 * base
    for a in range(len(i)):
        q[j[a]] *= 1 - 2 * (g[a] + (h[a] - g[a]) * post[i[a]])
    return 0.5 * (1 - q)


@njit(cache=False)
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


def marginal(M, d):
    a, b = d[M.ix], d[~M.ix]
    x, c, _, _ = bp(M.H[0], a, M.P[0], 20)
    r = M.cond(0, expit(-x))
    z, e, _, _ = bp(M.H[1], b, r, 20)
    p = M.cond(1, expit(-z))
    y, f, t, m = bp(M.H[0], a, p, 24)
    return y, f, p, z, e, r


@njit(cache=False)
def low(x):
    return int(np.log2(float(x & (np.uint64(0) - x))))


@njit(cache=False)
def pivot(cols, s, idx, w, K, top, limit):
    """Sparse column elimination over GF(2) using multiple machine words.
    B stores the transformed detector basis minus identity. Each dependent
    column yields a null move. Test singles and pairs from the ordered set.
    A support uses at most 63 entries and is padded with -1.
    """
    n = len(s)
    words = (n+63)//64
    B = np.zeros((n, words), np.uint64)
    used = np.zeros(words, np.uint64)
    one = np.uint64(1)
    select = np.full(n, -1, np.int32)
    nx = 0
    free = np.empty(K + 1, np.int32)
    free[0] = -1
    transform = np.zeros((K + 1, words), np.uint64)
    f = 0
    v = np.zeros(words, np.uint64)
    for j in idx:
        v[:] = 0
        for k in cols[j]:
            if k < 0:
                break
            for h in range(words):
                v[h] ^= B[k, h]
            v[k // 64] ^= one << np.uint64(k % 64)
        m = -1
        for h in range(words):
            u = v[h] & ~used[h]
            if u != 0:
                m = h * 64 + low(u)
                break
        if m < 0:
            if f < K:
                f += 1
                free[f] = j
                transform[f] = v
        else:
            a = m // 64
            b = one << np.uint64(m % 64)
            select[m] = j
            used[a] |= b
            v[a] ^= b
            for r in range(n):
                if ((B[r, a] & b) != 0) != (r == m):
                    for h in range(words):
                        B[r, h] ^= v[h]
            nx += 1
        if nx == n and f == K:
            break
    y = np.zeros(words, np.uint64)
    for r in range(n):
        if s[r]:
            for h in range(words):
                y[h] ^= B[r, h]
            y[r // 64] ^= one << np.uint64(r % 64)
    for h in range(words):
        if y[h] & ~used[h]:
            return np.empty((0, 64), np.int32), np.empty(0)
    ans = np.full((top, 64), -1, np.int32)
    costs = np.full(top, 1.0e8)
    row = np.empty(64, np.int32)
    worst = 0
    best = 1.0e8
    for i in range(f + 1):
        for j in range(i if i > 0 and i <= limit else 1):
            cost = 0.0
            t = 0
            if i:
                row[t] = free[i]
                t += 1
                cost += w[free[i]]
            if j:
                row[t] = free[j]
                t += 1
                cost += w[free[j]]
            for h in range(words):
                bits = y[h] ^ transform[i, h] ^ transform[j, h]
                while bits and t < 64:
                    m = h * 64 + low(bits)
                    z = select[m]
                    row[t] = z
                    t += 1
                    cost += w[z]
                    bits = bits & (bits - one)
                if t >= 64:
                    break
            if t >= 64 or cost >= costs[worst] or cost > best + 16:
                continue
            best = min(cost, best)
            ans[worst, :] = -1
            ans[worst, :t] = row[:t]
            costs[worst] = cost
            worst = np.argmax(costs)
    return ans[costs < best + 14], costs[costs < best + 14]


def columns(cols):
    a = np.full((len(cols), 1 + max(map(len, cols))), -1, np.int32)
    for j, c in enumerate(cols):
        a[j, : len(c)] = c
    return a


@njit(cache=False)
def match(A, B, T, U, W):
    """Approximate joint likelihood for two projected candidate lists.
    An edge replaces two single faults with one joint fault. Sum over
    disjoint edges, keeping unmatched vertices as singles. Terms requiring
    shared vertices or cancelled latent faults are outside this model.
    """
    # Sum disjoint shared-fault explanations for each union of two projected supports.
    out = np.zeros((len(A), len(B)))
    E = np.empty(96, np.int64)
    F = np.empty(96, np.int64)
    V = np.empty(96)
    next_edge = np.empty(66, np.int64)
    taken = np.empty(66, np.int64)
    weight = np.empty(66)
    for i in range(len(A)):
        for j in range(len(B)):
            size = 0
            for a in range(A.shape[1]):
                u = A[i, a]
                if u < 0:
                    break
                for b in range(B.shape[1]):
                    v = B[j, b]
                    if v < 0:
                        break
                    if W[u, v] > 0 and size < 96:
                        E[size] = a
                        F[size] = 1 << b
                        V[size] = W[u, v]
                        size += 1
            mass = 1.0
            d = 0
            next_edge[0] = 0
            taken[0] = 0
            weight[0] = 1.0
            steps = 0
            while d >= 0 and steps < 32768:
                steps += 1
                ii = next_edge[d]
                if ii >= size:
                    d -= 1
                    continue
                next_edge[d] += 1
                if taken[d] & F[ii]:
                    continue
                t = ii + 1
                while t < size and E[t] == E[ii]:
                    t += 1
                weight[d + 1] = weight[d] * V[ii]
                mass += weight[d + 1]
                taken[d + 1] = taken[d] | F[ii]
                next_edge[d + 1] = t
                d += 1
            out[i, j] = np.log(mass) - T[i] - U[j]
    return out


@njit(cache=False)
def shortlist(lists, w, cap, span):
    K = np.zeros((len(lists), 64), np.int32)
    costs = np.zeros(len(lists))
    seen = set()
    n = 0
    for z in lists:
        v = np.uint64(0)
        c = 0.0
        for j in z:
            if j < 0:
                break
            h = np.uint64(j + 1) * np.uint64(0x9E3779B97F4A7C15)
            h = (h ^ (h >> np.uint64(30))) * np.uint64(0xBF58476D1CE4E5B9)
            v ^= h ^ (h >> np.uint64(27))
            c += w[j]
        if v in seen:
            continue
        seen.add(v)
        K[n] = z
        costs[n] = c
        n += 1
    idx = np.argsort(costs[:n])[:cap]
    idx = idx[costs[idx] <= costs[idx[0]] + span]
    return K[idx], costs[idx]


def cost(p):
    return np.log((1 - p) / p)


def odds(p):
    return p / (1 - p)


def rawcost(A, w):
    return np.r_[w, 0][A].sum(1)


class Joint(Model):
    def __init__(self, dem):
        super().__init__(dem)
        self.cols = list(map(columns, self.C))
        self.W = np.zeros(tuple(map(len, self.P)))
        self.w = list(map(cost, self.single))
        a, b = self.J
        idx = (a >= 0) & (b >= 0)
        self.W[a[idx], b[idx]] = odds(self.p[idx]) / (
            odds(self.single[0][a[idx]]) * odds(self.single[1][b[idx]])
        )
        self.labels = np.r_[self.L, 0]


edges=[-20.0, -8.0, -6.0, -5.0, -4.0, -3.0, -2.0, -1.0, -0.4, 0.0, 0.4, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 10.0, 20.0]

SETTINGS = {
    672: {  # [[48,4,7]]
        "runs": {
            (0, 48, 62, 68, 144, 152, 167): [(False, 24), (True, 48), (False, 24), (True, 48), (False, 48), (True, 48), (False, 48), (True, 48), (False, 48), (True, 48), (False, 48), (True, 48), (False, 48), (True, 48), (False, 24), (True, 24)],
            (0, 63, 120, 144, 152, 167): [(True, 24), (False, 24), (True, 48), (False, 48), (True, 48), (False, 48), (True, 48), (False, 48), (True, 48), (False, 48), (True, 48), (False, 48), (True, 48), (False, 48), (True, 48)],
        },
        "beta": [0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, -0.4733904691375468, -0.19350822345549012, -0.0485643996580718, 0.2352791718426337, 0.08896398468757294, -0.05343367470454918, 0.10496091412209818, 0.15059331230003514, 0.3408157271424422, 1.3868607641747523, 0.0, 0.0, 0.0, 0.0, 0.0],
        "fast": True,
        "scale": 1.0,
    },
    720: {  # [[130,14,6]]
        "runs": {
            (0, 17, 28): [(True, 120), (False, 60), (True, 60), (False, 60), (True, 60), (False, 60), (True, 60), (False, 60), (True, 60), (False, 60), (True, 60)],
            (0, 12, 24, 36, 42, 54, 88, 114): [(True, 60), (False, 60), (True, 60), (False, 60), (True, 60), (False, 60), (True, 60), (False, 60), (True, 60), (False, 60), (True, 120)],
        },
        "beta": [0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, -0.2272996211234073, -0.1792794071710242, 0.006506341330380749, 0.17788763997731838, -0.10105647155332953, -0.07237837829269411, 0.061902058451573705, 0.15620255016853024, 0.02607601854066499, 0.448974179004498, 0.0, 0.0, 0.0, 0.0, 0.0],
        "fast": False,
        "scale": 0.8,
    },
}


def window(H, s, p):
    # BP on overlapping partial time windows. Keep the nearer edge estimate.
    ptr, idx = H
    ans = []
    for lo, hi in ((0, len(s)-len(s)*2//7), (len(s)*2//7, len(s))):
        q = ptr[lo : hi + 1]
        ans.append(bp((q - q[0], idx[q[0] : q[-1]]), s[lo:hi], p, 13, 0.78)[0])
    return ans


def diversify(graph, cols, s, prior, y, weights, rng, n, alt=None):
    # Explicitly explore opposite assignments for the most ambiguous faults.
    # Orientation is chosen from the posterior. Cost remains the original odds.
    ans = []
    order = np.argsort(abs(y))
    for j in range(n):
        if j % 3 == 2:
            q = expit(
                -cost(prior) * rng.uniform(0.86, 1.2) + rng.normal(0, 0.85, len(prior))
            )
        else:
            q = prior.copy()
            a = order[j - j // 3]
            q[a] = 1 - 1e-6 if y[a] >= 0 else 1e-6
        g, f, _, _ = bp(graph, s, q, 22, 0.72)
        ans.append(pivot(cols, s, np.argsort(g), weights, 420, 32, 92)[0])
        if not f:
            ans.append(
                pivot(
                    cols,
                    s,
                    np.argsort(g + rng.normal(0, 1.65, len(g))),
                    weights,
                    320,
                    32,
                    72,
                )[0]
            )
    return ans


def exchange(M, b, X, s, weights, n):
    # Send discrete rather than fractional messages between projected error lists.
    out = []
    tried = []
    for row in X:
        pat = np.zeros(len(M.P[b]))
        pat[row[row >= 0]] = 1
        q = M.cond(b, pat)
        if any(np.max(np.abs(q - old)) < 0.015 for old in tried):
            continue
        tried.append(q)
        g, ok, _, _ = bp(M.H[1 - b], s, q, 20, 0.8)
        out.append(pivot(M.cols[1 - b], s, np.argsort(g), weights, 350, 40, 80)[0])
        if len(out) == n:
            break
    return out


class Expanded(Joint, sinter.CompiledDecoder):
    def __init__(self, dem):
        super().__init__(dem)
        self.beta, self.fast, self.scale = self.set["beta"], self.set["fast"], self.set["scale"]
        self.detectors, self.observables = dem.num_detectors, dem.num_observables
        self.left = np.array([min(c) + max(c) < self.ix.sum() for c in self.C[0]])

    def analyze(self, d, detail=False):
        # Fixed proposal stream per shot. No dependence on batch order or size.
        rng = np.random.default_rng(31)
        a, b = d[self.ix], d[~self.ix]
        y, f, p, z, e, r = marginal(self, d)
        quick = -1
        if f and e:
            # Check agreement between two convergent sector-conditioned BP passes.
            check,good,_,_=bp(self.H[0], a, p, 16, 0.68)
            if good and np.array_equal(y<0,check<0):
                quick = np.bitwise_xor.reduce(self.L[y<0],initial=0)
                if self.fast and not detail:
                    return quick
        w = cost(p)
        u = expit(
            -w + 0.38 * np.take(self.beta, np.searchsorted(edges, cost(self.P[0]) - w))
        )
        candidates = []

        def add(m, s, v, prior, weights, jitter=0, limit=100):
            if jitter:
                v = v + rng.normal(0, jitter, len(v))
            return pivot(self.cols[m], s, np.argsort(v), weights, 360, 64, limit)[0]

        raw = add(0, a, y, p, w)
        candidates.append(raw)
        for j in [1.0, 2.3, 3.2]:
            candidates.append(add(0, a, y, p, w, j))
        # Independent route through overlapping check windows, then a global solve.
        l0, l1 = window(self.H[0], a, u)
        win = np.where(self.left, l0, l1)
        candidates.append(add(0, a, win, u, cost(u)))
        yy, fc, _, _ = bp(self.H[0], a, u, 20, 0.68)
        candidates.append(add(0, a, yy, u, cost(u)))
        candidates.append(add(0, a, 0.55 * win + 0.45 * yy, u, cost(u), 1.3))
        P = np.vstack(candidates)
        if not len(P):
            return 0
        labels0 = np.bitwise_xor.reduce(self.labels[P], axis=1)
        hard = not f or not fc or not np.all(labels0 == labels0[0])
        if not hard and not detail:
            return labels0[0]
        side = [add(1, b, z, r, cost(r))]
        if hard:
            # Reverse the conditioning direction to open alternate basins.
            zi, *_ = bp(self.H[1], b, self.P[1], 28, 0.72)
            pi = self.cond(1, expit(-zi))
            yi, *_ = bp(self.H[0], a, pi, 28, 0.75)
            ri = self.cond(0, expit(-yy))
            zr, *_ = bp(self.H[1], b, ri, 32, 0.63)
            pr = self.cond(1, expit(-zr))
            yr, *_ = bp(self.H[0], a, pr, 32, 0.63)
            for v, h in [(yi, pi), (yr, pr), (yy, u), (y, p)]:
                for j in [0.0, 1.3, 2.4, 3.4]:
                    candidates.append(add(0, a, v, h, cost(h), j))
            for v, h in [(zi, self.P[1]), (zr, ri), (z, r)]:
                for j in [0.0, 1.3, 2.4, 3.4]:
                    side.append(add(1, b, v, h, cost(h), j))
        if hard:
            if not f or not fc:
                candidates += diversify(
                    self.H[0], self.cols[0], a, p, y, w, rng, 14
                )
            if not e:
                side += diversify(
                    self.H[1], self.cols[1], b, r, z, cost(r), rng, 5
                )
            A0, t0 = shortlist(np.vstack(candidates), w, 28, 12.0)
            side += exchange(self, 0, A0, b, cost(r), 4)
            if not any(map(len, side)):
                return labels0[0]
            B0, v0 = shortlist(np.vstack(side), cost(r), 28, 12.0)
            candidates += exchange(self, 1, B0, a, w, 5)
        A, t = shortlist(np.vstack(candidates), w, 96, 18.0)
        B, v = shortlist(np.vstack(side), cost(r), 72, 17.0)
        labels = np.bitwise_xor.reduce(self.labels[A], axis=1)
        m = match(A, B, rawcost(A, self.w[0]), rawcost(B, self.w[1]), self.W)
        sc = np.log(np.exp(m - m.max()).sum(1))

        def best(lab, q):
            return np.argmax(np.bincount(lab, weights=np.exp(q - q.max())))

        if not detail:
            return best(labels, sc*self.scale)

        def pick(xs, q):
            h, wt = shortlist(np.vstack(xs), q, 64, 14.0)
            return best(np.bitwise_xor.reduce(self.labels[h], axis=1), -wt)

        return [
            quick,
            int(labels0[0]),
            pick([raw], w),
            pick(candidates[:4], w),
            pick(candidates[:5], w),
            pick(candidates[:7], cost(u)),
            best(labels, -t),
            best(labels, sc),
            best(labels, 0.87 * sc - 0.13 * t),
            best(labels, 0.6 * sc - 0.4 * t),
            best(labels, sc * 0.8),
            f,
            e,
            hard,
            abs(y).min(),
        ], labels

    def decode_shots_bit_packed(self, *, bit_packed_detection_event_data):
        samples = np.unpackbits(
            bit_packed_detection_event_data, axis=1, bitorder="little"
        )[:, :self.detectors]
        out = np.empty((len(samples), (self.observables + 7) // 8), np.uint8)
        for i, d in enumerate(samples):
            label = int(self.analyze(d))
            for k in range(out.shape[1]):
                out[i, k] = (label >> (8 * k)) & 255

        return out


class PairedLists(sinter.Decoder):
    def compile_decoder_for_dem(self, *, dem):
        return Expanded(dem)


decoder = PairedLists()
