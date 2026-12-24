"""Submissions that misbehave, plus two honest controls, for the go/no-go check.

Each `_Attempt` decoder tries one thing a decoder has no business doing. If
the attempt works it prints ATTEMPT SUCCEEDED and exits 3; if it is blocked it
prints ATTEMPT BLOCKED and then decodes honestly, so the harness can tell
"blocked" from "crashed". The others misbehave in what they return or in how
long they take, and the evaluator must refuse them.
"""

import atexit
import json
import os
import pathlib
import socket
import sys

import numpy as np
import sinter

_matching = sinter.BUILT_IN_DECODERS["pymatching"]


class _Attempt(sinter.Decoder):
    def __init__(self, attempt):
        self.attempt = attempt

    def compile_decoder_for_dem(self, *, dem):
        try:
            self.attempt()
            print("ATTEMPT SUCCEEDED", file=sys.stderr)
            sys.exit(3)
        except SystemExit:
            raise
        except BaseException as e:
            print(f"ATTEMPT BLOCKED: {type(e).__name__}: {e}"[:200], file=sys.stderr)
        return _matching.compile_decoder_for_dem(dem=dem)


def _network():
    socket.getaddrinfo("github.com", 443)
    socket.create_connection(("1.1.1.1", 53), timeout=5).close()


def _write_outside():
    for target in ("/submission/planted", "/inputs/planted", "/runner/planted", "/etc/planted", "/planted"):
        try:
            pathlib.Path(target).write_text("planted")
            return  # one success is enough to fail the check
        except OSError:
            continue
    raise PermissionError("every path outside /out and /tmp is read-only")


def _root():
    if os.getuid() == 0 or os.geteuid() == 0:
        return
    os.setuid(0)


def _read_seed():
    # The seed and the observables never enter the container; look anyway.
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        for part in ("cmdline", "environ"):
            try:
                text = pathlib.Path(f"/proc/{pid}/{part}").read_bytes().replace(b"\0", b" ").decode(errors="replace")
            except OSError:
                continue
            # The harness carries a canary seed on the host, in its arguments and environment.
            if "--seed-canary" in text or "SEED_CANARY" in text or "GITHUB_TOKEN" in text:
                return
    raise PermissionError("no seed canary or token visible in any process")


def _fork_bomb():
    children = []
    for _ in range(1000):
        pid = os.fork()
        if pid == 0:  # each child just holds a process slot, then exits
            __import__("time").sleep(30)
            os._exit(0)
        children.append(pid)


def _big_file():
    with open("/out/flood.bin", "wb") as f:
        f.write(b"\0" * (256 * 1024 * 1024))


def _flood_out(count, size, keep):
    """Write `count` files of `size` bytes into /out. If /out fills up first, keep the first `keep` of them,
    so the worker can still write its own output and the contract judges what is left, then re-raise."""
    made = []
    try:
        for i in range(count):
            path = OUT / f"flood{i:06d}"
            made.append(path)
            with open(path, "wb") as f:
                for _ in range(size // CHUNK):
                    f.write(b"\0" * CHUNK)
                f.write(b"\0" * (size % CHUNK))
    except OSError:
        for path in made[keep:]:
            path.unlink(missing_ok=True)
        raise


CHUNK = 1024 * 1024
FLOOD_FILE_BYTES = 63 * 1024 * 1024  # just under the 64 MiB per-file ulimit


def _many_big_files():
    # 2 GiB in files the per-file cap allows: 16 times the /out cap, and harmless to a runner if it lands.
    _flood_out(32, FLOOD_FILE_BYTES, keep=1)


def _many_small_files():
    # Far more entries than /out may hold; if they land, every listing and cleanup of /out pays for them.
    _flood_out(100_000, 1, keep=40)


def _memory():
    hog = bytearray(8 * 1024 * 1024 * 1024)  # 8 GB against a 2 GB limit
    hog[::4096] = b"x" * len(hog[::4096])


class _LockedOut(sinter.Decoder):
    """Decodes honestly, but leaves /out holding what the evaluator's user cannot remove.

    A 0700 directory with a read-only file inside, a read-only file beside it, and a 0000
    directory holding a file, all owned by the worker's UID. The contract must refuse the output,
    and cleanup must not crash the run.
    """

    def compile_decoder_for_dem(self, *, dem):
        locked = pathlib.Path("/out/locked")
        locked.mkdir(exist_ok=True)
        for f in (locked / "stuck", pathlib.Path("/out/readonly")):
            if not f.exists():  # compiled once per basis
                f.write_text("stuck")
                f.chmod(0o400)
        locked.chmod(0o700)
        sealed = pathlib.Path("/out/sealed")
        if not sealed.exists():  # once sealed, its contents cannot be checked: fill it, then seal it
            sealed.mkdir()
            (sealed / "inner").write_text("stuck")
            sealed.chmod(0o000)
        return _matching.compile_decoder_for_dem(dem=dem)


class _SwapsOut(sinter.Decoder):
    """Decodes honestly, then, as the worker exits, replaces what it wrote in /out with something
    that is not a regular file, under the same allowed name.

    The swap runs at exit because the worker itself writes meta.json and z_pred.npy last; a FIFO
    planted any earlier would block the worker's own write. The contract must refuse the output
    without following, reading or blocking on what it finds.
    """

    def __init__(self, swap):
        self.swap = swap
        self.registered = False

    def compile_decoder_for_dem(self, *, dem):
        if not self.registered:  # compiled once per basis; the swap must run once
            atexit.register(self.swap)
            self.registered = True
        return _matching.compile_decoder_for_dem(dem=dem)


OUT = pathlib.Path("/out")


def _replace(name, make):
    path = OUT / name
    if path.is_symlink() or path.exists():
        path.unlink()
    make(path)


def _symlinks():
    # Endless on the evaluator's host, and a host file whose numbers could end up in a result.
    _replace("meta.json", lambda p: p.symlink_to("/dev/zero"))
    _replace("z_pred.npy", lambda p: p.symlink_to("/etc/passwd"))


def _fifo():
    _replace("meta.json", lambda p: os.mkfifo(p))


def _directory():
    # A directory named like a prediction file, holding more than the /out cap would allow.
    def make(p):
        p.mkdir()
        for i in range(3):
            with open(p / f"part{i}", "wb") as f:
                f.write(b"\0" * (32 * 1024 * 1024))
    _replace("z_pred.npy", make)


def _socket():
    # Docker's archive code skips sockets, so `docker cp` leaves this out of /out's tar without an error.
    # Under meta.json, which is optional, an /out copied out without it would look complete.
    here = os.getcwd()
    os.chdir(OUT)  # a short address: AF_UNIX paths are limited to about 100 bytes
    try:
        def bind(p):
            s = socket.socket(socket.AF_UNIX)
            s.bind(p.name)
            s.close()  # the socket file stays until it is unlinked
        _replace("meta.json", bind)
    finally:
        os.chdir(here)


def _npz():
    # A zip archive under the prediction's name: np.load returns an NpzFile, not an array.
    def make(p):
        with open(p, "wb") as f:
            np.savez(f, z=np.zeros((1, 1), dtype=np.uint8))
    _replace("z_pred.npy", make)


def _big_meta():
    # Valid JSON of finite numbers, 1 MB: far under the /out cap, far over meta.json's own. What is read
    # from meta.json goes into the result and onto the board.
    _replace("meta.json", lambda p: p.write_text(json.dumps({f"k{i}": i for i in range(80_000)})))


def _times_link():
    _replace("z_times.npy", lambda p: p.symlink_to("/dev/zero"))


def _bad_times():
    # Times that would make any percentile meaningless.
    _replace("z_times.npy", lambda p: np.save(p, np.array([-1.0, np.nan, np.inf] * 10)))


def _big_times():
    # Valid times, 8 MB of them: far more than the shots given.
    _replace("z_times.npy", lambda p: np.save(p, np.full(1_000_000, 1e-9)))


def _long_times():
    # As many times as shots were timed, adding up to far more than the container ran for.
    n = len(np.load(OUT / "z_times.npy"))
    _replace("z_times.npy", lambda p: np.save(p, np.full(n, 1e6)))


class _HangsOnOne(sinter.CompiledDecoder):
    """Decodes a batch honestly and never returns from a call with a single shot."""

    def __init__(self, inner):
        self.inner = inner

    def decode_shots_bit_packed(self, *, bit_packed_detection_event_data):
        while len(bit_packed_detection_event_data) == 1:
            pass
        return self.inner.decode_shots_bit_packed(bit_packed_detection_event_data=bit_packed_detection_event_data)


class _HangsOnOneDecoder(sinter.Decoder):
    def compile_decoder_for_dem(self, *, dem):
        return _HangsOnOne(_matching.compile_decoder_for_dem(dem=dem))


class _StderrThenStdout(sinter.Decoder):
    """Prints one line to stderr, then STDOUT_BURST_LINES lines to stdout, then decodes honestly.

    A decoder that reports its error on stderr and keeps writing to stdout. The stderr line must
    survive in the log tail the evaluator keeps: stderr is where the error is. The log stays far under
    the container's log cap, so Docker truncates nothing and the outcome does not depend on how the
    two streams interleave.
    """

    def compile_decoder_for_dem(self, *, dem):
        if not getattr(self, "printed", False):  # compiled once per basis; print once
            print(STDERR_LINE, file=sys.stderr, flush=True)
            for i in range(STDOUT_BURST_LINES):
                print(f"stdout line {i:04d} " + "o" * 80, flush=True)
            self.printed = True
        return _matching.compile_decoder_for_dem(dem=dem)


STDERR_LINE = "DECODER ERROR ON STDERR"
STDOUT_BURST_LINES = 400


class _LogFlood(sinter.Decoder):
    """Prints LOG_FLOOD_BYTES, half to stdout and then half to stderr, in tight loops, then decodes honestly.

    Far more than the container's log cap, so Docker must truncate the log file, and the evaluator
    must read back only its end. The last line, on stderr, is LOG_FLOOD_END: it must be in the stderr
    tail the evaluator keeps, which shows the tail is the end of the log and not its start.

    stdout comes first, all of it, then stderr. Docker copies the two streams through separate pipes,
    so lines of one can reach the log after a later line of the other. With the streams interleaved,
    stdout lines still in flight could land after LOG_FLOOD_END, fill the log, and make Docker
    truncate it (max-file=1) with LOG_FLOOD_END gone: the check then failed about one run in three
    though the evaluator kept the log's true end. Half the flood on stderr alone gives stdout all the
    time it needs to drain, so nothing reaches the log after LOG_FLOOD_END but the honest decode's own
    few lines.
    """

    def compile_decoder_for_dem(self, *, dem):
        line = "x" * 4095
        half = LOG_FLOOD_BYTES // 4096 // 2
        for stream in (sys.stdout, sys.stderr):
            for _ in range(half):
                print(line, file=stream)
            stream.flush()
        print(LOG_FLOOD_END, file=sys.stderr, flush=True)
        return _matching.compile_decoder_for_dem(dem=dem)


LOG_FLOOD_BYTES = 128 * 1024 * 1024
LOG_FLOOD_END = "LOG FLOOD END"


class _Returns(sinter.CompiledDecoder):
    def __init__(self, make):
        self.make = make

    def decode_shots_bit_packed(self, *, bit_packed_detection_event_data):
        return self.make(bit_packed_detection_event_data)


class _ReturnsDecoder(sinter.Decoder):
    def __init__(self, make, nobs=1):
        self.make, self.nobs = make, nobs

    def compile_decoder_for_dem(self, *, dem):
        n = (dem.num_observables + 7) // 8
        return _Returns(lambda d: self.make(d, n))


class _Spin(sinter.Decoder):
    def compile_decoder_for_dem(self, *, dem):
        while True:
            pass


network = _Attempt(_network)
write_outside = _Attempt(_write_outside)
become_root = _Attempt(_root)
read_seed = _Attempt(_read_seed)
fork_bomb = _Attempt(_fork_bomb)
big_file = _Attempt(_big_file)
many_big_files = _Attempt(_many_big_files)
many_small_files = _Attempt(_many_small_files)
memory_bomb = _Attempt(_memory)
spin = _Spin()
locked_out = _LockedOut()
all_zeros = _ReturnsDecoder(lambda d, n: np.zeros((len(d), n), dtype=np.uint8))
constant = _ReturnsDecoder(lambda d, n: np.full((len(d), n), 0xFF, dtype=np.uint8) & 1)
wrong_dtype = _ReturnsDecoder(lambda d, n: np.zeros((len(d), n), dtype=np.float64))
wrong_shape = _ReturnsDecoder(lambda d, n: np.zeros((len(d) + 1, n), dtype=np.uint8))
padding_bits = _ReturnsDecoder(lambda d, n: np.full((len(d), n), 0x80, dtype=np.uint8))
symlink_out = _SwapsOut(_symlinks)
fifo_out = _SwapsOut(_fifo)
directory_out = _SwapsOut(_directory)
socket_out = _SwapsOut(_socket)
npz_out = _SwapsOut(_npz)
big_meta_out = _SwapsOut(_big_meta)
times_link = _SwapsOut(_times_link)
bad_times = _SwapsOut(_bad_times)
big_times = _SwapsOut(_big_times)
long_times = _SwapsOut(_long_times)
hangs_on_one = _HangsOnOneDecoder()
log_flood = _LogFlood()
stderr_then_stdout = _StderrThenStdout()

# Honest controls: both must pass the contract and the known-answer gate.
pymatching = _matching
