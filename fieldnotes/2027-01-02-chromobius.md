---
title: Chromobius is thousands of times faster than BP+LSD on the color code, and fails more often
author: "@MathysRennela"
date: 2027-01-02
kind: note
related_tasks:
  - color-memory.37-1-7
---

# Chromobius is thousands of times faster than BP+LSD on the color code, and fails more often

[Issue #279](https://github.com/unitaryfoundation/decoder-challenge/issues/279) asks to add `chromobius` 1.1.1, a matching-based color code decoder, to the worker image. A package needs to be
useful for the challenge to go in, so I tested it on the ranked color code task, `color-memory.37-1-7`.

- **It is less accurate.** It failed on 5.8% of shots. Serial BP+LSD-0, the reference decoder, failed on 3.7%. The two baselines that hold the first records did better still: VibeLSD failed on 2.8% and Relay-BP on 1.7%.
- **It is far faster.** It needs about 0.2 ms a shot, against 0.6 to 1.4 s for the others.
- **Speed is not ranked.** The 1x category already allows as much time as BP+LSD-0 takes, so an entry gains nothing from being faster than that.

So it would not compete for a record in either time category, and I recommend not adding it. These are local measurements, not an official result.

## Results

All decoders got the same fresh shots of the ranked models, at p = 0.003. Chromobius is fast enough for 50,000 shots per basis. The others decoded the first 2,000 of them.

| Decoder | Shots per basis | Failures, X | Failures, Z | Failure rate | CPU time per shot |
| --- | ---: | ---: | ---: | ---: | ---: |
| `chromobius` 1.1.1 | 50,000 | 2,752 | 3,097 | 5.8% | 0.2 ms |
| `bplsd` | 2,000 | 75 | 71 | 3.7% | 0.7 s |
| `vibelsd_l32_m1` | 2,000 | 60 | 51 | 2.8% | 0.7 s |
| `relay_n10_g065_sf` | 2,000 | 38 | 29 | 1.7% | 1.4 s |

On the 4,000 shots that all four decoded, Chromobius failed on 234. Compared shot by shot, it loses to each of the others:

| Against | Only Chromobius failed | Only the other failed | p-value |
| --- | ---: | ---: | ---: |
| `bplsd` | 177 | 93 | 4e-7 |
| `vibelsd_l32_m1` | 187 | 68 | 5e-14 |
| `relay_n10_g065_sf` | 193 | 30 | 2e-30 |

## Limits

- **One task.** I did not test other distances or error rates. Chromobius could do better elsewhere.
- **On its own only.** A decoder could use it as a quick first step and hand the hard shots to a slower one. Nobody has proposed such an entry yet, and it would be a good reason to ask again.
- **CPU times are from a busy machine** and are good for orders of magnitude only.

## How it was run

Locally, with the published wheel of `chromobius` 1.1.1, outside the worker image. The models are the ones pinned in [`suite/tasks/MANIFEST.json`](../suite/tasks/MANIFEST.json), and the other decoders are in
[`baselines/baselines.py`](../baselines/baselines.py). The script is not in the repository.
