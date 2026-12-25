"""Container logs are capped by Docker and read back bounded: a decoder that prints in a loop cannot fill
the runner's disk or the evaluator's memory.

No Docker: `docker_args` is checked as a list, and `run` is driven with `_docker` and `subprocess.run`
replaced by stand-ins, as in test_out_cleanup.py.
"""

import pathlib
import subprocess
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "runner"))
import sandbox  # noqa: E402


def args(tmp_path):
    return dict(decoder="m:d", submission=tmp_path, inputs=tmp_path, out=tmp_path, name="n")


def worker_args(tmp_path):
    kw = args(tmp_path)
    del kw["out"]
    return dict(kw, out_volume="n-out")


def test_docker_args_cap_the_log_with_the_json_file_driver(tmp_path):
    a = sandbox.docker_args(**worker_args(tmp_path))
    assert "--log-driver=json-file" in a
    opts = [a[i + 1] for i, x in enumerate(a) if x == "--log-opt"]
    assert opts == [f"max-size={sandbox.LOG_MAX_SIZE}", "max-file=1"]
    # Options to `docker run` must come before the image.
    assert max(i for i, x in enumerate(a) if x.startswith("--log")) < a.index(sandbox.IMAGE)
    assert sandbox.docker_command(**worker_args(tmp_path))[3:] == a


class FakeDocker:
    """Stands in for the docker CLI: a container that has already exited, and a log of the given size."""

    def __init__(self, stdout=b"", stderr=b""):
        self.stdout, self.stderr, self.calls, self.logs = stdout, stderr, [], []

    def docker(self, *a, timeout=None):
        self.calls.append(a)
        out = {"run": "cid\n", "inspect": "false\n", "wait": "0\n", "rm": "", "kill": "", "volume": ""}[a[0]]
        if a[:2] == ("inspect", "-f") and "ExitCode" in a[2]:
            out = "0|2026-01-01T00:00:00.000000000Z|2026-01-01T00:00:02.500000000Z\n"
        return subprocess.CompletedProcess(["docker", *a], 0, out, "")

    def run(self, cmd, **kw):
        assert "capture_output" not in kw, "the log must never be captured in memory"
        self.logs.append(cmd)
        kw["stdout"].write(self.stdout)
        kw["stderr"].write(self.stderr)
        return subprocess.CompletedProcess(cmd, 0)


@pytest.fixture
def fake(monkeypatch):
    def install(**kw):
        f = FakeDocker(**kw)
        monkeypatch.setattr(sandbox, "_docker", f.docker)
        monkeypatch.setattr(subprocess, "run", f.run)
        monkeypatch.setattr(sandbox, "_copy_out", lambda holder, out: None)
        return f
    return install


def test_run_reads_back_only_the_tail_of_the_log(tmp_path, fake):
    f = fake(stdout=b"o" * 5000, stderr=b"e" * 5000 + b"\nthe end\n")
    r = sandbox.run(timeout_s=10, **args(tmp_path))
    assert f.logs == [["docker", "logs", "cid"]]
    assert not any(c[0] == "logs" for c in f.calls)
    assert r["status"] == "exited" and r["exit"] == 0 and r["wall_seconds"] == 2.5
    assert len(r["stderr"]) == sandbox.STDERR_TAIL_CHARS and r["stderr"].endswith("e\nthe end\n")
    assert ("rm", "-f", "cid") in f.calls


def test_the_tail_is_stdout_then_stderr_as_before(tmp_path, fake):
    fake(stdout=b"out\n", stderr=b"err\n")
    assert sandbox.run(timeout_s=10, **args(tmp_path))["stderr"] == "out\nerr\n"


def test_stderr_is_kept_first_and_stdout_gets_the_room_left(tmp_path, fake):
    # A decoder that prints its error to stderr, then a burst of stdout: the error must survive.
    burst = b"".join(b"stdout line %04d " % i + b"o" * 80 + b"\n" for i in range(400))
    fake(stdout=burst, stderr=b"the error\n")
    tail = sandbox.run(timeout_s=10, **args(tmp_path))["stderr"]
    assert len(tail) == sandbox.STDERR_TAIL_CHARS and tail.endswith("o\nthe error\n")
    assert tail.startswith(burst.decode()[-(sandbox.STDERR_TAIL_CHARS - len("the error\n")):])


def test_a_long_stderr_fills_the_tail_alone(tmp_path, fake):
    fake(stdout=b"stdout\n" * 1000, stderr=b"e" * 5000 + b"\nlast\n")
    tail = sandbox.run(timeout_s=10, **args(tmp_path))["stderr"]
    assert len(tail) == sandbox.STDERR_TAIL_CHARS and "stdout" not in tail and tail.endswith("e\nlast\n")


def test_the_log_is_read_with_no_line_count(tmp_path, fake):
    # `docker logs --tail N` counts the lines of both streams together: N lines of stdout after an
    # error would push it out of what Docker returns, before the stderr-first tail could keep it.
    f = fake()
    sandbox.run(timeout_s=10, **args(tmp_path))
    assert not any("--tail" in cmd for cmd in f.logs)


def test_a_flooded_log_is_never_read_whole(tmp_path, fake, monkeypatch):
    flood = b"x" * (32 * 1024 * 1024) + "\nend é\n".encode()
    fake(stdout=flood)
    read = []
    real = sandbox._file_tail
    monkeypatch.setattr(sandbox, "_file_tail", lambda f, n: read.append(n) or real(f, n))
    tail = sandbox.run(timeout_s=10, **args(tmp_path))["stderr"]
    assert tail.endswith("end é\n") and len(tail) == sandbox.STDERR_TAIL_CHARS
    assert read == [4 * sandbox.STDERR_TAIL_CHARS] * 2


def test_invalid_utf8_and_a_failing_docker_logs_do_not_break_the_run(tmp_path, fake, monkeypatch):
    fake(stderr=b"\xff\xfe bad bytes")
    assert sandbox.run(timeout_s=10, **args(tmp_path))["stderr"].endswith(" bad bytes")
    f = fake()

    def hangs(cmd, **kw):
        raise subprocess.TimeoutExpired(cmd, kw.get("timeout"))

    monkeypatch.setattr(subprocess, "run", hangs)
    r = sandbox.run(timeout_s=10, **args(tmp_path))
    assert r["stderr"] == "" and r["exit"] == 0
    assert ("rm", "-f", "cid") in f.calls
