---
title: What the v0.3 record rule can and cannot detect
author: "@MathysRennela"
date: 2027-01-01
kind: note
---

# What the v0.3 record rule can and cannot detect

From suite version 0.3, a significant record needs a 3% lower failure rate on seeds A and B pooled, instead of 5% on
both that and seed A alone. The test on seed A runs at family-wise α = 0.05 instead of 0.01
([#393](https://github.com/unitaryfoundation/decoder-challenge/issues/393),
[#290](https://github.com/unitaryfoundation/decoder-challenge/issues/290)). This note gives the simulations behind that
choice, and what each task's shot budget can detect.

- **A true 5% improvement can now win reliably where there are enough failures.** With 3,000 failures per seed and decoders
  that mostly fail on the same shots, its chance goes from 37.5% to 98.5%. No budget could do that under the old rule.
- **Small improvements are still not reliably detectable on most tasks.** Of the 31 ranked names planned for v0.3, 19 can
  detect a true 5% at best, and 9 if the two decoders fail on different shots. None can detect a true 3%.
- **False records become more likely, and stay rare.** An equal decoder that claims one task wins at most about 0.02% of the time.
- **The early stop still costs little**, at most about 1 percentage point of the chance of a record in most cases.

## Method

The shots of one seed on which only the record fails, only the entry fails, or both do are drawn as Poisson counts, split evenly
over the two memory bases. F is the number of failures expected of the record on one seed, 16 shards pooled. The discordance
ratio r is the number of shots on which exactly one of the two fails, divided by F: 0.3 for decoders that fail much alike, 1 for quite
different ones. Each simulated claim goes through every condition of `RULES.md`, the per-basis one included. One task
is claimed, in a category of 12 tasks (10x, as planned for v0.3) or 19 (1x).

`freeze/record_rule_sim.py` prints every figure of the next three sections, and
`freeze/early_stop_sim.py --suite-version 0.3.0` the two after them. Both have a fixed seed.

## The chance of a record

In a category of 19 tasks, from the v0.2 rule to the v0.3 rule, with 200,000 simulated claims per figure:

| F per seed | r | true 3% cut | true 5% cut | true 10% cut | true 15% cut |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 400 | 0.3 | 0.3% to 0.9% | 3.2% to 7.8% | 61.0% to 77.2% | 98.9% to 99.7% |
| 400 | 1 | 0.0% to 0.2% | 0.2% to 0.8% | 5.7% to 12.4% | 33.9% to 51.2% |
| 1,000 | 0.3 | 2.0% to 6.8% | 26.8% to 45.7% | 99.4% to 99.9% | 100.0% to 100.0% |
| 1,000 | 1 | 0.2% to 0.7% | 1.9% to 5.1% | 41.3% to 59.1% | 92.5% to 97.3% |
| 3,000 | 0.3 | 0.1% to 40.2% | 37.5% to 98.5% | 100.0% to 100.0% | 100.0% to 100.0% |
| 3,000 | 1 | 1.9% to 6.0% | 23.8% to 40.6% | 98.5% to 99.6% | 100.0% to 100.0% |

The old bar on seed A is what held a true 5% back. Half of such decoders show less than 5% on seed A, however many
shots they get, so their chance never passed 38%. Under the new rule the same limit sits at 3%: a decoder exactly at the bar wins at most half the time.

## Failures needed

For 80% power under the new rule, the record must be expected to fail this many times per seed, times r:

| True cut | 12 tasks | 19 tasks |
| ---: | ---: | ---: |
| 4% | 8,300 | 8,900 |
| 5% | 5,100 | 5,500 |
| 7% | 2,600 | 2,800 |
| 10% | 1,300 | 1,400 |

## What each task can detect

The smallest true cut that becomes a record with 80% probability, from `mde` in `site/site_limits.py`. Both rules are
computed at v0.3's family sizes, so the v0.2 columns are slightly above what the board shows today.

### Within 10x time

| Task | F per seed | v0.2, r = 0.3 | v0.2, r = 1 | v0.3, r = 0.3 | v0.3, r = 1 |
| --- | ---: | ---: | ---: | ---: | ---: |
| `qldpc-memory.72-12-6` | 401 | 11.0% | 20.0% | 9.7% | 17.8% |
| `qldpc-memory.56-6-7` | 167 | 17.0% | 31.0% | 15.1% | 27.6% |
| `qldpc-memory.48-4-7` | 329 | 12.1% | 22.1% | 10.8% | 19.6% |
| `surface-memory.49-1-7` | 1,043 | 6.9% | 12.4% | 6.0% | 11.0% |
| `qldpc-memory.102-8-6` | 290 | 12.9% | 23.6% | 11.5% | 20.9% |
| `qldpc-memory.130-14-6` | 389 | 11.1% | 20.3% | 9.9% | 18.1% |
| `color-memory.37-1-7` | 887 | 7.4% | 13.5% | 6.6% | 12.0% |
| `surface-memory.49-1-7-erasure` | 2,678 | 6.0% | 7.8% | 3.9% | 6.9% |
| `surface-memory.49-1-7-xzzx` | 5,282 | 5.7% | 6.3% | 3.5% | 4.9% |
| `logical-gates.50-2-5` | 24,073 | 5.3% | 5.6% | 3.2% | 3.4% |
| `qldpc-memory.30-4-6-si1000` | 1,697 | 6.3% | 9.7% | 4.7% | 8.7% |
| `qldpc-memory.48-4-7-biased` | 2,221 | 6.1% | 8.5% | 4.2% | 7.6% |

### Within 1x time

| Task | F per seed | v0.2, r = 0.3 | v0.2, r = 1 | v0.3, r = 0.3 | v0.3, r = 1 |
| --- | ---: | ---: | ---: | ---: | ---: |
| `qldpc-memory.72-12-6.1x` | 4,205 | 5.8% | 6.5% | 3.6% | 5.7% |
| `qldpc-memory.56-6-7.1x` | 1,569 | 6.3% | 10.4% | 5.1% | 9.3% |
| `qldpc-memory.48-4-7.1x` | 2,348 | 6.1% | 8.5% | 4.2% | 7.6% |
| `surface-memory.49-1-7.1x` | 6,828 | 5.6% | 6.2% | 3.4% | 4.5% |
| `qldpc-memory.102-8-6.1x` | 3,664 | 5.9% | 6.9% | 3.6% | 6.1% |
| `qldpc-memory.130-14-6.1x` | 3,430 | 5.9% | 7.1% | 3.7% | 6.3% |
| `qldpc-memory.90-4-9.1x` | 1,595 | 6.3% | 10.4% | 5.1% | 9.2% |
| `qldpc-memory.104-30-8.1x` | 1,199 | 6.6% | 11.9% | 5.8% | 10.7% |
| `color-memory.37-1-7.1x` | 7,166 | 5.6% | 6.1% | 3.4% | 4.4% |
| `surface-memory.49-1-7-erasure.1x` | 17,906 | 5.4% | 5.7% | 3.2% | 3.5% |
| `surface-memory.49-1-7-xzzx.1x` | 35,239 | 5.3% | 5.5% | 3.2% | 3.3% |
| `logical-gates.50-2-5.1x` | 177,707 | 5.1% | 5.2% | 3.1% | 3.1% |
| `qldpc-memory.30-4-6-si1000.1x` | 15,097 | 5.4% | 5.8% | 3.3% | 3.5% |
| `qldpc-memory.108-12-6.1x` | 3,024 | 5.9% | 7.5% | 3.8% | 6.7% |
| `qldpc-memory.48-4-7-biased.1x` | 14,794 | 5.4% | 5.8% | 3.3% | 3.5% |
| `qldpc-memory.30-4-6-erasure.1x` | 1,400 | 6.4% | 11.1% | 5.4% | 9.9% |
| `qldpc-memory.150-30-8.1x` | 1,643 | 6.3% | 10.2% | 5.0% | 9.1% |
| `qldpc-memory.72-12-6-low-rate.1x` | 1,358 | 6.4% | 11.2% | 5.5% | 10.0% |
| `surface-memory.49-1-7-low-rate.1x` | 1,971 | 6.2% | 9.3% | 4.6% | 8.3% |

- For the tasks v0.2 already ranks, F comes from the record's official result on 1 January 2027.
- **For the other tasks, F is rough.** It multiplies the draft budget in `suite/next.json` by the failure rate of a small local run, sometimes
  with fewer than 30 failures.
- I checked each v0.3 figure against the simulation: the simulated chance of a record there was 78.2% to 80.5%, where it should be 80%.

No shot budget changes with this rule ([#334](https://github.com/unitaryfoundation/decoder-challenge/issues/334)): the time limits set them.

## False records

For a decoder exactly as good as the record:

| | v0.2 | v0.3 |
| --- | ---: | ---: |
| One claim on one task, simulated at F from 150 to 10,000 | at most 0.004% | at most 0.02% |
| One claim, guaranteed, at the loosest level Holm allows | 0.05% | 0.25% |
| Per author over six claims on a task, guaranteed | 0.3% | 1.5% |
| Per author until no attempt is left, simulated at the loosest level | 0.14% | 0.72% |

An author gets six claims at most: three attempts, and three more that stop early. The loosest level applies only if the
entry already won every other task of the category. An author who claims one task alone has a guarantee of 0.13% in v0.3 (six claims at 0.05 / 12).

## The early stop

A claim ends early if the entry fails over 10% more often than the record is known to. Under the new rule, this loses at most
1.0 percentage points of the chance of a record at 146 failures, 0.4 at 305 and 0.01 at 1,053 (0.7, 0.3 and 0.01 under the old one).
Against a record that itself won narrowly, and so by some luck, the loss at 146 failures is up to 2.0 points if that record was truly 10% better
than the one before, and up to 3.0 if it was 5% better. So the 10% threshold stays.

## Decided against

- **A looser per-basis condition** ([#291](https://github.com/unitaryfoundation/decoder-challenge/issues/291)). In simulation it makes almost
  no difference to a decoder that improves both bases, because one good enough to win rarely looks 5% worse in a basis.
- **Separate attempts per training regime** ([#294](https://github.com/unitaryfoundation/decoder-challenge/issues/294)). Official runs
  are costly, and nobody has hit the limit yet.

## Limits of the model

- It assumes the same r and the same improvement in both bases. A decoder that gains in one basis only can still fail the per-basis condition.
- Poisson counts fit rare failures. On the transversal CNOT about one shot in eight fails, so its figures are approximate, but
  that task has far more failures than it needs.
- The record's true rate is taken as known in the table above. It is an estimate from one official run or a small local one.
- A new decoder's r is not known in advance. Two decoders that never fail on the same shot come close to r = 2, and need a larger cut still.
- It leaves out time limits, runs that do not finish and validity checks.
