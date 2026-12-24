# v0.2 code shortlist and scouting results (issue #186)

**Status: wave 1 is measured, 24 December 2026.** Nothing here is official: every figure is a draft, and the choice of tasks is decided in #135.

Issues: #186 (this work), #135 (what v0.2 ranks), #159 (speed tiers), #27 item 3 (scouting), #180 (suite build support), #198 (the circuit a non-CSS task needs).

## Recommendation

| Code | p | For v0.2 | Why |
| --- | ---: | --- | --- |
| `[[102,8,6]]` | 0.0035 | rank at 1x and 10x | open boundary; separates all three decoders |
| `[[130,14,6]]` | 0.003 | rank at 1x and 10x | cheapest of the five; `relay_n30_g010_bb` clearly leads |
| `[[90,4,9]]` | 0.004 | rank at 1x and 10x | the only code where serial BP+LSD-0 beats `relay_n30_g010_bb` |
| `[[104,30,8]]` | 0.003 | rank at 1x only | k = 30 and weight-8 checks, but too few shots per shard at 10x |
| `[[128,8,6]]` | 0.003 | keep in reserve | same family as `[[102,8,6]]`, and does not separate the two Relay-BP settings |

**`[[104,30,8]]` was scouted at 0.0025, not at the 0.003 recommended here.** `relay_nconv1` fails on 1.3% of shots at 0.0025, below the 2% to 5% target. At 0.003 it failed on 5.7% of the pilot's 1,000 shots and took 0.59 times the reference's time, which improves the smallest detectable reduction at 1x from about 16% to 9%.

## Wave 1 results

Run on GitHub-hosted `ubuntu-24.04` runners by `freeze/scout.py`. Each decoder ran on the same 2,000 shots per basis for each code. Ranges are 95% intervals, both bases pooled. Time is relative to serial BP+LSD-0 on the same jobs.

| Code | p | Serial BP+LSD-0 | s per shot | `relay_nconv1` | Time | `relay_n30_g010_bb` | Time |
| --- | ---: | --- | ---: | --- | ---: | --- | ---: |
| `[[102,8,6]]` | 0.0035 | 4.95% (4.3 to 5.7) | 0.84 | 3.00% (2.5 to 3.6) | 0.48 | **2.20%** (1.8 to 2.7) | 6.4 |
| `[[128,8,6]]` | 0.003 | 4.72% (4.1 to 5.4) | 0.88 | 2.77% (2.3 to 3.3) | 0.59 | **2.55%** (2.1 to 3.1) | 6.5 |
| `[[130,14,6]]` | 0.003 | 3.08% (2.6 to 3.7) | 0.64 | 3.02% (2.5 to 3.6) | 0.20 | **1.90%** (1.5 to 2.4) | 3.9 |
| `[[104,30,8]]` | 0.0025 | 5.67% (5.0 to 6.4) | 3.77 | 1.30% (1.0 to 1.7) | 0.20 | **0.88%** (0.6 to 1.2) | 2.5 |
| `[[90,4,9]]` | 0.004 | **2.53%** (2.1 to 3.1) | 1.38 | 3.15% (2.7 to 3.7) | 1.03 | 4.80% (4.2 to 5.5) | 7.6 |

- **Seconds per shot** are the median over the 16 jobs of a code. An earlier version of this report gave the mean, 4.84 s on `[[104,30,8]]`. One of its jobs ran on a runner about seven times slower than others with the same CPU model (21.3 s per shot against 2.8), which also made the shots per shard look too few. Failures and time ratios are not affected: without that job the ratios are 0.19 and 2.55.
- **The codes do not all give the same order.** On `[[90,4,9]]` `relay_n30_g010_bb` is the worst of the three (p = 2e-9 against serial BP+LSD-0). Serial BP+LSD-0 and `relay_nconv1` are not clearly apart there (p = 0.07).
- **The two Relay-BP settings** differ clearly on `[[130,14,6]]` (p = 7e-6) and `[[102,8,6]]` (p = 0.002), weakly on `[[104,30,8]]` (p = 0.03), and not measurably on `[[128,8,6]]` (p = 0.45). These are exact paired tests, not corrected for the number of comparisons.
- **Caps.** `relay_n30_g010_bb` stays under 10x on all five codes. `relay_nconv1` stays under 1x on four, and is at 1.03x on `[[90,4,9]]`, so it may not qualify there as it stands.

The smallest reduction a full official run could detect, for the best decoder measured within each cap (16 shards, 80% power, discordance ratio r = 1):

| Code | p | Shots per basis and shard, 1x / 10x | At 1x | At 10x |
| --- | ---: | ---: | ---: | ---: |
| `[[102,8,6]]` | 0.0035 | 5,327 / 532 | 5% | 19% |
| `[[128,8,6]]` | 0.003 | 5,108 / 510 | 5% | 18% |
| `[[130,14,6]]` | 0.003 | 6,977 / 697 | 4% | 18% |
| `[[90,4,9]]` | 0.004 | 3,272 / 327 | 7% | 22% |
| `[[104,30,8]]` | 0.0025 | 1,192 / 119 | 16% | 63% |
| `[[104,30,8]]`, from the pilot | 0.003 | 894 / 89 | 9% | not measured |

These use the approximation behind the F = 5,300 r of `RULES.md`, and leave out the 5% bar and the replication step. The two Relay-BP settings had r between 1.1 and 1.5 against each other wherever one of them led, so r = 1 is not a pessimistic choice. A small change to the leading decoder can have a lower r.

**Rate pilot.** Failures of `relay_nconv1`, 500 shots per basis, and its time relative to serial BP+LSD-0, which was timed on 100 shots per basis:

| Code | p | Failure rate | Time | p | Failure rate | Time | p | Failure rate | Time |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `[[102,8,6]]` | 0.002 | 0.3% | 0.10 | 0.003 | 0.8% | 0.16 | 0.004 | 5.9% | 0.63 |
| `[[128,8,6]]` | 0.002 | 0.4% | 0.11 | 0.003 | 3.4% | 0.65 | 0.004 | 12.6% | 2.48 |
| `[[130,14,6]]` | 0.002 | 0.2% | 0.06 | 0.003 | 2.1% | 0.26 | 0.004 | 9.2% | 0.63 |
| `[[104,30,8]]` | 0.002 | 0.7% | 0.08 | 0.003 | 5.7% | 0.59 | 0.004 | 32.0% | 2.56 |
| `[[90,4,9]]` | 0.003 | 0.0% | 0.20 | 0.004 | 2.4% | 0.94 | 0.005 | 15.8% | 3.10 |

**Cost:** 62.8 job-hours of the 150 approved: 8.4 for the pilot, 34.2 for four codes and 20.2 for `[[104,30,8]]`.

**Runs:** [pilot](https://github.com/unitaryfoundation/decoder-challenge/actions/runs/51421430226), [four codes](https://github.com/unitaryfoundation/decoder-challenge/actions/runs/51436870158), [`[[104,30,8]]`](https://github.com/unitaryfoundation/decoder-challenge/actions/runs/51460654727). Their receipts are kept on GitHub for 90 days. The pooled summaries are in `results/`, and `tools/results.py` prints the figures above from them.

**Next:** tuning Relay-BP on the four codes chosen, and their draft shot budgets, caps and baselines, are in `RANKED.md` (#215).

**Limits**

- Neither Relay-BP setting was tuned on these codes, so a tuned one may do better and the order may change.
- Decoders were timed in the job's own process, not in the worker container, and on seven CPU models. The ratios are close to what a cap would see, not equal to it.
- `relay_n30_g010_bb` was not run on `[[104,30,8]]` at 0.003.
- Each code was compared at one rate. No second rate, and no wave 2 code, was run.

## Shortlist by family

This and the sections below were written before the runs. Where they estimate a rate, a time or a cost for a wave 1 code, the results above replace them.

| Family | Scout first | Then | Ready? |
| --- | --- | --- | --- |
| Open boundary, 2D-local | `[[102,8,6]]` and `[[128,8,6]]` | `[[123,8,7]]` | yes |
| Check weight 8 or more, k > 12 | `[[104,30,8]]` (weight 8, not two-block) | `[[64,18,8]]` (weight 8, two-block) | yes |
| #135's own candidates | `[[130,14,6]]`, `[[90,4,9]]` | `[[96,4,10]]` | yes |
| Non-CSS | `[[36,6,6]]` mirror code | `[[48,8,6]]` | **no: needs a fault-tolerant circuit first** |
| Floquet | none for v0.2 | planar honeycomb | no: needs a generator and its own rules |

**Do not rank `[[144,12,12]]` or `[[150,30,10]]` at the 10x cap.** On one shot each, serial BP+LSD-0 took over 20 times as long as on `[[72,12,6]]`. A 9,000 s shard would fit about 30 shots per basis at the 10x cap, or 300 at 1x.

## What differs from the brief

1. **Small open-boundary codes with circuits exist.** The tile codes are too large (259 to 294 qubits), but the pinned commit has a planar bivariate-bicycle family with X and Z circuits from 102 qubits up.
2. **`[[150,30,8]]` has check weight 6, not 8 or 9.** It covers high k but not heavy checks. `[[150,30,10]]` has weight 9.
3. **Non-CSS circuits do exist at the pinned commit: 21 codes.** None is usable. All have distance 3 to 5, and the board records a circuit distance of at most 2 for every one.
4. **An XZZX surface code would add nothing under the suite's noise.** See "Non-CSS" below.
5. **The held-out pool already covers k > 12 with weight 8:** `[[53,13,6]]` (two codes), `[[56,14,6]]` and `[[60,18,6]]`. It also has one half-open code, `[[72,6,6]]` (an annulus). None of the codes in the shortlist table is in the pool.
6. **k > 12 does not break `submissions/lsd-class-likelihood`.** Above k = 12 it stops listing all classes and scores one class and its k neighbours, so it should lose accuracy, not fail.

## Shortlist

Codes, circuits and distances are from `unitaryfoundation/qldpc-challenge` at commit `37ec41ae428ec91c8540c14d4b4b8aaad6dbb69b` (`codes/`, `circuits/`). Check weights and redundancy were recomputed from the check matrices. Detector and mechanism counts are from models built with `suite/build.py`'s own functions, as X / Z.

| Code | Checks | Boundary | Rounds | Circuit qubits | Detectors | Mechanisms | Redundancy X / Z |
| --- | --- | --- | ---: | ---: | --- | --- | --- |
| `[[102,8,6]]` | weight 2 to 6, irregular | open, one planar layer | 6 | 268 | 996 / 996 | 20,551 / 20,536 | 0 / 0 |
| `[[128,8,6]]` | weight 2 to 6, irregular | open, one planar layer | 6 | 248 | 720 / 720 | 19,089 / 19,142 | 0 / 0 |
| `[[123,8,7]]` | weight 2 to 6, irregular | open, one planar layer | 7 | 390 | 1,870 / 1,868 | 33,232 / 33,238 | 0 / 0 |
| `[[104,30,8]]` | weight 8 | none (CPM pair partition) | 8 | 416 | 2,496 / 2,496 | 49,738 / 49,738 | 2 / 2 |
| `[[64,18,8]]` | weight 8 | none (group algebra) | 8 | 384 | 2,048 / 2,048 | 38,464 / 38,592 | 9 / 9 |
| `[[150,30,10]]` | weight 9 | none (lifted product) | 10 | 400 | 2,500 / 2,500 | 87,085 / 86,935 | 0 / 0 |
| `[[150,30,8]]` | weight 6 | none (CPM lift) | 8 | 300 | 1,200 / 1,200 | 38,100 / 37,935 | 0 / 0 |
| `[[90,4,9]]` | weight 5 | periodic | 9 | 360 | 1,620 / 1,620 | 30,420 / 30,150 | 2 / 2 |
| `[[96,4,10]]` | weight 5 | periodic | 10 | 384 | 1,920 / 1,920 | 34,944 / 34,944 | 2 / 2 |
| `[[130,14,6]]` | weight 5 | none (lifted product) | 6 | 250 | 720 / 720 | 20,270 / 20,190 | 2 / 2 |
| `[[144,12,12]]` | weight 6 | periodic | 12 | 720 | 6,912 / 6,912 | 99,648 / 99,648 | 6 / 6 |
| `[[72,12,6]]`, for scale (v0.1) | weight 6 | periodic | 6 | 144 | 432 / 432 | 16,200 / 16,164 | 6 / 6 |

**Redundancy** is (checks) minus (n - k)/2 in each basis, what `emlint` expects as `expected_redundancy`. The k/2 shortcut in `suite/build.py` is wrong for the open-boundary, `[[104,30,8]]`, `[[150,30,8]]`, `[[150,30,10]]` and `[[130,14,6]]` codes, so they need #180. With the counts above, both circuits and both models of all eleven candidates pass `emlint` 0.2.8 under the suite's qLDPC settings with no errors or warnings.

**Circuit distance.** For every code above the board gives a circuit distance equal to d in both bases, recorded as an **upper bound**: a fault set of that size is known, and searches found nothing smaller. That is the same standard as the v0.1 tasks. Two points go further:

- `[[150,30,8]]`: its circuit entry says d_circ = 8 was certified exact in both bases with an external tool (tropidist). The board still records it as an upper bound.
- `[[90,4,9]]`, `[[96,4,10]]`, `[[150,30,10]]`: the **code** distance is recorded as exact. The circuit distance is not.

I tried an independent check with Stim's undetectable-error search on `[[102,8,6]]`. It gave no result in 60 s per basis, so I add no evidence here.

**Where the codes come from**

- `[[102,8,6]]` and `[[123,8,7]]` are reductions of planar codes in the family of Liang, Eberhardt and Chen, "Planar quantum low-density parity-check codes with open boundaries" ([arXiv:2504.08887](https://arxiv.org/abs/2504.08887)). The exact instances are board submissions, not codes printed in the paper. I found no circuit-level results in the parts of the paper that were read. `[[128,8,6]]` is the instance from the literature: the board labels it as the baseline of the paper's Table V, with an exact code distance and 248 circuit qubits.
- `[[64,18,8]]` is a two-block code from the database of Lin and Pryadko ([arXiv:2306.16400](https://arxiv.org/abs/2306.16400)), over SmallGroup(32,21).
- `[[104,30,8]]` is a pair-partition code. The board credits Jong Yeon Lee and cites the catalogue of Okada and Kasai, "Pair-Partition Constructions for CPM-Based Quantum LDPC Codes" ([arXiv:2607.14091](https://arxiv.org/abs/2607.14091)). I did not find this instance in the text I could read.
- `[[150,30,10]]` is a ZSZ lifted-product code. The board cites Table 8 of Hong, "Quantum LDPC codes with design rate 1/5 and good performance below 1000 physical qubits" ([arXiv:2607.27644](https://arxiv.org/abs/2607.27644)). I confirmed the family and weight 9 in the paper, but could not read Table 8.

**Why `[[104,30,8]]` for the high-rate family.** It tests both things the issue asks for, weight-8 checks and k > 12, and it is not a two-block code. The reference decoder took about half as long on it as on `[[64,18,8]]`, though it has more qubits. `[[64,18,8]]` stays as the second choice.

## Non-CSS

**XZZX is not a useful test here.** I conjugated Stim's rotated surface-code memory (distance 5, 5 rounds) into its XZZX form, which is non-CSS, and compared the two error models under uniform depolarizing noise. They are **identical**: the same mechanisms with the same probabilities, in both bases (`tools/xzzx_check.py`). A decoder sees only the model, so it cannot tell them apart. With Z-biased idle noise the probabilities differ, but the mechanisms are still the same. XZZX belongs with the biased-noise item of #135. The `surface-sim` package has an XZZX memory generator if one is wanted; I did not check its licence.

**A useful non-CSS code must not be CSS up to single-qubit rotations.** The smallest good candidate is the `[[36,6,6]]` mirror code of Khesin and Lu ([arXiv:2603.05496](https://arxiv.org/abs/2603.05496)): 36 weight-6 checks (some act on fewer than 6 qubits), redundancy 6. The paper also gives `[[48,8,6]]`, `[[60,4,10]]` and `[[85,8,9]]`, and reports circuit-level memory experiments. Its code is public ([jz-lu/mirrorcodes](https://github.com/jz-lu/mirrorcodes)) but has **no licence**, so we cannot copy it.

**I built a prototype to see what is missing** (`tools/mirror_prototype.py`):

| | Result |
| --- | --- |
| Builds | yes, in both logical bases: 252 detectors, 6 observables, 8,663 mechanisms |
| Schedule | no single interleaved order works. For each pattern pair, two overlapping checks meet at two qubits and one check always comes first at exactly one of them. I split the checks into 5 groups, so a round has 30 two-qubit layers |
| Circuit distance | **at most 3**, against a code distance of 6 (Stim's search, both bases) |
| Failure rate | 50% to 80% of shots at p = 0.002 (2 to 10 shots per decoder and basis) |
| `emlint` | refuses both circuits for their hook errors (CIRC003). Both models pass every check |

So it is not a usable task. The remaining work, now #198, is a circuit with flags or a better schedule that reaches circuit distance 6, checked as the board checks its circuits. The paper describes fault-tolerant circuits with 6 ancillas per weight-6 check.

**The X / Z pairing still works, with a different meaning.** The evaluator only needs two models, called `x` and `z`. For a non-CSS code they are "logical X operators" and "logical Z operators". Three things change:

- Measuring every data qubit in one basis does not read out a non-CSS code. The prototype prepares and reads the code without noise, which is a cleaner experiment than the CSS tasks run. The task page must say so.
- All n checks are then fixed in the first round, so redundancy is n - (n - k) = k for these mirror codes (6 for `[[36,6,6]]`), in both bases.
- With noisy ends the pairing changes again: see below.
- The choice of logical operators is a convention, so it must be pinned. The v0.2 rule that a record holds up in each basis carries over unchanged.

**Noisy ends.** The maintainer decided on 23 December 2026 that preparation and readout must be noisy, as in the CSS tasks. The direct way is to prepare and measure each data qubit in its own X, Y or Z basis. Every such choice fixes exactly k logical operators, but it also fixes only some of the checks, and a few readout flips can then change a logical operator unseen. The smallest such number bounds the fault distance of the whole experiment, whatever the circuit in between.

For `[[36,6,6]]` the best I found is **3** (all X or all Z, with 6 independent checks fixed), against a code distance of 6. The search covered about 97,000 periodic choices and 230 hill climbs (`tools/product_basis.py`). It is not exhaustive, so 3 is the best found, not a proven limit. So this code needs either a noisy fault-tolerant encoding and readout circuit, or to be replaced by a non-CSS code chosen so that this number reaches its distance. The X / Z pairing would then be two such basis choices.

## Floquet

Leave it out of v0.2. Gidney, Newman and McEwen published planar honeycomb circuits and code ([arXiv:2202.11845](https://arxiv.org/abs/2202.11845), data at [10.5281/zenodo.7072889](https://doi.org/10.5281/zenodo.7072889)), and test a horizontal and a vertical observable, which fits the two-model pairing. A second set, by Claes, is CC BY 4.0 ([zenodo 17457945](https://zenodo.org/records/17457945)); I did not open the archive. It would need a new circuit source, its own `emlint` settings and a noise recipe for two-qubit measurements. Honeycomb models are usually decoded by matching, so it would extend the surface track, not the qLDPC one.

## Rejected or deferred

| Candidate | Reason |
| --- | --- |
| Six tile codes, `[[259,12,14]]` to `[[294,12,14]]` | 4,000 to 5,000 detectors and about 190,000 to 215,000 mechanisms (board field note of 4 December 2026), about twice `[[144,12,12]]`. `[[288,9,6]]` has d = 6, but still 288 qubits |
| Small tile codes `[[60,4,5]]`, `[[84,4,6]]`, `[[112,4,7]]`, `[[144,4,8]]` | no circuit at the pinned commit, and k = 4 |
| `[[108,8,6]]`, `[[130,8,7]]`, `[[161,8,8]]` | the reduced versions have the same k and d with fewer qubits |
| `[[154,8,8]]`, `[[176,8,9]]` | same family as `[[102,8,6]]`, with 420 and 577 circuit qubits |
| Open codes from surface patches, such as `[[126,6,5]]` | weight 4, so close to the surface track |
| `[[72,14,8]]` | built, and close to `[[64,18,8]]`, with more qubits, lower k and more mechanisms |
| `[[84,14,10]]`, `[[102,22,9]]` | weight 8 and k > 12 like the two chosen codes, with more qubits in the circuit than either (504 and 502) |
| `[[100,20,8]]` | weight 9 and k > 12, but its sequential circuit has 820 qubits, 5,760 detectors and 71,229 mechanisms. Serial BP+LSD-0 did not finish two shots in 73 s of laptop CPU at p = 0.002 |
| `[[144,12,12]]`, `[[150,30,10]]` | too slow to rank (see the timings). The maintainer dropped `[[144,12,12]]` on 23 December 2026 |
| `[[60,18,6]]`, `[[56,14,6]]`, `[[53,13,6]]` | in the held-out pool; ranking one removes it from the draw |
| The 21 non-CSS codes with circuits | circuit distance at most 2 |
| XZZX surface code | same error model as the surface code under uniform noise |

## Draft laptop timings

One core of an AMD Ryzen Embedded R2544, single process, 23 December 2026. **Read these as rough.** The machine was heavily loaded (load average about 30 on 8 cores), so these are CPU times, and still inflated: `[[72,12,6]]` took 2.4 s per shot, against 0.53 to 0.90 s on the official runners. Ratios are safer: `relay_n30` came out at 1.6 times serial BP+LSD-0 on `[[72,12,6]]`, and the official timing is 1.65. X basis only, 1 to 60 shots per cell. `[[128,8,6]]` was timed later the same day, at a lower load, and is scaled by a `[[72,12,6]]` timing from that session (1.7 s; rows with `"session": 2`). Raw data: `laptop_timings.jsonl`.

| Code | p | Serial BP+LSD-0, laptop CPU s (shots) | Serial, runner s | relay_n1 / serial (shots) | relay_n30 / serial (shots) | Shots per basis in 9,000 s at 1x / 10x | Relay n1 failures |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `[[72,12,6]]` | 0.004 | 2.4 (10) | 0.7 | 0.14 (43) | 1.6 (3) | 6,429 / 643 | 1/43 |
| `[[102,8,6]]` | 0.003 | 2.0 (10) | 0.6 | 1.11 (24) | 5.7 (3) | 7,890 / 789 | 1/24 |
| `[[128,8,6]]` | 0.003 | 1.6 (10) | 0.6 | 0.51 (60) | 15.5 (3) | 6,952 / 695 | 1/60 |
| `[[104,30,8]]` | 0.002 | 7.3 (9) | 2.1 | 0.07 (31) | 1.4 (3) | 2,126 / 213 | 0/31 |
| `[[130,14,6]]` | 0.003 | 1.6 (10) | 0.5 | 0.21 (49) | 2.2 (3) | 9,935 / 993 | 1/49 |
| `[[90,4,9]]` | 0.004 | 3.6 (10) | 1.0 | 0.60 (11) | 7.3 (2) | 4,331 / 433 | 0/11 |
| `[[123,8,7]]` | 0.003 | 2.9 (4) | 0.8 | 0.11 (15) | not timed | 5,385 / 538 | 0/15 |
| `[[64,18,8]]` | 0.002 | 14.2 (6) | 4.1 | 0.05 (22) | 0.9 (3) | 1,096 / 110 | 0/22 |
| `[[150,30,8]]` | 0.002 | 2.4 (4) | 0.7 | 0.89 (9) | not timed | 6,410 / 641 | 0/9 |
| `[[96,4,10]]` | 0.004 | 4.2 (4) | 1.2 | too few shots | not timed | 3,748 / 375 | 0/1 |
| `[[150,30,10]]` | 0.002 | 51.1 (1) | 14.7 | too few shots | not timed | 305 / 31 | 0/4 |
| `[[144,12,12]]` | 0.004 | 57.6 (1) | 16.6 | too few shots | not timed | 271 / 27 | - |

`relay_n1` is `relay_nconv1`; `relay_n30` is `relay_n30_g010_bb`. "Runner s" is scaled as described under "Cost". "Too few shots" means fewer than five.

What this shows, and what it does not:

- **Failure rates are not measured.** There were 0 or 1 failures per cell, so the samples only suggest that Relay-BP fails on less than about 10% of shots on the codes with 20 shots or more. The rate pilot has to pick the error rates.
- **Relay-BP's time has a long tail.** Most shots take well under a second. A shot that does not converge runs every leg: 42 s on `[[102,8,6]]`, 83 s on `[[96,4,10]]`. So its average depends on the failure rate, and 24 shots do not fix it.
- **`relay_n30` may break the 10x cap on some codes.** It took 15.5 times serial BP+LSD-0 on `[[128,8,6]]`, 5.7 times on `[[102,8,6]]` and 7.3 times on `[[90,4,9]]`, on 2 or 3 shots. An earlier two-shot run on `[[102,8,6]]` gave about 12 times.
- **Serial BP+LSD-0 itself varies** on `[[64,18,8]]`: up to 29 s in this run, 33 s in an earlier one, with a median of 10 s.

## Scouting plan

**Decoders.** Serial BP+LSD-0 (the reference for both caps), Relay-BP `relay_nconv1` (the 1x candidate) and `relay_n30_g010_bb` (the 10x candidate). BP+OSD-0 is left out: on the v0.1 tasks it costs about the same as BP+LSD-0 and lands close to it. Neither Relay-BP setting was tuned on the new codes, so their rates are upper estimates of what a tuned one reaches.

**Caps.** Both caps come from one set of runs: record time per shot and check it against 1x and 10x afterwards. No decoder is run twice.

**Steps**

1. **Rate pilot.** `relay_nconv1`, 500 shots per basis at three rates per code. Keep the rate where it fails on 2% to 5% of shots.
2. **Scout.** All three decoders on the same 2,000 shots per basis at that rate. At a 3% failure rate that is 120 failures, so about ±18% on the rate. It also gives the discordance ratio r, which sets the shots a ranked task needs.
3. **Second rate** only for codes still in the running, one step lower. #135 already decided the lower rate is reported and not ranked.

**Where it runs.** On GitHub-hosted `ubuntu-24.04` runners in this repository, the same as the freeze measurements and official runs, so the times compare with the caps. The repository is public. `.github/workflows/measure.yml` already runs up to 20 jobs at once, so wave 1 is about 2 hours of decoding at one rate and 4 at two, plus setup and queueing. The workflow cannot run it as it stands: its phases read `suite/suite.json` and `freeze/params.json`. It needs a small `scout` phase that reads a scouting file of its own, plus #180, in a trusted-code pull request. The laptop is not suitable: it was about three times slower per shot, is shared, and its times do not compare with the caps.

**Seeds.** A new range, `"v02_scout": 7_600_000_000`, unused in `SEED_RANGES` of `freeze/common.py`. The laptop runs drew single seeds near its base (7,600,000,001, 7,600,000,120 and 7,600,000,122).

**Configuration.** `proposed_config.json` holds codes, rates, redundancy, decoders and shots. Nothing reads it. `freeze/plan.py` takes its codes from `suite/suite.json`, so the runs need a small runner of their own, and #180 for the redundancy counts. `freeze/params.json` stays as it is until the v0.1 confirm run is finished.

### Cost

Arithmetic, in `tools/cost.py`:

- runner time per shot = 0.7 s × (laptop CPU time) / (laptop CPU time of BP+LSD-0 on `[[72,12,6]]`). The 0.7 s is the middle of the official 0.53 to 0.90 s (#159).
- pilot = 3 rates × 2 bases × 500 shots × `relay_nconv1` time
- scout = 2 bases × 2,000 shots × (sum of the three decoders' times)
- where a decoder was not timed, or on fewer than five shots for `relay_nconv1`, I assume 1 times serial BP+LSD-0 for `relay_nconv1` and 7.5 times for `relay_n30_g010_bb`

Example, `[[104,30,8]]`: serial 0.7 × 7.34 / 2.43 = 2.1 s, `relay_nconv1` 0.15 s, `relay_n30` 3.0 s. The sum is 5.3 s, times 4,000 shots = 5.9 core-hours.

| Code | Wave | Rate pilot, core-h | Scout at one rate, core-h |
| --- | ---: | ---: | ---: |
| `[[102,8,6]]` | 1 | 0.5 | 5 |
| `[[128,8,6]]` | 1 | 0.3 | 12 |
| `[[104,30,8]]` | 1 | 0.1 | 6 |
| `[[130,14,6]]` | 1 | 0.1 | 2 |
| `[[90,4,9]]` | 1 | 0.5 | 10 |
| `[[123,8,7]]` | 2 | 0.1 | 8 |
| `[[64,18,8]]` | 2 | 0.2 | 9 |
| `[[150,30,8]]` | 2 | 0.5 | 7 |
| `[[96,4,10]]` | 2 | 1.0 | 13 |
| `[[150,30,10]]` | 3 | 12.3 | 156 |
| `[[144,12,12]]` | 3 | 13.8 | 175 |

| Wave | Pilot + one rate, core-h | With a second rate | Budget to ask for (x2 margin) |
| --- | ---: | ---: | ---: |
| 1 | 37 | 72 | 143 |
| 2 | 39 | 76 | 151 |
| 3 | 357 | 688 | 1376 |

Wave 3 is listed to show its price. I do not recommend running it: a 20-shot timing of the two codes on a runner, under one core-hour for the reference decoder, would confirm that they are too slow. Biased or SI1000 noise is not included; each noise model adds about the cost of one rate.

### Which subset settles #135

**Wave 1 at one rate, about 37 core-hours.** It answers what #135 needs:

- **Does each new family separate decoders differently from v0.1?** Compare the failure ratio of `relay_nconv1` and `relay_n30` to serial BP+LSD-0 with the v0.1 tasks. A code that gives the same ranking and ratios adds little.
- **Which caps are workable?** It gives shots per shard at 1x and 10x on five different models.
- **Which of #135's codes are left?** `[[144,12,12]]` is out on time at 10x. `[[90,4,9]]` stands in for `[[96,4,10]]`: same check weight, same k, similar cost.

Shots per shard decide whether a task can detect an improvement. For a leader that fails on 3% of shots, with 16 shards and the approximation behind `RULES.md`'s F = 5,300 r:

| Shots per basis and shard | Example | Smallest detectable reduction, r = 0.3 / r = 1 |
| ---: | --- | --- |
| 30 | `[[150,30,10]]`, `[[144,12,12]]` at 10x | 37% / 68% |
| 213 | `[[104,30,8]]` at 10x | 14% / 26% |
| 433 | `[[90,4,9]]` at 10x | 10% / 18% |
| 789 | `[[102,8,6]]` at 10x | 7% / 13% |
| 2,126 | `[[104,30,8]]` at 1x | 4% / 8% |
| 7,890 | `[[102,8,6]]` at 1x | 2% / 4% |

These leave out the 5% bar and the replication step, so the real figures are somewhat higher. They favour a 1x tier for `[[104,30,8]]`.

Run wave 2 only if wave 1 leaves a choice open: `[[123,8,7]]` if `[[102,8,6]]` is too easy, `[[64,18,8]]` if the pair-partition structure turns out to matter, `[[150,30,8]]` for high k without heavy checks, `[[96,4,10]]` if `[[90,4,9]]` is chosen and a larger one is wanted.

## Decisions

Answered by the maintainer on 23 December 2026:

- **Number of ranked tasks: no limit.** Rank as many as make sense. I propose a test instead of a count: rank a code if it changes the order of the decoders or their failure ratios compared with a task already ranked, and if a shard fits enough shots to detect a reduction of about 15% at r = 0.3.
- **Open-boundary task: scout both `[[102,8,6]]` and `[[128,8,6]]`.** Both are now in wave 1.

What extra ranked tasks cost in sensitivity, if v0.2 keeps one Holm family at 0.01 (80% power; a claim on one task):

| Ranked tasks | Level for one claimed task | Smallest detectable reduction, against 4 tasks | Shots for the same sensitivity |
| ---: | ---: | ---: | ---: |
| 4 | 0.0025 | 1.00 times | 1.00 times |
| 8 | 0.00125 | 1.06 times | 1.12 times |
| 12 | 0.00083 | 1.09 times | 1.19 times |

So the statistics are not the obstacle. The larger cost is runner time: each claimed task adds 16 shards on seed A, and 16 more on seed B if it gets that far.

- **Wave 1: approved**, with a budget of about 150 core-hours.
- **`[[144,12,12]]`: dropped** from the candidates, at both caps. The 20-shot runner timing is no longer needed.
- **Non-CSS: a separate issue** for the circuit, which does not hold up v0.2.
- **Noiseless preparation and readout: not acceptable** for a non-CSS task. See "Noisy ends" under "Non-CSS" for what this rules out.

## Not verified

- Circuit distances are the board's upper bounds. I did not re-derive them.
- The papers were read in part, through a page reader. Table 8 of arXiv:2607.27644 and the numerics section of arXiv:2603.05496 were not reached.
- The laptop timings are from a loaded machine, in the X basis, on very few shots.

## Files

- `results/`: the pooled summaries of the pilot and of the main stage.
- `tools/results.py`: prints the result tables from them.
- `proposed_config.json`: the configuration as first proposed. The runs used `freeze/scout.json`.
- `laptop_timings.jsonl`: the timings behind the tables.
- `tools/cost.py`: prints the laptop timing and planned cost tables.
- `tools/build_candidate.py`, `tools/bench.py`: build a candidate with the suite's own functions, and time it.
- `tools/mirror_prototype.py`, `tools/product_basis.py`, `tools/xzzx_check.py`: the non-CSS experiments.
