# Provenance: copied from unitaryfoundation/synthesis-challenge
#   path: tests/test_check_submissions_format.py
#   commit: 07896f457333dfe81903334aed01090c5ecc182a
#   adapted: rewritten for decoder submissions: canonical envelope form plus the schema, decoder, task, artifact and weights rules
"""The submission format check: a decoder submission's envelope, modules and weights."""

import hashlib
import json
import subprocess

import pytest

import check_submissions_format as F

MODULE = b"import sinter\n\n\nclass MyDecoder(sinter.Decoder):\n    pass\n"


def envelope(module=MODULE, **changes):
    env = {
        "schema_version": "0.1.0",
        "challenge_id": "qec.decoder",
        "challenge_version": "0.1.0-draft",
        "track_id": "qldpc-memory",
        "task_ids": ["qldpc-memory.72-12-6@0.1.0-draft", "qldpc-memory.48-4-7@0.1.0-draft"],
        "submission_id": "alice-bp",
        "authors": ["@alice"],
        "training_regime": "general",
        "decoder": "decoder:MyDecoder",
        "artifact": {"kind": "sinter-decoder", "path": "decoder.py", "sha256": hashlib.sha256(module).hexdigest()},
        "provenance": {"source_repository": "https://example.org/alice/bp", "source_revision": "0" * 40},
    }
    env.update(changes)
    return env


def write(tmp_path, env=None, files=None, sub_id="alice-bp", raw=None):
    d = tmp_path / "submissions" / sub_id
    d.mkdir(parents=True)
    for name, body in ({"decoder.py": MODULE} if files is None else files).items():
        (d / name).write_bytes(body)
    (d / "submission.json").write_text(raw if raw is not None else F.canonical(envelope() if env is None else env))
    return d


def problems(tmp_path, **kw):
    return F.check_dir(str(write(tmp_path, **kw)), F.ranked_tasks())


def test_the_ranked_tasks_come_from_the_suite():
    assert F.ranked_tasks() == ["qldpc-memory.72-12-6", "qldpc-memory.56-6-7", "qldpc-memory.48-4-7",
                                "surface-memory.49-1-7"]


def test_a_good_submission_passes(tmp_path):
    files = {"decoder.py": MODULE, "helpers.py": b"X = 1\n", "w.npz": b"PK\x03\x04" + b"\0" * 10}
    assert problems(tmp_path, files=files) == []


def test_a_good_submission_with_claims_passes_through_main(tmp_path, capsys):
    write(tmp_path, env=envelope(claims=["qldpc-memory.48-4-7"]))
    assert F.main(["--root", str(tmp_path), "--files", "submissions/alice-bp"]) == 0
    assert "1 submission(s) checked" in capsys.readouterr().out


@pytest.mark.parametrize("changes, needle", [
    ({"challenge_id": "ft.block-synthesis"}, "challenge_id must be 'qec.decoder'"),
    ({"challenge_version": "0.2.0", "task_ids": ["qldpc-memory.72-12-6@0.2.0"]}, "must start with '0.1.'"),
    ({"training_regime": "tuned"}, "$.training_regime must be one of"),
    ({"track_id": "color-memory"}, "track_id must be one of"),
    ({"submission_id": "bob-bp"}, "must equal the directory name"),
    ({"task_ids": ["qldpc-memory.72-12-6@0.1.1"]}, "must end with @0.1.0-draft"),
    ({"task_ids": ["qldpc-memory.25-1-5@0.1.0-draft"]}, "is not a ranked task"),
    ({"task_ids": ["surface-memory.49-1-7@0.1.0-draft"]}, "is not on track 'qldpc-memory'"),
    ({"task_ids": ["qldpc-memory.72-12-6@0.1.0-draft"] * 2}, "is listed twice"),
    ({"claims": ["qldpc-memory.56-6-7"]}, "is not one of the tasks in task_ids"),
    ({"claims": []}, "claims must be a non-empty list"),
    ({"decoder": "decoder.MyDecoder"}, "must be \"module:attribute\""),
    ({"decoder": "decoder:My-Decoder"}, "must be \"module:attribute\""),
    ({"decoder": "decoder:Other"}, "binds no top-level 'Other'"),
    ({"decoder": "missing:MyDecoder"}, "decoder names missing.py, which is not in"),
    ({"artifact": {"kind": "k", "path": "helpers.py", "sha256": "0" * 64}}, "artifact.path must be 'decoder.py'"),
    ({"artifact": {"kind": "k", "path": "decoder.py", "sha256": "0" * 64}}, "artifact.sha256 is not the SHA-256"),
    ({"artifact": {"kind": "k", "path": "decoder.py", "sha256": "0" * 64, "oci_image": "x"}},
     "$.artifact.oci_image is not allowed"),
])
def test_decoder_rules_are_enforced(tmp_path, changes, needle):
    found = problems(tmp_path, env=envelope(**changes))
    assert any(needle in p for p in found), found


def test_the_schema_is_checked_first(tmp_path):
    env = envelope()
    del env["provenance"]
    assert problems(tmp_path, env=env) == ["submission.json: $.provenance is required"]


def test_a_missing_decoder_module_is_refused(tmp_path):
    found = problems(tmp_path, files={"helpers.py": b"X = 1\n"})
    assert any("decoder names decoder.py, which is not in" in p for p in found)


def test_no_module_at_all_is_refused(tmp_path):
    assert any("no .py module" in p for p in problems(tmp_path, files={}))


def test_a_module_that_does_not_parse_is_refused_without_running_it(tmp_path):
    bad = b"raise SystemExit('ran')\ndef (:\n"
    found = problems(tmp_path, env=envelope(module=bad), files={"decoder.py": bad})
    assert any("decoder.py does not parse" in p for p in found)


def test_an_imported_or_star_imported_attribute_is_accepted(tmp_path):
    reexport = b"from ._impl import Fast as MyDecoder\n"
    assert problems(tmp_path / "a", env=envelope(module=reexport), files={"decoder.py": reexport}) == []
    star = b"from _impl import *\n"
    assert problems(tmp_path / "b", env=envelope(module=star), files={"decoder.py": star}) == []


def test_weights_over_ten_megabytes_in_total_are_refused(tmp_path):
    half = b"\0" * (F.MAX_WEIGHTS_BYTES // 2 + 1)
    found = problems(tmp_path, files={"decoder.py": MODULE, "a.npz": half, "b.safetensors": half})
    assert any("weights total" in p and "over the 10,000,000-byte cap" in p for p in found)


@pytest.mark.parametrize("body, needle", [
    (b"x = 1\n" + b"#" * F.MAX_MODULE_BYTES, "over the 1,000,000-byte cap"),
    (b"x = '\0'\n", "contains NUL bytes"),
    (b"x = '\xff'\n", "is not valid UTF-8"),
])
def test_a_module_that_is_not_plain_text_within_the_cap_is_refused(tmp_path, body, needle):
    found = problems(tmp_path, files={"decoder.py": MODULE, "helpers.py": body})
    assert any(needle in p for p in found), found


@pytest.mark.parametrize("raw, why", [
    ('{"a": 1}', "written on one line"),
    (json.dumps(envelope(), indent=2) + "\n", "indent 2"),
    (F.canonical(envelope())[:-1], "no trailing newline"),
])
def test_a_non_canonical_envelope_is_refused_and_fixable(tmp_path, capsys, raw, why):
    assert any(why in p for p in problems(tmp_path, raw=raw))
    assert F.main(["--root", str(tmp_path), "--files", "submissions/alice-bp"]) == 1
    assert "--fix --files submissions/alice-bp" in capsys.readouterr().out


def test_fix_rewrites_the_envelope(tmp_path):
    write(tmp_path, raw=json.dumps(envelope()))
    assert F.main(["--root", str(tmp_path), "--fix", "--files", "submissions/alice-bp/submission.json"]) == 0
    assert (tmp_path / "submissions" / "alice-bp" / "submission.json").read_text() == F.canonical(envelope())


def test_a_duplicate_key_is_refused(tmp_path):
    raw = F.canonical(envelope()).replace('"schema_version"', '"track_id": "x",\n "schema_version"', 1)
    assert any("duplicate key 'track_id'" in p for p in problems(tmp_path, raw=raw))


def _git(root, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=root, check=True,
                   capture_output=True)


def test_the_diff_mode_checks_only_the_added_submission(tmp_path, capsys):
    _git(tmp_path, "init", "-q", "-b", "main")
    write(tmp_path, sub_id="old-entry", raw="{}")  # already merged; not re-checked
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-qm", "base")
    write(tmp_path)
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-qm", "pr")
    assert F.main(["--root", str(tmp_path), "--base", "HEAD~1"]) == 0
    assert "1 submission(s) checked" in capsys.readouterr().out
    assert F.main(["--root", str(tmp_path), "--base", "no-such-ref"]) == 1
