# Decoder Challenge rules, v0.1

**Status: frozen.** Version 0.1.0 of the suite is in force. Its tasks, shot budgets, caps, baselines and significance rules no longer change: a later change becomes a new task version, listed in [`CHANGELOG.md`](CHANGELOG.md). A result labelled `draft` was judged before the freeze, under version `0.1.0-draft`. It stays on the board as history, and a draft significant record never replaces a reigning record. Draft attempts do not count toward the attempt cap. The maintainers rerun every draft entry merged before the freeze under version 0.1.0, at no cost to its authors' attempts.

## Tasks

Every circuit is a memory experiment from [`unitaryfoundation/qldpc-challenge`](https://github.com/unitaryfoundation/qldpc-challenge), read at the commit pinned in [`suite/suite.json`](suite/suite.json), with as many rounds as the code distance. Its noise is the board's uniform circuit-level recipe, rescaled to the task's physical error rate. Each built circuit, and the detector error model shipped with it, must pass [`emlint`](https://pypi.org/project/emlint/) with no errors or warnings. [`suite/tasks/MANIFEST.json`](suite/tasks/MANIFEST.json) pins the SHA-256 of every upstream file, built circuit and detector error model, the emlint version, the emlint profile and options used for each task, and the outcome of every emlint check on each circuit and model. emlint's full reports are published with each suite build.

| Track | Role | Tasks |
| --- | --- | --- |
| `qldpc-memory` | ranked | `[[72,12,6]]` bivariate bicycle at p = 0.004; `[[56,6,7]]` two-block group-algebra code at p = 0.004; `[[48,4,7]]` generalized bicycle with one flag at p = 0.0035 |
| `surface-memory` | ranked, reference | rotated surface code `[[49,1,7]]` at p = 0.002 |
| correctness gate | not ranked | single-fault checks on `[[25,1,5]]`, `[[30,4,6]]` and the declared tasks, and a 20-shot `[[72,12,6]]` smoke check |

Surface-code models have their errors decomposed into edges, so matching decoders apply. qLDPC models are not decomposed.

**Both memory bases.** Every task runs in the X and the Z memory basis, with the shots split equally between them. The ranked number pools the two bases, and the board also shows each basis's rate. Pooling protects pooled accuracy only. In v0.1 an entry can be a significant record while worse than the leader in one basis, and the per-basis rates make that visible. From v0.2 a record must also hold up in each basis ("Significant records", below).

## What a submission is

A directory `submissions/<id>/` with:

- a pure-Python module exposing a [`sinter.Decoder`](https://github.com/quantumlib/Stim/tree/main/glue/sample), which implements `compile_decoder_for_dem`. Helper modules may sit beside it. Each module is at most 1 MB, and all of them together at most 2 MB;
- optional weights of at most 10 MB in total, as `.npz` or `.safetensors` (no pickles, no binaries). The PR checks read each file's structure: arrays must have a plain numeric or bool dtype, and an `.npz` may decompress to at most 200 MB. Weight files hold parameters and lookup tables only: a serialized model or program, such as an ONNX file, is not allowed, even stored as a numeric array, and the network that uses the weights must be readable in the entry's Python. Quantized weights in integer arrays are fine;
- `submission.json`, which names the decoder, its authors and its training regime (below).

The decoder runs in one pinned image, built from [`container/`](container/). The image holds Python 3.12 and hash-locked `stim`, `sinter`, `pymatching`, `ldpc`, `beliefmatching`, `numpy`, `scipy`, `networkx`, `numba`, `safetensors` and `relay-bp`. When [`suite/suite.json`](suite/suite.json) pins a published build of it, official runs pull that exact digest and record it in the result. Custom images, native builds and GPUs are out of scope for v0.1.

**Compiled packages.** Submitted native code and custom images stay out in v0.2 too. From v0.2, a method that needs compiled code can use a public package added to the shared image, as `relay-bp` was. Anyone can ask for one with the [package request form](https://github.com/unitaryfoundation/decoder-challenge/issues/new?template=5-package-request.yml), before or after v0.2 starts. An entry that uses one runs under the same CPU, time cap and ranking as every other. A package needs:

- a public release on PyPI, with a wheel for the image's Python and platform (CPython 3.12, x86-64 Linux, glibc 2.28 or older), so that it can be hash-locked with everything it depends on. The image never builds a package from source;
- a licence that allows this use: running it in official runs and redistributing it in the public image;
- public, readable source for that exact release;
- to run on one CPU, with no GPU and no network;
- to leave every package already in the image at its pinned version.

A maintainer who neither asked for the package nor wrote it decides, and records the answer and its reasons on the request. [`CONTRIBUTING.md`](CONTRIBUTING.md) ("Adding a package to the worker image") lists what they check. A new image must not change the results already on the board. An image that only adds packages, and gives the same per-shot failures as before for the reigning records and the pinned baselines, keeps the suite version. Any other change to the image needs a new suite version, except while the suite is a draft: until the freeze, a change that gives those same per-shot failures keeps the draft version.

**Training regime.** Every submission declares `general` (it works from the detector error model alone) or `instance_specific` (it was tuned or trained on these tasks). The two are labelled and ranked separately. v0.1 checks the declaration with a code review and small public out-of-suite smoke checks ("Valid entries", below), and makes no other claim about generalization. From v0.2, official runs also score `general` entries on held-out codes ("Held-out codes", below).

## How it runs

The evaluator is trusted and never imports a submission. For each task it samples fresh shots from the pinned circuit, keeps the logical observables to itself, and starts **one container per task**. The container gets both bases' models and detection events:

```text
/inputs/x.dem  /inputs/x_dets.npy  /inputs/z.dem  /inputs/z_dets.npy
```

It writes its predictions and its own timings:

```text
/out/x_pred.npy  /out/z_pred.npy  /out/meta.json
```

The arrays follow Sinter's compiled-decoder layout. They are `uint8`, bit-packed little-endian along the last axis, with every padding bit zero. Detection events have shape `(shots, ceil(detectors / 8))` and predictions `(shots, ceil(observables / 8))`. This holds for zero shots and for empty syndromes too. The harness ([`runner/worker.py`](runner/worker.py)) calls `compile_decoder_for_dem` once per basis, then `decode_shots_bit_packed` once. The evaluator loads `/out` with `allow_pickle=False` and refuses any other file, dtype, shape or set padding bit.

**The container** ([`runner/sandbox.py`](runner/sandbox.py)):

- **Isolation:** no network; a read-only root; `/out` is the only writable mount, plus a small `/tmp`.
- **Privileges:** the unprivileged user 65534, no capabilities, no privilege escalation.
- **Limits:** one CPU, a memory limit with no swap, a process limit and a file-size limit.
- **Process namespace:** its own, so the evaluator's processes are invisible inside it.

The go/no-go check ([`runner/gonogo.py`](runner/gonogo.py)) runs a suite of hostile decoders against it on every pull request.

**Runner.** Official runs use GitHub Actions' `ubuntu-24.04` image, never `ubuntu-latest`, with one container at a time. The envelope records the CPU model, since one image label covers several.

**What a result is bound to.** The official run evaluates `submissions/<id>/` as it stands at one pinned commit of the pull request. Its result envelope, under `board/results/`, records that commit and a SHA-256 digest of the directory ([`verify/check_result_bindings.py`](verify/check_result_bindings.py) defines it). The same check runs on every pull request and on every push to `main`. It refuses a merged `submissions/<id>/` whose digest differs from the recorded one, and a reigning record whose directory or bound result is missing. A results pull request that moves a reigning record also re-pins `board/leaders.json` in `verify/validator_manifest.json`, and maintainers review that manifest change with the result. **Merge order:** when a run moves a reigning record, merge the submission's pull request, unchanged since the evaluated commit, *before* the results pull request. The results pull request points the record at `submissions/<id>/`, and without that directory on `main` the check fails and later official runs cannot load the record. A result that moves no record may merge in either order.

**Shards.** A claimed task is decoded as 16 independent shards (`shards` in [`suite/suite.json`](suite/suite.json)), each in jobs of its own. A shard draws a fresh seed, samples the task's shot budget in both bases, calibrates its own time cap and decodes, so everything below about a job and its cap applies to each shard. The reigning record decodes the same shards' shots. From v0.2 it is not decoded a second time where the entry is itself the reigning record of a task it does not claim, as a baseline can be: its one decode, or its DNF rerun, gives both rows, and the result says so. From v0.2, several baselines that claim nothing can also run together: they decode the same fresh shots, and each reigning record is decoded once for all of them, in the result of one of them. A claim always gets shots of its own. A claim gets 16 new shards on seed B if it gets that far. The significance rule runs once, on the counts pooled over the shards: nothing is tested part-way. A shard that does not finish is rerun once on the same inputs on a fresh runner; if it fails again, the task is DNF, and partial results are never scored. A task the entry does not claim is not tested for a record and gets one shard. A baseline gets all 16 on every task. A result records every shard's seeds, hashes, cap, CPU and time; the cap, CPU and time it shows for a task are those of the shard closest to its cap. An official run decodes a stage's shards at most 20 at once, so a claim on three tasks (48 shards) runs in three waves.

**Time cap.** Each task has a hard wall-clock cap covering compile and decode for both bases. It is 10× the wall-clock of serial BP+LSD-0 on the task's shot budget, **measured in the same job, on the same CPU, as the decoders it caps**. Runners under one image label use several CPU models, which differ in speed by up to about 1.8× on the same work. A cap fixed in seconds would let the same entry finish on a fast runner and be DNF on a slow one. So before it decodes, every official job runs serial BP+LSD-0 on the first tenth of each basis's shots (at least 300, or the whole budget if it is smaller). It splits that run's wall-clock into the fixed cost (container start and imports), compile time and decode time per shot, and sets the cap to 10× the predicted wall-clock for the full budget ([`evaluator/evaluate.py`](evaluator/evaluate.py), `calibrate_cap`). The calibration decode is itself held to 1.5× the nominal serial time (a tenth of the nominal cap, so 1,350 s at 9,000 s), and a baseline that reports a zero or negative decode time stops the job as an evaluator error. The calibration is a sample of per-shot times, so the cap carries sampling noise: at 300 shots per basis its relative standard deviation is under 2% on the qLDPC tasks. An entry near 10× serial BP+LSD-0 can therefore be DNF on one runner and finish on another; one at 9× or less is clear of it. The claimant decodes in a job of its own. The reigning record decodes the same shots in another job, and so does the instance_specific leader where it is a different entry. A DNF rerun gets a job of its own too. Each of these jobs calibrates on its own runner, so each decoder is held to 10× serial BP+LSD-0 on the CPU it ran on, and no job holds two decoders near the cap. The result records each decoder's cap and CPU model and the calibration, and the entry page shows them. A hosted job lasts at most 6 hours, and holds the calibration, one decoder, the image build and the sampling. So the calibrated cap is held to at most 1.5× the task's nominal cap in [`suite/suite.json`](suite/suite.json). A run where that bound applies is flagged in its result. The nominal cap is 9,000 s per task at `max_iter` 30. The shot budgets are what 10× serial BP+LSD-0 decodes in that time on the median runner measured in the freeze timing: 9,400 shots per basis on `[[49,1,7]]`, 530 on `[[72,12,6]]`, 670 on `[[56,6,7]]` and 1,070 on `[[48,4,7]]`. A run that does not decode every shot within the cap is **DNF**, and no partial run is ever scored. A DNF becomes final only after one rerun on the same inputs on a fresh runner, under that runner's own calibrated cap. This holds for the claimant on every task, and for the reigning record on every claimed task, on seed A and on seed B; a rerun that finishes replaces the DNF decode.

## Time categories

From v0.2, a task can have two records, one per time category ([issue #159](https://github.com/unitaryfoundation/decoder-challenge/issues/159)):

- **10x:** the most accurate decoder within 10× serial BP+LSD-0's time. This is the only category of v0.1, and its cap does not change.
- **1x:** the most accurate decoder within serial BP+LSD-0's own time.

A task in the 10x category keeps its name, such as `qldpc-memory.72-12-6`. In the 1x category it is named `qldpc-memory.72-12-6.1x`. An entry enters and claims each category by that name. Each has its own reigning record in each training regime, its own shot budget and its own attempts. A 1x record starts as the best pinned baseline that keeps to the 1x limit. A task may be ranked in one category only, and [`suite/suite.json`](suite/suite.json) says so.

**The 1x limit.** What counts is the entry's total wall-clock over all its shards, divided by what serial BP+LSD-0 needs for the same shots. That time is predicted in each job as for the time cap above. The result must be at most **1.05**, on seed A alone and on seeds A and B pooled. The 5% covers timing noise: serial BP+LSD-0 itself measured 0.97 to 1.03 times its own prediction. One decoder's multiple also differs between CPU models, so a single slow runner does not decide. An entry measured at 0.9 or less has a safe margin.

- **Over the limit on seed A:** the entry is not valid in that category, its claim enters the test with p = 1, and seed B does not run.
- **Over it on both seeds pooled:** the claim is not a significant record.
- **Per shard:** a shard is stopped at 1.5× serial BP+LSD-0's time, and is then DNF as under "Time cap". The shard is also held to 1.5× the nominal cap.
- **The reigning record** met the same 1.05 limit when it entered. When it is decoded again for a later claim, it only has to finish within the 1.5×, so timing noise does not take its record away.
- **The reference itself**, serial BP+LSD-0, can hold a 1x record. The 5% keeps it within the limit, and a claimant gets the same 5%.
- **Calibration.** The calibration decode may take up to 1.5× its share of the shot budget's longest allowed serial time. For a slow code this is longer than the 1,350 s above.

**Entering both.** An entry may claim a task in both categories at once. Each claim is decoded on its own shots, judged on its own and uses one attempt in its own category. No record moves from one category to the other by itself. The same decoder cannot be entered again later for the other category, so name both from the start.

Held-out codes and reported-only tasks keep the 10× limit for every entry.

## What is ranked

**Block logical failure rate (LFR):** the fraction of shots in which any logical observable is predicted wrongly, pooled over both bases, on the full declared shot set. The board shows raw failures and shots, a 95% Wilson interval, and a one-sided 95% Clopper–Pearson upper bound when there are no failures.

**Reported, never ranked:**

- **Measured by the evaluator:** total wall-clock (from the container's own start and finish times), peak memory (from the container's cgroup), and the timeout rate.
- **Self-reported:** the split between compile and decode time. It comes from the submission's `meta.json`.
- **Self-reported, from v0.2:** the time per shot when shots are decoded one at a time ("Single-shot times", below).
- **Derived from the pooled LFR, for information:** the per-round failure rate ε_r = 1 − (1 − P_B)^(1/R) over R rounds, and the memory quop proxy Q = k / ε_r for k logical qubits. Neither is a headline number.

### Single-shot times

The wall-clock is that of one call per basis holding every shot, so it says nothing of the slowest ones. From v0.2, an official run also gives the entry single shots, one call each, on every task it finishes. These figures are reported and never ranked: they change no verdict, no validity check and no evidence level.

- **What runs.** A separate container, in the job of the task's first shard on seed A, after that job's result is written. So it runs on the CPU that shard's wall-clock was measured on, and it uses none of the entry's time cap and changes none of its predictions. It decodes the first 500 shots of each basis that have a detection event, after 5 untimed ones. The leaders' decodes, seed B, the held-out codes and the reported-only tasks are not timed this way.
- **Its limit.** No new shot starts after 20 minutes, compilation included, and the container is stopped 2 minutes later. If the job has less time left than that, as it can on a slow runner in the 1x category, the limit is what is left. A slow decoder is therefore timed on fewer shots. If the container fails or is stopped, the entry's page says why it has no figures, and nothing else changes.
- **What is shown.** The median, the 95th and 99th percentiles and the maximum, pooled over both bases, with the number of shots. A percentile is shown only if at least 10 timed shots lie above it: 20 shots for the median, 200 for the 95th and 1,000 for the 99th.
- **Who measures.** The process that runs the submission takes these times, so they are self-reported. The evaluator only refuses times that add up to more than the container's own wall-clock. The predictions of this pass are not checked.
- **How to read them.** A decoder that works in batches looks slower one shot at a time, so the page also shows the average decode time per shot of the batch run, self-reported too. Times from two runs may come from different CPUs.

## Held-out codes

From v0.2, each official run of a `general` entry also scores it on codes that are in no task. These results are reported and never ranked: they change no verdict, no validity check and no evidence level.

- **The pool is public.** [`suite/held_out.json`](suite/held_out.json) lists the codes, and [`suite/HELD_OUT_MANIFEST.json`](suite/HELD_OUT_MANIFEST.json) pins their circuits and models, built and linted as the tasks' are. They were picked by a rule in that file, not by how any decoder does on them.
- **The draw is random.** Once the submission is fixed, the run draws three `qldpc-memory` codes or one `surface-memory` code, depending on the track, from the operating system's randomness. An entry that enters both tracks gets both draws. Nobody can know the codes before the submission is fixed. Running the same submission again (a deliberate rerun) draws again, and the board links the earlier run. The fresh seed pair of an attempt draws none, because its first run did.
- **What runs.** On each code, serial BP+LSD-0 decodes fresh shots first, at the pool's shot budget in both bases, and the entry decodes the same shots in the same job. The entry's cap is 10× the reference's wall-clock, and at least 10 minutes. The reference has 30 minutes. If it does not finish, it is shown as DNF and the entry's cap is 10× that limit. An entry that does not finish is shown as DNF on that code, with no rerun.
- **What is shown.** Both failure rates, and how many shots only one of the two gets right. A few hundred shots can show that a decoder fails on a new code, but not rank two good decoders.
- **How the pool changes.** Codes may be added with a new suite version. None is changed or removed, so old results can always be re-scored. A code that becomes a task is no longer drawn.

The pool being public has a limit: an entry tuned to every code in it would still look general here. Tuning to the pool makes an entry `instance_specific`.

## Reported-only tasks

From v0.2, an official run can also decode tasks that are reported and never ranked, such as circuits that are not memory experiments, or other noise. They are apart from the ranked tasks: they are in no Holm family, cannot be claimed, use no attempt, have no reigning record, and change no verdict, validity check or evidence level. [`suite/reported.json`](suite/reported.json) defines them, and [`suite/REPORTED_MANIFEST.json`](suite/REPORTED_MANIFEST.json) pins their circuits and models, built and linted as the ranked tasks' are. [`TRACKS.md`](TRACKS.md) describes the ones defined so far.

- **Who runs them.** A `general` entry decodes every reported-only task on its tracks. An `instance_specific` entry decodes only those that give the decoder the exact model of a task it declares. A baseline is treated like any other entry. The fresh seed pair of an attempt decodes none, because its first run did.
- **What the shots come from.** A task can have two models: the shots are sampled from one circuit, and the decoder is given the detector error model of the same circuit under other, nominal noise. This asks how a decoder does when its model is wrong. The result records both by SHA-256, and the entry's page marks the task. A task with one model is sampled from the circuit its model describes, as a ranked one is.
- **What runs.** The reference decoder, serial BP+LSD-0, decodes fresh shots first, within 10 minutes. The entry decodes the same shots in the same job, within 10× the reference's wall-clock and at least 10 minutes. A reference that does not finish is shown as DNF, and the entry's cap is then 10× the reference's limit. An entry that does not finish is shown as DNF, with no rerun.
- **What a failure does.** Nothing beyond that task. If a job is lost, the run is still judged and published, and the entry's page shows the task as having no result.

A reported-only task is never changed or removed, so old results can always be re-scored. If one becomes a ranked task, that is a new task under a new suite version.

## Valid entries

On a task, an entry is **valid** when:

1. **Single faults.** On each model below, in both bases, it decodes at least 98% of single faults correctly in each of two groups, scored separately: faults that flip no observable, and faults that flip one or more. Neither the all-zeros decoder nor a constant one can pass. The models depend on what the entry declares:
   - a `general` entry: every fault of `[[25,1,5]]`, whatever its track, and 50 faults per group on each `qldpc-memory` task it declares;
   - an `instance_specific` entry: 50 faults per group on each task it declares. It is never asked to decode a code outside its declared tasks.

   The 50 faults are drawn once with a public seed, so every entry gets the same ones. One miss in a group passes, and two fail.
2. **Output.** It returns correctly shaped output, including on an empty syndrome, and passes a 20-shot smoke check: on `[[72,12,6]]`, on `[[49,1,7]]` for an entry on the surface track only, or on its first declared task for an `instance_specific` entry that declares neither.
3. **Out-of-suite smoke checks.** If it declares `general`, it fails less often than the all-zeros decoder on 2,000 shots of a distance-3 unrotated surface code. If it also enters `qldpc-memory`, it passes the single-fault check, on 50 faults per group, on the undecomposed `[[30,4,6]]` twisted-torus bivariate bicycle code at p = 0.003. Neither code is in a ranked task, but both are public, as are the shots. Passing shows that the decoder reads a model it is given, not that it works well on unseen codes.
4. **Determinism.** Identical inputs give identical outputs, and permuting the shots permutes the predictions. From v0.2, an official run also checks this on its own shots ("Decoding shots again", below).
5. **Time.** It finishes within the cap. In the 1x category of v0.2 it also keeps to the 1x limit ("Time categories", above).
6. **Better than nothing.** Its LFR is strictly below the all-zeros decoder's on the same shots.

Valid entries are listed on the board.

### Decoding shots again

The smoke check has 20 public shots, which a decoder can recognise. So from v0.2, an official run decodes some of the entry's official shots a second time, and each must get the same prediction as in the scored run. The prediction for a shot may depend only on the model and on that shot, not on the other shots of the call, their number or their order.

- **What runs.** On every task the entry finishes, in the job of the task's first shard on seed A, before the single-shot times: a fresh container decodes a tenth of that shard's shots in both bases, in one call per basis. The evaluator draws the sample and its order at random once the scored run is over.
- **Its limit.** The entry's own time cap, or half the time the job has left if that is shorter, so that a rerun fits. Where that limit is less than three times what a tenth of the shots should take, the sample is smaller. None of this counts in the entry's time.
- **What a failure does.** One different prediction fails the determinism check, with no rerun. A second decode that crashes or does not finish is run once more, on the same shots in another fresh container, and the check fails if that also crashes, does not finish or gives a different prediction. As with any validity check, the entry is then not valid on any task, and seed B does not run. If the container does not start, the job stops as an evaluator error and nothing is judged.
- **What is recorded.** The number of shots, how many differed, the reason for a failure or a rerun and, once the result is final, the seed of the sample. Predictions are not archived, so re-scoring a result keeps this outcome and cannot recompute it.

The leaders' decodes, seed B, the held-out codes and the reported-only tasks are not decoded again.

## Significant records

Within a `(task, training_regime)`, the **reigning record** is the latest accepted significant record. From v0.2, a task in the 1x category counts here as a task of its own ("Time categories", above). It starts as the best pinned baseline on that task. A valid entry that is not a significant record is listed, but never replaces the leader: point estimates on different fresh seeds do not define a ranking.

A `general` entry that becomes a significant record also replaces the `instance_specific` leader on that task if it passes the three conditions below against that leader too, on the same seed-A and seed-B shots. For seed A, the comparisons against the `instance_specific` leaders are their own Holm–Bonferroni family of the 4 ranked tasks at the same family-wise α = 0.01, built the same way (an unclaimed or DNF task enters with p = 1). It is separate from the family against the reigning records, not one family of eight. The effect-size bar and the seed-B replication at α = 0.05 then apply against the `instance_specific` leader as they do against the reigning record. The evaluator therefore decodes the `instance_specific` leader in the same run when it differs from the `general` one. An `instance_specific` record never replaces the `general` leader.

A valid entry is a **significant record** on a task when all three hold:

1. **Seed A.** On fresh shots pooled over both bases (seed A), a one-sided paired exact test (McNemar) against the reigning record, decoded on the *same* shots, rejects under Holm–Bonferroni at family-wise α = 0.01. The family is always the 4 ranked tasks. A task the claim does not name, or on which the entry is DNF, enters with p = 1. A single claimed task is therefore tested at 0.0025, and splitting a submission across pull requests does not loosen α.
2. **Effect size.** The estimated relative LFR reduction is at least 5%, both on seed A and on seeds A and B pooled. Only entries that pass seed A reach seed B, so the seed-A estimate is biased upward. The pooled bar stops a small true effect that passed seed A by luck.
3. **Replication.** On an independent rerun with a second fresh seed (seed B), the same paired test against the same reigning record rejects at one-sided α = 0.05.

**From v0.2, both bases.** A record must also meet a fourth condition: on seeds A and B pooled, the entry's failure rate in each memory basis is at most 5% above the reigning record's on the same shots. If the reigning record has no failures in a basis, the entry may have none there either. The ranking and the paired tests stay pooled over the bases. The condition reads the estimates and is not a second test, because each basis has half the shots and a test per basis would detect less. It applies in the same way against the `instance_specific` leader, and to a method in the confirm stage of the baseline check ("Baselines", below). The result records each basis's counts, reduction and outcome, and the entry page shows them. A result published under v0.1 is never judged by it, including when it is re-scored later ([issue #136](https://github.com/unitaryfoundation/decoder-challenge/issues/136) has the reasons).

**From v0.2, one family per time category.** The tasks ranked in one time category form one Holm–Bonferroni family at family-wise α = 0.01, and so do the comparisons against the `instance_specific` leaders in that category. A single claimed task is tested at 0.01 divided by the number of tasks in its category. Each family has a chance of at most 0.01 of a false rejection on seed A. A `general` claim can face four of them: in each category, one against the reigning records and one against the `instance_specific` leaders. Its chance of any false rejection on seed A is then at most 0.04. A false record must also replicate on seed B at α = 0.05, which leaves a chance of about 0.002 per attempt. α is not split between the families: that would cost detection power to lower a risk that is already small. Where one entry holds both records, the second family repeats the first and adds nothing. A result published under an earlier version keeps its own family, including when it is re-scored later.

**Attempts.** Every official significant-record claim goes in a public attempt ledger with its outcome. Each author has at most three official attempts per task and task version, shared across both training regimes, failed attempts included. From v0.2, each time category of a task has its own three. A task's version is its own `version` in [`suite/suite.json`](suite/suite.json) when it has one, and the suite's otherwise, so a later change to one task resets the attempt counts on that task alone. One official run counts as one attempt on every task it claims. So, against one leader and in one time category, a decoder no better than the leader passes both stages with probability at most 0.01 × 0.05 = 5 × 10⁻⁴ per attempt, and at most 1.5 × 10⁻³ per author and task version. The board shows the attempt count next to every significant record.

Claims on one `(task, training_regime)` are judged one at a time. No official run starts while another claim on it is pending, and each is judged against the leader when its run starts. The claimed tasks are declared before the run and cannot change afterwards. Reruns the protocol requires (to confirm a DNF, or a fresh seed pair after the leader is DNF) belong to the same attempt. When the reigning record of a claimed task is still DNF after its rerun, on seed A or seed B, and the claimant finished, the run is not a significant record on that task, and its verdict says the claim is owed a fresh seed pair. The next official run of the same submission, unchanged and on the same task version, is that rerun: it claims only the owed tasks, draws fresh seeds A and B for them, and does not count as a new attempt. An attempt gets one fresh seed pair: if the reigning record is DNF again in that rerun, after its own rerun on the same inputs, the claim on that task fails, and nothing more is owed. That rerun runs only the owed tasks. The attempt's other tasks keep the first run's result, and the result file keeps the first run's envelope unchanged and adds the rerun after it, with its own envelope and archive. Every protocol rerun is recorded in the result envelope and in the attempt's row of the ledger. A run of a changed submission is a new attempt.

## Evidence levels

The result envelope records an evidence level for each task (`evidence_level`), and the board shows it next to the entry. Each level requires the one before it:

1. `structurally_valid`: the entry passed the preflight, and on seed A it returned output that passes the output contract for every shot within the cap (it is not DNF).
2. `correctness_checked`: the validity checks also pass (single faults, output, the out-of-suite smoke checks, determinism).
3. `statistically_validated`: it is a valid entry on the task, scored on the full declared shot set. It is not a significant record.
4. `reproduced`: it is a significant record, so it replicated on seed B.

A task below `structurally_valid` (DNF, a contract failure or no seed-A result) records `null`, and the board shows no level. A result published before the envelope recorded levels gets one derived by the same rule ([`site/site_data.py`](site/site_data.py), `evidence_level`), or none when the envelope lacks a field the rule needs.

## Shot budgets

The evaluator re-runs the reigning record on every fresh seed of a claim, so no shot set is ever reused as a tuning target. Budgets come from the paired test's power. To detect a 5% relative reduction at one-sided 0.0025 with 80% power, a task needs about F ≈ 5,300 · r failures of the leader. Here r is the discordance ratio: the number of shots on which exactly one of two decoders fails, divided by F.

The table below gives F and the minimum detectable effect of each task at the freeze. The minimum detectable effect is the smallest true reduction that becomes a significant record with 80% probability under all three conditions, roughly 6.3% at F = 5,300 · r. It is published at two fixed values, r = 0.3 and r = 1, because r depends on the pair of decoders and a new entry's r is not known in advance. The value measured between a task's two strongest pinned baselines (`freeze/d1.py`) is published too, but it does not stand in for a new entry's: where those two are nearly the same decoder, it is close to 0. It is for information and never changes a verdict. The time cap, not this target, sets the per-task budgets in [`suite/suite.json`](suite/suite.json): each is sized to a 9,000 s cap per job, and a claimed task pools 16 shards of it. No task reaches F = 5,300 at r = 1, so the table states the reduction the frozen budget can detect.

| Task | Shots per basis, per shard | Initial record | Its LFR | F per seed | Detectable at r = 0.3 | Detectable at r = 1 | r of the two strongest baselines |
| --- | ---: | --- | ---: | ---: | ---: | ---: | ---: |
| `qldpc-memory.72-12-6` | 530 | Relay-BP | 2.21% | 375 | 10.5% | 19.1% | 1.81 |
| `qldpc-memory.56-6-7` | 670 | Relay-BP | 0.68% | 146 | 16.8% | 30.7% | 3.73 |
| `qldpc-memory.48-4-7` | 1,070 | Relay-BP | 0.89% | 305 | 11.6% | 21.2% | 3.29 |
| `surface-memory.49-1-7` | 9,400 | EBP+PyMatching | 0.35% | 1,053 | 6.6% | 11.4% | 0.76 |

Here F is the number of failures expected of the initial record on one seed of a claim. Its failure rate and the last column come from the confirm runs that pinned these baselines ([`freeze/main_run.json`](freeze/main_run.json)). The second-strongest baseline is BP+OSD-0 on the qLDPC tasks and BeliefMatching on the surface task. The last column is above 2 where that baseline fails several times as often as the record. The board recomputes the detectable reductions when a reigning record changes or gets a new official result.

## Seeds

Seeds are drawn inside the trusted evaluator job. They never reach a pull request's workflow, the container's arguments or environment, logs or the host's process table. They are published once the result is final. When several baselines share their shots, no seed is published before every baseline's decodes have ended. If one of them failed and is rerun later, the seeds can be public by then, but its code was fixed before the draw. Stim's samples can differ between Stim versions and between CPUs, so the envelope records the Stim version, the sampling call, the runner image and the CPU model. The official detection-event and observable arrays, and each decoder's per-shot failure masks, are archived with their SHA-256 hashes in a GitHub release per official run, linked from the entry's result. So any result can be re-scored without resampling, with `python evaluator/evaluate.py rescore`. A weekly job ([`evaluator/rescore_board.py`](evaluator/rescore_board.py)) does this for every result on the board, and each entry's page shows the last outcome.

## Baselines

All six are in [`baselines/baselines.py`](baselines/baselines.py):

- **Serial BP+LSD-0 and serial BP+OSD-0** on every task: min-sum BP with scaling 0.625, priors from the detector error model, and 30 iterations.
- **PyMatching and BeliefMatching** on the surface task.
- **EBP+PyMatching** on the surface task: PyMatching with each shot's weights from extrinsic belief propagation ([arXiv:2612.29412](https://arxiv.org/abs/2612.29412)). The check below found it and pinned it.
- **Relay-BP** on the qLDPC tasks ([arXiv:2506.01779](https://arxiv.org/abs/2506.01779)), through the pinned `relay-bp` wheel: `stop_nconv` 30, `gamma0` 0.1 and up to 300 relay legs of 60 iterations. The check below tuned it and pinned it.

Before the freeze, the freeze measurements checked whether a retuned baseline or another known method clears the 5% bar within the cap. That covered higher OSD or LSD order, more iterations and another scaling factor. Four known methods were checked as well. On the surface task, PyMatching's two-pass correlated matching, from the pinned `pymatching`, and matching with weights from extrinsic belief propagation ([arXiv:2612.29412](https://arxiv.org/abs/2612.29412)), at its authors' surface-code settings, reimplemented in `baselines/baselines.py`. On every task, Relay-BP, through the pinned `relay-bp` wheel, and PanDEMonium, an ensemble of decoders on perturbed priors, ported into `baselines/baselines.py` from its authors' code. The last two run at their authors' settings for the nearest case they published: one for the qLDPC tasks and one for the surface task. The check ([`freeze/sweep.py`](freeze/sweep.py)) has three stages, so that what picks a method never also measures it. **Screen:** every method decodes the first chunks of the main run's own shots, against the best pinned baseline on the same shots. Each method gets a relative reduction with an approximate 95% interval, and a time ratio to serial BP+LSD-0 measured in the worker container on the pinned runner. It is *ruled out* when the interval's upper end is below 5% or its time ratio is above 10; it goes on to the confirm stage otherwise. A method whose time ratio is already above 10 is ruled out without decoding. **Tune:** Relay-BP's settings are tuned per task on shots of a seed range of their own, and each task's best setting goes on to the confirm stage too. Once `relay-bp` is in the image, a retuned Relay-BP is a few lines of code, so the pinned one must be tuned first. On the qLDPC tasks, tuning stopped at `stop_nconv` 30 with 300 relay legs. That setting is the pinned one. Settings beyond it were not measured, and one of them may still take a record. **Confirm:** the remaining methods decode main-run chunks the screen never saw, as many as [`freeze/params.json`](freeze/params.json) fixed before any confirm result was seen: 4 per basis on the qLDPC tasks (16,000 shots per task) and all 330 per basis on the surface task. They are judged as an entry would be: the first half of those chunks stands for seed A and the second half for seed B, and the three conditions of a significant record apply against the best pinned baseline. A method becomes a pinned baseline when it decoded all of those planned chunks, its time ratio is at most 10, and it meets all three. Its count on those held-out shots is the one published. If one does, it is pinned, or the bar is revised. The strongest method is judged first. Once it is pinned, it is the baseline the others have to beat, so a method that beats only the earlier baseline is not pinned.

## Out of scope for v0.1

- Custom images, native code and GPUs. For v0.2, see "Compiled packages" above.
- Latency ranking, streaming and real-time decoding, and lattice surgery.
- Biased, SI1000 and erasure noise, circuits that are not memories, and shots from another model than the decoder's. From v0.2 these can be reported without being ranked ("Reported-only tasks", above).
- Held-out codes: scored from v0.2 ("Held-out codes", above).
- Larger codes and color codes. Four more qLDPC codes and a 2D color code are ranked from v0.2: see [`TRACKS.md`](TRACKS.md), "New ranked tasks, from v0.2".
