---
title: A check with two faults at once is fair, and a memorized table fails it
author: "@MathysRennela"
date: 2027-01-02
kind: note
related_tasks:
  - qldpc-memory.72-12-6
---

# A check with two faults at once is fair, and a memorized table fails it

The correctness gate gives a decoder single faults. A table that lists every single fault with its answer would pass it without decoding
anything. [Issue #395](https://github.com/unitaryfoundation/decoder-challenge/issues/395) proposes to add shots with two or three faults,
which such a table cannot answer. I tested whether good decoders would pass.

- **Two faults: yes.** Every decoder got at least 99.4% right on every model. The bar of today's gate is 98%.
- **Three faults: not with the same bar.** Plain PyMatching got 97.6% right in one group, which is under it.
- **The table fails.** With two faults it got at most 87.4% right.
- **A perfect score would be unfair.** One two-fault shot was answered wrongly by all five decoders.

These are local measurements, not an official result.

## Decoders

Each group has 500 shots with exactly two or three faults. In an even draw every fault of the model is equally likely. In a weighted draw
faults come up by their probability. The table gives wrong answers in the X / Z basis, and all models have p = 0.004.

| Model | Decoder | 2, even | 2, weighted | 3, even | 3, weighted |
| --- | --- | ---: | ---: | ---: | ---: |
| `[[30,4,6]]` | `bplsd` | 0 / 0 | 0 / 0 | 6 / 2 | 0 / 0 |
| | `bposd` | 0 / 0 | 0 / 0 | 6 / 2 | 0 / 0 |
| | `vibelsd` | 0 / 0 | 0 / 0 | 1 / 0 | 0 / 0 |
| | `relaybp`, `relay_nconv5`, `relay_n3_g035_bb` | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 |
| `[[36,4,6]]` | `bplsd`, `bposd` | 0 / 0 | 0 / 0 | 0 / 1 | 0 / 0 |
| | `vibelsd`, `relaybp`, `relay_nconv5`, `relay_n3_g035_bb` | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 |
| `[[72,12,6]]` | `bplsd`, `bposd`, `vibelsd`, `relaybp`, `relay_nconv5`, `relay_n3_g035_bb` | 0 / 0 | 0 / 0 | 0 / 0 | 0 / 0 |
| `[[25,1,5]]` | `bplsd` | 1 / 3 | 0 / 0 | 8 / 5 | 3 / 0 |
| | `ebp_pymatching` | 1 / 2 | 0 / 0 | 6 / 3 | 2 / 0 |
| | `beliefmatching` | 1 / 3 | 0 / 1 | 6 / 4 | 2 / 0 |
| | `pymatching_correlated` | 1 / 3 | 0 / 0 | 7 / 8 | 2 / 1 |
| | `pymatching` | 2 / 0 | 0 / 0 | 8 / 12 | 2 / 3 |

Some mistakes are not the decoder's fault. At distance 5, three faults can look exactly like two others with the opposite answer, and a
decoder that picks the likelier set is then wrong. An even draw makes this more common, because it brings up unlikely faults as often as likely ones.

## A table of single faults

The table holds the syndrome and the answer of every single fault, and predicts no flip for any other syndrome. The figures are wrong answers out of 500
on the same shots, X / Z.

| Model | 2, even | 2, weighted | 3, even | 3, weighted |
| --- | ---: | ---: | ---: | ---: |
| `[[30,4,6]]` | 336 / 318 | 214 / 228 | 372 / 375 | 288 / 290 |
| `[[36,4,6]]` | 290 / 306 | 182 / 179 | 329 / 363 | 270 / 251 |
| `[[72,12,6]]` | 394 / 344 | 285 / 288 | 447 / 417 | 360 / 351 |
| `[[25,1,5]]` | 63 / 72 | 115 / 107 | 78 / 98 | 129 / 152 |

It does hardly better than always predicting no flip.

## What I would add to the gate

Two faults at once, drawn by their probability, 500 shots per basis, with the same 98% bar. The worst decoder here made one mistake in 500 on
such shots, and the bar allows ten. The gate's usual 50 shots would be too few: they allow one mistake.

The slowest case here was `relaybp` on `[[72,12,6]]`: about 9 CPU minutes for the 1,000 shots, on a busy local machine. The other decoders took 4.5 minutes or less.

## Limits

- **The shots must be fresh.** If they are public, a table can hold them too. The check only helps with a seed drawn after the entry is fixed.
- **A cleverer table could still pass.** One that splits a syndrome into two known faults would get these shots right. But that is already
  a small decoder.
- **No color code.** None was in this test, so one should be tried before the check applies to `color-memory`.
- **500 shots per group.** No mistake in 500 puts the failure rate below about 0.6% (95% confidence).

## How it was run

At commit [c5f3775](https://github.com/unitaryfoundation/decoder-challenge/commit/c5f3775), with a fixed seed for each model and basis.
Faults are read with the gate's own function, in [`runner/known_answer.py`](../runner/known_answer.py). The scripts are not in the repository.
