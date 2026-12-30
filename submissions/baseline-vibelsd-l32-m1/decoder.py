"""Pinned baseline decoders, each a sinter.Decoder.

The v0.1 baselines (RULES.md) are BP+OSD and BP+LSD at order 0 with the
serial BP schedule: minimum-sum, scaling 0.625, priors from the detector
error model, and an iteration count pinned when the suite is frozen.
PyMatching, BeliefMatching and `ebp_pymatching`, matching with weights from
extrinsic belief propagation, are the surface-task baselines, and `relaybp`,
Relay-BP through the relay-bp wheel, is the qLDPC tasks'. `bp_post(...)`
builds other settings (order, iterations, scaling, schedule) for the freeze
check that no retuned baseline clears the significance bar. `relay(...)` and
`pandemonium(...)` build known stronger methods for the same check: other
Relay-BP settings and a perturbed-prior ensemble (PanDEMonium, ported).
`pymatching_correlated` is PyMatching's own two-pass correlated matching, for
the same check on the surface task. The decoders in
ldpc.sinter_decoders (2.4.1) and beliefmatching (0.2.0) only implement
decode_via_files, so the compiled path is written here.
"""

import numpy as np
import pymatching as pymatching_lib  # `pymatching` below is the pinned baseline
import scipy.sparse as sp
import sinter
import relay_bp
from beliefmatching import BeliefMatching
from ldpc import BpDecoder, BpLsdDecoder, BpOsdDecoder

# max_iter was pinned by the freeze measurements (suite.json "max_iter").
BP = dict(bp_method="minimum_sum", ms_scaling_factor=0.625, max_iter=30, schedule="serial")


def dem_matrices(dem):
    """Check matrix, observable matrix, and priors, one column per mechanism."""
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
    shape = lambda n: (n, j)
    H = sp.csr_matrix((np.ones(len(rows), np.uint8), (rows, cols)), shape(dem.num_detectors))
    L = sp.csr_matrix((np.ones(len(orows), np.uint8), (orows, ocols)), shape(dem.num_observables))
    return H, L, np.array(probs)


class _Compiled(sinter.CompiledDecoder):
    def __init__(self, dem, make):
        self.H, self.L, probs = dem_matrices(dem)
        self.nd, self.no = dem.num_detectors, dem.num_observables
        self.dec = make(self.H, probs)

    def decode_shots_bit_packed(self, *, bit_packed_detection_event_data):
        dets = np.unpackbits(bit_packed_detection_event_data, axis=1, bitorder="little")[:, : self.nd]
        out = np.zeros((len(dets), self.no), dtype=np.uint8)
        for i, s in enumerate(dets):
            out[i] = (self.L @ self.dec.decode(s)) % 2
        return np.packbits(out, axis=1, bitorder="little")


class _Baseline(sinter.Decoder):
    def __init__(self, make):
        self.make = make

    def compile_decoder_for_dem(self, *, dem):
        return _Compiled(dem, self.make)


def bp_post(post="lsd", order=0, method=None, **bp):
    """A BP+OSD or BP+LSD sinter decoder. Defaults are the pinned v0.1 baselines; keyword
    arguments override the BP settings (max_iter, ms_scaling_factor, schedule, bp_method)."""
    settings = {**BP, **bp}
    if post == "osd":
        m = method or ("osd_0" if order == 0 else "osd_cs")
        return _Baseline(lambda H, p: BpOsdDecoder(H, error_channel=list(p), **settings, osd_method=m, osd_order=order))
    if post == "lsd":
        m = method or ("lsd_0" if order == 0 else "lsd_cs")
        return _Baseline(lambda H, p: BpLsdDecoder(H, error_channel=list(p), **settings, lsd_method=m, lsd_order=order))
    raise ValueError(post)


bposd = bp_post("osd")   # serial BP+OSD-0, pinned
bplsd = bp_post("lsd")   # serial BP+LSD-0, pinned; the time cap is 10x its measured time
bp = _Baseline(lambda H, p: BpDecoder(H, error_channel=list(p), **BP))
# Matching needs a graphlike model, so these only run on the surface tasks.
pymatching = sinter.BUILT_IN_DECODERS["pymatching"]


class _CompiledBeliefMatching(sinter.CompiledDecoder):
    def __init__(self, dem):
        self.nd, self.no = dem.num_detectors, dem.num_observables
        self.dec = BeliefMatching.from_detector_error_model(dem, max_bp_iters=20)

    def decode_shots_bit_packed(self, *, bit_packed_detection_event_data):
        dets = np.unpackbits(bit_packed_detection_event_data, axis=1, bitorder="little")[:, : self.nd]
        out = np.asarray(self.dec.decode_batch(dets), dtype=np.uint8).reshape(len(dets), self.no)
        return np.packbits(out, axis=1, bitorder="little")


class _BeliefMatching(sinter.Decoder):
    def compile_decoder_for_dem(self, *, dem):
        return _CompiledBeliefMatching(dem)


beliefmatching = _BeliefMatching()


class _CompiledCorrelatedMatching(sinter.CompiledDecoder):
    def __init__(self, dem):
        self.no = dem.num_observables
        self.dec = pymatching_lib.Matching.from_detector_error_model(dem, enable_correlations=True)

    def decode_shots_bit_packed(self, *, bit_packed_detection_event_data):
        out = self.dec.decode_batch(bit_packed_detection_event_data, bit_packed_shots=True,
                                    bit_packed_predictions=True, enable_correlations=True)
        return np.asarray(out, dtype=np.uint8).reshape(len(bit_packed_detection_event_data), (self.no + 7) // 8)


class _CorrelatedMatching(sinter.Decoder):
    def compile_decoder_for_dem(self, *, dem):
        return _CompiledCorrelatedMatching(dem)


# Two-pass correlated matching (PyMatching 2, enable_correlations): a candidate of the
# baseline-strength check on the surface task, not a pinned baseline.
pymatching_correlated = _CorrelatedMatching()


# ---------------------------------------------------------------- extrinsic BP and matching
#
# EBP + PyMatching: Tobias and Placke, "Information-Optimal Correlated Decoding of Quantum LDPC Codes"
# (arXiv:2612.29412), Algorithm 1. Pinned on the surface task (`ebpmatching` in suite.json) after the
# baseline-strength check confirmed it. The authors have not published their code: this is the reimplementation of the entry
# submissions/ebp-pymatching/decoder.py, without its fallback for models with no graphlike decomposition.
# Source model: one variable z_h per error, with its prior. Target model: the distinct graphlike
# components, one variable x_e each. Damped sum-product runs on the detector checks and on the map checks
# (x_e + the errors that contain e = 0), with flat priors on x. The message from its map check to x_e, which
# leaves out what x_e itself sent, is the weight of e for that shot, and PyMatching decodes with those.
# An error with one component never changes its message, so it is a constant on its map check.
EBP_ITERS = 20  # the paper's surface-code setting, as is the damping
EBP_DAMPING = 0.5
EBP_WMAX = 30.0
EBP_BATCH = 256
EBP_P_MIN, EBP_P_MAX = 1e-12, 0.5 - 1e-9


def _ebp_components(dem):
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
        p = min(max(inst.args_copy()[0], EBP_P_MIN), EBP_P_MAX)
        errors.append((p, [c for c in comps if c[0] or c[1]]))
    return errors


class _EBP:
    """Per-shot weights from extrinsic BP. Raises ValueError if the model is not graphlike."""

    def __init__(self, dem):
        self.nd, self.no = dem.num_detectors, dem.num_observables
        errors = [e for e in _ebp_components(dem) if e[1]]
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
        tiny, top, alpha = f32(1e-6), f32(1 - 6e-8), f32(EBP_DAMPING)
        c2v = np.zeros((len(self.chk), B), f32)
        for _ in range(EBP_ITERS):
            v2c = np.clip(self.prior + (self.Sv @ c2v)[self.var] - c2v, -30, 30)
            t = np.tanh(v2c * f32(0.5))
            t = np.where(np.abs(t) < tiny, np.where(t < 0, -tiny, tiny), t)  # keeps the division defined
            y = (np.multiply.reduceat(t, self.starts, axis=0) * sgn)[self.chk] / t
            y = np.clip(y, -top, top)
            c2v = alpha * c2v + (1 - alpha) * np.log((1 + y) / (1 - y))
        return c2v[self.map_edge]

    def matching(self, w):
        w = np.clip(w, 0.0, EBP_WMAX).astype(np.float64)
        return pymatching_lib.Matching.from_check_matrix(
            self.Hm, weights=w, faults_matrix=self.Lm, merge_strategy="smallest-weight")


class _CompiledEBP(sinter.CompiledDecoder):
    def __init__(self, ebp):
        self.ebp = ebp

    def decode_shots_bit_packed(self, *, bit_packed_detection_event_data):
        e = self.ebp
        packed = bit_packed_detection_event_data
        dets = np.unpackbits(packed, axis=1, bitorder="little")[:, : e.nd]
        out = np.zeros((len(dets), e.no), dtype=np.uint8)
        todo = np.flatnonzero(dets.any(axis=1))  # an empty syndrome decodes to no flip
        for i in range(0, len(todo), EBP_BATCH):
            idx = todo[i : i + EBP_BATCH]
            w = e.weights(dets[idx])
            for j, s in enumerate(idx):
                out[s] = e.matching(w[:, j]).decode(dets[s])
        return np.packbits(out, axis=1, bitorder="little")


class _EBPMatching(sinter.Decoder):
    def compile_decoder_for_dem(self, *, dem):
        return _CompiledEBP(_EBP(dem))


ebp_pymatching = _EBPMatching()

# ---------------------------------------------------------------- Relay-BP
#
# Relay-BP (Müller et al., arXiv:2506.01779) through the relay-bp wheel's Rust decoder: 80
# pre-iterations, then up to 300 relay legs of 60 iterations with memory strengths drawn from an
# interval, stopping after `stop_nconv` solutions. The settings are PanDEMonium's for the nearest
# case it ran (github.com/positivetechnologylab/PanDEMonium @ ca464fa, `configs/`):
# - qLDPC tasks: its [[72,12,6]] runs (`configs/bb72_ler/p0.002.toml`): gamma0 0.35, [-0.199, 0.456];
# - the surface task: its distance-7 surface runs at p = 0.002, the same code, distance and rate as
#   surface-memory.49-1-7 (`configs/surface_d7_ler/p0.002.toml`): gamma0 0.65, [-0.210, 0.715].
RELAY = dict(alpha=1.0, gamma0=0.35, pre_iter=80, num_sets=300, set_max_iter=60,
             gamma_dist_interval=(-0.19860841075767474, 0.45604777171321076), stop_nconv=1, seed=0)
RELAY_SURFACE = dict(RELAY, gamma0=0.65, gamma_dist_interval=(-0.21047702455553197, 0.715367475837739))


class _RelayMember:
    """One Relay-BP decoder: decode(syndrome) -> (correction, iterations)."""

    def __init__(self, H, p, **kw):
        self.dec = relay_bp.RelayDecoderF64(H, np.ascontiguousarray(p, dtype=np.float64), **{**RELAY, **kw})

    def decode(self, s):
        r = self.dec.decode_detailed(np.ascontiguousarray(s, dtype=np.uint8))
        return np.asarray(r.decoding, dtype=np.uint8), int(r.iterations)


class _Single:
    def __init__(self, member):
        self.member = member

    def decode(self, s):
        return self.member.decode(s)[0]


def relay(**kw):
    """A Relay-BP sinter decoder; keyword arguments override RELAY."""
    return _Baseline(lambda H, p: _Single(_RelayMember(H, p, **kw)))


# Relay-BP, pinned on the qLDPC tasks (`relaybp` in suite.json) after the baseline-strength check
# confirmed it: the tuning's pick, relay_n30_g010_bb, with 300 legs. Settings beyond it were not measured.
relaybp = relay(stop_nconv=30, gamma0=0.1)


# ---------------------------------------------------------------- VibeLSD


def vibelsd_with(**kw):
    """A VibeLSD decoder: serial BP members with shuffled schedules, LSD-0 behind them (vibelsd.py). Not a v0.1 baseline."""
    def make(H, p):
        return VibeLSD(H, p, **kw)
    return _Baseline(make)


# A candidate for the color code of v0.2 (issue #181), with the paper's settings, then other ensemble sizes and numbers of
# solutions to stop at: vibelsd_l<members>_m<solutions>.
vibelsd = vibelsd_with(size=32, stop=5)
VIBELSD_GRID = ((8, 1), (32, 1), (64, 10), (128, 40))
for _l, _m in VIBELSD_GRID:
    globals()[f"vibelsd_l{_l}_m{_m}"] = vibelsd_with(size=_l, stop=_m)
del _l, _m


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
        self.decode(np.arange(H.shape[0]) == 0)  # compiles the loops now, so no shot pays for it

    def decode(self, syndrome):
        best, mean = np.zeros(self.n, np.uint8), np.zeros(self.n)
        syndrome = np.asarray(syndrome).astype(np.uint8)
        if not syndrome.any() or _ensemble(syndrome, self.orders, self.stop, *self.graph, *self.settings, best, mean):
            return best
        self.lsd.update_channel_probs(1 / (1 + np.exp(mean * (LLR_RANGE / np.abs(mean).max()))))
        return self.lsd.decode(syndrome)


vibelsd_l32_m1 = vibelsd_with(size=32, stop=1)

# The entry point named in submission.json.
decoder = vibelsd_l32_m1
