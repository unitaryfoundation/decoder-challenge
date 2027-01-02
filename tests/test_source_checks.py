"""The checks that read a submission's Python modules without running them (verify/source_checks.py)."""

import pathlib

import pytest

import source_checks as S

ROOT = pathlib.Path(__file__).resolve().parents[1]


def read(tmp_path, body, **kw):
    (tmp_path / "m.py").write_bytes(body)
    problems, bound = S.check(str(tmp_path), ["m.py"], **kw)
    return problems["m.py"], bound.get("m.py")


@pytest.mark.parametrize("body, needle", [
    (b"x = 1\nexec(x)\n", "line 2 calls exec()"),
    (b"def f(s):\n    return eval(s)\n", "line 2 calls eval()"),
    (b"import pickle\n", "line 1 imports pickle"),
    (b"import numpy, marshal as m\n", "line 1 imports marshal"),
    (b"def f():\n    from pickle import loads\n", "line 2 imports pickle"),
    (b"import numpy as np\nw = np.load('w.npz', allow_pickle=True)\n", "line 2 sets allow_pickle"),
    (b"import ctypes\nlib = ctypes.CDLL('x')\n", "line 2 calls CDLL()"),
    (b"from ctypes import cdll\nlib = cdll.LoadLibrary('x')\n", "line 2 calls LoadLibrary()"),
    (b"# coding: latin-1\nx = 1\n", "declares the source encoding iso-8859-1"),
])
def test_data_turned_into_code_is_refused(tmp_path, body, needle):
    problems, _ = read(tmp_path, body)
    assert len(problems) == 1 and problems[0].startswith(needle), problems


@pytest.mark.parametrize("body", [
    b"import re\nP = re.compile('a')\n",
    b"import numpy as np\nw = np.load('w.npz', allow_pickle=False)\n",
    b"def f(model, df):\n    model.eval()\n    return df.eval('a + b')\n",
    b"import ctypes\np = ctypes.c_double(1.0)\n",
    b"from .pickle import thing\n",
    b"globals()['a'] = 1\n",
    "# coding: utf-8\nx = 'é'\n".encode(),
    b"\xef\xbb\xbfx = 1\n",
    b"",
])
def test_ordinary_code_passes(tmp_path, body):
    assert read(tmp_path, body)[0] == []


def test_a_reason_is_given_once_at_its_first_line(tmp_path):
    assert [p.split(":")[0] for p in read(tmp_path, b"def f():\n    eval('1')\n\n\neval('2')\n")[0]] == ["line 2 calls eval()"]


def test_the_names_a_module_binds(tmp_path):
    body = b"import a.b\nfrom c import d as e, f\nfrom g import *\nh, (i, j) = 1, (2, 3)\ndef k():\n    l = 1\nclass M: pass\n"
    assert read(tmp_path, body)[1] == {"a", "e", "f", "h", "i", "j", "k", "M"}


@pytest.mark.parametrize("body", [
    b"x = " + b"(" * 500_000,
    b"x = " + b"-" * 900_000 + b"1\n",
    b"x = a" + b".b" * 450_000 + b"\n",
    b"x = a" + b"()" * 450_000 + b"\n",
    b"if a: pass\n" + b"elif a: pass\n" * 70_000,
])
def test_deeply_nested_source_gives_a_plain_error(tmp_path, body):
    problems, bound = read(tmp_path, body)
    assert len(problems) == 1 and "nested" in problems[0] and bound is None


def test_a_parser_that_stalls_or_dies_names_the_module(tmp_path, monkeypatch):
    for name in ("a.py", "b.py"):
        (tmp_path / name).write_bytes(b"x = 1\n")
    child = tmp_path / "child.py"
    monkeypatch.setattr(S, "__file__", str(child))
    child.write_text("import os\nprint('[[], [\"x\"]]', flush=True)\nos.abort()\n")
    assert S.check(str(tmp_path), ["a.py", "b.py"]) == (
        {"a.py": [], "b.py": ["could not be read: nested too deeply or too large"]}, {"a.py": {"x"}})
    child.write_text("import time\nprint('[[], [\"x\"]]', flush=True)\ntime.sleep(60)\n")
    problems, _ = S.check(str(tmp_path), ["a.py", "b.py"], timeout=2)
    assert problems == {"a.py": [], "b.py": ["could not be read: parsing took over 2 s"]}


def test_nothing_is_run_or_imported(tmp_path):
    mark = tmp_path / "ran"
    (tmp_path / "helper.py").write_text(f"open({str(mark)!r}, 'w')\n")
    assert read(tmp_path, f"import helper\nopen({str(mark)!r}, 'w')\n".encode())[0] == []
    assert not mark.exists()


def test_the_repositorys_own_decoders_pass():
    for folder in ("baselines", "examples/onnxruntime"):
        names = sorted(p.name for p in (ROOT / folder).glob("*.py"))
        problems, _ = S.check(str(ROOT / folder), names)
        assert problems == {n: [] for n in names}
