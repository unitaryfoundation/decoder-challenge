"""freeze/make_baselines.py --relay: a Relay-BP setting that suite.json does not pin, as an entry (issue #241)."""

import ast
import json
import pathlib
import shutil
import subprocess
import sys

import numpy as np
import pytest
import relay_bp
import stim

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "freeze"), str(ROOT / "baselines"), str(ROOT / "verify")]
import baselines  # noqa: E402
import check_submissions_format as F  # noqa: E402
import make_baselines  # noqa: E402
import sweep  # noqa: E402

TASKS = ["qldpc-memory.72-12-6", "qldpc-memory.48-4-7"]
REVISION = "0" * 40
SETTINGS = ["relay_nconv1", "relay_nconv5", "relay_n1_g035_sf", "relay_n1_g010_bb"]


@pytest.fixture
def root(tmp_path, monkeypatch):
    """A copy of what the script reads, so that it writes nothing under the repository's submissions/."""
    for d in ("suite", "baselines"):
        shutil.copytree(ROOT / d, tmp_path / d, ignore=shutil.ignore_patterns("tasks", "__pycache__"))
    monkeypatch.setattr(make_baselines, "ROOT", tmp_path)
    return tmp_path


def write(root, setting, tasks=TASKS):
    make_baselines.main(["--revision", REVISION, "--relay", setting, "--tasks", *tasks])
    return root / "submissions" / f"baseline-{setting.replace('_', '-')}"


@pytest.fixture(scope="module")
def model():
    circuit = stim.Circuit.generated("surface_code:rotated_memory_z", distance=3, rounds=3,
                                     after_clifford_depolarization=0.03, before_measure_flip_probability=0.03)
    return circuit.detector_error_model(), circuit.compile_detector_sampler(seed=1).sample(40, bit_packed=True)


@pytest.mark.parametrize("setting", SETTINGS)
def test_a_written_entry_passes_the_checks_and_decodes_like_baselines_py(root, tmp_path, model, setting):
    d = write(root, setting)
    assert sorted(f.name for f in d.iterdir()) == ["decoder.py", "submission.json"]
    assert F.check_dir(str(d), F.ranked_tasks()) == []
    sub = json.loads((d / "submission.json").read_text())
    assert sub["baseline"] is True and sub["task_ids"] == [f"{t}@0.1.0" for t in TASKS]
    assert f"{setting} = relay(" in sub["description"] and sub["track_id"] == "qldpc-memory"
    dem, dets = model
    dem.to_file(tmp_path / "m.dem")
    np.save(tmp_path / "dets.npy", dets)
    # Self-contained: a process of its own, isolated (-I), that has only the entry's directory on its path.
    code = ("import sys; sys.path.insert(0, sys.argv[1]); import numpy as np, stim, decoder\n"
            "assert 'baselines' not in sys.modules\n"
            "c = decoder.decoder.compile_decoder_for_dem(dem=stim.DetectorErrorModel.from_file(sys.argv[2]))\n"
            "np.save(sys.argv[4], c.decode_shots_bit_packed(bit_packed_detection_event_data=np.load(sys.argv[3])))")
    subprocess.run([sys.executable, "-I", "-c", code, str(d), *(str(tmp_path / f) for f in ("m.dem", "dets.npy", "out.npy"))],
                   check=True, cwd=tmp_path)
    ours = getattr(baselines, setting).compile_decoder_for_dem(dem=dem)
    want = ours.decode_shots_bit_packed(bit_packed_detection_event_data=dets)
    assert want.any() and np.array_equal(np.load(tmp_path / "out.npy"), want)


def test_every_relay_setting_is_written_with_its_own_parameters(model, monkeypatch):
    """Equal predictions on a few shots could hide a wrong setting, so compare what reaches relay-bp."""
    seen = []
    monkeypatch.setattr(relay_bp, "RelayDecoderF64", lambda H, p, **kw: seen.append(kw))

    def settings(decoder):
        decoder.compile_decoder_for_dem(dem=model[0])
        return seen.pop()

    def written(name):
        module = {"__name__": "decoder"}
        exec(make_baselines.decoder_source(name, 30), module)
        return settings(module["decoder"])

    for name in ["relaybp", "relay_nconv1", "relay_nconv5", "relay_surface_nconv1", *baselines.RELAY_GRID]:
        assert written(name) == settings(getattr(baselines, name)), name
    # Settings that only a tuning configuration names, as sweep.tune_name writes them.
    for s in ({"stop_nconv": 30, "gamma0": 0.1, "interval": "sf"},
              {"stop_nconv": 3, "gamma0": 0.35, "interval": "bb", "num_sets": 30, "set_max_iter": 40}):
        kw = {k: v for k, v in s.items() if k != "interval"}
        assert written(sweep.tune_name(s)) == dict(
            baselines.RELAY, **kw, gamma_dist_interval=baselines.RELAY_INTERVALS[s["interval"]])


def test_the_pinned_baselines_get_no_extra_line():
    source = make_baselines.decoder_source("relaybp", 30)
    before = (ROOT / "baselines" / "baselines.py").read_text().split("\n# Variants for the freeze measurements")[0]
    assert source == before.rstrip() + "\n\n# The entry point named in submission.json.\ndecoder = relaybp\n"


def test_the_1x_names_can_be_entered_once_the_suite_ranks_them(root):
    with pytest.raises(SystemExit, match="not ranked in suite 0.1.0"):
        write(root, "relay_nconv5", [TASKS[0] + ".1x"])
    f = root / "suite" / "suite.json"
    f.write_text(json.dumps({**json.loads(f.read_text()), "version": "0.2.0"}))
    sub = json.loads((write(root, "relay_nconv5", [TASKS[0] + ".1x"]) / "submission.json").read_text())
    assert sub["task_ids"] == [TASKS[0] + ".1x@0.2.0"]


@pytest.mark.parametrize("name", ["relay_n1_g35_sf", "relay_n0_g035_sf", "relay_n1_g035_xx", "bplsd_cs7", "nothing"])
def test_a_name_that_is_no_relay_setting_is_refused(root, name):
    with pytest.raises(SystemExit, match="neither a Relay-BP decoder"):
        write(root, name)
    assert not (root / "submissions").exists()


def test_an_existing_entry_is_never_rewritten(root):
    d = write(root, "relay_nconv1")
    before = (d / "submission.json").read_bytes()
    with pytest.raises(SystemExit, match="exists already"):
        write(root, "relay_nconv1", TASKS[:1])
    assert (d / "submission.json").read_bytes() == before


def test_the_script_imports_only_the_standard_library():
    """The official run's prepare job calls decoder_source without the pinned environment."""
    for f in ("freeze/make_baselines.py", "evaluator/categories.py"):
        for node in ast.walk(ast.parse((ROOT / f).read_text())):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else \
                [node.module] if isinstance(node, ast.ImportFrom) else []
            assert set(names) <= set(sys.stdlib_module_names) | {"categories"}, f
