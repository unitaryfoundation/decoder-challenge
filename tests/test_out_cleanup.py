"""Cleanup of what a worker leaves in /out: permissions are fixed, and a failure is logged, never raised.

No Docker here: the container step is replaced by a stand-in, and an unremovable tree is simulated
with permissions in a temporary directory (and, where this user owns everything, by refusing chmod).
"""

import os
import pathlib
import stat
import subprocess
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "runner"))
import sandbox  # noqa: E402

REAL_CHMOD = os.chmod
not_root = pytest.mark.skipif(hasattr(os, "geteuid") and os.geteuid() == 0,
                             reason="root ignores permissions, so nothing is unremovable")


def locked_tree(root):
    """What hostile:locked_out leaves: a 0700 directory with a read-only file, a read-only file beside it,
    plus a directory nobody can list or write."""
    out = root / "out"
    (out / "locked").mkdir(parents=True)
    (out / "locked" / "stuck").write_text("stuck")
    (out / "readonly").write_text("stuck")
    (out / "sealed").mkdir()
    (out / "sealed" / "inner").write_text("stuck")
    for f in (out / "locked" / "stuck", out / "readonly"):
        f.chmod(0o400)
    (out / "locked").chmod(0o700)
    (out / "sealed").chmod(0o000)
    return out


def unlock(path):
    for p in [path, *path.rglob("*")] if path.exists() else []:
        if not p.is_symlink():
            REAL_CHMOD(p, 0o700)


@pytest.fixture
def no_container(monkeypatch):
    calls = []
    monkeypatch.setattr(sandbox, "_fix_in_container", lambda path, image: calls.append(path) or False)
    return calls


@not_root
def test_a_tree_this_user_owns_is_removed_without_a_container(tmp_path, no_container):
    out = locked_tree(tmp_path)
    assert sandbox.remove_tree(out)
    assert not out.exists()
    assert no_container == []


@not_root
def test_the_container_opens_up_what_this_user_cannot_chmod(tmp_path, monkeypatch):
    out = locked_tree(tmp_path)
    calls = []

    def as_worker(path, image):  # what chmod -R a+rwX as the owner would do
        calls.append((pathlib.Path(path), image))
        monkeypatch.setattr(os, "chmod", REAL_CHMOD)
        unlock(pathlib.Path(path))
        return True

    def refuse(*a, **k):  # the files belong to UID 65534, not to this user
        raise PermissionError("not the owner")

    monkeypatch.setattr(os, "chmod", refuse)
    monkeypatch.setattr(sandbox, "_fix_in_container", as_worker)
    assert sandbox.remove_tree(out, image="some-image")
    assert not out.exists()
    assert calls == [(out, "some-image")]


@not_root
def test_a_cleanup_failure_is_logged_not_raised(tmp_path, monkeypatch, capsys, no_container):
    out = locked_tree(tmp_path)
    monkeypatch.setattr(os, "chmod", lambda *a, **k: (_ for _ in ()).throw(PermissionError("not the owner")))
    try:
        assert sandbox.remove_tree(out) is False
        assert no_container == [out]
        assert f"cleanup: could not remove {out}" in capsys.readouterr().err
    finally:
        monkeypatch.undo()
        unlock(out)


@not_root
def test_work_dir_never_raises_on_cleanup(tmp_path, monkeypatch, capsys, no_container):
    with sandbox.work_dir(dir=tmp_path) as wd:
        out = locked_tree(pathlib.Path(wd))
        monkeypatch.setattr(os, "chmod", lambda *a, **k: (_ for _ in ()).throw(PermissionError("not the owner")))
    monkeypatch.undo()
    assert "cleanup: could not remove" in capsys.readouterr().err
    unlock(out)
    with sandbox.work_dir(dir=tmp_path) as wd:
        locked_tree(pathlib.Path(wd))
    assert not pathlib.Path(wd).exists()


def test_symlinks_are_neither_followed_nor_changed(tmp_path, no_container):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep").write_text("keep")
    outside.chmod(0o500)
    out = tmp_path / "out"
    out.mkdir()
    (out / "link").symlink_to(outside, target_is_directory=True)
    try:
        assert sandbox.remove_tree(out)
        assert not out.exists()
        assert (outside / "keep").exists()
        assert stat.S_IMODE(outside.stat().st_mode) == 0o500
    finally:
        outside.chmod(0o700)


def test_a_missing_tree_is_already_clean(tmp_path, no_container):
    assert sandbox.remove_tree(tmp_path / "never-made")


def test_the_container_step_runs_as_the_worker_and_tolerates_no_docker(tmp_path, monkeypatch):
    seen = []

    def fake_run(cmd, **kw):
        seen.append(cmd)
        return subprocess.CompletedProcess(cmd, 1, "", "chmod: some files are not ours")

    monkeypatch.setattr(subprocess, "run", fake_run)
    assert sandbox._fix_in_container(tmp_path, "img")
    cmd = seen[0]
    assert cmd[:3] == ["docker", "run", "--rm"]
    assert cmd[cmd.index("--name") + 1].startswith("decoder-challenge-cleanup-")
    assert cmd[cmd.index("--user") + 1] == "65534:65534"
    for flag in ("--network=none", "--read-only", "--cap-drop=ALL", "--security-opt=no-new-privileges"):
        assert flag in cmd
    assert f"{tmp_path.resolve()}:/work:rw" in cmd
    assert cmd[-5:] == ["img", "chmod", "-R", "a+rwX", "/work"]

    def no_docker(cmd, **kw):
        raise FileNotFoundError("docker")

    monkeypatch.setattr(subprocess, "run", no_docker)
    assert not sandbox._fix_in_container(tmp_path, "img")
    assert not sandbox._fix_in_container(tmp_path, sandbox.UNSANDBOXED)


def test_each_container_step_gets_its_own_name_and_is_removed_on_timeout(tmp_path, monkeypatch):
    names, removed = [], []

    def hangs(cmd, **kw):
        names.append(cmd[cmd.index("--name") + 1])
        raise subprocess.TimeoutExpired(cmd, kw.get("timeout"))

    monkeypatch.setattr(subprocess, "run", hangs)
    monkeypatch.setattr(sandbox, "_docker", lambda *a: removed.append(a))
    assert not sandbox._fix_in_container(tmp_path, "img")
    assert not sandbox._fix_in_container(tmp_path, "img")
    assert len(set(names)) == 2
    assert removed == [("rm", "-f", n) for n in names]


@not_root
def test_host_owned_directories_are_opened_for_the_worker_before_the_container_step(tmp_path, monkeypatch):
    root = tmp_path / "work"
    (root / "out" / "deeper").mkdir(parents=True)
    for d in (root / "out" / "deeper", root / "out", root):
        d.chmod(0o700)  # like tempfile.mkdtemp
    outside = tmp_path / "outside"
    outside.mkdir()
    outside.chmod(0o700)
    (root / "out" / "link").symlink_to(outside, target_is_directory=True)
    attempts, modes = iter([OSError("in the way"), None]), {}

    def as_worker(path, image):
        for d in (root, root / "out", root / "out" / "deeper", outside):
            modes[d] = stat.S_IMODE(d.stat().st_mode)
        return True

    monkeypatch.setattr(sandbox, "_rmtree", lambda path: next(attempts))
    monkeypatch.setattr(sandbox, "_fix_in_container", as_worker)
    assert sandbox.remove_tree(root)
    for d in (root, root / "out", root / "out" / "deeper"):
        assert modes[d] & 0o005 == 0o005, d
    assert modes[outside] == 0o700
