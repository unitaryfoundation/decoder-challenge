"""Structural checks for a submission's weights files, .npz and .safetensors.

A submission may ship weights as .npz or .safetensors files (RULES.md: "no
pickles, no binaries"). The file extension alone proves nothing, so this reads
each file's structure without importing numpy or safetensors and without
loading any array:

* .npz: a ZIP archive (it must start with a ZIP header, so nothing can be
  prepended to it) whose members are plain ``<name>.npy`` files, stored or
  deflated, not encrypted, at most MAX_NPZ_MEMBERS of them. Each member is
  decompressed in chunks, never past MAX_DECOMPRESSED_BYTES in total, so a zip
  bomb is refused before it expands. Each member must be a valid NPY file
  (format 1.0, 2.0 or 3.0) whose header is a dict literal with a plain numeric
  or bool ``descr`` (no object, string, void, datetime or structured dtype, any
  of which may need pickle), and whose data is exactly ``prod(shape) * itemsize``
  bytes.
* .safetensors: an 8-byte little-endian header length, a UTF-8 JSON header of
  that length that maps each tensor name to its dtype, shape and data offsets
  (plus an optional ``__metadata__`` of strings), safe dtypes only, and offsets
  that tile the data buffer exactly: in order, no gap, no overlap, nothing left
  over.

``problem(name, data)`` returns None for a valid file, else a short reason.
Standard library only.
"""

import ast
import io
import json
import math
import struct
import zipfile
import zlib

# Decompressed bytes over every .npz member of one file. The worker has 4 GB, and
# the compressed weights are capped at 10 MB in total, so this is generous.
MAX_DECOMPRESSED_BYTES = 200_000_000
MAX_NPZ_MEMBERS = 1_000
MAX_NPY_HEADER_BYTES = 65_536
MAX_SAFETENSORS_HEADER_BYTES = 1_000_000
_CHUNK = 1 << 20

# NPY descr: byte order, kind, item size. Bool, signed and unsigned integers,
# floats and complex numbers only: nothing that needs pickle to load.
_NPY_DTYPES = {
    "b1": 1, "i1": 1, "u1": 1,
    "i2": 2, "u2": 2, "f2": 2,
    "i4": 4, "u4": 4, "f4": 4,
    "i8": 8, "u8": 8, "f8": 8, "c8": 8,
    "c16": 16,
}
_NPY_MAGIC = b"\x93NUMPY"
_SAFETENSORS_DTYPES = {
    "BOOL": 1, "U8": 1, "I8": 1,
    "U16": 2, "I16": 2, "F16": 2, "BF16": 2,
    "U32": 4, "I32": 4, "F32": 4,
    "U64": 8, "I64": 8, "F64": 8,
}


def _shape(value):
    """The shape as a tuple of non-negative ints, or None."""
    if not isinstance(value, (tuple, list)):
        return None
    if not all(isinstance(n, int) and not isinstance(n, bool) and n >= 0 for n in value):
        return None
    return tuple(value)


def npy_header(head):
    """Parse the start of an NPY file: (header_end, expected_data_bytes), or a str reason."""
    if not head.startswith(_NPY_MAGIC) or len(head) < 10:
        return "is not an NPY file"
    major, minor = head[6], head[7]
    if (major, minor) == (1, 0):
        size, start = struct.unpack("<H", head[8:10])[0], 10
    elif (major, minor) in ((2, 0), (3, 0)):
        if len(head) < 12:
            return "has a truncated NPY header"
        size, start = struct.unpack("<I", head[8:12])[0], 12
    else:
        return f"has unknown NPY format version {major}.{minor}"
    if size > MAX_NPY_HEADER_BYTES:
        return f"has an NPY header of {size:,} bytes, over {MAX_NPY_HEADER_BYTES:,}"
    raw = head[start:start + size]
    if len(raw) != size:
        return "has a truncated NPY header"
    try:
        text = raw.decode("utf-8" if major == 3 else "latin1")
        header = ast.literal_eval(text)
    except (ValueError, SyntaxError, UnicodeDecodeError, MemoryError, RecursionError):
        return "has an NPY header that is not a dict literal"
    if not isinstance(header, dict) or set(header) != {"descr", "fortran_order", "shape"}:
        return "has an NPY header without exactly descr, fortran_order and shape"
    descr = header["descr"]
    if not isinstance(descr, str):
        return "has a structured NPY dtype; only plain numeric and bool dtypes are allowed"
    kind = descr[1:] if descr[:1] in "<>|=" else descr
    if kind not in _NPY_DTYPES:
        return f"has NPY dtype {descr!r}; only plain numeric and bool dtypes are allowed"
    if not isinstance(header["fortran_order"], bool):
        return "has a non-bool fortran_order"
    shape = _shape(header["shape"])
    if shape is None:
        return "has an NPY shape that is not a tuple of non-negative ints"
    return start + size, math.prod(shape) * _NPY_DTYPES[kind]


def npz_problem(data, budget=MAX_DECOMPRESSED_BYTES):
    """None when ``data`` is a safe .npz archive, else a short reason."""
    # A local file header, or the end-of-directory record of an empty archive.
    if not (data.startswith(b"PK\x03\x04") or data.startswith(b"PK\x05\x06")):
        return "is not a ZIP archive (an .npz must start with a ZIP header)"
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
        members = archive.infolist()
    except (zipfile.BadZipFile, zipfile.LargeZipFile, ValueError, OSError, EOFError) as e:
        return f"is not a valid ZIP archive ({e})"
    if archive.comment:
        return "has a non-empty ZIP comment"
    if len(data) < 22 or data[-22:-18] != b"PK\x05\x06" or struct.unpack("<H", data[-2:])[0] != 0:
        return "has trailing data after the ZIP end-of-central-directory record"
    if len(members) > MAX_NPZ_MEMBERS:
        return f"has {len(members):,} members, over {MAX_NPZ_MEMBERS:,}"
    seen = set()
    left = budget
    for info in members:
        name = info.filename
        if not name.endswith(".npy") or "/" in name or "\\" in name or name.startswith(".") or name in seen:
            return f"has member {name!r}; an .npz holds only distinct top-level <name>.npy files"
        seen.add(name)
        if info.flag_bits & 0x1:
            return f"has encrypted member {name!r}"
        if info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
            return f"has member {name!r} compressed with method {info.compress_type}; only stored or deflated"
        if info.file_size > left:
            return f"decompresses to over {budget:,} bytes"
        body = bytearray()
        try:
            with archive.open(info) as f:
                while chunk := f.read(min(_CHUNK, left - len(body) + 1)):
                    body += chunk
                    if len(body) > left:
                        return f"decompresses to over {budget:,} bytes"
        except (zipfile.BadZipFile, zlib.error, ValueError, OSError, EOFError, NotImplementedError) as e:
            return f"has member {name!r} that does not decompress ({e})"
        left -= len(body)
        parsed = npy_header(bytes(body[:12 + MAX_NPY_HEADER_BYTES]))
        if isinstance(parsed, str):
            return f"has member {name!r} that {parsed}"
        start, expected = parsed
        if len(body) - start != expected:
            return f"has member {name!r} with {len(body) - start:,} data bytes where its header says {expected:,}"
    return None


def safetensors_problem(data):
    """None when ``data`` is a safe .safetensors file, else a short reason."""
    if len(data) < 8:
        return "is too short for a safetensors header"
    size = struct.unpack("<Q", data[:8])[0]
    if size > MAX_SAFETENSORS_HEADER_BYTES:
        return f"declares a header of {size:,} bytes, over {MAX_SAFETENSORS_HEADER_BYTES:,}"
    if 8 + size > len(data):
        return "declares a header longer than the file"
    try:
        text = data[8:8 + size].decode("utf-8")
    except UnicodeDecodeError:
        return "has a header that is not valid UTF-8"
    if not text.startswith("{"):
        return "has a header that is not a JSON object"

    def no_duplicates(pairs):
        keys = [k for k, _ in pairs]
        if len(set(keys)) != len(keys):
            raise ValueError("duplicate key")
        return dict(pairs)

    try:
        header = json.loads(text, object_pairs_hook=no_duplicates)
    except (ValueError, RecursionError) as e:
        return f"has a header that is not valid JSON ({e})"
    if not isinstance(header, dict):
        return "has a header that is not a JSON object"
    meta = header.pop("__metadata__", {})
    if not isinstance(meta, dict) or not all(isinstance(v, str) for v in meta.values()):
        return "has __metadata__ that is not a map of strings"
    buffer = len(data) - 8 - size
    spans = []
    for name, t in header.items():
        if not isinstance(t, dict) or set(t) != {"dtype", "shape", "data_offsets"}:
            return f"has tensor {name!r} without exactly dtype, shape and data_offsets"
        if t["dtype"] not in _SAFETENSORS_DTYPES:
            return f"has tensor {name!r} of dtype {t['dtype']!r}; allowed: {sorted(_SAFETENSORS_DTYPES)}"
        shape = _shape(t["shape"])
        offsets = t["data_offsets"]
        if shape is None:
            return f"has tensor {name!r} whose shape is not a list of non-negative ints"
        if (not isinstance(offsets, list) or len(offsets) != 2
                or not all(isinstance(n, int) and not isinstance(n, bool) for n in offsets)
                or not 0 <= offsets[0] <= offsets[1]):
            return f"has tensor {name!r} whose data_offsets are not [begin, end]"
        if offsets[1] - offsets[0] != math.prod(shape) * _SAFETENSORS_DTYPES[t["dtype"]]:
            return f"has tensor {name!r} whose data_offsets do not match its dtype and shape"
        spans.append((offsets[0], offsets[1], name))
    end = 0
    for begin, stop, name in sorted(spans):
        if begin != end:
            return f"has tensor {name!r} that leaves a gap or overlaps another in the data buffer"
        end = stop
    if end != buffer:
        return f"has a data buffer of {buffer:,} bytes where its tensors cover {end:,}"
    return None


def problem(name, data):
    """None when weights file ``name`` with bytes ``data`` is structurally safe, else a short reason."""
    if name.endswith(".npz"):
        why = npz_problem(data)
    elif name.endswith(".safetensors"):
        why = safetensors_problem(data)
    else:
        return f"{name} is not a weights file"
    return None if why is None else f"{name} {why}"
