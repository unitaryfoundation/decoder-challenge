# Provenance: copied from unitaryfoundation/synthesis-challenge
#   path: tests/test_workflow_scripts.py
#   commit: f80f39f50670e658179f6884896e9714d8677693
#   adapted: the diagnosis commenter cases dropped (not ported); the tree sweep checks decoder submissions;
#     upstream's diagnosis timeout and fork-lookup cases not ported (no diagnosis commenter yet)
"""The tree sweep and the drift check."""

import pathlib
import subprocess

import check_submission_tree as T
import check_upstream_drift as D


def _write(d, files):
    d.mkdir(parents=True)
    for name, body in files.items():
        (d / name).write_text(body)


def test_tree_sweep_finds_strays_subdirectories_and_symlinks(tmp_path):
    s = tmp_path / "submissions"
    assert T.problems(tmp_path) == []
    _write(s / "good", {"decoder.py": "X = 1\n", "submission.json": "{}", "w.npz": "x"})
    assert T.problems(tmp_path) == []
    _write(s / "linked", {"submission.json": "{}"})
    (s / "linked" / "decoder.py").symlink_to(s / "good" / "decoder.py")
    _write(s / "bad", {"decoder.py": "X = 1\n", "model.pkl": "x"})
    _write(s / "nested" / "pkg", {"__init__.py": ""})
    (s / "nested" / "submission.json").write_text("{}")
    (s / "loose.txt").write_text("x")
    found = T.problems(tmp_path)
    assert any("bad: missing submission.json" in f for f in found)
    assert any("bad/model.pkl: not a file a submission may hold" in f for f in found)
    assert any("nested/pkg: a subdirectory" in f for f in found)
    assert any("nested: no .py module" in f for f in found)
    assert any("loose.txt" in f for f in found)
    assert any("linked/decoder.py" in f and "symlink" in f for f in found)
    assert not any(f.startswith("submissions/good") for f in found)


def test_drift_check_finds_headers_and_reports_changes(tmp_path, monkeypatch):
    f = tmp_path / "verify" / "copied.py"
    f.parent.mkdir()
    f.write_text("# Provenance: copied from unitaryfoundation/synthesis-challenge\n#   path: verify/x.py\n"
                 "#   commit: " + "1" * 40 + "\n#   adapted: nothing\n")
    assert [c[0] for c in D.copied_files(tmp_path)] == ["verify/copied.py"]
    monkeypatch.setattr(D, "fetch", lambda repo, ref, path: b"old" if ref != "HEAD" else b"new")
    assert D.main(["--root", str(tmp_path)]) == 1
    monkeypatch.setattr(D, "fetch", lambda repo, ref, path: b"same")
    assert D.main(["--root", str(tmp_path)]) == 0


def test_untracked_copies_inside_a_checkout_are_not_read(tmp_path):
    header = ("# Provenance: copied from unitaryfoundation/synthesis-challenge\n#   path: x.py\n"
              "#   commit: " + "1" * 40 + "\n")
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    for name in ("tracked.py", ".claude/worktrees/w/site/copy.py"):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(header)
    subprocess.run(["git", "-C", str(tmp_path), "add", "tracked.py"], check=True)
    assert [c[0] for c in D.copied_files(tmp_path)] == ["tracked.py"]


def test_every_copied_file_in_this_tree_has_a_parsable_header():
    root = pathlib.Path(__file__).resolve().parent.parent
    found = {c[0] for c in D.copied_files(root)}
    for p in D.tree_files(root):
        if p.suffix not in (".py", ".yml") or not p.is_file():
            continue
        if p.read_text(errors="replace").startswith("# Provenance: copied from"):
            assert p.relative_to(root).as_posix() in found, p
    assert "verify/check_submission_scope.py" in found and ".github/workflows/pr-checks.yml" in found
