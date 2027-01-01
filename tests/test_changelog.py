"""The suite version is the same in suite.json, the changelog, the citation and the board's footer."""

import json
import pathlib
import re
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
for d in ("site", "evaluator", "runner"):
    sys.path.insert(0, str(ROOT / d))
import categories  # noqa: E402
import evaluate  # noqa: E402
import official  # noqa: E402
import site_render  # noqa: E402

SUITE = json.loads((ROOT / "suite" / "suite.json").read_text())
CHANGELOG = (ROOT / "CHANGELOG.md").read_text()
SECTIONS = {s.splitlines()[0]: s for s in re.split(r"^## ", CHANGELOG, flags=re.M)[1:]}
CURRENT = SECTIONS.get(SUITE["version"], "")
FIRST = SECTIONS["0.1.0"]  # it has every figure; a later section lists only what changed


def test_the_changelog_and_the_citation_name_the_suite_version():
    assert CURRENT, f"CHANGELOG.md has no section for {SUITE['version']}"
    assert f'\nversion: "{SUITE["version"]}"\n' in (ROOT / "CITATION.cff").read_text()


def test_the_task_table_matches_the_suite():
    found = re.findall(r"^\| `([\w.-]+)` \| ([\d.]+) \| ([\d,]+) \| ([\d,]+) s \|$", CURRENT, re.M)
    rows = {m[0]: m[1:] for m in found}
    assert len(found) == len(rows) == CURRENT.count("\n| `")  # no task twice, and no row the pattern misses
    rates = {f"{t['track']}.{t['code']}": t["p"] for t in SUITE["tasks"] if t["role"] not in ("known_answer", "out_of_suite")}
    assert list(rows) == categories.ranked(SUITE)
    for name, (p, shots, cap) in rows.items():
        assert float(p) == rates[categories.task_of(name)]
        assert tuple(int(n.replace(",", "")) for n in (shots, cap)) == categories.budget(SUITE, name)


def test_the_figures_match_the_evaluator():
    words = {3: "three", 10: "ten"}
    bar = evaluate.record_rule.of("0.1.0").bar
    assert f"at least {bar:.0%}" in FIRST and f"The {bar:.0%} bar" in FIRST
    assert f"{words[official.MAX_ATTEMPTS]} attempts per task and task version" in FIRST
    assert f"{words[evaluate.CAP_MULTIPLIER]} times serial BP+LSD-0" in FIRST
    assert f"at least {evaluate.CALIBRATION_MIN_SHOTS} shots per basis" in FIRST
    assert f"BP+LSD-0 and BP+OSD-0 run {SUITE['max_iter']} iterations" in FIRST
    matching = re.search(r"(\d+) BP iterations", SUITE["baselines"]["beliefmatching"]["settings"])[1]
    assert f"BeliefMatching's BP runs {matching}." in FIRST


def test_the_footer_names_the_version_and_links_the_changelog():
    assert site_render.suite_line(SUITE["version"]) in site_render.page_footer()
    changelog = f'<a href="{site_render.REPO}/CHANGELOG.md">changelog</a>'
    assert site_render.suite_line("0.2.0") == f"Suite 0.2.0 ({changelog})"
    assert "releases/tag" not in site_render.page_footer()  # versions are not tagged
    assert site_render.REPO == site_render.REPO_ROOT + "/blob/main"


def test_a_pinned_worker_image_is_named_in_full():
    pin = SUITE.get("worker_image")
    if pin is None:
        pytest.skip("no worker image is pinned")
    assert f"`{pin['reference']}`" in CURRENT
