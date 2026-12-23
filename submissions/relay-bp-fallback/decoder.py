"""Relay-BP with a serial BP+LSD-0 fallback.

Relay-BP (Müller, Piveteau, Trubilowicz, Sutter and Bausch, "Relay-BP", arXiv:2506.01779) is a
belief-propagation variant for quantum LDPC codes: 80 pre-iterations, then up to 300 "relay" legs of
60 iterations each with memory strengths drawn from an interval, stopping once one converged solution
is found. Its settings here are the ones PanDEMonium used on the [[72,12,6]] bivariate-bicycle code
(github.com/positivetechnologylab/PanDEMonium, configs/bb72_ler/p0.002.toml): alpha 1.0, gamma0 0.35,
gamma interval [-0.19860841075767474, 0.45604777171321076], pre_iter 80, num_sets 300, set_max_iter 60,
stop_nconv 1. The decoder is read from the detector error model alone, so the regime is general.

Relay-BP's output is only meaningful when it converges. On a shot where it does not, the returned
correction does not reproduce the syndrome. The decoder therefore checks every Relay-BP correction
against the syndrome and, when it does not match, decodes that shot with the pinned serial BP+LSD-0
decoder (min-sum, scaling 0.625, 30 iterations, LSD order 0) instead. BP+LSD-0 always returns a
syndrome-consistent correction, so the fallback both rescues a non-converged shot and guarantees the
decoder's output is always a valid decoding.

Shots are decoded one at a time with a single decoder instance, and every step is deterministic and
depends on one shot's syndrome alone, so the predictions do not depend on the order of the shots.
"""

import numpy as np
import scipy.sparse as sp
import sinter
import relay_bp
from ldpc import BpLsdDecoder

# PanDEMonium's Relay-BP settings for the [[72,12,6]] bivariate-bicycle code (configs/bb72_ler).
_RELAY = dict(alpha=1.0, gamma0=0.35, pre_iter=80, num_sets=300, set_max_iter=60,
              gamma_dist_interval=(-0.19860841075767474, 0.45604777171321076), stop_nconv=1, seed=0)

# The pinned v0.1 baseline: serial min-sum BP, scaling 0.625, LSD order 0, priors from the DEM.
_BP = dict(bp_method="minimum_sum", ms_scaling_factor=0.625, schedule="serial", max_iter=30)


def dem_matrices(dem):
    """Check matrix H (detectors x mechanisms), observable matrix L (observables x mechanisms) and
    the mechanism priors, one column per error instruction of the detector error model."""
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
    H = sp.csr_matrix((np.ones(len(rows), np.uint8), (rows, cols)), shape=(dem.num_detectors, j))
    L = sp.csr_matrix((np.ones(len(orows), np.uint8), (orows, ocols)), shape=(dem.num_observables, j))
    return H, L, np.array(probs, dtype=np.float64)


def _syndrome_ok(H, corr, syndrome):
    """Whether a correction reproduces the syndrome, H corr = s over GF(2)."""
    return corr is not None and len(corr) == H.shape[1] and \
        np.array_equal((H @ corr.astype(np.int64)) % 2, syndrome.astype(np.int64))


class CompiledRelayBp(sinter.CompiledDecoder):
    def __init__(self, dem):
        self.num_detectors = dem.num_detectors
        self.num_observables = dem.num_observables
        self.H, self.L, probs = dem_matrices(dem)
        self.num_mechanisms = self.H.shape[1]
        if self.num_mechanisms:
            self.relay = relay_bp.RelayDecoderF64(
                self.H, np.ascontiguousarray(probs, dtype=np.float64), **_RELAY)
            self.fallback = BpLsdDecoder(
                self.H, error_channel=list(probs), **_BP, lsd_method="lsd_0", lsd_order=0)

    def _predict(self, corr):
        return (self.L @ corr.astype(np.int64)) % 2

    def decode_shots_bit_packed(self, *, bit_packed_detection_event_data):
        shots = len(bit_packed_detection_event_data)
        predictions = np.zeros((shots, self.num_observables), dtype=np.uint8)
        if not self.num_mechanisms or not shots:
            return np.packbits(predictions, axis=1, bitorder="little")
        dets = np.unpackbits(bit_packed_detection_event_data, axis=1, bitorder="little")[:, : self.num_detectors]
        for i in range(shots):
            syndrome = dets[i]
            corr = None
            try:
                result = self.relay.decode_detailed(np.ascontiguousarray(syndrome, dtype=np.uint8))
                corr = np.asarray(result.decoding, dtype=np.uint8)
            except Exception:  # a decoder error must not lose the shot
                corr = None
            if not _syndrome_ok(self.H, corr, syndrome):
                corr = np.asarray(self.fallback.decode(syndrome), dtype=np.uint8)
            predictions[i] = self._predict(corr)
        return np.packbits(predictions, axis=1, bitorder="little")


class RelayBpDecoder(sinter.Decoder):
    def compile_decoder_for_dem(self, *, dem):
        return CompiledRelayBp(dem)


decoder = RelayBpDecoder()
