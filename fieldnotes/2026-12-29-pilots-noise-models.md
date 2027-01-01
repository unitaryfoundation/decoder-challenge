---
title: Small test runs on erasure, SI1000 and biased noise
author: "@MathysRennela"
---

# Small test runs on erasure, SI1000 and biased noise

All ranked tasks use the same uniform noise. Issues
[#282](https://github.com/unitaryfoundation/decoder-challenge/issues/282) and
[#287](https://github.com/unitaryfoundation/decoder-challenge/issues/287) propose ranking tasks with
other noise models. A ranked task must tell decoders apart, so I ran the baselines on each
proposal and compared their failure rates.

- **Ready for the next step:** erasure on the `[[49,1,7]]` surface code, and SI1000 noise on `[[30,4,6]]`.
- **Ready too, after a longer test:** biased noise on `[[48,4,7]]`.
- **Works at a higher rate:** erasure on `[[30,4,6]]` at p = 0.01, tested after the first version of this note.
- **Works at a higher rate too:** biased noise on the XZZX surface code, at p = 0.005 and 0.007. Also tested later.

These are small local runs, not official results. Times are relative to serial BP+LSD-0, measured
on a shared laptop, so they only suggest which time category a decoder fits. In v0.2, "1x" is for
decoders about as fast as BP+LSD-0 and "10x" for those up to ten times slower.

## Erasure on the surface code

In this model, most errors on two-qubit gates are erasures: the hardware reports where they
happened, and the decoder can use that. `[[49,1,7]]`, p = 0.02, 800 shots:

| Decoder | Failures | Failure rate (95% interval) | Relative time |
| --- | ---: | --- | ---: |
| EBP+PyMatching | 27 | 3.4% (2.3% to 4.9%) | 0.10 |
| BeliefMatching | 57 | 7.1% (5.5% to 9.1%) | 0.33 |
| BP+OSD-0 | 82 | 10.3% (8.3% to 12.6%) | 0.96 |
| BP+LSD-0 | 86 | 10.8% (8.8% to 13.1%) | 1 |
| PyMatching | 313 | 39.1% (35.8% to 42.6%) | 0.0005 |

The best and worst decoders are more than ten times apart, the widest spread in these runs.
EBP+PyMatching clearly leads and fits both time categories. Only these five decoders were tested,
and none was built for erasure.

## SI1000 noise

SI1000 imitates superconducting hardware, where measurements fail more often than gates.
`[[30,4,6]]`, p = 0.0025, 800 shots. The first two rows are the same method with a long and a short search:

| Decoder | Failures | Failure rate (95% interval) | Relative time |
| --- | ---: | --- | ---: |
| Relay-BP, pinned baseline (`relaybp`) | 35 | 4.4% (3.2% to 6.0%) | 3.5 |
| Relay-BP, fast (`relay_nconv1`) | 58 | 7.3% (5.7% to 9.3%) | 0.28 |
| BP+LSD-0 | 90 | 11.3% (9.2% to 13.6%) | 1 |

Each step in this table is larger than chance would explain (p below 0.001). There is a clear
leader in each time category. An even shorter Relay-BP search (`relay_n1_g035_sf`) failed on 9.3%,
in a third of the time of the fast one.

## Biased noise

Here phase errors are ten times as likely as the others. `[[48,4,7]]`, p = 0.003, 400 shots,
in the X memory basis only, the one those errors affect:

| Decoder | Failures | Failure rate (95% interval) | Relative time |
| --- | ---: | --- | ---: |
| Relay-BP, pinned baseline (`relaybp`) | 16 | 4.0% (2.5% to 6.4%) | 3.7 |
| Relay-BP, fast (`relay_nconv1`) | 32 | 8.0% (5.7% to 11.1%) | 0.11 |
| BP+LSD-0 | 39 | 9.8% (7.2% to 13.1%) | 1 |

The pinned baseline clearly leads. The fast decoders cannot be told apart from BP+LSD-0 in 400 shots.
That includes an even shorter search (`relay_n1_g035_sf`, 8.3%).

So I ran the fast ones again on 12,000 new shots:

| Decoder | Failures | Failure rate (95% interval) | Relative time |
| --- | ---: | --- | ---: |
| Relay-BP, fast (`relay_nconv1`) | 1,002 | 8.4% (7.9% to 8.9%) | 0.18 |
| Relay-BP, faster (`relay_n1_g035_sf`) | 1,197 | 10.0% (9.5% to 10.5%) | 0.06 |
| BP+LSD-0 | 1,322 | 11.0% (10.5% to 11.6%) | 1 |

`relay_nconv1` is clearly the best of the three (p below 1e-20 against each). It uses less than a fifth of the time allowed at 1x,
so a slightly longer search could do better still. On the same code with uniform noise, v0.2's first 1x record is such a search,
`relay_n3_g035_bb`.

## Erasure on a qLDPC code

At p = 0.003 no decoder failed more than once in 400 shots, on `[[30,4,6]]` or `[[48,4,7]]`. So I ran
`[[30,4,6]]` again at p = 0.01, 2,400 shots:

| Decoder | Failures | Failure rate (95% interval) | Relative time |
| --- | ---: | --- | ---: |
| Relay-BP, fast (`relay_nconv1`) | 101 | 4.2% (3.5% to 5.1%) | 0.25 |
| Relay-BP, faster (`relay_n1_g035_sf`) | 161 | 6.7% (5.8% to 7.8%) | 0.16 |
| BP+LSD-0 | 242 | 10.1% (8.9% to 11.4%) | 1 |

Every pair is clearly separated on the same shots, so `relay_nconv1` is a natural first record at 1x. With the laptop's
times scaled to a GitHub runner, an improvement of about 6% should be detectable there. That is an estimate.

Fast Relay-BP failed on 35 of the first 1,200 shots and 66 of the last 1,200. I found no repeated shots and
no change of setup between them, so I take it for chance. The order of the decoders is the same in both halves.

For the 10x category I tried two slower settings on 1,050 of those shots:

| Decoder | Failures | Failure rate (95% interval) | Relative time |
| --- | ---: | --- | ---: |
| Relay-BP, 30 solutions (`relay_n30_g010_bb`) | 14 | 1.3% (0.8% to 2.2%) | 4.2 |
| Relay-BP, 10 solutions (`relay_n10_g065_sf`) | 31 | 3.0% (2.1% to 4.2%) | 1.6 |
| Relay-BP, fast (`relay_nconv1`) | 32 | 3.0% (2.2% to 4.3%) | 0.20 |
| Relay-BP, faster (`relay_n1_g035_sf`) | 56 | 5.3% (4.1% to 6.9%) | 0.12 |
| BP+LSD-0 | 91 | 8.7% (7.1% to 10.5%) | 1 |

`relay_n30_g010_bb` clearly leads, against `relay_n10_g065_sf` (p = 0.006) and `relay_nconv1` (p = 0.0009). It is the
natural first record at 10x. The 10-solution setting gains nothing over the fast one, which takes an eighth of its time.
But 10x looks too weak to rank: timed on GitHub's runners, an official run would see about 130 failures, enough to detect
only an improvement of 19% to 35% ([timing note](2026-12-30-timing-v03-candidates.md)). An earlier version of this note
said 14% to 26%, from the laptop's times.

## Biased noise on the XZZX surface code

This version of the surface code is built for biased noise. At p = 0.003 no decoder failed in 400 shots, so
I ran it at higher rates: distance 7, 20,000 shots in each column. "Bias 10" means that phase errors are ten times
as likely as the others.

| Decoder | Bias 10, p = 0.005 | Bias 10, p = 0.007 | Bias 100, p = 0.005 | Bias 100, p = 0.007 | Relative time |
| --- | ---: | ---: | ---: | ---: | ---: |
| EBP+PyMatching | 0.62% (124) | 2.13% (426) | 0.34% (68) | 1.27% (254) | 0.15 |
| PyMatching, correlated | 0.72% (144) | 2.31% (462) | 0.33% (66) | 1.37% (274) | 0.001 |
| BeliefMatching | 0.75% (150) | 2.37% (473) | 0.39% (78) | 1.45% (290) | 0.3 to 0.4 |
| PyMatching | 0.94% (187) | 2.59% (518) | 0.38% (75) | 1.49% (297) | below 0.001 |
| BP+LSD-0 | 0.95% (189) | 3.03% (606) | 0.50% (99) | 1.91% (381) | 1 |
| Relay-BP, fast (`relay_surface_nconv1`) | 1.18% (235) | 3.49% (697) | 0.58% (115) | 2.31% (461) | 0.14 to 0.34 |

- **EBP+PyMatching leads at bias 10**, at both rates (p = 0.005 or less against each other decoder). At bias 100 its lead over
  correlated PyMatching is weaker at p = 0.007 (p = 0.03) and absent at 0.005.
- **Every decoder in the table fits the 1x category.**
- **A slower Relay-BP does not help at 10x.** `relay_surface_nconv5` ran on the first 10,000 shots at p = 0.007 and took 1.3 to 1.5 times as
  long as BP+LSD-0. It failed 290 times at bias 10, against 214 for EBP+PyMatching, and 181 times against 133 at bias 100
  (p below 0.0001 for both). So EBP+PyMatching would hold the first record in both categories.
- **Bias 10 at p = 0.007 is the best candidate.** The decoders are furthest apart there in numbers of failures. An
  official 1x run should be able to detect an improvement of 5% to 6%, an estimate that scales the laptop's times
  to a GitHub runner.
- **The leader is an old one.** EBP+PyMatching also holds this place on the ordinary surface code, so the task
  would mainly test whether a decoder made for biased noise can do better.

The p-values here are not corrected for the number of comparisons.

## Longer searches at 1x

`relay_nconv1` stops at the first solution it finds, and uses about a quarter or less of the time allowed at 1x on three of these tasks. So I
tried the same search with three solutions (`relay_n3_g035_bb`) and with five (`relay_nconv5`). Each cell gives the failure
rate, the number of failures, and the time relative to BP+LSD-0:

| Decoder | Biased `[[48,4,7]]`, 6,000 shots | SI1000 `[[30,4,6]]`, 1,200 shots | Erasure `[[30,4,6]]`, 1,200 shots |
| --- | ---: | ---: | ---: |
| Five solutions (`relay_nconv5`) | 5.6% (333), 1.01 | 5.6% (67), 1.11 | 2.1% (25), 1.04 |
| Three solutions (`relay_n3_g035_bb`) | 5.9% (352), 0.61 | 6.1% (73), 0.75 | 2.3% (28), 0.67 |
| One solution (`relay_nconv1`) | 8.4% (501), 0.16 | 7.8% (93), 0.29 | 2.9% (35), 0.20 |
| BP+LSD-0 | 10.9% (651), 1 | 13.7% (164), 1 | 9.1% (109), 1 |

- **Both longer searches beat `relay_nconv1`** on the biased task (p below 1e-19) and on SI1000 (p = 0.003 for three solutions, 0.0002 for five).
  On erasure the difference can be chance (p = 0.19 and 0.08).
- **Three solutions is the safer choice.** Five fail slightly less often on the biased task (p = 0.025), but on
  the laptop they take about as long as the limit of 1.05 allows.
- **The laptop does not settle the time.** `relay_nconv1` was timed at 0.14 to 0.22 on GitHub's runners for these tasks, close to the laptop's
  figures. On `[[72,12,6]]`, `relay_nconv5` took 0.57 on the laptop and 0.26 there. The longer searches need the same timing before one is chosen.

## The slowest searches at 10x

The v0.3 draft names `relaybp` as the first 10x record on SI1000 and biased noise, but the runs above only compare it with much
shorter searches. In the review of [#429](https://github.com/unitaryfoundation/decoder-challenge/pull/429), @vprusso asked for
`relay_n30_g010_sf` too. Both look for 30 solutions. I ran the two on the same new shots, at the rates of the draft tasks. Each
cell gives the failure rate with its 95% interval, the number of failures, and the time relative to BP+LSD-0:

| Decoder | SI1000 `[[30,4,6]]`, 2,400 shots | Biased `[[48,4,7]]`, 4,000 shots in X |
| --- | ---: | ---: |
| Relay-BP, pinned baseline (`relaybp`) | 4.2% (3.5% to 5.1%), 101, 3.7 | 5.6% (4.9% to 6.3%), 223, 3.8 |
| Relay-BP, 30 solutions (`relay_n30_g010_sf`) | 4.4% (3.6% to 5.3%), 105, 2.2 | 5.8% (5.1% to 6.5%), 230, 2.1 |
| BP+LSD-0 | 12.2% (10.9% to 13.5%), 292, 1 | 11.6% (10.7% to 12.7%), 465, 1 |

- **The two cannot be told apart.** On SI1000, `relaybp` alone failed on 29 shots and `relay_n30_g010_sf` alone on 33 (p = 0.70).
  On biased noise it was 42 and 49 (p = 0.53). A small difference could still be hidden.
- **`relaybp` can stay the first 10x record on both tasks.** Nothing here favours the other one.
- **`relay_n30_g010_sf` is faster**, by about 40% on a busy laptop. Both are well within the 10x limit, and time is not ranked.

## What I would do next

`relay_n3_g035_bb` and `relay_nconv5` have since been [timed on GitHub's runners](2026-12-30-timing-v03-candidates.md#longer-searches-at-1x) on the
biased, SI1000 and qLDPC erasure tasks. The second is suggested as the 1x record on all three.

The tasks have since been [timed on GitHub's runners](2026-12-30-timing-v03-candidates.md). All fit their time limits.
