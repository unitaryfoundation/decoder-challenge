<!--
A submission PR adds one new submissions/<id>/ with submission.json, the decoder's .py modules and any
.npz or .safetensors weights (10 MB at most in total), and nothing else. Delete this comment before you open it:
the prose check reads this description and refuses leftover comments, paths that do not exist in the
repository, and any private repository.
-->

**What does this entry try?** <the idea it tests, what it does that the entries on the board do not, and which regime's record it aims at: `general` or `instance_specific`>

**Decoder:** `<module>:<attribute>`, a `sinter.Decoder` in pure Python

**Training regime:** `general` or `instance_specific`, and why

**Tasks:** `<track>.<code>` for each task in `task_ids`, and the claimed ones if this is a significant-record attempt

**Method:** <what the decoder does, in a sentence or two>

**Local check:** `python3 verify/check_submissions_format.py --files submissions/<id>` passed, and
`python evaluator/evaluate.py checks --submission submissions/<id> --decoder <module>:<attribute> --regime <regime> --out out` passed.

**AI assistance:** <none, or the model and tool, also recorded in provenance.agent_model and provenance.agent_harness>
