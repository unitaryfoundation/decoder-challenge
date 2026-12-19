"""The hardened container that runs one submission on one task.

Every limit honest decoders never need, and hostile ones would use:

- --network=none: no network at all;
- --read-only root, with a small tmpfs at /tmp; /submission and /inputs are
  mounted read-only, /out is the only writable mount;
- --user 65534:65534: the unprivileged "nobody" user, never root;
- --cap-drop=ALL and no-new-privileges: no capabilities, no setuid escalation;
- --cpus, --memory (no swap), --pids-limit: CPU, memory and process limits;
- --ulimit fsize: no file larger than the cap, so /out cannot be flooded;
- a separate PID namespace (Docker's default), so the evaluator's processes,
  their command lines and environments are invisible inside.

Nothing secret is ever passed in: no seed, no observables, no token.

`run` measures what RULES.md calls evaluator-measured: total wall-clock from
the container's own start and finish times, and peak memory from the
container's cgroup (memory.peak, polled while it runs). Neither depends on
anything the submission reports.
"""

import datetime
import pathlib
import subprocess
import time

IMAGE = "decoder-challenge-worker:local"
POLL_S = 0.25


def docker_args(*, decoder, submission, inputs, out, name, memory_mb=4096, cpus=1, pids=64,
                fsize_bytes=64 * 1024 * 1024, image=IMAGE):
    submission, inputs, out = (pathlib.Path(p).resolve() for p in (submission, inputs, out))
    return ["--name", name,
            "--network=none", "--read-only", "--tmpfs", "/tmp:rw,size=64m,mode=1777",
            "--user", "65534:65534", "--cap-drop=ALL", "--security-opt=no-new-privileges",
            f"--cpus={cpus}", f"--memory={memory_mb}m", f"--memory-swap={memory_mb}m", f"--pids-limit={pids}",
            "--ulimit", f"fsize={fsize_bytes}:{fsize_bytes}",
            "-v", f"{submission}:/submission:ro", "-v", f"{inputs}:/inputs:ro", "-v", f"{out}:/out:rw",
            image, "python", "/runner/worker.py", "--decoder", decoder]


def docker_command(**kw):
    return ["docker", "run", "--rm", *docker_args(**kw)]


def _docker(*args):
    return subprocess.run(["docker", *args], capture_output=True, text=True)


def _peak(cid):
    for path in (f"/sys/fs/cgroup/system.slice/docker-{cid}.scope/memory.peak",
                 f"/sys/fs/cgroup/docker/{cid}/memory.peak"):
        try:
            return int(pathlib.Path(path).read_text())
        except (OSError, ValueError):
            continue
    return None


def _ts(text):
    # Docker prints RFC 3339 with nanoseconds; Python parses microseconds.
    text = text.strip().replace("Z", "+00:00")
    head, _, frac = text.partition(".")
    if frac:
        digits, _, tz = frac.partition("+")
        text = f"{head}.{digits[:6]}+{tz}"
    return datetime.datetime.fromisoformat(text)


UNSANDBOXED = "none"  # tests with trusted decoders only: no isolation at all


def _run_unsandboxed(timeout_s, *, decoder, submission, inputs, out, **_):
    import sys
    cmd = [sys.executable, str(pathlib.Path(__file__).with_name("worker.py")), "--decoder", decoder,
           "--submission", str(submission), "--inputs", str(inputs), "--out", str(out)]
    t0 = time.monotonic()
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout_s)
        status, code, err = "exited", p.returncode, p.stderr
    except subprocess.TimeoutExpired:
        status, code, err = "timeout", None, ""
    return {"status": status, "exit": code, "stderr": err[-2000:], "wall_seconds": time.monotonic() - t0,
            "peak_memory_bytes": None}


def run(*, timeout_s, **kw):
    """Run the container under a hard wall-clock cap.

    Returns a dict: status ("exited" or "timeout"), exit code, stderr tail,
    wall_seconds (container start to finish), peak_memory_bytes.
    With image="none" the worker runs as a plain subprocess, for tests only.
    """
    if kw.get("image") == UNSANDBOXED:
        return _run_unsandboxed(timeout_s, **kw)
    started = _docker("run", "-d", *docker_args(**kw))
    if started.returncode != 0:
        return {"status": "error", "exit": started.returncode, "stderr": started.stderr[-2000:],
                "wall_seconds": None, "peak_memory_bytes": None}
    cid = started.stdout.strip()
    deadline = time.monotonic() + timeout_s
    peak, status = None, "exited"
    try:
        while True:
            p = _peak(cid)
            peak = p if p is not None else peak
            if _docker("inspect", "-f", "{{.State.Running}}", cid).stdout.strip() != "true":
                break
            if time.monotonic() > deadline:
                _docker("kill", cid)
                status = "timeout"
                break
            time.sleep(POLL_S)
        _docker("wait", cid)
        fmt = "{{.State.ExitCode}}|{{.State.StartedAt}}|{{.State.FinishedAt}}"
        code, start, finish = _docker("inspect", "-f", fmt, cid).stdout.strip().split("|")
        wall = (_ts(finish) - _ts(start)).total_seconds()
        logs = _docker("logs", cid)
        stderr = (logs.stdout + logs.stderr)[-2000:]
    finally:
        _docker("rm", "-f", cid)
    return {"status": status, "exit": None if status == "timeout" else int(code), "stderr": stderr,
            "wall_seconds": wall, "peak_memory_bytes": peak}
