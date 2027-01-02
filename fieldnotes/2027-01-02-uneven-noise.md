---
title: Knowing which qubits are worse cuts a qLDPC decoder's failures by 25 to 60%
author: "@MathysRennela"
date: 2027-01-02
kind: note
related_tasks:
  - qldpc-memory.48-4-7
  - qldpc-memory.72-12-6
---

# Knowing which qubits are worse cuts a qLDPC decoder's failures by 25 to 60%

On real hardware some qubits are worse than others. A decoder can be told the rate of every qubit, or only the average.
[Issue #404](https://github.com/unitaryfoundation/decoder-challenge/issues/404) asks for reported-only tasks that measure the
difference. I tested whether two decoders show it clearly enough on qLDPC codes.

- **They do on `[[30,4,6]]`, where the title's figures come from.** With moderate unevenness, `bplsd` failed 1.3 times and `relay_nconv5` 1.5 times as often when it knew only the
  average. With strong unevenness it was 1.7 and 2.5 times.
- **The better decoder stays better.** `relay_nconv5` failed less often than `bplsd` on `[[30,4,6]]` and `[[48,4,7]]`, in both bases and with
  either model.
- **`[[48,4,7]]` points the same way**, but it fails too rarely here for exact figures, and it is slower.

These are local measurements, not an official result.

## Setup

The noise is the challenge's own uneven model: every channel's rate is the mean rate times a fixed log-normal factor of its qubit or pair of
qubits. The mean factor is 1. Sigma says how uneven it is: 1.0 is what `uneven-rates.49-1-7` uses, and 1.5 is stronger. The mean rate is p = 0.0035.

Both decoders got the same shots twice: once with the true model, and once with the model of even noise at the same mean rate. The table pools
the X and Z basis, and counts only the shots that were decoded with both models.

| Code | Sigma | Decoder | Shots | Failures, true model | Failures, average only | Ratio | p-value |
| --- | ---: | --- | ---: | ---: | ---: | ---: | ---: |
| `[[30,4,6]]` | 1.0 | `bplsd` | 2,000 | 157 | 210 | 1.34 | 6e-5 |
| | 1.0 | `relay_nconv5` | 1,972 | 54 | 80 | 1.48 | 2e-4 |
| | 1.5 | `bplsd` | 2,000 | 118 | 203 | 1.72 | 4e-11 |
| | 1.5 | `relay_nconv5` | 1,867 | 28 | 70 | 2.50 | 3e-9 |
| `[[48,4,7]]` | 1.0 | `bplsd` | 1,697 | 45 | 65 | 1.44 | 0.007 |
| | 1.0 | `relay_nconv5` | 947 | 8 | 16 | 2.00 | 0.04 |
| | 1.5 | `bplsd` | 1,637 | 23 | 54 | 2.35 | 2e-5 |
| | 1.5 | `relay_nconv5` | 613 | 4 | 13 | 3.25 | 0.02 |
| `[[72,12,6]]`, X only | 1.0 | `bplsd` | 535 | 5 | 15 | 3.00 | 0.02 |
| | 1.0 | `relay_nconv5` | 718 | 8 | 12 | 1.50 | 0.34 |

The p-value is that of the paired two-sided sign test on the shots where only one of the two runs failed. It is not corrected for the ten rows.

Relay-BP is also slower with the wrong model. On `[[30,4,6]]` it took 0.54 to 0.80 s a shot with the true model, and 0.84 to 0.98 s without it.
On `[[48,4,7]]` at sigma 1.5 it took about 1.2 s with the true model and 2.9 to 3.0 s without. Those are CPU times on a busy machine.

## What this says for the issue

`[[30,4,6]]` is the better code for a pair of reported-only tasks, one with the true model and one with the average. About 1,000 shots per basis
show the effect.

## Added later: a few far worse places

The issue quotes figures that [@dvgyl](https://github.com/dvgyl) published from the calibrations of 17 IBM devices. Most two-qubit error rates lie closer together than
at sigma 1, but 2.4% of pairs are over 10 times worse than their device's typical pair. I copied that shape: sigma 0.55, and a 3% chance for each factor to be
multiplied by a further 5 to 50. In simulation this gives 2.0% over 10 times the typical rate, against 1.1% for sigma 1.

The result depends on the draw. These are 1,000 shots of `bplsd` on `[[30,4,6]]` for each of three draws, half in each basis, at a mean rate of 0.0035:

| Seed | Worst pair, times the mean rate | Failures, true model | Failures, average only |
| ---: | ---: | ---: | ---: |
| 404 | 79 | 77 | 128 |
| 405 | 14 | 41 | 50 |
| 406 | 8 | 49 | 57 |

With seed 404, `relay_nconv5` failed on 12 of 600 shots with the true model and on 26 with the average. The task `outliers-average.30-4-6` uses that seed, which I had
fixed for the first tests, before this shape existed.

**The worst pair is not the main cause of the gap.** The draw of seed 404 also has an idle qubit at 17 times the mean rate, and X readouts at 28 and 12 times. We set some
of the bad places back to their channel's typical rate and decoded fresh shots with `bplsd`. [@vprusso](https://github.com/vprusso) did this first, in the review of
[#468](https://github.com/unitaryfoundation/decoder-challenge/pull/468), and I repeated it:

| Set to a typical rate | Who ran it | Shots | Failures, true model | Failures, average only |
| --- | --- | ---: | ---: | ---: |
| nothing | me | 1,000 | 7.7% | 12.8% |
| the worst pair | @vprusso | 1,500 | 4.9% | 9.3% |
| | me | 1,000 | 5.7% | 8.8% |
| single-qubit places above 6 times the mean | @vprusso | 1,000 | 4.1% | 5.9% |
| | me | 1,000 | 4.5% | 6.9% |

Most of the gap stays without the worst pair. Without the bad single-qubit places less than half of it does.

## Limits

- **One draw of the factors for each code and sigma.** Another draw puts the bad qubits elsewhere, and the ratios will change.
- **Log-normal factors only in the first table.** The section above tests a narrower middle with a few far worse places.
- **The worst pair of seed 404 is an extreme one.** It is 147 times worse than the typical pair. The worst on the 17 devices was 130 times.
- **No uneven readout.** A measurement that errs more often on 1 than on 0 is not in this model.
- **Incomplete runs.** Each decoder had 900 CPU seconds per model and basis, so the slow runs have under 1,000 shots. A decoder's rates with the two models are
  compared on the same shots, but two decoders in one group can have different numbers of shots.
- **`[[72,12,6]]` was cut short.** It is not one of the codes the issue proposes, so I stopped after one basis at sigma 1.0.

## How it was run

At commit [c5f3775](https://github.com/unitaryfoundation/decoder-challenge/commit/c5f3775), with the `uneven` noise of
[`suite/build.py`](../suite/build.py), seed 404. The decoders are in [`baselines/baselines.py`](../baselines/baselines.py). The script is not in the repository.
