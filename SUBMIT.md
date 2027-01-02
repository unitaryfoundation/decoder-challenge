# How to submit a decoder

**Submissions are open on the frozen suite, version 0.2.0.** Its shot budgets, caps and baselines no longer change, as the status note at the top of [RULES.md](RULES.md) says. A claim counts toward the attempt cap of three per task and time category, and attempts made under version 0.1.0 do not count. An entry with a v0.1 result keeps it and needs no new run ("From v0.1 to v0.2" there).

The rules are in [RULES.md](RULES.md). This page is the practical part.

## 1. Write the decoder

A decoder is a [`sinter.Decoder`](https://github.com/quantumlib/Stim/tree/main/glue/sample) in pure Python. Only `compile_decoder_for_dem` is called:

```python
import numpy as np
import sinter


class MyCompiled(sinter.CompiledDecoder):
    def __init__(self, dem):
        self.num_obs = dem.num_observables
        ...

    def decode_shots_bit_packed(self, *, bit_packed_detection_event_data):
        shots = len(bit_packed_detection_event_data)
        predictions = np.zeros((shots, (self.num_obs + 7) // 8), dtype=np.uint8)
        ...
        return predictions  # uint8, bit-packed little-endian, padding bits zero


class MyDecoder(sinter.Decoder):
    def compile_decoder_for_dem(self, *, dem):
        return MyCompiled(dem)


decoder = MyDecoder()
```

It runs on one CPU, with no network and a read-only file system, inside the pinned image built from [`container/`](container/). NumPy and SciPy use one BLAS thread there. Only the packages listed there are available. If your method needs a public compiled package that is not among them, ask for it with the [package request form](https://github.com/unitaryfoundation/decoder-challenge/issues/new?template=5-package-request.yml): approved packages can join the image, and [RULES.md](RULES.md) ("Compiled packages") says what one needs. The image also holds `onnxruntime` 1.28.0, for small neural networks: ship the weights only and build the network in Python, because serialized models such as `.onnx` files are not allowed. Set `intra_op_num_threads` and `inter_op_num_threads` to 1 in its `SessionOptions`, or it starts a thread for every core it sees and they compete for your one CPU. [`examples/onnxruntime/`](examples/onnxruntime/) is a small working example: `train.py` writes its weights, and `decoder.py` builds the network in memory and decodes. The `onnx` package is not in the image, so copy `onnx_graph.py` into your entry if you need it: it can build attention and convolution layers too. If your weights are ordinary floats, run every sum in onnxruntime and not in NumPy, whose sums can change with the other shots in the call and so fail the determinism check. Do not ship compiled code in your entry. The decoder may be split into several modules in its directory, each at most 1 MB and at most 2 MB in total. Weights may be shipped as `.npz` (write them with `numpy.savez` or `numpy.savez_compressed`) or `.safetensors` (with `safetensors.numpy.save_file`), at most 10 MB in total, and loaded from the decoder's own directory. Pickles and binaries are not allowed: every array must have a bool, integer, float or complex dtype, and an `.npz` may decompress to at most 200 MB.

The pull-request checks parse every `.py` file without running it. Each must be valid Python, and the decoder module must bind the decoder by name, not through a star import. The checks refuse calls to `exec` and `eval`, imports of `pickle` and `marshal`, `allow_pickle=True`, and loading a compiled library through `ctypes`. `cli/decoder.py format` runs the same check.

Passing these checks does not show that an entry keeps every rule. A person checks the following by reading the pull request:

- a neural network is readable in the entry's Python, not shipped as a serialized model;
- weight files hold only parameters and lookup tables;
- the declared `training_regime` fits how the decoder was made.

A decoder must give the same predictions for the same shots, whatever their order, so seed any randomness from the shots themselves. An official run decodes a random tenth of the shots again on their own, and each must get the same prediction ([RULES.md](RULES.md), "Decoding shots again"). So a prediction must not depend on the other shots of the call or on how many there are. Watch for floating-point sums over a batch, which can round differently at another batch size.

## 2. Test it locally

The contributor CLI, [`cli/decoder.py`](cli/decoder.py), runs locally what the pull-request workflows run. It needs [uv](https://docs.astral.sh/uv/), git and, for `preflight` and `bench`, Docker. Every command takes `--json`, which prints one JSON document on stdout for an agent to read.

```sh
uv run cli/decoder.py setup                          # .venv, the board at the pinned commit, the suite
uv run cli/decoder.py targets                        # each task's reigning record, its LFR, cap and MDE
uv run cli/decoder.py new my-decoder --author @your-github-handle \
  --method "what the decoder does, in a sentence"    # scaffold submissions/my-decoder/; add
                                                     # --agent-model and --agent-harness if AI helped
# ... write the decoder in the new entry's decoder.py ...
uv run cli/decoder.py bench my-decoder --plan        # how many shots a comparison needs; decodes nothing
uv run cli/decoder.py bench my-decoder               # against the reigning record, on the same local shots
uv run cli/decoder.py format my-decoder              # refresh artifact.sha256, canonical submission.json
uv run cli/decoder.py preflight my-decoder           # the validity checks and a draft run in the worker image
uv run cli/decoder.py pr my-decoder --tries "..."     # draft the pull-request description
git add submissions/my-decoder && git commit -m "Add my-decoder"
uv run cli/decoder.py check my-decoder --author @your-github-handle --body-file build/cli/pr-body-my-decoder.md  # the pull-request checks, as CI runs them
```

- **`setup`** creates `.venv` from the hash-locked requirements, clones qldpc-challenge into a gitignored working folder (or uses `--board PATH`) at the commit pinned in `suite/suite.json`, and builds the suite, which fails on any difference from `suite/tasks/MANIFEST.json`.
- **`new <id>`** writes `decoder.py`, a working serial BP+LSD-0 `sinter.Decoder` to replace with your method, and a `submission.json` in canonical form that passes `verify/check_submissions_format.py`. It enters every `qldpc-memory` task by default; `--track`, `--task`, `--claim`, `--regime`, `--agent-model` and `--agent-harness` set the other fields.
- **`preflight <id>`** pulls the worker image pinned in `suite/suite.json`, or builds it from `container/` while none is pinned (or if it cannot be pulled, or on a machine that is not x86-64), then runs `evaluator/official.py prepare`, `evaluator/evaluate.py checks` and `evaluator/evaluate.py task` on every declared task, as `.github/workflows/preflight.yml` does: 50 shots per basis, seed 20261219, a 900 s cap. `--task` and `--shots` narrow or widen it. It prints the validity gates, each task's pooled LFR with its 95% interval next to the reigning record, and the time scaled to the task's full shot budget against its nominal cap. The figures are draft and never reach the board.
- **`bench <id>`** compares your decoder with the reigning record while you work on it. Both decode the same draft shots through `evaluator/evaluate.py task`, 500 per basis unless you pass `--shots`. It says in words whether yours did better, then prints each failure rate with its 95% interval, the paired wins, losses and p-value, the relative reduction and the discordance ratio r, pooled and per basis, and your decoder's time as a multiple of serial BP+LSD-0's, which the cap limits to 10. It also gives the chance of a significant record at the full budget, as a range over the reduction's 95% interval. `--task` picks a task, and `--out DIR` keeps the results, which are otherwise deleted. A slow decoder takes minutes per task. Every figure is a local draft: none is an official result, and the seeds of official runs are never used.
  - **How many shots.** Before it decodes, `bench` says how small an improvement this many shots usually detect, and how many shots a 20% and a 10% reduction need, from the opponent's official failure rate. `--plan` prints only that. On most tasks 500 shots per basis show only large differences. `--seeds N` decodes `--shots` on each of N seeds and pools them all, which is worth as much as one run of N times the shots, and the time cap applies to each seed on its own. If a decoder fails on one seed, no result is given.
  - **Confirm what you picked.** The figures are too good for a variant you picked as the best of several on the same shots, or if you kept adding seeds until they looked good. Choose the number of shots first, then confirm the variant once on new shots, with the `--seed` that `bench` names at the end.
  - **Another opponent.** `--against baseline` compares with the task's best pinned baseline, `--against <entry id>` with any entry in `submissions/`, and `--against <directory>` with another local draft, a directory with a `submission.json` and its decoder. An entry with an official result must still have the files that were judged. `<id>` can be a merged entry too. One that holds the record itself is compared with the best pinned baseline.
  - **Without the container.** `--unsandboxed` needs no Docker, but the code then has your files and network. It is only for code you wrote: an unmerged draft against a pinned baseline or another draft that shares an author. It is refused for every merged entry, yours included: copy yours to a new id to work on a variant.
- **`targets`** reads the reigning records from `board/leaders.json`, their LFR from `board/results/` or `freeze/main_run.json`, and the budgets from `suite/suite.json`. The MDE is the smallest relative reduction that becomes a significant record with 80% probability at that budget, for a discordance ratio r of 0.3 and of 1 ([RULES.md](RULES.md), "Shot budgets"), and "-" where no reduction up to r, the most that can occur, gets there. At the frozen budgets a significant record needs roughly a 7–31% reduction of the initial record's LFR, depending on the task and on r. From v0.3 the rule is looser ([RULES.md](RULES.md), "Significant records"), and `targets` and `bench` follow the suite version in force.
- **`pr <id>`** fills `.github/pull_request_template.md` from `submission.json`, the format check, which it runs, and the last preflight, if that preflight ran the files now in `submissions/<id>/`, and writes it to `build/cli/pr-body-<id>.md` for `gh pr create --body-file`. The AI assistance field names the model and tool from `provenance`; when `provenance` names neither, it keeps its placeholder unless you pass `--no-ai` to state that no AI helped.
- **`check [<id>]`** runs `verify/run_pr_checks.py` on your committed branch against `origin/main`, using the description `pr` wrote (or `--body-file`) and the GitHub login passed with `--author`. `--offline` skips the authorship and prose checks. Without explicit `--author` (or without `--body-file` / a saved `pr` draft), those checks are skipped and the run is marked partial with a non-zero exit status rather than defaulting to `submission.json`'s `authors[0]` or an unfilled template.
- **`hooks`** makes git run `.githooks/pre-push`, which runs `check --offline` on each commit a push sends, before the push, and lets a branch deletion through.

The `Makefile` wraps the same commands: `make setup`, `make preflight ID=<id>`, `make bench ID=<id>`, `make check ID=<id>`, `make targets`, `make test`, `make site`.

To try a decoder on the benchmark's circuits and error models without building anything, download the [dataset of suite version 0.2.0](https://github.com/unitaryfoundation/decoder-challenge/releases/tag/dataset/v0.2.0) (12 MB). Its README shows how. The checks here need the built suite.

What the CLI runs, by hand. `uv pip` and `uv run` use an active virtual or conda environment before the checkout's `.venv`, so deactivate any other environment first (`deactivate`, `conda deactivate`), or clear it for this shell as the first line does, with `UV_PYTHON` and `UV_SYSTEM_PYTHON`, which point uv at another interpreter. A cleared environment's interpreter can stay first on `PATH`, so the commands that need its packages use `uv run python`, never a bare `python`:

```sh
unset VIRTUAL_ENV CONDA_PREFIX UV_PYTHON UV_SYSTEM_PYTHON
uv venv --python 3.12 .venv
uv pip install --require-hashes -r container/requirements.txt -r suite/requirements-build.txt
git clone --filter=blob:none --no-checkout https://github.com/unitaryfoundation/qldpc-challenge ../qldpc-challenge
uv run python suite/build.py --board ../qldpc-challenge
docker build -t decoder-challenge-worker:local -f container/Dockerfile .

# uv pip and uv run use the .venv in this directory; output goes to a scratch directory.
out=$(mktemp -d)

# The validity checks: the single-fault gate, the smoke checks, determinism. They read the declared
# tasks from submission.json (step 3); before you have one, pass --tasks <track>.<code> [...].
uv run python evaluator/evaluate.py checks --submission submissions/my-decoder \
  --decoder decoder:decoder --regime general --out "$out/check"

# One task at a few thousand shots, against the current reigning record (a local draft run).
uv run python evaluator/evaluate.py task --submission submissions/my-decoder \
  --decoder decoder:decoder --regime general --task qldpc-memory.72-12-6 --stage A \
  --shots 2000 --cap-seconds 3600 --draft-seed 1 --out "$out/check"
```

An official run also times your decoder one shot at a time ([RULES.md](RULES.md), "Single-shot times"). Add `--shot-times` to the last command to see those figures, in `result.json`. It can take 22 minutes more. Add `--redecode` to decode a tenth of the shots again and compare, as an official run does from v0.2: `redecode` in `result.json` says whether every prediction was the same.

An official run also scores a `general` entry on a few codes drawn from the public pool in [`suite/held_out.json`](suite/held_out.json) ([RULES.md](RULES.md), "Held-out codes"). To try your decoder on one of them:

```sh
uv run python suite/build.py --board ../qldpc-challenge --held-out qldpc-memory.48-8-6-b
uv run python evaluator/evaluate.py held-out --submission submissions/my-decoder \
  --decoder decoder:decoder --code qldpc-memory.48-8-6-b --shots 50 --draft-seed 1 --out "$out/check"
```

## 3. Open a pull request

Add one directory, `submissions/<id>/`, and change nothing else. `<id>` is lowercase letters, digits and hyphens. The directory holds your `.py` files, any weights, and a `submission.json`:

```json
{
 "schema_version": "0.1",
 "challenge_id": "qec.decoder",
 "challenge_version": "0.2.0",
 "track_id": "qldpc-memory",
 "task_ids": [
  "qldpc-memory.72-12-6@0.2.0",
  "qldpc-memory.56-6-7@0.2.0",
  "qldpc-memory.48-4-7@0.2.0"
 ],
 "claims": [
  "qldpc-memory.72-12-6"
 ],
 "submission_id": "my-decoder",
 "authors": [
  "@your-github-handle"
 ],
 "decoder": "decoder:decoder",
 "training_regime": "general",
 "artifact": {
  "kind": "python-module",
  "path": "decoder.py",
  "sha256": "<sha256 of decoder.py>"
 },
 "provenance": {
  "source_repository": "https://github.com/you/your-repo",
  "source_revision": "<commit>"
 }
}
```

The file must be exactly `json.dumps(doc, indent=1, ensure_ascii=False)` plus one newline. The PR checks reject any other formatting.

- **`training_regime`:** `general` if the decoder works from the detector error model alone, or `instance_specific` if it was tuned or trained on these tasks. The two are ranked separately.
- **`track_id`:** `qldpc-memory`, `surface-memory` or `color-memory` when every task is on that track, or `all` for an entry on several tracks.
- **`challenge_version`:** the suite version in force, `version` in [`suite/suite.json`](suite/suite.json). When a new version comes into force, change it and the ending of each task id in any entry that has no official result yet. An entry that has one keeps its version.
- **`task_ids`:** the tasks the entry is evaluated on, each with `@` and the challenge version.
- **Time categories:** a task name ending in `.1x`, such as `qldpc-memory.72-12-6.1x`, is that task for decoders within 1× serial BP+LSD-0's time, with its own record and its own three attempts. A fast decoder may name, and claim, a task both with and without `.1x`. You can also enter the same decoder later for the other one, as a new entry with its own id. `bench` and `preflight` say so when an entry fits the category it does not name. Aim for 0.9× or less, because the limit is 1.05× over all shards ([RULES.md](RULES.md), "Time categories").
- **`claims`:** task names without a version: the tasks on which you claim a significant record, if any. A claim is fixed when the official run starts and counts as one of your three attempts per task. Your first three claims per task that stop early use none, and each later one uses one ([`RULES.md`](RULES.md), "Early stop"). Leave it out to be listed as a valid entry without a claim. You can still claim later, without changing the entry: comment on its merged pull request, from an account in `authors`, and name the tasks. A maintainer then starts a new official run, which counts as an attempt like any other claim and replaces the entry's result.
- **`authors`:** must include the GitHub account that opens the pull request. If an AI model helped, name it in `provenance.agent_model` and the tool in `provenance.agent_harness`, not as an author.
- **`provenance.paper` and `provenance.kind`:** optional. `paper` is an `https://` link to the paper your method comes from, best its arXiv page or `https://doi.org/` link. `kind` is `original` for your own method, `reimplementation` for a published one, or `extension` for a published one that you changed or combined with others. The entry's page shows both as your own statement. Only their form is checked. The CLI's `new` takes `--paper` and `--kind`.

The pull request checks run without secrets: the trust-boundary checks and a preflight that runs your decoder for a few shots on every task in `task_ids`, on public development data. When they pass, a maintainer starts the official run on your pull request's commit. Its result arrives as a separate pull request that adds your entry to the board. That result records the commit and a digest of your `submissions/<id>/` directory, so do not push to your pull request after the official run starts: a check on `main` refuses a merged directory that differs from the one evaluated, and a changed entry needs a new official run. If your entry becomes a reigning record, a maintainer merges your pull request first and the results pull request after it.

## 4. Optional: a note on your entry

You may describe how the decoder works in `notes/<id>.md`, a Markdown file named after your entry's `submissions/<id>/`. The entry's page on the board shows it under "Notes from the authors", labelled as your own text, not something the evaluator checked. Open it as a separate pull request once your entry is on `main`, because a submission pull request carries nothing outside `submissions/<id>/` and the scope check refuses one that adds a note. The note's pull request must be opened by one of the entry's `authors`, as for the submission: the authorship check refuses a note added, changed or removed by anyone else except a maintainer, who may moderate any note. A maintainer reviews it.

- **Format:** a regular UTF-8 file of at most 32 KiB.
- **Markdown:** headings (`#` to `####`), paragraphs, bullet lists, `**bold**`, inline code, code blocks fenced with three backticks, and links to absolute `https://` or `http://` URLs. Everything else is shown as literal text, including raw HTML, images (`![alt](url)`), relative links, other link schemes, `~~~` fences, numbered lists and links whose URL contains parentheses.
- **Prose check:** `verify/check_prose.py` reads the note as it reads a pull request description. Cite only paths that exist in this repository, name and pin any external source, and leave no HTML comments or to-do markers.
