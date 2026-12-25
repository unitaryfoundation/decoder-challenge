# The four new ranked codes of v0.2: budgets, caps, baselines and tuning (issue #215)

**Status: draft, 25 December 2026.** The tasks are defined in `suite/next.json` and their circuits and models are pinned and pass `emlint`. The shot budgets, caps and baselines below under "Proposal" are the **estimates** made before any tuning, and `suite/next.json` still holds them. The tuning and a first container timing are done, and their results come first.

**Decided on 25 December 2026.** The confirm run is skipped: the picks below are used as they are, because the official baseline runs measure them on fresh shots anyway. `[[90,4,9]]` is ranked at 1x only.

## Results of the tuning and the timing

Both runs finished on 25 December 2026 with no failed job. The tuning decoded the same 1,000 shots per basis with every setting. The summaries are `results/ranked-scout-summary.json` and `results/ranked-timing-summary.json`.

**These counts favor the settings they pick**, because each pick is the best of 10 to 14 on the same shots. They choose the starting baselines, and are not failure rates to publish.

### Proposed picks

Failures are out of 2,000 shots, with 95% Wilson intervals. Time is the mean relative to serial BP+LSD-0 in the same jobs, and the range is over the 20 jobs.

| Task | Category | Pick | Failures | Failure rate | Time | Serial BP+LSD-0 |
| --- | --- | --- | ---: | ---: | ---: | ---: |
| `[[102,8,6]]` | 1x | `relay_n1_g035_sf` | 55 | 2.1% to 3.6% | 0.12 (0.06 to 0.23) | 96 |
| `[[130,14,6]]` | 1x | `relay_n1_g010_bb` | 46 | 1.7% to 3.1% | 0.28 (0.14 to 0.60) | 55 |
| `[[90,4,9]]` | 1x | `relay_n1_g035_sf` | 18 | 0.6% to 1.4% | 0.31 (0.13 to 0.47) | 53 |
| `[[104,30,8]]` | 1x | `relay_n1_g035_sf` | 88 | 3.6% to 5.4% | 0.34 (0.17 to 0.52) | 234 |
| `[[102,8,6]]` | 10x | `relay_n30_g010_sf` | 30 | 1.1% to 2.1% | 3.70 (2.27 to 4.69) | 96 |
| `[[130,14,6]]` | 10x | `relay_n30_g010_bb` (`relaybp`) | 23 | 0.8% to 1.7% | 3.94 (2.94 to 5.01) | 55 |
| `[[90,4,9]]` | 10x | `relay_n30_g010_sf` | 10 | 0.3% to 0.9% | 4.30 (3.74 to 5.03) | 53 |

Every pick is well inside its time limit.

### What the tuning separates, and what it does not

The pairs are shots on which only the first or only the second setting failed, with a two-sided exact test. The p-values are not corrected for the number of settings compared.

- **`[[102,8,6]]` at 1x:** the pick and `relay_n1_g035_bb` (`relay_nconv1`) are tied, 55 to 54 failures (25 against 24, p = 1.0), and so is `relay_n1_g010_bb` with 57. The pick is about four times faster than `relay_nconv1`. All three beat serial BP+LSD-0 clearly.
- **`[[102,8,6]]` at 10x:** the pick leads `relaybp` by 30 to 41 (14 against 25, p = 0.11), so this is not settled. `relay_n10_g010_bb`, `relay_n30_g035_bb` and `relay_n50_g010_bb` failed on 43 each (p = 0.05 to 0.06).
- **`[[130,14,6]]` at 1x:** no setting is shown to beat serial BP+LSD-0. The pick has 46 failures to its 55 (23 against 32, p = 0.28). `relay_nconv1`, the baseline proposed below, has 67 and is worse than the pick (17 against 38, p = 0.006).
- **`[[130,14,6]]` at 10x:** `relaybp` with 23, `relay_n50_g010_bb` with 26, `relay_n10_g010_bb` with 27 and `relay_n30_g010_sf` with 28 cannot be separated (p = 0.34 to 0.41).
- **`[[90,4,9]]` at 1x:** the clearest result. The pick beats serial BP+LSD-0 by 18 to 53 (8 against 43, p < 0.001) and `relay_nconv1` by 18 to 44 (6 against 32, p < 0.001).
- **`[[90,4,9]]` at 10x:** the pick leads the 1x pick by 10 to 18 (3 against 11, p = 0.06), so the extra time is not yet shown to help. `relaybp` failed on 81 shots, more than serial BP+LSD-0.
- **`[[104,30,8]]`:** `relay_n1_g035_sf` with 88 and `relay_nconv1` with 89 are tied (38 against 39, p = 1.0), and `relay_n1_g065_bb` and `relay_n1_g010_bb` are not separated from them either. `relaybp` had 94 failures at 3.98x, so nothing here argues for a 10x category on this code.

### What the confirm stage would have run

Skipped by decision, to save runner time. The list stays in `freeze/scout_ranked.json`.

The picks, `relay_n1_g035_sf` on every code, `relay_nconv1` where it is tied, `relaybp` on `[[102,8,6]]`, and the two faster rivals on `[[130,14,6]]` at 10x. `relay_n50_g010_bb` is left out: it costs 1.4 times `relaybp` and led nowhere. That is 80 jobs and about 35 core-hours, at the times measured here. With 4,000 shots per setting it can still leave ties open. In a tie, I propose the faster setting.

### Shot budgets from the container timing

Time per shot is the median of five jobs in the worker container, and the budgets follow the rule below (6,000 s at 1x, 900 s at 10x, both bases).

| Task | Seconds per shot (range) | Shots per basis at 1x | at 10x | Proposed before, 1x and 10x |
| --- | ---: | ---: | ---: | ---: |
| `[[102,8,6]]` | 0.80 (0.56 to 0.82) | 3,750 | 560 | 3,500 and 530 |
| `[[130,14,6]]` | 0.66 (0.60 to 0.79) | 4,570 | 680 | 4,600 and 690 |
| `[[90,4,9]]` | 1.57 (1.34 to 1.72) | 1,900 | 285 | 2,100 and 320 |
| `[[104,30,8]]` | 4.04 (2.88 to 4.52) | 740 | not ranked | 750 |

In the container `relay_nconv1` took 0.85 to 1.15 times serial BP+LSD-0's time on `[[90,4,9]]`, so it would not reliably fit the 1x limit there. The new picks have not been timed in the container.

### Better baselines make small reductions harder to detect

Fewer failures leave less to compare. At the picks' failure rates and the budgets above, the smallest detectable reduction is:

| Task | 1x | 10x |
| --- | ---: | ---: |
| `[[102,8,6]]` | 7% | 24% |
| `[[130,14,6]]` | 7% | 24% |
| `[[90,4,9]]` | 17% | **57%** |
| `[[104,30,8]]` | 12% | not ranked |

This uses `mde` of `site/site_limits.py` with r = 1, 16 shards and a level of 0.01 split over 8 tasks at 1x and 7 at 10x. Unlike the table below it includes the 5% bar and the replication step.

**`[[90,4,9]]` is therefore ranked at 1x only.** At 0.5% it would have about 46 failures in a whole official run. A new decoder would have to remove more than half of them. The rate itself is uncertain (0.3% to 0.9%). The alternative, a higher error rate, would have needed a new tuning.

## Proposal

| Task | Category | Shots per basis and shard | Nominal cap | Starting baseline | Smallest detectable reduction |
| --- | --- | ---: | ---: | --- | ---: |
| `qldpc-memory.102-8-6` | 1x | 3,500 | 9,000 s | `relay_nconv1` | 7% |
| `qldpc-memory.130-14-6` | 1x | 4,600 | 9,000 s | `relay_nconv1` | 6% |
| `qldpc-memory.90-4-9` | 1x | 2,100 | 9,000 s | `bplsd` | 9% |
| `qldpc-memory.104-30-8` | 1x | 750 | 9,000 s | `relay_nconv1` | 10% |
| `qldpc-memory.102-8-6` | 10x | 530 | 9,000 s | `relaybp` | 20% |
| `qldpc-memory.130-14-6` | 10x | 690 | 9,000 s | `relaybp` | 19% |
| `qldpc-memory.90-4-9` | 10x | 320 | 9,000 s | `bplsd` | 24% |

Baselines are decoders of `baselines/baselines.py`. The last column assumes 16 shards, 80% power and a discordance ratio r = 1, and leaves out the 5% bar and the replication step. Unlike `REPORT.md`, it counts the v0.2 families: 8 tasks at 1x and 7 at 10x, with the four v0.1 tasks in both categories.

**Where each figure comes from**

- **Shots per basis:** what serial BP+LSD-0 decodes, both bases together, in 900 s at 10x and in 6,000 s at 1x, rounded down. The 10x rule is v0.1's. At 1x a job is stopped at 1.5 times serial BP+LSD-0's time (#159), and 6,000 × 1.5 is the 9,000 s nominal cap. The time per shot, t, is the median job of the scouting runs, timed in the job's own process. The v0.1 times came from the worker container. t is 0.84 s, 0.64 s and 1.37 s on `[[102,8,6]]`, `[[130,14,6]]` and `[[90,4,9]]`, from 16 jobs each.
- **`[[104,30,8]]` is the weakest budget.** At p = 0.003 the reference was timed on 200 shots in four jobs: 3.9 to 4.1 s on one CPU model and 6.0 to 6.1 s on a slower one. I use t = 4.0 s, because 16 jobs at p = 0.0025 gave a median of 3.8 s.
- **Nominal cap:** 9,000 s in both categories, as in v0.1. A 1x shard holds between six and seven times the shots of a 10x shard.
- **Baselines:** the decoder with the fewest failures among the three scouted, within the category's time. On `[[104,30,8]]` the figure is from the pilot's 1,000 shots.

## How this fits the category rules (#159)

The rules being prepared for #159 limit an entry at 1x to 1.05 times serial BP+LSD-0's time, averaged over all its shards.

- **`[[90,4,9]]` at 1x:** serial BP+LSD-0 is the best decoder scouted within the limit, and it can hold the record: by that change's draft of the rules, it measures 0.97 to 1.03 times its own predicted time. `relay_nconv1` ran at 1.03x here, which leaves little margin.
- **`[[104,30,8]]`:** at 750 shots per basis, calibration decodes 300 of them, about 2,400 s. The 1x timeout in that change allows about 5,400 s. The evaluator on `main` today would stop at 1,350 s, so this task needs that change first.
- **New baseline entry:** `relay_nconv1` is in `baselines/baselines.py` but has no entry under `submissions/`. It needs one before it can be a first record.

## Local pilots

They choose which settings are worth a run. They say nothing reliable about failure rates.

**Method.** Each setting decoded the same 6 to 51 scouted shots per code on a laptop. Relay-BP's iteration count does not depend on the machine, so I counted iterations and converted them to time with the runners' own seconds on the scouted shots. Shots on which `relay_nconv1` did not converge were left out, and counted as using every leg. The errors shown are one standard error and do not cover that assumption. On `relay_nconv1` the estimates are 0.44, 0.13, 1.6 and 0.45, against 0.48, 0.20, 1.03 and 0.59 measured on the runners.

Estimated time relative to serial BP+LSD-0:

| Setting | `[[102,8,6]]` | `[[130,14,6]]` | `[[90,4,9]]` | `[[104,30,8]]` |
| --- | ---: | ---: | ---: | ---: |
| shots decoded | 22 | 51 | 6 | 11 |
| `relay_n1_g010_bb` | 0.85 ± 0.39 | 0.23 ± 0.03 | 1.30 ± 0.22 | 0.49 ± 0.04 |
| `relay_n1_g035_bb` (`relay_nconv1`) | 0.44 ± 0.16 | 0.13 ± 0.02 | 1.63 ± 0.63 | 0.45 ± 0.01 |
| `relay_n1_g065_bb` | 0.85 ± 0.44 | 0.16 ± 0.02 | 1.35 ± 0.27 | 0.48 ± 0.02 |
| `relay_n1_g035_sf` | 0.27 ± 0.01 | 0.13 ± 0.01 | 0.79 ± 0.04 | 0.44 ± 0.01 |
| `relay_n1_g035_bb_l100` | 0.28 ± 0.16 | 0.07 ± 0.02 | 1.09 ± 0.55 | 0.17 ± 0.01 |
| `relay_n3_g035_bb_l30` | 0.49 ± 0.11 | 0.32 ± 0.05 | 0.89 ± 0.15 | 0.19 ± 0.03 |
| `relay_n3_g010_bb_l30` | 0.72 ± 0.11 | 0.36 ± 0.05 | 0.95 ± 0.13 | 0.22 ± 0.05 |
| `relay_n5_g010_bb_l30` | 0.93 ± 0.11 | 0.52 ± 0.06 | 1.10 ± 0.10 | 0.29 ± 0.05 |

Names say the settings: solutions to stop at, gamma0 × 100, the interval of memory strengths, and the number of relay legs where it is not 300. Asking for 3 or 5 solutions with 100 legs took about 1.5 and 1.7 times the reference on `[[102,8,6]]` (5 shots), so the grid uses 30 legs for them.

The container timing also ran once locally, on `[[130,14,6]]` with 100 shots per basis, to show that the path works. Its times are not used.

## Runs still needed

The first two finished on 25 December 2026. The third will not be run. [RUNS.md](RUNS.md) joins them with the other v0.2 runs, sets their order and holds their status. The stages are:

```sh
gh workflow run scout.yml --ref claude/v02-long-run -f stage=scout   -f config=scout_ranked
gh workflow run scout.yml --ref claude/v02-long-run -f stage=timing  -f config=scout_ranked
gh workflow run scout.yml --ref claude/v02-long-run -f stage=confirm -f config=scout_ranked   # skipped
```

| Stage | What it does | Jobs | Estimated core-hours |
| --- | --- | ---: | ---: |
| `scout` | 10 to 14 Relay-BP settings and the reference on the same 1,000 shots per basis | 80 | 80 (up to 120) |
| `timing` | the reference and the current baselines in the worker container, five times per code | 20 | 17 (up to 25) |
| `confirm` | the picks, on 2,000 fresh shots per basis | 80 | 35 (up to 50) |

About 130 core-hours in all, and up to 195. Of the first stage, `[[90,4,9]]` takes about 34, `[[104,30,8]]` 18, `[[102,8,6]]` 16 and `[[130,14,6]]` 8. The estimates use the scouted times and the pilots above.

- `scout` includes the pinned `relaybp` on `[[104,30,8]]` at p = 0.003, which the first scouting ran at 0.0025 only.
- `timing` replaces the shot budgets above. It does not depend on the tuning, but a newly picked setting has to be timed as well.
- 2,000 shots per setting give about 50 failures at a 2.5% failure rate, so `scout` can separate settings that differ by a third or more, not by 10%. That is why `confirm` uses fresh shots.

## Not verified

- The time of the new picks in the worker container. Only serial BP+LSD-0, `relay_nconv1` and `relaybp` were timed there.
- The picks' failure rates on fresh shots.
- Other known methods, such as PanDEMonium or higher-order BP+OSD, were not run on these codes. #218 tracks that check.
