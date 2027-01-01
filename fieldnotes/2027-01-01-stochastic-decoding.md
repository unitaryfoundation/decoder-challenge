---
title: A stochastic decoder fails about twice as often as Relay-BP on qldpc-memory.72-12-6
author: "@MathysRennela"
date: 2027-01-01
kind: negative-result
related_tasks:
  - qldpc-memory.72-12-6
---

# A stochastic decoder fails about twice as often as Relay-BP on `qldpc-memory.72-12-6`

Cai, Rübenacke and Gross ([arXiv:2612.06457v2](https://arxiv.org/abs/2612.06457v2)) decode quantum LDPC codes
with random one-bit messages in place of belief propagation's real numbers. On larger codes they report
accuracy that matches or beats Relay-BP, which is the starting record on our `[[72,12,6]]` task. I wrote
their decoder, fFTFM, from the paper and ran it on 1,000 shots that Relay-BP had already decoded.

- **It is less accurate here.** It failed on 5.2% of the shots, and Relay-BP on 2.4%. That is no better than BP+LSD-0,
  at 5.3%.
- **The cause is shots it never solves.** On 42 of the 1,000 shots, 100 attempts found no correction that explains the
  syndrome.
- **On the shots it does solve, it is about as accurate as Relay-BP:** 17 failures against 16.

These are local measurements, not an official result, and nothing was submitted.

## Results

All decoders saw the same shots at p = 0.004, 500 in each memory basis. fFTFM-S stops after S valid
corrections and returns the most likely one. The paper uses S = 3 on its closest code, so that is the main comparison.

| Decoder | Failures | Failure rate (95% interval) |
| --- | ---: | --- |
| fFTFM-1 | 58 | 5.8% (4.5% to 7.4%) |
| fFTFM-3 | 52 | 5.2% (4.0% to 6.8%) |
| fFTFM-10 | 54 | 5.4% (4.2% to 7.0%) |
| Relay-BP (`relaybp`) | 24 | 2.4% (1.6% to 3.6%) |
| Serial BP+LSD-0 (`bplsd0`) | 53 | 5.3% (4.1% to 6.9%) |
| Guided Frontier | 22 | 2.2% (1.5% to 3.3%) |

On 34 shots only fFTFM-3 failed, and on 6 only Relay-BP did (two-sided exact p = 0.000008). Against BP+LSD-0
the counts are 19 and 20, so the two cannot be told apart.

The Relay-BP, BP+LSD-0 and Guided Frontier results are those of the
[Guided Frontier note](2026-12-29-guided-frontier.md), restricted to the first 1,000 of its 4,000 shots.

## Where it loses

| Failures on | fFTFM-3 | Relay-BP | BP+LSD-0 |
| --- | ---: | ---: | ---: |
| the 958 shots fFTFM solved | 17 | 16 | 27 |
| the 42 shots it did not solve | 35 | 8 | 26 |

More attempts help slowly. The first attempt solved 743 shots, 5 attempts 881, 20 attempts 935 and 100 attempts 958.

**More attempts are unlikely to give a record.** The paper allows 600 attempts, and I allowed 100. Suppose that more
attempts solved all 42 shots, and as accurately as Relay-BP. The total would be 17 + 8 = 25 failures, against
Relay-BP's 24.

**A fallback is not enough either.** Handing the 42 shots to BP+LSD-0 gives 43 failures, still clearly worse than Relay-BP
(26 shots against 7, p = 0.001).

## Time

The median shot needed about 1,100 cycles for three solutions, but the mean was 7,900, because the unsolved shots use up
every attempt. On 24 of the shots, with the decoders taking turns on a laptop, the CPU time per shot was:

| Decoder | Mean CPU time per shot |
| --- | ---: |
| BP+LSD-0 | 1.0 s |
| fFTFM-3 | 1.3 s |
| Relay-BP | 2.2 s |
| fFTFM-10 | 2.8 s |

The laptop was busy with other work and a few hard shots dominate the means, so these are rough. They suggest that fFTFM
fits the 10x time category. They do not settle whether it fits 1x.

## How it was run

- **Decoder:** the factorized variant with independent attempts, written in Python with Numba, without the paper's
  optional "zero-exit burst", which trades accuracy for speed. I found no code released by the authors.
- **Settings:** the paper's for the `[[144,12,12]]` code at p = 0.003 to 0.005. For a fault that touches d detectors,
  the learning rates are min(d + 2, 9)/16 on edges and min(d + 3, 9)/16 on the final decision. The priors are not rescaled,
  counters saturate at 6, and an attempt lasts 768 cycles.
- **Randomness:** each shot's random numbers are seeded from its own syndrome, so the order of the shots does not matter.
- **Shots:** sampled with Stim from the task's circuits, seeds 21820261226 (X) and 21820261227 (Z), the first 500 of each.
- **Code and data** (added later on 1 January 2027): [`scouting/ftfm/pilot.py`](../scouting/ftfm/pilot.py) prints these tables and
  reruns the decoder. The shots are in [`scouting/ftfm/results.jsonl`](../scouting/ftfm/results.jsonl), because the same seed gives
  other shots on another type of processor.

**Check against the paper.** On the `[[144,12,12]]` code with bit-flip noise and perfect measurements, my version needed
136 cycles on average at p = 0.06, where the paper reports about 140. At p = 0.02 it failed on 16 of 40,000 shots, or
0.0004, where the paper reports about 0.0003.

**Tuning.** I compared twelve settings on 40 hard shots from a separate sample: other learning rates, prior scalings,
counter limits and attempt lengths. None clearly beat the paper's settings, which solved 30 of the 40 within 6,000 cycles.
The best solved 31. So I kept the paper's settings.

## Not tested

- **The paper's own circuit-level benchmarks.** The check above covers only its simpler noise model, so this note does not
  dispute its results on larger codes.
- **Other tasks.** The paper's advantage is largest on a distance-18 code, and its surface-code results beat Relay-BP too.
- **Other ways to restart.** Unsolved shots are the whole problem here, so a better fallback than BP+LSD-0 is the
  natural next idea.
