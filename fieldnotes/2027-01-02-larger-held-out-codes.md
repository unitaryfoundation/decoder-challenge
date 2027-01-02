---
title: Larger held-out codes leave few failures to count, and [[112,6,8]] is the best candidate
author: "@MathysRennela"
date: 2027-01-02
kind: note
---

# Larger held-out codes leave few failures to count, and `[[112,6,8]]` is the best candidate

`general` entries are also scored on a pool of codes that are in no task. The qLDPC ones have at most 72 qubits and distance 8, while
ranked codes go up to 130 qubits. [Issue #403](https://github.com/unitaryfoundation/decoder-challenge/issues/403) asks for larger ones. I tried ten, of 78 to 128 qubits.

- **Best candidate: `[[112,6,8]]` at p = 0.004.** The reference decoder fails on 9 of 200 shots in each basis, and takes 2.0 s a shot in X and 1.2 s in Z.
- **Possible: `[[96,4,10]]` at p = 0.004.** It is slower, so a run would count only about eight reference failures over both bases.
- **Three are far too slow or too easy.** `[[100,20,8]]` and `[[120,24,8]]` take minutes a shot, and `[[112,2,10]]` hardly fails even at p = 0.005.
- **Slow decoders would run out of time.** At p = 0.004, `relay_nconv5` took eight to ten times as long as the reference on both candidates. An entry's limit there is ten times the reference's time.

These are small local runs, not official results. All are in the X basis, except one on `[[112,6,8]]`.

## Results

The held-out job gives the reference, serial BP+LSD-0, about 1,000 s for both bases together. The last column is what it would decode in that time at the
speed of this machine. The pool's rule asks for at least 100. A decoder stopped after 20 CPU minutes, so some have fewer than 200 shots.

| Code | p | BP+LSD-0 failures | Time per shot | `relay_nconv5` failures | Time per shot | Shots per basis in 1,000 s |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `[[112,6,8]]` | 0.003 | 1 of 200 | 2.5 s | 2 of 200 | 5.6 s | 200 |
| | 0.004 | 9 of 200 | 2.0 s | 1 of 61 | 20 s | 260 |
| | 0.005 | 32 of 200 | 2.6 s | 7 of 38 | 32 s | 190 |
| `[[96,4,10]]` | 0.003 | 0 of 200 | 3.5 s | 0 of 139 | 8.6 s | 140 |
| | 0.004 | 6 of 200 | 3.7 s | 2 of 32 | 38 s | 130 |
| | 0.005 | 28 of 200 | 4.8 s | 6 of 18 | 69 s | 100 |
| `[[112,2,10]]` | 0.003 | 0 of 200 | 0.7 s | 0 of 200 | 1.7 s | 770 |
| | 0.004 | 1 of 200 | 0.8 s | 3 of 200 | 2.9 s | 660 |
| | 0.005 | 2 of 200 | 0.7 s | 4 of 160 | 7.5 s | 690 |
| `[[128,8,9]]` | 0.003 | 5 of 199 | 6.0 s | 0 of 53 | 23 s | 80 |
| `[[78,4,10]]` | 0.003 | 10 of 197 | 6.1 s | 3 of 71 | 17 s | 80 |
| `[[90,8,10]]` | 0.003 | 4 of 105 | 12 s | 0 of 40 | 30 s | 40 |
| `[[80,8,8]]` | 0.003 | 1 of 91 | 13 s | 2 of 138 | 9.5 s | 40 |
| `[[84,10,9]]` | 0.003 | 3 of 90 | 13 s | 1 of 71 | 19 s | 40 |
| `[[100,20,8]]` | 0.003 | 10 of 10 | 124 s | 3 of 3 | 405 s | 4 |
| `[[120,24,8]]` | 0.003 | 5 of 5 | 246 s | 4 of 4 | 423 s | 2 |

In the Z basis, `[[112,6,8]]` at p = 0.004 gave 9 failures of 200 for BP+LSD-0, at 1.2 s a shot, and 7 of 122 for `relay_nconv5`, at 9.9 s. With both bases, the
reference would decode about 310 shots per basis in its 1,000 s and count about 28 failures.

These shots are too few to say which of the two decoders is better.

## What I would do

1. Time `[[112,6,8]]` at p = 0.004 on GitHub's runners, then add it to the v0.3 pool.
2. Add `[[96,4,10]]` only if a figure from about 260 shots is worth a job in some official runs.
3. Leave out the other eight, unless the reference gets more time. `[[78,4,10]]` and `[[128,8,9]]` are the next best.

Adding a code also means changing the pool's rule in [`suite/held_out.json`](../suite/held_out.json), which now stops at 72 qubits, distance 8 and 25,000 error mechanisms.
`[[112,6,8]]` has 26,824 mechanisms in each basis, and `[[96,4,10]]` has 34,944.

## Limits

- **Times are from a busy local machine.** They rank the codes, but the budgets need a timing on GitHub's runners.
- **The pool's rule picks p = 0.004 for codes with checks of weight 6 or less.** `[[78,4,10]]`, `[[128,8,9]]` and `[[90,8,10]]` are such codes, and I ran them at 0.003 only.
- **No color code.** The issue also asks for a color code pool. That waits for other tests.

## How it was run

The codes were chosen by family and size, before any result. Their circuits come from the QEC Challenge at the commit that [`suite/suite.json`](../suite/suite.json)
pins. Both decoders saw the same shots, one at a time on one CPU. The scripts are not in the repository.
