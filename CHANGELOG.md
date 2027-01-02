# Changelog

One section per suite version, newest first. It lists what changes how a result is judged: tasks, budgets and caps, the significance rules, the pinned baselines, and the evaluator. Changes to the board's pages, the contributor tooling and the repository's own checks are left out.

A version is frozen by the commit that sets `frozen` in `suite/suite.json`, and its section here names the pull request. The `official/<id>/<run>` tags are not versions: each holds the archived arrays of one official run.

## 0.3.0, planned

Not in force. These changes apply once `version` in `suite/suite.json` is 0.3.0 or later.

### Ten new tasks

Drafts in `suite/next.json`, with the budgets and first records proposed for them. The figures can still change before the switch ([#314](https://github.com/unitaryfoundation/decoder-challenge/issues/314)).

- **In both time categories:** erasure noise on the `[[49,1,7]]` surface code, the XZZX surface code under biased noise, a transversal CNOT, SI1000 noise on `[[30,4,6]]`, and biased noise on `[[48,4,7]]`, in the X basis only.
- **In the 1x category only:** erasure noise on `[[30,4,6]]`, the non-CSS code `[[108,12,6]]`, the code `[[150,30,8]]`, and lower error rates on `[[72,12,6]]` and the `[[49,1,7]]` surface code.

### Significant records

- The effect-size bar is a 3% lower logical failure rate instead of 5%, and it applies to seeds A and B pooled only. Seed A has no bar of its own any more. With the old one, a decoder truly 5% better won at most 38% of the time at any shot budget ([#393](https://github.com/unitaryfoundation/decoder-challenge/issues/393)).
- The paired test on seed A is at family-wise α = 0.05 instead of 0.01 in each family. Seed B stays at 0.05. The guaranteed limit on the chance of a false record, per author, task and task version, rises from 3.0 × 10⁻³ to 1.5 × 10⁻² ([#290](https://github.com/unitaryfoundation/decoder-challenge/issues/290)).
- The rule follows the suite version a run starts under, also on tasks that keep version 0.2.0. Earlier results keep their rule and verdict. The result envelope records two more figures of the rule, `bar_on_seed_a` and `replication_alpha`.
- No shot budget changes. RULES.md now says which improvements the budgets can detect: on most tasks, not one of a few percent ([#334](https://github.com/unitaryfoundation/decoder-challenge/issues/334)).
- The per-basis condition and the three attempts shared by both training regimes stay as they are.

### Correctness gate

- A `general` entry on `qldpc-memory` passes the out-of-suite single-fault check on `[[36,4,6]]` instead of `[[30,4,6]]`, which has ranked tasks from this version on. The bar does not change ([#314](https://github.com/unitaryfoundation/decoder-challenge/issues/314)).
- An entry also decodes shots with two faults at once, 200 to 500 per basis on one code per track, and needs 98% right in each basis. The seed is fresh for each run and published with the result. A table that lists every single fault passes the other checks and fails this one ([#395](https://github.com/unitaryfoundation/decoder-challenge/issues/395)).

### Reported-only tasks and held-out codes

- Official runs no longer decode five reported-only tasks, because the same codes and kinds of noise are now ranked: `erasure.49-1-7`, `transversal-cnot.50-2-5`, `noncss-memory.108-12-6`, `si1000.30-4-6` and `biased.48-4-7`. Four of them have exactly the circuits of their ranked task. The non-CSS code is ranked at p = 0.0035 and was reported at 0.003. Their definitions and pinned models stay, so v0.2 results can still be re-scored. `uneven-rates.49-1-7` and `low-rate.25-1-5` go on as before ([#402](https://github.com/unitaryfoundation/decoder-challenge/issues/402)).
- Two new reported-only tasks on `[[30,4,6]]`, for entries on the qLDPC track: `uneven-known.30-4-6` and `uneven-average.30-4-6`. Both sample one circuit whose error rates differ from qubit to qubit. The decoder gets every rate in the first and only the average in the second. Each has 1,000 shots per basis and a limit of 30 minutes for the reference decoder ([#404](https://github.com/unitaryfoundation/decoder-challenge/issues/404)).
- A third new reported-only task on `[[30,4,6]]`, `outliers-average.30-4-6`. A few qubits and pairs of its circuit have far higher error rates than the rest, as on real devices, and the decoder gets only the average rate. It has 1,000 shots per basis and a limit of 30 minutes for the reference decoder ([#404](https://github.com/unitaryfoundation/decoder-challenge/issues/404)).
- Each held-out `qldpc-memory` code has a shot budget of its own, sized to its speed: 100 to 1,000 shots per basis instead of 200 for all, about 550 on average. The time limits do not change ([#296](https://github.com/unitaryfoundation/decoder-challenge/issues/296)).
- If the reference decoder does not finish on one of these, the entry gets at most one hour there instead of 10× the reference's limit, which could be five hours ([#375](https://github.com/unitaryfoundation/decoder-challenge/issues/375)).

### Tasks that do not change

- The tasks ranked in v0.2 keep their task version, 0.2.0. Their official results, records and attempt counts carry over, so an author gets no new attempts on them, and no baseline runs on them again. A decoder already measured on one is refused there as a duplicate. Only new or changed tasks start at 0.3.0 ([#394](https://github.com/unitaryfoundation/decoder-challenge/issues/394)).

### Tasks with one basis

- A ranked task can have one memory basis instead of two, for noise under which the other basis hardly ever fails. Its failure rate is over the shots of that basis, and the single-shot times take 1,000 of them. No existing task changes ([#398](https://github.com/unitaryfoundation/decoder-challenge/issues/398)).

### Task names

- One code can have more than one ranked task, such as at another rate or with other noise. The new task's name says what is different after the code, and two tasks with one name are refused. No existing name changes ([#397](https://github.com/unitaryfoundation/decoder-challenge/issues/397)).

### Task pages

- A task's card and page say what sets it apart from others on the same code: its noise, with every error rate, or the code's XZZX form. Tasks on one code link to each other. Until now every page called its noise uniform ([#400](https://github.com/unitaryfoundation/decoder-challenge/issues/400)).

### The logical-gates track

- A new track, `logical-gates`, for a logical gate between two codes. A `general` entry on it is also tested on a transversal CNOT between two distance-7 surface codes, which is in no ranked task. Its tasks have no per-round failure rate and no quop proxy, because those describe a memory ([#399](https://github.com/unitaryfoundation/decoder-challenge/issues/399)).

### Time categories

- On a 1x budget under 650 shots per basis, the calibration decodes at least 100 shots per basis instead of 300, so that a slower code fits in one job. No task of version 0.2 has so small a 1x budget, and the 10x cap does not change ([#296](https://github.com/unitaryfoundation/decoder-challenge/issues/296)).

## 0.2.0

Frozen from the start: the commit that set this version kept `frozen` ([#218](https://github.com/unitaryfoundation/decoder-challenge/issues/218)). Results judged under an earlier version keep their verdicts. [RULES.md](RULES.md) ("From v0.1 to v0.2") says what else carries over. What is not listed here is as in 0.1.0.

### Tasks

- Four more ranked tasks on the `qldpc-memory` track: `[[102,8,6]]` at p = 0.0035, `[[130,14,6]]` at 0.003, `[[90,4,9]]` at 0.0045 and `[[104,30,8]]` at 0.003. The last two are ranked in the 1x time category only. They have their budgets, caps and tuned Relay-BP baselines. The four v0.1 tasks stay ranked, in both categories, and have 1x budgets, caps and first records too ([#240](https://github.com/unitaryfoundation/decoder-challenge/issues/240), [#215](https://github.com/unitaryfoundation/decoder-challenge/issues/215)).
- A ranked 2D color code task, `[[37,1,7]]` at p = 0.003, on a new track, `color-memory`, in both time categories. A `general` entry on that track is tested on the smaller color code `[[19,1,5]]`, and one on that track only skips the checks on surface codes ([#278](https://github.com/unitaryfoundation/decoder-challenge/issues/278)). Its first records are Relay-BP at 10x and VibeLSD, an ensemble of serial BP decoders, at 1x ([#181](https://github.com/unitaryfoundation/decoder-challenge/issues/181)).
- The first records of the new tasks and of the 1x time category are in `board/leaders.json`. Those of the four v0.1 tasks keep their decoders, under the new ids `baseline-relaybp-v02` and `baseline-ebpmatching-v02` ([#218](https://github.com/unitaryfoundation/decoder-challenge/issues/218)). BP+LSD-0, BP+OSD-0 and Relay-BP are also pinned on `color-memory` ([#278](https://github.com/unitaryfoundation/decoder-challenge/issues/278)).

| Ranked name | Physical error rate | Shots per basis | Nominal time cap |
| --- | ---: | ---: | ---: |
| `qldpc-memory.72-12-6` | 0.004 | 530 | 9,000 s |
| `qldpc-memory.56-6-7` | 0.004 | 670 | 9,000 s |
| `qldpc-memory.48-4-7` | 0.0035 | 1,070 | 9,000 s |
| `surface-memory.49-1-7` | 0.002 | 9,400 | 9,000 s |
| `qldpc-memory.102-8-6` | 0.0035 | 560 | 9,000 s |
| `qldpc-memory.130-14-6` | 0.003 | 680 | 9,000 s |
| `color-memory.37-1-7` | 0.003 | 1,310 | 9,000 s |
| `qldpc-memory.72-12-6.1x` | 0.004 | 4,250 | 9,000 s |
| `qldpc-memory.56-6-7.1x` | 0.004 | 4,430 | 9,000 s |
| `qldpc-memory.48-4-7.1x` | 0.0035 | 7,000 | 9,000 s |
| `surface-memory.49-1-7.1x` | 0.002 | 60,300 | 9,000 s |
| `qldpc-memory.102-8-6.1x` | 0.0035 | 3,750 | 9,000 s |
| `qldpc-memory.130-14-6.1x` | 0.003 | 4,570 | 9,000 s |
| `qldpc-memory.90-4-9.1x` | 0.0045 | 2,130 | 9,000 s |
| `qldpc-memory.104-30-8.1x` | 0.003 | 740 | 9,000 s |
| `color-memory.37-1-7.1x` | 0.003 | 8,780 | 9,000 s |

### Judging

- The single-fault check judges its groups of 50 sampled faults together: at least 98% over all groups of the declared tasks on a track, and at least 90% in each group, instead of 98% in each. An entry on many tasks was likely to fail one small group by chance. The out-of-suite `[[30,4,6]]` check changes in the same way, on its own four groups, and the check on every fault of `[[25,1,5]]` does not ([#289](https://github.com/unitaryfoundation/decoder-challenge/issues/289)).
- A significant record must also hold up in both memory bases: on seeds A and B pooled, the entry may fail at most 5% more often than the leader in each basis, on the same shots. This applies against the reigning record and against the `instance_specific` leader, and to methods in the confirm stage of the baseline check. The ranking and the paired tests stay pooled ([#149](https://github.com/unitaryfoundation/decoder-challenge/issues/149)).

- The determinism check also covers official shots: each task's first shard on seed A decodes a random tenth of its shots again in a fresh container, and every prediction must be the same as in the scored run. A difference makes the entry not valid, and so does a second decode that crashes or does not finish twice ([#229](https://github.com/unitaryfoundation/decoder-challenge/issues/229)).
- A stronger baseline pinned on a task takes over the record only where a pinned baseline still holds it, never from a significant record ([#218](https://github.com/unitaryfoundation/decoder-challenge/issues/218)).
- On `qldpc-memory.48-4-7.1x`, Relay-BP at `relay_nconv5` has taken over the first record from `relay_n3_g035_bb` under that rule. In their official runs it failed on 1.05% of its shots against 1.26%, at 0.86 times serial BP+LSD-0's time ([#381](https://github.com/unitaryfoundation/decoder-challenge/issues/381)).
- Early stop: if an entry fails on seed A over 10% more often than the reigning record is known to, from the record's own official results, its claim on that task ends there. The record is not decoded, and the task enters the test with p = 1. An author's first three stopped claims per task and task version use no attempt, and each later one uses one. So an author can make up to six claims instead of three, and the chance of a false record per author is at most 3.0 × 10⁻³ instead of 1.5 × 10⁻³ ([#218](https://github.com/unitaryfoundation/decoder-challenge/issues/218)).
- An entry merged without claims can claim a record later, unchanged, in a new official run that its author asks for. The run draws fresh seeds and counts as an attempt like any other claim. Before, its author had to edit the decoder to enter it again ([#377](https://github.com/unitaryfoundation/decoder-challenge/issues/377)).

### Time categories

- A task can have two records: the most accurate decoder within 10× serial BP+LSD-0's time, as before, and the most accurate within 1×. The second is named `<track>.<code>.1x` and has its own shot budget, cap, reigning records and three attempts per author. A task can be ranked in one category only. In the 1x category, an entry's time over all its shards may be at most 1.05 times serial BP+LSD-0's, on seed A and on seeds A and B pooled, and a single shard is stopped at 1.5 times ([#159](https://github.com/unitaryfoundation/decoder-challenge/issues/159)).
- A decoder entered in one category can be entered later in the other, as a new entry on fresh shots ([#292](https://github.com/unitaryfoundation/decoder-challenge/issues/292)).
- Each category is a Holm–Bonferroni family of its own at family-wise α = 0.01. Results published before keep the family they were judged in ([#159](https://github.com/unitaryfoundation/decoder-challenge/issues/159)).

### Running a decoder

- Public compiled packages can be added to the worker image on request, if they meet the conditions in RULES.md. Submitted native code and custom images stay out ([#150](https://github.com/unitaryfoundation/decoder-challenge/issues/150)). A package's wheel may need glibc up to 2.36, which is what the image has ([#279](https://github.com/unitaryfoundation/decoder-challenge/issues/279)).
- The worker image adds `onnxruntime` 1.28.0, for small neural decoders on the CPU, with the two packages it needs, `flatbuffers` 26.12.11 and `protobuf` 7.37.1. No package already in the image changes version ([#214](https://github.com/unitaryfoundation/decoder-challenge/issues/214)).
- Official runs use the published worker image, as they already did under 0.1.0 from 29 December 2026: `ghcr.io/unitaryfoundation/decoder-challenge/worker@sha256:6361a6814e6b925e5d0a5f8e957f43e26b0e0dfc73b303888694cd7fd4685a60`. It was built from `main` at the merge of [#304](https://github.com/unitaryfoundation/decoder-challenge/pull/304) and is the first one with `onnxruntime`.
- An entry that is itself the reigning record of a task it does not claim, as a baseline can be, is decoded once there, and that decode is also the reigning record's row ([#259](https://github.com/unitaryfoundation/decoder-challenge/issues/259)).
- `/tmp` in the container holds 256 MB instead of 64 MB. It still counts towards the 4,096 MB of memory ([#295](https://github.com/unitaryfoundation/decoder-challenge/issues/295)).
- Several baselines that claim nothing can run together on one set of fresh shots. Claims keep a run and shots of their own ([#259](https://github.com/unitaryfoundation/decoder-challenge/issues/259)).
- On a task an entry does not claim, the reigning record is not decoded. No verdict reads that decode. The entry's page shows the record's rate from its own run and says that the shots differ ([#218](https://github.com/unitaryfoundation/decoder-challenge/issues/218)).
- A baseline that neither claims the task nor holds its reigning record is decoded on 4 shards instead of 16, in both the 10x and 1x time categories ([#218](https://github.com/unitaryfoundation/decoder-challenge/issues/218), [#265](https://github.com/unitaryfoundation/decoder-challenge/issues/265)).
- A new entry must declare version 0.2 in `challenge_version` and in its task ids. An entry that already has an official result keeps its version and can be run again unchanged ([#218](https://github.com/unitaryfoundation/decoder-challenge/issues/218)).

### Single-shot times

- Each official run also times the entry one shot at a time, on up to 1,000 shots per task, and reports the median, 95th and 99th percentiles and maximum. The times are self-reported and never ranked. The pass runs in its own container, after the task's result is written ([#184](https://github.com/unitaryfoundation/decoder-challenge/issues/184)).

### Held-out codes

- Each official run of a `general` entry also scores it on codes drawn at random from a public pool, `suite/held_out.json`, next to serial BP+LSD-0 on the same shots. The results are reported and never ranked ([#138](https://github.com/unitaryfoundation/decoder-challenge/issues/138)).
- If a held-out job is lost, the run is still judged and published, and the entry's page shows the gap. Before 30 December 2026, the run stopped there until the job was rerun. No published result is affected ([#331](https://github.com/unitaryfoundation/decoder-challenge/issues/331)).
- From January 2027, a run's result is published without waiting for its held-out codes and reported-only tasks. Those follow in a file of their own, `board/extras/<id>.json`, and the entry's page shows them as not published until then. What is decoded and how it is judged do not change, and published results stay as they are ([#375](https://github.com/unitaryfoundation/decoder-challenge/issues/375)).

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
- Since 29 December 2026, official runs use the published worker image `ghcr.io/unitaryfoundation/decoder-challenge/worker@sha256:6361a6814e6b925e5d0a5f8e957f43e26b0e0dfc73b303888694cd7fd4685a60`. It adds the packages of version 0.2 and changes none of the versions already there.
- Until 28 December 2026, official runs used the published worker image `ghcr.io/unitaryfoundation/decoder-challenge/worker@sha256:8e65040bf9c3acf8d5a66a4581f187b44725058d39115fdf22d87edaa644ac10`, built from `main` at the merge of [#194](https://github.com/unitaryfoundation/decoder-challenge/pull/194), which added the one-thread setting.
- Before that, they used the published worker image `ghcr.io/unitaryfoundation/decoder-challenge/worker@sha256:1d7b247cd4335a2b58b797936e1f8d006fce7cbc95137ed898f9b9eccec45290`, built from `main` at the merge of #117, instead of an image each job builds ([#121](https://github.com/unitaryfoundation/decoder-challenge/pull/121)).
- Every official run archives its arrays in a release, and a result can be recomputed from them ([#34](https://github.com/unitaryfoundation/decoder-challenge/pull/34)).
- A decoder's output must be regular files ([#72](https://github.com/unitaryfoundation/decoder-challenge/pull/72)) within fixed limits on size and number ([#88](https://github.com/unitaryfoundation/decoder-challenge/pull/88)). An output that cannot be copied out in full is refused ([#97](https://github.com/unitaryfoundation/decoder-challenge/pull/97)).
