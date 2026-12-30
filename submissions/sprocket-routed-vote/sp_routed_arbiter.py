"""r1 alone on the shots it is sure of, Relay-BP and the early-stopping vote on the others.

r1 decodes every shot. When the log probability of its top class is at least `log_cut`, that class is the
answer and Relay-BP never runs. Otherwise the shot goes to `EarlyArbiterDecoder`: one Relay-BP decode, and the
ensemble vote if the two classes differ. The parts are the ones already tested, `routing.Routed` and `early`,
used unchanged. Nothing sees the true observables and no state passes from one shot to the next.

`LOG_CUT` was chosen on the 1,024 shots of `routing-cal-v1` for r1 in front of plain Relay-BP, before the vote
existed. It is a ranking score, not a calibrated probability, and holds for this model at p = 0.004.

    decoder = RoutedArbiterDecoder("model.safetensors", Reference, PARAMS)   # a sinter.Decoder

`reference_factory` and `params` are those of `sprocket.arbiter.ArbiterDecoder`.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np
import sinter
import stim
from numpy.typing import NDArray

from sp_early import EarlyArbiterDecoder
from sp_routing import Routed

LOG_CUT = -0.030498608663297212


class CompiledRoutedArbiter(Routed):
    """`Routed` with the input checks of `CompiledArbiter`, so that confident shots get them too."""

    def decode_shots_bit_packed(
        self, *, bit_packed_detection_event_data: NDArray[np.uint8]
    ) -> NDArray[np.uint8]:
        data = np.asarray(bit_packed_detection_event_data)
        n = self.network.part.parity.shape[1]
        if data.dtype != np.uint8 or data.ndim != 2 or data.shape[1] != (n + 7) // 8:
            raise ValueError(
                f"expected uint8 of shape (shots, {(n + 7) // 8}), got {data.dtype} {data.shape}"
            )
        if n % 8 and np.any(data[:, -1] >> (n % 8)):
            raise ValueError("padding bits must be 0")
        return super().decode_shots_bit_packed(bit_packed_detection_event_data=data)


class RoutedArbiterDecoder(sinter.Decoder):
    """Picklable for sinter workers when `reference_factory` is, e.g. a module-level class."""

    def __init__(
        self,
        path: str | Path,
        reference_factory: Callable[[stim.DetectorErrorModel], Any],
        params: Any,
        log_cut: float = LOG_CUT,
    ):
        if isinstance(log_cut, bool) or not (math.isfinite(log_cut) and log_cut <= 0):
            raise ValueError("log_cut must be a finite log probability")
        self.arbiter = EarlyArbiterDecoder(path, reference_factory, params)
        self.log_cut = log_cut

    def compile_decoder_for_dem(self, *, dem: stim.DetectorErrorModel) -> CompiledRoutedArbiter:
        arbiter = self.arbiter.compile_decoder_for_dem(dem=dem)
        compiled = CompiledRoutedArbiter.from_log_cut(arbiter.network, arbiter, self.log_cut)
        assert isinstance(compiled, CompiledRoutedArbiter)  # from_log_cut is annotated with its base class
        return compiled
