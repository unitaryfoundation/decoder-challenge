"""Pinned baseline decoders, each a sinter.Decoder.

The v0.1 baselines (RULES.md) are BP+OSD and BP+LSD at order 0 with the
serial BP schedule: minimum-sum, scaling 0.625, priors from the detector
error model, and an iteration count pinned when the suite is frozen.
PyMatching and BeliefMatching are the surface-task baselines. `bp_post(...)`
builds other settings (order, iterations, scaling, schedule) for the freeze
check that no retuned baseline clears the significance bar. The decoders in
ldpc.sinter_decoders (2.4.1) and beliefmatching (0.2.0) only implement
decode_via_files, so the compiled path is written here.
"""

import numpy as np
import scipy.sparse as sp
import sinter
from beliefmatching import BeliefMatching
from ldpc import BpDecoder, BpLsdDecoder, BpOsdDecoder

# max_iter is provisional until the freeze measurements pin it (suite.json "max_iter").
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

# Variants for the freeze measurements' max_iter sweep and timing: bplsd_iter100, bposd_iter1000, ...
SWEEP_ITERS = (30, 100, 300, 1000)
for _k in SWEEP_ITERS:
    globals()[f"bplsd_iter{_k}"] = bp_post("lsd", max_iter=_k)
    globals()[f"bposd_iter{_k}"] = bp_post("osd", max_iter=_k)
del _k
