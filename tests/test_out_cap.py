"""/out is a tmpfs capped in bytes and entries, and is copied out to the host bounded.

No Docker: the docker arguments are checked as lists, `run` is driven with `_docker` replaced, and the
copy-out is fed tar streams built here, as `docker cp holder:/hold -` would write them.
"""

import contextlib
import io
import os
import pathlib
import subprocess
import sys
import tarfile
import threading
import time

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
    a = sandbox.holder_args(volume="v", name="h", timeout_s=90)
    assert a[a.index("--mount") + 1] == "type=volume,src=v,dst=/hold,readonly,volume-nocopy"
    assert a[-2] == "sleep" and "infinity" not in a
    for flag in ("--network=none", "--read-only", "--cap-drop=ALL", "--security-opt=no-new-privileges"):
        assert flag in a


def test_the_holder_exits_on_its_own_after_the_run_and_the_copy_out():
    # Orphaned by a killed evaluator, it must not keep its tmpfs for long; alive, it must outlast the run.
    for cap in (90, 3600.5):
        secs = int(sandbox.holder_args(volume="v", name="h", timeout_s=cap)[-1])
        # The worker's start, two polls, kill, wait and inspect, each as slow as a docker call may be.
        slow = 6 * sandbox.DOCKER_TIMEOUT_S + sandbox.LOG_TIMEOUT_S + sandbox.OUT_COUNT_TIMEOUT_S
        assert cap + sandbox.OUT_COPY_TIMEOUT_S + slow < secs
        assert secs <= cap + sandbox.OUT_COPY_TIMEOUT_S + sandbox.HOLDER_MARGIN_S + 1


def test_run_gives_the_holder_the_wall_cap(tmp_path, fake):
    f = fake()
    run(tmp_path)
    holder = f.calls[1]
    assert holder[-2:] == ("sleep", str(sandbox.holder_seconds(10)))


class FakeDocker:
    def __init__(self, fail=()):
        self.calls, self.fail = [], fail

    def docker(self, *a, timeout=None):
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
    def __init__(self, data, hang=False, code=0, stall=False):
        self.data, self.hang, self.killed, self.code, self.stall = data, hang, False, code, stall

    def __call__(self, cmd, **kw):
        assert cmd[:2] == ["docker", "cp"] and cmd[-1] == "-"
        self.cmd = cmd
        r, w = os.pipe()  # a real pipe, as docker cp's stdout is: the copy waits on it with select
        self.stdout, self._w = os.fdopen(r, "rb"), w
        if self.hang or self.stall:  # the read blocks until the process is killed
            if self.stall:  # some members, then nothing more and no end-of-archive blocks
                os.write(w, self.data)
        else:
            threading.Thread(target=self._feed, daemon=True).start()
        return self

    def _feed(self):
        with contextlib.suppress(OSError), os.fdopen(self._w, "wb") as f:  # OSError: the copy stopped reading
            f.write(self.data)

    def kill(self):
        self.killed = True
        if (self.hang or self.stall) and self._w is not None:
            os.close(self._w)
            self._w = None

    def wait(self, timeout=None):
        return -9 if self.killed else self.code


@pytest.fixture
def count(monkeypatch):
    """Stands in for `_count_out`: how many top-level entries the holder lists in /hold."""
    listed = {"n": None}
    monkeypatch.setattr(sandbox, "_count_out", lambda holder: listed["n"])
    return listed


def members_only(*members):
    """A tar stream cut at a member boundary, without the end-of-archive blocks: it reads as complete."""
    data = tar(*members).getvalue()
    end = len(data.rstrip(b"\0"))
    return data[:-(-end // 512) * 512]


def test_copy_out_streams_the_holder(tmp_path, monkeypatch, count):
    count["n"] = 1
    p = FakePopen(tar(("z_pred.npy", "file", b"abc")).getvalue())
    monkeypatch.setattr(subprocess, "Popen", p)
    assert sandbox._copy_out("h", tmp_path) is None
    assert p.cmd == ["docker", "cp", "h:/hold", "-"] and (tmp_path / "z_pred.npy").read_bytes() == b"abc"


def test_a_failed_copy_is_a_reason_not_a_crash(tmp_path, monkeypatch):
    monkeypatch.setattr(subprocess, "Popen", FakePopen(b""))
    assert sandbox._copy_out("h", tmp_path) == "/out could not be copied out of the container: ReadError"


def test_a_docker_cp_that_fails_after_a_member_boundary_fails_the_copy(tmp_path, monkeypatch, count):
    # meta.json and z_pred.npy arrive, a third entry does not, and docker cp exits 1: never a complete /out.
    count["n"] = 3
    s = members_only(("meta.json", "file", b"{}"), ("z_pred.npy", "file", b"abc"))
    probe = tmp_path / "probe"
    probe.mkdir()
    assert sandbox._extract_out(io.BytesIO(s), probe) is None  # tarfile reads it as a complete archive
    out = tmp_path / "out"
    out.mkdir()
    monkeypatch.setattr(subprocess, "Popen", FakePopen(s, code=1))
    assert sandbox._copy_out("h", out) == "/out could not be copied out of the container: docker cp exited 1"


def test_a_timeout_after_a_member_boundary_is_not_swallowed(tmp_path, monkeypatch, count):
    count["n"] = 2
    s = members_only(("meta.json", "file", b"{}"), ("z_pred.npy", "file", b"abc"))
    p = FakePopen(s, stall=True)
    monkeypatch.setattr(subprocess, "Popen", p)
    with pytest.raises(sandbox.DockerTimeout, match="/out could not be copied out within 0.5 s"):
        sandbox._copy_out("h", tmp_path, timeout_s=0.5)
    assert p.killed


def test_a_timeout_is_one_even_while_the_kill_is_still_running(tmp_path, monkeypatch, count):
    # The copy can end from the kill before the timer's own thread does: still the host's fault, not the entry's.
    count["n"] = 2
    p = FakePopen(members_only(("meta.json", "file", b"{}"), ("z_pred.npy", "file", b"abc")), stall=True)
    killed = p.kill

    def slow_kill():
        first = not p.killed
        killed()
        if first:
            time.sleep(1)
    p.kill = slow_kill
    monkeypatch.setattr(subprocess, "Popen", p)
    # Without the deadline on each read, only the kill ends the copy.
    monkeypatch.setattr(sandbox._DeadlineReader, "read", lambda self, n=-1: os.read(self.fd, 4096 if n < 0 else n))
    with pytest.raises(sandbox.DockerTimeout, match="within 0.3 s"):
        sandbox._copy_out("h", tmp_path, timeout_s=0.3)


def test_an_entry_docker_cp_left_out_fails_the_copy(tmp_path, monkeypatch, count):
    # Docker's archive code skips sockets: the tar is complete and docker cp exits 0, but /out held more.
    monkeypatch.setattr(subprocess, "Popen", FakePopen(tar(("z_pred.npy", "file", b"abc")).getvalue()))
    count["n"] = 2
    assert sandbox._copy_out("h", tmp_path) == "1 entry in /out could not be copied out (a socket, say)"


@pytest.mark.parametrize("listed, shown", [(1, "1 entry"), (0, "0 entries")])
def test_a_count_below_what_the_copy_carried_fails_the_copy(tmp_path, monkeypatch, count, listed, shown):
    # The tar cannot carry a top-level name the listing lacks: a smaller count means one of them is wrong.
    s = tar(("meta.json", "file", b"{}"), ("z_pred.npy", "file", b"abc")).getvalue()
    monkeypatch.setattr(subprocess, "Popen", FakePopen(s))
    count["n"] = listed
    assert sandbox._copy_out("h", tmp_path) == f"/out lists {shown} in the container, but the copy carried 2"


@pytest.mark.parametrize("answer", ["-1\n", "-3\n"])
def test_a_negative_count_is_one_that_could_not_be_listed(monkeypatch, answer):
    # len(os.listdir()) is never negative: such an answer is not a count.
    monkeypatch.setattr(subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, answer, ""))
    assert sandbox._count_out("h") is None


def test_a_child_that_keeps_the_pipe_open_cannot_hold_the_copy_past_its_timer(tmp_path, monkeypatch, count):
    # A complete archive, then a child that inherits stdout and sleeps past the timer, then exit 0. The
    # pipe stays open after docker cp exits, so only a read bounded by the deadline ends the copy in time.
    data = tmp_path / "stream"
    data.write_bytes(tar(("meta.json", "file", b"{}"), ("z_pred.npy", "file", b"abc")).getvalue())
    popen = subprocess.Popen
    script = ("import subprocess, sys; out = sys.stdout.buffer; out.write(open(sys.argv[1], 'rb').read()); "
              "out.flush(); subprocess.Popen([sys.executable, '-I', '-c', 'import time; time.sleep(8)'])")

    def stand_in(cmd, **kw):
        assert cmd == ["docker", "cp", "h:/hold", "-"]
        return popen([sys.executable, "-I", "-c", script, str(data)], **kw)

    monkeypatch.setattr(subprocess, "Popen", stand_in)
    count["n"] = 2
    out = tmp_path / "out"
    out.mkdir()
    start = time.monotonic()
    with pytest.raises(sandbox.DockerTimeout, match="/out could not be copied out within 2 s"):
        sandbox._copy_out("h", out, timeout_s=2)
    assert time.monotonic() - start < 3.5


def test_what_docker_cp_writes_after_the_archive_is_drained(tmp_path, monkeypatch, count):
    # A real process writes a complete archive, then 4 MiB more: far past a pipe's buffer. Unless the
    # copy reads it, the writer blocks, the timer kills it, and a complete /out is refused as a timeout.
    data = tmp_path / "stream"
    data.write_bytes(tar(("meta.json", "file", b"{}"), ("z_pred.npy", "file", b"abc")).getvalue())
    popen = subprocess.Popen
    script = ("import sys; out = sys.stdout.buffer; out.write(open(sys.argv[1], 'rb').read()); "
              "out.write(b'x' * (4 * 1024 * 1024)); out.flush()")

    def stand_in(cmd, **kw):
        assert cmd == ["docker", "cp", "h:/hold", "-"]
        return popen([sys.executable, "-I", "-c", script, str(data)], **kw)

    monkeypatch.setattr(subprocess, "Popen", stand_in)
    count["n"] = 2
    out = tmp_path / "out"
    out.mkdir()
    assert sandbox._copy_out("h", out, timeout_s=30) is None
    assert sorted(p.name for p in out.iterdir()) == ["meta.json", "z_pred.npy"]


def test_an_out_that_cannot_be_counted_fails_the_copy(tmp_path, monkeypatch, count):
    monkeypatch.setattr(subprocess, "Popen", FakePopen(tar(("z_pred.npy", "file", b"abc")).getvalue()))
    count["n"] = None
    assert sandbox._copy_out("h", tmp_path) == "/out could not be listed in the container"


def test_the_count_runs_in_the_holder(monkeypatch):
    seen = []

    def fake_run(cmd, **kw):
        seen.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, "3\n", "")

    monkeypatch.setattr(subprocess, "run", fake_run)
    assert sandbox._count_out("h") == 3
    assert seen[0][:7] == ["docker", "exec", "-w", "/", "h", "python", "-I"] and "/hold" in seen[0][-1]
    monkeypatch.setattr(subprocess, "run", lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, "", "no"))
    assert sandbox._count_out("h") is None


def test_a_stalled_copy_is_killed(tmp_path, monkeypatch):
    p = FakePopen(b"", hang=True)
    monkeypatch.setattr(subprocess, "Popen", p)
    with pytest.raises(sandbox.DockerTimeout, match="/out could not be copied out within 0.2 s"):
        sandbox._copy_out("h", tmp_path, timeout_s=0.2)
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


# ---------------------------------------------------------------- the other caller: freeze/timing.py


def test_timing_refuses_an_out_error_as_the_evaluator_does(tmp_path, monkeypatch):
    sys.path.insert(0, str(ROOT / "freeze"))
    timing = pytest.importorskip("timing")
    import numpy as np

    tasks = [{"id": "t-x", "basis": "X"}, {"id": "t-z", "basis": "Z"}]
    (tmp_path / "t-x.dem").write_text("")
    (tmp_path / "t-z.dem").write_text("")
    monkeypatch.setattr(timing.common, "TASKS", tmp_path)
    monkeypatch.setattr(timing.common, "suite", lambda: {"worker": {"memory_mb": 1, "cpus": 1, "pids": 1}})
    monkeypatch.setattr(timing, "sample", lambda t, shots, chunk: (1, np.zeros((1, 1), np.uint8),
                                                           np.zeros((1, 1), np.uint8), 1))

    def fake_run(*, out, **kw):
        # What a copy stopped at the cap may leave: an honest-looking /out that must not be judged.
        for b in "xz":
            np.save(pathlib.Path(out) / f"{b}_pred.npy", np.zeros((1, 1), np.uint8), allow_pickle=False)
        return {"status": "exited", "exit": 0, "stderr": "", "wall_seconds": 1.0, "peak_memory_bytes": 1,
                "out_error": "/out holds more than 5 bytes"}

    monkeypatch.setattr(timing.sandbox, "run", fake_run)
    work = tmp_path / "work"
    work.mkdir()
    rec = timing.run_once(tasks, "d", 1, "img", work, "probe", 10)
    assert rec["contract"] == "/out holds more than 5 bytes" and "failures" not in rec
    assert (work / "probe-out").stat().st_mode & 0o777 != 0o777
