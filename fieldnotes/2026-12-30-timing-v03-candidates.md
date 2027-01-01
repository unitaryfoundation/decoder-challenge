---
title: Timing the candidate tasks for v0.3
author: "@MathysRennela"
---

# Timing the candidate tasks for v0.3

Fifteen possible tasks for the version after v0.2 were timed in the worker container on GitHub's runners
([run](https://github.com/unitaryfoundation/decoder-challenge/actions/runs/52726794603), 30 December 2026, 16.5
machine-hours). The timing decides two things: whether a decoder fits a time category, and how many shots an
official run can decode, and so how small an improvement it can confirm. Issue
[#314](https://github.com/unitaryfoundation/decoder-challenge/issues/314) lists the candidates.

- **Every decoder tried kept to its time limit**, 1.05 times serial BP+LSD-0 at 1x and 10 times at 10x.
- **Ten candidates look ready to rank**, six of them in both categories.
- **The Gross code `[[144,12,12]]` is feasible at 1x**, but no decoder is known to beat the reference there. Three more settings should be tried first.
- **Four candidates add little**, for the reasons below.

These are drafts, not official results, and ranking a task is a maintainer's decision.

## Results

"Time" is relative to serial BP+LSD-0 in the same job: the median of five jobs, then the range. "Improvement" is
the smallest cut in failures that an official run would reliably confirm, from `mde` in `site/site_limits.py`. It runs from
decoders that mostly fail on the same shots to decoders that often fail on different ones.

### At 1x

| Task | Decoder | Time | Shots per basis | Improvement |
| --- | --- | --- | ---: | --- |
| Erasure, `[[49,1,7]]`, p = 0.02 | EBP+PyMatching | 0.08 (0.08 to 0.10) | 16,600 | 5% to 6% |
| XZZX surface code, bias 10, p = 0.007 | EBP+PyMatching | 0.09 (0.06 to 0.10) | 51,700 | 5% to 6% |
| Transversal CNOT, p = 0.003 | BP+LSD-0 | 1 | 41,300 | 5% |
| SI1000, `[[30,4,6]]`, p = 0.0025 | `relay_nconv1` | 0.22 (0.21 to 0.29) | 7,400 | 5% to 6% |
| Biased, `[[48,4,7]]`, p = 0.003 | `relay_nconv1` | 0.14 (0.12 to 0.18) | 16,900 | 5% to 6% |
| Non-CSS `[[108,12,6]]`, p = 0.0035 | `relay_nconv1` | 0.39 (0.33 to 0.46) | 2,640 | 6% to 7% |
| Erasure, `[[30,4,6]]`, p = 0.01 | `relay_nconv1` | 0.22 (0.20 to 0.27) | 2,100 | 6% to 7% |
| `[[49,1,7]]` surface code, p = 0.0015 | EBP+PyMatching | 0.12 (0.09 to 0.13) | 64,800 | 6% to 8% |
| `[[72,12,6]]`, p = 0.003 | `relay_nconv5` | 0.26 (0.23 to 0.29) | 5,780 | 6% to 10% |
| `[[150,30,8]]`, p = 0.0025 | `relay_n1_g035_sf` | 0.42 (0.37 to 0.56) | 1,590 | 6% to 10% |
| `[[25,1,5]]` surface code, p = 0.001 | EBP+PyMatching | 0.31 (0.21 to 0.32) | 667,000 | 5% to 6% |
| `[[102,8,6]]`, p = 0.003 | `relay_nconv1` | 0.20 (0.15 to 0.23) | 3,850 | 6% to 10% |
| `[[49,1,7]]` surface code, p = 0.0012 | EBP+PyMatching | 0.18 (0.16 to 0.20) | 80,500 | 6% to 10% |
| Gross code `[[144,12,12]]`, p = 0.003 | BP+LSD-0 | 1 | 246 | 6% to 10% |
| `[[150,30,10]]`, p = 0.002 | BP+LSD-0 | 1 | 171 | 10% to 19% |

### At 10x

| Task | Decoder | Time | Shots per basis | Improvement |
| --- | --- | --- | ---: | --- |
| XZZX surface code, bias 10, p = 0.007 | EBP+PyMatching | 0.09 (0.06 to 0.10) | 7,760 | 6% |
| Transversal CNOT, p = 0.003 | `relay_n20_g010_sf` | 5.6 (5.4 to 6.5) | 6,200 | 5% to 6% |
| Erasure, `[[49,1,7]]`, p = 0.02 | EBP+PyMatching | 0.08 (0.08 to 0.10) | 2,490 | 6% to 8% |
| SI1000, `[[30,4,6]]`, p = 0.0025 | `relaybp` | 2.8 (2.4 to 3.6) | 1,110 | 6% to 10% |
| Biased, `[[48,4,7]]`, p = 0.003 | `relaybp` | 2.8 (2.1 to 3.2) | 2,540 | 6% to 10% |
| Non-CSS `[[108,12,6]]`, p = 0.0035 | `relay_n30_g010_sf` | 1.9 (1.5 to 2.1) | 396 | 13% to 23% |
| Erasure, `[[30,4,6]]`, p = 0.01 | `relaybp` | 3.0 (2.8 to 3.1) | 314 | 19% to 35% |

The failure rates behind "improvement" are those of the local tests where there was a large enough one, and of this run for
the `[[25,1,5]]`, `[[49,1,7]]`, `[[72,12,6]]`, `[[102,8,6]]`, `[[144,12,12]]` and `[[150,30,10]]` memory tasks.
The figures assume ten tasks in a category. With twenty, each rises by at most two percentage points.

## What I would rank

- **In both categories:** erasure on `[[49,1,7]]`, XZZX, the transversal CNOT, SI1000, the non-CSS code, and biased noise.
  A longer local test has since confirmed `relay_nconv1` over `relay_n1_g035_sf` on the biased task ([note](2026-12-29-pilots-noise-models.md)).
- **Four of the 1x records should be longer searches.** `relay_nconv1` leaves most of the time limit unused on these tasks, so a second
  run timed two decoders that search longer: see below.
- **At 1x only:** erasure on `[[30,4,6]]`, `[[150,30,8]]`, `[[72,12,6]]` at p = 0.003, and the `[[49,1,7]]` surface code at p = 0.0015.

On four of these tasks the first record would be easy to name but not special: EBP+PyMatching already leads
the ordinary surface code, and BP+LSD-0 would hold the transversal CNOT at 1x.

By my rough estimate, first records for all of this take about 170 machine-hours of official runs, 30 of them for the transversal
CNOT at 1x, where the reference decoder is timed against itself. That leaves out the tasks v0.2 already ranks.

## Longer searches at 1x

In local tests, `relay_n3_g035_bb` and `relay_nconv5` fail less often than `relay_nconv1` on the biased, SI1000, non-CSS and `[[30,4,6]]`
erasure tasks ([noise models](2026-12-29-pilots-noise-models.md), [non-CSS](2026-12-29-pilots-noncss-and-gates.md)). A
[second run](https://github.com/unitaryfoundation/decoder-challenge/actions/runs/52830948884) timed both on GitHub's runners on
30 December 2026, in 5.4 machine-hours. No job failed. Time is relative to serial BP+LSD-0, the median of five jobs and then the range.

| Task | `relay_n3_g035_bb` | `relay_nconv5` | Suggested first 1x record |
| --- | ---: | ---: | --- |
| Biased, `[[48,4,7]]`, p = 0.003 | 0.46 (0.43 to 0.49) | 0.73 (0.60 to 0.75) | `relay_nconv5` |
| SI1000, `[[30,4,6]]`, p = 0.0025 | 0.53 (0.52 to 0.60) | 0.83 (0.73 to 0.94) | `relay_nconv5` |
| Erasure, `[[30,4,6]]`, p = 0.01 | 0.60 (0.49 to 0.69) | 0.90 (0.75 to 1.05) | `relay_nconv5` |
| Non-CSS `[[108,12,6]]`, p = 0.0035 | 0.66 (0.59 to 0.94) | 0.93 (0.88 to 1.21) | `relay_n3_g035_bb` |

The limit of 1.05 applies to an entry's total time over all its shards, so one slow job does not fail it. Over the five jobs together,
`relay_nconv5` takes 0.70 times as long as BP+LSD-0 on the biased task, 0.83 on SI1000, 0.88 on erasure and 1.02 on the non-CSS code.
On the first three it keeps well under the limit. On the non-CSS code it is too close, so the shorter search is suggested there.

`relay_nconv5` also had slightly fewer failures than `relay_n3_g035_bb` in the local tests on all four tasks: 333 against 352, 67 against
73, 25 against 28, and 25 against 28. Those gaps are small enough to be chance.

## What I would not rank yet

- **The Gross code.** BP+LSD-0 failed on 44 of 200 shots, at 12 seconds a shot, and nothing better is known yet.
  `relay_nconv1` was already tried locally at p = 0.003: it failed on 28 of 40 shots, where BP+LSD-0 failed on 5, and took about 7 times as
  long ([note](2026-12-29-pilots-larger-codes.md)). Still to try: `relay_n1_g035_sf` for 1x, then
  `relay_n10_g065_sf` and `relay_n30_g010_sf` to see how far the failure rate can fall. On `[[150,30,8]]` these three
  beat `relay_nconv1`. If the best decoder failed on 5%, only improvements of 11% to 20% would show.
- **`[[150,30,10]]`.** It is slower still, and `[[150,30,8]]` covers the same kind of code much better.
- **`[[102,8,6]]` at p = 0.003.** v0.2 already ranks this code at a higher rate, but that is also true of `[[72,12,6]]` and
  the `[[49,1,7]]` surface code above. I suggest one low rate per track, and this one changes least: the best failure rate at 1x falls
  from 3.1% to 1.4%. On `[[72,12,6]]` it falls from 3.1% to 0.9%, and on `[[49,1,7]]` from 0.35% to 0.12%.
- **`[[49,1,7]]` at p = 0.0012.** It is the weaker of the two low rates, and one is enough.
- **`[[25,1,5]]` at p = 0.001.** It is measured very precisely, but the code is small, and `[[49,1,7]]` at p = 0.0015 asks the same question.
- **Erasure on `[[30,4,6]]` at 10x.** Only improvements of 19% or more would show.
- **`[[150,30,8]]` at 10x.** An official run would see about 164 failures, so only improvements of 17% to 31% would show.
  Its slow decoders were not timed on GitHub. On the laptop the best one, `relay_n30_g010_sf`, took 8 to 10 times as long as BP+LSD-0,
  close to the limit. This is a close call: `[[56,6,7]]`, which is ranked at 10x, is about as weak.
