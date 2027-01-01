"""What the pages say about a task whose noise, code form or rate differs from another task's on the same code (#400)."""

import importlib.util
import json
import pathlib
import shutil
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "site"))
import site_data  # noqa: E402


def by_path(name, path):  # site/ and suite/ both have a build.py
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


SUITE = json.loads((ROOT / "suite" / "suite.json").read_text())
NEXT = json.loads((ROOT / "suite" / "next.json").read_text())
REPORTED = {t["name"]: t for t in json.loads((ROOT / "suite" / "reported.json").read_text())["tasks"]}
NOISE = {n: REPORTED[f"{n}.{code}"]["noise"] for n, code in (("si1000", "30-4-6"), ("biased", "48-4-7"), ("erasure", "49-1-7"))}
# name, rate, bases, and what the suite entry adds
TASKS = [("qldpc-memory.30-4-6-si1000", 0.0025, "XZ", {"noise": NOISE["si1000"]}),
         ("qldpc-memory.48-4-7-biased", 0.003, "X", {"noise": NOISE["biased"], "only_basis": True}),
         ("surface-memory.49-1-7-erasure", 0.02, "XZ", {"noise": NOISE["erasure"]}),
         ("surface-memory.49-1-7-xzzx", 0.007, "XZ", {"noise": NOISE["biased"], "source": {"generator": "xzzx:memory_x", "distance": 7, "rounds": 7}}),
         ("qldpc-memory.72-12-6-low-rate", 0.003, "XZ", {})]


@pytest.fixture(scope="module")
def pages(tmp_path_factory):
    """Today's board with the variants ranked beside its own tasks: a function that reads one of its pages."""
    tmp = tmp_path_factory.mktemp("variants")
    root, s = tmp / "root", json.loads(json.dumps(SUITE))
    for d in ("board", "submissions", "freeze", "notes", "fieldnotes", "suite"):
        if (ROOT / d).is_dir():
            shutil.copytree(ROOT / d, root / d, ignore=shutil.ignore_patterns("*.stim", "*.dem", "*.npz", "__pycache__"))
    for name, p, bases, more in TASKS:
        track, code = name.split(".")[0], "-".join(name.split(".")[1].split("-")[:3])
        s["tasks"] += [{"id": f"{name}-{b.lower()}-p{p}", "track": track, "code": code, "basis": b, "p": p, "role": "scored", **more}
                       for b in bases if f"{name}-{b.lower()}-p{p}" not in {t["id"] for t in SUITE["tasks"]}]
        for budgets in (s, s["time_categories"]["1x"]):
            budgets["shots_per_basis"][name], budgets["cap_seconds"][name] = 1000, 9000
    (root / "suite" / "suite.json").write_text(json.dumps(s))
    by_path("site_build", "site/build.py").build(tmp / "out", root=root)
    return lambda f: (tmp / "out" / f).read_text()


@pytest.mark.parametrize("name, title, says", [
    ("qldpc-memory.30-4-6-si1000", "[[30,4,6]] with SI1000 noise at p = 0.0025",
     "with p = 0.0025: two-qubit gates p, one-qubit gates 0.1p, resets 2p, measurements 5p, idle qubits 0.1p, "
     "qubits that wait while others are measured or reset 2p more."),
    ("qldpc-memory.48-4-7-biased", "[[48,4,7]] with biased noise at p = 0.003", "Z errors are together 10 times as likely"),
    ("surface-memory.49-1-7-erasure", "[[49,1,7]] with erasure noise at p = 0.02",
     "two-qubit gates p, resets p, measurements p. None on one-qubit gates or idle qubits."),
    ("surface-memory.49-1-7-xzzx", "XZZX [[49,1,7]] with biased noise at p = 0.007", "In its XZZX form"),
])
def test_a_variants_card_and_page_say_what_it_is(pages, name, title, says):
    home = pages("index.html")
    for ranked, category in ((name, "10x"), (f"{name}.1x", "1x")):
        page = pages(f"tasks/{ranked}.html")
        assert f"{title}, within {category} time" in page and says in page
        assert "uniform circuit-level noise" not in page
        assert f"<h3><a href='tasks/{ranked}.html'>{title}, within {category} time</a></h3>" in home


def test_a_task_with_the_ranked_noise_still_says_so(pages):
    for name, p in (("qldpc-memory.72-12-6", 0.004), ("qldpc-memory.72-12-6-low-rate", 0.003)):
        assert f"<dt>Noise</dt><dd>uniform circuit-level noise: depolarizing errors and bit, phase and measurement flips, all at p = {p}</dd>" \
            in pages(f"tasks/{name}.html")


def test_tasks_on_one_code_link_to_each_other_within_a_time_category(pages):
    row = "<dt>Same code</dt><dd><a href='qldpc-memory.72-12-6{}.html'>[[72,12,6]] at p = {}</a>, with its own record</dd>"
    assert row.format("-low-rate", 0.003) in pages("tasks/qldpc-memory.72-12-6.html")
    assert row.format(".1x", 0.004) in pages("tasks/qldpc-memory.72-12-6-low-rate.1x.html")
    surface = pages("tasks/surface-memory.49-1-7.html")
    assert "surface-memory.49-1-7-erasure.html'" in surface and "surface-memory.49-1-7-xzzx.html'" in surface
    assert "Same code" not in pages("tasks/qldpc-memory.102-8-6.html")


def test_every_noise_recipe_of_the_suite_has_a_name_and_a_description():
    recipes = set(by_path("suite_build", "suite/build.py").RECIPES)
    assert set(site_data.NOISE_NAMES) == set(site_data.NOISE_TEXT) == recipes
    with pytest.raises(KeyError):  # better no page than one that calls unknown noise uniform
        site_data.noise_text({"code": "30-4-6", "p": 0.01, "noise": {"model": "new", "rates": {}}})


def test_the_next_versions_tasks_have_titles_of_their_own_and_a_described_code():
    scored = [t for t in SUITE["tasks"] + NEXT["tasks"] if t["role"] in ("scored", "reference")]
    titles = {t["id"].rsplit("-", 2)[0]: site_data.task_title(t) for t in scored}
    assert len(set(titles.values())) == len(titles)
    assert all(t["code"] in site_data.CODE_TEXT and site_data.noise_text(t) for t in scored)
