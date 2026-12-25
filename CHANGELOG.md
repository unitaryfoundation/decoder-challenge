# Changelog

One section per suite version, newest first. It lists what changes how a result is judged: tasks, budgets and caps, the significance rules, the pinned baselines, and the evaluator. Changes to the board's pages, the contributor tooling and the repository's own checks are left out.

A version is frozen by the commit that sets `frozen` in `suite/suite.json`, and its section here names the pull request. The `official/<id>/<run>` tags are not versions: each holds the archived arrays of one official run.

## 0.2.0, planned

Not in force. These changes apply once `version` in `suite/suite.json` is 0.2.0 or later. Results judged under an earlier version keep their verdicts.

### Tasks

- Four more ranked tasks on the `qldpc-memory` track: `[[102,8,6]]` at p = 0.0035, `[[130,14,6]]` at 0.003, `[[90,4,9]]` at 0.004 and `[[104,30,8]]` at 0.003. The last two are ranked in the 1x time category only. They are defined in `suite/next.json`, with their budgets, caps and tuned Relay-BP baselines. The four v0.1 tasks stay ranked ([#215](https://github.com/unitaryfoundation/decoder-challenge/issues/215)).
- A ranked 2D color code task, `[[37,1,7]]` at p = 0.003, on the `qldpc-memory` track, in both time categories. It is in `suite/next.json` too, with draft budgets, caps and baselines ([#181](https://github.com/unitaryfoundation/decoder-challenge/issues/181)).

### Judging

- A significant record must also hold up in both memory bases: on seeds A and B pooled, the entry may fail at most 5% more often than the leader in each basis, on the same shots. This applies against the reigning record and against the `instance_specific` leader, and to methods in the confirm stage of the baseline check. The ranking and the paired tests stay pooled ([#149](https://github.com/unitaryfoundation/decoder-challenge/issues/149)).

- The determinism check also covers official shots: each task's first shard on seed A decodes a random tenth of its shots again in a fresh container, and every prediction must be the same as in the scored run. A difference makes the entry not valid, and so does a second decode that crashes or does not finish twice ([#229](https://github.com/unitaryfoundation/decoder-challenge/issues/229)).

### Time categories

- A task can have two records: the most accurate decoder within 10× serial BP+LSD-0's time, as before, and the most accurate within 1×. The second is named `<track>.<code>.1x` and has its own shot budget, cap, reigning records and three attempts per author. A task can be ranked in one category only. In the 1x category, an entry's time over all its shards may be at most 1.05 times serial BP+LSD-0's, on seed A and on seeds A and B pooled, and a single shard is stopped at 1.5 times ([#159](https://github.com/unitaryfoundation/decoder-challenge/issues/159)).
- Each category is a Holm–Bonferroni family of its own at family-wise α = 0.01. Results published before keep the family they were judged in ([#159](https://github.com/unitaryfoundation/decoder-challenge/issues/159)).

### Running a decoder

- Public compiled packages can be added to the worker image on request, if they meet the conditions in RULES.md. Submitted native code and custom images stay out ([#150](https://github.com/unitaryfoundation/decoder-challenge/issues/150)).
- An entry that is itself the reigning record of a task it does not claim, as a baseline can be, is decoded once there, and that decode is also the reigning record's row. No verdict reads it ([#259](https://github.com/unitaryfoundation/decoder-challenge/issues/259)).
- Several baselines that claim nothing can run together on one set of fresh shots, with each reigning record decoded once for all of them. Claims keep a run and shots of their own ([#259](https://github.com/unitaryfoundation/decoder-challenge/issues/259)).

### Single-shot times

- Each official run also times the entry one shot at a time, on up to 1,000 shots per task, and reports the median, 95th and 99th percentiles and maximum. The times are self-reported and never ranked. The pass runs in its own container, after the task's result is written ([#184](https://github.com/unitaryfoundation/decoder-challenge/issues/184)).

### Held-out codes

- Each official run of a `general` entry also scores it on codes drawn at random from a public pool, `suite/held_out.json`, next to serial BP+LSD-0 on the same shots. The results are reported and never ranked ([#138](https://github.com/unitaryfoundation/decoder-challenge/issues/138)).

### Reported-only tasks

- An official run can also decode tasks that are reported and never ranked, defined in `suite/reported.json`, next to serial BP+LSD-0 on the same shots. Such a task may sample its shots from another circuit than the decoder's model describes. A failure there changes no verdict. The first two are on the `[[49,1,7]]` surface code: `erasure.49-1-7` has heralded erasures, and `uneven-rates.49-1-7` gives the decoder the ranked model for shots with higher and uneven error rates ([#183](https://github.com/unitaryfoundation/decoder-challenge/issues/183)). The third, `transversal-cnot.50-2-5`, is a logical CNOT between two distance-5 surface codes, for entries on the qLDPC track: errors spread between the codes, so it asks whether a decoder uses both together ([#182](https://github.com/unitaryfoundation/decoder-challenge/issues/182)). The fourth, `noncss-memory.108-12-6`, is a memory of Chamon's code, also for the qLDPC track: its checks mix X, Y and Z, so it cannot be split into an X and a Z problem ([#198](https://github.com/unitaryfoundation/decoder-challenge/issues/198)). Two more on that track have unequal error types: `si1000.30-4-6` has SI1000 noise, and `biased.48-4-7` favours Z errors ten to one ([#216](https://github.com/unitaryfoundation/decoder-challenge/issues/216)). `low-rate.25-1-5`, for entries on the surface track, has the ranked noise at half the ranked rate ([#217](https://github.com/unitaryfoundation/decoder-challenge/issues/217)).

## 0.1.0

Frozen on 24 December 2026 ([#211](https://github.com/unitaryfoundation/decoder-challenge/pull/211)). The tasks, budgets, caps, baselines and significance rules below no longer change under this version. Results judged before the freeze carry the version `0.1.0-draft` and stay labelled draft. [RULES.md](RULES.md) is binding where this file differs.

### Tasks

Four ranked tasks, each in both memory bases ([#2](https://github.com/unitaryfoundation/decoder-challenge/pull/2)). Budgets are what ten times serial BP+LSD-0 decodes in the nominal cap ([#30](https://github.com/unitaryfoundation/decoder-challenge/pull/30)).

| Task | Physical error rate | Shots per basis | Nominal time cap |
| --- | ---: | ---: | ---: |
| `qldpc-memory.72-12-6` | 0.004 | 530 | 9,000 s |
| `qldpc-memory.56-6-7` | 0.004 | 670 | 9,000 s |
| `qldpc-memory.48-4-7` | 0.0035 | 1,070 | 9,000 s |
| `surface-memory.49-1-7` | 0.002 | 9,400 | 9,000 s |

Each circuit and model is linted under settings chosen for its track ([#116](https://github.com/unitaryfoundation/decoder-challenge/pull/116)). That changed the lint record in `suite/tasks/MANIFEST.json`, so results from before and after it name different manifest hashes. No circuit or model changed.

### Judging

- A claimed task is decoded as 16 independent shards, each with its own seed and time cap, and tested once on the pooled counts. A task is never scored without all its shards. An unclaimed task gets one shard, and a baseline gets 16 on every task ([#125](https://github.com/unitaryfoundation/decoder-challenge/issues/125)).
- A significant record needs a relative reduction in logical failure rate of at least 5%, besides passing the tests in RULES.md. The 5% bar was provisional in the draft and is kept at the freeze.
- Each author has three attempts per task and task version, shared by both training regimes ([#30](https://github.com/unitaryfoundation/decoder-challenge/pull/30)). Draft attempts do not count.
- The time cap is ten times serial BP+LSD-0, measured in the same job on the same CPU ([#35](https://github.com/unitaryfoundation/decoder-challenge/pull/35)), from at least 300 shots per basis ([#54](https://github.com/unitaryfoundation/decoder-challenge/pull/54)).
- A claim that passes seed A always gets seed B. A run in which a planned job did not succeed stops until it is rerun, and `adjudicate` refuses to give a verdict without seed B. Before, a run that needed no rerun skipped seed B and recorded the claim as failed.
- Only a valid entry can set a record, and only on the tasks it claims ([#28](https://github.com/unitaryfoundation/decoder-challenge/pull/28)). A general record also replaces the `instance_specific` leader it beats ([#10](https://github.com/unitaryfoundation/decoder-challenge/pull/10)).
- A reigning record that does not finish is rerun once. If it still does not finish, the claim gets a fresh pair of seeds under the same attempt ([#74](https://github.com/unitaryfoundation/decoder-challenge/pull/74)).
- Every job that scores a run uses one commit of `main`, picked when the run starts. A verdict against a reigning record that has moved since is not published ([#120](https://github.com/unitaryfoundation/decoder-challenge/pull/120)).
- The single-fault gate tests what an entry declares. Every entry had to decode `[[25,1,5]]`, and nothing tested single faults on a qLDPC model. Now an `instance_specific` entry is tested on its declared tasks and on no other code, and a `general` entry on `[[25,1,5]]` and on each `qldpc-memory` task it declares, with 50 faults per group on each task model. The 98% bar is unchanged ([#161](https://github.com/unitaryfoundation/decoder-challenge/issues/161)).
- A `general` entry on `qldpc-memory` must also pass the single-fault gate on `[[30,4,6]]`, an undecomposed qLDPC model in no ranked task. This and the distance-3 surface code check are described as public out-of-suite smoke checks, not as unseen models ([#162](https://github.com/unitaryfoundation/decoder-challenge/issues/162)).
- A decoder already entered for the same task is refused ([#87](https://github.com/unitaryfoundation/decoder-challenge/pull/87)).
- The minimum detectable effect is published at two fixed discordance ratios, r = 0.3 and r = 1, not at the ratio measured between a task's two strongest baselines ([#11](https://github.com/unitaryfoundation/decoder-challenge/issues/11)).
- At the freeze, every merged draft entry is rerun on the frozen values, at no cost to its authors' attempts. The attempt ledger marks that rerun with `uses_attempt: false`, and a later rerun of the same entry counts as usual ([#109](https://github.com/unitaryfoundation/decoder-challenge/pull/109)).

### Baselines

- Pinned: serial BP+LSD-0 and serial BP+OSD-0 on every task, Relay-BP on the qLDPC tasks, and PyMatching, BeliefMatching and EBP+PyMatching on the surface task. BP+LSD-0 and BP+OSD-0 run 30 iterations, and BeliefMatching's BP runs 20.
- EBP+PyMatching, matching with weights from extrinsic belief propagation ([arXiv:2612.29412](https://arxiv.org/abs/2612.29412)), is pinned on the surface task, and its record starts there instead of at BeliefMatching. On the confirm stage's 1,320,000 held-out shots it failed 4,653 times against 6,044, 23.0% less often ([run 51318852605](https://github.com/unitaryfoundation/decoder-challenge/actions/runs/51318852605), [#21](https://github.com/unitaryfoundation/decoder-challenge/issues/21)). The draft entry `ebp-pymatching` uses the same method; its draft record was set against BeliefMatching.
- Relay-BP ([arXiv:2506.01779](https://arxiv.org/abs/2506.01779)) with `stop_nconv` 30, `gamma0` 0.1 and up to 300 relay legs is pinned on the qLDPC tasks, and their records start there instead of at BP+OSD-0. On the confirm stage's 16,000 held-out shots per task it failed 354 times against 773 on `[[72,12,6]]`, 108 against 439 on `[[56,6,7]]` and 142 against 489 on `[[48,4,7]]`: 54.2%, 75.4% and 71.0% less often ([run 51353778073](https://github.com/unitaryfoundation/decoder-challenge/actions/runs/51353778073), [#21](https://github.com/unitaryfoundation/decoder-challenge/issues/21)). Tuning stopped at that setting ([#160](https://github.com/unitaryfoundation/decoder-challenge/issues/160)), so a stronger one may still take a record.
- Before that, the qLDPC records started at BP+LSD-0 and moved to BP+OSD-0, the best baseline of the main freeze run ([#53](https://github.com/unitaryfoundation/decoder-challenge/pull/53)).
- Relay-BP and a PanDEMonium port can run in the worker image ([#37](https://github.com/unitaryfoundation/decoder-challenge/pull/37)). PanDEMonium is not pinned.
- PyMatching's two-pass correlated matching joins the baseline-strength check on the surface task ([#21](https://github.com/unitaryfoundation/decoder-challenge/issues/21)). It is not pinned: on the confirm stage's shots it beat BeliefMatching by 5.9%, but failed 22% more often than EBP+PyMatching. The strongest method is judged first, and the others have to beat it.
- Matching with weights from extrinsic belief propagation ([arXiv:2612.29412](https://arxiv.org/abs/2612.29412)) joins the check on the surface task too, so a stronger method known before the freeze is judged as a baseline first ([#21](https://github.com/unitaryfoundation/decoder-challenge/issues/21)).
- BP+OSD at order 10, with 100 iterations, and with scaling factors 0.75, 0.875 and 1.0 at order 7 join the check on the surface task. Relay-BP was tuned up to 30 solutions per shot on the qLDPC tasks, the largest value tried and the one picked ([#21](https://github.com/unitaryfoundation/decoder-challenge/issues/21)).
- The confirm stage judges a method by the three conditions of a significant record, on two halves of the held-out shots. Before, it asked for the lower end of a 95% interval to be above 5%, so a method could fail the check and still take a record. On the surface task the stage now uses every held-out shot, 1,320,000 instead of 400,000 ([#21](https://github.com/unitaryfoundation/decoder-challenge/issues/21)).

### Running a decoder

- Weights may be `.npz` or `.safetensors`, and their structure is checked ([#32](https://github.com/unitaryfoundation/decoder-challenge/pull/32)).
- The worker image can be pinned by registry digest, and each result records the image and the evaluator's commit. A run whose jobs differ in either is not published ([#117](https://github.com/unitaryfoundation/decoder-challenge/pull/117)).
- NumPy and SciPy run OpenBLAS on one thread in the worker image. The container has one CPU, but OpenBLAS started a thread for every core of the host, which slowed an entry that uses it down on a busy machine ([#192](https://github.com/unitaryfoundation/decoder-challenge/issues/192)).
- Official runs use the published worker image `ghcr.io/unitaryfoundation/decoder-challenge/worker@sha256:8e65040bf9c3acf8d5a66a4581f187b44725058d39115fdf22d87edaa644ac10`, built from `main` at the merge of [#194](https://github.com/unitaryfoundation/decoder-challenge/pull/194), which added the one-thread setting.
- Before that, they used the published worker image `ghcr.io/unitaryfoundation/decoder-challenge/worker@sha256:1d7b247cd4335a2b58b797936e1f8d006fce7cbc95137ed898f9b9eccec45290`, built from `main` at the merge of #117, instead of an image each job builds ([#121](https://github.com/unitaryfoundation/decoder-challenge/pull/121)).
- Every official run archives its arrays in a release, and a result can be recomputed from them ([#34](https://github.com/unitaryfoundation/decoder-challenge/pull/34)).
- A decoder's output must be regular files ([#72](https://github.com/unitaryfoundation/decoder-challenge/pull/72)) within fixed limits on size and number ([#88](https://github.com/unitaryfoundation/decoder-challenge/pull/88)). An output that cannot be copied out in full is refused ([#97](https://github.com/unitaryfoundation/decoder-challenge/pull/97)).
