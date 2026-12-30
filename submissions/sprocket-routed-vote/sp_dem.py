"""Error mechanisms of a detector error model, merged so that each symptom appears once."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import stim
from numpy.typing import NDArray


@dataclass(frozen=True)
class Mechanisms:
    """`symptoms[j]` lists the detectors flipped by mechanism j, `flips[j]` the observables (bit mask)."""

    detectors: int
    observables: int
    symptoms: list[tuple[int, ...]]
    flips: list[int]
    probability: NDArray[np.float64]

    def matrices(self) -> tuple[NDArray[np.uint8], NDArray[np.uint8]]:
        """Dense check matrix (detectors x mechanisms) and observable matrix (observables x mechanisms)."""
        n = len(self.symptoms)
        h = np.zeros((self.detectors, n), np.uint8)
        for j, s in enumerate(self.symptoms):
            h[list(s), j] = 1
        o = np.zeros((self.observables, n), np.uint8)
        for i in range(self.observables):
            o[i] = [f >> i & 1 for f in self.flips]
        return h, o


def mechanisms(model: stim.DetectorErrorModel) -> Mechanisms:
    merged: dict[tuple[tuple[int, ...], int], float] = {}
    for item in model.flattened():
        if item.type != "error":
            continue
        dets: set[int] = set()
        flip = 0
        for t in item.targets_copy():
            if t.is_relative_detector_id():
                dets ^= {t.val}
            elif t.is_logical_observable_id():
                flip ^= 1 << t.val
        key = (tuple(sorted(dets)), flip)
        q = item.args_copy()[0]
        p = merged.get(key, 0.0)
        merged[key] = p * (1 - q) + q * (1 - p)
    keys = sorted(merged)
    return Mechanisms(
        detectors=model.num_detectors,
        observables=model.num_observables,
        symptoms=[k[0] for k in keys],
        flips=[k[1] for k in keys],
        probability=np.array([merged[k] for k in keys]),
    )
