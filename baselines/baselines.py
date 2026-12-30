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
        from vibelsd import VibeLSD  # here, so that the pinned baselines never load numba
        return VibeLSD(H, p, **kw)
    return _Baseline(make)


# A candidate for the color code of v0.2 (issue #181), with the paper's settings, then other ensemble sizes and numbers of
# solutions to stop at: vibelsd_l<members>_m<solutions>.
vibelsd = vibelsd_with(size=32, stop=5)
VIBELSD_GRID = ((8, 1), (32, 1), (64, 10), (128, 40))
for _l, _m in VIBELSD_GRID:
    globals()[f"vibelsd_l{_l}_m{_m}"] = vibelsd_with(size=_l, stop=_m)
del _l, _m


# Variants for the freeze measurements' max_iter sweep and timing: bplsd_iter100, bposd_iter1000, ...
SWEEP_ITERS = (30, 100, 300, 1000)
for _k in SWEEP_ITERS:
    globals()[f"bplsd_iter{_k}"] = bp_post("lsd", max_iter=_k)
    globals()[f"bposd_iter{_k}"] = bp_post("osd", max_iter=_k)
del _k


# Retuned BP+OSD and BP+LSD for the baseline-strength check (RULES.md, "Baselines"): combination-sweep
# post-processing at higher orders, more iterations, and other min-sum scaling factors.
for _k in (7, 10):
    globals()[f"bposd_cs{_k}"] = bp_post("osd", order=_k)
    globals()[f"bplsd_cs{_k}"] = bp_post("lsd", order=_k)
bposd_cs7_iter100 = bp_post("osd", order=7, max_iter=100)
bplsd_cs7_iter100 = bp_post("lsd", order=7, max_iter=100)
for _s in (0.5, 0.75, 0.875, 1.0):
    globals()[f"bplsd_s{int(_s * 1000):04d}"] = bp_post("lsd", ms_scaling_factor=_s)
    globals()[f"bposd_cs7_s{int(_s * 1000):04d}"] = bp_post("osd", order=7, ms_scaling_factor=_s)
del _k, _s


# ---------------------------------------------------------------- Relay-BP variants and ensemble members

class _LdpcMember:
    """One ldpc decoder (BP+LSD or BP+OSD): decode(syndrome) -> (correction, iterations)."""

    def __init__(self, H, p, post="lsd", order=0, **bp):
        settings = {**BP, **bp}
        if post == "osd":
            self.dec = BpOsdDecoder(H, error_channel=list(p), **settings,
                                    osd_method="osd_0" if order == 0 else "osd_cs", osd_order=order)
        else:
            self.dec = BpLsdDecoder(H, error_channel=list(p), **settings,
                                    lsd_method="lsd_0" if order == 0 else "lsd_cs", lsd_order=order)
        self.n = H.shape[1]

    def decode(self, s):
        if not s.any():  # ldpc skips BP here and leaves `iter` stale
            return np.zeros(self.n, dtype=np.uint8), 1
        return np.asarray(self.dec.decode(s), dtype=np.uint8), int(self.dec.iter)


relay_nconv1 = relay(stop_nconv=1)
relay_nconv5 = relay(stop_nconv=5)
relay_surface_nconv1 = relay(**{**RELAY_SURFACE, "stop_nconv": 1})
relay_surface_nconv5 = relay(**{**RELAY_SURFACE, "stop_nconv": 5})

# The Relay-BP tuning grid (freeze/sweep.py tune): before a Relay-BP setting can be pinned, each task
# picks its best setting from this grid on shots of its own seed range, and the pick is confirmed on
# held-out shots. Names: relay_n<stop_nconv>_g<gamma0 x 100>_<interval>, the interval being "bb"
# (the [[72,12,6]] one) or "sf" (the surface one).
RELAY_INTERVALS = {"bb": RELAY["gamma_dist_interval"], "sf": RELAY_SURFACE["gamma_dist_interval"]}
RELAY_GRID = {f"relay_n{n}_g{int(g * 100):03d}_{iv}": dict(RELAY, stop_nconv=n, gamma0=g, gamma_dist_interval=span)
              for n in (1, 3, 5, 10) for g in (0.1, 0.35, 0.65) for iv, span in RELAY_INTERVALS.items()}
for _name, _kw in RELAY_GRID.items():
    globals()[_name] = relay(**_kw)
del _name, _kw
# `relaybp` with the surface interval: the 10x pick on [[102,8,6]] (scouting/v02/RANKED.md).
relay_n30_g010_sf = relay(stop_nconv=30, gamma0=0.1, gamma_dist_interval=RELAY_SURFACE["gamma_dist_interval"])
# Timed for v0.3 on transversal-cnot.50-2-5 (freeze/scout_v03.json), not a baseline.
relay_n20_g010_sf = relay(stop_nconv=20, gamma0=0.1, gamma_dist_interval=RELAY_SURFACE["gamma_dist_interval"])


# ---------------------------------------------------------------- PanDEMonium
#
# Ported from PanDEMonium (DiBrita, Lindenbaum, Ludmir, Román-García, Lange and Patel, arXiv:2612.17800),
# https://github.com/positivetechnologylab/PanDEMonium at commit ca464fa60f7914d00949b0aae3f889e534d0e3a6,
# perturbation_bp/ensemble.py (PerturbationEnsemble, perturbation_directions), Apache License 2.0.
# Adapted: members are this module's ldpc and Relay-BP decoders; only the default U(-1, 1) directions.
#
# `size` copies of a decoder each get the priors clip(p + delta * u_j), with directions u_j drawn once
# from U(-1, 1) per mechanism by numpy's default_rng(seed). Every copy decodes the syndrome; the copy
# whose correction reproduces the syndrome in the fewest iterations wins (ties to the lower index),
# and when none does, the first copy's correction is used.


class _Ensemble:
    def __init__(self, H, p, make_member, size, delta, seed):
        rng = np.random.default_rng(seed)
        dirs = [rng.uniform(-1.0, 1.0, size=len(p)) for _ in range(size)]
        self.H = H
        self.members = [make_member(H, np.clip(p + delta * u, 1e-12, 1 - 1e-12)) for u in dirs]

    def decode(self, s):
        best, best_iters, first = None, None, None
        for m in self.members:
            corr, iters = m.decode(s)
            if first is None:
                first = corr
            if np.array_equal((self.H @ corr.astype(np.int64)) % 2, s) and (best_iters is None or iters < best_iters):
                best, best_iters = corr, iters
        return first if best is None else best


def pandemonium(member="relay", size=8, delta=1e-4, ensemble_seed=1, **kw):
    """A PanDEMonium ensemble of `size` Relay-BP (member="relay") or ldpc ("lsd", "osd") decoders.

    `ensemble_seed` draws the perturbations (upstream's experiment seed, 1); every other keyword goes
    to each member, so a member's own `seed` (Relay-BP's, 0) cannot replace it."""
    if member == "relay":
        make = lambda H, p: _RelayMember(H, p, **kw)
    else:
        make = lambda H, p: _LdpcMember(H, p, post=member, **kw)
    return _Baseline(lambda H, p: _Ensemble(H, p, make, size, delta, ensemble_seed))


# PanDEMonium's own ensemble settings, per case (github.com/positivetechnologylab/PanDEMonium @ ca464fa):
# - Relay-BP members, qLDPC: 8 members at delta 1e-4 (`configs/bb72_ler/p0.002.toml`);
# - Relay-BP members, surface: 8 members at delta 1e-3 (`configs/surface_d7_ler/p0.002.toml`);
# - BP+LSD and BP+OSD members: 8 at delta 2.154e-3, its BP and BP+OSD ensembles' value
#   (`configs/bb72_bp_ler/p0.002.toml`, `configs/bb72_bposd_ler/p0.002.toml`). Its members there run
#   1,000 iterations, far over this cap, so the members here are the pinned serial BP+LSD-0 and
#   BP+OSD-CS7 at max_iter 30; only delta and the ensemble size are upstream's.
PDM_LDPC_DELTA = 2.1544346900318843e-03
pdm_relay_nconv1 = pandemonium("relay", stop_nconv=1)
pdm_relay_nconv5 = pandemonium("relay", stop_nconv=5)
pdm_relay_surface_nconv1 = pandemonium("relay", delta=1e-3, **{**RELAY_SURFACE, "stop_nconv": 1})
pdm_relay_surface_nconv5 = pandemonium("relay", delta=1e-3, **{**RELAY_SURFACE, "stop_nconv": 5})
pdm_bplsd = pandemonium("lsd", delta=PDM_LDPC_DELTA)
pdm_bposd_cs7 = pandemonium("osd", order=7, delta=PDM_LDPC_DELTA)
