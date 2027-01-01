"""fFTFM-S, the factorized flat tracking forecast memory decoder of Cai, Rübenacke and Gross
(arXiv:2612.06457v2), written from the paper's equations. Zero-exit burst is off.

Choices the paper leaves open, made here before looking at any result:
- one uniform draw per variable and cycle is shared by its edge forecasts (the paper says so); the marginal has its own;
- a degree-1 variable's edge keeps its previous output while the check agrees with it, else redraws from the prior;
- the prior cost that ranks solutions uses the unscaled priors;
- every shot's random stream is seeded from its own syndrome, so predictions do not depend on shot order.
"""

import hashlib

import numba as nb
import numpy as np

GROSS = dict(edge=(2, 9), marg=(3, 9), nds=1.0, sat=6, cycles=768)  # Table 1, [[144,12,12]], p = 0.003 to 0.005


@nb.njit(nb.uint64(nb.uint64[:]), inline="always")
def _next(s):  # xoroshiro128+
    a, b = s[0], s[1]
    r = a + b
    b ^= a
    s[0] = ((a << np.uint64(24)) | (a >> np.uint64(40))) ^ b ^ (b << np.uint64(16))
    s[1] = (b << np.uint64(37)) | (b >> np.uint64(27))
    return r


@nb.njit(nb.float32(nb.uint64), inline="always")
def _unit(r):
    return np.float32(r >> np.uint64(40)) * np.float32(2.0 ** -24)


@nb.njit(cache=True)
def decode(vptr, echk, cptr, cvar, p, cost, lmask, be, bm, sat, syn, cycles, attempts, stop, rng, sol_cost, sol_obs, sol_cyc):
    """Independent attempts until `stop` valid corrections. Returns (solutions, attempts used, total cycles,
    observables of the fewest-unsatisfied final decision). sol_cyc holds the running cycle count at each solution."""
    n, m, ne = len(p), len(syn), len(echk)
    msg = np.empty(ne, np.uint8)       # variable-to-check bit, also the edge's previous output
    th = np.empty(ne, np.float32)
    thm = np.empty(n, np.float32)
    zprev = np.empty(n, np.uint8)
    cnt = np.empty(n, np.int8)
    par = np.empty(m, np.uint8)        # syndrome xor the parity of the messages into each check
    new = np.empty(m, np.uint8)
    res = np.empty(m, np.uint8)
    half, one = np.float32(0.5), np.float32(1.0)
    # An idle variable had only 0 outputs, and its prior bit and the majority of every edge's checks are 0 again: all its
    # outputs are 0 and its memories only decay. Count those decays and apply them when the variable next needs them.
    # Exact up to rounding, and most variables are idle. kz counts a variable's checks with odd parity.
    kz = np.empty(n, np.uint8)
    pend = np.empty(n, np.int32)
    busy = np.empty(n, np.uint8)       # whether any of the variable's messages is 1
    pe, pm = np.empty((17, 256), np.float32), np.empty((17, 256), np.float32)
    for i in range(17):
        for t in range(256):
            pe[i, t] = pm[i, t] = (1 - i / 16) ** t
    exact = True                       # learning rates that are multiples of 1/16 use the tables
    for j in range(n):
        exact = exact and be[j] * 16 == np.floor(be[j] * 16) and bm[j] * 16 == np.floor(bm[j] * 16)
    found, total, best_bad, best_obs = 0, 0, m + 1, np.uint64(0)
    a = 0
    while a < attempts and found < stop:
        a += 1
        par[:] = syn
        th[:] = half
        thm[:] = half
        cnt[:] = 0
        zprev[:] = 0
        pend[:] = 0
        for j in range(n):
            x = np.uint8(_unit(_next(rng)) < p[j])
            busy[j] = x
            for e in range(vptr[j], vptr[j + 1]):
                msg[e] = x
                par[echk[e]] ^= x
        for t in range(cycles):
            total += 1
            new[:] = syn
            res[:] = syn
            obs = np.uint64(0)
            c = 0.0
            kz[:] = 0
            for i in range(m):
                if par[i]:
                    for e in range(cptr[i], cptr[i + 1]):
                        kz[cvar[e]] += 1
            for j in range(n):
                lo, hi = vptr[j], vptr[j + 1]
                d = hi - lo
                pj = p[j]
                r = _next(rng)
                x = np.int64(_unit(r) < pj)
                k = 0
                if busy[j]:
                    for e in range(lo, hi):
                        k += par[echk[e]] ^ msg[e]
                else:
                    k = np.int64(kz[j])
                if x == 0 and d > 1 and (k == 0 or (not busy[j] and 2 * k < d - 1 and (t == 0 or zprev[j] == 0))):
                    pend[j] += 1
                    if busy[j]:
                        busy[j] = 0
                        for e in range(lo, hi):
                            msg[e] = 0
                    zprev[j] = 0
                    cnt[j] = max(-sat, cnt[j] - 1)
                    if cnt[j] >= 0:
                        for e in range(lo, hi):
                            res[echk[e]] ^= 1
                        obs ^= lmask[j]
                        c += cost[j]
                    continue
                if pend[j]:
                    i = min(pend[j], 255)
                    g = pe[np.int64(be[j] * 16 + half), i] if exact else (one - be[j]) ** i
                    for e in range(lo, hi):
                        th[e] *= g
                    thm[j] *= pm[np.int64(bm[j] * 16 + half), i] if exact else (one - bm[j]) ** i
                    pend[j] = 0
                r = _next(rng)
                any1 = np.uint8(0)
                # Bernoulli(p th / (p th + (1-p)(1-th))) as u (p th + (1-p)(1-th)) < p th
                u = _unit(r)
                um = np.float32((r >> np.uint64(8)) & np.uint64(0xFFFF)) * np.float32(2.0 ** -16)
                q = d - 1
                b = be[j]
                if q == 0:
                    e = lo
                    y = msg[e]
                    if (par[echk[e]] ^ y) != y:
                        y = np.uint8(u < pj)
                    msg[e] = y
                    any1 |= y
                    new[echk[e]] ^= y
                else:
                    for e in range(lo, hi):
                        old = msg[e]
                        ke = k - np.int64(par[echk[e]] ^ old)
                        s = ke + x
                        w = 2 * s - (q + 1)
                        if s == 0:
                            y = np.uint8(0)
                        elif s == q + 1:
                            y = np.uint8(1)
                        elif w > 0 and old == 1:
                            y = np.uint8(1)
                        elif w < 0 and old == 0:
                            y = np.uint8(0)
                        else:
                            g = pj * th[e]
                            y = np.uint8(u * (g + (one - pj) * (one - th[e])) < g)
                        if 2 * ke > q:
                            th[e] += b * (one - th[e])
                        elif 2 * ke < q:
                            th[e] -= b * th[e]
                        msg[e] = y
                        any1 |= y
                        new[echk[e]] ^= y
                busy[j] = any1
                s = k + x
                w = 2 * s - (d + 1)
                if s == 0:
                    z = 0
                elif s == d + 1:
                    z = 1
                elif w > 0 and (t == 0 or zprev[j] == 1):
                    z = 1
                elif w < 0 and (t == 0 or zprev[j] == 0):
                    z = 0
                else:
                    g = pj * thm[j]
                    z = 1 if um * (g + (one - pj) * (one - thm[j])) < g else 0
                if 2 * k > d:
                    thm[j] += bm[j] * (one - thm[j])
                elif 2 * k < d:
                    thm[j] -= bm[j] * thm[j]
                zprev[j] = z
                v = cnt[j] + 2 * z - 1
                cnt[j] = min(sat, max(-sat, v))
                if cnt[j] >= 0:
                    for e in range(lo, hi):
                        res[echk[e]] ^= 1
                    obs ^= lmask[j]
                    c += cost[j]
            par, new = new, par
            bad = 0
            for i in range(m):
                bad += res[i]
            if bad == 0:
                sol_cost[found], sol_obs[found], sol_cyc[found] = c, obs, total
                found += 1
                break
        else:
            if bad < best_bad:
                best_bad, best_obs = bad, obs
    return found, a, total, best_obs


class FTFM:
    """H and L as scipy CSR matrices, probs the mechanisms' priors."""

    def __init__(self, H, L, probs, edge=(2, 9), marg=(3, 9), nds=1.0, sat=6, cycles=768, attempts=600, stop=3, salt=0):
        C = H.tocsc()
        C.sort_indices()
        self.vptr, self.echk = C.indptr.astype(np.int64), C.indices.astype(np.int32)
        R = H.tocsr()
        self.cptr, self.cvar = R.indptr.astype(np.int64), R.indices.astype(np.int32)
        d = np.diff(self.vptr)
        llr = np.log((1 - probs) / probs)
        self.cost = llr
        self.p = (1 / (1 + np.exp(nds * llr))).astype(np.float32)
        self.be = (np.minimum(d + edge[0], edge[1]) / 16).astype(np.float32)
        self.bm = (np.minimum(d + marg[0], marg[1]) / 16).astype(np.float32)
        self.lmask = np.zeros(H.shape[1], np.uint64)
        O = L.tocoo()
        for r, c in zip(O.row, O.col):
            self.lmask[c] ^= np.uint64(1 << int(r))
        self.sat, self.cycles, self.attempts, self.stop, self.salt = sat, cycles, attempts, stop, salt

    def solutions(self, syn):
        """(costs, observable masks, running cycle counts, attempts, cycles, fallback mask) of one shot."""
        syn = np.ascontiguousarray(syn, dtype=np.uint8)
        h = hashlib.sha256(syn.tobytes() + str(self.salt).encode()).digest()
        rng = np.frombuffer(h[:16], np.uint64).copy()
        rng[0] |= np.uint64(1)
        c, o, y = np.zeros(self.stop), np.zeros(self.stop, np.uint64), np.zeros(self.stop, np.int64)
        f, a, t, fb = decode(self.vptr, self.echk, self.cptr, self.cvar, self.p, self.cost, self.lmask, self.be, self.bm, self.sat, syn,
                             self.cycles, self.attempts, self.stop, rng, c, o, y)
        return c[:f], o[:f], y[:f], a, t, fb
