"""The suite version is the same in suite.json, the changelog, the citation and the board's footer."""

import json
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "site"))
import site_render  # noqa: E402

SUITE = json.loads((ROOT / "suite" / "suite.json").read_text())
CHANGELOG = (ROOT / "CHANGELOG.md").read_text()
CURRENT = re.split(r"^## ", CHANGELOG, flags=re.M)[1]


def test_the_newest_section_and_the_citation_name_the_suite_version():
    assert CURRENT.splitlines()[0] == SUITE["version"]
    assert f'\nversion: "{SUITE["version"]}"\n' in (ROOT / "CITATION.cff").read_text()


def test_the_task_table_matches_the_suite():
    rows = {m[0]: m[1:] for m in re.findall(r"^\| `([\w.-]+)` \| ([\d.]+) \| ([\d,]+) \| ([\d,]+) s \|$", CURRENT, re.M)}
    rates = {f"{t['track']}.{t['code']}": t["p"] for t in SUITE["tasks"] if t["role"] != "known_answer"}
    assert set(rows) == set(rates) == set(SUITE["shots_per_basis"])
    for name, (p, shots, cap) in rows.items():
        assert float(p) == rates[name]
        assert int(shots.replace(",", "")) == SUITE["shots_per_basis"][name]
        assert int(cap.replace(",", "")) == SUITE["cap_seconds"][name]
    assert f"run {SUITE['max_iter']} iterations" in CURRENT


def test_the_footer_names_the_version_and_links_its_release_only_once_frozen():
    assert f"Suite {SUITE['version']}" in site_render.page_footer()
    assert "/releases/tag/" not in site_render.suite_line("0.1.0-draft")
    assert "/releases/tag/v0.1.0\"" in site_render.suite_line("0.1.0")
    assert "CHANGELOG.md" in site_render.suite_line("0.1.0")
