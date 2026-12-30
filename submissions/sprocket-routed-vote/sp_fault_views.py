"""Views of one syndrome, each assuming that a likely single fault of the detector error model happened.

A view removes the symptom of one mechanism from the syndrome, asks the network for the logical classes
of what remains, and moves them back by the observables that the mechanism flips. Mechanisms are ranked
without any label, by one step of belief propagation on the graph of detectors and faults of the noise
model: each detector tells each of its faults how much the other faults explain its value.
"""

from __future__ import annotations

import operator
from typing import Protocol

import numpy as np
from numpy.typing import NDArray

from sp_dem import Mechanisms

LIMIT = 50.0
"""Largest log-likelihood ratio that one detector lends one fault. A detector whose only fault is j would
lend an infinite one, since no other fault can flip it; every ratio is clipped to this bound."""


class Scorer(Protocol):
    def scores(self, syndrome: NDArray[np.uint8]) -> NDArray[np.floating]:
        """Unnormalised log-probability of each logical class."""
        ...


def _whole(value: object, what: str) -> int:
    if isinstance(value, bool | np.bool_):
        raise ValueError(f"{what} must be an integer")
    try:
        return operator.index(value)  # type: ignore[arg-type]
    except TypeError as error:
        raise ValueError(f"{what} must be an integer") from error


def normalise(rows: NDArray[np.float64]) -> NDArray[np.float64]:
    """Log-probabilities whose exponentials sum to one in each row. The top one stays exact near zero."""
    every = np.arange(len(rows))
    top = rows.argmax(axis=1)
    shifted = rows - rows[every, top][:, None]
    rest = np.exp(shifted)
    rest[every, top] = 0.0
    return shifted - np.log1p(rest.sum(axis=1))[:, None]


class FaultViews:
    """Precomputed incidences of a detector error model, to rank its mechanisms for any syndrome."""

    def __init__(self, mechanisms: Mechanisms):
        n = _whole(mechanisms.detectors, "detectors")
        k = _whole(mechanisms.observables, "observables")
        symptoms, flips = list(mechanisms.symptoms), list(mechanisms.flips)
        p = np.array(mechanisms.probability, dtype=np.float64)
        m = len(symptoms)
        if n < 1 or k < 0 or m < 1 or len(flips) != m or p.shape != (m,):
            raise ValueError("incompatible dimensions")
        if not np.all((p > 0) & (p < 0.5)):
            raise ValueError("every probability must lie in (0, 0.5)")
        masks = [_whole(f, "observable mask") for f in flips]
        if not all(0 <= f < 1 << k for f in masks):
            raise ValueError("an observable mask names an absent observable")
        rows = [[_whole(d, "detector") for d in s] for s in symptoms]
        if not all(len(set(r)) == len(r) and all(0 <= d < n for d in r) for r in rows):
            raise ValueError("a symptom names an absent or repeated detector")

        self.detectors, self.observables, self.size = n, k, m
        self.flips = np.array(masks, dtype=np.int64)
        lengths = np.array([len(r) for r in rows], dtype=np.int64)
        self._start = np.concatenate([[0], np.cumsum(lengths)])
        self._detector = np.array([d for r in rows for d in r], dtype=np.int64)
        self._fault = np.repeat(np.arange(m), lengths)

        # c = product of (1 - 2 p_i) over the other faults i of the detector: the expected sign they give it.
        keep = np.log1p(-2 * p)
        total = np.bincount(self._detector, weights=keep[self._fault], minlength=n)
        log_c = np.minimum(total[self._detector] - keep[self._fault], 0.0)
        gap = np.maximum(-np.expm1(log_c), np.exp(-LIMIT))  # 1 - c, which is 0 for a lone fault
        self._weight = np.minimum(np.log1p(np.exp(log_c)) - np.log(gap), LIMIT)
        self._prior = np.log(p) - np.log1p(-p)

    def _bits(self, bits: NDArray[np.integer]) -> NDArray[np.uint8]:
        a = np.asarray(bits)
        if a.shape != (self.detectors,):
            raise ValueError(f"expected a syndrome of {self.detectors} detectors, got shape {a.shape}")
        if a.dtype.kind not in "biu" or not np.all((a == 0) | (a == 1)):
            raise ValueError("a syndrome holds only 0 and 1")
        return a.astype(np.uint8)

    def _count(self, count: int) -> int:
        c = _whole(count, "count")
        if not 0 <= c <= self.size:
            raise ValueError(f"count must lie in [0, {self.size}]")
        return c

    def priorities(self, bits: NDArray[np.integer]) -> NDArray[np.float64]:
        """Log-odds of each mechanism after one message from each of its detectors."""
        b = self._bits(bits)
        signs = 2.0 * b[self._detector] - 1.0
        out = self._prior + np.bincount(self._fault, weights=signs * self._weight, minlength=self.size)
        if not np.all(np.isfinite(out)):
            raise ValueError("a priority is not finite")
        return out

    def select(self, bits: NDArray[np.integer], count: int = 24) -> NDArray[np.int64]:
        """The `count` mechanisms of highest priority, highest first, ties in index order."""
        c = self._count(count)
        return np.argsort(-self.priorities(bits), kind="stable")[:c].astype(np.int64)

    def symptom(self, j: int) -> NDArray[np.int64]:
        return self._detector[self._start[j] : self._start[j + 1]]

    def scores(self, network: Scorer, bits: NDArray[np.integer], count: int = 24) -> NDArray[np.float64]:
        """(count + 1, classes) log-probabilities: the syndrome itself, then one view per selected mechanism.

        Every row is in the frame of the original syndrome: class c of view j is class c ^ flips[j] there.
        """
        b = self._bits(bits)
        chosen = self.select(b, count)
        classes = np.arange(1 << self.observables)
        rows = np.empty((len(chosen) + 1, len(classes)))
        rows[0] = self._rescore(network, b.copy())
        for r, j in enumerate(chosen, 1):
            view = b.copy()
            view[self.symptom(j)] ^= 1
            rows[r] = self._rescore(network, view)[classes ^ self.flips[j]]
        return normalise(rows)

    def _rescore(self, network: Scorer, syndrome: NDArray[np.uint8]) -> NDArray[np.float64]:
        v = np.array(network.scores(syndrome), dtype=np.float64)
        if v.shape != (1 << self.observables,):
            raise ValueError(f"the network returned shape {v.shape} for {1 << self.observables} classes")
        if not np.all(np.isfinite(v)):
            raise ValueError("the network returned a score that is not finite")
        return v
