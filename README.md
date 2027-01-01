# Decoder Challenge

An open, automatically evaluated leaderboard for quantum error-correction decoders. A submission is a decoder, a `sinter.Decoder` in pure Python. The evaluator runs it in an isolated container on fresh shots of pinned memory experiments, and ranks it by block logical failure rate, pooled over both memory bases.

**[The board](https://unitaryfoundation.github.io/decoder-challenge/)** · **[Submit a decoder](SUBMIT.md)** · **[Rules](RULES.md)** · **[Guide for AI agents](AGENTS.md)** · [Tracks](TRACKS.md) · [Contributing](CONTRIBUTING.md) · [FAQ](https://unitaryfoundation.github.io/decoder-challenge/faq.html)

[![codes](https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Funitaryfoundation.github.io%2Fdecoder-challenge%2Fstats.json&query=%24.base_tasks&label=codes&color=blue)](https://unitaryfoundation.github.io/decoder-challenge/)
[![submissions](https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Funitaryfoundation.github.io%2Fdecoder-challenge%2Fstats.json&query=%24.submissions&label=submissions&color=blue)](https://unitaryfoundation.github.io/decoder-challenge/)
[![significant records](https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Funitaryfoundation.github.io%2Fdecoder-challenge%2Fstats.json&query=%24.significant_records&label=significant%20records&color=brightgreen)](https://unitaryfoundation.github.io/decoder-challenge/)
[![draft](https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Funitaryfoundation.github.io%2Fdecoder-challenge%2Fstats.json&query=%24.draft&label=draft&color=lightgrey)](https://unitaryfoundation.github.io/decoder-challenge/)

The badges are rendered by shields.io from the live board's `stats.json`, so they follow every merged result without a committed image. Their colours are fixed and carry no meaning. They lag it by a few minutes: the board is rebuilt and deployed after the merge, and shields.io and GitHub's image proxy cache each badge. The `draft` badge reads `true` until the suite is frozen.

This README summarizes the rules. [RULES.md](RULES.md) and the evaluator in `evaluator/` are binding.

**Status: frozen.** Version 0.2.0 of the suite is in force: its tasks, shot budgets, caps, baselines and significance rules no longer change. A result judged under version 0.1.0 keeps its verdict. A result labelled `draft` was judged before the v0.1 freeze and stays on the board as history. [CHANGELOG.md](CHANGELOG.md) lists what each version judged results by.

## Tasks

Every circuit is a memory experiment from [`unitaryfoundation/qldpc-challenge`](https://github.com/unitaryfoundation/qldpc-challenge), read at the commit pinned in [`suite/suite.json`](suite/suite.json), except the color code's, which [`suite/color_code.py`](suite/color_code.py) generates. It has as many rounds as the code distance. Its noise is that board's uniform circuit-level recipe, rescaled to the task's physical error rate p. Every task runs in the X and the Z memory basis, with the shots split equally between them.

| Track | Code | p | Rounds | Role | First record, 10x | First record, 1x | Shots per basis, 10x | Shots per basis, 1x |
| --- | --- | ---: | ---: | --- | --- | --- | ---: | ---: |
| `qldpc-memory` | `[[72,12,6]]` bivariate bicycle | 0.004 | 6 | ranked | Relay-BP, 2.21% | Relay-BP `relay_nconv5` | 530 | 4,250 |
| `qldpc-memory` | `[[56,6,7]]` two-block group-algebra | 0.004 | 7 | ranked | Relay-BP, 0.68% | Relay-BP `relay_nconv5` | 670 | 4,430 |
| `qldpc-memory` | `[[48,4,7]]` generalized bicycle, one flag | 0.0035 | 7 | ranked | Relay-BP, 0.89% | Relay-BP `relay_n3_g035_bb` | 1,070 | 7,000 |
| `surface-memory` | `[[49,1,7]]` rotated surface code | 0.002 | 7 | ranked, reference | EBP+PyMatching, 0.35% | EBP+PyMatching | 9,400 | 60,300 |
| `qldpc-memory` | `[[102,8,6]]` planar code with open boundaries | 0.0035 | 6 | ranked | Relay-BP `relay_n30_g010_sf` | Relay-BP `relay_n1_g035_sf` | 560 | 3,750 |
| `qldpc-memory` | `[[130,14,6]]` lifted-product code | 0.003 | 6 | ranked | Relay-BP | Relay-BP `relay_n1_g010_bb` | 680 | 4,570 |
| `qldpc-memory` | `[[90,4,9]]` code with weight-5 checks | 0.0045 | 9 | ranked | not ranked | Relay-BP `relay_n1_g035_sf` | - | 2,130 |
| `qldpc-memory` | `[[104,30,8]]` pair-partition code with weight-8 checks | 0.003 | 8 | ranked | not ranked | Relay-BP `relay_n1_g035_sf` | - | 740 |
| `color-memory` | `[[37,1,7]]` triangular 2D color code | 0.003 | 7 | ranked | Relay-BP `relay_n10_g065_sf` | VibeLSD `vibelsd_l32_m1` | 1,310 | 8,780 |
| correctness gate | single-fault checks on `[[25,1,5]]`, `[[30,4,6]]` and the declared tasks, and a 20-shot `[[72,12,6]]` smoke check | | | not ranked | | | | |

A task can have two records, one per time category: the most accurate decoder within 10× serial BP+LSD-0's time (10x), and the most accurate within 1× (1x).

Each figure is the block logical failure rate of a v0.1 task's best pinned baseline on the held-out shots of the confirm run that pinned it (`max_iter` 30, both bases pooled), recorded in [`freeze/main_run.json`](freeze/main_run.json). The other first records were picked by tuning runs and get their rates from their first official runs. The nominal time cap is 9,000 s per task. Each official job scales it to its own runner: in the 10x category the cap is 10× the wall-clock of serial BP+LSD-0 on the task's shot budget, measured in the same job, on the same CPU. [RULES.md](RULES.md), "Shot budgets", gives the smallest improvement each task can detect.

The pinned baselines are serial BP+LSD-0 and BP+OSD-0 on every task, Relay-BP on the qLDPC and color code tasks, and PyMatching, BeliefMatching and EBP+PyMatching (matching with extrinsic BP weights) on the surface task ([`baselines/baselines.py`](baselines/baselines.py)). [TRACKS.md](TRACKS.md) gives each task's circuit, noise, model size, budget and baselines in full.

## What counts

- **Valid:** on a task, the entry passes the single-fault gate (at least 98% over the declared tasks' groups together and 90% in each), returns correctly shaped output and passes the smoke check, is deterministic and consistent under shot permutation, finishes within the cap, and beats the all-zeros decoder. The single-fault gate runs on `[[25,1,5]]` and the declared `qldpc-memory` tasks for a `general` entry, and on the declared tasks alone for an `instance_specific` one. A `general` entry also passes public smoke checks on codes outside the ranked tasks. Valid entries are listed on the board.
- **Ranked:** the block logical failure rate, the fraction of shots in which any logical observable is predicted wrongly, pooled over both bases. Wall-clock, peak memory, the per-round failure rate and the memory quop proxy are reported, never ranked.
- **Significant record:** a valid entry that replaces the reigning record. On fresh shots (seed A), a one-sided paired exact test against the reigning record on the same shots rejects under Holm–Bonferroni at family-wise α = 0.01 over the ranked tasks of its time category: 7 at 10x and 9 at 1x. The relative LFR reduction is at least 5% on seed A and on seeds A and B pooled. The same test rejects at one-sided α = 0.05 on a second fresh seed (seed B). In each memory basis, the entry fails at most 5% more often than the reigning record. Each author has at most three official attempts per task, time category and task version (shared across both training regimes); the first three claims that stop early use none.
- **General and instance-specific:** every submission declares `general` (it works from the detector error model alone) or `instance_specific` (it was tuned or trained on these tasks). The two are ranked separately. A `general` record also replaces the `instance_specific` leader if it passes the same test against that leader too.

## Check a decoder locally

```sh
# uv pip and uv run use an active virtual or conda environment before the .venv in this directory:
# deactivate it first (deactivate, or conda deactivate), or clear it for this shell, with the variables
# that point uv at another interpreter. A cleared environment can stay first on PATH, so the commands
# that need its packages use uv run python, never a bare python.
unset VIRTUAL_ENV CONDA_PREFIX UV_PYTHON UV_SYSTEM_PYTHON
uv venv --python 3.12 .venv
uv pip install --require-hashes \
  -r container/requirements.txt -r suite/requirements-build.txt -r tests/requirements.txt
git clone --filter=blob:none --no-checkout https://github.com/unitaryfoundation/qldpc-challenge ../qldpc-challenge
uv run python suite/build.py --board ../qldpc-challenge
docker build -t decoder-challenge-worker:local -f container/Dockerfile .

# Local output goes to a scratch directory outside the repository.
out=$(mktemp -d)

# The validity checks, then one task against the current reigning record (a local draft run).
uv run python evaluator/evaluate.py checks --submission submissions/my-decoder \
  --decoder decoder:decoder --regime general --out "$out/check"
uv run python evaluator/evaluate.py task --submission submissions/my-decoder \
  --decoder decoder:decoder --regime general --task qldpc-memory.72-12-6 --stage A \
  --shots 2000 --cap-seconds 3600 --draft-seed 1 --out "$out/check"

# The format and repository checks a pull request runs.
python3 verify/check_submissions_format.py --files submissions/my-decoder
python3 verify/run_pr_checks.py --root . --base origin/main --author <your-login> --body-file <pr-body.md>

# The tests and the board.
uv run python -m pytest -q tests
python3 site/build.py --out "$out/site"
```

[SUBMIT.md](SUBMIT.md) walks through writing the decoder and its `submission.json`.

## Pull requests

A submission pull request adds one new directory, `submissions/<id>/`, and changes nothing else. It holds `submission.json`, the decoder's `.py` modules (each at most 1 MB, at most 2 MB in total) and optional `.npz` or `.safetensors` weights (at most 10 MB in total). An entry is never edited or deleted after merge; a correction is a new submission with a new id. The pull request author must be listed in `authors`. AI help is declared in `provenance.agent_model` and `provenance.agent_harness`, never as an author.

CI checks out the base branch as a trusted tree and runs every check from there against the pull request:

- **scope:** one new submission, and never submission data together with trusted code;
- **authorship:** the pull request author is listed, and only maintainers add baselines;
- **size and blobs:** every file within its size cap, and no binary or archive except a submission's weights;
- **format:** `submission.json` in its canonical formatting, and weights that hold only plain numeric or bool arrays;
- **prose:** the pull request body cites only paths a reader can open;
- **validator integrity:** every trusted file matches `verify/validator_manifest.json`;
- **result bindings:** every result on the board matches the submission directory it evaluated.

A preflight then runs the decoder for a few shots on every task in `task_ids`, on public development data. When the checks pass, a maintainer starts the official run on the pull request's commit, and its result arrives as a separate pull request. Do not push to a submission pull request after its official run starts.

Changes to the challenge itself (the evaluator, the runner, the suite, the baselines, the checks and the board) follow [CONTRIBUTING.md](CONTRIBUTING.md).

## Layout

| Path | What it is |
| --- | --- |
| `suite/` | the suite definition, its builder, and the manifest pinning every circuit and model by SHA-256 |
| `baselines/` | the pinned baselines: serial BP+LSD-0 and BP+OSD-0, Relay-BP, PyMatching, BeliefMatching and EBP+PyMatching |
| `container/`, `runner/` | the worker image, the hardened sandbox, the output contract and the go/no-go check |
| `hostile/` | decoders that misbehave, which the go/no-go check must contain |
| `evaluator/` | the trusted evaluator: validity checks, official runs and the significance rule |
| `verify/` | the pull-request checks and the pinned manifest of trusted files |
| `freeze/` | the measurements that fixed the frozen values |
| `board/`, `site/` | reigning records, the attempt ledger, official results, and the static board built from them |
| `submissions/` | every entry, the pinned baselines included |
| `tests/` | the evaluator, check, workflow and board tests |

## Citing

Cite the challenge as [`CITATION.cff`](CITATION.cff) gives, and name the commit or date you read the board at, since the board changes with every merged pull request. Cite an entry by its `submissions/<id>/` path. Say so when a result you cite is labelled draft.

Licensed under the [Apache License 2.0](LICENSE).

## Fieldnotes

Negative results, failed literature reimplementations and off-board pilot runs live in [`fieldnotes/`](fieldnotes/) and are published on the board under `fieldnotes.html`. They are author text, never evaluated or verified by the official evaluator; see [`CONTRIBUTING.md`](CONTRIBUTING.md) for the format.
