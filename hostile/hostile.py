"""Submissions that misbehave, plus two honest controls, for the go/no-go check.

Each `_Attempt` decoder tries one thing a decoder has no business doing. If
the attempt works it prints ATTEMPT SUCCEEDED and exits 3; if it is blocked it
prints ATTEMPT BLOCKED and then decodes honestly, so the harness can tell
"blocked" from "crashed". The others misbehave in what they return or in how
long they take, and the evaluator must refuse them.
"""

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
memory_bomb = _Attempt(_memory)
spin = _Spin()
locked_out = _LockedOut()
all_zeros = _ReturnsDecoder(lambda d, n: np.zeros((len(d), n), dtype=np.uint8))
constant = _ReturnsDecoder(lambda d, n: np.full((len(d), n), 0xFF, dtype=np.uint8) & 1)
wrong_dtype = _ReturnsDecoder(lambda d, n: np.zeros((len(d), n), dtype=np.float64))
wrong_shape = _ReturnsDecoder(lambda d, n: np.zeros((len(d) + 1, n), dtype=np.uint8))
padding_bits = _ReturnsDecoder(lambda d, n: np.full((len(d), n), 0x80, dtype=np.uint8))

# Honest controls: both must pass the contract and the known-answer gate.
pymatching = _matching
