"""suite/bundle.py: the dataset of a suite version holds the pinned models, paired as the evaluator pairs them."""

import hashlib
import io
import json
import pathlib
import sys
import tarfile

import pytest
import stim

ROOT = pathlib.Path(__file__).resolve().parent.parent
for d in ("suite", "evaluator"):
    sys.path.insert(0, str(ROOT / d))
import bundle  # noqa: E402
import held_out  # noqa: E402
import reported  # noqa: E402


@pytest.fixture
def built(tmp_path, monkeypatch):
    """A stand-in for the built files, since CI builds neither the whole pool nor every reported-only task here:
    each file is its own name, and the manifests pin that."""
    tasks = tmp_path / "tasks"
    tasks.mkdir()
    for module, attr in ((None, None), (held_out, "MANIFEST"), (reported, "MANIFEST")):
        path = getattr(module, attr) if module else bundle.TASKS / "MANIFEST.json"
        doc = json.loads(path.read_text())
        for tid, e in doc["tasks"].items():
            for ext, key in ((".stim", "circuit_sha256"), (".dem", "dem_sha256")):
                (tasks / f"{tid}{ext}").write_text(tid + ext)
                e[key] = hashlib.sha256((tid + ext).encode()).hexdigest()
        out = tasks / path.name
        out.write_text(json.dumps(doc))
        if module:
            monkeypatch.setattr(module, attr, out)
    monkeypatch.setattr(bundle, "TASKS", tasks)
    return tasks


def test_the_bundle_holds_every_pinned_model_of_the_version_and_is_reproducible(built, tmp_path, capsys):
    version = json.loads((ROOT / "suite" / "suite.json").read_text())["version"]
    for out in ("one", "two"):
        assert bundle.main(["--out", str(tmp_path / out)]) == 0
    name = f"suite-v{version}-benchmark"
    data = (tmp_path / "one" / f"{name}.tar.gz").read_bytes()
    assert data == (tmp_path / "two" / f"{name}.tar.gz").read_bytes()
    assert (tmp_path / "one" / f"{name}.tar.gz.sha256").read_text().split()[0] == hashlib.sha256(data).hexdigest()
    with tarfile.open(fileobj=io.BytesIO(data)) as tar:
        files = {m.name.removeprefix(f"{name}/"): tar.extractfile(m).read() for m in tar.getmembers()}
    rows = {r["id"]: r for r in json.loads(files["INDEX.json"])["models"]}
    assert {"README.md", "LICENSE", "manifests/MANIFEST.json"} <= set(files)
    assert sum(f.endswith(".dem") for f in files) == len(rows)
    for r in rows.values():
        for kind, ext in (("circuit", ".stim"), ("dem", ".dem")):
            assert hashlib.sha256(files[r[kind]]).hexdigest() == r[f"{kind}_sha256"] and r[kind].endswith(ext)
    ranked, pool = (json.loads((built / f).read_text())["tasks"] for f in ("MANIFEST.json", held_out.MANIFEST.name))
    later = {t["id"] for e in held_out.load()["codes"] if not held_out.started(e, version) for t in held_out.tasks(e)}
    assert set(ranked) | set(pool) - later <= set(rows) and not later & set(rows)
    current = [e for e in reported.load()["tasks"] if reported.tracks_of(e, version)]
    assert {t for t, r in rows.items() if r["group"] == "reported"} == {n["id"] for e in current for n, _ in reported.models(e)}
    # Shots of a mismatched task come from the other circuit, and its model never comes with the decoder's.
    odd = [r for r in rows.values() if r["mismatched"]]
    assert odd and all(".sampled-" in r["circuit"] and ".sampled-" not in r["dem"] for r in odd)
    assert all(pathlib.Path(r["circuit"]).stem == pathlib.Path(r["dem"]).stem for r in rows.values() if not r["mismatched"])


@pytest.mark.parametrize("ext", [".stim", ".dem"])
def test_a_file_that_is_not_the_pinned_one_stops_it(built, tmp_path, ext):
    path = built / f"{held_out.tasks(held_out.load()['codes'][0])[0]['id']}{ext}"
    path.write_text("other")
    with pytest.raises(SystemExit, match="not the pinned bytes"):
        bundle.main(["--out", str(tmp_path / "out")])
    path.unlink()
    with pytest.raises(SystemExit, match="missing or"):
        bundle.main(["--out", str(tmp_path / "out")])
    assert not (tmp_path / "out").exists()


def test_the_readme_example_runs(tmp_path, monkeypatch):
    """The README's code, on a small surface code and with a decoder that always predicts no flip."""
    code = bundle.README.split("```python\n")[1].split("```")[0].replace("{example}", "a")
    circuit = stim.Circuit.generated("surface_code:rotated_memory_x", distance=3, rounds=3,
                                     after_clifford_depolarization=0.01)
    (tmp_path / "a.stim").write_text(str(circuit))
    (tmp_path / "a.dem").write_text(str(circuit.detector_error_model()))
    (tmp_path / "INDEX.json").write_text(json.dumps({"models": [{"id": "a", "circuit": "a.stim", "dem": "a.dem"}]}))
    (tmp_path / "zeros.py").write_text(
        "import numpy as np\nclass D:\n def compile_decoder_for_dem(self, *, dem): return self\n"
        " def decode_shots_bit_packed(self, *, bit_packed_detection_event_data):\n"
        "  return np.zeros((len(bit_packed_detection_event_data), 1), np.uint8)\n")
    monkeypatch.chdir(tmp_path)
    monkeypatch.syspath_prepend(str(tmp_path))
    assert "decoder = ...  # any sinter.Decoder" in code
    exec(code.replace("decoder = ...", "from zeros import D; decoder = D()"), {})
