"""The structural check on a submission's .npz and .safetensors weights."""

import io
import json
import struct
import zipfile

import numpy as np
import pytest

import check_size_budget as B
import weights_format as W


def npz(compressed=True, **arrays):
    buf = io.BytesIO()
    (np.savez_compressed if compressed else np.savez)(buf, **arrays)
    return buf.getvalue()


def zipped(members, method=zipfile.ZIP_DEFLATED):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", method) as z:
        for name, body in members.items():
            z.writestr(name, body)
    return buf.getvalue()


def npy(array, allow_pickle=False):
    buf = io.BytesIO()
    np.save(buf, array, allow_pickle=allow_pickle)
    return buf.getvalue()


def safetensors(tensors, metadata=None, pad=0):
    """A safetensors file built by hand: {name: (dtype, shape, bytes)}, laid out in order."""
    header, data, at = {}, b"", 0
    for name, (dtype, shape, body) in tensors.items():
        header[name] = {"dtype": dtype, "shape": list(shape), "data_offsets": [at, at + len(body)]}
        data += body
        at += len(body)
    if metadata is not None:
        header["__metadata__"] = metadata
    raw = json.dumps(header).encode() + b" " * pad
    return struct.pack("<Q", len(raw)) + raw + data


@pytest.mark.parametrize("data", [
    npz(w=np.zeros((3, 4))),
    npz(compressed=False, a=np.arange(5, dtype=np.int64), b=np.array([True, False]), c=np.zeros(2, np.complex64)),
    npz(e=np.zeros((0, 7), np.uint8)),
    npz(f=np.asfortranarray(np.ones((3, 2), np.float16))),
    npz(),
])
def test_numpy_written_npz_passes(data):
    assert W.npz_problem(data) is None


@pytest.mark.parametrize("data, needle", [
    (npz(o=np.array([{"x": 1}], dtype=object)), "only plain numeric and bool dtypes"),
    (zipped({"o.npy": npy(np.array([1, "a"], dtype=object), allow_pickle=True)}), "only plain numeric and bool"),
    (npz(s=np.array(["abc"])), "only plain numeric and bool dtypes"),
    (npz(r=np.zeros(2, dtype=[("a", "<f8"), ("b", "<i4")])), "structured NPY dtype"),
    (npz(t=np.array(["2020-01-01"], dtype="datetime64[D]")), "only plain numeric and bool dtypes"),
    (b"\x7fELF" + b"\0" * 64, "is not a ZIP archive"),
    (b"#!/bin/sh\nexit 0\n" + npz(w=np.zeros(2)), "is not a ZIP archive"),
    (b"PK\x03\x04" + b"\0" * 10, "is not a valid ZIP archive"),
    (zipped({"w.txt": b"hi"}), "holds only distinct top-level <name>.npy files"),
    (zipped({"sub/w.npy": npy(np.zeros(2))}), "holds only distinct top-level <name>.npy files"),
    (zipped({"w.npy": b"not an npy file"}), "is not an NPY file"),
    (zipped({"w.npy": npy(np.zeros(4))[:-8]}), "data bytes where its header says"),
    (zipped({"w.npy": npy(np.zeros(4)) + b"\0" * 8}), "data bytes where its header says"),
    (zipped({"w.npy": b"\x93NUMPY\x01\x00\x10\x00__import__('os')\n"}), "not a dict literal"),
    (npz(w=np.zeros(2)) + b"trailing", "trailing data after the ZIP end-of-central-directory record"),
])
def test_unsafe_or_malformed_npz_is_refused(data, needle):
    why = W.npz_problem(data)
    assert why is not None and needle in why, why


def test_npz_with_zip_comment_is_refused():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("w.npy", npy(np.zeros(2)))
        z.comment = b"smuggled comment"
    why = W.npz_problem(buf.getvalue())
    assert why is not None and "non-empty ZIP comment" in why, why


def test_a_zip_bomb_is_refused_before_it_expands():
    # 300 MB of zeros deflates to about 300 KB: well under the weights cap, far over the decompressed cap.
    body = npy(np.zeros(300_000_000 // 8))
    bomb = zipped({"w.npy": body})
    assert len(bomb) < 1_000_000
    assert "decompresses to over" in W.npz_problem(bomb)


def test_a_bomb_that_lies_about_its_size_is_still_stopped():
    bomb = bytearray(zipped({"w.npy": npy(np.zeros(1_000_000))}))
    # Rewrite the declared uncompressed size, in the local and the central header, to 100 bytes.
    for sig, offset in ((b"PK\x03\x04", 22), (b"PK\x01\x02", 24)):
        at = bomb.index(sig)
        bomb[at + offset:at + offset + 4] = struct.pack("<I", 100)
    assert "decompresses to over" in W.npz_problem(bytes(bomb), budget=1_000_000) or \
        "does not decompress" in W.npz_problem(bytes(bomb), budget=1_000_000)


def test_valid_safetensors_passes_and_loads_with_the_pinned_library():
    data = safetensors({
        "w": ("F32", (2, 3), np.arange(6, dtype="<f4").tobytes()),
        "mask": ("BOOL", (4,), bytes([1, 0, 0, 1])),
        "empty": ("I64", (0,), b""),
    }, metadata={"format": "np"}, pad=5)
    assert W.safetensors_problem(data) is None
    st = pytest.importorskip("safetensors.numpy")
    loaded = st.load(data)
    assert loaded["w"].tolist() == [[0, 1, 2], [3, 4, 5]] and loaded["mask"].tolist() == [True, False, False, True]


def test_safetensors_written_by_the_library_passes():
    st = pytest.importorskip("safetensors.numpy")
    data = st.save({"a": np.ones((3, 3), np.float64), "b": np.arange(4, dtype=np.int32)}, metadata={"k": "v"})
    assert W.safetensors_problem(data) is None


F4 = np.zeros(2, "<f4").tobytes()


def _raw_header(text, data=b""):
    raw = text.encode()
    return struct.pack("<Q", len(raw)) + raw + data


@pytest.mark.parametrize("data, needle", [
    (b"\0" * 4, "too short"),
    (struct.pack("<Q", 2**40) + b"{}", "over 1,000,000"),
    (struct.pack("<Q", 100) + b"{}", "longer than the file"),
    (struct.pack("<Q", 2) + b"\xff\xfe", "not valid UTF-8"),
    (_raw_header("[1]"), "not a JSON object"),
    (_raw_header("{oops"), "not valid JSON"),
    (_raw_header('{"a": {"dtype": "F32", "shape": [2], "data_offsets": [0, 8]}, '
                 '"a": {"dtype": "F32", "shape": [2], "data_offsets": [0, 8]}}', F4), "not valid JSON"),
    (safetensors({"o": ("OBJECT", (1,), b"\0")}), "of dtype 'OBJECT'"),
    (safetensors({"f8": ("F8_E4M3", (1,), b"\0")}), "of dtype 'F8_E4M3'"),
    (safetensors({"w": ("F32", (3,), F4)}), "do not match its dtype and shape"),
    (safetensors({"w": ("F32", (-2,), F4)}), "shape is not a list of non-negative ints"),
    (safetensors({"w": ("F32", (2,), F4)}) + b"\0" * 4, "data buffer of 12 bytes where its tensors cover 8"),
    (safetensors({"w": ("F32", (2,), F4)})[:-4], "data buffer of 4 bytes"),
    (safetensors({"w": ("F32", (2,), F4)}, metadata={"n": 1}), "__metadata__ that is not a map of strings"),
    (_raw_header('{"a": {"dtype": "F32", "shape": [2], "data_offsets": [0, 8]}, '
                 '"b": {"dtype": "F32", "shape": [2], "data_offsets": [4, 12]}}', F4 + F4[:4]), "gap or overlaps"),
    (_raw_header('{"a": {"dtype": "F32", "shape": [2], "data_offsets": [8, 16]}}', F4 + F4), "gap or overlaps"),
    (_raw_header('{"a": {"dtype": "F32", "shape": [2]}}', F4), "without exactly dtype, shape and data_offsets"),
])
def test_malformed_safetensors_is_refused(data, needle):
    why = W.safetensors_problem(data)
    assert why is not None and needle in why, why


def test_problem_names_the_file():
    assert W.problem("w.npz", npz(w=np.zeros(1))) is None
    assert W.problem("w.safetensors", b"").startswith("w.safetensors is too short")


def test_the_tree_budget_leaves_room_for_the_submissions_and_suite_budgets():
    assert B.TREE_BUDGET_BYTES > B.SUBMISSIONS_BUDGET_BYTES + B.SUITE_BUDGET_BYTES
