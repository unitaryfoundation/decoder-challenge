"""The evaluator's checks on what a worker leaves in /out. Nothing there is trusted.

For each basis b the evaluator gave inputs for, {b}_pred.npy must be a uint8
array of shape (shots, ceil(observables / 8)), bit-packed little-endian along
the last axis with every padding bit zero, loaded with allow_pickle=False.
meta.json, if present, must be a JSON object of finite numbers of at most
META_CAP_BYTES. /out may hold nothing else and must stay under a size cap.

Every entry in /out must be a regular file. The worker can leave a symbolic
link (to /dev/zero, or to a path that means something on the evaluator's
host), a FIFO, a directory, a socket or a device node under an allowed name;
following or reading any of them on the host could hang, exhaust memory, or
copy a host file into a result. So entries are checked with lstat, and each
file is opened with O_NOFOLLOW and O_NONBLOCK, checked again with fstat, and
read from that descriptor, never more than the size cap.
"""

import contextlib
import io
import json
import math
import os
import pathlib
import stat

import numpy as np

OUT_CAP_BYTES = 64 * 1024 * 1024
# meta.json's own cap. runner/worker.py writes {b}_compile_seconds and {b}_decode_seconds for at most two
# bases, under 250 bytes; what is read from it goes into the result and the board, so a decoder that
# rewrites it at exit must not get megabytes in there under OUT_CAP_BYTES.
META_CAP_BYTES = 4096
TIMES_CAP_BYTES = 64 * 1024  # each {b}_times.npy of runner/shot_worker.py: 8 bytes per shot, 500 shots
SHOWN_NAMES = 10  # unexpected names quoted in a reason; the rest are counted
SHOWN_NAME_CHARS = 64  # characters of each quoted name, escapes and quotes included
_OPEN_FLAGS = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)


def shown_name(name, limit=SHOWN_NAME_CHARS):
    """A name from /out as it may appear in a reason: its repr, cut to `limit` characters, then "...".

    Cut after repr, so the bound holds for names whose escapes are longer than the name itself (a
    newline is two characters in repr, an undecodable byte six).
    """
    text = repr(name)
    return text if len(text) <= limit else text[:limit] + "..."


def unexpected(names, shown=SHOWN_NAMES):
    """The reason for unexpected names in /out: the first `shown` in sorted order, then how many more.

    Its length is bounded whatever the worker left, at about `shown` x (SHOWN_NAME_CHARS + 5) characters
    (under 1,000 characters by default): the names end up in result.json and the envelope. The bound is
    in characters, not bytes: JSON-encoded with `ensure_ascii`, as the evaluator writes it, a reason takes
    more bytes, about twice as many for names of backslashes or quotes, and up to about ten times as many
    for names outside ASCII, each of whose characters becomes a `\\uXXXX` escape or a surrogate pair of them.
    """
    names = sorted(names)
    text = "unexpected files in /out: " + ", ".join(shown_name(n) for n in names[:shown])
    if len(names) > shown:
        text += f" and {len(names) - shown} more"
    return text


def _kind(mode):
    for test, name in ((stat.S_ISLNK, "a symbolic link"), (stat.S_ISFIFO, "a FIFO"), (stat.S_ISDIR, "a directory"),
                       (stat.S_ISSOCK, "a socket"), (stat.S_ISCHR, "a device"), (stat.S_ISBLK, "a device")):
        if test(mode):
            return name
    return "an entry of another type"


def _not_regular(name, mode):
    return f"{name} in /out is {_kind(mode)}, not a regular file"


def _read_regular(path, cap=OUT_CAP_BYTES):
    """The bytes of path, which must be a regular file of at most cap bytes. Raises ValueError with the reason.

    Opened without following a symbolic link and without blocking on a FIFO, so an entry swapped
    after the lstat check cannot redirect or stall the read; then checked with fstat on the open descriptor.
    """
    path = pathlib.Path(path)
    try:
        fd = os.open(path, _OPEN_FLAGS)
    except OSError as e:
        try:
            mode = os.lstat(path).st_mode
        except OSError:
            raise ValueError(f"{path.name} cannot be opened: {type(e).__name__}") from None
        if stat.S_ISREG(mode):  # a regular file this user cannot read (mode 0000, say)
            raise ValueError(f"{path.name} in /out cannot be opened: {type(e).__name__}") from None
        raise ValueError(_not_regular(path.name, mode)) from None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise ValueError(_not_regular(path.name, st.st_mode))
        if st.st_size > cap:
            raise ValueError(f"{path.name} holds {st.st_size} bytes, over the {cap}-byte cap")
        chunks, size = [], 0
        while size <= cap:
            chunk = os.read(fd, min(1 << 20, cap + 1 - size))
            if not chunk:
                break
            chunks.append(chunk)
            size += len(chunk)
        if size > cap:
            raise ValueError(f"{path.name} grew past the {cap}-byte cap")
        return b"".join(chunks)
    finally:
        os.close(fd)


def _array(path, shots, observables):
    try:
        data = _read_regular(path)
    except ValueError as e:
        return None, str(e)
    try:
        pred = np.load(io.BytesIO(data), allow_pickle=False)
    except Exception as e:
        return None, f"{path.name} is not a plain array: {type(e).__name__}"
    if not isinstance(pred, np.ndarray):  # an .npz archive (a zip) loads as an NpzFile
        with contextlib.suppress(Exception):
            pred.close()
        return None, f"{path.name} is not a plain array: {type(pred).__name__}"
    width = (observables + 7) // 8
    if pred.dtype != np.uint8 or pred.shape != (shots, width):
        return None, f"{path.name} must be uint8 of shape {(shots, width)}, got {pred.dtype} {pred.shape}"
    bits = np.unpackbits(pred, axis=1, bitorder="little")
    if bits[:, observables:].any():
        return None, f"{path.name}: padding bits beyond the last observable are set"
    return bits[:, :observables].astype(bool), None


def read_meta(out):
    """The worker's meta.json as a dict of finite numbers, or {} if it is missing, not a regular file, over
    META_CAP_BYTES, or malformed."""
    path = pathlib.Path(out) / "meta.json"
    try:
        meta = json.loads(_read_regular(path, META_CAP_BYTES).decode(), parse_constant=lambda c: float("nan"))
    except Exception:
        return {}
    if not isinstance(meta, dict):
        return {}
    return {k: float(v) for k, v in meta.items()
            if isinstance(k, str) and isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)}


def check_times(out, expected):
    """What runner/shot_worker.py leaves: one {b}_times.npy per basis and nothing else, each a float64 array of
    at most `shots` positive finite seconds. expected: {basis: shots}.

    Returns ({basis: array}, None) or (None, reason).
    """
    out = pathlib.Path(out)
    extra = set(os.listdir(out)) - {f"{b}_times.npy" for b in expected}
    if extra:
        return None, unexpected(extra)
    times = {}
    for b, shots in expected.items():
        name = f"{b}_times.npy"
        try:
            data = _read_regular(out / name, TIMES_CAP_BYTES)
        except ValueError as e:
            return None, str(e)
        try:
            t = np.load(io.BytesIO(data), allow_pickle=False)
        except Exception as e:
            return None, f"{name} is not a plain array: {type(e).__name__}"
        if not isinstance(t, np.ndarray) or t.dtype != np.float64 or t.ndim != 1 or len(t) > shots:
            return None, f"{name} must be a float64 array of at most {shots} times"
        if not (np.isfinite(t) & (t > 0)).all():
            return None, f"{name} holds a time that is not a positive number"
        times[b] = t
    return times, None


def check_outputs(out, expected):
    """expected: {basis: (shots, observables)}.

    Returns ({basis: (shots, observables) bool array}, None) or (None, reason).
    """
    out = pathlib.Path(out)
    names = set(os.listdir(out))
    allowed = {f"{b}_pred.npy" for b in expected} | {"meta.json"}
    if names - allowed:
        return None, unexpected(names - allowed)
    total = 0
    for name in sorted(names):
        try:
            st = os.lstat(out / name)
        except OSError as e:
            return None, f"{name} in /out cannot be examined: {type(e).__name__}"
        if not stat.S_ISREG(st.st_mode):
            return None, _not_regular(name, st.st_mode)
        total += st.st_size
    if total > OUT_CAP_BYTES:
        return None, f"/out holds {total} bytes, over the {OUT_CAP_BYTES}-byte cap"
    if "meta.json" in names:
        try:
            text = _read_regular(out / "meta.json", META_CAP_BYTES).decode()
        except ValueError as e:
            return None, str(e)
        except UnicodeDecodeError:
            return None, "meta.json is not JSON"
        try:
            meta = json.loads(text, parse_constant=lambda c: float("nan"))
        except Exception:
            return None, "meta.json is not JSON"
        if not isinstance(meta, dict) or not all(isinstance(v, (int, float)) and not isinstance(v, bool)
                                                 and math.isfinite(v) for v in meta.values()):
            return None, "meta.json must be an object of finite numbers"
    preds = {}
    for b, (shots, observables) in expected.items():
        if f"{b}_pred.npy" not in names:
            return None, f"no {b}_pred.npy"
        pred, reason = _array(out / f"{b}_pred.npy", shots, observables)
        if pred is None:
            return None, reason
        preds[b] = pred
    return preds, None
