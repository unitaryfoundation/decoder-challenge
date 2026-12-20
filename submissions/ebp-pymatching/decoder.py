"""EBP + PyMatching: extrinsic belief propagation reweights a matching graph for each shot.

Method: Tobias and Placke, "Information-Optimal Correlated Decoding of Quantum LDPC
Codes" (arXiv:2612.29412), Algorithm 1, applied to a detector error model whose errors
are decomposed into graphlike components (the surface-memory models).

Source model: one variable z_h per `error(...)` line, with its prior p_h.
Target model: the distinct graphlike components, one variable x_e per (detector set,
observable set). A[e, h] = 1 when component e is one of the components of error h.
The mapping Tanner graph holds the detector checks (H~ x = s), the map checks
(x_e + sum_h A[e, h] z_h = 0), flat priors on x and the source priors on z. After T
damped sum-product iterations, the message from map check g_e to x_e gives the
per-shot weight w_e = log(psi_e(0) / psi_e(1)), and PyMatching decodes the shot on the
graph with those weights.

An error with a single component is a degree-1 variable whose message never changes, so
it is folded into a constant on its map check instead of being kept as a node.

A model with no graphlike decomposition (the qLDPC models) falls back to serial BP+LSD-0
with the baseline's settings, so the entry runs on every task but only competes on the
surface-memory track.
"""

import numpy as np
import pymatching
import scipy.sparse as sp
import sinter

ITERS = 20  # the paper's surface-code setting, as is the damping
DAMPING = 0.5
WMAX = 30.0
BATCH = 256
P_MIN, P_MAX = 1e-12, 0.5 - 1e-9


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

    def matching(self, w):
        w = np.clip(w, 0.0, WMAX).astype(np.float64)
        return pymatching.Matching.from_check_matrix(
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
        for i in range(0, len(todo), BATCH):
            idx = todo[i : i + BATCH]
            w = e.weights(dets[idx])
            for j, s in enumerate(idx):
                out[s] = e.matching(w[:, j]).decode(dets[s])
        return np.packbits(out, axis=1, bitorder="little")


class _CompiledBpLsd(sinter.CompiledDecoder):
    """Fallback: serial min-sum BP + LSD-0, the baseline's settings."""

    def __init__(self, dem):
        from ldpc import BpLsdDecoder

        rows, cols, orows, ocols, probs, j = [], [], [], [], [], 0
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
        self.nd, self.no = dem.num_detectors, dem.num_observables
        self.H = sp.csr_matrix((np.ones(len(rows), np.uint8), (rows, cols)), (self.nd, j))
        self.L = sp.csr_matrix((np.ones(len(orows), np.uint8), (orows, ocols)), (self.no, j))
        self.dec = BpLsdDecoder(self.H, error_channel=list(probs), bp_method="minimum_sum",
                                ms_scaling_factor=0.625, max_iter=30, schedule="serial",
                                lsd_method="lsd_0", lsd_order=0)

    def decode_shots_bit_packed(self, *, bit_packed_detection_event_data):
        dets = np.unpackbits(bit_packed_detection_event_data, axis=1, bitorder="little")[:, : self.nd]
        out = np.zeros((len(dets), self.no), dtype=np.uint8)
        for i, s in enumerate(dets):
            out[i] = (self.L @ self.dec.decode(s)) % 2
        return np.packbits(out, axis=1, bitorder="little")


class EBPPyMatching(sinter.Decoder):
    def compile_decoder_for_dem(self, *, dem):
        try:
            return _CompiledEBP(_EBP(dem))
        except ValueError:
            return _CompiledBpLsd(dem)


decoder = EBPPyMatching()
