"""suite/build.py finds the pinned emlint next to its own Python, without relying on PATH."""

import importlib.util
import pathlib

ROOT = pathlib.Path(__file__).resolve().parent.parent
# Loaded by path: site/build.py is also imported as "build" by the site tests.
_spec = importlib.util.spec_from_file_location("suite_build", ROOT / "suite" / "build.py")
build = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(build)


def test_emlint_next_to_the_interpreter_wins(tmp_path, monkeypatch):
    (tmp_path / "emlint").write_text("#!/bin/sh\n")
    monkeypatch.setattr(build.sys, "executable", str(tmp_path / "python"))
    assert build.emlint_command() == str(tmp_path / "emlint")


def test_without_one_it_falls_back_to_path(tmp_path, monkeypatch):
    monkeypatch.setattr(build.sys, "executable", str(tmp_path / "python"))
    assert build.emlint_command() == "emlint"
