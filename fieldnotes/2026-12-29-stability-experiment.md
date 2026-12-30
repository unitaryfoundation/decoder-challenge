---
title: A stability experiment ranks our decoders the way a memory experiment does
author: "@MathysRennela"
---

# A stability experiment ranks our decoders the way a memory experiment does

Every ranked task of the challenge is a memory experiment: it asks whether a stored logical qubit
survives. A stability experiment asks something else: can the decoder tell the value of a product of
checks, when any check can be misread? Lattice surgery depends on this
([Gidney, arXiv:2204.13834](https://arxiv.org/abs/2204.13834)). In
[#281](https://github.com/unitaryfoundation/decoder-challenge/issues/281) we asked whether such a
task would separate decoders differently, so I built one on the surface code and compared five decoders.

- With the challenge's uniform noise it mostly does not. Next to serial BP+LSD-0, each decoder did about as well
  on stability as on memory.
- With SI1000 noise, where readout is much worse, one decoder moves: plain PyMatching does about 18% better on stability
  than its memory result suggests, and catches up with BP+LSD-0. The others do not move. This run was added on 30 December.
- EBP + PyMatching failed least often in all eight experiments, so a stability task would have the same leader as the memory task.

These are local draft measurements, not official results.

## The experiment

The patch is a square of data qubits with the same type of check on all four sides. It stores no
logical qubit. Instead, the checks of that type always multiply to +1, and the decoder must recover
that product. Misreading one check in every round flips the answer unseen. So the distance is the
number of rounds, not the width of the patch.

I paired each stability experiment with a memory experiment under the same noise, the challenge's
uniform noise at p = 0.003. The sizes were chosen, with PyMatching alone, to have about as many
detectors and failures. The two parts of a pair have different distances.

| Pair | Experiment | Distance | Detectors | Shots |
| --- | --- | ---: | ---: | ---: |
| Larger | Stability, 8 by 8 qubits, 5 rounds | 5 | 310 | 8,000 |
| Larger | Memory, `[[49,1,7]]`, 7 rounds | 7 | 336 | 8,000 |
| Smaller | Stability, 6 by 6 qubits, 4 rounds | 4 | 137 | 20,000 |
| Smaller | Memory, `[[25,1,5]]`, 5 rounds | 5 | 120 | 20,000 |

Readout and reset errors do matter more here. Without them, PyMatching's failure rate falls by about
two thirds on stability, and by about a quarter on memory. They are not the only cause: removing
gate errors or idling errors alone also cuts the stability failures by 61% to 78%.

## Results

Within an experiment, every decoder saw the same shots, half in each basis. "Fast Relay-BP" is
`relay_nconv1` in `baselines/baselines.py`. Each cell gives the failure rate and its 95% interval.

| Decoder | Stability, larger | Memory, larger | Stability, smaller | Memory, smaller |
| --- | --- | --- | --- | --- |
| EBP + PyMatching | 1.55% (1.30 to 1.84) | 1.76% (1.50 to 2.07) | 2.10% (1.92 to 2.31) | 2.57% (2.36 to 2.80) |
| BeliefMatching | 1.94% (1.66 to 2.26) | 2.04% (1.75 to 2.37) | 2.33% (2.13 to 2.55) | 2.86% (2.64 to 3.10) |
| Fast Relay-BP | 2.34% (2.03 to 2.69) | 2.54% (2.22 to 2.91) | 2.50% (2.29 to 2.72) | 3.31% (3.07 to 3.57) |
| BP+LSD-0, serial | 2.38% (2.06 to 2.73) | 2.51% (2.19 to 2.88) | 2.67% (2.46 to 2.91) | 3.16% (2.92 to 3.41) |
| PyMatching | 2.74% (2.40 to 3.12) | 3.26% (2.90 to 3.67) | 3.16% (2.93 to 3.41) | 3.94% (3.68 to 4.22) |

The rates themselves differ between experiments, so the fair comparison is each decoder's failures
divided by BP+LSD-0's on the same shots. The last column divides the stability figure by the memory
one: 1 means that the two experiments separate the decoder from BP+LSD-0 equally.

| Pair | Decoder | Stability | Memory | Stability over memory |
| --- | --- | ---: | ---: | --- |
| Larger | EBP + PyMatching | 0.65 | 0.70 | 0.93 (0.76 to 1.13) |
| Larger | BeliefMatching | 0.82 | 0.81 | 1.01 (0.84 to 1.21) |
| Larger | Fast Relay-BP | 0.98 | 1.01 | 0.97 (0.80 to 1.18) |
| Larger | PyMatching | 1.15 | 1.30 | 0.89 (0.73 to 1.08) |
| Smaller | EBP + PyMatching | 0.79 | 0.81 | 0.97 (0.88 to 1.06) |
| Smaller | BeliefMatching | 0.87 | 0.91 | 0.96 (0.88 to 1.05) |
| Smaller | Fast Relay-BP | 0.93 | 1.05 | 0.89 (0.81 to 0.98) |
| Smaller | PyMatching | 1.18 | 1.25 | 0.95 (0.86 to 1.04) |

These intervals rule out large differences only. A shift of 10% on the smaller pair, or 20% on the
larger one, could still be there. Fast Relay-BP's 11% on the smaller pair is the only one whose interval leaves out 1. With
eight comparisons that can be chance, and it did not come back with SI1000 noise.

## The same with SI1000 noise

SI1000 imitates superconducting hardware: measurements fail five times as often as two-qubit gates, and resets twice as often. This run uses
p = 0.0025, as `si1000.30-4-6` does, and twice as many shots. The stability experiments got one more round, to keep the
failure rates of a pair close.

| Decoder | Stability, larger (8 by 8, 6 rounds) | Memory, larger (`[[49,1,7]]`) | Stability, smaller (6 by 6, 5 rounds) | Memory, smaller (`[[25,1,5]]`) |
| --- | --- | --- | --- | --- |
| EBP + PyMatching | 1.99% (1.79 to 2.22) | 1.76% (1.56 to 1.97) | 2.12% (1.99 to 2.27) | 2.75% (2.59 to 2.91) |
| BeliefMatching | 2.19% (1.97 to 2.43) | 1.86% (1.66 to 2.08) | 2.23% (2.09 to 2.38) | 2.99% (2.83 to 3.16) |
| Fast Relay-BP | 2.67% (2.44 to 2.94) | 2.36% (2.14 to 2.61) | 2.42% (2.27 to 2.57) | 3.17% (3.01 to 3.35) |
| BP+LSD-0, serial | 2.87% (2.62 to 3.14) | 2.49% (2.26 to 2.74) | 2.71% (2.56 to 2.88) | 3.42% (3.24 to 3.60) |
| PyMatching | 3.01% (2.75 to 3.28) | 3.19% (2.93 to 3.48) | 2.69% (2.54 to 2.85) | 4.11% (3.92 to 4.31) |

The larger pair has 16,000 shots per experiment and the smaller one 40,000. Relative to BP+LSD-0, as before:

| Pair | Decoder | Stability | Memory | Stability over memory |
| --- | --- | ---: | ---: | --- |
| Larger | EBP + PyMatching | 0.69 | 0.71 | 0.98 (0.86 to 1.12) |
| Larger | BeliefMatching | 0.76 | 0.75 | 1.02 (0.89 to 1.17) |
| Larger | Fast Relay-BP | 0.93 | 0.95 | 0.98 (0.86 to 1.13) |
| Larger | PyMatching | 1.05 | 1.28 | 0.82 (0.72 to 0.93) |
| Smaller | EBP + PyMatching | 0.78 | 0.81 | 0.97 (0.91 to 1.04) |
| Smaller | BeliefMatching | 0.82 | 0.88 | 0.94 (0.88 to 1.00) |
| Smaller | Fast Relay-BP | 0.89 | 0.93 | 0.96 (0.89 to 1.03) |
| Smaller | PyMatching | 0.99 | 1.20 | 0.82 (0.77 to 0.88) |

PyMatching's shift is the same size in both pairs, and on the smaller one it is far too large for chance. A
possible reason is that PyMatching ignores errors that trigger more than two detectors, and that these matter less when
most failures come from misread checks. I did not test that.

## What this means for the challenge

- **There is no strong case for a ranked stability task** on the surface code, with either noise. It
  would mostly repeat what `surface-memory.49-1-7` already measures, and EBP + PyMatching, which
  holds the record there, leads here too. With SI1000 noise the experiment does separate decoders a little
  differently, but only for plain PyMatching, which is not a contender.
- **It could still be a reported-only task**, to show that a decoder can handle an experiment that is
  not a memory. That needs no change to the evaluator's scoring.

## Not tested

I did not test more rounds, codes other than the surface code, slower Relay-BP settings, or timing in
the worker container.

The circuits, the test of their distance, the seeds and every failed shot are in `scouting/stability`.
