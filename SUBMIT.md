# How to submit a decoder

**Submissions are open on draft values.** The suite is not frozen yet: shot budgets, caps and the baselines' iteration count can still change, and every result is labelled `draft` until the freeze, as the status note at the top of [RULES.md](RULES.md) says. A draft significant record is shown on the board but never replaces a reigning record, and draft attempts do not count toward the attempt cap once the suite is frozen.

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

It runs on one CPU, with no network and a read-only file system, inside the pinned image built from [`container/`](container/). Only the packages listed there are available. The decoder may be split into several modules in its directory, each at most 1 MB and at most 2 MB in total. Weights may be shipped as `.npz` (write them with `numpy.savez` or `numpy.savez_compressed`) or `.safetensors` (with `safetensors.numpy.save_file`), at most 10 MB in total, and loaded from the decoder's own directory. Pickles and binaries are not allowed: every array must have a bool, integer, float or complex dtype, and an `.npz` may decompress to at most 200 MB.

A decoder must give the same predictions for the same shots, whatever their order, so seed any randomness from the shots themselves.

## 2. Test it locally

```sh
uv venv --python 3.12 .venv
uv pip install --require-hashes -r container/requirements.txt -r suite/requirements-build.txt
git clone --filter=blob:none --no-checkout https://github.com/unitaryfoundation/qldpc-challenge ../qldpc-challenge
uv run python suite/build.py --board ../qldpc-challenge
docker build -t decoder-challenge-worker:local -f container/Dockerfile .

# uv pip and uv run use the .venv in this directory; output goes to a scratch directory.
out=$(mktemp -d)

# The validity checks: the single-fault gate, the smoke check, determinism.
uv run python evaluator/evaluate.py checks --submission submissions/my-decoder \
  --decoder decoder:decoder --regime general --out "$out/check"

# One task at a few thousand shots, against the current reigning record (draft).
uv run python evaluator/evaluate.py task --submission submissions/my-decoder \
  --decoder decoder:decoder --regime general --task qldpc-memory.72-12-6 --stage A \
  --shots 2000 --cap-seconds 3600 --draft-seed 1 --out "$out/check"
```

## 3. Open a pull request

Add one directory, `submissions/<id>/`, and change nothing else. `<id>` is lowercase letters, digits and hyphens. The directory holds your `.py` files, any weights, and a `submission.json`:

```json
{
 "schema_version": "0.1",
 "challenge_id": "qec.decoder",
 "challenge_version": "0.1.0",
 "track_id": "qldpc-memory",
 "task_ids": [
  "qldpc-memory.72-12-6@0.1.0",
  "qldpc-memory.56-6-7@0.1.0",
  "qldpc-memory.48-4-7@0.1.0"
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
- **`track_id`:** `qldpc-memory` or `surface-memory` when every task is on that track, or `all` for an entry on both tracks.
- **`task_ids`:** the tasks the entry is evaluated on, each with `@` and the challenge version.
- **`claims`:** task names without a version: the tasks on which you claim a significant record, if any. A claim is fixed when the official run starts and counts as one of your three attempts per task. Leave it out to be listed as a valid entry without a claim.
- **`authors`:** must include the GitHub account that opens the pull request. If an AI model helped, name it in `provenance.agent_model` and the tool in `provenance.agent_harness`, not as an author.

The pull request checks run without secrets: the trust-boundary checks and a preflight that runs your decoder for a few shots on every task in `task_ids`, on public development data. When they pass, a maintainer starts the official run on your pull request's commit. Its result arrives as a separate pull request that adds your entry to the board. That result records the commit and a digest of your `submissions/<id>/` directory, so do not push to your pull request after the official run starts: a check on `main` refuses a merged directory that differs from the one evaluated, and a changed entry needs a new official run. If your entry becomes a reigning record, a maintainer merges your pull request first and the results pull request after it.

## 4. Optional: a note on your entry

You may describe how the decoder works in `notes/<id>.md`, a Markdown file named after your entry's `submissions/<id>/`. The entry's page on the board shows it under "Notes from the authors", labelled as your own text, not something the evaluator checked. Open it as a separate pull request once your entry is on `main`, because a submission pull request carries nothing outside `submissions/<id>/` and the scope check refuses one that adds a note. The note's pull request must be opened by one of the entry's `authors`, as for the submission: the authorship check refuses a note added, changed or removed by anyone else except a maintainer, who may moderate any note. A maintainer reviews it.

- **Format:** a regular UTF-8 file of at most 32 KiB.
- **Markdown:** headings (`#` to `####`), paragraphs, bullet lists, `**bold**`, inline code, code blocks fenced with three backticks, and links to absolute `https://` or `http://` URLs. Everything else is shown as literal text, including raw HTML, images (`![alt](url)`), relative links, other link schemes, `~~~` fences, numbered lists and links whose URL contains parentheses.
- **Prose check:** `verify/check_prose.py` reads the note as it reads a pull request description. Cite only paths that exist in this repository, name and pin any external source, and leave no HTML comments or to-do markers.
