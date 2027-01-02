# Contributing

Most contributions are submissions: see [`SUBMIT.md`](SUBMIT.md). This file covers changes to the challenge itself: the evaluator, the runner and its container, the suite, the baselines, the checks and the board.

## Trusted paths

Everything outside `submissions/` is trusted: it decides what the board accepts and how entries are ranked.

- **Merging.** `.github/CODEOWNERS` names two maintainers, who are requested as reviewers. Merging needs write access, and every account with more than read access holds it: 8 accounts as of 21 December 2026, all with the admin role, so more people can merge than CODEOWNERS names. The ruleset on `main` requires no approval and no code-owner review, only the required checks (`checks`, `tests`, `gonogo` and `build`), and it lets the admin role bypass those checks when merging a pull request, so for those accounts the checks are a convention, not a gate. The author of a trusted change re-pins the manifest and can merge the change themselves, so a second person reads the manifest diff only when someone other than the author merges.
- **Expected practice.** A maintainer merges a change to a trusted path only once the required checks pass, merges another person's trusted change only after reading its diff, and never merges a submission pull request that touches anything outside `submissions/`.
- **No mixing.** A pull request may change trusted paths or add a submission, never both. The scope check refuses one that does.
- **Checks run from `main`.** The `checks` job runs on `pull_request_target`, so its workflow is always `main`'s copy. It checks out the pull request's head commit as data, merges the base into it at run time (with the base's `.gitattributes`), and runs every check from the base branch's tree against it, so a pull request cannot change a check before it judges it. `tests`, `gonogo` and `build` run on `pull_request`, from the pull request's own workflow files, and judge GitHub's merge commit. A pull request that adds a second workflow with a job named `checks` does not get around this: on the test pull request #105, such a job passed beside the failing `pull_request_target` run, and the pull request stayed blocked whether the stub finished before the real run or, rerun, after it.
- **Workflows are maintainer-only.** Since `tests`, `gonogo` and `build` run the pull request's copy of their workflows, the authorship check in `checks` fails any change under `.github/` by an author who is not a maintainer. A maintainer may merge such a change only after reading it, using the admin bypass.

Run the tests before opening a pull request. They need the built suite. `uv pip` and `uv run` use an active virtual or conda environment before the checkout's `.venv`, so deactivate any other environment first (`deactivate`, `conda deactivate`), or clear it for this shell as the first line does, with `UV_PYTHON` and `UV_SYSTEM_PYTHON`, which point uv at another interpreter. A cleared environment's interpreter can stay first on `PATH`, so the commands that need its packages use `uv run python`, never a bare `python`:

```sh
unset VIRTUAL_ENV CONDA_PREFIX UV_PYTHON UV_SYSTEM_PYTHON
uv venv --python 3.12 .venv
uv pip install --require-hashes \
  -r container/requirements.txt -r suite/requirements-build.txt -r tests/requirements.txt
git clone --filter=blob:none --no-checkout https://github.com/unitaryfoundation/qldpc-challenge ../qldpc-challenge
uv run python suite/build.py --board ../qldpc-challenge
uv run python -m pytest -q tests
```

`make setup` and `make test` do the same. Then run the pull-request checks on your branch, with the description in a file (or `uv run cli/decoder.py check --body-file <pr-body.md> --author <your-login>`):

```sh
python3 verify/run_pr_checks.py --root . --base origin/main --author <your-login> --body-file <pr-body.md>
```

## Re-pinning the validator manifest

`verify/validator_manifest.json` pins the SHA-256 of every file that can change a verdict: the evaluator, the runner, the worker image's definition, the hostile decoders under `hostile/`, the suite pins and builder, the build requirements the host runner installs (`suite/requirements-build.in` and `suite/requirements-build.txt`), the baselines, `board/leaders.json`, `freeze/main_run.json`, the checks, the schemas, the site build under `site/`, `refs.bib`, the hooks under `.githooks/`, everything under `cli/` (the contributor CLI, which the hook runs), any makefile GNU make reads (`Makefile`, or a GNUmakefile or lowercase makefile, which make would read first), since these run on the machine of whoever checks out a branch, and everything under `.github/`. `verify/check_validator_integrity.py` lists them. The `checks` job fails if any of them drifts from its pin.

A pull request that changes a pinned file re-pins the manifest in the same pull request:

```sh
python verify/check_validator_integrity.py --update
```

The manifest diff shows exactly which trusted files changed. A maintainer who merges another person's change reads that diff to accept those files; when the author merges their own change, no second person has read it (see "Merging" above). A new file under a pinned directory must be pinned before it can run. Run `--update` after every edit, and commit the manifest if it changed.

The test requirements (`tests/requirements.in` and `tests/requirements.txt`), which `tests.yml` installs on the host runner, and every file under `freeze/`, which `measure.yml` runs there, are pinned too, and so is every file under `suite/` except the circuits, models and emlint reports `suite/build.py` writes into `suite/tasks/` (`suite/tasks/MANIFEST.json` stays pinned). Both are pinned recursively because a package planted beside `suite/build.py` or a freeze script, such as a `json/` directory, would be imported in place of the standard library's module. Neither `tests/conftest.py`, which the tests job runs from the pull request by design, nor the board's attempt ledger, which every results pull request updates, is pinned.

The check reads every file under a pinned directory, hidden ones included, so a stray `.DS_Store` or editor swap file there (under `runner/` or `evaluator/`, say) fails it locally: delete the file rather than re-pinning it. Compiled bytecode is skipped unless Git tracks it; a tracked `.pyc` file or `__pycache__` directory always fails. The check reads Git's index for this, so in a Git checkout where `git ls-files` cannot run it fails rather than report no bytecode.

## Updates to the pinned actions

Every workflow pins the actions it uses to a full commit. Once a month Dependabot ([`.github/dependabot.yml`](.github/dependabot.yml)) opens one pull request with all the updates to them. Its `checks` job fails as opened, for two reasons: the workflows are pinned files, so the manifest no longer matches, and the authorship check refuses a change under `.github/` from anyone but a maintainer. Pushing a re-pin to Dependabot's branch fixes only the first, because Dependabot stays the pull request's author. So a maintainer:

1. Reads the diff, and the release notes of each action it updates. Check that each new commit is the one the action's own repository tags with that version.
2. Makes the same edits on a branch of their own, re-pins the manifest as above, and opens a pull request from it.
3. Merges that one once its checks pass. Dependabot then closes its own pull request; close it by hand if it does not.

## The suite

The tasks are defined in `suite/suite.json` and built by `suite/build.py` from the pinned commit of qldpc-challenge. Only `suite/tasks/MANIFEST.json` is committed; the circuits and models are rebuilt and must match it byte for byte. `suite/build.py --update` rewrites the manifest after a deliberate change.

The held-out pool is in `suite/held_out.json`, with its own manifest, `suite/HELD_OUT_MANIFEST.json`. Rebuild and check it with `suite/build.py --held-out all`, and add `--update` after adding a code. Add codes only with a new suite version, set `starts_from` to that version, such as `"0.3"`, so that earlier runs do not draw it, and never change or remove one: old results are re-scored against that manifest. Give a new `qldpc-memory` code a shot budget under `budgets` there, for the next suite version, by its `budget_rule`. Each new code must meet the rule in `suite/held_out.json`, or be listed under `larger` there with the reason.

The reported-only tasks are in `suite/reported.json`, with their own manifest, `suite/REPORTED_MANIFEST.json`. `evaluator/reported.py` describes the keys of a task, and `suite/build.py --reported all` rebuilds and checks them, with `--update` after adding one. The file also sets the reference decoder and its time limit, and a task can have a limit of its own. The entry gets up to ten times that limit, so keep it at 1,800 s or less: the `reported` job in `official.yml` is at GitHub's longest timeout. Under `budgets`, a task can get other shots and another limit from a later suite version on, with its circuits and models unchanged. Add tasks only with a new suite version, set `starts_from` to that version, such as `"0.3"`, and never remove one or change its circuits or models: the weekly re-score of old results reads the pinned models. When a task becomes a ranked one, set `retired_from` to that suite version, such as `"0.3"`. Official runs then stop decoding it, and its entry and pins stay. `tests/test_next_tasks.py` fails if a drafted ranked task has the same model as a reported-only one that is not retired.

The ranked tasks of the next version wait in `suite/next.json`, with their own manifest, `suite/NEXT_MANIFEST.json`. The file is empty right after a switch. `suite/build.py --next` rebuilds and checks them, with `--update` after a deliberate change. Its `tasks`, `shots_per_basis`, `cap_seconds` and `time_categories` have the form of those in `suite/suite.json`, and move there when the version switches. The budgets and caps are drafts, and `baselines` names a proposed first record for each task and time category. `_serial_seconds` holds the measured times of serial BP+LSD-0 that the budgets come from. `tests/test_next_tasks.py` does the switch in memory and builds the board from it, so a draft with a missing budget or record fails there. The candidates are tracked in [#314](https://github.com/unitaryfoundation/decoder-challenge/issues/314).

**The dataset of a version.** `suite/bundle.py` packs every circuit and error model of the version in force into one reproducible `.tar.gz`, with an index and a README. Once a version is frozen, a maintainer builds it on an x86-64 Linux machine and attaches it to a release of its own, tagged `dataset/v<version>`. The `official/` tags are only for official runs. Link the release from `SUBMIT.md` afterwards:

```sh
for what in "" "--held-out all" "--reported all"; do uv run python suite/build.py --board ../qldpc-challenge $what; done
out=$(mktemp -d) && uv run python suite/bundle.py --out "$out"
gh release create dataset/v0.2.0 "$out"/* --latest=false --title "Benchmark dataset: suite version 0.2.0" \
  --notes "The circuits and detector error models of suite version 0.2.0. Its README describes the files."
```

The builder also takes optional keys on a task: another noise recipe, a generated circuit instead of one from qldpc-challenge, options for the detector error model, its own redundancy and its own `emlint` settings. The docstrings in `suite/build.py` describe them. A task has an X and a Z model. One whose other basis says nothing, such as strongly Z-biased noise, can have a single model, with `"only_basis": true`. Without that key, a missing model is an error. Every entry of `tasks` in `suite/suite.json` is live, so do not add a candidate for a later version there.

**Task names.** A ranked task is named `<track>.<code>`, from a model id of the form `<track>.<code>-x-p0.004`. If the code already has a task, such as at another rate or with other noise, put a variant after the code: `surface-memory.49-1-7-erasure-x-p0.02` belongs to the task `surface-memory.49-1-7-erasure`. The evaluator and `suite/build.py --next` refuse two tasks with one name. The board describes a variant from its noise recipe and its generator. A new recipe, form or code needs its words in `site/site_data.py`.

**Time categories, from suite version 0.2.** `shots_per_basis` and `cap_seconds` in `suite/suite.json` are the budgets of the 10x category. Those of the 1x category go under `time_categories`, which has no effect below 0.2:

```json
"time_categories": {"1x": {"shots_per_basis": {"qldpc-memory.72-12-6": 3500}, "cap_seconds": {"qldpc-memory.72-12-6": 9000}}}
```

The shot count there is only an example. For each task that is ranked in the 1x category:

- **Budget.** A shard is stopped at 1.5× serial BP+LSD-0's time. At a nominal cap of 9,000 s, set the shots per basis to what serial BP+LSD-0 decodes in 6,000 s, both bases together, on the median runner.
- **Calibration.** Each job first runs serial BP+LSD-0 on a tenth of the shots, and at least 300 per basis. Keep the budget at 650 shots per basis or more, so that the calibration and the decode fit in one hosted job. From v0.3, a smaller budget is calibrated on 100 shots per basis, and 220 or more fit.
- **First record.** Add `<track>.<code>.1x|initial` to `board/leaders.json`: the best pinned baseline that keeps to the 1x limit. `evaluator/official.py prepare` refuses to start a run on a task with no budget, cap or initial record.
- **One category only.** To rank a task in the 1x category alone, put `"time_categories": ["1x"]` on both of its entries under `tasks`.

GitHub starts at most 256 jobs from one matrix. From v0.2, a baseline takes 4 shards of every task it enters, or 16 where it holds the reigning record or claims the task (`baseline_shards` in `evaluator/categories.py`). `prepare` refuses an entry that needs more than 256. Split such a baseline by task or by category: the duplicate check refuses the same decoder twice on one task in the same category.

**Early stop, from suite version 0.2.** `prepare` pins the known failure rate of the reigning record on each claimed task, from `board/results/` on `main` (`evaluator/early_stop.py`). It counts only results under the same task version. A task that keeps its version across a new suite version keeps its known rate. On a task with a new version, no claim stops early until its record has an official result under that version, so run the baselines on it first. `known_rates` in the plan says why where there is no rate. `freeze/early_stop_sim.py` gives the figures quoted in [`RULES.md`](RULES.md): run it again if the margin or the shot budgets change.

A frozen task is never edited. A later change becomes a new task version, which resets the attempt counts on that task alone ([`RULES.md`](RULES.md), "Significant records").

**Task versions.** Every ranked task in `suite/suite.json` states its `version`, in both bases. At a switch, leave it on the tasks that do not change: their results, attempts and known rates then carry over, and their baselines need no new run. Remove it, or set the new version, on a task whose circuit, noise or shot budget changes. A task without one takes the suite's, as the drafts in `suite/next.json` do.

**The record rule.** `evaluator/record_rule.py` holds the levels and bars of the significance rule for each suite version, and the evaluator, the board, `cli/decoder.py` and the freeze tools read them from there. A change to the rule is a new row there, for a later suite version: never edit the row of a version that has results. At a switch the README's summary of the rule must follow, and `tests/test_tracks.py` checks it.

**Entries of an earlier version.** Once a new version is in force, a new entry must declare it. An entry of an earlier version is accepted only unchanged since its official result: `board/results/<id>.json` on `main` must record the digest of the same files. So a baseline judged under the earlier version can be run again, with the `rerun` input, without editing it. Before the switch, merge the results pull request of every finished run, and ask the authors of the other open entries to declare the new version.

A pull request that changes the suite, the rules or how the evaluator judges a result adds a line to the current version's section of [`CHANGELOG.md`](CHANGELOG.md). A new version starts a new section, and `version` in `CITATION.cff` follows `suite/suite.json`. If one task gets a version of its own, that change gets a section of its own too, named `<track>.<code>-v<version>`. When a version is frozen, its section names the date and the pull request that set `frozen` in `suite/suite.json`. Tags starting with `official/` are the archived arrays of official runs.

## The worker image

Decoders run in the image built from `container/Dockerfile`, `container/requirements.txt` and `runner/worker.py`. `worker_image` in `suite/suite.json` says which build of it runs:

- **`null`**: `official.yml`, `preflight.yml` and `measure.yml` each build it from the checked-out tree, and a result's `image_digest` is null.
- **A `reference` and a `source_sha256`**: they pull exactly that digest from the GitHub container registry, and each result records it as `image_digest`, which anyone can pull. A run stops if it cannot pull the image, or if the image was built from other sources than the tree's. It never builds one instead.

`runner/worker_image.py` makes that choice for all three workflows. `tests.yml` and `gonogo.yml` always build from the pull request's own tree, so that they test a change to the image. `cli/decoder.py preflight` uses the pinned image too, but builds one if it cannot use it, for example on a machine that is not x86-64.

To publish and pin an image, a maintainer:

1. **Publishes it** from `main`: `gh workflow run publish-image.yml --ref main`. The job summary gives the digest and the exact edit to `suite/suite.json`. Nothing uses the image yet.
2. **Makes the package public**, the first time only: on the organization's Packages page, open `decoder-challenge/worker`, then its settings. A new package can start private, and runs pull without a login. The job summary says if it is not public yet.
3. **Pins it** in a pull request of its own: make that edit, then run `python verify/check_validator_integrity.py --update`. Before merging, compare the digest in the pull request with the one in the job summary of the publish run: no check can tell that the digest came from that run. Then check the published image itself, which the required checks do not run:

   ```sh
   python3 runner/worker_image.py prepare
   uv run python runner/gonogo.py
   ```

Publish and pin again after any change to those three files. That change must also set `worker_image` back to null, or `tests/test_worker_image.py` fails: until the new image is pinned, runs build from the tree. An official run in progress is not affected, because all its jobs use the commit of `main` it picked; one whose jobs used different images or commits is refused before anything is published. Never delete a published version that a result names.

`.github/workflows/pinned-image.yml` runs the go/no-go check on the pinned image every week and after every push to `main` that changes `suite/suite.json`, since the required checks never run it. If the image cannot be pulled or fails the check, the run fails and opens one issue, which the next passing run closes.

`runner/shot_worker.py`, which times single shots from v0.2, is not in the image. The sandbox mounts it read-only from the checkout, so changing it needs no new image. Its shot count and limits are in `evaluator/shot_times.py`. The timing runs in the `stage-a` jobs of `official.yml`, so keep its limit within that job's timeout.

### Adding a package to the worker image

Requests for a compiled package come in through the package request form ([`.github/ISSUE_TEMPLATE/5-package-request.yml`](.github/ISSUE_TEMPLATE/5-package-request.yml)). [`RULES.md`](RULES.md) ("Compiled packages") says what a package needs. One maintainer who neither asked for the package nor wrote it decides. They check, and record on the request:

- **Source.** The source is public and readable, and matches the release: same version, at a tag or commit. Read the compiled part and anything that runs on import. It must not reach the network, start other programs or read outside its own files and inputs.
- **Origin of the wheel.** The project's own release process built it. A PyPI attestation that names the source repository settles this. Without one, find the build workflow and its run for that release, or refuse the package.
- **Licence.** It covers the compiled parts and any library bundled in the wheel, and allows redistribution in a public image.
- **Dependencies.** Add the package to `container/requirements.in` and compile `container/requirements.txt` with the command in that file's header. If a wheel needs a glibc newer than 2.28, compile for `x86_64-manylinux_2_36` instead: the image's Debian 12 has glibc 2.36. The diff may only add packages. If an existing pin moves, the change needs a new suite version. Every added dependency gets the same checks.
- **Size.** Note the image's size before and after. Every official job pulls it.
- **Isolation.** `runner/gonogo.py` passes on the new image. The `gonogo` job runs it on the pull request.
- **Same results.** On an x86-64 Linux machine, decode archived shots again in the new image: for each task, one seed-A shard of the reigning record and of each pinned baseline, from the archive its board result links. Take `--shard` and the decoder from that result. Each basis's `mask_sha256` in the new `result.json` must equal the archived one:

  ```sh
  uv run python evaluator/evaluate.py task --submission submissions/<id> --submission-id <id> \
    --decoder <module>:<attribute> --regime <regime> --task <task> --stage A --shard <k> \
    --claimant-only --inputs-from <the archived job's directory> --cap-seconds 9000 \
    --image <the new image> --out "$(mktemp -d)"
  ```

  If a hash differs, decode the same shots in the current image on the same machine. If that gives the archived hash, the new image changes results, and it needs a new suite version. If it gives the new hash, the machine is the cause.

If all of it holds, the suite version stays, and the package goes in as any image change does: a pull request that edits the requirements and sets `worker_image` to null, then publish and pin as above. Wait until no official run is in progress or waiting, and add several approved packages in one image rather than one image each. Name the package and its version in `CHANGELOG.md`.

An approved package stays in the image while any entry on the board uses it. If a security problem forces its removal, that is a new suite version.

## The baselines

The pinned baselines are in `baselines/baselines.py`, with their settings recorded under `baselines` in `suite/suite.json`. `freeze/make_baselines.py` writes each one as an ordinary submission, `submissions/baseline-<name>/`, so it goes through the same pull request, preflight, official run and board as any other entry. Only maintainers may add a submission with `"baseline": true`.

`--relay <setting> --tasks <task> ...` writes one Relay-BP setting that `suite/suite.json` does not pin, as `submissions/baseline-<setting>/`. The setting is a Relay-BP decoder of `baselines/baselines.py`, such as `relay_nconv5`, or a name of the tuning grid, such as `relay_n1_g035_sf`. The tasks must be ranked in the suite in force, so a 1x name works from version 0.2.

From suite version 0.2, the official run of a baseline that holds the initial record of a task decodes it once there, for both rows. On any other task it does not claim, the record is not decoded. `prepare` uses the one decode for both rows only if the submission's `decoder.py` is exactly what `freeze/make_baselines.py` writes from `baselines/baselines.py` at that commit. If that file changed since, it prints a warning, and the result has no row for the record. So write the baselines again after the last change to that file.

**One run for several baselines, from suite version 0.2.** The `official-baselines` workflow decodes them on one set of shots, so their rates can be compared with each other and with a reigning record that takes part. Open a pull request per baseline as usual, wait until each has passed `preflight` and the required checks, then name them all:

```sh
entries=""
for n in <pull request numbers>; do
  sha=$(gh pr view $n --json headRefOid --jq .headRefOid)
  id=$(gh pr view $n --json files --jq '.files[].path' | sed -n 's|^submissions/\([^/]*\)/submission.json$|\1|p')
  entries="$entries $n:$sha:$id"
done
gh workflow run official-baselines.yml --ref main -f entries="${entries# }"
```

- **What it takes.** Only entries with `"baseline": true` and no `claims`. Add `-f rerun=true` if all of them have a result on `main` already. Do not mix those with new ones.
- **The line.** It waits in the same line as the claiming runs and holds it until it ends. The baselines decode one after another, at most 20 shards at once, so it takes about as long as their separate runs would.
- **What it opens.** One results pull request per baseline, once every baseline's decodes have ended. Each result has its own archive. Where another baseline of the run decoded the reigning record, `claim.shared_run` in the envelope names it, and the entry page takes the figure from that result if the shots' hashes agree. So the page has no figure until that result is merged too.
- **If one fails.** The others are still published. `gh run rerun <run id> --failed` finishes the one that failed, on the same shots, and publishes only what is missing. The run's Actions artifacts expire after 30 days, so do it before then. Never rerun all jobs: that draws new shots for every baseline.
- **Debug logging.** The run stops before the draw if it is on, since it would print the seeds.

The freeze measurements in `freeze/` (timing, the pilot, the main run and the baseline-strength sweep) are run by the `measure` workflow on `measure/` branches. Their receipts stay in the workflow's artifacts and are never committed. `freeze/main_run.json` records the best baseline's figures on each task, which the board uses until that baseline has an official result.

The v0.2 scouting runs ([#186](https://github.com/unitaryfoundation/decoder-challenge/issues/186)) are separate: `freeze/scout.py` runs candidate codes that are not in the suite, with the codes, rates and shots in `freeze/scout.json`. The `scout` workflow runs them on `scout/` branches, `scout/pilot-<n>` first and then `scout/scout-<n>`, at the rates picked from the pilot. `--config` reads another file instead: `freeze/scout_color.json` tunes and times the baselines of the 2D color code task ([#181](https://github.com/unitaryfoundation/decoder-challenge/issues/181)), whose circuits `suite/color_code.py` generates. The workflow runs it by hand, in the same stages as the next one. `freeze/scout_ranked.json` tunes Relay-BP on the four new ranked codes ([#215](https://github.com/unitaryfoundation/decoder-challenge/issues/215)). Start its stages by hand, in this order: `scout` compares every setting, `confirm` repeats the picks on fresh shots, and `timing` runs them in the worker container. The last two plan no job until the picks are filled in.

## Runner usage and budgets

GitHub-hosted runners are shared by every repository in the organization and are subject to GitHub's terms against excessive usage on public repositories ([#265](https://github.com/unitaryfoundation/decoder-challenge/issues/265)). Keep runner use limited to work that genuinely needs GitHub's runners:

- **What runs on GitHub:** official evaluations (`.github/workflows/official.yml` and `.github/workflows/official-baselines.yml`) and minimal container timing runs needed to size `shots_per_basis` and verify `1x` margins against the hosted CPU fleet.
- **What runs off GitHub:** accuracy scouting, rate pilots, hyperparameter tuning grids, confirm stages and literature comparisons. Run those locally or on a cluster instead of dispatching `scout.yml` or `measure.yml` on GitHub.
- **Unofficial budget (`scout.yml`, `measure.yml`):** target at most 25 machine-hours per suite release, for container timing only. Any unofficial GitHub run expected to exceed 20 machine-hours needs explicit maintainer approval in a `long run` issue stating why it cannot run locally.
- **Suite freeze budget:** target at most 400 to 450 machine-hours for the combined official baseline runs of a major suite version (hard review gate above 500 machine-hours). Use `.github/workflows/official-baselines.yml` so shared shots and single record decodes apply.
- **Submissions:** no fixed machine-hour cap beyond the attempt limit, early stop and unclaimed-run rules; maintainers space out large multi-task claims (above 200 machine-hours) when the organization queue is busy.
- **Concurrency:** `official.yml` runs at most 20 jobs per matrix, and `scout.yml` and `measure.yml` run at most 10. Do not start an unofficial `scout` or `measure` run while an official run is active.

## Handling a submission

`.github/workflows/awaiting.yml` keeps an issue, "Submissions waiting for a maintainer", with the entries that need one of these steps, and mentions the maintainers when a new one does.

1. **Read the diff.** A submission pull request adds one `submissions/<id>/` and touches nothing else. No check settles these rules, so read the code for them: any network is readable in the entry's Python, weight files hold only parameters and lookup tables, and the declared training regime fits the method. The format check refuses a few plain forms of code loaded from data ([`verify/source_checks.py`](verify/source_checks.py)), but passing it does not replace this reading.
2. **Approve its workflows.** On a first-time contributor's pull request, `tests`, `gonogo`, `build` and `preflight` wait for a maintainer's approval. `checks` runs without it.
3. **Start the official run** once `preflight` and the required checks pass, on the pull request's current head commit:

   ```sh
   n=<pull request number>
   gh workflow run official.yml --ref main -f pr_number=$n -f submission_id=<id> \
     -f commit_sha=$(gh pr view $n --json headRefOid --jq .headRefOid)
   ```

   Runs go one at a time and the others wait in line. A run checks the head commit when its turn comes, so do not update the pull request's branch while its run is still waiting: the run would stop and need starting again. A run that claims a record also stops while the results pull request of another claiming run is open, and any run stops while one of its own id is open, so merge those first.

   If `submission.json` has no `claims` and is not a baseline, add `-f unclaimed=true`. The run then waits only for other such runs of the same id, not for the claiming runs, which can take many hours. `prepare` refuses the input for an entry that claims a task, or for a baseline, which uses as many runners as a claim. Without the input a run waits in the one line, whatever it claims.
4. **Merge the submission** once the run's `prepare` job has passed. Updating its branch from `main` is fine from then on, since the result is bound to the contents of `submissions/<id>/` and not to the branch. An entry merged before its run can still be run, with the same command, until a new suite version comes into force. Other merges cannot change the scoring from then on either: every job that scores uses the commit of `main` that `prepare` picked. Only `publish` uses `main` as it is by then.
5. **Merge the results pull request** the run opens. If `github-actions[bot]` opened it, close and reopen it first, as described below, so that its checks run.
6. **Merge the extras pull request**, "Held-out and reported-only results: <id>", which the run opens once those jobs have ended. It is always opened with the workflow token, so close and reopen it first. It adds `board/extras/<id>.json` and changes no verdict. It can be merged before or after the results pull request, and holds no other run.

If a run fails, read the failed job before starting it again. A failure in `prepare` names what it refused; a runner or network error can be rerun with `gh run rerun <run id> --failed`. A rerun scores with the commit of `main` the run first picked, and `publish` refuses it if a reigning record it claims has moved since: start a new run then. A lost held-out or reported-only job does not hold the result. Once the run has opened its extras pull request, do not rerun such a job: the page shows it as a gap, and the `extras` job refuses to run again. If all of them were lost, `extras` fails and opens nothing, and rerunning the failed jobs can still publish them. A run that claims a record keeps its place in the line until these jobs have ended, as before.

## Results and reigning records

An official result arrives as its own pull request that adds `board/results/<id>.json`. The official run's `publish` job opens it, in one of two ways:

- **As the results App**, once it is set up ("The results App" below). All four required checks start by themselves. If the run moved a reigning record and the submission was not merged yet, they fail on the result bindings: merge the submission, then close and reopen the results pull request.
- **As `github-actions[bot]`**, with the workflow token, while the App is not set up or gave no token (the run then shows a warning). A maintainer has to close and reopen it, as the next paragraph says.

GitHub starts no workflow on `pull_request_target` for a pull request opened with the workflow token, so a results pull request gets no `checks` run at all (seen on #108), and its `tests`, `gonogo` and `build` runs, on `pull_request`, wait for approval. A maintainer therefore closes and reopens the results pull request: that fires both events as the maintainer, so all four required checks run without an approval step, against the current `main`. Approving the waiting runs never produces `checks`, so it cannot make the pull request mergeable. GitHub rebuilds the pull request's merge commit in the background, and runs started before it has use the old one: if they fail the same way, check that the pull request's merge commit is now on the current `main` (`gh api repos/<owner>/<repo>/pulls/<n> --jq .base.sha`), then close and reopen it once more. Running those workflows by hand with `workflow_dispatch` does not help: such runs do not count toward required status checks. A results pull request that moves a reigning record also changes `board/leaders.json`, and so re-pins the manifest.

When a run moves a reigning record, merge the submission's pull request first, unchanged since the evaluated commit, then the results pull request ([`RULES.md`](RULES.md), "What a result is bound to"). Then close and reopen the results pull request, unless its checks started after that merge and passed. Do not approve waiting runs instead: they would check it without the submission on `main`. A deliberate rerun (the `rerun` input of `official.yml`) replaces a result whose submission is already merged, so there is nothing to merge first; the new record names the run it replaces in `previous_run_url` and `previous_envelope_sha256`, and the entry page links it.

**A claim on a merged entry.** The author of an entry merged without `claims` may ask for a run that claims some of its tasks. Check that the request comes from an account in the entry's `authors`, then start a rerun that names the tasks:

```sh
gh workflow run official.yml --repo unitaryfoundation/decoder-challenge --ref main -f pr_number=<n> \
  -f commit_sha=<head of that pull request> -f submission_id=<id> -f rerun=true -f claim_tasks="<task> <task>"
```

It waits in the line of claiming runs, draws fresh seeds and counts as an attempt, also where a plain rerun would be free. `prepare` refuses it if `submissions/<id>/` has changed since its result, if `submission.json` already claims a task, or if the entry already won a record this way. The run replaces the whole result, so a second one must name the tasks of the first as well.

### The results App

A GitHub App of the organization, used only by the `publish` job of `official.yml`, to push the `results/` branch and open the pull request. The job asks for a token that reaches this repository alone and ends with the job. To set it up, an organization owner:

1. **Creates the App** under the organization's Settings, Developer settings, GitHub Apps, New GitHub App. Any name and homepage URL; under Webhook, clear "Active". Repository permissions: Contents "Read and write" and Pull requests "Read and write", and nothing else (GitHub adds Metadata "Read-only"). Installable "Only on this account". Then note its Client ID (it starts with `Iv`), and generate a private key, which downloads a `.pem` file.
2. **Installs it** from the App's Install App page, on "Only select repositories": this one. Do not add it to the bypass list of the ruleset on `main`.
3. **Prepares the environment** in this repository's Settings, Environments: `official-results`. An official run may have created it already, with no protection. Under "Deployment branches and tags" choose "Selected branches and tags" and add the branch `main`, before adding the key. Add no reviewers, wait timer or custom protection rule.
4. **Adds the credentials to that environment**, not to the repository: the environment secret `RESULTS_APP_PRIVATE_KEY`, the whole `.pem` file, and then the environment variable `RESULTS_APP_CLIENT_ID`, the Client ID. Then delete the downloaded file.

The next official run uses it. To stop using it, delete the variable. To replace the key, generate a new one, update the secret, then delete the old key in the App's settings.

### After the merge

Every Monday, `.github/workflows/rescore.yml` re-scores each result on the board, with its `board/extras/<id>.json`, from its archived arrays (`evaluator/rescore_board.py`). It never changes the board. If a result links no archive, or its archive is gone, altered or no longer gives the published envelope, the job opens or updates the issue "A board result no longer re-scores"; close it by hand once a later run passes. The entry pages show the last outcome. After a change to how the evaluator judges a result, start the job by hand (`gh workflow run rescore.yml --ref main`), since it re-scores old results with the evaluator on `main`.

## The board

`site/build.py` builds the board into a directory with the standard library only:

```sh
python3 site/build.py --out "$(mktemp -d)"
```

That build needs no network and uses system fonts. `--fonts` also downloads the web fonts pinned in `site/site_fonts.py` and serves them with the pages, as the deploy does. They are not committed, since the repository takes no binary files.

`.github/workflows/site.yml` builds it on every push to `main` and deploys it to GitHub Pages. The built site is never committed. Add or update tests in `tests/test_site.py` for every change to the board.

### Fieldnotes

`fieldnotes/` holds short research notes (at most 32 KiB each): negative results, failed literature reimplementations, off-board pilot runs, and timing notes. Fieldnotes are published on the board under `fieldnotes.html` with a banner marking them as author text, never evaluated or verified by the official evaluator.

- **Filename:** `fieldnotes/YYYY-MM-DD-<slug>.md` (lowercase hyphen slug).
- **Frontmatter:** YAML block with `title`, `author` (as `"@handle"` matching the PR opener on new notes), and optional `date`, `kind` (`negative-result`, `pilot`, `timing`, `note`), and `related_tasks` (list of ranked task names from `suite/suite.json`).
- **Corrections:** mark later numeric updates as dated corrections rather than silently replacing published figures, and link run URLs, commands, commits, or seeds when citing measurements.

## Pull request descriptions

The prose check reads the description and every line a pull request adds. It refuses:

- a repository path that does not exist in the pull request's tree;
- an absolute local path, or a never-committed directory, such as build output or the virtual environment, cited as evidence;
- the name of a Unitary Foundation repository that is not public;
- leftover scaffolding: HTML comments, unticked checklist boxes and to-do markers, and in the description any of the template's `<...>` placeholders left unfilled. Outside code, any `<...>` that is not an HTML tag, a link or an e-mail address counts as one; in code, a span made of placeholders alone, such as `<module>:<attribute>`, does, and so does any placeholder in the Local check paragraph. A path or flag with a placeholder in code, such as `submissions/<id>/`, is ordinary prose.

Run it locally with `python3 verify/check_prose.py --root . --base origin/main --body-file <pr-body.md> --pr-author <your-login>`.

## Copied files

Files copied from unitaryfoundation/synthesis-challenge or unitaryfoundation/qldpc-challenge start with a provenance header:

```text
# Provenance: copied from unitaryfoundation/<repo>
#   path: <path upstream>
#   commit: <full commit>
#   adapted: <what changed here>
```

Keep the header accurate when you change such a file, and add one to any file you copy. The weekly `drift` workflow (`verify/check_upstream_drift.py`) compares each copied file with its source upstream and opens an issue when the source changed; it never changes a pin.
