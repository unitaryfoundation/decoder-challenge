---
title: Small test runs at lower noise rates, and the new rate of [[90,4,9]]
author: "@MathysRennela"
---

# Small test runs at lower noise rates, and the new rate of `[[90,4,9]]`

At a lower noise rate decoders fail less often, so more shots are needed to tell them apart. The 1x time
category has many more shots than v0.1 had, and
[#283](https://github.com/unitaryfoundation/decoder-challenge/issues/283) asks whether that is now enough.
[#285](https://github.com/unitaryfoundation/decoder-challenge/issues/285) asks the opposite for one code,
`[[90,4,9]]`: whether v0.2 should rank it at a higher rate.

- **Low rates can work at 1x.** The best candidates are `[[72,12,6]]` at p = 0.003 and the `[[49,1,7]]`
  surface code at p = 0.0015.
- **`[[49,1,7]]` at p = 0.0012 is weaker.** Too few shots failed to tell its two decoders apart.
- **`[[90,4,9]]` is ranked at p = 0.0045 in v0.2**, at 1x only.

These are small local runs, not official results. Within a code and rate, every decoder saw the same shots.
Times are relative to serial BP+LSD-0 on a shared laptop, so they only suggest which time category a decoder
fits. The 1x limit is 1.05. The p-values below are not corrected for the number of comparisons.

## Lower rates on qLDPC codes

2,000 shots per code at p = 0.003:

| Code | Decoder | Failures | Failure rate (95% interval) | Relative time |
| --- | --- | ---: | --- | ---: |
| `[[72,12,6]]` | Relay-BP, slower (`relay_nconv5`) | 15 | 0.75% (0.46% to 1.23%) | 0.57 |
| `[[72,12,6]]` | BP+LSD-0 | 20 | 1.00% (0.65% to 1.54%) | 1 |
| `[[72,12,6]]` | Relay-BP, fast (`relay_nconv1`) | 37 | 1.85% (1.35% to 2.54%) | 0.08 |
| `[[72,12,6]]` | Relay-BP, faster (`relay_n1_g035_sf`) | 42 | 2.10% (1.56% to 2.83%) | 0.05 |
| `[[102,8,6]]` | Relay-BP, fast (`relay_nconv1`) | 25 | 1.25% (0.85% to 1.84%) | 0.37 |
| `[[102,8,6]]` | Relay-BP, faster (`relay_n1_g035_sf`) | 32 | 1.60% (1.14% to 2.25%) | 0.11 |
| `[[102,8,6]]` | BP+LSD-0 | 52 | 2.60% (1.99% to 3.39%) | 1 |

- **On `[[72,12,6]]` the two fast settings lose to BP+LSD-0** (p = 0.006 and 0.0003). On `[[102,8,6]]` they
  beat it (p = 0.0005 and 0.008).
- **`relay_nconv5` closes that gap.** It keeps going until it has found five solutions, where the fast settings stop
  at the first. It clearly beats both fast settings (p below 0.0001) and still looks
  fast enough for 1x. Its lead over BP+LSD-0, 15 failures against 20, can be chance (p = 0.3).
- `relay_nconv5` ran two days later than the others, on the same shots. Its time is relative to BP+LSD-0 in
  its own run, where BP+LSD-0 failed on exactly the same shots as before. It was not run on `[[102,8,6]]`.

A longer run on `[[102,8,6]]`, 12,000 new shots at p = 0.003, separates the two fast settings:

| Decoder | Failures | Failure rate (95% interval) | Relative time |
| --- | ---: | --- | ---: |
| Relay-BP, fast (`relay_nconv1`) | 169 | 1.4% (1.2% to 1.6%) | 0.29 |
| Relay-BP, faster (`relay_n1_g035_sf`) | 206 | 1.7% (1.5% to 2.0%) | 0.09 |
| BP+LSD-0 | 321 | 2.7% (2.4% to 3.0%) | 1 |

`relay_nconv1` is the best of the three (p = 0.004 against the faster setting). At p = 0.0035, v0.2's first 1x record is the faster setting.
The two were tied there on far fewer shots (`scouting/v02/RANKED.md`), so this does not show that their order depends on the rate.

## Lower rates on the surface code

20,000 shots of `[[49,1,7]]` at each rate:

| p | Decoder | Failures | Failure rate (95% interval) | Relative time |
| ---: | --- | ---: | --- | ---: |
| 0.0015 | EBP + PyMatching | 19 | 0.095% (0.06% to 0.15%) | 0.24 |
| 0.0015 | BP+LSD-0 | 36 | 0.18% (0.13% to 0.25%) | 1 |
| 0.0012 | EBP + PyMatching | 7 | 0.035% (0.02% to 0.07%) | 0.36 |
| 0.0012 | BP+LSD-0 | 10 | 0.05% (0.03% to 0.09%) | 1 |

EBP + PyMatching wins at 0.0015 (p = 0.0009). At 0.0012 the difference can be chance (p = 0.5).

## Would an official run see an improvement?

This is the smallest cut in failures that an official 1x run would reliably confirm, from `mde` in
`site/site_limits.py`. The range runs from decoders that mostly fail on the same shots (r = 0.3) to
decoders that often fail on different ones (r = 1).

| Candidate | Best failure rate here | Shots per basis, estimated | Smallest improvement |
| --- | ---: | ---: | --- |
| `[[49,1,7]]`, p = 0.0015 | 0.095% | 75,000 | 6% to 8% |
| `[[102,8,6]]`, p = 0.003 | 1.25% | 3,450 | 6% to 11% |
| `[[72,12,6]]`, p = 0.003 | 0.75% | 4,500 | 7% to 12% |
| `[[49,1,7]]`, p = 0.0012 | 0.035% | 94,000 | 7% to 12% |

These are estimates. The shot counts assume that a GitHub runner is about three times faster than the
laptop, and the failure rates come from few failures. If `relay_nconv5` really fails at the low end of its
interval, the figure for `[[72,12,6]]` rises to as much as 16%.

## `[[90,4,9]]` at p = 0.0045

1,000 shots:

| Decoder | Failures | Failure rate (95% interval) | Relative time, laptop | Relative time, GitHub runner |
| --- | ---: | --- | ---: | ---: |
| Relay-BP, faster (`relay_n1_g035_sf`) | 21 | 2.1% (1.4% to 3.2%) | 1.40 | 0.61 to 0.82 |
| Relay-BP, slowest (`relay_n30_g010_sf`) | 23 | 2.3% (1.5% to 3.4%) | 13.2 | 5.9 to 6.6 |
| BP+LSD-0 | 58 | 5.8% (4.5% to 7.4%) | 1 | 1 |

- **The laptop was misleading here.** It put the faster setting over the 1x limit. Five jobs in the worker
  container on GitHub ([run](https://github.com/unitaryfoundation/decoder-challenge/actions/runs/52479001147))
  put it well inside.
- **The slowest setting gains nothing**, so v0.2 ranks this code at 1x only. A real difference of up to about
  one percentage point could be hidden at 1,000 shots.

`scouting/v02/RANKED.md` has the timing and the shot budget.

## What I would do next

1. Time `[[72,12,6]]` at p = 0.003 and `[[49,1,7]]` at p = 0.0015 on a GitHub runner, for a later version.
   `relay_nconv5` should be among the decoders on the first.
2. Leave `[[102,8,6]]` at p = 0.003 for later: v0.2 already ranks that code at 0.0035.

I did not test the `[[25,1,5]]` surface code at p = 0.001, which #283 also proposes, or `[[90,4,9]]` at 0.0043.
