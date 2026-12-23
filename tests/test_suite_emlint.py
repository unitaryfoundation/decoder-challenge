"""suite/build.py's use of emlint: it finds the pinned one next to its own Python, without relying on
PATH, runs each track under its own settings, refuses a file with a finding, and records the outcomes.
The lint tests run the installed emlint on a small stim-generated surface code."""

import copy
import importlib.util
import json
import pathlib
import subprocess

import pytest
import stim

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


SURFACE = {"track": "surface-memory", "code": "9-1-3"}


@pytest.fixture(scope="module")
def circuit():
    return stim.Circuit.generated("surface_code:rotated_memory_x", distance=3, rounds=3,
                                  after_clifford_depolarization=0.001, before_measure_flip_probability=0.001,
                                  after_reset_flip_probability=0.001, before_round_data_depolarization=0.001)


def _lint(tmp_path, text, layer="dem", task=SURFACE):
    path = tmp_path / ("t-p0.001.stim" if layer == "circuit" else "t-p0.001.dem")
    path.write_text(str(text))
    return build.lint(path, layer, build.lint_settings(task))


def test_a_clean_model_passes_and_its_reports_are_written(tmp_path, circuit):
    got = _lint(tmp_path, circuit.detector_error_model(decompose_errors=True))
    checks = got["checks"]
    assert got["provisional"] == {}
    assert checks["DEM003"] == checks["DEM007"] == checks["DEM009"] == checks["DEM011"] == "pass"
    assert checks["DEM015"] == "skipped"  # boundary_symmetry needs two observables
    reports = {p.name: json.loads(p.read_text()) for p in tmp_path.glob("*.json")}
    assert set(reports) == {"t-p0.001.dem.emlint.json", "t-p0.001.dem-extra.emlint.json"}
    main, extra = reports["t-p0.001.dem.emlint.json"], reports["t-p0.001.dem-extra.emlint.json"]
    assert main["profile"] == "graphlike"
    assert [x["name"] for x in extra["results"]] == ["null_mechanism"]
    assert {x["rule_id"]: build._outcome(x) for x in main["results"] + extra["results"]} == checks


def test_a_circuit_is_linted_through_the_model_that_ships(tmp_path, circuit):
    got = _lint(tmp_path, circuit, "circuit")
    assert got["checks"] == _lint(tmp_path, circuit.detector_error_model(decompose_errors=True))["checks"]
    assert set(got["provisional"].values()) == {"pass"}
    assert all(rule.startswith("CIRC") for rule in got["provisional"])
    # Without the option emlint derives undecomposed errors, which mechanism_arity refuses.
    settings = build.lint_settings(SURFACE)
    settings["dem_options"] = {"decompose_errors": False}
    with pytest.raises(SystemExit, match="mechanism_arity"):
        build.lint(tmp_path / "t-p0.001.stim", "circuit", settings)


@pytest.mark.parametrize("bad, code, says", [
    ("error(0.1) L0\n", 1, "detectability"),                  # an undetectable logical error
    ("logical_observable L1\n", 1, "observable_coverage"),    # an observable nothing flips
    ("error(0.1) D0 D1 D2\n", 2, "mechanism_arity"),          # not an edge
    ("error(0.1)\n", 2, "null_mechanism"),                    # an extra check: graphlike leaves it out
    ("this is not a model\n", 3, ""),
])
def test_a_model_with_a_finding_is_refused(tmp_path, circuit, bad, code, says):
    text = f"{circuit.detector_error_model(decompose_errors=True)}\n{bad}"
    with pytest.raises(SystemExit) as e:
        _lint(tmp_path, text)
    assert f"emlint refused t-p0.001.dem (exit {code})" in str(e.value) and says in str(e.value)


def test_counts_that_do_not_match_the_code_are_refused(tmp_path, circuit):
    model = circuit.detector_error_model(decompose_errors=True)
    with pytest.raises(SystemExit, match=r"exit 1(.|\n)*observable_coverage"):
        _lint(tmp_path, model, task={"track": "surface-memory", "code": "9-2-3"})
    last = str(circuit).rstrip().splitlines()
    copied = next(line for line in reversed(last) if line.startswith("DETECTOR"))
    repeated = stim.Circuit("\n".join([*last, copied]))  # the last detector twice
    with pytest.raises(SystemExit, match=r"exit 2(.|\n)*detector_redundancy"):
        _lint(tmp_path, repeated.detector_error_model(decompose_errors=True))


def test_the_settings_of_each_track():
    q = build.lint_settings({"track": "qldpc-memory", "code": "72-12-6"})
    assert q["profile"] == "strict-dem" and q["dem_options"] == {"decompose_errors": False}
    assert q["context"]["expected_observables"] == 12 and q["context"]["expected_redundancy"] == 6
    s = build.lint_settings(SURFACE)
    assert s["profile"] == "graphlike" and s["dem_options"] == {"decompose_errors": True}
    assert s["context"]["expected_observables"] == 1 and s["context"]["expected_redundancy"] == 0


def test_an_odd_k_needs_its_own_redundancy():
    with pytest.raises(SystemExit, match="73-5-6"):
        build.lint_settings({"track": "qldpc-memory", "code": "73-5-6"})


@pytest.mark.parametrize("result, outcome", [
    ({"status": "verdict", "passed": True, "severity": "error"}, "pass"),
    ({"status": "verdict", "passed": False, "severity": "info"}, "fail (info)"),
    ({"status": "verdict", "passed": False, "severity": "warning"}, "fail (warning)"),
    ({"status": "skipped", "passed": False, "severity": "warning"}, "skipped"),
    ({"status": "inconclusive", "passed": False, "severity": "warning"}, "inconclusive"),
])
def test_outcome(result, outcome):
    assert build._outcome(result) == outcome


@pytest.mark.parametrize("returncode, stdout", [(1, ""), (1, "emlint 0.2.8\n"), (0, "\n")])
def test_a_broken_emlint_version_stops_the_build(monkeypatch, returncode, stdout):
    monkeypatch.setattr(build.subprocess, "run",
                        lambda cmd, **kw: subprocess.CompletedProcess(cmd, returncode, stdout, "broken"))
    with pytest.raises(SystemExit, match="emlint --version failed"):
        build.emlint_version()


def test_the_pinned_manifest_records_the_settings_and_keeps_circuit_checks_apart():
    manifest = json.loads((ROOT / "suite" / "tasks" / "MANIFEST.json").read_text())
    for task in json.loads((ROOT / "suite" / "suite.json").read_text())["tasks"]:
        entry = manifest["tasks"][task["id"]]
        lint = dict(entry["emlint"])
        model, circuit = lint.pop("dem"), lint.pop("circuit")
        assert lint == build.lint_settings(task), task["id"]
        assert circuit == model, task["id"]
        assert all(rule.startswith("DEM") for rule in model)
        assert entry["emlint_provisional"] and not any(r.startswith("DEM") for r in entry["emlint_provisional"])


def test_a_renamed_circuit_check_is_drift_only_under_the_pinned_emlint():
    pinned = json.loads((ROOT / "suite" / "tasks" / "MANIFEST.json").read_text())
    built = copy.deepcopy(pinned)
    tid = sorted(built["tasks"])[0]
    built["tasks"][tid]["emlint_provisional"] = {"CIRC999": "pass"}
    assert [line.split(":")[1] for line in build.drift(built, pinned)] == [f" {tid} emlint_provisional"]
    built["emlint"] = "emlint 9.9.9"
    assert [line.split(":")[1] for line in build.drift(built, pinned)] == [" emlint"]
    built["tasks"][tid]["emlint"]["dem"]["DEM001"] = "skipped"  # a model check still counts
    assert len(build.drift(built, pinned)) == 2


def test_a_top_level_field_only_one_manifest_has_is_drift():
    pinned = {"source": {}, "stim_version": "1", "emlint": "emlint 1", "tasks": {}}
    assert build.drift(pinned, pinned) == []
    assert build.drift({**pinned, "extra": 1}, pinned) == ["drift: extra: built 1, pinned None"]
    assert build.drift({k: v for k, v in pinned.items() if k != "source"}, pinned) == ["drift: source: built None, pinned {}"]


def test_no_lint_takes_the_whole_pinned_lint_record(monkeypatch, capsys):
    built = json.loads((ROOT / "suite" / "tasks" / "MANIFEST.json").read_text())
    built["emlint"] = None  # as build() leaves it without linting
    for entry in built["tasks"].values():
        del entry["emlint"], entry["emlint_provisional"]
    monkeypatch.setattr(build, "build", lambda board, check_lint, tasks=None: built)
    assert build.main(["--board", "unused", "--no-lint"]) == 0, capsys.readouterr().err
