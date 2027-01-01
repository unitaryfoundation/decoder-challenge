# Provenance: copied from unitaryfoundation/synthesis-challenge
#   path: tests/test_check_submissions_format.py
#   commit: f1db4f9bdf684a7c9e82f06eed2b4baf9b363f89
#   adapted: rewritten for decoder submissions: canonical envelope form plus the schema, decoder, task, artifact and weights rules
"""The submission format check: a decoder submission's envelope, modules and weights."""

import hashlib
import io
import json
import pathlib
import subprocess

import numpy as np

import pytest

import check_submissions_format as F

MODULE = b"import sinter\n\n\nclass MyDecoder(sinter.Decoder):\n    pass\n"


def envelope(module=MODULE, **changes):
    env = {
        "schema_version": "0.1.0",
        "challenge_id": "qec.decoder",
        "challenge_version": "0.2.0",
        "track_id": "qldpc-memory",
        "task_ids": ["qldpc-memory.72-12-6@0.2.0", "qldpc-memory.48-4-7@0.2.0"],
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
    ranked = F.ranked_tasks()
    assert ranked[:4] == ["qldpc-memory.72-12-6", "qldpc-memory.56-6-7", "qldpc-memory.48-4-7", "surface-memory.49-1-7"]
    assert len(ranked) == 16 and "qldpc-memory.90-4-9.1x" in ranked and "qldpc-memory.90-4-9" not in ranked


def test_a_good_submission_passes(tmp_path):
    buf = io.BytesIO()
    np.savez_compressed(buf, w=np.arange(6, dtype=np.float32).reshape(2, 3))
    files = {"decoder.py": MODULE, "helpers.py": b"X = 1\n", "w.npz": buf.getvalue()}
    assert problems(tmp_path, files=files) == []


def test_weights_that_are_not_what_their_extension_says_are_refused(tmp_path):
    found = problems(tmp_path, files={"decoder.py": MODULE, "w.npz": b"\x7fELF" + b"\0" * 10})
    assert any(p.startswith("w.npz is not a ZIP archive") for p in found), found


def test_a_good_submission_with_claims_passes_through_main(tmp_path, capsys):
    write(tmp_path, env=envelope(claims=["qldpc-memory.48-4-7"]))
    assert F.main(["--root", str(tmp_path), "--files", "submissions/alice-bp"]) == 0
    assert "1 submission(s) checked" in capsys.readouterr().out


@pytest.mark.parametrize("changes, needle", [
    ({"challenge_id": "ft.block-synthesis"}, "challenge_id must be 'qec.decoder'"),
    ({"challenge_version": "0.1.0", "task_ids": ["qldpc-memory.72-12-6@0.1.0"]}, "must start with '0.2.'"),
    ({"training_regime": "tuned"}, "$.training_regime must be one of"),
    ({"track_id": "toric-memory"}, "track_id must be one of"),
    ({"track_id": "color-memory"}, "is not on track 'color-memory'"),
    ({"submission_id": "bob-bp"}, "must equal the directory name"),
    ({"task_ids": ["qldpc-memory.72-12-6@0.1.1"]}, "must end with @0.2.0"),
    ({"task_ids": ["qldpc-memory.25-1-5@0.2.0"]}, "is not a ranked task"),
    ({"task_ids": ["surface-memory.49-1-7@0.2.0"]}, "is not on track 'qldpc-memory'"),
    ({"task_ids": ["qldpc-memory.72-12-6@0.2.0"] * 2}, "is listed twice"),
    ({"claims": ["qldpc-memory.56-6-7"]}, "is not one of the tasks in task_ids"),
    ({"claims": []}, "claims must be a non-empty list"),
    ({"decoder": "decoder.MyDecoder"}, "must be \"module:attribute\""),
    ({"decoder": "decoder:My-Decoder"}, "must be \"module:attribute\""),
    ({"decoder": "decoder:Other"}, "binds no top-level 'Other'"),
    ({"decoder": "missing:MyDecoder"}, "decoder names missing.py, which is not in"),
    ({"artifact": {"kind": "k", "path": "helpers.py", "sha256": "0" * 64}}, "artifact.path must be 'decoder.py'"),
    ({"artifact": {"kind": "k", "path": "decoder.py", "sha256": "0" * 64}}, "artifact.sha256 is not the SHA-256"),
    ({"artifact": {"kind": "k", "path": "decoder.py", "sha256": "0" * 64, "oci_image": "x"}},
     "artifact.oci_image is not allowed"),
])
def test_decoder_rules_are_enforced(tmp_path, changes, needle):
    found = problems(tmp_path, env=envelope(**changes))
    assert any(needle in p for p in found), found


def test_the_schema_is_checked_first(tmp_path):
    env = envelope()
    del env["provenance"]
    assert problems(tmp_path, env=env) == ["submission.json: $.provenance is required"]


def with_provenance(**fields):
    env = envelope()
    env["provenance"].update(fields)
    return env


@pytest.mark.parametrize("fields", [
    {"paper": "https://arxiv.org/abs/2506.01779", "kind": "reimplementation"},
    {"paper": "https://doi.org/10.1016/j.aop.2010.11.002"},
    {"kind": "original"},
])
def test_an_entry_may_name_its_paper_and_its_kind(tmp_path, fields):
    assert problems(tmp_path, env=with_provenance(**fields)) == []


@pytest.mark.parametrize("fields, needle", [
    *(({"paper": p}, "$.provenance.paper") for p in (
        "", "arXiv:2506.01779", "http://arxiv.org/abs/2506.01779", "javascript:alert(1)", "https://arxiv.org",
        "https://arxiv.org@example.org/abs/1", "https://arxiv.org/abs/1\n", "https://arxiv.org/abs/1 2",
        "https://arxiv.org/<b>", "https://arxiv.org/\"x", "https://arxiv.org/'x", "https://arxiv.org/" + "a" * 301,
        ["https://arxiv.org/abs/2506.01779"])),
    ({"kind": "baseline"}, "$.provenance.kind"),
    ({"kind": ["original"]}, "$.provenance.kind"),
])
def test_a_paper_or_kind_of_another_form_is_refused(tmp_path, fields, needle):
    found = problems(tmp_path, env=with_provenance(**fields))
    assert len(found) == 1 and needle in found[0], found


def test_every_merged_entry_is_still_valid():
    """Merged entries cannot be edited, so no new rule may refuse one."""
    root = pathlib.Path(__file__).resolve().parent.parent
    dirs = sorted(p for p in (root / "submissions").iterdir() if (p / "submission.json").is_file())
    schema = F.envelope_schema.load()
    assert dirs and {d.name: bad for d in dirs
                     if (bad := F.envelope_schema.errors(json.loads((d / "submission.json").read_text()), schema))} == {}


def test_a_missing_decoder_module_is_refused(tmp_path):
    found = problems(tmp_path, files={"helpers.py": b"X = 1\n"})
    assert any("decoder names decoder.py, which is not in" in p for p in found)


def test_no_module_at_all_is_refused(tmp_path):
    assert any("no .py module" in p for p in problems(tmp_path, files={}))


def test_a_module_that_does_not_parse_is_refused_without_running_it(tmp_path):
    bad = b"raise SystemExit('ran')\ndef (:\n"
    found = problems(tmp_path, env=envelope(module=bad), files={"decoder.py": bad})
    assert any("decoder.py does not parse" in p for p in found)


def test_the_decoder_may_be_imported_by_name_but_not_by_a_star(tmp_path):
    reexport = b"from ._impl import Fast as MyDecoder\n"
    assert problems(tmp_path / "a", env=envelope(module=reexport), files={"decoder.py": reexport}) == []
    star = b"from _impl import *\n"
    found = problems(tmp_path / "b", env=envelope(module=star), files={"decoder.py": star})
    assert found == ["decoder.py binds no top-level 'MyDecoder' by name (a star import does not count)"]
    both = star + b"MyDecoder = Fast\n"
    assert problems(tmp_path / "c", env=envelope(module=both), files={"decoder.py": both}) == []


def test_a_helper_module_is_parsed_and_read_like_the_decoder_module(tmp_path):
    files = {"decoder.py": MODULE, "a.py": b"def (:\n", "b.py": b"X = 1\nexec('X = 2')\n"}
    found = problems(tmp_path, files=files)
    assert [p.split(":")[0] for p in found] == ["a.py does not parse", "b.py line 2 calls exec()"], found


def test_every_merged_submission_passes():
    dirs = sorted(d for d in pathlib.Path(F.ROOT, "submissions").iterdir() if d.is_dir())
    assert dirs and {d.name: why for d in dirs if (why := F.check_dir(str(d), F.ranked_tasks()))} == {}


def test_weights_over_ten_megabytes_in_total_are_refused(tmp_path):
    half = b"\0" * (F.MAX_WEIGHTS_BYTES // 2 + 1)
    found = problems(tmp_path, files={"decoder.py": MODULE, "a.npz": half, "b.safetensors": half})
    assert any("weights total" in p and "over the 10,000,000-byte cap" in p for p in found)


def test_modules_over_two_megabytes_in_total_are_refused(tmp_path):
    # Every module is within the per-file cap; together they are over the per-submission cap.
    filler = b"#" * (F.MAX_MODULE_BYTES - 1) + b"\n"
    files = {"decoder.py": MODULE, **{f"m{i}.py": filler for i in range(F.MAX_MODULES_BYTES // len(filler))}}
    found = problems(tmp_path, files=files)
    assert found == [f"modules total {sum(map(len, files.values())):,} bytes, over the 2,000,000-byte cap "
                     "for a submission's code"]
    files.pop("m0.py")
    assert problems(tmp_path / "ok", files=files) == []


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


def test_an_entry_on_both_tracks_uses_track_id_all(tmp_path):
    both = ["qldpc-memory.72-12-6@0.2.0", "surface-memory.49-1-7@0.2.0"]
    assert problems(tmp_path, env=envelope(track_id="all", task_ids=both)) == []


def test_a_single_track_still_refuses_a_task_on_the_other(tmp_path):
    both = ["qldpc-memory.72-12-6@0.2.0", "surface-memory.49-1-7@0.2.0"]
    assert any("is not on track" in p for p in problems(tmp_path, env=envelope(task_ids=both)))


def test_the_submit_guide_example_is_canonical_and_passes(tmp_path):
    import pathlib
    import re
    root = pathlib.Path(__file__).resolve().parent.parent
    block = re.search(r"```json\n(.*?)```", (root / "SUBMIT.md").read_text(), re.S).group(1)
    env = json.loads(block)
    assert F.canonical(env) == block
    module = b"import sinter\n\n\nclass decoder(sinter.Decoder):\n    pass\n"
    env["artifact"]["sha256"] = hashlib.sha256(module).hexdigest()
    env["provenance"]["source_revision"] = "0" * 40
    assert problems(tmp_path, env=env, files={"decoder.py": module}, sub_id=env["submission_id"]) == []


def test_the_generated_baselines_pass(tmp_path, monkeypatch):
    import pathlib
    import shutil
    import sys
    root = pathlib.Path(__file__).resolve().parent.parent
    for d in ("suite", "baselines"):
        shutil.copytree(root / d, tmp_path / d, ignore=shutil.ignore_patterns("tasks", "__pycache__"))
    suite = json.loads((tmp_path / "suite" / "suite.json").read_text())
    assert suite["max_iter"] == 30
    sys.path.insert(0, str(root / "freeze"))
    import make_baselines
    monkeypatch.setattr(make_baselines, "ROOT", tmp_path)
    with pytest.raises(SystemExit, match="name one baseline and its tasks"):  # the form that wrote v0.1's entries
        make_baselines.main(["--revision", "0" * 40])
    for name, b in suite["baselines"].items():
        tasks = [t for t in F.ranked_tasks() if t.split(".")[0] in b["tracks"]]
        make_baselines.main(["--revision", "0" * 40, "--only", name, "--tasks", *tasks])
    subs = sorted((tmp_path / "submissions").iterdir())
    assert [d.name for d in subs] == sorted(f"baseline-{name}-v02" for name in suite["baselines"])
    for d in subs:
        assert F.check_dir(str(d), F.ranked_tasks()) == [], d.name
    # Relay-BP has iteration counts of its own, not suite.json's max_iter, and its module has no sweep variants.
    relay = tmp_path / "submissions" / "baseline-relaybp-v02"
    assert "max_iter" not in json.loads((relay / "submission.json").read_text())["description"]
    source = (relay / "decoder.py").read_text()
    assert "relaybp = relay(" in source and "relay_nconv1" not in source and source.endswith("decoder = relaybp\n")
    assert json.loads((tmp_path / "submissions" / "baseline-bplsd0-v02" / "submission.json").read_text())["track_id"] == "all"
