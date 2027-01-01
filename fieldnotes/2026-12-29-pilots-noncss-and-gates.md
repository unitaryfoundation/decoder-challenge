---
title: Small test runs on a non-CSS code and a transversal CNOT
author: "@MathysRennela"
---

# Small test runs on a non-CSS code and a transversal CNOT

Every ranked task stores a CSS code, whose checks are purely X-type or purely Z-type. Two tasks that
are only reported today go beyond that: a non-CSS code
([#280](https://github.com/unitaryfoundation/decoder-challenge/issues/280)) and a logical gate between
two surface codes ([#281](https://github.com/unitaryfoundation/decoder-challenge/issues/281)). Both are
proposed as ranked tasks, so I checked how well they separate the baselines.

- **The non-CSS code looks ready for the 1x time category, and at p = 0.0035 for 10x too.** The second rate was tested
  after the first version of this note.
- **The transversal CNOT is not ready.** Nothing I tried both beats the reference decoder and is
  fast enough.

These are small local runs, not official results. Times are relative to serial BP+LSD-0, measured on
a shared laptop, so they are only a guide. In v0.2 a decoder must stay within 1.05 at 1x and within 10 at 10x.

## Chamon's `[[108,12,6]]` code

Memory experiment at p = 0.003, 400 shots. The three Relay-BP rows are the same method, from the longest search
to the shortest:

| Decoder | Failures | Failure rate (95% interval) | Relative time |
| --- | ---: | --- | ---: |
| Relay-BP, pinned baseline (`relaybp`) | 4 | 1.0% (0.4% to 2.5%) | 4.8 |
| Relay-BP, fast (`relay_nconv1`) | 11 | 2.8% (1.5% to 4.9%) | 0.25 |
| Relay-BP, faster (`relay_n1_g035_sf`) | 14 | 3.5% (2.1% to 5.8%) | 0.12 |
| BP+LSD-0 | 25 | 6.3% (4.3% to 9.1%) | 1 |

All three Relay-BP settings beat BP+LSD-0 on the same shots.

- **At 1x**, `relay_nconv1` is a natural first record. It is fast, and it fails often enough that
  an improvement of about 7% should be detectable.
- **At 10x**, the pinned baseline fails so rarely that only an improvement of about 30% would be.

Both percentages rest on the shot budgets estimated in the issue, which have not been measured.
One shot took 56 seconds, so the slowest shots also need a look in the worker container.

### The same code at p = 0.0035

A little more noise helps the 10x category. 2,400 shots:

| Decoder | Failures | Failure rate (95% interval) | Relative time |
| --- | ---: | --- | ---: |
| Relay-BP, slowest (`relay_n30_g010_sf`) | 54 | 2.3% (1.7% to 2.9%) | 3.5 |
| Relay-BP, slower (`relay_n10_g065_sf`) | 73 | 3.0% (2.4% to 3.8%) | 1.5 |
| Relay-BP, fast (`relay_nconv1`) | 94 | 3.9% (3.2% to 4.8%) | 0.62 |
| Relay-BP, faster (`relay_n1_g035_sf`) | 132 | 5.5% (4.7% to 6.5%) | 0.20 |
| BP+LSD-0 | 192 | 8.0% (7.0% to 9.2%) | 1 |

- **There is a clear first record in each category:** `relay_nconv1` at 1x and `relay_n30_g010_sf` at 10x. Every gap
  in the table is larger than chance would easily explain (p = 0.02 or less, not corrected for the number of comparisons).
- **An official run should detect an improvement of about 6% at 1x, and 10% to 19% at 10x.** Both are estimates
  from the laptop's times.
- **The time of `relay_nconv1` is fine on a GitHub runner:** 0.33 to 0.46 in five jobs, against a limit of 1.05
  ([timing note](2026-12-30-timing-v03-candidates.md)). On the laptop it had ranged from 0.13 to 1.40 between batches of 100 shots.
- **The pinned baseline is no better at 10x.** `relaybp` ran on the first 800 of these shots. It failed on 22, against 19 for
  `relay_n30_g010_sf` (p = 0.61), and took almost twice as long.

**Longer searches at 1x.** `relay_nconv1` stops at the first solution. On the first 800 of these shots I also tried three solutions
(`relay_n3_g035_bb`) and five (`relay_nconv5`):

| Decoder | Failures | Failure rate (95% interval) | Relative time |
| --- | ---: | --- | ---: |
| Five solutions (`relay_nconv5`) | 25 | 3.1% (2.1% to 4.6%) | 1.6 |
| Three solutions (`relay_n3_g035_bb`) | 28 | 3.5% (2.4% to 5.0%) | 1.3 |
| One solution (`relay_nconv1`) | 38 | 4.8% (3.5% to 6.5%) | 0.62 |
| BP+LSD-0 | 67 | 8.4% (6.7% to 10.5%) | 1 |

Both seem to fail less often than `relay_nconv1` (p = 0.02 for three, 0.002 for five), but both are over the 1x limit of 1.05 on the laptop.
`relay_nconv1` ran at 0.39 on GitHub's runners, faster than here. If the others gain as much, they land just below the limit, so only
a timing there can tell.

## Transversal CNOT between two surface codes

A CNOT applied qubit by qubit between two distance-5 surface codes (`transversal-cnot.50-2-5`), p = 0.003,
800 shots:

| Decoder | Failures | Failure rate (95% interval) | Relative time |
| --- | ---: | --- | ---: |
| Relay-BP, pinned baseline (`relaybp`) | 84 | 10.5% (8.6% to 12.8%) | 19 |
| BP+LSD-0 | 102 | 12.8% (10.6% to 15.2%) | 1 |
| Relay-BP, fast (`relay_nconv1`) | 110 | 13.8% (11.5% to 16.3%) | 1.6 |
| PyMatching | 174 | 21.8% (19.0% to 24.7%) | 0.0005 |

- The most accurate decoder is far over the 10x limit, so it would not finish an official run.
- Fast Relay-BP finishes, but it is no better than BP+LSD-0 (p = 0.40).
- PyMatching is fast and much less accurate. The gate creates errors that trigger more than two
  detectors, and PyMatching ignores those.

A second run, on 30 December, tried eleven Relay-BP settings and BP+LSD-0 on 3,000 new shots. Five of the twelve decoders:

| Decoder | Failures | Failure rate (95% interval) | Relative time |
| --- | ---: | --- | ---: |
| Relay-BP, 20 solutions (`relay_n20_g010_sf`) | 364 | 12.1% (11.0% to 13.4%) | 6.5 |
| Relay-BP, 10 solutions (`relay_n10_g035_sf`) | 380 | 12.7% (11.5% to 13.9%) | 3.3 |
| BP+LSD-0 | 403 | 13.4% (12.3% to 14.7%) | 1 |
| Relay-BP, fast (`relay_nconv1`) | 411 | 13.7% (12.5% to 15.0%) | 1.8 |
| Relay-BP, faster (`relay_n1_g035_sf`) | 450 | 15.0% (13.8% to 16.3%) | 0.34 |

- **Within 10x, `relay_n20_g010_sf` is the best choice, by a small margin.** Compared with BP+LSD-0 on the same shots, p = 0.024.
  That does not allow for having tried eleven settings, so the lead could still be chance. I chose it on the
  first half of the shots. On the second half it failed 181 times, against 192 for BP+LSD-0.
- **Within 1x, nothing beat BP+LSD-0.** The one setting fast enough failed more often (p = 0.011).

The first 1x record would therefore be the reference decoder itself. The task is still promising: it is
quick to run and fails often, so small improvements would show.

Matching decoders made for transversal gates were not tested. The repository has none, and PyMatching's
correlated mode cannot read this task's error model.

## What I would do next

`relay_n3_g035_bb` and `relay_nconv5` have since been [timed on GitHub's runners](2026-12-30-timing-v03-candidates.md#longer-searches-at-1x).
The first is suggested as the 1x record: the second takes 1.02 times as long as BP+LSD-0, too close to the limit of 1.05.

Decide which track each task belongs to. These runs do not settle that. Both tasks have since been
[timed on GitHub's runners](2026-12-30-timing-v03-candidates.md), and both fit their time limits.
