"""Candidate corrections from a jittered Relay-BP ensemble, and label-free rules that pick a logical class.

`Pool.collect` keeps, per shot, the reference correction and those of LEGS reseeded Relay decoders whose
channel priors are rescaled and perturbed in log-odds. A correction is kept only if it converged and
reproduces the syndrome exactly. `Pool.decide` turns the kept supports, raw r1 class scores and the
reference class into one class per rule. Nothing here sees the true observables. relay_bp is imported only
when the ensemble is first built, so `decide` works without it.
"""

import math
import numbers
from collections.abc import Mapping, Sequence
from itertools import pairwise
from typing import Any

import numpy as np
from numpy.typing import NDArray
from scipy import sparse
from scipy.special import expit

LEGS = 16
RULES = ("energy", "mass", "votes", "blend", "neural")
SEED = 20261227
JITTER = ((1.0, 0.0), (0.85, 0.45), (1.0, 0.75), (1.15, 0.45))
OVERRIDES = {"num_sets": 60, "set_max_iter": 60, "stop_nconv": 1}

Support = list[int] | None


def _binary_csr(m: Any, name: str) -> sparse.csr_matrix:
    if not (sparse.issparse(m) and m.format == "csr"):
        raise ValueError(f"{name} must be a scipy CSR matrix")
    if m.ndim != 2 or m.dtype.kind not in "biuf":
        raise ValueError(f"{name} must be a real 2-d matrix")
    out = sparse.csr_matrix(m, dtype=np.float64, copy=True)
    out.sum_duplicates()
    out.eliminate_zeros()
    if not np.all(out.data == 1):
        raise ValueError(f"{name} must be binary")
    out = sparse.csr_matrix(out, dtype=np.uint8)
    out.sort_indices()
    return out


def _is_int(x: Any) -> bool:
    return isinstance(x, numbers.Integral) and not isinstance(x, bool | np.bool_)


def _binary_vector(x: Any, n: int, name: str) -> NDArray[np.uint8]:
    a = np.asarray(x)
    if a.ndim != 1 or a.shape[0] != n:
        raise ValueError(f"{name} must have shape ({n},)")
    if a.dtype.kind not in "biu" or not np.all((a == 0) | (a == 1)):
        raise ValueError(f"{name} must be binary")
    return np.ascontiguousarray(a, dtype=np.uint8)


def member_priors(priors: NDArray[np.float64], j: int) -> NDArray[np.float64]:
    """Priors of ensemble member j: expit(-(a*w + sigma*N(0,1))) with w the channel log-odds."""
    a, sigma = JITTER[j % len(JITTER)]
    w = np.log1p(-priors) - np.log(priors)
    rng = np.random.default_rng(SEED + j)
    out = expit(-(a * w + sigma * rng.standard_normal(len(w))))
    if not (np.isfinite(out).all() and ((out > 0) & (out < 1)).all()):
        raise ValueError(f"member {j} priors left (0, 1)")
    return out


class Pool:
    def __init__(
        self,
        h: sparse.csr_matrix,
        logical: sparse.csr_matrix,
        priors: NDArray[np.float64],
        params: Mapping[str, Any],
    ):
        self.h = _binary_csr(h, "h")
        self.logical = _binary_csr(logical, "logical")
        n = self.h.shape[1]
        if self.logical.shape[1] != n:
            raise ValueError("h and logical must have the same mechanism columns")
        if not 0 <= self.logical.shape[0] <= 62:
            raise ValueError("at most 62 logical observables")
        if not (isinstance(priors, np.ndarray) and priors.dtype == np.float64 and priors.shape == (n,)):
            raise ValueError(f"priors must be a float64 array of shape ({n},)")
        if not (np.isfinite(priors).all() and ((priors > 0) & (priors < 1)).all()):
            raise ValueError("priors must lie in (0, 1)")
        if not isinstance(params, Mapping):
            raise ValueError("params must be a mapping")
        self.priors = priors.copy()
        self.priors.flags.writeable = False
        self.w = np.log1p(-self.priors) - np.log(self.priors)
        self.w.flags.writeable = False
        self.params = dict(params)
        self.classes = 1 << self.logical.shape[0]
        self._weights = 1 << np.arange(self.logical.shape[0], dtype=np.int64)
        self._members: list[Any] | None = None

    # --- collection (needs relay_bp) ----------------------------------------------------------------

    def member_params(self, j: int) -> dict[str, Any]:
        return {**self.params, "seed": SEED + j, **OVERRIDES}

    def _decoders(self) -> list[Any]:
        if self._members is None:
            import relay_bp

            self._members = [
                relay_bp.RelayDecoderF64(self.h, member_priors(self.priors, j), **self.member_params(j))
                for j in range(LEGS)
            ]
        return self._members

    def _kept(self, res: Any, syndrome: NDArray[np.uint8]) -> Support:
        """Sorted support of a converged correction that reproduces the syndrome, else None."""
        decoding = np.asarray(res.decoding)
        detectors = np.asarray(res.decoded_detectors)
        if decoding.shape != (self.h.shape[1],) or detectors.shape != syndrome.shape:
            raise ValueError("decode result has wrong dimensions")
        for a, name in ((decoding, "decoding"), (detectors, "decoded_detectors")):
            if a.dtype.kind not in "biu" or not np.all((a == 0) | (a == 1)):
                raise ValueError(f"{name} must be binary")
        e = decoding.astype(np.int64)
        if not bool(res.success) or not np.array_equal(detectors.astype(np.int64), syndrome):
            return None
        if not np.array_equal(self.h @ e % 2, syndrome):
            return None
        return np.flatnonzero(e).tolist()

    def collect(self, syndrome: Any, reference_result: Any) -> list[Support]:
        """[reference, member 0, ..., member LEGS-1] supports; None where a correction is not kept."""
        s = _binary_vector(syndrome, self.h.shape[0], "syndrome")
        out = [self._kept(reference_result, s)]
        for decoder in self._decoders():
            out.append(self._kept(decoder.decode_detailed(np.ascontiguousarray(s, dtype=np.uint8)), s))
        return out

    # --- decision (no relay_bp) ---------------------------------------------------------------------

    def _check(self, support: Any, syndrome: NDArray[np.uint8], k: int) -> tuple[int, float]:
        """Class (little-endian observable bits) and channel energy of a validated support."""
        if not isinstance(support, list | tuple) or not all(_is_int(x) for x in support):
            raise ValueError(f"support {k} must be a list of ints")
        idx = [int(x) for x in support]
        n = self.h.shape[1]
        if any(not 0 <= x < n for x in idx) or any(b <= a for a, b in pairwise(idx)):
            raise ValueError(f"support {k} must be strictly increasing within [0, {n})")
        e = np.zeros(n, np.int64)
        e[idx] = 1
        if not np.array_equal(self.h @ e % 2, syndrome):
            raise ValueError(f"support {k} does not reproduce the syndrome")
        bits = self.logical @ e % 2
        return int(bits @ self._weights), math.fsum(self.w[idx].tolist())

    def decide(
        self, syndrome: Any, supports: Sequence[Support], logits: Any, fallback: int
    ) -> dict[str, int]:
        s = _binary_vector(syndrome, self.h.shape[0], "syndrome")
        if not (isinstance(supports, Sequence) and len(supports) == LEGS + 1):
            raise ValueError(f"expected {LEGS + 1} supports")
        z = np.asarray(logits)
        if z.ndim != 1 or z.shape[0] != self.classes or z.dtype.kind not in "biuf":
            raise ValueError(f"logits must be a real vector of length {self.classes}")
        z = z.astype(np.float64)
        if not np.isfinite(z).all():
            raise ValueError("logits must be finite")
        if not (_is_int(fallback) and 0 <= fallback < self.classes):
            raise ValueError(f"fallback must be an int class in [0, {self.classes})")
        fallback = int(fallback)

        energy: dict[int, float] = {}
        votes: dict[int, int] = {}
        unique: dict[int, dict[tuple[int, ...], float]] = {}
        for k, support in enumerate(supports):
            if support is None:
                continue
            c, en = self._check(support, s, k)
            if k == 0 and c != fallback:
                raise ValueError("reference support disagrees with fallback")
            energy[c] = min(energy.get(c, math.inf), en)
            votes[c] = votes.get(c, 0) + 1
            unique.setdefault(c, {})[tuple(int(x) for x in support)] = en
        if not votes:
            return dict.fromkeys(RULES, fallback)

        mass = {c: _logsumexp([-en for en in u.values()]) for c, u in unique.items()}
        scores: dict[str, dict[int, float]] = {
            "energy": {c: -en for c, en in energy.items()},
            "mass": mass,
            "votes": {c: float(v) for c, v in votes.items()},
            "blend": {c: m + 0.5 * float(z[c]) for c, m in mass.items()},
            "neural": {c: float(z[c]) for c in votes},
        }

        def pick(score: dict[int, float]) -> int:
            return max(score, key=lambda c: (score[c], -energy[c], c == fallback, -c))

        return {rule: pick(scores[rule]) for rule in RULES}


def _logsumexp(xs: list[float]) -> float:
    top = max(xs)
    return top + math.log(math.fsum(math.exp(x - top) for x in sorted(xs)))
