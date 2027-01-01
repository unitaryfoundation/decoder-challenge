---
title: No two single faults share a syndrome but need different answers
author: "@MathysRennela"
date: 2027-01-01
kind: note
related_tasks:
  - qldpc-memory.72-12-6
  - qldpc-memory.48-4-7
  - surface-memory.49-1-7
  - color-memory.37-1-7
---

# No two single faults share a syndrome but need different answers

The correctness gate gives a decoder single faults, one at a time, and asks which observables each one flips. That is fair
only if the syndrome settles the answer. If two faults set off the same detectors but flip different observables, every
decoder gets one of them wrong. [Issue #401](https://github.com/unitaryfoundation/decoder-challenge/issues/401) asked whether
this happens, above all on the models drafted for version 0.3: erasure noise, biased noise, the non-CSS code and the
transversal CNOT.

- **It never happens.** I checked every single fault of all 47 models, 711,308 faults in total, and found no such pair.
- **Good decoders get them all right.** Five baselines on each of 13 v0.3 models made no mistake in 130,000 decodes.
- **The gate stays as it is.** A perfect decoder scores 100% on it, whichever faults are drawn.

These are local measurements, not an official result.

## Every fault of every model

The 47 models are the 24 of version 0.2 and the 23 drafted for version 0.3 on 1 January 2027, with both memory bases
counted. For each I listed every error mechanism, grouped them by syndrome, and counted the syndromes that come with more than
one answer. A fault that flips an observable and sets off no detector would count too.

The table gives the faults in the X and Z basis.

| Model | Version | Faults, X / Z | Ambiguous syndromes |
| --- | --- | ---: | ---: |
| `surface-memory.25-1-5` | 0.2 | 1,970 / 1,967 | 0 |
| `qldpc-memory.30-4-6` | 0.2 | 7,740 / 7,740 | 0 |
| `qldpc-memory.72-12-6` | 0.2 | 16,200 / 16,164 | 0 |
| `qldpc-memory.56-6-7` | 0.2 | 14,784 / 14,784 | 0 |
| `qldpc-memory.48-4-7` | 0.2 | 12,000 / 12,000 | 0 |
| `surface-memory.49-1-7` | 0.2 | 6,091 / 6,090 | 0 |
| `qldpc-memory.102-8-6` | 0.2 | 20,551 / 20,536 | 0 |
| `qldpc-memory.130-14-6` | 0.2 | 20,270 / 20,190 | 0 |
| `qldpc-memory.90-4-9` | 0.2 | 30,420 / 30,150 | 0 |
| `qldpc-memory.104-30-8` | 0.2 | 49,738 / 49,738 | 0 |
| `color-memory.37-1-7` | 0.2 | 9,941 / 9,143 | 0 |
| `color-memory.19-1-5` | 0.2 | 3,128 / 2,788 | 0 |
| `surface-memory.49-1-7-erasure` | 0.3 draft | 14,441 / 14,440 | 0 |
| `surface-memory.49-1-7-xzzx` | 0.3 draft | 6,113 / 6,115 | 0 |
| `logical-gates.50-2-5` | 0.3 draft | 7,671 / 7,671 | 0 |
| `qldpc-memory.30-4-6-si1000` | 0.3 draft | 7,740 / 7,740 | 0 |
| `qldpc-memory.108-12-6` | 0.3 draft | 23,760 / 25,308 | 0 |
| `qldpc-memory.48-4-7-biased` | 0.3 draft | 12,000 / - | 0 |
| `qldpc-memory.30-4-6-erasure` | 0.3 draft | 18,240 / 18,240 | 0 |
| `qldpc-memory.150-30-8` | 0.3 draft | 38,100 / 37,935 | 0 |
| `qldpc-memory.72-12-6-low-rate` | 0.3 draft | 16,200 / 16,164 | 0 |
| `surface-memory.49-1-7-low-rate` | 0.3 draft | 6,091 / 6,090 | 0 |
| `qldpc-memory.36-4-6` | 0.3 draft | 8,964 / 8,964 | 0 |
| `logical-gates.98-2-7` | 0.3 draft | 9,599 / 9,599 | 0 |

There is a simple reason to expect this. Two faults with one syndrome and different answers add up to a logical error that no
detector sees. So a model has such a pair only if two faults are enough for an undetected logical error. Every code here has
distance 5 or more, and the count shows that none of the circuits lowers that to two.

**The approximation in the erasure and biased models does no harm here.** Stim builds them with
`approximate_disjoint_errors`. That changes the probabilities of the faults, not the detectors and observables of each one.

## Decoders on single faults

For 13 models of version 0.3 I drew 1,000 single faults evenly and 1,000 by their probability, and gave all of them to five baselines.

| Models | Decoders | Decodes | Failures |
| --- | --- | ---: | ---: |
| `[[108,12,6]]`, X and Z | qLDPC set | 20,000 | 0 |
| `[[30,4,6]]`, erasure noise, X and Z | qLDPC set | 20,000 | 0 |
| `[[30,4,6]]`, SI1000 noise, X and Z | qLDPC set | 20,000 | 0 |
| `[[48,4,7]]`, biased noise, X | qLDPC set | 10,000 | 0 |
| `[[50,2,5]]`, transversal CNOT, X and Z | qLDPC set | 20,000 | 0 |
| `[[49,1,7]]`, erasure noise, X and Z | surface set | 20,000 | 0 |
| `[[49,1,7]]`, XZZX under biased noise, X and Z | surface set | 20,000 | 0 |

- **qLDPC set:** `bplsd`, `bposd`, `relaybp`, `relay_nconv5` and `relay_n3_g035_bb`.
- **Surface set:** `bplsd`, `ebp_pymatching`, `beliefmatching`, `pymatching_correlated` and `pymatching`.

For the other new codes, `[[150,30,8]]`, `[[36,4,6]]` and the transversal CNOT `[[98,2,7]]`, I ran only the sample the gate itself draws, 50
faults per group and basis. `bplsd`, `relay_nconv5` and `relay_n1_g035_sf` answered all of them correctly.

## Limits

- **Single faults only.** The result says nothing about shots with two or more faults, where the same syndrome can have more than one
  likely answer.
- **The decoder runs are samples.** No failure in 1,000 even draws puts a decoder's failure rate on single faults below about 0.3% on that
  model (95% confidence). The count of ambiguous syndromes is exact.
- **The drafts can still change.** A test now repeats the count on every model it can build, so a change that brings in an
  ambiguous syndrome fails.

## How it was run

- **Count:** [`tests/test_ambiguous_faults.py`](../tests/test_ambiguous_faults.py) repeats it. It reads the faults with the gate's own
  function, in [`runner/known_answer.py`](../runner/known_answer.py), and compares each model with its pinned hash. `[[150,30,8]]` and `[[36,4,6]]` need the
  circuits of the qLDPC Code Challenge, so the test skips them until they are built with `suite/build.py --next`.
- **Decoders on 13 models:** run at commit [c5f3775](https://github.com/unitaryfoundation/decoder-challenge/commit/c5f3775). The hashes of
  the 13 models are the ones pinned today. Each shot holds one fault, drawn with a fixed seed for each model. The script is not in the repository.
- **Decoders on the other codes:** the gate's own sample, with its public seed 20261219.
