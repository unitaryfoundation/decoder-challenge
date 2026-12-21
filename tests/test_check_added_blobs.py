# Provenance: copied from unitaryfoundation/synthesis-challenge
#   path: tests/test_check_added_blobs.py
#   commit: f80f39f50670e658179f6884896e9714d8677693
#   adapted: per-name caps for submission.json, .py modules and weights; weights in a submission directory are the one binary exception;
#     upstream's notes/ and fieldnotes/ size-cap case not ported (no such cap here)
"""Tests for verify/check_added_blobs.py."""

import subprocess

import pytest

import check_added_blobs as C
import check_submissions_format


def _git(repo, *args):
    return subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, text=True).stdout


def _repo(tmp_path):
    repo = tmp_path / "r"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "--allow-empty", "-m", "base")
    _git(repo, "branch", "base")
    return repo


def _commit(repo, files):
    """Commit ``files``: rel -> size (filled with text) or bytes."""
    for rel, body in files.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(body if isinstance(body, bytes) else b"x" * body)
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "-m", "pr")


def _main(repo, *extra):
    return C.main(["--base", "base", "--root", str(repo), *extra])


@pytest.mark.parametrize(
    "rel",
    [
        "submissions/x/decoder.py.gz",
        "submissions/x/model.zip",
        "submissions/x/model.pkl",
        "submissions/x/model.npy",
        "submissions/x/sub/weights.npz",
        "notes/arrays.npz",
        "notes/w.safetensors",
        "notes/state.pkl",
        "notes/state.pickle",
        "docs/plot.PNG",
        "docs/photo.jpg",
    ],
)
def test_a_binary_or_archive_extension_is_refused_even_when_it_holds_text(tmp_path, capsys, rel):
    repo = _repo(tmp_path)
    _commit(repo, {rel: 10})
    assert _main(repo) == 1
    assert f"{rel}: a binary or archive format" in capsys.readouterr().out


def test_nul_bytes_and_non_utf8_content_are_refused(tmp_path, capsys):
    repo = _repo(tmp_path)
    _commit(
        repo,
        {
            "notes/nul.txt": b"abc\0def\n",
            "notes/latin1.txt": b"caf\xe9\n",
            "submissions/x/decoder.py": b"\x1f\x8b\x08\x08gzip header",
            "notes/ok.md": "Pareto frontier — ok\n".encode(),
        },
    )
    assert _main(repo) == 1
    out = capsys.readouterr().out
    assert "notes/nul.txt: contains NUL bytes" in out
    assert "notes/latin1.txt: not valid UTF-8" in out
    assert "submissions/x/decoder.py: not valid UTF-8" in out
    assert "notes/ok.md" not in out


def test_an_oversized_file_is_refused_and_small_text_passes(tmp_path, capsys):
    repo = _repo(tmp_path)
    _commit(repo, {"notes/big.txt": 3000, "suite/ok.json": 100})
    assert _main(repo, "--max-bytes", "2000") == 1
    out = capsys.readouterr().out
    assert "notes/big.txt: 3,000 bytes, over the 2,000-byte cap for a file a PR adds" in out
    assert "suite/ok.json" not in out


def test_weights_in_a_submission_directory_are_the_one_binary_exception(tmp_path, capsys):
    repo = _repo(tmp_path)
    _commit(repo, {"submissions/x/w.npz": b"PK\x03\x04\0\xff", "submissions/x/w.safetensors": b"\0\xff"})
    assert _main(repo) == 0


def test_submission_files_have_their_own_caps_that_allow_cannot_lift(tmp_path, capsys):
    caps = check_submissions_format
    repo = _repo(tmp_path)
    _commit(repo, {
        "submissions/a/submission.json": caps.MAX_ENVELOPE_BYTES + 1,
        "submissions/a/decoder.py": caps.MAX_MODULE_BYTES + 1,
        "submissions/a/w.npz": caps.MAX_WEIGHTS_BYTES + 1,
        "submissions/b/decoder.py": 100,
        "submissions/b/w.npz": C.MAX_BLOB_BYTES + 1,  # weights may exceed the general cap
    })
    rc = _main(repo, "--allow", "submissions/*")
    out = capsys.readouterr().out
    assert rc == 1 and "submissions/b/" not in out
    assert "submissions/a/submission.json" in out and "cap for a submission.json" in out
    assert "submissions/a/decoder.py" in out and "cap for a submission module" in out
    assert "submissions/a/w.npz" in out and "cap for a weights file" in out


def test_an_allow_glob_exempts_the_size_cap_but_never_a_binary(tmp_path, capsys):
    repo = _repo(tmp_path)
    _commit(repo, {"suite/data/table.json": 3000, "suite/data/x.npz": 5, "suite/data/y.json": b"\0"})
    rc = _main(repo, "--max-bytes", "2000", "--allow", "suite/data/*")
    out = capsys.readouterr().out
    assert rc == 1 and "table.json" not in out
    assert "suite/data/x.npz: a binary or archive format" in out
    assert "suite/data/y.json: contains NUL bytes" in out


def test_a_clean_diff_passes_and_a_modified_file_that_grew_is_caught(tmp_path, capsys):
    repo = _repo(tmp_path)
    _commit(repo, {"suite/a.json": 100})
    _git(repo, "branch", "-f", "base")
    _commit(repo, {"suite/a.json": 5000, "notes/n.md": 50})
    assert _main(repo, "--max-bytes", "2000") == 1
    assert "suite/a.json: 5,000 bytes" in capsys.readouterr().out
    _git(repo, "branch", "-f", "base")
    _commit(repo, {"notes/n.md": 60})
    assert _main(repo, "--max-bytes", "2000") == 0
    assert "added blobs ok (1 added or modified file(s)" in capsys.readouterr().out


def test_a_deleted_binary_is_never_refused(tmp_path):
    repo = _repo(tmp_path)
    _commit(repo, {"old/blob.zip": 10})
    _git(repo, "branch", "-f", "base")
    _git(repo, "rm", "-q", "old/blob.zip")
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "-m", "rm")
    assert _main(repo) == 0


def test_an_uncomputable_diff_fails_closed(tmp_path):
    repo = _repo(tmp_path)
    assert C.main(["--base", "no-such-ref", "--root", str(repo)]) == 2


def test_a_rename_is_checked_as_an_add(tmp_path, capsys):
    """Rename detection would report R and skip the caps; --no-renames makes it an add."""
    repo = _repo(tmp_path)
    _commit(repo, {"notes/old.txt": 1000})
    _git(repo, "branch", "-f", "base")
    _git(repo, "mv", "notes/old.txt", "notes/new.txt")
    _commit(repo, {"notes/new.txt": 3000})
    assert _main(repo, "--max-bytes", "2000") == 1
    assert "notes/new.txt: 3,000 bytes, over the 2,000-byte cap" in capsys.readouterr().out


def test_an_added_symlink_is_refused(tmp_path, capsys):
    repo = _repo(tmp_path)
    (repo / "notes").mkdir()
    (repo / "notes" / "real.md").write_text("ok\n")
    (repo / "notes" / "link.md").symlink_to("real.md")
    (repo / "notes" / "outside.md").symlink_to("/etc/passwd")
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "-m", "links")
    assert _main(repo) == 1
    out = capsys.readouterr().out
    assert "notes/link.md: a symlink to 'real.md'; the repository takes regular files only" in out
    assert "notes/outside.md: a symlink to '/etc/passwd'; the repository takes regular files only" in out
    assert "notes/real.md" not in out


def test_an_added_gitlink_is_refused(tmp_path, capsys):
    repo = _repo(tmp_path)
    _git(repo, "update-index", "--add", "--cacheinfo", f"160000,{'a' * 40},vendor/sub")
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "-m", "gitlink")
    assert _main(repo) == 1
    assert "vendor/sub: a gitlink (submodule); the repository takes regular files only" in capsys.readouterr().out


def test_a_modified_executable_regular_file_is_still_checked(tmp_path, capsys):
    repo = _repo(tmp_path)
    (repo / "run.sh").write_text("#!/bin/sh\n")
    (repo / "run.sh").chmod(0o755)
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "-m", "exec")
    _git(repo, "branch", "-f", "base")
    (repo / "run.sh").write_text("#!/bin/sh\necho hi\n")
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "-m", "exec2")
    assert _main(repo) == 0
    assert "added blobs ok (1 added or modified file(s)" in capsys.readouterr().out


def test_replacing_a_file_with_a_symlink_is_refused(tmp_path, capsys):
    """A regular file turned into a symlink is a type change (T), not a modification."""
    repo = _repo(tmp_path)
    _commit(repo, {"notes/a.md": b"ok\n"})
    _git(repo, "branch", "-f", "base")
    (repo / "notes" / "a.md").unlink()
    (repo / "notes" / "a.md").symlink_to("/etc/passwd")
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "-m", "link")
    assert _main(repo) == 1
    assert "notes/a.md: a symlink to '/etc/passwd'" in capsys.readouterr().out


def test_an_executable_submission_file_is_refused_but_an_executable_script_is_not(tmp_path, capsys):
    repo = _repo(tmp_path)
    (repo / "submissions" / "x").mkdir(parents=True)
    (repo / "submissions" / "x" / "decoder.py").write_text("X = 1\n")
    (repo / "submissions" / "x" / "decoder.py").chmod(0o755)
    (repo / "scripts").mkdir()
    (repo / "scripts" / "run.sh").write_text("#!/bin/sh\necho ok\n")
    (repo / "scripts" / "run.sh").chmod(0o755)
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "-m", "pr")
    assert _main(repo) == 1
    out = capsys.readouterr().out
    assert "submissions/x/decoder.py" in out and "100644" in out and "scripts/run.sh" not in out
    import check_submission_scope
    assert C.SUBMISSION_FILE_MODE == check_submission_scope.REGULAR_MODE
