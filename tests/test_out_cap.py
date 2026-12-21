"""/out is a tmpfs capped in bytes and entries, and is copied out to the host bounded.

No Docker: the docker arguments are checked as lists, `run` is driven with `_docker` replaced, and the
copy-out is fed tar streams built here, as `docker cp holder:/hold -` would write them.
"""

import io
import os
import pathlib
import subprocess
import sys
import tarfile

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "runner"))
import contract  # noqa: E402
import gonogo  # noqa: E402
import sandbox  # noqa: E402

fifo_only = pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="no FIFOs on this platform")


def test_out_is_a_tmpfs_capped_in_bytes_and_inodes():
    a = sandbox.out_volume_options()
    assert a[:2] == ["--driver", "local"] and "type=tmpfs" in a and "device=tmpfs" in a
    opts = dict(o.partition("=")[::2] for o in a[-1].removeprefix("o=").split(","))
    assert opts["size"] == str(sandbox.OUT_TMPFS_BYTES) and opts["nr_inodes"] == str(sandbox.OUT_TMPFS_INODES)
    assert {"nosuid", "nodev", "noexec"} <= set(opts) and opts["uid"] == opts["gid"] == "65534"
    # Room for an honest output at the contract's cap, never for a flood of the runner's disk or memory.
    assert contract.OUT_CAP_BYTES < sandbox.OUT_TMPFS_BYTES <= 256 * 1024 * 1024
    assert 3 < sandbox.OUT_TMPFS_INODES <= 1024


def test_the_worker_mounts_the_volume_and_no_host_directory(tmp_path):
    a = sandbox.docker_args(decoder="m:d", submission=tmp_path, inputs=tmp_path, out_volume="v", name="n")
    assert a[a.index("--mount") + 1] == "type=volume,src=v,dst=/out,volume-nocopy"
    binds = [a[i + 1] for i, x in enumerate(a) if x == "-v"]
    assert all(b.endswith(":ro") for b in binds) and not any(":/out" in b for b in binds)


def test_the_holder_mounts_the_volume_read_only_and_does_nothing():
    a = sandbox.holder_args(volume="v", name="h")
    assert a[a.index("--mount") + 1] == "type=volume,src=v,dst=/hold,readonly,volume-nocopy"
    assert a[-2:] == ["sleep", "infinity"]
    for flag in ("--network=none", "--read-only", "--cap-drop=ALL", "--security-opt=no-new-privileges"):
        assert flag in a


class FakeDocker:
    def __init__(self, fail=()):
        self.calls, self.fail = [], fail

    def docker(self, *a):
        self.calls.append(a)
        code = 1 if a[0] in self.fail or (a[0] == "run" and a[1] in self.fail) else 0
        out = {"run": "cid\n", "inspect": "false\n", "wait": "0\n"}.get(a[0], "")
        if a[:2] == ("inspect", "-f") and "ExitCode" in a[2]:
            out = "0|2026-01-01T00:00:00Z|2026-01-01T00:00:01Z\n"
        return subprocess.CompletedProcess(["docker", *a], code, out, "no" if code else "")


@pytest.fixture
def fake(monkeypatch):
    def install(fail=(), out_error=None):
        f = FakeDocker(fail)
        monkeypatch.setattr(sandbox, "_docker", f.docker)
        monkeypatch.setattr(sandbox, "_log_tail", lambda cid: "")
        f.copied = []
        monkeypatch.setattr(sandbox, "_copy_out", lambda holder, out: f.copied.append((holder, out)) or out_error)
        return f
    return install


def run(tmp_path):
    return sandbox.run(timeout_s=10, decoder="m:d", submission=tmp_path, inputs=tmp_path, out=tmp_path, name="n")


def test_run_holds_the_volume_copies_it_out_then_removes_everything(tmp_path, fake):
    f = fake()
    r = run(tmp_path)
    assert r["status"] == "exited" and r["exit"] == 0 and r["out_error"] is None
    verbs = [c[:2] for c in f.calls]
    assert verbs[0] == ("volume", "create") and f.calls[0][-1] == "n-out"
    assert verbs[1] == ("run", "-d") and "n-hold" in f.calls[1]  # the holder, before the worker
    assert f.calls[2][:2] == ("run", "-d") and "type=volume,src=n-out,dst=/out,volume-nocopy" in f.calls[2]
    assert f.copied == [("n-hold", tmp_path)]
    assert f.calls[-3:] == [("rm", "-f", "cid"), ("rm", "-f", "n-hold"), ("volume", "rm", "-f", "n-out")]


def test_an_out_error_is_reported(tmp_path, fake):
    fake(out_error="/out holds more than 5 bytes")
    assert run(tmp_path)["out_error"] == "/out holds more than 5 bytes"


@pytest.mark.parametrize("fail", ["volume", "-d"])
def test_a_volume_or_holder_that_does_not_start_is_an_error_and_is_cleaned_up(tmp_path, fake, fail):
    f = fake(fail=(fail,))
    r = run(tmp_path)
    assert r["status"] == "error" and r["stderr"] == "no" and f.copied == []
    assert f.calls[-2:] == [("rm", "-f", "n-hold"), ("volume", "rm", "-f", "n-out")]


# ---------------------------------------------------------------- the copy-out


def tar(*members):
    """A tar stream like `docker cp holder:/hold -`: (name, kind, payload) under hold/."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as t:
        t.addfile(_dir("hold"))
        for name, kind, payload in members:
            info = tarfile.TarInfo(f"hold/{name}")
            data = None
            if kind == "file":
                info.size, data = len(payload), io.BytesIO(payload)
            elif kind == "dir":
                info.type = tarfile.DIRTYPE
            elif kind == "symlink":
                info.type, info.linkname = tarfile.SYMTYPE, payload
            elif kind == "hardlink":
                info.type, info.linkname = tarfile.LNKTYPE, f"hold/{payload}"
            elif kind == "fifo":
                info.type = tarfile.FIFOTYPE
            elif kind == "chr":
                info.type = tarfile.CHRTYPE
            t.addfile(info, data)
    return io.BytesIO(buf.getvalue())


def _dir(name):
    info = tarfile.TarInfo(name)
    info.type = tarfile.DIRTYPE
    return info


@fifo_only
def test_the_top_level_is_recreated_for_the_contract_to_judge(tmp_path):
    s = tar(("z_pred.npy", "file", b"abc"), ("meta.json", "symlink", "/dev/zero"), ("f", "fifo", None),
            ("d", "dir", None), ("d/inner", "file", b"hidden"), ("same", "hardlink", "z_pred.npy"))
    assert sandbox._extract_out(s, tmp_path) is None
    assert (tmp_path / "z_pred.npy").read_bytes() == b"abc" and (tmp_path / "same").read_bytes() == b"abc"
    assert os.readlink(tmp_path / "meta.json") == "/dev/zero"
    assert (tmp_path / "f").is_fifo() and (tmp_path / "d").is_dir() and not any((tmp_path / "d").iterdir())
    assert contract.check_outputs(tmp_path, {"z": (1, 1)})[1] == "unexpected files in /out: 'd', 'f', 'same'"


def test_the_copy_stops_at_the_cap_before_reading_the_data(tmp_path):
    # Headers that declare more than the cap, with no data behind them: a sparse file costs nothing to refuse.
    info = tarfile.TarInfo("hold/z_pred.npy")
    info.size = contract.OUT_CAP_BYTES + 1
    s = io.BytesIO(_dir("hold").tobuf() + info.tobuf())
    assert sandbox._extract_out(s, tmp_path) == (
        f"/out holds more than {contract.OUT_CAP_BYTES} bytes, over the {contract.OUT_CAP_BYTES}-byte cap")
    assert not (tmp_path / "z_pred.npy").exists()


def test_files_inside_a_directory_count_toward_the_cap(tmp_path):
    s = tar(("d", "dir", None), ("d/a", "file", b"x" * 6), ("d/b", "file", b"x" * 6))
    assert "over the 10-byte cap" in sandbox._extract_out(s, tmp_path, cap=10)


def test_the_number_of_entries_is_bounded(tmp_path):
    s = tar(*[(f"f{i}", "file", b"") for i in range(10)])
    assert sandbox._extract_out(s, tmp_path, max_members=5) == "/out holds more than 5 entries"
    assert len(list(tmp_path.iterdir())) < 5


def test_a_device_is_refused_by_name(tmp_path):
    assert sandbox._extract_out(tar(("dev" * 40, "chr", None)), tmp_path) == (
        f"{contract.shown_name('dev' * 40)} in /out is a device")


def test_names_that_climb_out_are_never_written(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    s = io.BytesIO()
    with tarfile.open(fileobj=s, mode="w") as t:
        for name in ("hold/../x", "../x", "/x", "other/x"):
            info = tarfile.TarInfo(name)
            t.addfile(info, io.BytesIO(b""))
    s.seek(0)
    assert sandbox._extract_out(s, out) is None
    assert list(tmp_path.iterdir()) == [out] and not any(out.iterdir())


class FakePopen:
    def __init__(self, data, hang=False):
        self.data, self.hang, self.killed = data, hang, False

    def __call__(self, cmd, **kw):
        assert cmd[:2] == ["docker", "cp"] and cmd[-1] == "-"
        self.cmd = cmd
        if self.hang:
            r, w = os.pipe()  # nothing is ever written: the read blocks until the process is killed
            self.stdout, self._w = os.fdopen(r, "rb"), w
        else:
            self.stdout = io.BytesIO(self.data)
        return self

    def kill(self):
        self.killed = True
        if self.hang and self._w is not None:
            os.close(self._w)
            self._w = None

    def wait(self):
        return 0


def test_copy_out_streams_the_holder(tmp_path, monkeypatch):
    p = FakePopen(tar(("z_pred.npy", "file", b"abc")).getvalue())
    monkeypatch.setattr(subprocess, "Popen", p)
    assert sandbox._copy_out("h", tmp_path) is None
    assert p.cmd == ["docker", "cp", "h:/hold", "-"] and (tmp_path / "z_pred.npy").read_bytes() == b"abc"


def test_a_failed_copy_is_a_reason_not_a_crash(tmp_path, monkeypatch):
    monkeypatch.setattr(subprocess, "Popen", FakePopen(b""))
    assert sandbox._copy_out("h", tmp_path) == "/out could not be copied out of the container: ReadError"


def test_a_stalled_copy_is_killed(tmp_path, monkeypatch):
    p = FakePopen(b"", hang=True)
    monkeypatch.setattr(subprocess, "Popen", p)
    assert sandbox._copy_out("h", tmp_path, timeout_s=0.2) == "/out could not be copied out within 0.2 s"
    assert p.killed


# ---------------------------------------------------------------- the go/no-go judge


def test_gonogo_refuses_an_out_error_as_the_contract_would(tmp_path):
    args = dict(status="exited", code=0, stderr="", out=tmp_path, shots=1, observables=1, obs=None, planted=[])
    assert gonogo.judge("blocked", **args, out_error="/out holds more than 5 bytes") == (
        "blocked (/out holds more than 5 bytes)", True)
    assert gonogo.judge("contract", **args, out_error="x") == ("refused by the contract: x", True)
    assert gonogo.judge("pass", **args, out_error="x")[1] is False


def test_gonogo_shows_the_last_stderr_line_of_a_failed_worker(tmp_path):
    outcome, ok = gonogo.judge("blocked", "exited", 1, "ATTEMPT BLOCKED\nOSError: [Errno 28] No space left on device\n",
                               tmp_path, 1, 1, None, [])
    assert ok and outcome == "blocked (exit 1: OSError: [Errno 28] No space left on device)"


def test_the_floods_are_go_nogo_cases():
    assert ("hostile:many_big_files", "blocked") in gonogo.CASES
    assert ("hostile:many_small_files", "blocked") in gonogo.CASES
