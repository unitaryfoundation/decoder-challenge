# Tracks and tasks

Two tracks group the v0.1 tasks, and a correctness gate checks every entry before any task is scored. A track is a grouping, never a ranking: each task has its own reigning record in each training regime, and no figure is summed over a track.

[`suite/suite.json`](suite/suite.json) defines the tasks and [`suite/tasks/MANIFEST.json`](suite/tasks/MANIFEST.json) pins every circuit and model by SHA-256; both are binding. [`RULES.md`](RULES.md) says how a task is run and ranked. **Status: frozen.** The suite (`0.1.0`) is in force, and the tasks, budgets, caps and baselines below no longer change.

## The tracks

- **`qldpc-memory`:** curated qLDPC codes under circuit-level noise, the flagship ranked track. Three tasks.
- **`surface-memory`:** the `[[49,1,7]]` rotated surface code, a ranked reference. Its initial reigning record is EBP+PyMatching, which failed 23.0% less often than BeliefMatching on 1,320,000 held-out shots ([Baselines](#baselines)). It is one of the 4 ranked tasks of the significance test, and its role in `suite/suite.json` is `reference`.

A submission names one track in `track_id`, or `all`, and lists its tasks in `task_ids`.

## The tasks

Every task is a memory experiment run in the X and the Z memory basis, with the shots split equally between them. The ranked number, the block logical failure rate (LFR), pools the two bases.

| Task | Code | Circuit | p | Rounds | Detectors | Observables | Mechanisms (X / Z) |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: |
| `qldpc-memory.72-12-6` | `[[72,12,6]]` bivariate bicycle | unflagged syndrome circuit | 0.004 | 6 | 432 | 12 | 16,200 / 16,164 |
| `qldpc-memory.56-6-7` | `[[56,6,7]]` two-block group-algebra (coset) | unflagged syndrome circuit | 0.004 | 7 | 392 | 6 | 14,784 / 14,784 |
| `qldpc-memory.48-4-7` | `[[48,4,7]]` generalized bicycle | one-flag syndrome circuit | 0.0035 | 7 | 672 | 4 | 12,000 / 12,000 |
| `surface-memory.49-1-7` | `[[49,1,7]]` rotated surface code | decomposed model | 0.002 | 7 | 336 | 1 | 6,091 / 6,090 |

The detector and observable counts are the same in both bases. A task's model for one basis has the id `<task>-<basis>-p<p>`, for example `qldpc-memory.72-12-6-z-p0.004`.

### Circuits and noise

Every circuit is `circuits/<code>/memory_<basis>.stim` from [`unitaryfoundation/qldpc-challenge`](https://github.com/unitaryfoundation/qldpc-challenge) at the commit pinned in `suite/suite.json`. The round count equals the code distance.

The noise is that board's uniform circuit-level recipe: `X_ERROR`, `Z_ERROR`, `DEPOLARIZE1`, `DEPOLARIZE2` and measurement flips, all at one rate. The board commits its circuits at p = 0.001, and [`suite/build.py`](suite/build.py) substitutes the task's p for that rate on every channel. It refuses a circuit with any other noise channel or rate.

The surface-code models have their errors decomposed into edges, so matching decoders can read them. The qLDPC models are not decomposed. Each built circuit and model must pass `emlint` with no errors or warnings, and the manifest records the settings and every check's outcome.

`emlint` runs under one profile per track, set in [`suite/build.py`](suite/build.py). Surface-code files use `graphlike`, which also checks that every edge touches at most two detectors, as matching decoders need, and the circuit is checked through the same decomposed model that ships. qLDPC files use `strict-dem`: `emlint` has no profile for hypergraph decoders, and `graphlike` warns on any error that touches more than two detectors, which most qLDPC errors do. The default checks a profile leaves out run beside it, except the one on how long an error spans in time, which needs detector coordinates these circuits do not carry. `emlint` is also told the number of observables and of redundant detectors the code implies, so a missing observable or a repeated detector fails the build. The first is a minimum: `emlint` accepts more observables than it is told, unless one is a combination of the others. `emlint` does not promise its circuit checks stable between releases, so the manifest keeps their outcomes apart, under `emlint_provisional`, and compares them only under the pinned `emlint` version; a warning or error from one still fails the build.

### Budgets and caps

| Task | Shots per basis | Nominal time cap |
| --- | ---: | ---: |
| `qldpc-memory.72-12-6` | 530 | 9,000 s |
| `qldpc-memory.56-6-7` | 670 | 9,000 s |
| `qldpc-memory.48-4-7` | 1,070 | 9,000 s |
| `surface-memory.49-1-7` | 9,400 | 9,000 s |

A claimed task is decoded as 16 shards of this budget, pooled before the test, and so is every task of a baseline; an unclaimed task gets one ([`RULES.md`](RULES.md), "How it runs").

The cap covers compile and decode for both bases of one shard. Each official job calibrates it on its own runner, as 10× the wall-clock of serial BP+LSD-0 on the task's shot budget, held to at most 1.5× the nominal cap. The shot budgets are what 10× serial BP+LSD-0 decodes in 9,000 s on the median runner of the freeze timing. The decoder runs on one CPU with 4,096 MB of memory and no network. [`RULES.md`](RULES.md), "How it runs" and "Shot budgets", gives the details. "Shot budgets" there also gives the minimum detectable effect of each task.

From v0.2, a task can also have a second record, for decoders within 1× serial BP+LSD-0's time. It has a shot budget and a nominal cap of its own, and its name ends in `.1x` ([`RULES.md`](RULES.md), "Time categories"). No v0.1 task has one.

## The correctness gate

These models are never ranked. They decide whether an entry is valid.

| Check | Model | What it asks |
| --- | --- | --- |
| Single faults | `[[25,1,5]]` rotated surface code at p = 0.001, 5 rounds, both bases (`surface-memory.25-1-5-x-p0.001`, `surface-memory.25-1-5-z-p0.001`; 120 detectors, 1 observable; 1,970 / 1,967 mechanisms in X / Z, one single-fault shot each) | At least 98% of single faults decoded correctly in each of two groups, faults that flip no observable and faults that flip one, in both bases; an empty syndrome decodes to no flip. |
| Single faults on the declared tasks | the models of each declared `qldpc-memory` task for a `general` entry, and of each declared task for an `instance_specific` one; 50 faults per group and basis, drawn once with a public seed | The same 98% in each group and basis. An `instance_specific` entry gets this row instead of the one above: it is never asked to decode a code outside its declared tasks. |
| Smoke | 20 shots of `qldpc-memory.72-12-6-z-p0.004`, or of `surface-memory.49-1-7-z-p0.002` for an entry on the surface track only; an `instance_specific` entry that declares neither gets its first declared task | Correctly shaped output, the same output on the same shots, and permuted predictions when the shots are permuted. |
| Out-of-suite surface code | a distance-3 unrotated surface code memory at p = 0.003, which no task contains | For a `general` entry only: fewer failures than the all-zeros decoder. |
| Out-of-suite qLDPC code | `[[30,4,6]]` twisted-torus bivariate bicycle code at p = 0.003, 6 rounds, both bases, not decomposed (`qldpc-memory.30-4-6-x-p0.003`, `qldpc-memory.30-4-6-z-p0.003`; 360 detectors, 4 observables; 7,740 / 7,740 mechanisms in X / Z), which no ranked task contains | For a `general` entry on `qldpc-memory` only: the same 98% on 50 faults per group and basis. |

[`evaluator/evaluate.py`](evaluator/evaluate.py) runs them in its `checks` command. The out-of-suite models and their shots are public, so passing shows that a decoder reads the model it is given, not that it works well on unseen codes.

## Training regimes

Every submission declares one of two regimes, and each `(task, regime)` has its own reigning record:

- **`general`:** the decoder works from the detector error model alone. It must also pass the public out-of-suite smoke checks above. From v0.2, official runs also score it on codes drawn from a public held-out pool, and report the results without ranking them ([`RULES.md`](RULES.md), "Held-out codes").
- **`instance_specific`:** the decoder was tuned or trained on these tasks.

A `general` significant record also replaces the `instance_specific` leader on that task if it passes the same test against that leader. An `instance_specific` record never replaces the `general` leader.

## Baselines

The pinned baselines are in [`baselines/baselines.py`](baselines/baselines.py), and their settings are recorded under `baselines` in `suite/suite.json`. Each is also an ordinary entry, `submissions/baseline-<name>/`, added in a pull request of its own.

| Baseline | Settings | Tasks |
| --- | --- | --- |
| BP+LSD-0 (`bplsd0`) | serial min-sum BP, scaling 0.625, LSD order 0, priors from the model | all four |
| BP+OSD-0 (`bposd0`) | serial min-sum BP, scaling 0.625, OSD order 0, priors from the model | all four |
| PyMatching (`pymatching`) | PyMatching 2 on the decomposed model | `surface-memory.49-1-7` |
| BeliefMatching (`beliefmatching`) | BeliefMatching, 20 BP iterations | `surface-memory.49-1-7` |
| EBP+PyMatching (`ebpmatching`) | PyMatching with extrinsic BP weights, 20 BP iterations, damping 0.5 | `surface-memory.49-1-7` |
| Relay-BP (`relaybp`) | Relay-BP, stop_nconv 30, gamma0 0.1, 80 pre-iterations, then up to 300 relay legs of 60 iterations | `qldpc-memory.72-12-6` `qldpc-memory.56-6-7` `qldpc-memory.48-4-7` |

The BP iteration count is 30. Serial BP+LSD-0 also sets each job's time cap.

Each task's reigning record starts as its best pinned baseline. Their failure rates, both bases pooled, are recorded in [`freeze/main_run.json`](freeze/main_run.json). They come from the confirm runs that pinned those baselines, on held-out shots of the main freeze run (`max_iter` 30). On the qLDPC tasks that is run [51353778073](https://github.com/unitaryfoundation/decoder-challenge/actions/runs/51353778073), with 16,000 shots per task. There Relay-BP failed 54.2%, 75.4% and 71.0% less often than BP+OSD-0, the best baseline until then, on `[[72,12,6]]`, `[[56,6,7]]` and `[[48,4,7]]`. On the surface task it is run [51318852605](https://github.com/unitaryfoundation/decoder-challenge/actions/runs/51318852605), which pinned EBP+PyMatching on 1,320,000 held-out shots of the main run. There it failed 23.0% less often than BeliefMatching, the best baseline until then (0.46%). [`board/leaders.json`](board/leaders.json) names the initial leaders:

| Task | Best baseline | LFR |
| --- | --- | ---: |
| `qldpc-memory.72-12-6` | Relay-BP | 2.21% |
| `qldpc-memory.56-6-7` | Relay-BP | 0.68% |
| `qldpc-memory.48-4-7` | Relay-BP | 0.89% |
| `surface-memory.49-1-7` | EBP+PyMatching | 0.35% |

The board's task tables put the reigning record first, then any earlier records, newest first. The other valid entries follow under a "Not ranked" line, by LFR.

Before the freeze, the freeze measurements checked retuned baselines, Relay-BP, PanDEMonium and (on the surface task) correlated matching and matching with extrinsic BP weights against the 5% significance bar within the cap, and pinned the strongest method that cleared it ([`RULES.md`](RULES.md), "Baselines").

## Out of scope for v0.1

Biased, SI1000 and erasure noise, held-out codes, and larger codes are not in v0.1. Held-out codes are scored from v0.2. From then on, tasks with other noise, circuits that are not memories, or shots from another model than the decoder's can also be reported without being ranked ([`RULES.md`](RULES.md), "Reported-only tasks"). They belong to no ranked task list. The ones defined so far are below.

## New ranked tasks, from v0.2

Not in force before v0.2 ([#215](https://github.com/unitaryfoundation/decoder-challenge/issues/215)). [`suite/next.json`](suite/next.json) defines five more tasks on the `qldpc-memory` track, and [`suite/NEXT_MANIFEST.json`](suite/NEXT_MANIFEST.json) pins their circuits and models. The circuits of the first four are read from the same commit as the v0.1 tasks', and [`suite/color_code.py`](suite/color_code.py) generates those of the color code. All have the same noise and pass the same `emlint` checks. The four v0.1 tasks stay ranked.

| Task | Code | p | Rounds | Detectors | Observables | Mechanisms (X / Z) | Time categories |
| --- | --- | ---: | ---: | ---: | ---: | ---: | --- |
| `qldpc-memory.102-8-6` | `[[102,8,6]]` planar code with open boundaries | 0.0035 | 6 | 996 | 8 | 20,551 / 20,536 | 1x and 10x |
| `qldpc-memory.130-14-6` | `[[130,14,6]]` lifted-product code | 0.003 | 6 | 720 | 14 | 20,270 / 20,190 | 1x and 10x |
| `qldpc-memory.90-4-9` | `[[90,4,9]]` code with weight-5 checks | 0.004 | 9 | 1,620 | 4 | 30,420 / 30,150 | 1x only |
| `qldpc-memory.104-30-8` | `[[104,30,8]]` pair-partition code with weight-8 checks | 0.003 | 8 | 2,496 | 30 | 49,738 / 49,738 | 1x only |
| `qldpc-memory.37-1-7` | `[[37,1,7]]` triangular 2D color code, superdense syndrome circuit | 0.003 | 7 | 252 | 1 | 9,941 / 9,143 | 1x and 10x |

A time category holds an entry to about 1 or to 10 times the time of serial BP+LSD-0 ([#159](https://github.com/unitaryfoundation/decoder-challenge/issues/159)). `[[90,4,9]]` is ranked at 1x only because its best 10x baseline fails on about 0.5% of shots, too few for a new decoder to show an improvement. The shot budgets of the first four codes come from timings in the worker container, and their starting baselines from a tuning run ([`scouting/v02/RANKED.md`](scouting/v02/RANKED.md)). Those of the color code are still drafts ([`scouting/v02/COLOR.md`](scouting/v02/COLOR.md), [#181](https://github.com/unitaryfoundation/decoder-challenge/issues/181)).

The color code is on this track because its model has errors that flip three or more detectors. It is not decomposed, so the BP baselines can read it and the matching ones of the surface track cannot. Its detectors carry coordinates (x, y, round, color and basis), for decoders that use the color structure.

## Reported-only tasks, from v0.2

Not in force before v0.2, and never ranked ([`suite/reported.json`](suite/reported.json)). All but `biased.48-4-7` run in both bases. The first three use rotated surface codes and models with decomposed errors, for entries on the surface track. Entries on the qLDPC track decode the other four, whose models are not decomposed. `transversal-cnot.50-2-5` is a logical gate between two codes, not a memory, and `noncss-memory.108-12-6` is a memory of a code that is not CSS.

| Task | Shots come from | The decoder gets | Shots per basis |
| --- | --- | --- | ---: |
| `erasure.49-1-7` | heralded erasure and Pauli noise, p = 0.02 | the model of that circuit | 1,000 |
| `uneven-rates.49-1-7` | the ranked noise at a mean p of 0.003, uneven between qubits | the ranked task's model, p = 0.002 | 3,000 |
| `low-rate.25-1-5` | the ranked noise, p = 0.001 | the model of that circuit | 35,000 |
| `transversal-cnot.50-2-5` | the ranked noise, p = 0.003 | the model of that circuit | 1,000 |
| `noncss-memory.108-12-6` | the ranked noise, p = 0.003 | the model of that circuit | 200 |
| `si1000.30-4-6` | SI1000 noise, p = 0.0025 | the model of that circuit | 450 |
| `biased.48-4-7` | noise that favours Z errors ten to one, p = 0.003 | the model of that circuit | 900, X basis only |

- **`erasure.49-1-7`.** Each two-qubit gate is followed by an erasure of each of its qubits with probability 0.9p and by two-qubit depolarizing noise with probability 0.1p. Resets and measurements flip with probability p, unheralded, and idle qubits have no noise. Each erasure sets a flag, which the decoder sees as a detector: 2,352 flags after the circuit's own 336 detectors. A decoder that ignores them loses most of the advantage.
- **`uneven-rates.49-1-7`.** Every channel keeps its place, and its rate is 0.003 times a fixed log-normal factor (mean 1, sigma 1) of its own qubit or pair of qubits. About two thirds of the factors lie between 0.2 and 1.6. The decoder gets, byte for byte, the model of `surface-memory.49-1-7`, so an `instance_specific` entry that declares that task decodes this one too.
- **`low-rate.25-1-5`.** The ranked noise at half the ranked surface rate. It uses the distance-5 code because the ranked codes hardly fail at lower rates: in the shots the reference decodes within its limit, it would fail too rarely to compare decoders. With about 100 failures, the task can show a difference of about a third or more between two decoders, not a small one.
- **`transversal-cnot.50-2-5`.** A logical CNOT between two distance-5 rotated surface codes, the control and the target: one physical CX from each data qubit of the first to the same one of the second. There are 5 rounds of syndrome extraction before it and 5 after, each as in the ranked surface circuits, and the noise is the ranked one. This is the setting of Sahay et al. ([arXiv:2408.01393](https://arxiv.org/abs/2408.01393)), with d rounds on each side of the gate. [`suite/transversal_cnot.py`](suite/transversal_cnot.py) generates the circuits.
  - **What it measures.** The Z circuit starts in |00⟩ and reads both logical Zs. The X circuit starts in |++⟩ and reads both logical Xs. A shot fails if either is wrong. The gate copies X errors from control to target and Z errors from target to control, so the target is the harder one in the Z circuit and the control in the X circuit.
  - **Detectors.** The gate turns some checks of one code into a product with the other's, and their first detector after it compares outcomes of both, as in Cain et al. ([arXiv:2403.03272](https://arxiv.org/abs/2403.03272)). A measurement error just before the gate then flips three detectors over the two codes. No edges of the model add up to that, so matching decoders cannot use such errors: BeliefMatching and EBP + PyMatching refuse the model, and PyMatching ignores every error with more than two detectors.
  - **Distance.** The circuit distance is 5 in both bases, by an exact search in [`tests/test_transversal_cnot.py`](tests/test_transversal_cnot.py).
- **`noncss-memory.108-12-6`.** A memory of Chamon's code ([arXiv:1006.4871](https://arxiv.org/abs/1006.4871)) on a 6 × 6 × 6 torus. Every check has weight 6: X on two qubits, Y on two and Z on two. The code is not CSS in any choice of basis for each qubit. The circuits have 6 rounds, one ancilla per check and the ranked noise, preparation and readout included. [`suite/chamon.py`](suite/chamon.py) generates them.
  - **What it measures.** All data qubits are prepared and measured in X, or all in Z, and a shot fails if any of the 12 logical operators read out is wrong. It asks what a decoder loses if it relies on a CSS code's split into X and Z checks. Given the information of one type alone, serial BP+LSD-0 failed on 112 of 200 shots, against 9 with every check. On `[[72,12,6]]`, at p = 0.004, it was 17 against 3.
  - **Detectors.** The preparation fixes products of 6 or 9 checks, not single ones, so the first and last detectors are such products. In between, each check has a detector per round. 12 of the 612 detectors are combinations of others.
  - **Distance.** The circuit distance is 6 in both bases, by an exact search ([`scouting/noncss/REPORT.md`](scouting/noncss/REPORT.md)).
  - **What it cannot show.** Serial BP+LSD-0 fails on about 4% of shots, or about 16 of the 400. That pins a failure rate to about plus or minus 2 points, and two decoders less than about 3 points apart cannot be told apart reliably. A better decoder than the reference will rarely stand out here. A much worse one will.
  - **Time.** The reference decoder should need 270 to 450 s of its 600 s on an official runner. This is an estimate, scaled from laptop timings ([`scouting/noncss/REPORT.md`](scouting/noncss/REPORT.md)).
- **`si1000.30-4-6`.** SI1000 ([arXiv:2108.10457](https://arxiv.org/abs/2108.10457)) models superconducting hardware. With p the error rate of a two-qubit gate, a reset fails with probability 2p and a measurement with 5p, a one-qubit gate or an idle step has error p/10, and a qubit that waits while others are measured or reset has a further 2p. The circuit keeps its own gates and is not recompiled to SI1000's.
- **`biased.48-4-7`.** On gates and idle qubits, Z errors (Z, or IZ, ZI and ZZ after a two-qubit gate) are together ten times as likely as all others. Resets and measurements flip with probability p. Only the X memory runs, because Z errors break it: in pilots, the Z memory did not fail once.
