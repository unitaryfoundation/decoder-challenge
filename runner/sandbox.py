"""The hardened container that runs one submission on one task.

Every limit honest decoders never need, and hostile ones would use:

- --network=none: no network at all;
- --read-only root, with a small tmpfs at /tmp; /submission and /inputs are
  mounted read-only, /out is the only writable mount;
- --user 65534:65534: the unprivileged "nobody" user, never root;
- --cap-drop=ALL and no-new-privileges: no capabilities, no setuid escalation;
- --cpus, --memory (no swap), --pids-limit: CPU, memory and process limits;
- --ulimit fsize: no file larger than the cap, so /out cannot be flooded;
- --log-driver=json-file with max-size and max-file=1: stdout and stderr go
  to a single log file Docker truncates at LOG_MAX_SIZE, so a decoder that
  prints in a loop cannot fill the runner's disk. The driver is named
  explicitly because the size options belong to it and the daemon's default
  could be another;
- a separate PID namespace (Docker's default), so the evaluator's processes,
  their command lines and environments are invisible inside.

Nothing secret is ever passed in: no seed, no observables, no token.

`run` measures what RULES.md calls evaluator-measured: total wall-clock from
the container's own start and finish times, and peak memory from the
container's cgroup (memory.peak, polled while it runs). Neither depends on
anything the submission reports. It reads back only the end of the log
(`docker logs --tail`, into temporary files, never into memory), keeping the
last STDERR_TAIL_CHARS characters.

`remove_tree` and `work_dir` clean up after a run. What a worker leaves in
/out belongs to UID 65534, so the evaluator's own user may be unable to remove
it (a 0700 directory, a read-only file inside it). Cleanup fixes permissions,
from a throwaway container as UID 65534 if it has to, and a cleanup failure is
logged, never fatal.
"""

import contextlib
import datetime
import os
import pathlib
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import uuid

IMAGE = "decoder-challenge-worker:local"
POLL_S = 0.25
LOG_MAX_SIZE = "4m"  # the container's log file, before Docker truncates it
LOG_TAIL_LINES = 200  # what `docker logs` reads back
LOG_TIMEOUT_S = 60
STDERR_TAIL_CHARS = 2000


def docker_args(*, decoder, submission, inputs, out, name, memory_mb=4096, cpus=1, pids=64,
                fsize_bytes=64 * 1024 * 1024, image=IMAGE):
    submission, inputs, out = (pathlib.Path(p).resolve() for p in (submission, inputs, out))
    return ["--name", name,
            "--network=none", "--read-only", "--tmpfs", "/tmp:rw,size=64m,mode=1777",
            "--user", "65534:65534", "--cap-drop=ALL", "--security-opt=no-new-privileges",
            f"--cpus={cpus}", f"--memory={memory_mb}m", f"--memory-swap={memory_mb}m", f"--pids-limit={pids}",
            "--ulimit", f"fsize={fsize_bytes}:{fsize_bytes}",
            "--log-driver=json-file", "--log-opt", f"max-size={LOG_MAX_SIZE}", "--log-opt", "max-file=1",
            "-v", f"{submission}:/submission:ro", "-v", f"{inputs}:/inputs:ro", "-v", f"{out}:/out:rw",
            image, "python", "/runner/worker.py", "--decoder", decoder]


def docker_command(**kw):
    return ["docker", "run", "--rm", *docker_args(**kw)]


def _docker(*args):
    return subprocess.run(["docker", *args], capture_output=True, text=True)


def _file_tail(f, nbytes):
    """The last nbytes of an open binary file, decoded leniently."""
    f.seek(0, os.SEEK_END)
    f.seek(max(0, f.tell() - nbytes))
    return f.read(nbytes).decode(errors="replace")


def _log_tail(cid, chars=STDERR_TAIL_CHARS):
    """The last `chars` characters of the container's stdout then stderr, as `docker logs` gives them.

    Bounded twice: `--tail` asks Docker for the last LOG_TAIL_LINES lines only, and the output goes to
    temporary files of which only the last few kilobytes are read back. Nothing here holds the whole log.
    """
    nbytes = 4 * chars  # enough for `chars` characters of UTF-8
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        try:
            subprocess.run(["docker", "logs", "--tail", str(LOG_TAIL_LINES), cid], stdout=out, stderr=err,
                           timeout=LOG_TIMEOUT_S)
        except (OSError, subprocess.SubprocessError):
            pass
        return (_file_tail(out, nbytes) + _file_tail(err, nbytes))[-chars:]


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
        stderr = _log_tail(cid)
    finally:
        _docker("rm", "-f", cid)
    return {"status": status, "exit": None if status == "timeout" else int(code), "stderr": stderr,
            "wall_seconds": wall, "peak_memory_bytes": peak}


# ---------------------------------------------------------------- cleanup

FIX_TIMEOUT_S = 120


def _make_owner_writable(root):
    """Give the owner rwx on every directory under root that this user owns; skip what it cannot.

    Symbolic links are never followed or changed: a worker may plant one that points outside root.
    """
    def fix(path):
        try:
            st = os.lstat(path)
            if stat.S_ISDIR(st.st_mode) and stat.S_IMODE(st.st_mode) & stat.S_IRWXU != stat.S_IRWXU:
                os.chmod(path, stat.S_IMODE(st.st_mode) | stat.S_IRWXU)
        except OSError:
            pass

    fix(root)
    for dirpath, dirnames, _ in os.walk(root):
        for name in dirnames:  # topdown: fixed before os.walk lists them
            fix(os.path.join(dirpath, name))


def _open_for_traversal(root):
    """Give o+rx to every directory under root that this user owns, root included; skip the rest.

    The fix container runs as UID 65534, which must be able to enter root (a 0700 mkdtemp
    directory, say) and every directory this user owns on the way down to what the worker left.
    Symbolic links are never followed or changed.
    """
    uid = os.getuid()
    want = stat.S_IROTH | stat.S_IXOTH

    def fix(path):
        try:
            st = os.lstat(path)
            if stat.S_ISDIR(st.st_mode) and st.st_uid == uid and stat.S_IMODE(st.st_mode) & want != want:
                os.chmod(path, stat.S_IMODE(st.st_mode) | want)
        except OSError:
            pass

    fix(root)
    for dirpath, dirnames, _ in os.walk(root):
        for name in dirnames:  # topdown: fixed before os.walk lists them
            fix(os.path.join(dirpath, name))


def _fix_in_container(path, image):
    """chmod -R a+rwX the tree as UID 65534, the worker's user, so this user can remove what it left."""
    if image == UNSANDBOXED:
        return False
    name = f"decoder-challenge-cleanup-{uuid.uuid4().hex}"
    cmd = ["docker", "run", "--rm", "--name", name, "--network=none", "--read-only", "--user", "65534:65534",
           "--cap-drop=ALL", "--security-opt=no-new-privileges",
           "-v", f"{pathlib.Path(path).resolve()}:/work:rw", image, "chmod", "-R", "a+rwX", "/work"]
    try:
        # chmod exits non-zero on the files the evaluator owns; what matters is what it could fix.
        subprocess.run(cmd, capture_output=True, text=True, timeout=FIX_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        # The timeout kills only the docker client; the container would keep running.
        _docker("rm", "-f", name)
        return False
    except (OSError, subprocess.SubprocessError):
        return False
    return True


def _rmtree(path):
    """One removal attempt after fixing what this user can fix. Returns the error, or None."""
    _make_owner_writable(path)
    try:
        shutil.rmtree(path)
    except FileNotFoundError:
        pass
    except OSError as e:
        return e
    return None


def remove_tree(path, image=IMAGE):
    """Remove path and everything under it. Returns True if it is gone.

    First with the permissions this user can fix itself; then, if something is still in the way,
    after a throwaway container running as UID 65534 opens up what the worker left. A failure is
    logged to stderr and never raised: the run's result does not depend on its cleanup.
    """
    if not os.path.lexists(path):
        return True
    err = _rmtree(path)
    if err is not None:
        _open_for_traversal(path)
    if err is not None and _fix_in_container(path, image):
        err = _rmtree(path)
    if err is None:
        return True
    print(f"cleanup: could not remove {path}: {type(err).__name__}: {err}", file=sys.stderr)
    return False


@contextlib.contextmanager
def work_dir(image=IMAGE, dir=None):
    """A temporary directory, like tempfile.TemporaryDirectory, removed with remove_tree."""
    path = tempfile.mkdtemp(dir=dir)
    try:
        yield path
    finally:
        remove_tree(path, image)
