# Decoder Challenge

An open, automatically evaluated leaderboard for quantum error-correction decoders. A submission is a decoder, a `sinter.Decoder` in pure Python. The evaluator runs it in an isolated container on fresh shots of pinned memory experiments, and ranks it by block logical failure rate, pooled over both memory bases.

**Status: draft.** The suite is being frozen: runner timing, the baselines' iteration count and the shot budgets are still being measured. Submissions open after that, and until then nothing here is authoritative.

- [RULES.md](RULES.md): the tasks, the container contract, what is ranked, and the significance rule.
- [SUBMIT.md](SUBMIT.md): how to write, test and submit a decoder.

## Layout

| Path | What it is |
| --- | --- |
| `suite/` | the suite definition, its builder, and the manifest pinning every circuit and model by SHA-256 |
| `baselines/` | the pinned baselines: serial BP+LSD-0 and BP+OSD-0, PyMatching and BeliefMatching |
| `container/`, `runner/` | the worker image, the hardened sandbox, the output contract and the go/no-go check |
| `hostile/` | decoders that misbehave, which the go/no-go check must contain |
| `evaluator/` | the trusted evaluator: validity checks, official runs and the significance rule |
| `freeze/` | the draft measurements that fix the frozen values |
| `board/`, `site/` | reigning records, the attempt ledger, official results, and the static board built from them |

Licensed under the [Apache License 2.0](LICENSE).
