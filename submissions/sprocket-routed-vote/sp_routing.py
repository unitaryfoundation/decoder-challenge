"""Per-shot confidence routing with a caller-provided sinter fallback."""

from pathlib import Path

import numpy as np
import sinter
import stim
from numpy.typing import NDArray

from sp_decoder import Network, SprocketDecoder


def decision(network: Network, packed: NDArray[np.uint8]) -> tuple[int, float]:
    row = np.unpackbits(packed, count=network.part.parity.shape[1], bitorder="little")
    scores = network.scores(row)
    best = int(scores.argmax())
    tail = np.exp(scores - scores[best])
    tail[best] = 0
    logp = -float(np.log1p(tail.sum()))
    if not np.isfinite(logp):
        raise ValueError("invalid confidence")
    return best, logp


class Routed(sinter.CompiledDecoder):
    def __init__(self, network: Network, fallback: sinter.CompiledDecoder, threshold: float):
        if not 0 < threshold <= 1:
            raise ValueError("threshold must be in (0, 1]")
        self.network = network
        self.fallback = fallback
        self.cutoff = np.log(threshold)

    @classmethod
    def from_log_cut(cls, network: Network, fallback: sinter.CompiledDecoder, cut: float) -> "Routed":
        if not np.isfinite(cut) or cut > 0:
            raise ValueError("invalid log probability")
        instance = cls(network, fallback, 1.0)
        instance.cutoff = cut
        return instance

    def decode_shots_bit_packed(
        self, *, bit_packed_detection_event_data: NDArray[np.uint8]
    ) -> NDArray[np.uint8]:
        data = bit_packed_detection_event_data
        width = (self.network.shape.observables + 7) // 8
        out = np.empty((len(data), width), np.uint8)
        deferred = []
        for i, packed in enumerate(data):
            best, logp = decision(self.network, packed)
            if logp < self.cutoff:
                deferred.append(i)
            else:
                out[i] = np.frombuffer(best.to_bytes(width, "little"), np.uint8)
        if deferred:
            other = self.fallback.decode_shots_bit_packed(bit_packed_detection_event_data=data[deferred])
            if other.shape != (len(deferred), width) or other.dtype != np.uint8:
                raise ValueError("invalid fallback output")
            out[deferred] = other
        return out


class HybridDecoder(sinter.Decoder):
    """Use a fixed probability threshold. Calibrate separately for each fallback."""

    def __init__(self, path: str | Path, fallback: sinter.Decoder, threshold: float):
        self.front = SprocketDecoder(path)
        self.fallback = fallback
        self.threshold = threshold

    def compile_decoder_for_dem(self, *, dem: stim.DetectorErrorModel) -> Routed:
        net = self.front.compile_decoder_for_dem(dem=dem).network
        return Routed(net, self.fallback.compile_decoder_for_dem(dem=dem), self.threshold)
