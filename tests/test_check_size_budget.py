# Provenance: copied from unitaryfoundation/synthesis-challenge
#   path: tests/test_check_size_budget.py
#   commit: 07896f457333dfe81903334aed01090c5ecc182a
#   adapted: decoder submission caps (envelope, modules, weights in total); the built suite models are skipped
"""Tests for verify/check_size_budget.py."""

import os

import check_size_budget as B

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _sub(tmp_path, files):
    d = tmp_path / "submissions" / "x"
    d.mkdir(parents=True)
    for name, size in files.items():
        (d / name).write_bytes(b"x" * size)


def test_clean_small_tree(tmp_path):
    _sub(tmp_path, {"decoder.py": 10, "submission.json": 10, "w.npz": 10})
    assert B.audit(str(tmp_path), quiet=True) == 0


def test_oversized_envelope_module_and_other_file(tmp_path, capsys):
    _sub(tmp_path, {"submission.json": B.MAX_ENVELOPE_BYTES + 1, "decoder.py": B.MAX_MODULE_BYTES + 1,
                    "notes.md": B.MAX_OTHER_FILE_BYTES + 1})
    assert B.audit(str(tmp_path)) == 1
    out = capsys.readouterr().out
    for name in ("submission.json", "decoder.py", "notes.md"):
        assert f"oversized submission file: submissions/x/{name}" in out


def test_weights_are_capped_in_total_per_submission(tmp_path, capsys):
    half = B.MAX_WEIGHTS_BYTES // 2 + 1
    _sub(tmp_path, {"a.npz": half, "b.safetensors": half})
    assert B.audit(str(tmp_path)) == 1
    assert "oversized weights: submissions/x" in capsys.readouterr().out


def test_budgets_exceeded(tmp_path, monkeypatch):
    (tmp_path / "submissions").mkdir()
    (tmp_path / "submissions" / "a.txt").write_text("xx")
    monkeypatch.setattr(B, "SUBMISSIONS_BUDGET_BYTES", 1)
    assert B.audit(str(tmp_path), quiet=True) == 1
    monkeypatch.undo()
    (tmp_path / "suite").mkdir()
    (tmp_path / "suite" / "a.json").write_text("xx")
    monkeypatch.setattr(B, "SUITE_BUDGET_BYTES", 1)
    assert B.audit(str(tmp_path), quiet=True) == 1


def test_hidden_and_build_directories_and_the_built_suite_are_skipped(tmp_path, monkeypatch):
    monkeypatch.setattr(B, "TREE_BUDGET_BYTES", 10)
    for d in (".git", ".venv", "__pycache__", "build", "suite/tasks"):
        (tmp_path / d).mkdir(parents=True)
    for rel in (".git/blob", ".venv/blob", "__pycache__/blob", "build/blob", "suite/tasks/a.stim", "suite/tasks/a.dem"):
        (tmp_path / rel).write_bytes(b"x" * 100)
    (tmp_path / "README.md").write_text("ok\n")
    assert B.audit(str(tmp_path), quiet=True) == 0
    (tmp_path / "big.txt").write_bytes(b"x" * 100)
    assert B.audit(str(tmp_path), quiet=True) == 1


def test_the_repository_is_within_budget():
    assert B.audit(ROOT, quiet=True) == 0


def test_a_submission_named_build_is_counted(tmp_path, monkeypatch):
    # SKIP_DIRS is for build output at the root of the tree; "build" is a valid submission id.
    d = tmp_path / "submissions" / "build"
    d.mkdir(parents=True)
    (d / "decoder.py").write_bytes(b"x" * 100)
    monkeypatch.setattr(B, "SUBMISSIONS_BUDGET_BYTES", 10)
    assert B.audit(str(tmp_path), quiet=True) == 1
    monkeypatch.undo()
    monkeypatch.setattr(B, "TREE_BUDGET_BYTES", 10)
    assert B.audit(str(tmp_path), quiet=True) == 1


def test_a_nested_build_or_site_directory_is_counted(tmp_path, monkeypatch):
    monkeypatch.setattr(B, "TREE_BUDGET_BYTES", 10)
    for rel in ("site/build/blob", "submissions/_site/blob"):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_bytes(b"x" * 100)
        assert B.audit(str(tmp_path), quiet=True) == 1
        (tmp_path / rel).unlink()


def test_modules_are_capped_in_total_per_submission(tmp_path, capsys):
    # Each module is under the per-file cap; together they are over the per-submission one.
    n = B.MAX_MODULES_BYTES // B.MAX_MODULE_BYTES + 1
    _sub(tmp_path, {f"m{i}.py": B.MAX_MODULE_BYTES for i in range(n)})
    assert B.audit(str(tmp_path)) == 1
    out = capsys.readouterr().out
    assert "oversized modules: submissions/x" in out and "oversized submission file" not in out


def test_modules_in_subdirectories_count_toward_their_submission(tmp_path, capsys):
    # A direct push can put modules in subdirectories; they still count toward submissions/x.
    n = B.MAX_MODULES_BYTES // B.MAX_MODULE_BYTES + 1
    for i in range(n):
        f = tmp_path / "submissions" / "x" / f"d{i}" / f"m{i}.py"
        f.parent.mkdir(parents=True)
        f.write_bytes(b"x" * B.MAX_MODULE_BYTES)
    assert B.audit(str(tmp_path)) == 1
    assert "oversized modules: submissions/x (" in capsys.readouterr().out
