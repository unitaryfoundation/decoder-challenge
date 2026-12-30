from __future__ import annotations

import hashlib
import importlib
import sys
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from types import MappingProxyType

import numpy as np
import stim
from scipy.sparse import csr_matrix
RELAY_VERSION = "0.3.0"
# baselines/baselines.py, relaybp, qLDPC; identical to scripts/route_pilot.py.
PARAMS = MappingProxyType(
    dict(
        alpha=1.0,
        gamma0=0.1,
        pre_iter=80,
        num_sets=300,
        set_max_iter=60,
        gamma_dist_interval=(-0.19860841075767474, 0.45604777171321076),
        stop_nconv=30,
        seed=0,
    )
)


def matrices(dem: stim.DetectorErrorModel) -> tuple[csr_matrix, csr_matrix, np.ndarray]:
    """Check matrix, observable matrix and priors, one column per error in DEM order.

    Repeated targets cancel (XOR). Duplicate columns are kept; nothing is merged or sorted.
    """
    errors = []
    for m in dem.flattened():
        if m.type == "error":
            errors.append(m)
        elif m.type not in ("detector", "logical_observable"):
            raise ValueError(f"unexpected instruction: {m}")
    h = np.zeros((dem.num_detectors, len(errors)), np.uint8)
    logical = np.zeros((dem.num_observables, len(errors)), np.uint8)
    priors = np.empty(len(errors), np.float64)
    for j, m in enumerate(errors):
        (priors[j],) = m.args_copy()
        for t in m.targets_copy():
            if t.is_relative_detector_id():
                h[t.val, j] ^= 1
            elif t.is_logical_observable_id():
                logical[t.val, j] ^= 1
    return csr_matrix(h), csr_matrix(logical), priors


def _relay_bp():
    try:
        found = version("relay-bp")
    except PackageNotFoundError:
        raise ImportError(f"relay-bp {RELAY_VERSION} is required to build a Reference") from None
    if found != RELAY_VERSION:
        raise ImportError(f"relay-bp {RELAY_VERSION} required, found {found}")
    return importlib.import_module("relay_bp")


class Reference:
    """Relay-BP with the qLDPC baseline parameters, as a sinter-style compiled decoder."""

    def __init__(self, dem: stim.DetectorErrorModel):
        self.h, self.logical, self.priors = matrices(dem)
        self.decoder = _relay_bp().RelayDecoderF64(self.h, self.priors, **PARAMS)

    def decode_shots_bit_packed(self, *, bit_packed_detection_event_data: np.ndarray) -> np.ndarray:
        """Packed observable flips, logical @ decoding, kept as is when Relay-BP does not converge."""
        data = np.asarray(bit_packed_detection_event_data, np.uint8)
        n, k = self.h.shape[0], self.logical.shape[0]
        if data.ndim != 2 or data.shape[1] != (n + 7) // 8:
            raise ValueError(f"expected shape (shots, {(n + 7) // 8}), got {data.shape}")
        bits = np.unpackbits(data, axis=1, count=n, bitorder="little")
        out = np.zeros((len(data), k), np.uint8)
        for i, s in enumerate(bits):
            e = np.asarray(self.decoder.decode_detailed(np.ascontiguousarray(s)).decoding, np.uint8)
            out[i] = self.logical @ e % 2
        return np.packbits(out, axis=1, bitorder="little")


