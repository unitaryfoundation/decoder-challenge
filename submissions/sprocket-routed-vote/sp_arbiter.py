"""r1 arbitrated by a reference decoder, as a sinter decoder.

Each shot is decoded once by the reference and once by the r1 network. Where their logical classes agree,
that class is kept. Where they disagree, `rule` decides. "vote" keeps r1 only if the syndrome and its 24
likeliest single-fault views all give r1's class, else the reference class. Every rule of
`relay_pool.RULES` ("votes" counts ensemble members, unlike "vote") asks a `Pool` built on the reference
matrices. Only the branch of `rule` is built and run. Nothing sees the true observables, nothing is learned
and no state passes from one shot to the next.

    decoder = ArbiterDecoder("model.safetensors", Reference, PARAMS, "vote")   # a sinter.Decoder

`reference_factory(dem)` returns an object with `.h` and `.logical` (detectors and observables by
mechanisms), `.priors` and `.decoder.decode_detailed(bits)`, whose `.decoding` is a correction. Its class
is `logical @ decoding % 2`, converged or not. Classes are little-endian observable bits.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import numpy as np
import sinter
import stim
from numpy.typing import NDArray
from scipy import sparse

from sp_decoder import SprocketDecoder
from sp_dem import mechanisms
from sp_fault_views import FaultViews
from sp_relay_pool import RULES, Pool

VIEWS = 24
"""Fault views beside the syndrome itself: "vote" needs all VIEWS + 1 classes to equal r1."""


def _need(ok: Any, what: str) -> None:
    if not ok:
        raise ValueError(what)


class CompiledArbiter(sinter.CompiledDecoder):
    def __init__(self, network: Any, reference: Any, rule: str, dem: stim.DetectorErrorModel, params: dict):
        self.network, self.reference, self.rule = network, reference, rule
        self.detectors, self.observables = n, k = dem.num_detectors, dem.num_observables
        _need(k <= 62, "at most 62 logical observables")
        logical = sparse.csr_matrix(reference.logical).toarray()
        m = logical.shape[1]
        _need(logical.shape == (k, m) and np.all((logical == 0) | (logical == 1)), "reference logical")
        _need(tuple(reference.h.shape) == (n, m), f"reference h must have shape ({n}, {m})")
        self._logical = logical.astype(np.int64)
        self._weights = 1 << np.arange(k, dtype=np.int64)
        self.classes = 1 << k
        self.views = FaultViews(mechanisms(dem)) if rule == "vote" else None
        self.pool = None if rule == "vote" else Pool(reference.h, reference.logical, reference.priors, params)

    def _class(self, decoding: Any) -> int:
        """Class of a reference correction, once its shape and binarity are checked."""
        e = np.asarray(decoding)
        ok = e.shape == (self._logical.shape[1],) and e.dtype.kind in "biu"
        _need(ok and np.all((e == 0) | (e == 1)), f"reference decoding: shape {e.shape}, {e.dtype}, binary")
        return int(self._logical @ e.astype(np.int64) % 2 @ self._weights)

    def _logits(self, bits: NDArray[np.uint8]) -> NDArray[np.float64]:
        """r1 scores, refused unless real, finite and one per class: a NaN must never win an argmax."""
        v = np.asarray(self.network.scores(bits))
        _need(v.shape == (self.classes,) and v.dtype.kind in "biuf", f"r1 scores: shape {v.shape}, {v.dtype}")
        v = v.astype(np.float64)
        _need(np.isfinite(v).all(), "r1 scores: not finite")
        return v

    def paired(self, bits: Any) -> tuple[int, int, int]:
        """(r1, reference, final) classes of one unpacked uint8 syndrome; one reference decode."""
        a = np.asarray(bits)
        _need(a.shape == (self.detectors,) and a.dtype == np.uint8, f"syndrome: uint8 of ({self.detectors},)")
        _need(np.all(a <= 1), "syndrome: not binary")
        s = np.array(a)  # private: the caller's array never reaches a callee
        res = self.reference.decoder.decode_detailed(s.copy())
        relay = self._class(res.decoding)
        logits = self._logits(s)
        r1 = int(np.argmax(logits))
        if r1 == relay:
            return r1, relay, relay
        if self.views is not None:  # rule "vote"
            rows = np.asarray(self.views.scores(self.network, s, count=VIEWS))
            _need(rows.shape == (VIEWS + 1, self.classes) and np.isfinite(rows).all(), "fault view scores")
            final = r1 if np.all(rows.argmax(axis=1) == r1) else relay
        elif self.pool is not None:
            final = self.pool.decide(s, self.pool.collect(s, res), logits, relay)[self.rule]
            _need(0 <= final < self.classes, f"{self.rule}: class {final} out of range")
        else:
            raise ValueError("compiled without an arbitration branch")
        return r1, relay, int(final)

    def decode_shots_bit_packed(
        self, *, bit_packed_detection_event_data: NDArray[np.uint8]
    ) -> NDArray[np.uint8]:
        data, n = np.asarray(bit_packed_detection_event_data), self.detectors
        ok = data.dtype == np.uint8 and data.ndim == 2 and data.shape[1] == (n + 7) // 8
        _need(ok, f"expected uint8 of shape (shots, {(n + 7) // 8}), got {data.dtype} {data.shape}")
        bits = np.unpackbits(data, axis=1, count=n, bitorder="little")
        _need(np.array_equal(np.packbits(bits, axis=1, bitorder="little"), data), "padding bits must be 0")
        final = np.array([self.paired(row)[2] for row in bits], np.int64).reshape(-1, 1)
        out = (final >> np.arange(self.observables, dtype=np.int64) & 1).astype(np.uint8)
        return np.packbits(out, axis=1, bitorder="little")


class ArbiterDecoder(sinter.Decoder):
    """Picklable for sinter workers when `reference_factory` is, e.g. a module-level class."""

    def __init__(
        self,
        path: str | Path,
        reference_factory: Callable[[stim.DetectorErrorModel], Any],
        params: Any,
        rule: str,
    ):
        _need(isinstance(rule, str) and (rule == "vote" or rule in RULES), f"rule: 'vote' or one of {RULES}")
        _need(isinstance(params, Mapping), "params must be a mapping")
        _need(callable(reference_factory), "reference_factory must be callable")
        self.path, self.reference_factory, self.rule = path, reference_factory, rule
        self.params = dict(params)  # a plain copy: picklable, and immune to later edits of the mapping

    def compile_decoder_for_dem(self, *, dem: stim.DetectorErrorModel) -> CompiledArbiter:
        network = SprocketDecoder(self.path).compile_decoder_for_dem(dem=dem).network
        return CompiledArbiter(network, self.reference_factory(dem), self.rule, dem, self.params)
