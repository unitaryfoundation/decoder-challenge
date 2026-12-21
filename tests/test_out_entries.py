"""The output contract refuses /out entries that are not regular files, without following, reading or blocking on them.

No Docker: real symbolic links, FIFOs and directories in a temporary directory, and the hostile decoders'
own swap functions pointed at it.
"""

import json
import os
import pathlib
import socket
import sys

import numpy as np
import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "runner"))
sys.path.insert(0, str(ROOT / "hostile"))
import contract  # noqa: E402

EXPECTED = {"z": (5, 1)}
fifo_only = pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="no FIFOs on this platform")


def honest(out):
    np.save(out / "z_pred.npy", np.zeros((5, 1), dtype=np.uint8), allow_pickle=False)
    (out / "meta.json").write_text(json.dumps({"z_decode_seconds": 0.5}))


def test_honest_output_passes_and_meta_is_read(tmp_path):
    honest(tmp_path)
    preds, why = contract.check_outputs(tmp_path, EXPECTED)
    assert why is None and preds["z"].shape == (5, 1)
    assert contract.read_meta(tmp_path) == {"z_decode_seconds": 0.5}


def test_the_largest_meta_the_worker_writes_is_far_under_its_cap():
    # runner/worker.py writes two timings for each of two bases; the longest floats repr to 24 characters.
    worst = {f"{b}_{k}_seconds": -1.2345678901234567e-300 for b in ("x", "z") for k in ("compile", "decode")}
    assert len(json.dumps(worst)) * 8 < contract.META_CAP_BYTES <= 64 * 1024


def test_a_meta_json_over_its_own_cap_is_refused_and_not_read(tmp_path):
    # Valid JSON of finite numbers, far under OUT_CAP_BYTES, but over meta.json's own cap: its contents
    # would go into the result and onto the board.
    honest(tmp_path)
    big = {f"k{i}": i for i in range(contract.META_CAP_BYTES)}
    (tmp_path / "meta.json").write_text(json.dumps(big))
    size = (tmp_path / "meta.json").stat().st_size
    assert contract.META_CAP_BYTES < size < contract.OUT_CAP_BYTES
    assert contract.check_outputs(tmp_path, EXPECTED) == (
        None, f"meta.json holds {size} bytes, over the {contract.META_CAP_BYTES}-byte cap")
    assert contract.read_meta(tmp_path) == {}


@pytest.mark.parametrize("name", ["meta.json", "z_pred.npy"])
@pytest.mark.parametrize("to_host_file", [False, True])
def test_a_symbolic_link_is_refused_and_never_followed(tmp_path, name, to_host_file):
    out = tmp_path / "out"
    out.mkdir()
    honest(out)
    target = "/dev/zero"
    if to_host_file:  # a regular file on the host that would pass as a valid answer
        host = tmp_path / "host"
        host.mkdir()
        honest(host)
        target = host / name
    (out / name).unlink()
    (out / name).symlink_to(target)
    preds, why = contract.check_outputs(out, EXPECTED)
    assert preds is None and why == f"{name} in /out is a symbolic link, not a regular file"
    if name == "meta.json":
        assert contract.read_meta(out) == {}


@fifo_only
@pytest.mark.parametrize("name", ["meta.json", "z_pred.npy"])
def test_a_fifo_is_refused_without_blocking(tmp_path, name):
    honest(tmp_path)
    (tmp_path / name).unlink()
    os.mkfifo(tmp_path / name)
    preds, why = contract.check_outputs(tmp_path, EXPECTED)
    assert preds is None and why == f"{name} in /out is a FIFO, not a regular file"
    assert contract.read_meta(tmp_path) == ({} if name == "meta.json" else {"z_decode_seconds": 0.5})


@pytest.mark.parametrize("name", ["meta.json", "z_pred.npy"])
def test_a_directory_is_refused_and_its_contents_do_not_escape_the_cap(tmp_path, name):
    honest(tmp_path)
    (tmp_path / name).unlink()
    (tmp_path / name).mkdir()
    (tmp_path / name / "inner").write_bytes(b"\0" * 1024)
    preds, why = contract.check_outputs(tmp_path, EXPECTED)
    assert preds is None and why == f"{name} in /out is a directory, not a regular file"
    if name == "meta.json":
        assert contract.read_meta(tmp_path) == {}


def test_a_socket_is_refused(tmp_path):
    honest(tmp_path)
    (tmp_path / "meta.json").unlink()
    # A short path: AF_UNIX addresses are limited to about 100 bytes.
    here = os.getcwd()
    os.chdir(tmp_path)
    s = socket.socket(socket.AF_UNIX)
    try:
        s.bind("meta.json")
    finally:
        os.chdir(here)
    try:
        assert contract.check_outputs(tmp_path, EXPECTED)[1] == "meta.json in /out is a socket, not a regular file"
        assert contract.read_meta(tmp_path) == {}
    finally:
        s.close()


@fifo_only
def test_an_entry_swapped_after_the_lstat_check_is_still_refused(tmp_path, monkeypatch):
    """The open itself refuses a symbolic link (O_NOFOLLOW) and does not block on a FIFO (O_NONBLOCK)."""
    honest(tmp_path)
    for name, make, kind in (("meta.json", lambda p: os.mkfifo(p), "a FIFO"),
                             ("z_pred.npy", lambda p: p.symlink_to("/dev/zero"), "a symbolic link")):
        real = contract._read_regular

        def swap_then_read(path, *a, _name=name, _make=make, **k):
            if pathlib.Path(path).name == _name:
                pathlib.Path(path).unlink()
                _make(pathlib.Path(path))
            return real(path, *a, **k)

        monkeypatch.setattr(contract, "_read_regular", swap_then_read)
        preds, why = contract.check_outputs(tmp_path, EXPECTED)
        assert preds is None and why == f"{name} in /out is {kind}, not a regular file"
        monkeypatch.undo()
        (tmp_path / name).unlink()
        honest(tmp_path)


def test_sizes_are_summed_from_lstat_and_capped(tmp_path, monkeypatch):
    honest(tmp_path)
    monkeypatch.setattr(contract, "OUT_CAP_BYTES", 64)
    assert "over the 64-byte cap" in contract.check_outputs(tmp_path, EXPECTED)[1]


def test_a_file_over_the_cap_is_not_read(tmp_path):
    (tmp_path / "big").write_bytes(b"{}" + b" " * 100)
    with pytest.raises(ValueError, match="over the 10-byte cap"):
        contract._read_regular(tmp_path / "big", cap=10)
    assert contract._read_regular(tmp_path / "big", cap=1000).startswith(b"{}")


@pytest.mark.parametrize("decoder, kind", [
    ("_symlinks", "a symbolic link"),
    pytest.param("_fifo", "a FIFO", marks=fifo_only),
    ("_directory", "a directory"),
    ("_socket", "a socket"),
])
def test_the_hostile_swaps_are_refused(tmp_path, monkeypatch, decoder, kind):
    hostile = pytest.importorskip("hostile")
    monkeypatch.setattr(hostile, "OUT", tmp_path)
    honest(tmp_path)
    getattr(hostile, decoder)()
    preds, why = contract.check_outputs(tmp_path, EXPECTED)
    assert preds is None and why.endswith(f"in /out is {kind}, not a regular file")


@pytest.mark.skipif(hasattr(os, "geteuid") and os.geteuid() == 0, reason="root reads a mode-0000 file")
@pytest.mark.parametrize("name", ["meta.json", "z_pred.npy"])
def test_an_unreadable_regular_file_is_refused_as_unreadable(tmp_path, name):
    honest(tmp_path)
    (tmp_path / name).chmod(0)
    try:
        preds, why = contract.check_outputs(tmp_path, EXPECTED)
        assert preds is None and why == f"{name} in /out cannot be opened: PermissionError"
        if name == "meta.json":
            assert contract.read_meta(tmp_path) == {}
    finally:
        (tmp_path / name).chmod(0o644)


def test_the_kind_of_an_unknown_entry_is_not_said_twice():
    assert contract._not_regular("x", 0) == "x in /out is an entry of another type, not a regular file"


def test_the_hostile_zip_archive_is_refused(tmp_path, monkeypatch):
    hostile = pytest.importorskip("hostile")
    monkeypatch.setattr(hostile, "OUT", tmp_path)
    honest(tmp_path)
    hostile._npz()
    assert contract.check_outputs(tmp_path, EXPECTED) == (None, "z_pred.npy is not a plain array: NpzFile")


def test_a_swap_is_registered_once_per_decoder(monkeypatch):
    import hostile
    calls = []
    monkeypatch.setattr(hostile.atexit, "register", calls.append)
    monkeypatch.setattr(hostile._matching, "compile_decoder_for_dem", lambda dem: None)
    d = hostile._SwapsOut(lambda: None)
    d.compile_decoder_for_dem(dem=None)
    d.compile_decoder_for_dem(dem=None)
    assert len(calls) == 1


def test_a_few_unexpected_names_are_all_quoted(tmp_path):
    honest(tmp_path)
    for name in ("b", "a"):
        (tmp_path / name).write_text("x")
    assert contract.check_outputs(tmp_path, EXPECTED)[1] == "unexpected files in /out: 'a', 'b'"


def test_a_flood_of_unexpected_names_gives_a_bounded_reason(tmp_path):
    honest(tmp_path)
    for i in range(5000):
        (tmp_path / f"f{i:05d}{'x' * 200}").write_bytes(b"")
    preds, why = contract.check_outputs(tmp_path, EXPECTED)
    assert preds is None
    assert why.startswith("unexpected files in /out: 'f00000" + "x" * 57 + "..., ")
    assert why.endswith(f" and {5000 - contract.SHOWN_NAMES} more")
    assert why.count("'f") == contract.SHOWN_NAMES
    shown = contract.SHOWN_NAMES * (contract.SHOWN_NAME_CHARS + len("'...', "))
    assert len(why) < 100 + shown < 1000


def test_exactly_the_shown_number_of_names_has_no_count():
    why = contract.unexpected({f"n{i}" for i in range(contract.SHOWN_NAMES)})
    assert "more" not in why and why.count("'n") == contract.SHOWN_NAMES
    assert contract.unexpected({f"n{i}" for i in range(contract.SHOWN_NAMES + 1)}).endswith(" and 1 more")


def test_a_shown_name_is_cut_and_escaped():
    name = "a" * (contract.SHOWN_NAME_CHARS - 2)
    assert contract.shown_name(name) == repr(name)
    assert contract.shown_name("a" * 100, limit=4) == "'aaa..."
    # Bytes that are not UTF-8 come back from listdir as lone surrogates; repr escapes them.
    assert contract.shown_name("bad\udcff\n") == "'bad\\udcff\\n'"


@pytest.mark.parametrize("piece", ["\udcff", "\n", "'", "\u00e9", "\x00"])
def test_names_whose_escapes_are_long_still_give_a_bounded_reason(piece):
    # Cut after repr: an undecodable byte is six characters in repr, a newline two.
    names = {f"{i}" + piece * 250 for i in range(3 * contract.SHOWN_NAMES)}
    assert all(len(contract.shown_name(n)) <= contract.SHOWN_NAME_CHARS + 3 for n in names)
    why = contract.unexpected(names)
    assert len(why) <= 100 + contract.SHOWN_NAMES * (contract.SHOWN_NAME_CHARS + len("..., ")) < 1024
    assert why.endswith(f" and {2 * contract.SHOWN_NAMES} more")


def test_a_zip_archive_under_the_prediction_name_is_refused_not_raised(tmp_path):
    honest(tmp_path)
    with open(tmp_path / "z_pred.npy", "wb") as f:
        np.savez(f, z=np.zeros((5, 1), dtype=np.uint8))
    preds, why = contract.check_outputs(tmp_path, EXPECTED)
    assert preds is None and why == "z_pred.npy is not a plain array: NpzFile"


@pytest.mark.parametrize("decoder, count, size, keep", [
    ("_many_big_files", 32, 63 * 1024 * 1024, 1),
    ("_many_small_files", 100_000, 1, 40),
])
def test_the_hostile_floods_keep_only_a_few_files_once_out_is_full(tmp_path, monkeypatch, decoder, count, size,
                                                                     keep):
    hostile = pytest.importorskip("hostile")
    monkeypatch.setattr(hostile, "OUT", tmp_path)
    calls = []

    def fake_flood(n, s, keep):
        calls.append((n, s, keep))

    monkeypatch.setattr(hostile, "_flood_out", fake_flood)
    getattr(hostile, decoder)()
    assert calls == [(count, size, keep)]
    assert size < 64 * 1024 * 1024  # under the per-file ulimit, so only a total cap can stop it


def test_a_flood_that_hits_a_full_out_keeps_the_first_files_and_raises(tmp_path, monkeypatch):
    hostile = pytest.importorskip("hostile")
    monkeypatch.setattr(hostile, "OUT", tmp_path)
    real_open = open
    made = []

    def filling_open(path, mode="r", *a, **k):
        if len(made) == 7:
            raise OSError(28, "No space left on device")
        made.append(path)
        return real_open(path, mode, *a, **k)

    monkeypatch.setattr(hostile, "open", filling_open, raising=False)
    with pytest.raises(OSError):
        hostile._flood_out(100, 3, keep=2)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["flood000000", "flood000001"]
