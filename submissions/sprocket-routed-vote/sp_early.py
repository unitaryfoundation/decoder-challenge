"""The "votes" arbiter with an exact early stop: same decision, fewer ensemble decodes.

`Pool.collect` runs its LEGS members on every disagreement. Under "votes" each kept correction is one vote,
the reference included, and the class with most votes wins; energy, the reference class and the class number
only break ties. So once the leading class is ahead of every other class by strictly more than the votes still
to be cast, no later member can catch it or even tie with it, and the remaining members need not run. A lead
equal to the votes left does not stop: a tie would then go to energy, which later members can still change.

`EarlyPool` leaves the slots of the members it skipped at None, which `Pool.decide` reads as no vote. The
leader is strictly ahead among the slots that were read, so the unchanged `decide` returns the same class.

This is exact if a member's correction does not depend on which other members ran, or on the shots it skipped.
It covers "votes" only: the other rules read every correction. A malformed result from a skipped member goes
unseen, where `Pool` would raise.

    decoder = EarlyArbiterDecoder("model.safetensors", Reference, PARAMS)   # a sinter.Decoder

It is a subpackage because `scripts/feed_route.py` froze the list of modules directly in `sprocket`.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

import stim

from sp_arbiter import ArbiterDecoder, CompiledArbiter
from sp_relay_pool import LEGS, Pool, Support, _binary_vector

RULE = "votes"


def settled(votes: Mapping[int, int], left: int) -> bool:
    """Whether the leading class keeps a strict majority over each rival whatever the `left` votes to come."""
    top = sorted(votes.values(), reverse=True)[:2]
    return bool(top) and top[0] - (top[1] if len(top) > 1 else 0) > left


class EarlyPool(Pool):
    def collect(self, syndrome: Any, reference_result: Any) -> list[Support]:
        """Supports as in `Pool.collect`, with None for every member after the vote is settled."""
        s = _binary_vector(syndrome, self.h.shape[0], "syndrome")
        out: list[Support] = []
        votes: Counter[int] = Counter()

        def keep(result: Any) -> None:
            support = self._kept(result, s)
            if support is not None:
                votes[self._check(support, s, len(out))[0]] += 1
            out.append(support)

        keep(reference_result)
        for decoder in self._decoders():
            if settled(votes, LEGS + 1 - len(out)):
                break
            keep(decoder.decode_detailed(s.copy()))
        return out + [None] * (LEGS + 1 - len(out))

    def decide(
        self, syndrome: Any, supports: Sequence[Support], logits: Any, fallback: int
    ) -> dict[str, int]:
        """Only "votes": truncated supports say nothing about the other rules."""
        return {RULE: super().decide(syndrome, supports, logits, fallback)[RULE]}


class EarlyArbiterDecoder(ArbiterDecoder):
    """`ArbiterDecoder(..., "votes")` whose ensemble stops as soon as the vote is settled."""

    def __init__(
        self, path: str | Path, reference_factory: Callable[[stim.DetectorErrorModel], Any], params: Any
    ):
        super().__init__(path, reference_factory, params, RULE)

    def compile_decoder_for_dem(self, *, dem: stim.DetectorErrorModel) -> CompiledArbiter:
        compiled = super().compile_decoder_for_dem(dem=dem)
        ref = compiled.reference
        compiled.pool = EarlyPool(ref.h, ref.logical, ref.priors, self.params)
        return compiled
