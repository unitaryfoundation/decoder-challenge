"""VibeLSD: an ensemble of serial BP decoders with LSD-0 behind it, a v0.2 baseline candidate for the color code (#181).

Koutsioumpas, Noszko, Sayginel, Webster and Roffe, "Colour Codes Reach Surface Code Performance using Vibe
Decoding" (arXiv:2508.15743), section III.4. The authors published no decoder code, so this is written from the paper:

- `size` min-sum BP members decode the syndrome one after another, each with its own random serial schedule;
- after `stop` of them converge the rest are skipped, and the most likely correction by the model's priors wins;
- if none converges, the members' log-likelihood ratios, each divided by its norm, are averaged, and LSD-0 decodes with them.

Its settings up to distance 11 are 32 members of 20 iterations and stop = 5, with unscaled min-sum. It ran the serial BP of
the ldpc package, which scans a whole check for every message. _bp gives the same messages from the two smallest ones it
keeps per check, which is much faster on a color code model, where a check has well over 100 errors
(tests/test_vibelsd.py compares the two).

baselines.py imports this module only when such a decoder is compiled: numba takes a while to load and to compile.
"""

import numba as nb
import numpy as np
from ldpc import BpLsdDecoder

LLR_RANGE = 30.0  # the averaged ratios are scaled to this largest value before LSD: only their order matters to it


@nb.njit
def _scan(c, start, member, size, low, low2, at, at2):
    """The two smallest message sizes of check c, and the edges they are on."""
    x = y = np.inf
    ex = ey = -1
    for k in range(start[c], start[c + 1]):
        e = member[k]
        if size[e] < x:
            y, ey, x, ex = x, ex, size[e], e
        elif size[e] < y:
            y, ey = size[e], e
    low[c], low2[c], at[c], at2[c] = x, y, ex, ey


@nb.njit
def _bp(syndrome, order, col, check, start, member, prior, scale, iterations, llr, hard):
    """Serial min-sum BP over the errors in `order`. Fills llr and hard, and returns whether hard gives the syndrome.

    Edges are numbered error by error: error v has edges col[v] to col[v + 1], and check[e] is the detector of edge e.
    member[start[c] : start[c + 1]] are the edges of detector c. size and neg hold each error-to-check message."""
    size, neg, back = np.empty(len(check)), np.empty(len(check), np.uint8), np.empty(len(check))
    out = np.empty(len(check))
    parity, wrong = syndrome.copy(), syndrome.copy()
    n = len(syndrome)
    low, low2, at, at2 = np.empty(n), np.empty(n), np.empty(n, np.int64), np.empty(n, np.int64)
    left = 0
    for c in range(n):
        left += wrong[c]
    hard[:] = 0
    for v in range(len(prior)):
        for e in range(col[v], col[v + 1]):
            size[e], neg[e] = abs(prior[v]), prior[v] <= 0
            parity[check[e]] ^= neg[e]
    for c in range(n):
        _scan(c, start, member, size, low, low2, at, at2)
    for _ in range(iterations):
        for v in order:
            total = prior[v]
            for e in range(col[v], col[v + 1]):
                c = check[e]
                m = scale * (low2[c] if at[c] == e else low[c])
                back[e] = -m if parity[c] ^ neg[e] else m
                out[e] = total
                total += back[e]
            llr[v] = total
            if (total <= 0) != hard[v]:
                hard[v] ^= 1
                for e in range(col[v], col[v + 1]):
                    wrong[check[e]] ^= 1
                    left += 1 if wrong[check[e]] else -1
            # What the error tells a check leaves out what that check said. It is summed from both sides, as ldpc does,
            # not subtracted: unscaled messages often cancel exactly, and rounding would then decide the sign.
            later = 0.0
            for e in range(col[v + 1] - 1, col[v] - 1, -1):
                message = out[e] + later
                later += back[e]
                c, new, old = check[e], abs(message), size[e]
                if (message <= 0) != neg[e]:
                    neg[e] ^= 1
                    parity[c] ^= 1
                size[e] = new
                if at[c] == e and new <= low2[c]:
                    low[c] = new
                elif new < low[c]:
                    low2[c], at2[c], low[c], at[c] = low[c], at[c], new, e
                elif at[c] == e or (at2[c] == e and new > old):  # one of the two smallest grew: look for its successor
                    _scan(c, start, member, size, low, low2, at, at2)
                elif at2[c] == e or new < low2[c]:
                    low2[c], at2[c] = new, e
        if left == 0:
            return True
    return False


@nb.njit
def _ensemble(syndrome, orders, stop, col, check, start, member, prior, scale, iterations, best, mean):
    """Run the members in turn. Returns how many converged, with the most likely correction in best, or else 0, with
    the sum of their normalised log-likelihood ratios in mean."""
    llr, hard = np.empty(len(prior)), np.empty(len(prior), np.uint8)
    found, lowest = 0, np.inf
    for order in orders:
        if _bp(syndrome, order, col, check, start, member, prior, scale, iterations, llr, hard):
            found += 1
            cost = 0.0
            for v in range(len(prior)):
                if hard[v]:
                    cost += prior[v]
            if cost < lowest:
                lowest = cost
                best[:] = hard
            if found == stop:
                break
        elif found == 0:
            mean += llr / np.sqrt((llr * llr).sum())
    return found


class VibeLSD:
    """decode(syndrome) -> correction, for a check matrix H and the priors p of its columns."""

    def __init__(self, H, p, size=32, stop=5, iterations=20, scale=1.0, seed=0):
        csc = H.tocsc()
        csc.sort_indices()
        self.n = H.shape[1]
        col, check = csc.indptr.astype(np.int64), csc.indices.astype(np.int64)
        member = np.argsort(check, kind="stable")
        start = np.concatenate([[0], np.cumsum(np.bincount(check, minlength=H.shape[0]))]).astype(np.int64)
        p = np.clip(np.asarray(p, dtype=np.float64), 1e-15, 1 - 1e-15)
        rng = np.random.default_rng(seed)
        self.orders = np.array([rng.permutation(self.n) for _ in range(size)])
        self.graph = (col, check, start, member, np.log((1 - p) / p))
        self.stop, self.settings = stop, (float(scale), iterations)
        # ldpc has no LSD that takes given ratios. One BP iteration with vanishing messages leaves them as they are.
        self.lsd = BpLsdDecoder(H, error_channel=list(p), bp_method="minimum_sum", ms_scaling_factor=1e-9, max_iter=1,
                                schedule="parallel", lsd_method="lsd_0", lsd_order=0)
        # Compiles the loops now, so no shot pays for it. The syndrome is a real fault's: LSD never returns on one that no
        # fault set produces, such as a lone detector of a code with redundant checks.
        self.decode(H[:, [int(np.argmax(np.diff(csc.indptr) > 0))]].toarray().ravel())

    def decode(self, syndrome):
        best, mean = np.zeros(self.n, np.uint8), np.zeros(self.n)
        syndrome = np.asarray(syndrome).astype(np.uint8)
        if not syndrome.any() or _ensemble(syndrome, self.orders, self.stop, *self.graph, *self.settings, best, mean):
            return best
        self.lsd.update_channel_probs(1 / (1 + np.exp(mean * (LLR_RANGE / np.abs(mean).max()))))
        return self.lsd.decode(syndrome)
