"""The hardened container that runs one submission on one task.

Every limit honest decoders never need, and hostile ones would use:

- --network=none: no network at all;
- --read-only root, with a small tmpfs at /tmp, noexec, nosuid and nodev by
  Docker's default and, from suite version 0.2, by name; /submission and /inputs are
  mounted read-only, /out is the only writable mount;
- /out is a size- and inode-capped tmpfs, never a host directory: the kernel
  refuses with ENOSPC any write past OUT_TMPFS_BYTES in all, or any entry past
  OUT_TMPFS_INODES (hard links count too), so no number of files, large or
  small, can fill the runner's disk or stall a listing of /out. See "/out"
  below;
- --user 65534:65534: the unprivileged "nobody" user, never root;
- --cap-drop=ALL and no-new-privileges: no capabilities, no setuid escalation;
- --cpus, --memory (no swap), --pids-limit: CPU, memory and process limits;
- --ulimit fsize: no file larger than the cap, so no single file, even a
  sparse one, can be larger than the contract's whole /out cap;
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
anything the submission reports. Since /out is a tmpfs the worker writes, the
pages it leaves there are charged to the worker's cgroup, so peak memory
includes what the worker wrote to /out (at most OUT_TMPFS_BYTES). The log is
read back into temporary files, never into memory, and only its end is kept:
at most STDERR_TAIL_CHARS characters, the stderr tail first and as much of the
stdout tail as still fits (see `_log_tail`).

/out. A tmpfs mounted with `--tmpfs` disappears with its container, so /out is
a named Docker volume of the local driver with type=tmpfs instead, mounted
(by dockerd) with size, nr_inodes, nosuid, nodev and noexec. A tmpfs volume
is unmounted when the last container using it stops, so a "holder" container
(read-only, no network, no capabilities) mounts it read-only before the worker
starts and keeps it alive until `_copy_out` has streamed it out with `docker
cp` as a tar. The holder only sleeps, for the wall cap plus OUT_COPY_TIMEOUT_S
plus HOLDER_MARGIN_S, so a holder orphaned by a killed evaluator exits on its
own and frees its tmpfs. The host extracts only the top level of /out,
regular files at most contract.OUT_CAP_BYTES in all, and recreates symbolic
links, FIFOs and directories as such (empty), so that the contract still sees
and refuses them. The copy stops, with a reason in the result's `out_error`,
as soon as /out declares more bytes than the contract's cap, so even sparse
files cannot make the host write more than that. It also fails, with a
reason, if `docker cp` exits non-zero or times out, or if /out holds more
top-level entries (counted inside the holder) than the tar carried: Docker's
archive code silently skips sockets, and an /out copied out incomplete must
never be judged as complete. Everything copied out belongs to the evaluator's
user. Nothing a worker does touches the runner's
disk, and the volume and the holder are removed after every run.

A Docker daemon that stalls is the host's fault, never the entry's. Every docker
call has a limit, and one that reaches it raises DockerTimeout, which stops the
job with no result, so there is nothing to judge.

`remove_tree` and `work_dir` clean up after a run. What `_copy_out` writes
belongs to the evaluator's user, but a tree may still hold what another user
left (UID 65534, from a run with /out bind-mounted, say) that the evaluator's
own user cannot remove (a 0700 directory, a read-only file inside it). Cleanup fixes permissions,
from a throwaway container as UID 65534 if it has to, and a cleanup failure is
logged, never fatal.
"""

import contextlib
import datetime
import os
import pathlib
import select
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import uuid

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import contract  # noqa: E402

IMAGE = "decoder-challenge-worker:local"
SHOT_WORKER = pathlib.Path(__file__).resolve().with_name("shot_worker.py")
POLL_S = 0.25
# A docker call takes well under a second, and a few on a loaded host. None below waits for the decoder: `docker
# wait` is only called once the container has stopped or been killed.
DOCKER_TIMEOUT_S = 120
PULL_TIMEOUT_S = 1800  # the first `docker run` of a run (the holder's), which pulls an image not yet here
STALE_S = 5  # past the deadline, a "still running" asked for longer than this before it is asked for again
LOG_MAX_SIZE = "4m"  # the container's log file, before Docker truncates it
LOG_TIMEOUT_S = 60
STDERR_TAIL_CHARS = 2000
# /out. An honest worker writes at most three entries ({b}_pred.npy for each of two bases and
# meta.json) holding at most contract.OUT_CAP_BYTES in all. The tmpfs holds twice that, so an
# honest output just over the cap is still refused by the contract with its own clear reason
# rather than by ENOSPC, and still costs at most 128 MiB of the worker's memory limit. 64 inodes
# (the root is one) leave room for a stray file or two, again refused by the contract by name.
OUT_TMPFS_BYTES = 2 * contract.OUT_CAP_BYTES
OUT_TMPFS_INODES = 64
OUT_COPY_TIMEOUT_S = 120
OUT_COPY_MAX_MEMBERS = 4 * OUT_TMPFS_INODES  # cannot be reached under the inode cap; a second bound
OUT_COUNT_TIMEOUT_S = 60
COPY_DRAIN_CHUNK = 64 * 1024  # bytes read at a time from what docker cp writes after the archive
# The holder outlives the worker by at most this much past the wall cap and the copy-out: room for the
# worker's start, two polls, `docker kill`, `docker wait` and `docker inspect`, each at its limit, the log
# read-back (LOG_TIMEOUT_S) and the count of /out (OUT_COUNT_TIMEOUT_S).
HOLDER_MARGIN_S = 900
# `sleep`, plus the `docker exec` that counts /hold's entries: runc's own threads count against the
# limit while it starts the exec, and 4 is too few for it to start at all. Only trusted commands run here.
HOLDER_PIDS = 16


def out_volume_options():
    """`docker volume create` options for the worker's /out: a tmpfs capped in bytes and entries."""
    opts = f"size={OUT_TMPFS_BYTES},nr_inodes={OUT_TMPFS_INODES},uid=65534,gid=65534,mode=0700,nosuid,nodev,noexec"
    return ["--driver", "local", "--opt", "type=tmpfs", "--opt", "device=tmpfs", "--opt", f"o={opts}"]


def holder_seconds(timeout_s):
    """How long the holder sleeps: long enough for the worker and the copy-out, and no longer."""
    return int(timeout_s + OUT_COPY_TIMEOUT_S + HOLDER_MARGIN_S) + 1


def holder_args(*, volume, name, timeout_s, image=IMAGE):
    """`docker run` arguments for the container that keeps the /out volume mounted until it is copied out.

    It sleeps for `holder_seconds(timeout_s)` and then exits, so that an orphaned holder never keeps its
    tmpfs (up to OUT_TMPFS_BYTES of the runner's memory) for long.
    """
    return ["-d", "--name", name, "--network=none", "--read-only", "--user", "65534:65534", "--cap-drop=ALL",
            "--security-opt=no-new-privileges", f"--pids-limit={HOLDER_PIDS}", "--memory=64m", "--log-driver=none",
            "--mount", f"type=volume,src={volume},dst=/hold,readonly,volume-nocopy",
            image, "sleep", str(holder_seconds(timeout_s))]


def docker_args(*, decoder, submission, inputs, out_volume, name, memory_mb=4096, cpus=1, pids=64,
                fsize_bytes=64 * 1024 * 1024, image=IMAGE, shot_worker=None, tmp_options="", tmp_mb=64):
    """`shot_worker`: None for the image's own worker.py, or the arguments of SHOT_WORKER, which then runs in its
    place under the same limits, mounted read-only from this checkout. `tmp_options`: more mount options for /tmp.
    `tmp_mb`: its size. What is written there counts towards `memory_mb`."""
    script, mount = "/runner/worker.py", []
    if shot_worker is not None:
        script = f"/runner/{SHOT_WORKER.name}"
        mount = ["-v", f"{SHOT_WORKER}:{script}:ro"]
    submission, inputs = (pathlib.Path(p).resolve() for p in (submission, inputs))
    return ["--name", name,
            "--network=none", "--read-only", "--tmpfs", f"/tmp:rw,size={tmp_mb}m,mode=1777{tmp_options}",
            "--user", "65534:65534", "--cap-drop=ALL", "--security-opt=no-new-privileges",
            f"--cpus={cpus}", f"--memory={memory_mb}m", f"--memory-swap={memory_mb}m", f"--pids-limit={pids}",
            "--ulimit", f"fsize={fsize_bytes}:{fsize_bytes}",
            "--log-driver=json-file", "--log-opt", f"max-size={LOG_MAX_SIZE}", "--log-opt", "max-file=1",
            "-v", f"{submission}:/submission:ro", "-v", f"{inputs}:/inputs:ro", *mount,
            "--mount", f"type=volume,src={out_volume},dst=/out,volume-nocopy",
            image, "python", script, "--decoder", decoder, *(shot_worker or [])]


def docker_command(**kw):
    return ["docker", "run", "--rm", *docker_args(**kw)]


class DockerTimeout(RuntimeError):
    """Docker did not answer in time: an infrastructure error, which says nothing of the entry."""


def _docker(*args, timeout=DOCKER_TIMEOUT_S):
    try:
        return subprocess.run(["docker", *args], capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise DockerTimeout(f"infrastructure error: `docker {args[0]}` did not answer within {timeout} s") from None


def _docker_cleanup(*args):
    """A docker call whose failure is logged, never fatal."""
    try:
        _docker(*args)
    except DockerTimeout as e:
        print(f"cleanup: {e}", file=sys.stderr)


def _file_tail(f, nbytes):
    """The last nbytes of an open binary file, decoded leniently."""
    f.seek(0, os.SEEK_END)
    f.seek(max(0, f.tell() - nbytes))
    return f.read(nbytes).decode(errors="replace")


def _log_tail(cid, chars=STDERR_TAIL_CHARS):
    """The end of the container's log, at most `chars` characters: the stdout tail, then the stderr tail.

    stderr is kept first: its last `chars` characters at most, and stdout gets only the room left. So a
    decoder that prints its error to stderr and then floods stdout still leaves the error in the tail.
    The trade-off: stdout gets only the room stderr leaves (none once stderr fills `chars`), and an error
    at the start of a long stderr can still be cut, because what is kept is a tail.
    The whole log is read, with no `--tail` line count: `docker logs --tail N` counts the lines of both
    streams together, so N lines of stdout after an error would push it out before it got here.

    Bounded twice: the log file is at most LOG_MAX_SIZE (json-file, max-file=1), and `docker logs` writes
    it to temporary files of which only the last few kilobytes are read back. Nothing here holds the
    whole log.
    """
    nbytes = 4 * chars  # enough for `chars` characters of UTF-8
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        try:
            subprocess.run(["docker", "logs", cid], stdout=out, stderr=err, timeout=LOG_TIMEOUT_S)
        except (OSError, subprocess.SubprocessError):
            pass
        err_tail = _file_tail(err, nbytes)[-chars:]
        room = chars - len(err_tail)
        out_tail = _file_tail(out, nbytes)[-room:] if room else ""
        return out_tail + err_tail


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


def _run_unsandboxed(timeout_s, *, decoder, submission, inputs, out, shot_worker=None, **_):
    import sys
    script = pathlib.Path(__file__).with_name("worker.py") if shot_worker is None else SHOT_WORKER
    cmd = [sys.executable, str(script), "--decoder", decoder, "--submission", str(submission),
           "--inputs", str(inputs), "--out", str(out), *(shot_worker or [])]
    t0 = time.monotonic()
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout_s)
        status, code, err = "exited", p.returncode, p.stderr
    except subprocess.TimeoutExpired:
        status, code, err = "timeout", None, ""
    return {"status": status, "exit": code, "stderr": err[-2000:], "wall_seconds": time.monotonic() - t0,
            "peak_memory_bytes": None, "out_error": None}


def _not_started(p):
    return {"status": "error", "exit": p.returncode, "stderr": p.stderr[-2000:], "wall_seconds": None,
            "peak_memory_bytes": None, "out_error": None}


def run(*, timeout_s, out, **kw):
    """Run the container under a hard wall-clock cap, then copy what it left in /out into `out`.

    Returns a dict: status ("exited", "timeout", or "error" if a container did not start), exit
    code, "stderr": the log tail (`_log_tail`), wall_seconds (container start to finish),
    peak_memory_bytes (the worker's cgroup, which includes what it wrote to the /out tmpfs), and out_error:
    None, or why /out could not be copied out in full (over the contract's byte cap, say). A run
    with an out_error must be refused as if the contract had refused it.
    Raises DockerTimeout, with no result at all, when Docker stops answering.
    With image="none" the worker runs as a plain subprocess, for tests only.
    """
    if kw.get("image") == UNSANDBOXED:
        return _run_unsandboxed(timeout_s, out=out, **kw)
    volume, holder = f"{kw['name']}-out", f"{kw['name']}-hold"
    try:
        made = _docker("volume", "create", *out_volume_options(), volume)
        if made.returncode != 0:
            return _not_started(made)
        held = _docker("run", *holder_args(volume=volume, name=holder, timeout_s=timeout_s,
                                           image=kw.get("image", IMAGE)), timeout=PULL_TIMEOUT_S)
        if held.returncode != 0:
            return _not_started(held)
        r = _run_worker(timeout_s, out_volume=volume, **kw)
        if r["status"] != "error":
            r["out_error"] = _copy_out(holder, out)
        return r
    finally:
        _docker_cleanup("rm", "-f", holder)
        _docker_cleanup("volume", "rm", "-f", volume)


def _run_worker(timeout_s, **kw):
    cid = kw["name"]  # until Docker gives its id
    try:
        started = _docker("run", "-d", *docker_args(**kw))
        if started.returncode != 0:
            return _not_started(started)
        cid = started.stdout.strip()
        answered = time.monotonic()
        deadline = answered + timeout_s
        peak, status = None, "exited"
        while True:
            p = _peak(cid)
            peak = p if p is not None else peak
            asked = time.monotonic()
            state = _docker("inspect", "-f", "{{.State.Running}}", cid)
            if state.returncode == 0:
                answered = asked
                if state.stdout.strip() != "true":
                    break
                # An answer that took long may be from before the deadline: the container can have finished since.
                if time.monotonic() > deadline and asked > deadline - STALE_S:
                    _docker("kill", cid)
                    status = "timeout"
                    break
            elif time.monotonic() - answered > DOCKER_TIMEOUT_S:
                raise DockerTimeout(f"infrastructure error: `docker inspect` failed for {DOCKER_TIMEOUT_S} s: "
                                    f"{state.stderr[-300:]}")
            time.sleep(POLL_S)
        _docker("wait", cid)
        fmt = "{{.State.ExitCode}}|{{.State.StartedAt}}|{{.State.FinishedAt}}"
        code, start, finish = _docker("inspect", "-f", fmt, cid).stdout.strip().split("|")
        wall = (_ts(finish) - _ts(start)).total_seconds()
        stderr = _log_tail(cid)
    finally:
        _docker_cleanup("rm", "-f", cid)
    return {"status": status, "exit": None if status == "timeout" else int(code), "stderr": stderr,
            "wall_seconds": wall, "peak_memory_bytes": peak, "out_error": None}


# ---------------------------------------------------------------- /out, copied out

def _extract_out(stream, out, cap=contract.OUT_CAP_BYTES, max_members=OUT_COPY_MAX_MEMBERS, seen=None):
    """Recreate the top level of /out in `out` from the tar `docker cp holder:/hold -` writes.

    Regular files are copied; hard links become hard links to the copy; symbolic links (never
    followed), FIFOs and directories (left empty) are recreated as such, so that the contract still
    sees each entry for what it is and refuses it. Returns None, or the reason the copy stopped:
    more than `cap` bytes of regular files anywhere in /out (checked from each header, before its
    data is read, so a sparse file costs nothing), more than `max_members` entries, or a device.
    Adds the name of every top-level entry the tar carried to `seen`, if given.
    """
    out = pathlib.Path(out)
    seen = set() if seen is None else seen
    total = members = 0
    with tarfile.open(fileobj=stream, mode="r|") as tar:
        for m in tar:
            members += 1
            if members > max_members:
                return f"/out holds more than {max_members} entries"
            if m.isreg():
                total += m.size
                if total > cap:
                    return f"/out holds more than {cap} bytes, over the {cap}-byte cap"
            top, _, name = m.name.partition("/")
            if top != "hold" or not name or "/" in name or name in (".", ".."):
                continue  # the root itself, or something inside a subdirectory
            seen.add(name)
            dest = out / name
            if m.isreg():
                with tar.extractfile(m) as src, open(dest, "xb") as dst:
                    shutil.copyfileobj(src, dst)
            elif m.islnk():
                first = m.linkname.partition("/")[2]
                if first and "/" not in first and os.path.lexists(out / first):
                    os.link(out / first, dest, follow_symlinks=False)
            elif m.issym():
                os.symlink(m.linkname, dest)
            elif m.isfifo():
                os.mkfifo(dest)
            elif m.isdir():
                dest.mkdir()
            else:
                return f"{contract.shown_name(name)} in /out is a device"
    return None


def _count_out(holder):
    """How many top-level entries the holder's /hold (the worker's /out) holds, or None if it cannot tell.
    Raises DockerTimeout when Docker does not answer.

    Counted inside the holder, which still mounts the tmpfs, so entries `docker cp` leaves out of its
    tar (sockets) are counted too. Bounded by the inode cap, so the answer is one short line.
    """
    # From /, in isolated mode: the image's WORKDIR is /out, and `python -c` would otherwise import from
    # the working directory first, so nothing the worker wrote can ever be on this interpreter's path.
    cmd = ["docker", "exec", "-w", "/", holder, "python", "-I", "-c", "import os; print(len(os.listdir('/hold')))"]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=OUT_COUNT_TIMEOUT_S)
        n = int(p.stdout.strip()) if p.returncode == 0 else None
    except subprocess.TimeoutExpired:
        raise DockerTimeout(f"infrastructure error: `docker exec` did not answer within {OUT_COUNT_TIMEOUT_S} s") from None
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    return n if n is not None and n >= 0 else None  # a length is never negative: an answer that is cannot be trusted


class _DeadlineReader:
    """A file-like view of a pipe whose every read ends by `deadline` (time.monotonic()), or raises TimeoutError.

    The timer in `_copy_out` kills `docker cp`, but a read on the pipe only ends once every writer has
    closed it: a child that inherited `docker cp`'s stdout and outlives it would hold the read past the
    timer. Waiting with select against the deadline before each read bounds it whoever holds the pipe.
    """

    def __init__(self, f, deadline):
        self.fd = f.fileno()
        self.deadline = deadline

    def read(self, n=COPY_DRAIN_CHUNK):
        if n is None or n < 0:
            n = COPY_DRAIN_CHUNK
        remaining = self.deadline - time.monotonic()
        if remaining <= 0 or not select.select([self.fd], [], [], remaining)[0]:
            raise TimeoutError
        return os.read(self.fd, n)


def _copy_out(holder, out, timeout_s=OUT_COPY_TIMEOUT_S):
    """Stream the holder's /hold (the worker's /out) to the host as a tar and extract it into `out`.

    Returns None, or the reason the copy failed or stopped. Bounded in bytes by `_extract_out`, and
    in time by timeout_s: past it, `docker cp` is killed and DockerTimeout is raised, because the worker has
    stopped and /out is small, so only the host can make the copy slow. It fails closed: a
    `docker cp` that exits non-zero, or a tar whose top-level entries differ in number from what /out
    holds (fewer: Docker skips sockets; more: the count or the copy is wrong), is a reason too, even
    when what did arrive reads as a complete archive. Bytes after the end of the archive are read and
    discarded, never interpreted, so that `docker cp` can never block on a full pipe: a second archive
    appended after the first is ignored, and its entries, missing from `seen`, fail closed through the
    count. Every read, the drain included, waits on the pipe against the same deadline, so the whole
    copy ends by it even if a child of `docker cp` inherited the pipe and outlives it.
    """
    proc = subprocess.Popen(["docker", "cp", f"{holder}:/hold", "-"], stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL)
    deadline = time.monotonic() + timeout_s
    fired = threading.Event()  # set before the kill, so no effect of it can be seen first

    def expire():
        fired.set()
        proc.kill()
    timer = threading.Timer(timeout_s, expire)
    timer.start()
    stream = _DeadlineReader(proc.stdout, deadline)
    seen, code, timed_out = set(), None, False
    reason = "/out could not be copied out of the container"
    try:
        reason = _extract_out(stream, out, seen=seen)
        if reason is None:
            # The archive ended. Read what docker cp may still write after it, discarding it, so that it
            # never blocks on a full pipe; then its own verdict. Both by the deadline.
            while stream.read(COPY_DRAIN_CHUNK):
                pass
            code = proc.wait(timeout=max(deadline - time.monotonic(), 0))
    except (TimeoutError, subprocess.TimeoutExpired):
        timed_out = True
    except (tarfile.TarError, OSError, EOFError) as e:
        reason = f"/out could not be copied out of the container: {type(e).__name__}"
    finally:
        timed_out = timed_out or fired.is_set()
        timer.cancel()
        with contextlib.suppress(OSError):
            proc.kill()
        proc.stdout.close()
        proc.wait()
    if timed_out:
        raise DockerTimeout(f"infrastructure error: /out could not be copied out within {timeout_s} s")
    if reason is not None:
        return reason
    if code != 0:
        return f"/out could not be copied out of the container: docker cp exited {code}"
    count = _count_out(holder)
    if count is None:
        return "/out could not be listed in the container"
    if count > len(seen):
        missing = count - len(seen)
        return f"{missing} {'entry' if missing == 1 else 'entries'} in /out could not be copied out (a socket, say)"
    if count != len(seen):  # the tar cannot carry a top-level name the listing lacks: the count or the copy is wrong
        return f"/out lists {count} {'entry' if count == 1 else 'entries'} in the container, but the copy carried {len(seen)}"
    return None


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
        _docker_cleanup("rm", "-f", name)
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
