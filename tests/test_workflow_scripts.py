# Provenance: copied from unitaryfoundation/synthesis-challenge
#   path: tests/test_workflow_scripts.py
#   commit: 07896f457333dfe81903334aed01090c5ecc182a
#   adapted: the diagnosis commenter cases dropped (not ported); the tree sweep checks decoder submissions
"""The tree sweep."""

import check_submission_tree as T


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

