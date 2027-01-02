"""The board: pages and exports build from empty and populated boards, escape submitted strings, and follow RULES.md."""

import csv
import html
import http.client
import io
import json
import math
import os
import pathlib
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "site"))
import build  # noqa: E402
import initial_leaders  # noqa: E402
import site_assets  # noqa: E402
import site_data  # noqa: E402
import site_explain  # noqa: E402
import site_exports  # noqa: E402
import site_limits  # noqa: E402
import site_pages  # noqa: E402
import site_refs  # noqa: E402
import stats  # noqa: E402  (evaluator/, which site_data puts on the path)


def tree(tmp, frozen=False):
    """A small repository around the live suite and leaders, draft unless `frozen`: a new suite version
    starts as a draft again, so the draft pages stay tested after a freeze."""
    (tmp / "suite").mkdir()
    suite = json.loads((ROOT / "suite" / "suite.json").read_text())
    (tmp / "suite" / "suite.json").write_text(json.dumps(dict(suite, frozen=frozen)))
    (tmp / "board" / "results").mkdir(parents=True)
    (tmp / "board" / "leaders.json").write_text(initial_leaders.text())
    return tmp


def test_empty_board(tmp_path):
    root = tree(tmp_path)
    build.build(tmp_path / "out", root=root)
    index = (tmp_path / "out" / "index.html").read_text()
    assert "Draft." in index and "taskcard" in index and "Unitary Foundation" in index
    task = (tmp_path / "out" / "tasks" / "qldpc-memory.72-12-6.html").read_text()
    assert "No valid entries yet." in task and "best pinned baseline" in task
    for page in ("rules.html", "references.html", "attempts.html", "significant-records.html", "leaderboard.json"):
        assert (tmp_path / "out" / page).exists()


def test_one_valid_entry(tmp_path):
    root = tree(tmp_path)
    task = "surface-memory.49-1-7"
    pooled = {"failures": 12, "shots": 2000, "lfr": 0.006, "wilson95": [0.003, 0.01], "cp_upper95": None}
    env = {"valid_tasks": {task: True}, "verdicts": {task: {"significant_record": True, "reduction_pooled": 0.08}},
           "tasks": {task: {"claimant": {"pooled": pooled, "wall_seconds": 30.0, "peak_memory_bytes": 2**27,
                                         "bases": {f"{task}-x-p0.002": {"failures": 5, "shots": 1000},
                                                   f"{task}-z-p0.002": {"failures": 7, "shots": 1000}}},
                            "derived": {"per_round_failure_rate": 8.6e-4, "memory_quop_proxy": 1163.0}}}}
    (root / "board" / "results" / "e1.json").write_text(json.dumps({
        "submission_id": "e1", "decoder": "m:d", "training_regime": "general", "authors": ["@a"],
        "baseline": False, "run_url": "https://example.org/r", "envelope": env}))
    (root / "board" / "attempts.json").write_text(json.dumps({"attempts": [
        {"submission_id": "e1", "authors": ["@a"], "claims": [task], "training_regime": "general",
         "significant_records": [task], "run_url": "https://example.org/r"}]}))
    build.build(tmp_path / "out", root=root)
    task = (tmp_path / "out" / "tasks" / f"{task}.html").read_text()
    assert "0.600%" in task and "X 0.500%" in task and "1 attempt<" in task
    assert (tmp_path / "out" / "entries" / "e1.html").exists()
    assert "e1" in (tmp_path / "out" / "significant-records.html").read_text()


QL = "qldpc-memory.72-12-6"
SURF = "surface-memory.49-1-7"


def pooled(failures, shots=2000, cp=None):
    lfr = failures / shots
    return {"failures": failures, "shots": shots, "lfr": lfr,
            "wilson95": [max(lfr - 0.002, 0.0), lfr + 0.002], "cp_upper95": cp}


def task_result(task, po, **claimant):
    half = po["shots"] // 2
    fx = po["failures"] // 2
    cl = {"pooled": po, "dnf": False, "error": None, "wall_seconds": 30.0, "peak_memory_bytes": 2**27,
          "self_reported": None,
          "bases": {f"{task}-x-p0.002": {"failures": fx, "shots": half},
                    f"{task}-z-p0.002": {"failures": po["failures"] - fx, "shots": po["shots"] - half}}}
    cl.update(claimant)
    return {"claimant": cl, "leader": {"pooled": pooled(40)},
            "derived": {"per_round_failure_rate": 8.6e-4, "per_round_failure_rate_ci95": [5e-4, 1.2e-3],
                        "memory_quop_proxy": 1163.0}}


def add_entry(root, sid, tasks, regime="general", authors=("@a",), record=(), run_url="https://example.org/r",
              declared=None, extra_env=None):
    env = {"valid_tasks": {t: not r["claimant"].get("dnf") for t, r in tasks.items()},
           "verdicts": {t: {"significant_record": t in record, "reduction_pooled": 0.08 if t in record else None}
                        for t in tasks},
           "tasks": tasks}
    env.update(extra_env or {})
    (root / "board" / "results" / f"{sid}.json").write_text(json.dumps({
        "submission_id": sid, "decoder": "m:d", "training_regime": regime, "authors": list(authors),
        "baseline": False, "run_url": run_url, "envelope": env}))
    if declared is not None:
        (root / "submissions" / sid).mkdir(parents=True, exist_ok=True)
        (root / "submissions" / sid / "submission.json").write_text(
            declared if isinstance(declared, str) else json.dumps(declared))


def write_ledger(root, rows):
    (root / "board" / "attempts.json").write_text(json.dumps({"attempts": [
        {"submission_id": sid, "authors": list(authors), "claims": list(claims), "training_regime": "general",
         "significant_records": list(won), "run_url": "https://example.org/r"}
        for sid, authors, claims, won in rows]}))


def read(tmp_path, rel):
    return (tmp_path / "out" / rel).read_text()


EXPORTS = ("index.html", "rules.html", "faq.html", "glossary.html", "references.html", "attempts.html", "significant-records.html",
           "compare.html", "404.html",
           "style.css", "favicon.svg", "leaderboard.json", "leaderboard.csv", "stats.json", "feed.xml",
           "sitemap.xml", "robots.txt", "llms.txt", ".nojekyll")


def check_exports(out):
    for name in EXPORTS:
        assert (out / name).exists(), name
    json.loads((out / "leaderboard.json").read_text())
    json.loads((out / "stats.json").read_text())
    ET.fromstring((out / "feed.xml").read_text())
    locs = [u.text for u in ET.fromstring((out / "sitemap.xml").read_text()).iter(
        "{http://www.sitemaps.org/schemas/sitemap/0.9}loc")]
    assert any(loc.endswith("/index.html") for loc in locs) and not any("404" in loc for loc in locs)
    rows = list(csv.reader(io.StringIO((out / "leaderboard.csv").read_text())))
    assert rows[0] == site_exports.COLUMNS and all(len(r) == len(rows[0]) for r in rows)
    assert "Sitemap:" in (out / "robots.txt").read_text()
    assert (out / "llms.txt").read_text().startswith("# Decoder Challenge")
    assert "Not found" in (out / "404.html").read_text()
    return rows


def test_every_export_is_written_and_parses_on_an_empty_board(tmp_path):
    build.build(tmp_path / "out", root=tree(tmp_path))
    rows = check_exports(tmp_path / "out")
    assert rows == [site_exports.COLUMNS]
    assert json.loads(read(tmp_path, "leaderboard.json"))["entries"] == []


def test_csv_header_is_the_same_on_an_empty_and_a_populated_board(tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()
    build.build(empty / "out", root=tree(empty))
    full = tmp_path / "full"
    full.mkdir()
    root = tree(full)
    add_entry(root, "e1", {SURF: task_result(SURF, pooled(12))})
    build.build(full / "out", root=root)
    head_empty = (empty / "out" / "leaderboard.csv").read_text().splitlines()[0]
    lines = (full / "out" / "leaderboard.csv").read_text().splitlines()
    assert head_empty == lines[0] and len(lines) == 2
    rows = check_exports(full / "out")
    row = dict(zip(rows[0], rows[1]))
    assert row["x_failures"] == "6" and row["z_shots"] == "1000" and row["attempts"] == "0"


def test_submitted_strings_are_escaped_and_hostile_urls_dropped(tmp_path):
    root = tree(tmp_path)
    add_entry(root, "evil", {SURF: task_result(SURF, pooled(12))}, authors=["<script>alert(1)</script>", "@ok"],
              run_url="javascript:alert(1)",
              declared={"description": "<img src=x onerror=alert(2)>",
                        "provenance": {"source_repository": "javascript:alert(3)"}})
    write_ledger(root, [("evil", ["<script>alert(1)</script>"], [SURF], [])])
    (root / "board" / "attempts.json").write_text(
        (root / "board" / "attempts.json").read_text().replace("https://example.org/r", "javascript:alert(4)"))
    build.build(tmp_path / "out", root=root)
    for page in ("index.html", f"tasks/{SURF}.html", "entries/evil.html", "attempts.html"):
        text = read(tmp_path, page)
        assert "<script>alert" not in text and "<img src=x" not in text, page
        assert "javascript:" not in text.replace("javascript:alert(3) (not a web link)", ""), page
        assert "href='javascript:" not in text and 'href="javascript:' not in text, page
    entry = read(tmp_path, "entries/evil.html")
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in entry and "&lt;img src=x onerror=alert(2)&gt;" in entry
    assert "javascript:alert(3) (not a web link)" in entry and "an official run" in entry
    assert "<td data-label='Run'>-</td>" in read(tmp_path, "attempts.html")


def declared_facts(tmp_path, provenance):
    """The entry page's part that the submitter declared, for an entry with this provenance."""
    root = tree(tmp_path)
    add_entry(root, "e1", {SURF: task_result(SURF, pooled(12))}, declared={"provenance": provenance})
    build.build(tmp_path / "out", root=root)
    page = read(tmp_path, "entries/e1.html")
    return page[page.index("Declared by the submitter"):page.index("Cite this entry")]


def test_an_entry_page_shows_the_declared_paper_and_kind(tmp_path):
    url = "https://example.org/p?a=1&b=2"
    facts = declared_facts(tmp_path, {"paper": url, "kind": "reimplementation"})
    assert "<dt>Paper</dt><dd><a href='https://example.org/p?a=1&amp;b=2' rel=nofollow>" in facts
    assert "implements a published method" in facts and "Not checked by the evaluator." in facts


@pytest.mark.parametrize("paper", ["javascript:alert(1)", "http://example.org/p", "//example.org/p", "https:example.org",
                                   "https://x.org/\n", "x' onclick='y"])
def test_a_paper_that_is_no_https_link_is_shown_as_text(tmp_path, paper):
    facts = declared_facts(tmp_path, {"paper": paper, "kind": "<b>"})
    assert "(not a web link)" in facts and "href" not in facts.split("<dt>Paper</dt>")[1]
    assert "Kind of entry" not in facts and "<b>" not in facts and "onclick='" not in facts


def test_an_entry_without_a_paper_or_with_one_of_another_type_shows_none(tmp_path):
    facts = declared_facts(tmp_path, {"paper": ["https://x.org/a"], "kind": ["original"]})
    assert "<dt>Paper" not in facts and "Kind of entry" not in facts


def test_every_paper_the_baselines_and_tasks_cite_is_on_the_references_page():
    root = pathlib.Path(__file__).resolve().parent.parent
    cited = {i for d in ("baselines", "suite") for f in (root / d).glob("*.py")
             for i in re.findall(r"arXiv:(\d{4}\.\d{4,5})", f.read_text())}
    assert cited and cited <= {e.get("eprint") for e in site_refs.load_refs(root)}


def test_run_url_ampersands_are_escaped_once(tmp_path):
    root = tree(tmp_path)
    add_entry(root, "e1", {SURF: task_result(SURF, pooled(12))}, run_url="https://example.org/r?a=1&b=2")
    write_ledger(root, [("e1", ["@a"], [SURF], [])])
    (root / "board" / "attempts.json").write_text(
        (root / "board" / "attempts.json").read_text().replace("https://example.org/r", "https://example.org/r?a=1&b=2"))
    build.build(tmp_path / "out", root=root)
    for page in ("entries/e1.html", "attempts.html"):
        text = read(tmp_path, page)
        assert "href='https://example.org/r?a=1&amp;b=2'" in text and "&amp;amp;" not in text, page


def test_csv_neutralizes_formulas(tmp_path):
    root = tree(tmp_path)
    add_entry(root, "e1", {SURF: task_result(SURF, pooled(12))}, authors=["=HYPERLINK(\"x\")", "@b"],
              run_url="+cmd")
    build.build(tmp_path / "out", root=root)
    rows = list(csv.DictReader(io.StringIO(read(tmp_path, "leaderboard.csv"))))
    assert rows[0]["authors"].startswith("'=HYPERLINK") and rows[0]["run_url"] == "'+cmd"
    for bad in ("-1+1", "@SUM(A1)"):
        add_entry(root, "e1", {SURF: task_result(SURF, pooled(12))}, authors=[bad])
        build.build(tmp_path / "out", root=root)
        assert list(csv.DictReader(io.StringIO(read(tmp_path, "leaderboard.csv"))))[0]["authors"] == "'" + bad


def test_csv_keeps_well_formed_author_handles_unquoted(tmp_path):
    root = tree(tmp_path)
    add_entry(root, "e1", {SURF: task_result(SURF, pooled(12))}, authors=["@alice", "@bob-2"], run_url="@x")
    build.build(tmp_path / "out", root=root)
    row = list(csv.DictReader(io.StringIO(read(tmp_path, "leaderboard.csv"))))[0]
    # The handles read as written; the same leading @ in another column is still guarded.
    assert row["authors"] == "@alice @bob-2" and row["run_url"] == "'@x"
    # One token that is not a well-formed handle brings the guard back for the whole cell.
    for bad in ("@a @SUM(A1)", "@a-", "@a\t"):
        add_entry(root, "e1", {SURF: task_result(SURF, pooled(12))}, authors=bad.split(" "))
        build.build(tmp_path / "out", root=root)
        assert list(csv.DictReader(io.StringIO(read(tmp_path, "leaderboard.csv"))))[0]["authors"] == "'" + bad


def test_a_bib_url_with_an_active_scheme_never_becomes_a_link(tmp_path):
    root = tree(tmp_path)
    (root / "refs.bib").write_text("@misc{evil,\n  title = {Evil},\n  url = {javascript:alert(1)},\n  year = {2026}\n}\n"
                                   "@misc{ok,\n  title = {Fine},\n  url = {https://example.org/a?b=1&c=2},\n"
                                   "  year = {2026}\n}\n")
    build.build(tmp_path / "out", root=root)
    refs = read(tmp_path, "references.html")
    assert "Evil" in refs and "javascript:" not in refs
    assert '<span class=refkey>evil</span>' in refs
    assert 'href="https://example.org/a?b=1&amp;c=2"' in refs and "&amp;amp;" not in refs
    for e in site_refs.load_refs(root):
        assert site_refs.ref_target(e) == (None if e["key"] == "evil" else "https://example.org/a?b=1&c=2")


def test_instance_specific_cards_and_tables(tmp_path):
    root = tree(tmp_path)
    add_entry(root, "inst1", {QL: task_result(QL, pooled(10))}, regime="instance_specific", record=[QL])
    write_ledger(root, [("inst1", ["@a"], [QL], [QL])])
    leaders = json.loads((root / "board" / "leaders.json").read_text())
    leaders["leaders"][f"{QL}|instance_specific"] = {"id": "inst1", "submission": "submissions/inst1", "decoder": "m:d"}
    (root / "board" / "leaders.json").write_text(json.dumps(leaders))
    build.build(tmp_path / "out", root=root)
    index = read(tmp_path, "index.html")
    card = index[index.index(f"tasks/{QL}.html"):].split("</dl>")[0]
    assert "<dt>Leader, instance-specific</dt><dd>inst1</dd>" in card
    assert "<dt>Best LFR, instance-specific</dt><dd>0.500%</dd>" in card
    assert "<dt>Leader, general</dt><dd>Relay-BP (baseline)</dd>" in card
    assert "<dt>Best LFR, general</dt><dd>-</dd>" in card
    assert "<dd>1 (0 general, 1 instance-specific)</dd>" in card
    task = read(tmp_path, f"tasks/{QL}.html")
    general, inst = task.split("<div class=regime>instance-specific</div>")
    assert "No valid entries yet." in general and "inst1" in inst
    assert "Reigning record: <b><a href='../entries/inst1.html'>inst1</a></b>" in inst
    assert "data-label='Block LFR, 95% interval'" in inst and "<div class=boardwrap tabindex=0" in inst


def test_zero_failures_show_the_clopper_pearson_bound(tmp_path):
    root = tree(tmp_path)
    add_entry(root, "zero", {SURF: task_result(SURF, pooled(0, cp=1.5e-3))})
    build.build(tmp_path / "out", root=root)
    assert "&le; 0.150%" in read(tmp_path, f"tasks/{SURF}.html")
    assert "&le; 0.150%" in read(tmp_path, "entries/zero.html")
    assert json.loads(read(tmp_path, "leaderboard.json"))["entries"][0]["cp_upper95"] == 1.5e-3


def test_a_dnf_entry_renders(tmp_path):
    root = tree(tmp_path)
    dnf = {"claimant": {"dnf": True, "error": "no result within the 10 s cap", "pooled": None, "bases": {},
                        "wall_seconds": None, "peak_memory_bytes": None}, "leader": {"pooled": pooled(40)}}
    add_entry(root, "slow", {SURF: dnf})
    build.build(tmp_path / "out", root=root)
    entry = read(tmp_path, "entries/slow.html")
    assert "DNF: no result within the 10 s cap" in entry and "lvl invalid" in entry
    assert "No valid entries yet." in read(tmp_path, f"tasks/{SURF}.html")
    row = json.loads(read(tmp_path, "leaderboard.json"))["entries"][0]
    assert row["dnf"] is True and row["lfr"] is None and row["valid"] is False
    assert ".lvl.invalid" in read(tmp_path, "style.css")


def test_entry_page_shows_measured_derived_and_both_seeds(tmp_path):
    root = tree(tmp_path)
    r = task_result(SURF, pooled(12), wall_seconds=None, self_reported={"decode_seconds": 2.5, "compile_seconds": 1})
    r["stage_b"] = {"claimant": {"pooled": pooled(14)}, "leader": {"pooled": pooled(30)}}
    stage_a = {SURF: {"claimed": True, "wins": 31, "losses": 3, "p": 1.2e-6, "reduction": 0.7, "holm_rejects": True}}
    add_entry(root, "e1", {SURF: r}, record=[SURF], extra_env={"stage_a": stage_a})
    env = json.loads((root / "board" / "results" / "e1.json").read_text())
    env["envelope"]["verdicts"][SURF]["p_seed_b"] = 3.4e-3
    (root / "board" / "results" / "e1.json").write_text(json.dumps(env))
    build.build(tmp_path / "out", root=root)
    entry = read(tmp_path, "entries/e1.html")
    assert "<dt>Wall-clock</dt><dd>-, measured" in entry
    assert "<dl class=kv><dt>Compile</dt><dd>1 s</dd><dt>Decode</dt><dd>2.5 s</dd></dl>" in entry
    assert "<dt>Peak memory</dt><dd>128 MB" in entry
    assert "8.60e-04" in entry and "1,163" in entry and "Quop proxy" in entry
    assert "31 wins, 3 losses; p = 1.20e-06" in entry
    assert "<dt>Seed B, claimant</dt><dd>0.700% (14 / 2,000)</dd>" in entry
    assert "<dt>Seed B, reigning record</dt><dd>1.50% (30 / 2,000)</dd>" in entry
    assert "<dt>Seed B p-value</dt><dd>3.40e-03</dd>" in entry and "<dd>significant record</dd>" in entry
    assert "href='https://example.org/r'>this official run</a>" in entry
    # The rules people check at review are named with the declared facts, never as a ticked check.
    assert entry.index("Declared by the submitter") < entry.index("People check these rules when they review")


def test_entry_page_shows_the_per_basis_condition_only_where_it_was_judged(tmp_path):
    root = tree(tmp_path)
    r = task_result(SURF, pooled(12))
    r["stage_b"] = {"claimant": {"pooled": pooled(14)}, "leader": {"pooled": pooled(30)}}
    add_entry(root, "old", {SURF: r}, record=[SURF])
    add_entry(root, "new", {SURF: r}, record=[SURF])
    p = root / "board" / "results" / "new.json"
    env = json.loads(p.read_text())
    basis = {"X": {"claimant_failures": 5, "leader_failures": 10, "reduction": 0.5, "holds": True},
             "Z": {"claimant_failures": 11, "leader_failures": 10, "reduction": -0.1, "holds": False}}
    env["envelope"]["verdicts"][SURF]["per_basis"] = {"margin": 0.05, "bases": basis, "met": False}
    p.write_text(json.dumps(env))
    build.build(tmp_path / "out", root=root)
    assert ("<dt>Reduction per basis, seeds A+B</dt><dd>X 50.0% &middot; Z -10.0% (too much worse); does not hold up in "
            "both bases (at most 5% worse than the leader in each)</dd>") in read(tmp_path, "entries/new.html")
    assert "Reduction per basis" not in read(tmp_path, "entries/old.html")


def test_attempts_count_per_author_and_task(tmp_path):
    root = tree(tmp_path)
    add_entry(root, "try1", {SURF: task_result(SURF, pooled(30))}, authors=["@Alice"])
    add_entry(root, "try2", {SURF: task_result(SURF, pooled(25))}, authors=["@bob", "@alice"])
    add_entry(root, "try3", {SURF: task_result(SURF, pooled(12)), QL: task_result(QL, pooled(10))},
              authors=["@ALICE"], record=[SURF])
    write_ledger(root, [("try1", ["@Alice"], [SURF], []), ("other", ["@carol"], [SURF], []),
                        ("try2", ["@bob", "@alice"], [SURF], []), ("try3", ["@ALICE"], [SURF, QL], [SURF])])
    build.build(tmp_path / "out", root=root)
    assert "3 attempts<" in read(tmp_path, f"tasks/{SURF}.html")
    rows = {(r["submission_id"], r["task"]): r["attempts"]
            for r in json.loads(read(tmp_path, "leaderboard.json"))["entries"]}
    assert rows[("try1", SURF)] == 1 and rows[("try2", SURF)] == 2 and rows[("try3", SURF)] == 3
    assert rows[("try3", QL)] == 1
    sig = read(tmp_path, "significant-records.html")
    assert "<td data-label='Attempts' class=num>3</td>" in sig
    att = read(tmp_path, "attempts.html")
    assert "<a href='entries/try1.html'>try1</a>" in att and "<td data-label='Entry'>other</td>" in att
    assert f"<a href='tasks/{SURF}.html'>{SURF}</a>" in att


def test_a_malformed_submission_json_does_not_break_the_build(tmp_path):
    root = tree(tmp_path)
    add_entry(root, "e1", {SURF: task_result(SURF, pooled(12))}, declared="{not json")
    add_entry(root, "e2", {SURF: task_result(SURF, pooled(13))}, declared="[" * 100000)
    build.build(tmp_path / "out", root=root)
    assert "<dt>Description</dt><dd>-</dd>" in read(tmp_path, "entries/e1.html")


def test_frozen_and_draft_banners(tmp_path):
    build.build(tmp_path / "out", root=tree(tmp_path))
    for page in ("index.html", "rules.html", "references.html", f"tasks/{SURF}.html"):
        assert "<div class=draftbar>" in read(tmp_path, page)
    frozen = tmp_path / "frozen"
    frozen.mkdir()
    build.build(frozen / "out", root=tree(frozen, frozen=True))
    for page in ("index.html", "rules.html", "references.html", f"tasks/{SURF}.html"):
        assert "draftbar" not in (frozen / "out" / page).read_text()
    assert json.loads((frozen / "out" / "leaderboard.json").read_text())["draft"] is False
    task = (frozen / "out" / "tasks" / f"{SURF}.html").read_text()
    assert "the best pinned baseline" in task and "provisional until freeze" not in task
    assert "explains what that means for an entry" not in (frozen / "out" / "index.html").read_text()


def test_references_come_from_the_build_root(tmp_path):
    root = tree(tmp_path)
    (root / "refs.bib").write_text("@misc{onlyhere,\n  title = {Only Here},\n  url = {https://example.org/x},\n"
                                   "  year = {2026}\n}\n")
    build.build(tmp_path / "out", root=root)
    refs = read(tmp_path, "references.html")
    assert "Only Here" in refs and "qldpcchallenge" not in refs
    real = site_refs.load_refs(ROOT)
    q = next(e for e in real if e["key"] == "qldpcchallenge")
    assert "github.com/unitaryfoundation/qldpc-challenge" in site_refs.fmt_citation(q).split("refbody")[1]


def test_a_general_record_that_replaced_the_instance_specific_leader_is_shown_under_both(tmp_path):
    root = tree(tmp_path)
    add_entry(root, "gen1", {QL: task_result(QL, pooled(10))}, record=[QL],
              extra_env={"verdicts": {QL: {"significant_record": True, "reduction_pooled": 0.08,
                                           "replaces_instance_specific": True,
                                           "against_instance_specific": {"significant_record": True,
                                                                         "reduction_pooled": 0.12}}}})
    write_ledger(root, [("gen1", ["@a"], [QL], [QL])])
    leaders = json.loads((root / "board" / "leaders.json").read_text())
    for regime in ("general", "instance_specific"):
        leaders["leaders"][f"{QL}|{regime}"] = {"id": "gen1", "submission": "submissions/gen1", "decoder": "m:d"}
    (root / "board" / "leaders.json").write_text(json.dumps(leaders))
    build.build(tmp_path / "out", root=root)
    index = read(tmp_path, "index.html")
    card = index[index.index(f"tasks/{QL}.html"):].split("</dl>")[0]
    assert "<dt>Best LFR, instance-specific</dt><dd>0.500%</dd>" in card
    assert "<dd>1 (1 general, 1 instance-specific)</dd>" in card
    task = read(tmp_path, f"tasks/{QL}.html")
    general, inst = task.split("<div class=regime>instance-specific</div>")
    assert "gen1" in general and "gen1" in inst and "No valid entries yet." not in inst
    assert "also beat the instance-specific leader" in inst and "also beat" not in general
    assert "replaced: the record also beat it" in read(tmp_path, "entries/gen1.html")
    sig = read(tmp_path, "significant-records.html")
    assert "Also instance-specific leader" in sig and ">yes<" in sig
    assert "also replaces the" in read(tmp_path, "rules.html")


def test_entry_page_shows_the_held_out_codes_and_the_board_does_not(tmp_path):
    root = tree(tmp_path)
    def held(claimant, **more):
        return {"p": 0.004, "decoders": {"claimant": claimant, "reference": more.pop("reference", {"dnf": False, "pooled": pooled(40, 600)})}, **more}
    codes = {"qldpc-memory.48-8-6-b": held({"dnf": False, "pooled": pooled(30, 600)}, paired={"wins": 13, "losses": 3}),
             "qldpc-memory.60-4-8": held({"dnf": True, "error": "timed out <b>"}),
             "qldpc-memory.40-6-6": held({"dnf": False, "pooled": pooled(12, 600)}, reference={"dnf": True, "error": "slow"}),
             "qldpc-memory.44-4-7": {"missing": "its job left no result"}}
    add_entry(root, "gen", {QL: task_result(QL, pooled(30))}, extra_env={"held_out": codes})
    add_entry(root, "old", {QL: task_result(QL, pooled(30))})
    build.build(tmp_path / "out", root=root)
    page = read(tmp_path, "entries/gen.html")
    assert "<h2>Held-out codes</h2>" in page and "never ranked" in page
    assert "5.00% (30 / 600)" in page and "6.67% (40 / 600)" in page and "13 / 3" in page
    assert "DNF: timed out &lt;b&gt;" in page and "DNF: slow" in page and "No result: its job left no result" in page
    assert "Held-out codes" not in read(tmp_path, "entries/old.html")
    assert "48-8-6-b" not in read(tmp_path, "index.html")


def test_extras_show_as_not_published_until_their_own_record_arrives(tmp_path):
    root = tree(tmp_path)
    code = "qldpc-memory.48-8-6-b"
    add_entry(root, "gen", {QL: task_result(QL, pooled(30))},
              extra_env={"extras": {"held_out": [code]}, "envelope_sha256": "a" * 64})
    build.build(tmp_path / "out", root=root)
    page = read(tmp_path, "entries/gen.html")
    assert "<h2>Held-out codes</h2>" in page and "No result: not published yet" in page
    held = {"p": 0.004, "decoders": {r: {"dnf": False, "pooled": pooled(30, 600)} for r in ("claimant", "reference")}}
    url = "https://github.com/unitaryfoundation/decoder-challenge/releases/download/x/extras.tar.gz"
    (root / "board" / "extras").mkdir()
    for sha, shown in (("b" * 64, False), ("a" * 64, True)):  # of an earlier result of the entry, then of this one
        (root / "board" / "extras" / "gen.json").write_text(json.dumps({
            "submission_id": "gen", "envelope_sha256": sha, "held_out": {code: held},
            "arrays_archive": {"url": url, "sha256": "c" * 64}}))
        build.build(tmp_path / "out", root=root)
        page = read(tmp_path, "entries/gen.html")
        assert ("5.00% (30 / 600)" in page) is shown and ("not published yet" in page) is not shown
        assert (url in page) is shown
        row, = json.loads(read(tmp_path, "leaderboard.json"))["held_out"]
        assert (row["missing"] is None) is shown


def test_reported_only_tasks_are_on_the_entry_page_and_apart_in_the_json(tmp_path):
    root = tree(tmp_path)
    def result(name, claimant, **more):
        return {"reported": True, "name": name, "about": "drift <i>", "p": 0.004, "mismatched": False, "label": "draft",
                "models": {}, "decoders": {"claimant": claimant, "reference": {"id": "baseline-bplsd0", "dnf": False,
                                                                               "pooled": pooled(40, 600)}}, **more}
    add_entry(root, "gen", {QL: task_result(QL, pooled(30))}, extra_env={"reported": {
        "drift.72": result("drift.72", {"dnf": False, "pooled": pooled(30, 600)}, mismatched=True, paired={"wins": 13, "losses": 3}),
        "erasure.49": result("erasure.49", {"dnf": True, "error": "timed out <b>"}),
        "lost.1": {"missing": "its job left no result"}}})
    slow = {"slow.1": result("slow.1", {"dnf": True, "error": "timed out", "timed_out": True})}
    add_entry(root, "slow", {QL: task_result(QL, pooled(30))}, extra_env={"reported": slow})
    add_entry(root, "old", {QL: task_result(QL, pooled(30))})
    build.build(tmp_path / "out", root=root)
    page = read(tmp_path, "entries/gen.html")
    assert "<h2>Reported-only tasks</h2>" in page and "Reported, never ranked" in page
    assert "drift &lt;i&gt; <b>Mismatched model.</b>" in page and "sampled from another circuit" in page
    assert "5.00% (30 / 600)" in page and "baseline-bplsd0: 6.67% (40 / 600)" in page and "13 / 3" in page
    assert "DNF: timed out &lt;b&gt;" in page and "No result: its job left no result" in page
    note = "Some decoders cannot read every task's error model"
    assert note in page and note not in read(tmp_path, "entries/slow.html")
    assert "Reported-only" not in read(tmp_path, "entries/old.html") and "drift.72" not in read(tmp_path, "index.html")
    data = json.loads(read(tmp_path, "leaderboard.json"))
    assert {r["task"] for r in data["entries"]} == {QL} and "drift.72" not in read(tmp_path, "leaderboard.csv")
    rows = {r["task"]: r for r in data["reported_only"] if r["submission_id"] == "gen"}
    assert set(rows) == {"drift.72", "erasure.49", "lost.1"} and not any(r["ranked"] for r in rows.values())
    assert rows["drift.72"]["entry"]["failures"] == 30 and rows["drift.72"]["mismatched"] and rows["erasure.49"]["entry"]["dnf"]
    assert rows["lost.1"]["missing"]


def test_single_shot_times_are_on_the_entry_page_only_where_a_run_took_them(tmp_path):
    root = tree(tmp_path)
    full = {"shots": {"x": 500, "z": 500}, "p50_seconds": 1.23e-5, "p95_seconds": 0.0456, "p99_seconds": 0.9996,
            "max_seconds": 1234.0, "wall_seconds": 99.0, "batch_seconds_per_shot": 4e-6}
    few = {"shots": {"x": 15, "z": 15}, "p50_seconds": 8.0, "max_seconds": 9.0, "batch_seconds_per_shot": 8.5}
    for sid, st in (("full", full), ("few", few), ("none", {"missing": "exit 1: <b>", "wall_seconds": None})):
        add_entry(root, sid, {QL: task_result(QL, pooled(30), shot_times=st)})
    add_entry(root, "old", {QL: task_result(QL, pooled(30))})
    build.build(tmp_path / "out", root=root)
    page = read(tmp_path, "entries/full.html")
    assert ("p50 12.3 &micro;s &middot; p95 45.6 ms &middot; p99 1,000 ms &middot; max 1,234 s, over 1,000 shots, "
            "self-reported. In the batch run: 4 &micro;s per shot on average, self-reported.") in page
    assert "works in batches looks slower one shot at a time. Reported, never ranked" in page
    page = read(tmp_path, "entries/few.html")
    assert "p50 8 s &middot; max 9 s, over 30 shots" in page and "p95" not in page
    assert "No figures: exit 1: &lt;b&gt;. Reported, never ranked" in read(tmp_path, "entries/none.html")
    assert "One shot at a time" not in read(tmp_path, "entries/old.html")


def test_entry_page_links_the_archived_arrays(tmp_path):
    root = tree(tmp_path)
    add_entry(root, "e1", {SURF: task_result(SURF, pooled(12))})
    rec = json.loads((root / "board" / "results" / "e1.json").read_text())
    rec["arrays_archive"] = {"url": "https://example.org/releases/download/t/a.tar.gz", "sha256": "ab" * 32}
    (root / "board" / "results" / "e1.json").write_text(json.dumps(rec))
    build.build(tmp_path / "out", root=root)
    entry = read(tmp_path, "entries/e1.html")
    assert "href='https://example.org/releases/download/t/a.tar.gz'" in entry and "ab" * 32 in entry


def test_entry_page_shows_the_last_rescore_of_the_result_it_holds(tmp_path):
    root = tree(tmp_path)
    add_entry(root, "e1", {SURF: task_result(SURF, pooled(12))})
    path = root / "board" / "results" / "e1.json"
    rec = json.loads(path.read_text())
    rec["envelope"]["envelope_sha256"] = "ab" * 32
    path.write_text(json.dumps(rec))

    def page(name="rescore.json", **result):
        (tmp_path / "rescore.json").write_text(json.dumps({
            "date": "2026-12-28", "run_url": "https://example.org/runs/1",
            "results": {"e1": {"passed": True, "problems": [], "envelopes": ["ab" * 32], **result}}}))
        build.build(tmp_path / "out", root=root, rescore=tmp_path / name)
        return read(tmp_path, "entries/e1.html")

    good = page()
    assert "<a href='https://example.org/runs/1'>Last re-scored</a> on 2026-12-28" in good and "it matches" in good
    failed = page(passed=False, problems=["x"])
    assert "re-score failed" in failed and "it matches" not in failed
    # An outcome for an envelope the board no longer holds says nothing about this one; nor does a broken report.
    assert "re-scored</a>" not in page(envelopes=["cd" * 32]) and "re-scored</a>" not in page(passed="yes")
    assert "re-scored</a>" not in page(name="missing.json")


def test_entry_page_names_the_run_a_deliberate_rerun_replaced(tmp_path):
    root = tree(tmp_path)
    add_entry(root, "e1", {SURF: task_result(SURF, pooled(12))})
    rec = json.loads((root / "board" / "results" / "e1.json").read_text())
    rec["previous_run_url"] = "https://example.org/actions/runs/1"
    rec["previous_envelope_sha256"] = "cd" * 32
    (root / "board" / "results" / "e1.json").write_text(json.dumps(rec))
    build.build(tmp_path / "out", root=root)
    entry = read(tmp_path, "entries/e1.html")
    assert "replaces an earlier <a href='https://example.org/actions/runs/1'>official run</a>" in entry
    assert "cd" * 32 in entry

def test_draft_results_show_draft_chips_and_provisional_budgets(tmp_path):
    root = tree(tmp_path)
    add_entry(root, "draft1", {SURF: task_result(SURF, pooled(12))}, record=[SURF],
              extra_env={"label": "draft", "task_version": "0.1.0-draft"})
    write_ledger(root, [("draft1", ["@a"], [SURF], [SURF])])
    build.build(tmp_path / "out", root=root)
    task = read(tmp_path, f"tasks/{SURF}.html")
    assert "9,400 <span class='lvl draft'>draft</span>" in task
    assert "9,000 s (2.5 h) <span class='lvl draft'>draft</span>" in task
    assert "lvl draft'>draft<" in task
    assert "lvl draft'>draft<" in read(tmp_path, "index.html")
    assert "lvl draft'>draft<" in read(tmp_path, "entries/draft1.html")
    assert "lvl draft'>draft<" in read(tmp_path, "significant-records.html")
    row = json.loads(read(tmp_path, "leaderboard.json"))["entries"][0]
    assert row["label"] == "draft" and row["task_version"] == "0.1.0-draft"
    csv_row = list(csv.DictReader(io.StringIO(read(tmp_path, "leaderboard.csv"))))[0]
    assert csv_row["label"] == "draft"


def test_version_bump_resets_board_attempt_counts_and_regimes_share_them(tmp_path):
    root = tree(tmp_path)
    add_entry(root, "v1-gen1", {SURF: task_result(SURF, pooled(30))}, regime="general", authors=["@Alice"],
              extra_env={"task_version": "0.1.0-draft"})
    add_entry(root, "v1-is2", {SURF: task_result(SURF, pooled(20))}, regime="instance_specific", authors=["@alice"],
              extra_env={"task_version": "0.1.0-draft"})
    add_entry(root, "v1-gen3", {SURF: task_result(SURF, pooled(12))}, regime="general", authors=["@ALICE"],
              record=[SURF], extra_env={"task_version": "0.1.0-draft"})
    add_entry(root, "v2-gen1", {SURF: task_result(SURF, pooled(10))}, regime="general", authors=["@alice"],
              record=[SURF], extra_env={"task_version": "0.1.0"})
    (root / "board" / "attempts.json").write_text(json.dumps({"attempts": [
        {"submission_id": "v1-gen1", "task_version": "0.1.0-draft", "authors": ["@Alice"], "claims": [SURF],
         "training_regime": "general", "significant_records": [], "run_url": "https://example.org/r"},
        {"submission_id": "v1-is2", "task_version": "0.1.0-draft", "authors": ["@alice"], "claims": [SURF],
         "training_regime": "instance_specific", "significant_records": [], "run_url": "https://example.org/r"},
        {"submission_id": "v1-gen3", "task_version": "0.1.0-draft", "authors": ["@ALICE"], "claims": [SURF],
         "training_regime": "general", "significant_records": [SURF], "run_url": "https://example.org/r"},
        {"submission_id": "v2-gen1", "task_version": "0.1.0", "authors": ["@alice"], "claims": [SURF],
         "training_regime": "general", "significant_records": [SURF], "run_url": "https://example.org/r"},
    ]}))
    build.build(tmp_path / "out", root=root)
    rows = {r["submission_id"]: r["attempts"] for r in json.loads(read(tmp_path, "leaderboard.json"))["entries"]}
    assert rows["v1-gen1"] == 1 and rows["v1-is2"] == 2 and rows["v1-gen3"] == 3
    assert rows["v2-gen1"] == 1
    att = read(tmp_path, "attempts.html")
    assert "<td data-label='Task version'>0.1.0-draft</td>" in att
    assert "<td data-label='Task version'>0.1.0</td>" in att
    sig = read(tmp_path, "significant-records.html")
    assert "<td data-label='Task version'>0.1.0-draft</td>" in sig
    assert "<td data-label='Task version'>0.1.0</td>" in sig


def test_multi_author_attempt_count_is_max_per_author(tmp_path):
    root = tree(tmp_path)
    add_entry(root, "a1", {SURF: task_result(SURF, pooled(30))}, authors=["@alice"],
              extra_env={"task_version": "0.1.0"})
    add_entry(root, "b1", {SURF: task_result(SURF, pooled(25))}, authors=["@bob"],
              extra_env={"task_version": "0.1.0"})
    add_entry(root, "ab2", {SURF: task_result(SURF, pooled(12))}, authors=["@Alice", "@Bob"], record=[SURF],
              extra_env={"task_version": "0.1.0"})
    (root / "board" / "attempts.json").write_text(json.dumps({"attempts": [
        {"submission_id": "a1", "task_version": "0.1.0", "authors": ["@alice"], "claims": [SURF],
         "training_regime": "general", "significant_records": [], "run_url": "https://example.org/r"},
        {"submission_id": "b1", "task_version": "0.1.0", "authors": ["@bob"], "claims": [SURF],
         "training_regime": "general", "significant_records": [], "run_url": "https://example.org/r"},
        {"submission_id": "ab2", "task_version": "0.1.0", "authors": ["@Alice", "@Bob"], "claims": [SURF],
         "training_regime": "general", "significant_records": [SURF], "run_url": "https://example.org/r"},
    ]}))
    build.build(tmp_path / "out", root=root)
    rows = {r["submission_id"]: r["attempts"] for r in json.loads(read(tmp_path, "leaderboard.json"))["entries"]}
    assert rows["a1"] == 1 and rows["b1"] == 1 and rows["ab2"] == 2


def test_the_attempts_page_shows_what_each_author_has_left(tmp_path):
    root = tree(tmp_path)
    version = site_data.categories.task_version(json.loads((root / "suite" / "suite.json").read_text()), SURF)

    def row(sid, authors, **extra):
        return {"submission_id": sid, "task_version": version, "label": "official", "authors": authors, "claims": [SURF],
                "training_regime": "general", "significant_records": [], "run_url": "https://example.org/r", **extra}

    (root / "board" / "attempts.json").write_text(json.dumps({"attempts": [
        row("a1", ["@Alice"]), row("a2", ["@alice", "@bob"]), row("a3", ["@bob"], stopped_early=[SURF]),
        row("c1", ["@carol"], label="draft"), row("d1", ["@dave"], task_version="0.0.1"),
        row("e1", ["@erin"], uses_attempt=False)]}))
    build.build(tmp_path / "out", root=root)
    left = site_pages.attempts_left(site_data.load_board(root))
    # Alice's two spellings are one author. Drafts, other task versions and free reruns count for nothing.
    assert left == [("@Alice", SURF, 1, 3), ("@bob", SURF, 2, 2)]
    page = read(tmp_path, "attempts.html").split("id=left", 1)[1]
    assert "1 of 3" in page and "2 of 3" in page and "@carol" not in page


def test_single_fault_gate_pass_rates_are_published_on_board(tmp_path):
    root = tree(tmp_path)
    gate = {
        "passed": True,
        "bar": 0.98,
        "bases": {
            "x": {"empty_syndrome_trivial": True, "passed": True, "fraction_correct": {"no_flip": 0.995, "flip": 0.991}},
            "z": {"empty_syndrome_trivial": True, "passed": True, "fraction_correct": {"no_flip": 1.0, "flip": 0.987}},
        },
    }
    add_entry(root, "baseline-bplsd0", {QL: task_result(QL, pooled(25))},
              extra_env={"label": "draft", "checks": {"passed": True, "checks": {"known_answer": gate}}})
    rec_path = root / "board" / "results" / "baseline-bplsd0.json"
    rec = json.loads(rec_path.read_text())
    rec["baseline"] = True
    rec_path.write_text(json.dumps(rec))
    build.build(tmp_path / "out", root=root)
    index = read(tmp_path, "index.html")
    assert "Pinned baselines: single-fault gate" in index
    assert "99.5%" in index and "99.1%" in index and "100.0%" in index and "98.7%" in index
    entry = read(tmp_path, "entries/baseline-bplsd0.html")
    assert "Bar 98.0%" in entry and "X no-flip 99.5%, flip 99.1%" in entry and "Z no-flip 100.0%, flip 98.7%" in entry
    row = json.loads(read(tmp_path, "leaderboard.json"))["entries"][0]
    assert row["gate_x_no_flip"] == 0.995 and row["gate_x_flip"] == 0.991
    assert row["gate_z_no_flip"] == 1.0 and row["gate_z_flip"] == 0.987


def test_the_entry_page_shows_single_fault_rates_on_the_declared_tasks(tmp_path):
    root = tree(tmp_path)

    def gate(flip):
        return {"passed": flip >= 0.98, "bar": 0.98, "bases": {b: {
            "empty_syndrome_trivial": True, "fraction_correct": {"no_flip": 1.0, "flip": flip}} for b in ("x", "z")}}
    # An instance_specific entry has no [[25,1,5]] rates; a decoder that crashed on a task has a reason instead.
    known = {"passed": False, "reason": "single faults failed on two tasks",
             "tasks": {QL: gate(0.5), SURF: {"passed": False, "reason": "exit 1: <boom>"}},
             "pooled": {"qldpc-memory": {"correct": 1764, "faults": 1800, "passed": True}}}  # from suite version 0.2
    add_entry(root, "e1", {QL: task_result(QL, pooled(25))}, extra_env={"checks": {"passed": False, "checks": {
        "known_answer": known, "unseen_model": {"passed": True}, "out_of_suite_qldpc": gate(0.99), "out_of_suite_color": gate(0.99)}}})
    build.build(tmp_path / "out", root=root)
    entry = read(tmp_path, "entries/e1.html")
    assert f"{QL}: failed: X no-flip 100.0%, flip 50.0% &middot; Z no-flip 100.0%, flip 50.0%" in entry
    assert f"{SURF}: failed: exit 1: &lt;boom&gt;" in entry
    assert "qldpc-memory, all sampled faults together: passed: 98.0% (1,764 of 1,800)" in entry
    assert "aria-hidden=true>&#10003;</span><div><b>out-of-suite surface code</b>: passed</div></li>" in entry
    # A failed check gives its reason, and its rates are open already.
    assert ("aria-hidden=true>&#10007;</span><div><b>single faults</b>: failed: single faults failed on two tasks"
            "<details class=more open>") in entry
    for code in ("qLDPC", "color"):
        assert (f"<b>out-of-suite {code} code</b>: passed<details class=more><summary>Pass rates</summary>"
                "<p>Bar 98.0%: X no-flip 100.0%, flip 99.0%") in entry


def test_entry_page_shows_each_decoders_calibrated_cap_and_cpu(tmp_path):
    root = tree(tmp_path)
    r = task_result(SURF, pooled(12), cap_seconds=8123.4, cpu_model="AMD EPYC 7763 64-Core Processor")
    r["stage_a"] = {"cap_calibration": {"predicted_serial_seconds": 812.3, "shots_per_basis": 830, "clamped": False}}
    add_entry(root, "e1", {SURF: r})
    build.build(tmp_path / "out", root=root)
    entry = read(tmp_path, "entries/e1.html")
    assert "<dt>Time cap</dt><dd>8,123 s, 10&times; serial BP+LSD-0 calibrated on this runner (812 s" in entry
    assert "830 shots per basis" in entry
    assert "<dt>Runner CPU</dt><dd>AMD EPYC 7763 64-Core Processor</dd>" in entry


def test_a_draft_general_record_never_shows_as_replacing_the_instance_specific_leader(tmp_path):
    root = tree(tmp_path)
    add_entry(root, "gen1", {QL: task_result(QL, pooled(10))}, record=[QL],
              extra_env={"label": "draft",
                         "verdicts": {QL: {"significant_record": True, "reduction_pooled": 0.08,
                                           "replaces_instance_specific": True,
                                           "against_instance_specific": {"significant_record": True}}}})
    build.build(tmp_path / "out", root=root)
    task = read(tmp_path, f"tasks/{QL}.html")
    inst = task.split("<div class=regime>instance-specific</div>")[1]
    assert "gen1" not in inst
    assert "a draft record never replaces a reigning record" in read(tmp_path, "entries/gen1.html")
    assert ">yes<" not in read(tmp_path, "significant-records.html")


def test_a_dnf_entry_still_shows_its_cap_and_cpu(tmp_path):
    root = tree(tmp_path)
    r = task_result(SURF, pooled(12), dnf=True, pooled=None, error="no result within the 8,000 s cap",
                    cap_seconds=8000.0, cpu_model="Intel Xeon Platinum 8573C",
                    cap_calibration={"predicted_serial_seconds": 800.0, "shots_per_basis": 940, "multiplier": 10})
    add_entry(root, "e1", {SURF: r})
    build.build(tmp_path / "out", root=root)
    entry = read(tmp_path, "entries/e1.html")
    assert "DNF: no result within the 8,000 s cap" in entry
    assert "<dt>Time cap</dt><dd>8,000 s, 10&times; serial BP+LSD-0 calibrated on this runner (800 s" in entry
    assert "<dt>Runner CPU</dt><dd>Intel Xeon Platinum 8573C</dd>" in entry


def test_the_ledger_marks_draft_attempts_and_the_gate_note_reads_the_suite_bar(tmp_path):
    root = tree(tmp_path)
    gate = {"passed": True, "bar": 0.98, "bases": {b: {"passed": True, "fraction_correct": {"no_flip": 1.0, "flip": 1.0}}
                                                   for b in ("x", "z")}}
    add_entry(root, "baseline-bplsd0", {QL: task_result(QL, pooled(25))},
              extra_env={"label": "draft", "checks": {"passed": True, "checks": {"known_answer": gate}}})
    rec_path = root / "board" / "results" / "baseline-bplsd0.json"
    rec = json.loads(rec_path.read_text())
    rec["baseline"] = True
    rec_path.write_text(json.dumps(rec))
    suite = json.loads((root / "suite" / "suite.json").read_text())
    suite["known_answer_bar"] = 0.97
    (root / "suite" / "suite.json").write_text(json.dumps(suite))
    (root / "board" / "attempts.json").write_text(json.dumps({"attempts": [
        {"submission_id": "baseline-bplsd0", "task_version": "0.1.0-draft", "label": "draft", "authors": ["@a"],
         "claims": [QL], "training_regime": "general", "significant_records": [], "run_url": "https://example.org/r"}]}))
    build.build(tmp_path / "out", root=root)
    assert "Surface and qLDPC baselines must clear 97.0% in both groups" in read(tmp_path, "index.html")
    assert "baseline-bplsd0</a> <span class='lvl draft'>draft</span>" in read(tmp_path, "attempts.html")


def card(index, task):
    """The task's card on the home page, the details it opens included."""
    return index[index.index(f"tasks/{task}.html"):].split("</dl></details>")[0]


def test_cards_name_the_leader_by_method_and_share_one_row_when_the_regimes_agree(tmp_path):
    root = tree(tmp_path)
    build.build(tmp_path / "out", root=root)
    index = read(tmp_path, "index.html")
    ql, surf = card(index, QL), card(index, SURF)
    assert "<dt>Leader, both regimes</dt><dd>Relay-BP (baseline)</dd>" in ql and "Leader, general" not in ql
    assert "<dt>Leader, both regimes</dt><dd>EBP+PyMatching (baseline)</dd>" in surf
    assert "<dt>Best LFR on the board</dt><dd>-</dd>" in ql
    assert "<dt>Code</dt><dd>72 physical qubits, 12 logical, distance 6</dd>" in ql
    assert "Model (Z)" not in index and "mech." not in index
    task = read(tmp_path, f"tasks/{QL}.html")
    assert "Reigning record: <b>Relay-BP (baseline)</b>" in task


def set_leader(root, task, regime, sid):
    path = root / "board" / "leaders.json"
    leaders = json.loads(path.read_text())
    leaders["leaders"][f"{task}|{regime}"] = {"id": sid, "submission": f"submissions/{sid}", "decoder": "m:d"}
    path.write_text(json.dumps(leaders))


def board_rows(page, regime="general"):
    """The regime's table on a task page: its entry ids in order, with "|" for the "Not ranked" divider."""
    part = page.split(f"<div class=regime>{regime}</div>")[1].split("<div class=regime>")[0].split("</table>")[0]
    return ["|" if d else sid for d, sid in re.findall(r"<tr class=(divider)>|<tr><td[^>]*><a href='[^']*'>([^<]*)</a>", part)]


NO_RESULT = "no valid official result on the board yet"


def test_a_task_table_puts_the_initial_baseline_above_entries_with_a_lower_lfr(tmp_path):
    root = tree(tmp_path)
    add_baseline(root, "baseline-relaybp-v02", QL, 44)
    add_baseline(root, "baseline-bplsd0", QL, 40)
    add_entry(root, "lucky", {QL: task_result(QL, pooled(30))})
    # A draft significant record replaces no leader, so it is not among the records.
    add_entry(root, "draftrec", {QL: task_result(QL, pooled(35))}, record=[QL], extra_env={"label": "draft"})
    build.build(tmp_path / "out", root=root)
    page = read(tmp_path, f"tasks/{QL}.html")
    assert board_rows(page) == ["baseline-relaybp-v02", "|", "lucky", "draftrec", "baseline-bplsd0"]
    assert page.count("<b>Not ranked.</b>") == 1 and NO_RESULT not in page
    # The card's best LFR is still the lowest one, not the first row's.
    assert "<dd>1.50%<br>by <a href='entries/lucky.html'>lucky</a>, not a record</dd>" in task_card(tmp_path, QL)


def test_a_task_table_lists_the_reigning_record_then_earlier_ones_newest_first(tmp_path):
    root = tree(tmp_path)
    add_baseline(root, "baseline-bposd0", QL, 44)
    # Without a git history the results count as reaching main in the order of their names.
    for sid, failures in (("r1", 20), ("r2", 26), ("r3", 24)):
        add_entry(root, sid, {QL: task_result(QL, pooled(failures))}, record=[QL])
    add_entry(root, "lucky", {QL: task_result(QL, pooled(10))})
    set_leader(root, QL, "general", "r3")
    build.build(tmp_path / "out", root=root)
    assert board_rows(read(tmp_path, f"tasks/{QL}.html")) == ["r3", "r2", "r1", "|", "lucky", "baseline-bposd0"]


def test_a_task_table_whose_leader_has_no_valid_result_says_so_and_ranks_no_row(tmp_path):
    root = tree(tmp_path)
    add_entry(root, "e1", {SURF: task_result(SURF, pooled(12))})
    build.build(tmp_path / "out", root=root)
    page = read(tmp_path, f"tasks/{SURF}.html")
    assert board_rows(page) == ["|", "e1"] and NO_RESULT in page
    # A leader whose own result did not finish has no row either.
    add_entry(root, "baseline-ebpmatching-v02", {SURF: task_result(SURF, pooled(12), dnf=True)})
    build.build(tmp_path / "out", root=root)
    page = read(tmp_path, f"tasks/{SURF}.html")
    assert board_rows(page) == ["|", "e1"] and NO_RESULT in page


def test_a_lone_reigning_record_needs_no_divider(tmp_path):
    root = tree(tmp_path)
    add_baseline(root, "baseline-relaybp-v02", QL, 44)
    build.build(tmp_path / "out", root=root)
    page = read(tmp_path, f"tasks/{QL}.html")
    assert board_rows(page) == ["baseline-relaybp-v02"] and "Not ranked." not in page


def freeze_tree(tmp_path):
    root = tree(tmp_path)
    (root / "freeze").mkdir()
    for name in ("main_run.json", "params.json"):
        shutil.copy(ROOT / "freeze" / name, root / "freeze" / name)
    return root


def test_the_freeze_runs_shot_counts():
    board = site_data.load_board(ROOT)
    # v0.2's own tasks were in no freeze run.
    assert {t: n for t in board["tasks"] if (n := site_data.freeze_shots(board, t))} == {
        QL: 16_000, "qldpc-memory.56-6-7": 16_000, "qldpc-memory.48-4-7": 16_000, SURF: 1_320_000}
    assert "failures in 1,320,000 on the surface task" in board["main_run"]["_comment"]
    # The rates the file rounds are those of the counts its comment gives.
    for task, failures in ((QL, 354), ("qldpc-memory.56-6-7", 108), ("qldpc-memory.48-4-7", 142), (SURF, 4_653)):
        assert f"{failures:,}" in board["main_run"]["_comment"]
        rate = failures / site_data.freeze_shots(board, task)
        assert board["main_run"]["best_baseline"][task]["lfr"] == pytest.approx(rate, abs=0.5001e-4)
    # A baseline the main run itself measured rests on every chunk of it.
    del board["main_run"]["best_baseline"][QL]["run"]
    assert site_data.freeze_shots(board, QL) == 168_000
    assert re.search(rf"^CHUNK = {site_data.FREEZE_CHUNK:_}$", (ROOT / "freeze" / "d1.py").read_text(), re.M)


@pytest.mark.parametrize("task, sid, freeze_lfr, freeze_shots", [
    (QL, "baseline-relaybp-v02", 0.0221, 16_000), (SURF, "baseline-ebpmatching-v02", 0.0035, 1_320_000)])
def test_an_initial_leaders_draft_rate_comes_from_whichever_run_has_more_shots(tmp_path, task, sid, freeze_lfr,
                                                                               freeze_shots):
    root = freeze_tree(tmp_path)
    frozen_file, official = (freeze_lfr, "freeze/main_run.json"), f"board/results/{sid}.json"

    def rate(shots=None):
        if shots:
            add_entry(root, sid, {task: task_result(task, pooled(shots // 100, shots=shots))})
        return site_limits.leader_rate(site_data.load_board(root), task, "general")

    assert rate() == frozen_file
    assert rate(freeze_shots - 2_000) == frozen_file
    assert rate(freeze_shots) == (0.01, official) and rate(freeze_shots + 2_000) == (0.01, official)
    # Once the suite is frozen the official result counts, however small.
    suite = json.loads((root / "suite" / "suite.json").read_text())
    (root / "suite" / "suite.json").write_text(json.dumps(dict(suite, frozen=True)))
    assert rate(2_000) == (0.01, official)
    # Without the run sizes there is no count to compare, so the official result stands.
    (root / "suite" / "suite.json").write_text(json.dumps(suite))
    assert rate(2_000) == frozen_file
    (root / "freeze" / "params.json").unlink()
    assert rate(2_000) == (0.01, official)


def test_the_freeze_runs_rate_is_used_for_no_other_leader(tmp_path):
    root = freeze_tree(tmp_path)
    add_entry(root, "rec", {QL: task_result(QL, pooled(20))}, record=[QL])
    set_leader(root, QL, "general", "rec")
    board = site_data.load_board(root)
    assert site_limits.leader_rate(board, QL, "general") == (0.01, "board/results/rec.json")
    assert site_limits.leader_rate(board, QL, "instance_specific") == (0.0221, "freeze/main_run.json")
    # An initial leader the freeze file does not name has no rate there.
    path = root / "board" / "leaders.json"
    leaders = json.loads(path.read_text())
    leaders["leaders"][f"{QL}|initial"]["id"] = "baseline-bplsd0"
    path.write_text(json.dumps(leaders))
    assert site_limits.leader_rate(site_data.load_board(root), QL, "instance_specific") == (None, None)


def test_a_draft_best_lfr_on_a_card_is_labelled_draft(tmp_path):
    root = tree(tmp_path)
    add_entry(root, "draft1", {QL: task_result(QL, pooled(12))}, extra_env={"label": "draft"})
    build.build(tmp_path / "out", root=root)
    ql = card(read(tmp_path, "index.html"), QL)
    assert "<dt>Best LFR on the board</dt><dd>0.600% <span class='lvl draft'>draft</span><br>" in ql


SHOTS_NOTE = "Rates come from different shots. Only a paired test on the same shots replaces the leader."


def task_card(tmp_path, task):
    return card(read(tmp_path, "index.html"), task)


def test_a_best_lfr_that_is_not_the_leaders_names_its_entry_and_says_why(tmp_path):
    root = tree(tmp_path)
    add_baseline(root, "baseline-relaybp-v02", QL, 44)
    add_baseline(root, "baseline-ebpmatching-v02", SURF, 12)
    build.build(tmp_path / "out", root=root)
    # The leader's own rate is the best one: nothing to explain.
    assert "<dt>Best LFR on the board</dt><dd>2.20%</dd>" in task_card(tmp_path, QL)
    assert SHOTS_NOTE not in read(tmp_path, "index.html")
    add_entry(root, "lucky", {QL: task_result(QL, pooled(30))})
    build.build(tmp_path / "out", root=root)
    assert "<dd>1.50%<br>by <a href='entries/lucky.html'>lucky</a>, not a record</dd>" in task_card(tmp_path, QL)
    assert SHOTS_NOTE in task_card(tmp_path, QL) and SHOTS_NOTE not in task_card(tmp_path, SURF)
    # A baseline that does not lead is named by its method.
    add_baseline(root, "baseline-bplsd0", QL, 20)
    build.build(tmp_path / "out", root=root)
    assert ">BP+LSD-0 (baseline)</a>, not a record</dd>" in task_card(tmp_path, QL)
    # An entry that did set a record is never called "not a record".
    add_entry(root, "past", {QL: task_result(QL, pooled(10))}, record=[QL])
    build.build(tmp_path / "out", root=root)
    assert ">past</a>, a record, but not the current leader</dd>" in task_card(tmp_path, QL)
    add_entry(root, "past", {QL: task_result(QL, pooled(10))}, record=[QL], extra_env={"label": "draft"})
    build.build(tmp_path / "out", root=root)
    assert ">past</a>, a draft record, which replaces no leader</dd>" in task_card(tmp_path, QL)


def test_cards_and_task_pages_show_the_freeze_runs_baselines_as_draft(tmp_path):
    root = tree(tmp_path)
    (root / "freeze").mkdir()
    shutil.copy(ROOT / "freeze" / "main_run.json", root / "freeze" / "main_run.json")
    build.build(tmp_path / "out", root=root)
    index = read(tmp_path, "index.html")
    chip = "<span class='lvl draft'>draft</span>"
    assert "<dt>Best baseline</dt><dd>Relay-BP, LFR 2.21% (confirm run)</dd>" in card(index, QL)
    assert "<dt>Best baseline</dt><dd>EBP+PyMatching, LFR 0.35% (confirm run)</dd>" in card(index, SURF)
    assert "<dt>Shots per basis</dt><dd>530</dd>" in card(index, QL)
    assert "<dt>Time cap</dt><dd>9,000 s (2.5 h)</dd>" in card(index, QL)
    # The banner says the figures are draft; a card has no chip for them, and the task page labels each.
    assert "Draft." in index and chip not in card(index, QL) + card(index, SURF)
    task = read(tmp_path, f"tasks/{QL}.html")
    assert f"confirm run</a>) {chip}</dd>" in task and f"<dt>Shots per basis</dt><dd>530 {chip}</dd>" in task
    assert "Relay-BP, LFR 2.21%" in task and "/actions/runs/51353778073'" in task
    assert "/actions/runs/51318852605'>confirm run</a>" in read(tmp_path, f"tasks/{SURF}.html")
    assert "minimum detectable effect" in task and "Smallest detectable improvement" in task


DETECT = "Smallest detectable improvement"


def test_the_detection_table_in_the_rules_matches_the_suite_and_the_confirm_runs():
    suite = json.loads((ROOT / "suite" / "suite.json").read_text())
    best = json.loads((ROOT / "freeze" / "main_run.json").read_text())["best_baseline"]
    rows = re.findall(r"^\| `([\w.-]+)` \| ([\d,]+) \| [^|]+ \| ([\d.]+)% \| ([\d,]+) \| ([\d.]+)% \| ([\d.]+)% \| [\d.]+ \|$",
                      (ROOT / "RULES.md").read_text(), re.M)
    assert [r[0] for r in rows] == list(best)
    level = site_limits.alpha_a(site_data.load_board(ROOT), QL)
    for task, shots, lfr, failures, near, far in rows:
        assert int(shots.replace(",", "")) == suite["shots_per_basis"][task]
        assert float(lfr) == pytest.approx(100 * best[task]["lfr"])
        expected = 2 * suite["shots_per_basis"][task] * suite["shards"] * best[task]["lfr"]
        assert int(failures.replace(",", "")) == round(expected)
        for shown, r in ((near, 0.3), (far, 1.0)):
            assert float(shown) == pytest.approx(100 * site_limits.mde(expected, r, level, site_limits.record_rule.of("0.2.0")), abs=0.0501)


def test_the_chance_of_a_record_never_exceeds_one():
    assert all(site_limits.record_power(f, 1.0, 1.0, 0.0025, rule) <= 1 for rule in site_limits.record_rule.RULES for f in (*range(20, 400, 7), 658, 2_000))


def test_cards_and_task_pages_show_the_improvement_the_budget_can_detect(tmp_path):
    root = tree(tmp_path)
    build.build(tmp_path / "out", root=root)
    assert DETECT not in read(tmp_path, "index.html")  # no rate for the leader yet
    assert "unknown while the leader has no failure rate" in read(tmp_path, f"tasks/{QL}.html")
    (root / "freeze").mkdir()
    shutil.copy(ROOT / "freeze" / "main_run.json", root / "freeze" / "main_run.json")
    board = site_data.load_board(root)
    build.build(tmp_path / "out", root=root)
    small = "qldpc-memory.56-6-7"
    chip = "<span class='lvl draft'>draft</span>"
    for task in (QL, SURF):
        near, far = site_limits.limits(board, task)
        text = (f"{near:.2%} (r = 0.3) for a decoder that fails much like the leader, "
                f"{far:.2%} (r = 1) for one that fails very differently")
        assert f"{text}</dd>" in card(read(tmp_path, "index.html"), task)
        task_html = read(tmp_path, f"tasks/{task}.html")
        assert f"{text} {chip}</dd>" in task_html
        assert "Power at 5% / 10% cut" in task_html
        assert "37.5%" in task_html
    suite = json.loads((root / "suite" / "suite.json").read_text())
    suite["shards"] = 1
    suite["shots_per_basis"][small] = 600  # too few for any reduction up to 30%
    (root / "suite" / "suite.json").write_text(json.dumps(suite))
    build.build(tmp_path / "out", root=root)
    assert "<dd>none (r = 0.3) for a decoder that fails much like" in card(read(tmp_path, "index.html"), small)
    suite["shots_per_basis"][small] = 3_400  # 46 expected failures, where a normal approximation finds none
    (root / "suite" / "suite.json").write_text(json.dumps(suite))
    build.build(tmp_path / "out", root=root)
    assert "<dd>29.36% (r = 0.3) for a decoder that fails much like" in card(read(tmp_path, "index.html"), small) or \
        re.search(r"<dd>2[89]\.\d\d% \(r = 0\.3\) for a decoder that fails much like", card(read(tmp_path, "index.html"), small))


@pytest.mark.parametrize("rate, text", [
    (None, "-"), (0, "0%"), (0.0519, "5.19%"), (0.00359, "0.359%"), (0.00354, "0.354%"), (0.123456, "12.35%"),
    (0.01, "1.00%"), (0.0000123, "0.00123%"), (1.0, "100.00%")])
def test_an_lfr_is_a_percentage_with_at_least_three_digits(rate, text):
    assert site_pages.lfr_pct(rate) == text


def test_an_entry_that_claimed_no_record_says_so_instead_of_seeming_to_fail_the_test(tmp_path):
    root = tree(tmp_path)
    add_baseline(root, "baseline-bposd0", QL, 44)
    add_entry(root, "quiet", {QL: task_result(QL, pooled(20))}, extra_env={"stage_a": {QL: {"claimed": False, "p": 1.0}}})
    add_entry(root, "tried", {QL: task_result(QL, pooled(30))}, extra_env={"stage_a": {QL: {"claimed": True, "p": 0.4}}})
    add_entry(root, "older", {QL: task_result(QL, pooled(35))})  # its result does not say
    build.build(tmp_path / "out", root=root)
    rows = {sid: row for row in read(tmp_path, f"tasks/{QL}.html").split("<tr>")
            for sid in ("baseline-bposd0", "quiet", "tried", "older") if f"entries/{sid}.html'>{sid}</a></td>" in row}
    assert len(rows) == 4 and [s for s, row in rows.items() if "<span class=note>no record claimed</span>" in row] == ["quiet"]
    assert "was not put to the paired test" in read(tmp_path, f"tasks/{QL}.html")
    assert "was not put to the paired test" not in read(tmp_path, f"tasks/{SURF}.html")
    assert re.search(r"quiet</a>, which claimed no record: [\d,]+ shots, not put to the paired test</dd>", task_card(tmp_path, QL))
    why = "not a significant record: no record was claimed on this task, so the paired test was not run</dd>"
    assert why in read(tmp_path, "entries/quiet.html")
    for sid in ("tried", "older"):
        assert "<dd>not a significant record</dd>" in read(tmp_path, f"entries/{sid}.html")


def test_an_empty_instance_specific_regime_with_the_same_leader_is_one_line(tmp_path):
    root = tree(tmp_path)
    add_entry(root, "gen", {QL: task_result(QL, pooled(30))})
    build.build(tmp_path / "out", root=root)
    inst = read(tmp_path, f"tasks/{QL}.html").split("<div class=regime>instance-specific</div>")[1]
    assert inst.startswith("<p class=note>No instance-specific entries yet. The reigning record is the same as for "
                           "general entries: Relay-BP (baseline).</p>")
    assert "class=leader" not in inst and "<table" not in inst
    # With a leader of its own, the regime keeps its leader line.
    leaders = json.loads((root / "board" / "leaders.json").read_text())
    leaders["leaders"][f"{QL}|instance_specific"] = {"id": "other"}
    (root / "board" / "leaders.json").write_text(json.dumps(leaders))
    build.build(tmp_path / "out", root=root)
    inst = read(tmp_path, f"tasks/{QL}.html").split("<div class=regime>instance-specific</div>")[1]
    assert inst.startswith("<p class=leader>Reigning record: <b>other</b>")


def test_the_navigation_marks_the_page_it_is_on(tmp_path):
    root = tree(tmp_path)
    add_entry(root, "gen", {QL: task_result(QL, pooled(30))})
    build.build(tmp_path / "out", root=root)
    for page in ("index", "significant-records", "attempts", "rules", "faq", "references"):
        assert re.findall(r'<a href="([^"]+)" aria-current=page>', read(tmp_path, f"{page}.html")) == [f"{page}.html"]
    for page in ("404.html", f"tasks/{QL}.html", "entries/gen.html"):
        assert "aria-current" not in read(tmp_path, page)


def test_every_track_has_a_title(tmp_path):
    assert set(site_data.TRACK_TITLES) == set(site_data.TRACKS)
    build.build(tmp_path / "out", root=tree(tmp_path))
    assert "<h2>qLDPC memory</h2>" in read(tmp_path, "index.html")
    assert "<h2>Color-code memory</h2>" in read(tmp_path, "index.html")  # from suite version 0.2 (issue #278)
    assert "<dd>qLDPC memory (<code>qldpc-memory</code>)</dd>" in read(tmp_path, f"tasks/{QL}.html")


def test_the_detectable_improvement_pools_every_shard_of_a_claim(tmp_path):
    root = tree(tmp_path)
    (root / "freeze").mkdir()
    shutil.copy(ROOT / "freeze" / "main_run.json", root / "freeze" / "main_run.json")
    suite, found = json.loads((root / "suite" / "suite.json").read_text()), {}
    # Eight times the budget, so that one shard alone can detect a reduction too.
    for shards, factor in ((1, 8), (16, 8), (1, 128)):
        varied = dict(suite, shards=shards, shots_per_basis={t: n * factor for t, n in suite["shots_per_basis"].items()})
        (root / "suite" / "suite.json").write_text(json.dumps(varied))
        found[shards, factor] = site_limits.limits(site_data.load_board(root), QL)
    assert found[16, 8] == found[1, 128] and all(a < b for a, b in zip(found[16, 8], found[1, 8]))


def test_the_detectable_improvement_follows_the_budget_and_each_regimes_leader(tmp_path):
    root = tree(tmp_path)
    (root / "freeze").mkdir()
    shutil.copy(ROOT / "freeze" / "main_run.json", root / "freeze" / "main_run.json")
    before = site_limits.limits(site_data.load_board(root), QL)
    suite = json.loads((root / "suite" / "suite.json").read_text())
    suite["shots_per_basis"][QL] *= 16
    (root / "suite" / "suite.json").write_text(json.dumps(suite))
    after = site_limits.limits(site_data.load_board(root), QL)
    assert all(a < b for a, b in zip(after, before))
    add_entry(root, "tuned", {QL: task_result(QL, pooled(12))}, regime="instance_specific")
    leaders = json.loads((root / "board" / "leaders.json").read_text())
    leaders["leaders"][f"{QL}|instance_specific"] = {"id": "tuned"}
    (root / "board" / "leaders.json").write_text(json.dumps(leaders))
    build.build(tmp_path / "out", root=root)
    ql = card(read(tmp_path, "index.html"), QL)
    board, texts = site_data.load_board(root), []
    for regime, label in (("general", "general"), ("instance_specific", "instance-specific")):
        near, far = site_limits.limits(board, QL, regime)
        texts.append(f"{near:.2%} (r = 0.3) for a decoder that fails much like the leader, {far:.2%} (r = 1) for one")
        assert f"<dt>{DETECT}, {label}</dt><dd>{texts[-1]}" in ql
    assert texts[0] != texts[1]


def test_the_freeze_runs_figures_are_left_out_when_the_file_is_missing_or_malformed(tmp_path):
    root = tree(tmp_path)
    build.build(tmp_path / "out", root=root)
    assert "Best baseline" not in read(tmp_path, "index.html")
    (root / "freeze").mkdir()
    (root / "freeze" / "main_run.json").write_text('{"best_baseline": {"%s": {"baseline": "bposd0"}}}' % QL)
    build.build(tmp_path / "out", root=root)
    assert "Best baseline" not in read(tmp_path, "index.html")
    (root / "freeze" / "main_run.json").write_text("[1, 2]")
    build.build(tmp_path / "out", root=root)
    assert "Best baseline" not in read(tmp_path, "index.html")


def test_a_frozen_suite_drops_the_draft_chip_on_budgets(tmp_path):
    root = tree(tmp_path)
    suite = json.loads((root / "suite" / "suite.json").read_text())
    suite["frozen"] = True
    (root / "suite" / "suite.json").write_text(json.dumps(suite))
    build.build(tmp_path / "out", root=root)
    ql = card(read(tmp_path, "index.html"), QL)
    assert "<dt>Shots per basis</dt><dd>530</dd>" in ql and "<dt>Time cap</dt><dd>9,000 s (2.5 h)</dd>" in ql


def test_a_frozen_suite_drops_the_freeze_runs_best_baseline_row(tmp_path):
    root = tree(tmp_path)
    (root / "freeze").mkdir()
    shutil.copy(ROOT / "freeze" / "main_run.json", root / "freeze" / "main_run.json")
    suite = json.loads((root / "suite" / "suite.json").read_text())
    suite["frozen"] = True
    (root / "suite" / "suite.json").write_text(json.dumps(suite))
    build.build(tmp_path / "out", root=root)
    assert "Best baseline" not in read(tmp_path, "index.html")
    assert "Best baseline" not in read(tmp_path, f"tasks/{QL}.html")


def test_a_frozen_board_shows_the_leaders_freeze_rate_until_it_has_an_official_result(tmp_path):
    root = tree(tmp_path, frozen=True)
    (root / "freeze").mkdir()
    shutil.copy(ROOT / "freeze" / "main_run.json", root / "freeze" / "main_run.json")
    add_entry(root, "a1", {QL: task_result(QL, pooled(42))})

    def pages():
        build.build(tmp_path / "out", root=root)
        return card(read(tmp_path, "index.html"), QL), read(tmp_path, f"tasks/{QL}.html")

    home, page = pages()
    assert "Relay-BP (baseline)<br>LFR 2.21% in the confirm run, no official result yet</dd>" in home
    assert f"{NO_RESULT} &middot; LFR 2.21% in the <a href=" in page and "/actions/runs/51353778073'>confirm run</a>" in page
    [svg] = charts(page)
    assert set(_line_ys(svg)) == {_base_y(svg, "Relay-BP (freeze run)")}
    assert "starts at the initial reigning record, Relay-BP (baseline)," in page
    # Its own result takes over.
    add_baseline(root, "baseline-relaybp-v02", QL, 44)
    home, page = pages()
    assert "confirm run" not in home + page and "freeze run" not in charts(page)[0] and NO_RESULT not in page


def test_the_ledger_page_marks_a_rerun_that_uses_no_attempt(tmp_path):
    root = tree(tmp_path)
    rows = [{"submission_id": s, "authors": ["@a"], "claims": [QL], "task_version": "0.1.0"} for s in ("e1", "e2")]
    (root / "board" / "attempts.json").write_text(json.dumps({"attempts": [rows[0], dict(rows[1], uses_attempt=False)]}))
    build.build(tmp_path / "out", root=root)
    assert read(tmp_path, "attempts.html").count("uses no attempt") == 1


def test_a_bool_freeze_run_id_is_not_linked(tmp_path):
    root = tree(tmp_path)
    (root / "freeze").mkdir()
    run = json.loads((ROOT / "freeze" / "main_run.json").read_text())
    # A baseline without a run of its own comes from the main freeze run.
    run["best_baseline"][QL] = {"baseline": "bposd0", "lfr": 0.0479}
    (root / "freeze" / "main_run.json").write_text(json.dumps(run))
    build.build(tmp_path / "out", root=root)
    assert "/actions/runs/50594975794'>main freeze run</a>" in read(tmp_path, f"tasks/{QL}.html")
    run["run"] = True
    (root / "freeze" / "main_run.json").write_text(json.dumps(run))
    build.build(tmp_path / "out", root=root)
    task = read(tmp_path, f"tasks/{QL}.html")
    assert "BP+OSD-0, LFR 4.79% (main freeze run)" in task and "/actions/runs/" not in task


def _anchors(md):
    """GitHub's heading anchors in a Markdown file."""
    out = set()
    for line in md.splitlines():
        if line.startswith("#"):
            text = line.lstrip("#").strip().lower()
            out.add("".join(c for c in text if c.isalnum() or c in " -_").replace(" ", "-"))
    return out


def test_the_participate_block_links_each_step_to_submit_md(tmp_path):
    root = tree(tmp_path)
    build.build(tmp_path / "out", root=root)
    index = read(tmp_path, "index.html")
    block = index[index.index("<section class=participate>"):index.index("</section>")]
    links = re.findall(r"SUBMIT\.md#([a-z0-9-]+)", block)
    assert len(links) == 3 and set(links) <= _anchors((ROOT / "SUBMIT.md").read_text())
    assert "faq.html" in block
    assert "explains what that means for an entry" in block and "when submissions open" not in block


def test_the_faq_is_built_and_linked_from_every_page(tmp_path):
    root = tree(tmp_path)
    add_entry(root, "e1", {SURF: task_result(SURF, pooled(12))})
    build.build(tmp_path / "out", root=root)
    faq = read(tmp_path, "faq.html")
    assert faq.count("<details class=faq>") == len(site_pages.FAQ) and "What does DNF mean?" in faq
    for page, rel in (("index.html", ""), ("rules.html", ""), (f"tasks/{SURF}.html", "../"), ("entries/e1.html", "../")):
        assert f'<a href="{rel}faq.html">FAQ</a>' in read(tmp_path, page), page
    locs = [u.text for u in ET.fromstring(read(tmp_path, "sitemap.xml")).iter(
        "{http://www.sitemaps.org/schemas/sitemap/0.9}loc")]
    assert any(loc.endswith("/faq.html") for loc in locs)


EVIDENCE = re.compile(r"class='lvl evidence'[^>]*>([^<]*)<")


def test_a_recorded_evidence_level_is_shown_on_the_board_row_and_the_entry_page(tmp_path):
    root = tree(tmp_path)
    add_entry(root, "rec", {SURF: dict(task_result(SURF, pooled(12)), evidence_level="reproduced")}, record=[SURF])
    add_entry(root, "low", {QL: dict(task_result(QL, pooled(12)), evidence_level="structurally_valid")},
              extra_env={"valid_tasks": {QL: False}})
    add_entry(root, "dnf", {SURF: dict(task_result(SURF, pooled(12), dnf=True), evidence_level=None)})
    add_entry(root, "odd", {QL: dict(task_result(QL, pooled(12)), evidence_level="<b>best</b>")})
    build.build(tmp_path / "out", root=root)
    assert EVIDENCE.findall(read(tmp_path, f"tasks/{SURF}.html")) == ["reproduced"]
    assert EVIDENCE.findall(read(tmp_path, "entries/rec.html")) == ["reproduced"]
    assert EVIDENCE.findall(read(tmp_path, "entries/low.html")) == ["structurally valid"]
    assert EVIDENCE.findall(read(tmp_path, "entries/dnf.html")) == []
    odd = read(tmp_path, "entries/odd.html")
    assert EVIDENCE.findall(odd) == [] and "<b>best" not in odd
    assert ".lvl.evidence" in read(tmp_path, "style.css")


def old_envelope(passed=True, valid=True, record=False, shots=1000, pooled_shots=2000, dnf=False):
    r = task_result(SURF, pooled(12, shots=pooled_shots), dnf=dnf)
    r["stage_a"] = {"shots_per_basis": shots}
    return {"tasks": {SURF: r}, "checks": {"passed": passed}, "valid_tasks": {SURF: valid},
            "verdicts": {SURF: {"significant_record": record}}}


@pytest.mark.parametrize("kw, want", [
    ({"dnf": True, "valid": False}, None),
    ({"passed": False, "valid": False}, "structurally_valid"),
    ({"valid": False}, "correctness_checked"),
    ({"pooled_shots": 1998}, "correctness_checked"),
    ({}, "statistically_validated"),
    ({"record": True}, "reproduced"),
])
def test_an_envelope_without_evidence_levels_gets_them_derived(kw, want):
    assert site_data.evidence_level({"envelope": old_envelope(**kw)}, SURF) == want


def test_an_old_envelope_missing_a_field_the_rule_needs_shows_no_level():
    env = old_envelope()
    del env["checks"]
    assert site_data.evidence_level({"envelope": env}, SURF) is None
    env = old_envelope()
    del env["tasks"][SURF]["stage_a"]
    assert site_data.evidence_level({"envelope": env}, SURF) is None


def _with_fresh_pair_run(root, sid, run_env, run_url="https://example.org/r2"):
    p = root / "board" / "results" / f"{sid}.json"
    rec = json.loads(p.read_text())
    rec["fresh_seed_pair_runs"] = [{"run_url": run_url, "submission_commit": "cd" * 20, "valid": True,
                                    "arrays_archive": {"url": "https://example.org/a2.tar.gz", "sha256": "ab" * 32},
                                    "envelope": run_env}]
    p.write_text(json.dumps(rec))
    return rec


def test_a_fresh_seed_pair_run_is_shown_on_the_task_it_settled(tmp_path):
    # Run 1 wins SURF and owes QL a fresh seed pair; the fresh-pair run decodes QL alone and wins it.
    root = tree(tmp_path)
    add_entry(root, "fp", {SURF: dict(task_result(SURF, pooled(12)), evidence_level="reproduced"),
                           QL: dict(task_result(QL, pooled(30)), evidence_level="statistically_validated")},
              record=[SURF], extra_env={"fresh_seed_pair_tasks": [QL]})
    run_env = {"claim": {"claims": [QL]}, "tasks": {QL: dict(task_result(QL, pooled(20)), evidence_level="reproduced")},
               "valid_tasks": {QL: True}, "verdicts": {QL: {"significant_record": True, "reduction_pooled": 0.3},
                                                       SURF: {"significant_record": False}},
               "stage_a": {QL: {"claimed": True}, SURF: {"claimed": False}}, "fresh_seed_pair_tasks": []}
    rec = _with_fresh_pair_run(root, "fp", run_env)
    eff = site_data.effective_envelope(rec)
    assert eff["tasks"][SURF] == rec["envelope"]["tasks"][SURF] and eff["verdicts"][SURF]["significant_record"]
    assert eff["tasks"][QL]["claimant"]["pooled"]["failures"] == 20 and eff["verdicts"][QL]["significant_record"]
    assert eff["fresh_seed_pair_tasks"] == [] and eff["task_runs"] == {QL: "https://example.org/r2"}
    assert "task_runs" not in rec["envelope"]  # the record itself is never changed
    build.build(tmp_path / "out", root=root)
    page = read(tmp_path, "entries/fp.html")
    ql, surf = page.split(f">{QL}</a>", 1)[1], page.split(f">{SURF}</a>", 1)[1]
    assert ql.split("<h3>", 1)[0].count("https://example.org/r2") == 1 and "fresh-seed-pair run" in ql.split("<h3>")[0]
    assert "https://example.org/r2" not in surf.split("<h3>", 1)[0]
    assert "rescore --run 1" in page and "https://example.org/a2.tar.gz" in page
    assert EVIDENCE.findall(page) == ["reproduced", "reproduced"]
    assert "1.00%" in read(tmp_path, f"tasks/{QL}.html")  # 20 / 2000, from the fresh-pair run
    rows = {r["task"]: r for r in json.loads(read(tmp_path, "leaderboard.json"))["entries"]}
    assert rows[QL]["run_url"] == "https://example.org/r2" and rows[QL]["significant_record"] and rows[QL]["failures"] == 20
    assert rows[SURF]["run_url"] == "https://example.org/r" and rows[SURF]["significant_record"]
    assert "https://example.org/r2" in read(tmp_path, "leaderboard.csv")
    assert json.loads(read(tmp_path, "stats.json"))["significant_records"] == 2


def test_a_fresh_seed_pair_run_that_decoded_nothing_still_shows_its_outcome(tmp_path):
    root = tree(tmp_path)
    add_entry(root, "fp", {SURF: task_result(SURF, pooled(12)), QL: task_result(QL, pooled(30))},
              record=[SURF], extra_env={"fresh_seed_pair_tasks": [QL]})
    _with_fresh_pair_run(root, "fp", {"claim": {"claims": [QL]}, "tasks": {}, "valid_tasks": {},
                                      "verdicts": {QL: {"significant_record": False,
                                                        "reason": "the validity checks failed"}}})
    build.build(tmp_path / "out", root=root)
    page = read(tmp_path, "entries/fp.html")
    assert "No result from that run: the validity checks failed." in page and "https://example.org/r2" in page
    rows = {r["task"]: r for r in json.loads(read(tmp_path, "leaderboard.json"))["entries"]}
    assert set(rows) == {SURF} and rows[SURF]["significant_record"]
    assert "fp" in read(tmp_path, f"tasks/{SURF}.html") and "fp" not in read(tmp_path, f"tasks/{QL}.html")


# --- progress charts and entry notes ---

import site_charts  # noqa: E402
import site_render  # noqa: E402


def add_baseline(root, sid, task, failures):
    add_entry(root, sid, {task: task_result(task, pooled(failures))})
    path = root / "board" / "results" / f"{sid}.json"
    doc = json.loads(path.read_text())
    doc["baseline"] = True
    path.write_text(json.dumps(doc))


def charts(html_text):
    return re.findall(r"<svg class=chart.*?</svg>", html_text, re.S)


def test_task_pages_chart_the_reigning_record_per_regime_with_records_and_baseline_lines(tmp_path):
    root = tree(tmp_path)
    add_baseline(root, "baseline-bplsd0", QL, 40)
    add_baseline(root, "baseline-relaybp-v02", QL, 44)
    add_entry(root, "a1", {QL: task_result(QL, pooled(42))})
    add_entry(root, "a2", {QL: task_result(QL, pooled(30))}, record=(QL,))
    add_entry(root, "a3", {QL: task_result(QL, pooled(35))})
    add_entry(root, "z0", {QL: task_result(QL, pooled(0))}, regime="instance_specific")
    add_entry(root, "s1", {SURF: task_result(SURF, pooled(12))})
    build.build(tmp_path / "out", root=root)
    page = read(tmp_path, f"tasks/{QL}.html")
    general, specific = charts(page)
    assert general.count("<circle") == 3 and general.count('class="pt sig"') == 1
    assert "a2: LFR 1.5% &middot; significant record" in general
    assert general.count("<line class=base") == 2 and "BP+LSD-0" in general and "Relay-BP" in general
    assert 'aria-label="Reigning record pooled LFR on qldpc-memory.72-12-6, general, after each result: it starts ' \
        'at the initial reigning record and moves only at a significant record that is not a draft' in general
    assert "Best pooled LFR" not in page
    # The line starts at the initial leader, Relay-BP, though BP+LSD-0 has the lower LFR, and steps once, at a2's record.
    ys = _line_ys(general)
    assert ys[0] == _base_y(general, "Relay-BP") < _base_y(general, "BP+LSD-0")  # SVG y grows downwards
    assert len(set(ys)) == 2 and ys[-1] == _dot_y(general, "a2")
    assert specific.count("<circle") == 1 and "z0: LFR 0<" in specific and "text-anchor=end>0</text>" in specific
    assert "starts at the initial reigning record, Relay-BP (baseline), and moves only at a significant record that is " \
        "not a draft" in page
    # Each chart's key names only the marks it draws: the instance-specific one has no significant record.
    keys = re.findall(r"<ul class=chartkey>.*?</ul>", page)
    assert [re.findall(r"</svg>([^<]+)</li>", k) for k in keys] == [
        ["reigning record", "significant record", "entry", "pinned baseline"],
        ["reigning record", "entry", "pinned baseline"]]
    # A task with an entry but no baseline on the board falls back to the freeze run's draft baseline, if any.
    assert len(charts(read(tmp_path, f"tasks/{SURF}.html"))) == 1
    # Before any non-baseline entry is valid, there is no chart.
    assert charts(read(tmp_path, "tasks/qldpc-memory.56-6-7.html")) == []


def _line_ys(svg):
    d = re.search(r'class=run d="([^"]+)"', svg).group(1)
    return [float(y) for y in re.findall(r"[ML][\d.]+,([\d.]+)", d)]


def _base_y(svg, name):
    return float(re.search(rf"<line class=base x1=\d+ y1=([\d.]+) [^>]*><title>{re.escape(name)}:", svg).group(1))


def _dot_y(svg, sid):
    return float(re.search(rf'cy=([\d.]+) r=\d+><title>{sid}:', svg).group(1))


def test_a_draft_significant_record_does_not_move_the_line(tmp_path):
    root = tree(tmp_path)
    add_baseline(root, "baseline-relaybp-v02", QL, 44)
    add_entry(root, "draftrec", {QL: task_result(QL, pooled(30))}, record=[QL], extra_env={"label": "draft"})
    build.build(tmp_path / "out", root=root)
    [svg] = charts(read(tmp_path, f"tasks/{QL}.html"))
    assert set(_line_ys(svg)) == {_base_y(svg, "Relay-BP")}
    assert "draftrec: LFR 1.5% &middot; significant record (draft)" in svg and 'class="pt sig"' not in svg


def test_the_line_when_the_initial_leader_has_no_board_result(tmp_path):
    root = freeze_tree(tmp_path)
    add_baseline(root, "baseline-bplsd0", QL, 40)
    add_entry(root, "a1", {QL: task_result(QL, pooled(42))})
    add_entry(root, "a2", {QL: task_result(QL, pooled(30))}, record=[QL])

    def chart():
        build.build(tmp_path / "out", root=root)
        page = read(tmp_path, f"tasks/{QL}.html")
        return charts(page)[0], page

    # While the suite is a draft, the freeze run's rate stands in, with a dashed line of its own.
    svg, page = chart()
    ys = _line_ys(svg)
    assert ys[0] == _base_y(svg, "Relay-BP (draft)") and ys[-1] == _dot_y(svg, "a2")
    assert "starts at the initial reigning record, Relay-BP (baseline)," in page
    # Without that rate no other baseline takes its place: the line starts at the first record.
    (root / "freeze" / "main_run.json").unlink()
    svg, page = chart()
    assert set(_line_ys(svg)) == {_dot_y(svg, "a2")} and "BP+LSD-0" in svg and "(draft)" not in svg
    assert "the initial one, Relay-BP (baseline), has no valid result on the board," in page


def test_an_initial_baseline_is_not_said_to_have_beaten_the_instance_specific_leader(tmp_path):
    root = tree(tmp_path)
    add_baseline(root, "baseline-relaybp-v02", QL, 44)
    build.build(tmp_path / "out", root=root)
    page = read(tmp_path, f"tasks/{QL}.html")
    assert page.count("the best pinned baseline, provisional until freeze") == 1
    assert "also beat the instance-specific leader" not in page


def test_the_line_steps_only_at_significant_records_that_are_not_drafts():
    # a's lucky draw is under the start but not a record, and b's record is a draft: the line stays at the start.
    svg = site_charts.running_best_svg([("a", 0.01, False, False), ("b", 0.015, True, True), ("c", 0.005, False, False),
                                        ("d", 0.012, True, False)], [("base", 0.025), ("other", 0.03)], "x", 0.03)
    ys = _line_ys(svg)
    assert ys[0] == ys[1] and ys[1] < _dot_y(svg, "a")  # flat from the start past a
    assert ys[0] == _base_y(svg, "other") and set(ys) == {ys[0], _dot_y(svg, "d")}
    assert ys[-1] == _dot_y(svg, "d") and _dot_y(svg, "c") > ys[-1]  # c, lower still, does not move it
    assert svg.count("<circle") == 4 and "significant record (draft)" in svg
    # With no start and no record there is no line, only dots; with no start it begins at the first record.
    assert "class=run" not in site_charts.running_best_svg([("a", 0.01, False, False)], [], "x")
    ys = _line_ys(site_charts.running_best_svg([("a", 0.02, False, False), ("b", 0.01, True, False)], [], "x"))
    assert len(set(ys)) == 1
    assert site_charts.running_best_svg([], [("base", 0.1)], "x") == ""
    assert site_charts.running_best_svg([("a", float("nan"), False, False)], [], "x") == ""


def _tick_labels(svg):
    return re.findall(r"text-anchor=end>([^<]+)</text>", svg)[:-1]  # the last is the "result n" label


@pytest.mark.parametrize("lo, hi", [(-1.67, -1.37), (-1.62, -1.32), (-2.5, -2.2), (-1.0, -0.7), (-3.31, -3.0)])
def test_a_narrow_range_still_gets_at_least_two_ticks_inside_it(lo, hi):
    ticks = site_charts._ticks(lo, hi)
    assert len(ticks) >= 2 and all(lo <= math.log10(t) <= hi for t in ticks), ticks
    assert ticks == sorted(set(ticks))


def test_ticks_on_the_review_cases():
    # _ticks(-1.67, -1.37) had no round 1-2-5 tick at all: the finer set gives 0.03, the range's ends the rest.
    assert site_charts._ticks(-1.67, -1.37) == [0.022, 0.03, 0.042]
    assert site_charts._ticks(-4, 0) == [1e-4, 1e-3, 1e-2, 0.1, 1.0]
    assert len(site_charts._ticks(-9, 0)) <= 6
    # An entry at 0.030 against a single baseline at 0.032.
    assert len(_tick_labels(site_charts.running_best_svg([("a", 0.030, False, False)], [("base", 0.032)], "x"))) >= 2
    # The freeze run's best baselines, with a first entry 5% under each.
    for base in (0.0479, 0.0285, 0.0319, 0.0046):
        svg = site_charts.running_best_svg([("a", base * 0.95, False, False)], [("base", base)], "x")
        assert len(_tick_labels(svg)) >= 2, base


def _tick_rate(text):
    assert text.endswith("%"), text
    return float(text[:-1]) / 100


def _tick_heights(svg):
    """{label: height of its grid line}; each label is drawn 4 px below its line."""
    rows = re.findall(r"<line class=grid x1=\d+ y1=([\d.]+) [^>]*/><text x=\d+ y=([\d.]+) text-anchor=end>([^<]+)<", svg)
    assert all(abs(float(ty) - float(y) - 4) < 0.11 for y, ty, _ in rows)
    return {text: float(y) for y, _, text in rows}


def _px_per_decade(points):
    """The slope between the first and last of (rate, height), once every point is checked to lie on that line."""
    (r0, y0), *_, (r1, y1) = sorted(points)
    slope = (y0 - y1) / math.log10(r1 / r0)
    assert slope > 0 and all(abs(y0 - slope * math.log10(r / r0) - y) < 0.3 for r, y in points), points
    return slope


@pytest.mark.parametrize("lowest, base, below", [(0.0187, 0.0306, "1.5%"), (0.0234, 0.0364, "2%"),
                                                 (0.0311, 0.0519, "3%")])
def test_a_tick_below_the_lowest_rate_sits_at_its_own_height(lowest, base, below):
    record = site_charts.running_best_svg([("a", lowest, False, False)], [("base", base)], "x", base)
    time = site_charts.time_svg([("a", "general", 2, lowest), ("base", "baseline", 1, base)], "x")
    dot = float(re.search(r'<circle class="pt general" cx=[\d.]+ cy=([\d.]+) ', time).group(1))
    for svg, y in ((record, _dot_y(record, "a")), (time, dot)):
        ticks = _tick_heights(svg)
        assert ticks[below] > y + 3  # SVG y grows downwards
        _px_per_decade([(lowest, y)] + [(_tick_rate(t), h) for t, h in ticks.items()])


def test_a_zero_rate_sits_on_its_own_line_below_every_other():
    svg = site_charts.running_best_svg([("a", 0.015, False, False), ("z", 0.0, False, False)], [("base", 0.022)], "x")
    ticks = _tick_heights(svg)
    zero = ticks.pop("0")
    assert zero == _dot_y(svg, "z") and all(y < zero for y in ticks.values()) and _dot_y(svg, "a") < zero
    _px_per_decade([(0.015, _dot_y(svg, "a")), (0.022, _base_y(svg, "base"))]
                   + [(_tick_rate(t), y) for t, y in ticks.items()])


def test_baseline_labels_close_together_are_kept_apart():
    svg = site_charts.running_best_svg([("a", 0.003, False, False)], [("BP+OSD-0", 0.0046), ("BeliefMatching", 0.0047),
                                                                       ("Third", 0.00475)], "x")
    ys = sorted(float(y) for y in re.findall(r"<text class=basel x=[\d.]+ y=([\d.]+)>", svg))
    assert len(ys) == 3 and all(b - a >= site_charts.LABEL_GAP - 1e-6 for a, b in zip(ys, ys[1:]))
    assert site_charts._label_ys([100, 95, 110, 130]) == [107, 95, 119, 131]


def test_chart_labels_are_escaped():
    svg = site_charts.running_best_svg([("<script>alert(1)</script>", 0.1, False, False)],
                                       [("<img src=x onerror=alert(1)>", 0.2)], "<b>label</b>")
    assert "<script>" not in svg and "<img" not in svg and "<b>" not in svg
    assert "&lt;script&gt;" in svg and "&lt;img src=x" in svg


HOSTILE_NOTE = """# Method <script>alert(1)</script>

Plain **bold <i>x</i>** and `<code>` and <img src=x onerror=alert(1)>.
<!-- hidden --> <a href="javascript:alert(1)">raw link</a>

- [ok](https://example.org/a?b=1&c=2)
- [js](javascript:alert(1)) [JS](JaVaScRiPt:alert(1)) [data](data:text/html,<script>x</script>)
- [rel](../../etc/passwd) [proto](//evil.example/x) [quote](https://e.example/"onmouseover="x)
- ![img](https://evil.example/i.png) [**nested [x](https://e.example)**](https://e.example)
- bidi ‮evil‬ and a nul \x00 here

```
</pre><script>alert(2)</script>
```
"""


def test_a_hostile_note_renders_as_inert_text(tmp_path):
    root = tree(tmp_path)
    add_entry(root, "a1", {QL: task_result(QL, pooled(30))})
    (root / "notes").mkdir()
    (root / "notes" / "a1.md").write_text(HOSTILE_NOTE, encoding="utf-8")
    build.build(tmp_path / "out", root=root)
    page = read(tmp_path, "entries/a1.html")
    note = page.split("<div class=notebody>", 1)[1].split("</div></div>", 1)[0]
    for bad in ("<script", "<img", "<i>", "<!--", "<a href=\"javascript", "javascript:alert(1)\"",
                "href=\"data:", "href=\"../", "href=\"//", "onmouseover=\"", "‮", "\x00"):
        assert bad not in note, bad
    links = re.findall(r'<a href="([^"]*)"', note)
    assert links[0] == "https://example.org/a?b=1&amp;c=2" and all(u.startswith("https://") for u in links)
    assert note.count('rel="nofollow noopener noreferrer ugc"') == len(links)
    assert "<h3>Method &lt;script&gt;alert(1)&lt;/script&gt;</h3>" in note
    assert "<b>bold &lt;i&gt;x&lt;/i&gt;</b>" in note and "<code>&lt;code&gt;</code>" in note
    assert "[js](javascript:alert(1))" in note and "&lt;/pre&gt;&lt;script&gt;" in note
    # Image syntax stays literal text: no link to the picture.
    assert "![img](https://evil.example/i.png)" in note and "evil.example/i.png\"" not in note
    assert "notes/a1.md" in page and "not checked by the evaluator" in page


def test_notes_are_optional_and_only_regular_small_utf8_files_render(tmp_path):
    root = tree(tmp_path)
    for sid in ("plain", "none", "linked", "big", "latin", "dir"):
        add_entry(root, sid, {QL: task_result(QL, pooled(30))})
    notes = root / "notes"
    notes.mkdir()
    (notes / "plain.md").write_text("A **short** note.\n")
    secret = tmp_path / "secret.txt"
    secret.write_text("SECRET")
    (notes / "linked.md").symlink_to(secret)
    (notes / "big.md").write_text("x" * (site_data.MAX_NOTE_BYTES + 1))
    (notes / "latin.md").write_bytes("café".encode("latin-1"))
    (notes / "dir.md").mkdir()
    build.build(tmp_path / "out", root=root)
    assert "<p>A <b>short</b> note.</p>" in read(tmp_path, "entries/plain.html")
    for sid in ("none", "linked", "big", "latin", "dir"):
        page = read(tmp_path, f"entries/{sid}.html")
        assert "Notes from the authors" not in page and "SECRET" not in page, sid


def test_md_to_html_caps_headings_at_h5_strips_a_bom_and_keeps_images_and_unsupported_syntax_literal():
    assert site_render.md_to_html("# a\n## b\n### c\n#### d") == "<h3>a</h3>\n<h4>b</h4>\n<h5>c</h5>\n<h5>d</h5>"
    assert site_render.md_to_html("\ufeff# Title\n\ntext") == "<h3>Title</h3>\n<p>text</p>"
    assert site_render.md_to_html("see ![fig](https://e.example/f.png) and [x](https://e.example)") == \
        '<p>see ![fig](https://e.example/f.png) and <a href="https://e.example" rel="nofollow noopener noreferrer ugc">' \
        "x</a></p>"
    for md in ("~~~\ncode\n~~~", "1. one\n2. two", "[w](https://en.wikipedia.org/wiki/Foo_(bar))"):
        assert "<pre" not in (out := site_render.md_to_html(md)) and "<ol" not in out and "<a " not in out, md


def test_a_note_behind_a_symlinked_directory_is_not_shown(tmp_path):
    root = tree(tmp_path)
    for sid in ("a1", "a2"):
        add_entry(root, sid, {QL: task_result(QL, pooled(30))})
    elsewhere = tmp_path / "elsewhere"
    (elsewhere / "sub").mkdir(parents=True)
    (elsewhere / "a1.md").write_text("SECRET via notes/\n")
    (root / "notes").symlink_to(elsewhere)
    build.build(tmp_path / "out", root=root)
    assert "SECRET" not in read(tmp_path, "entries/a1.html")
    assert site_data.read_note(root, "a1") is None
    # A real notes/ directory is read; a symlinked directory below it, or an id that climbs out, is not.
    (root / "notes").unlink()
    (root / "notes").mkdir()
    (root / "notes" / "a2.md").write_text("fine\n")
    (root / "notes" / "sub").symlink_to(elsewhere / "sub")
    (elsewhere / "sub" / "x.md").write_text("SECRET\n")
    assert site_data.read_note(root, "a2") == "fine\n"
    assert site_data.read_note(root, "sub/x") is None
    assert site_data.read_note(root, "../elsewhere/a1") is None
    # The repository root itself may sit behind a symlink.
    (tmp_path / "root-link").symlink_to(root)
    assert site_data.read_note(tmp_path / "root-link", "a2") == "fine\n"


def test_md_to_html_links_only_to_absolute_web_urls():
    assert site_render.md_to_html("[a](https://x.example/p)") == \
        '<p><a href="https://x.example/p" rel="nofollow noopener noreferrer ugc">a</a></p>'
    for md in ("[a](mailto:x@y)", "[a](ftp://x)", "[a](/abs)", "[a](rel.md)", "[a](https:no-host)"):
        out = site_render.md_to_html(md)
        assert "<a " not in out and "[a](" in out, md


@pytest.mark.parametrize("md, html_out", [
    ("[**](https://e.com/a**)", '<p><a href="https://e.com/a**" rel="nofollow noopener noreferrer ugc">**</a></p>'),
    ("**a `b** c`", "<p>**a <code>b** c</code></p>"),
    ("**x** `**y**` [**z**](https://e.com/?a=1&b=2)",
     '<p><b>x</b> <code>**y**</code> <a href="https://e.com/?a=1&amp;b=2" rel="nofollow noopener noreferrer ugc"><b>z</b></a></p>'),
    ('[t](https://e.com/"onmouseover=x)', '<p><a href="https://e.com/&quot;onmouseover=x" rel="nofollow noopener noreferrer ugc">t</a></p>'),
    ("[t](javascript:alert(1))", "<p>[t](javascript:alert(1))</p>"),
])
def test_inline_markdown_is_well_nested(md, html_out):
    import site_render
    got = site_render.md_to_html(md)
    assert got == html_out
    stack = []
    for close, tag in re.findall(r"<(/?)([a-z]+)[^>]*>", got):
        if close:
            assert stack and stack.pop() == tag, got
        else:
            stack.append(tag)
    assert not stack


# --- decoding time, the preview card, fonts, the skip link and the challenges block ---

import hashlib  # noqa: E402
import struct  # noqa: E402

import site_fonts  # noqa: E402
import site_og_image  # noqa: E402


def timed(task, failures, wall, serial, **claimant):
    return task_result(task, pooled(failures), wall_seconds=wall,
                       cap_calibration={"predicted_serial_seconds": serial}, **claimant)


@pytest.mark.parametrize("wall, serial, want", [
    (300.0, 100.0, 3.0), (None, 100.0, None), (300.0, None, None), (300.0, 0, None), (float("nan"), 100.0, None),
    (300.0, "100", None), (300.0, True, None)])
def test_time_is_a_multiple_of_serial_bplsd0_from_the_same_job(wall, serial, want):
    assert site_data.time_multiple(timed(QL, 12, wall, serial)) == want
    older = task_result(QL, pooled(12), wall_seconds=wall)  # an older result keeps the calibration on the task
    older["stage_a"] = {"cap_calibration": {"predicted_serial_seconds": serial}}
    assert site_data.time_multiple(older) == want


def test_the_multiple_of_a_sharded_task_covers_every_shard(tmp_path):
    jobs = [{"wall_seconds": w, "cap_calibration": {"predicted_serial_seconds": s}} for w, s in ((100.0, 100.0), (500.0, 200.0))]
    sharded = timed(QL, 12, 500.0, 200.0, shards=jobs)  # the top level is the shard closest to its cap
    assert site_data.time_multiple(sharded) == 2.0
    root = tree(tmp_path)
    add_entry(root, "sharded", {QL: sharded})
    build.build(tmp_path / "out", root=root)
    assert "2.00&times;<br><span class=note>500 s <wbr>(one shard)</span>" in read(tmp_path, f"tasks/{QL}.html")
    jobs[0]["wall_seconds"] = None
    assert site_data.time_multiple(sharded) is None


def test_time_multiple_without_a_calibration_or_a_result():
    assert site_data.time_multiple(None) is None and site_data.time_multiple({}) is None
    assert site_data.time_multiple(task_result(QL, pooled(12))) is None


def test_the_multiple_is_in_the_table_the_entry_page_and_the_exports(tmp_path):
    root = tree(tmp_path)
    add_entry(root, "timed", {QL: timed(QL, 12, 1500.0, 750.0)})
    add_entry(root, "untimed", {QL: task_result(QL, pooled(13))})
    build.build(tmp_path / "out", root=root)
    page = read(tmp_path, f"tasks/{QL}.html")
    assert "2.00&times;<br><span class=note>1,500 s</span></td>" in page
    assert "<td data-label='Time' class=num>30 s</td>" in page
    assert "1,500 s, measured by the evaluator; 2.00&times; serial BP+LSD-0 in the same job</dd>" \
        in read(tmp_path, "entries/timed.html")
    rows = {r["submission_id"]: r for r in json.loads(read(tmp_path, "leaderboard.json"))["entries"]}
    assert rows["timed"]["time_vs_serial_bplsd0"] == 2.0 and rows["untimed"]["time_vs_serial_bplsd0"] is None


def test_a_dnf_exports_no_time_multiple(tmp_path):
    root = tree(tmp_path)
    add_entry(root, "crashed", {QL: timed(QL, 12, 4.0, 750.0, dnf=True)})
    build.build(tmp_path / "out", root=root)
    row = next(r for r in json.loads(read(tmp_path, "leaderboard.json"))["entries"] if r["submission_id"] == "crashed")
    assert row["dnf"] and row["wall_seconds"] == 4.0 and row["time_vs_serial_bplsd0"] is None


def test_task_pages_chart_lfr_against_time_for_the_valid_timed_entries(tmp_path):
    root = tree(tmp_path)
    add_entry(root, "gen", {QL: timed(QL, 12, 200.0, 100.0)})
    add_entry(root, "inst", {QL: timed(QL, 10, 400.0, 100.0)}, regime="instance_specific")
    add_entry(root, "untimed", {QL: task_result(QL, pooled(13))})
    add_entry(root, "bad", {QL: timed(QL, 5, 100.0, 100.0)}, extra_env={"valid_tasks": {QL: False}})
    add_entry(root, "baseline-bplsd0", {QL: timed(QL, 40, 100.0, 100.0)})
    path = root / "board" / "results" / "baseline-bplsd0.json"
    path.write_text(json.dumps({**json.loads(path.read_text()), "baseline": True}))
    build.build(tmp_path / "out", root=root)
    page = read(tmp_path, f"tasks/{QL}.html")
    section = page[page.index("<h2>Accuracy against decoding time</h2>"):]
    assert "Reported, not ranked." in section
    svg, = charts(section)
    assert svg.count("<circle") == 3 and "untimed" not in svg and "bad:" not in svg
    for kind, title in (("general", "gen: LFR 0.6%, 2&times;"), ("instance_specific", "inst: LFR 0.5%, 4&times;"),
                        ("baseline", "BP+LSD-0: LFR 2%, 1&times;")):
        assert re.search(rf'<circle class="pt {kind}"[^>]*><title>{re.escape(title)} serial BP', svg), title
        assert f".pt.{kind}" in read(tmp_path, "style.css") or kind == "general"
    assert "Accuracy against decoding time" not in read(tmp_path, f"tasks/{SURF}.html")


def test_the_time_chart_places_dots_by_time_and_rate_and_escapes_names():
    svg = site_charts.time_svg([("<b>", "general", 0.001, 0.02), ("slow", "general", 9.5, 0.0)], "x")
    dots = [tuple(map(float, d)) for d in re.findall(r"<circle[^>]*cx=([\d.]+) cy=([\d.]+)", svg)]
    assert dots[0][0] < dots[1][0] and dots[0][1] < dots[1][1]  # slower is right, a lower LFR is lower down
    assert all(site_charts.PAD_L <= x <= site_charts.WIDTH for x, _ in dots)
    assert "<b>" not in svg and "&lt;b&gt;" in svg and "text-anchor=end>0</text>" in svg
    assert site_charts.time_svg([], "x") == "" and site_charts.time_svg([("a", "general", 0, 0.1)], "x") == ""


def test_names_on_the_time_chart_never_overlap():
    points = [("BP+LSD-0", "baseline", 1.0, 0.0047), ("BP+OSD-0", "baseline", 1.01, 0.0046),
              ("BeliefMatching", "baseline", 0.2, 0.0042), ("near-the-cap-with-a-long-name", "general", 9.8, 0.0046)]
    svg = site_charts.time_svg(points, "x")
    boxes = []
    for name, *_ in points:
        x, y, end = re.search(rf"<text x=([\d.]+) y=([\d.]+)( text-anchor=end)?>{re.escape(name[:28])}</text>", svg).groups()
        width = site_charts.CHAR_W * len(name[:28])
        boxes.append((float(x) - (width if end else 0), float(x) + (0 if end else width), float(y)))
    assert all(a >= 0 and b <= site_charts.WIDTH for a, b, _ in boxes)
    for i, (a, b, y) in enumerate(boxes):
        assert all(b <= c or d <= a or abs(y - z) >= site_charts.LABEL_GAP - 0.2 for c, d, z in boxes[:i])


def test_a_crowded_time_chart_names_only_the_dots_no_other_beats():
    points = [(f"e{i}", "general", 1 + i / 10, 0.02) for i in range(12)] + [("best", "general", 5, 0.01)]
    svg = site_charts.time_svg(points, "x")
    assert svg.count("<circle") == 13
    assert ">e0</text>" in svg and ">best</text>" in svg and ">e5</text>" not in svg


PAGES = ("index.html", "rules.html", "faq.html", "glossary.html", "references.html", "attempts.html", "significant-records.html",
         "compare.html", "404.html", f"tasks/{SURF}.html", "entries/e1.html")


def test_every_page_has_a_skip_link_the_preview_card_and_the_three_challenges(tmp_path):
    root = tree(tmp_path)
    add_entry(root, "e1", {SURF: task_result(SURF, pooled(12))})
    build.build(tmp_path / "out", root=root)
    for page in PAGES:
        text = read(tmp_path, page)
        first = re.search(r"<a [^>]*>[^<]*", text[text.index("<body>"):]).group(0)
        assert first == '<a class=skip href="#main">Skip to content', page
        assert text.count("id=main") == 1 and "<main class=wrap id=main tabindex=-1>" in text, page
        assert f'<meta property=og:image content="{site_render.SITE_URL}/og-image.png">' in text, page
        assert "twitter:card content=summary_large_image" in text, page
        block = text[text.index("<nav class=challenges"):].split("</nav>")[0]
        assert re.findall(r'href="([^"]+)"', block) == [
            "https://qecchallenge.com/", "https://unitaryfoundation.github.io/decoder-challenge/",
            "https://unitaryfoundation.github.io/synthesis-challenge/"], page


def test_the_preview_card_is_a_1200_by_630_png(tmp_path):
    build.build(tmp_path / "out", root=tree(tmp_path))
    png = (tmp_path / "out" / "og-image.png").read_bytes()
    assert png[:8] == b"\x89PNG\r\n\x1a\n" and struct.unpack(">II", png[16:24]) == (1200, 630)
    assert len(png) < 1_000_000
    assert site_og_image.og_image_png.__wrapped__() == png  # the same bytes in every build
    with pytest.raises(ValueError, match="not supported"):
        site_og_image._contours("M0 0C1 1 2 2 3 3Z")


def test_the_preview_card_fills_shapes_exactly_and_by_the_nonzero_rule():
    def pixels(contours):
        rows = [bytearray(bytes(site_og_image.WHITE) * site_og_image.WIDTH) for _ in range(site_og_image.HEIGHT)]
        site_og_image._fill(rows, contours, (0, 0, 0))
        return lambda x, y: rows[y][3 * x]

    def square(a, b, turn=1):
        return [(a, a), (b, a), (b, b), (a, b)][::turn]

    at = pixels([square(2, 10), square(4, 8, -1)])  # turned the other way, the inner square is a hole
    assert (at(1, 5), at(2, 5), at(3, 5), at(5, 5), at(9, 9), at(10, 5)) == (255, 0, 0, 255, 0, 255)
    at = pixels([square(2, 10), square(4, 8)])  # turned the same way, it is an overlap and stays filled
    assert at(5, 5) == 0
    assert pixels([square(2.5, 10)])(2, 5) in (127, 128)  # half a pixel is half covered


def test_no_page_asks_another_server_for_fonts_and_a_plain_build_needs_no_network(tmp_path, monkeypatch):
    monkeypatch.setattr(site_fonts.urllib.request, "urlopen", lambda *a, **k: pytest.fail("network"))
    build.build(tmp_path / "out", root=tree(tmp_path))
    assert "@font-face" not in read(tmp_path, "style.css") and not (tmp_path / "out" / "fonts").exists()
    for path in (tmp_path / "out").rglob("*.html"):
        text = path.read_text()
        assert "googleapis" not in text and "gstatic" not in text and "preconnect" not in text, path
        assert all(href.endswith("style.css") for href in re.findall(r'rel=stylesheet href="([^"]+)"', text)), path


def test_the_deploy_serves_the_pinned_fonts(tmp_path, monkeypatch):
    assert "--fonts" in (ROOT / ".github" / "workflows" / "site.yml").read_text()
    files = {path: f"font {name}".encode() for name, _, _, _, path, _ in site_fonts.FONTS}
    monkeypatch.setattr(site_fonts, "FONTS", tuple(
        (*f[:5], hashlib.sha256(files[f[4]]).hexdigest()) for f in site_fonts.FONTS))
    site_fonts.write_fonts(tmp_path, lambda url: files[url.removeprefix("https://fonts.gstatic.com/s/")])
    css = site_fonts.font_css()
    urls = re.findall(r"url\(([^)]+)\)", css)
    assert len(urls) == len(files) and all((tmp_path / u).is_file() for u in urls)
    for family in ("Manrope", "Space Grotesk", "Space Mono"):
        assert f"font-family:'{family}'" in css
    licence = (tmp_path / "fonts" / "OFL.txt").read_text()
    assert "SIL OPEN FONT LICENSE Version 1.1" in licence
    for family in ("Manrope", "Space Grotesk", "Space Mono"):
        assert re.search(rf"^Copyright \d{{4}} The {family} Project Authors", licence, re.M), family
    with pytest.raises(SystemExit, match="does not match"):
        site_fonts.write_fonts(tmp_path, lambda url: b"something else")


@pytest.mark.parametrize("error", [OSError("reset"), http.client.IncompleteRead(b"half")])
def test_a_font_download_is_retried_when_it_fails_or_is_cut_short(monkeypatch, error):
    tries = []

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            tries.append(1)
            if len(tries) < 3:
                raise error
            return b"font"

    monkeypatch.setattr(site_fonts.urllib.request, "urlopen", lambda *a, **k: Response())
    monkeypatch.setattr(site_fonts.time, "sleep", lambda s: None)
    assert site_fonts._download("https://example.org/font") == b"font" and len(tries) == 3


def _commit_all(root, when):
    env = dict(os.environ, GIT_COMMITTER_DATE=when, GIT_AUTHOR_DATE=when)
    ident = ["-c", "user.name=t", "-c", "user.email=t@example.org", "-c", "commit.gpgsign=false"]
    subprocess.run(["git", "-C", str(root), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(root), *ident, "commit", "-qm", "x"], check=True, env=env)


def _lastmods(tmp_path):
    ns = "{http://www.sitemaps.org/schemas/sitemap/0.9}"
    return {u.findtext(ns + "loc").removeprefix(site_render.SITE_URL + "/"): u.findtext(ns + "lastmod")
            for u in ET.fromstring(read(tmp_path, "sitemap.xml"))}


def _dataset(page):
    return json.loads(re.search(r'<script type="application/ld\+json">(.*?)</script>', page, re.S)[1])


def test_the_board_dates_its_results_by_the_day_they_last_changed_on_main(tmp_path):
    root = tree(tmp_path)
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    add_entry(root, "e1", {SURF: task_result(SURF, pooled(12))})
    _commit_all(root, "2027-01-01T12:00:00+00:00")
    add_entry(root, "e2", {QL: task_result(QL, pooled(12))})
    _commit_all(root, "2027-01-02T23:30:00-05:00")  # the 3rd in UTC
    add_entry(root, "e1", {SURF: task_result(SURF, pooled(13))})  # a rerun
    _commit_all(root, "2027-01-05T12:00:00+00:00")
    (root / "board" / "leaders.json").write_text((root / "board" / "leaders.json").read_text() + "\n")
    _commit_all(root, "2027-02-01T12:00:00+00:00")  # no result
    build.build(tmp_path / "out", root=root)
    index = read(tmp_path, "index.html")
    assert "Latest result added on <time datetime=2027-01-05>2027-01-05</time>." in index
    assert _dataset(index)["dateModified"] == "2027-01-05"
    mods = _lastmods(tmp_path)
    assert mods["index.html"] == mods["entries/e1.html"] == mods[f"tasks/{SURF}.html"] == "2027-01-05"
    assert mods["entries/e2.html"] == mods[f"tasks/{QL}.html"] == "2027-01-03"
    assert mods["rules.html"] is None and mods["faq.html"] is None


def test_without_a_git_history_no_date_is_claimed(tmp_path):
    root = tree(tmp_path)
    add_entry(root, "e1", {SURF: task_result(SURF, pooled(12))})
    build.build(tmp_path / "out", root=root)
    index = read(tmp_path, "index.html")
    assert "Latest result" not in index and "dateModified" not in _dataset(index)
    assert set(_lastmods(tmp_path).values()) == {None}
    assert "year =" not in read(tmp_path, "entries/e1.html")


def test_the_dataset_description_names_the_exports_that_exist(tmp_path):
    build.build(tmp_path / "out", root=tree(tmp_path))
    data = _dataset(read(tmp_path, "index.html"))
    assert data["@type"] == "Dataset" and data["version"] == json.loads((ROOT / 'suite' / 'suite.json').read_text())["version"]
    assert 50 <= len(data["description"]) <= 5000
    for d in data["distribution"]:
        assert (tmp_path / "out" / d["contentUrl"].removeprefix(site_render.SITE_URL + "/")).exists()


def test_a_task_links_its_code_on_the_qec_challenge_unless_its_circuit_is_generated(tmp_path):
    root = tree(tmp_path)
    link = "<a href='https://qecchallenge.com/codes/72-12-6.html'>[[72,12,6]]</a>"
    build.build(tmp_path / "out", root=root)
    assert link in read(tmp_path, f"tasks/{QL}.html")
    suite = json.loads((root / "suite" / "suite.json").read_text())
    for t in suite["tasks"]:
        if t["code"] == "72-12-6":
            t["source"] = {"generator": "color_code:x"}
    (root / "suite" / "suite.json").write_text(json.dumps(suite))
    build.build(tmp_path / "out", root=root)
    page = read(tmp_path, f"tasks/{QL}.html")
    assert "<dt>Code</dt><dd>[[72,12,6]]</dd>" in page and "qecchallenge.com/codes" not in page


def test_an_entry_can_be_cited_and_its_authors_cannot_break_the_bibtex(tmp_path):
    root = tree(tmp_path, frozen=True)
    add_entry(root, "e1", {SURF: task_result(SURF, pooled(12))},
              authors=("@a-b", "@c", "}, title = {\\input{x}</code><script>"))
    add_entry(root, "e2", {SURF: task_result(SURF, pooled(12))}, extra_env={"label": "draft"})
    build.build(tmp_path / "out", root=root)

    def cite(sid):
        return html.unescape(re.search(r"<pre><code>(@misc.*?)</code></pre>", read(tmp_path, f"entries/{sid}.html"), re.S)[1])

    bib = cite("e1")
    assert "author = {{a-b} and {c} and {, title  inputxcodescript}}" in bib
    assert bib.count("{") == bib.count("}") and "\\" not in bib and bib.count("title = ") == 1
    assert f"url = {{{site_render.SITE_URL}/entries/e1.html}}" in bib
    assert "note = {Official result" in bib and "note = {Draft result" in cite("e2")


def css_rule(css, selector, start=0):
    """The declarations of the first rule for exactly this selector, from ``start`` on."""
    found = re.compile(r"(?:^|[}\n])" + re.escape(selector) + r"\{([^}]*)\}").search(css, start)
    assert found, selector
    return found.group(1)


def test_the_board_table_names_its_scroller_and_drops_no_figure(tmp_path):
    root = tree(tmp_path)
    add_entry(root, "e1", {QL: task_result(QL, pooled(12))})
    build.build(tmp_path / "out", root=root)
    page = read(tmp_path, f"tasks/{QL}.html")
    assert "<div class=boardwrap tabindex=0 role=region aria-label='General entries'>" in page
    head = page[page.index("<thead>"):page.index("</thead>")]
    assert head.count("</th>") == len(site_pages.BOARD_COLS)
    for column in ("Block LFR<br>95% interval", "Failures / shots", "Per basis", "Time", "Peak MB", "Authors"):
        assert f">{column}</th>" in head
    row = page[page.index("<td data-label='Entry'>"):].split("</tr>")[0]
    po = pooled(12)
    assert (f"<td data-label='Block LFR, 95% interval' class=num>{site_pages.lfr_pct(po['lfr'])}<br>"
            f"<span class=note>{site_pages.interval(po)}</span></td>") in row
    assert f"{po['failures']:,} / <wbr>{po['shots']:,}</td>" in row
    for table in re.findall(r"<div class=boardwrap[^>]*>", read(tmp_path, "index.html")):
        assert "tabindex=0" in table and re.search(r"aria-label='[^']+'", table)


def test_the_styles_that_keep_text_inside_its_box():
    css = site_assets.BOARD_CSS
    wide, narrow = css.split("@media(max-width:820px){", 1)
    assert "minmax(0,1fr)" in css_rule(wide, "dl.facts")
    assert "grid-template-columns:minmax(0,1fr)" in css_rule(wide, ".taskcard dl.facts")  # at every width
    assert "overflow-wrap:anywhere" in css_rule(wide, "code") and "overflow-wrap:anywhere" in css_rule(wide, "dl.facts dd")
    assert "break-all" not in css
    # On a phone each cell is a line of its own, with its label floated to the left of the value.
    assert "flex:0 0 100%" in css_rule(narrow, "table.board td")
    assert "float:left" in css_rule(narrow, "table.board td::before")
    # The shared look gives code a light background, which would hide the hero's light text.
    hero = css_rule(wide, "header.hero code")
    assert "color:inherit" in hero and "background:rgba(255,255,255,.14)" in hero


def test_the_logo_is_valid_svg_and_drawn_once():
    root = ET.fromstring(site_assets.FAVICON)
    lit = [e for e in root.iter("{http://www.w3.org/2000/svg}g") if e.get("fill") == site_assets.HILITE]
    assert [(int(c.get("cx")), int(c.get("cy"))) for g in lit for c in g] == list(site_assets.MARK_EVENTS)
    # The path joins the two events, and every point of the 3 x 3 grid is on it, an event or a quiet check.
    assert (site_assets.MARK_PATH[0], site_assets.MARK_PATH[-1]) == site_assets.MARK_EVENTS
    assert {*site_assets.MARK_PATH, *site_assets.MARK_QUIET} == {(x, y) for x in (16, 32, 48) for y in (16, 32, 48)}


def test_the_desktop_table_styles_are_written_once():
    css = site_assets.CSS + site_assets.BOARD_CSS
    wide = re.sub(r"@media[^{]*\{(?:[^{}]*\{[^{}]*\})*\s*\}", "", css)
    for selector in ("table.board", "table.board th", "table.board td.num"):
        assert len(re.findall(r"(?:^|[}\n])" + re.escape(selector) + r"\{", wide)) == 1, selector


def test_every_class_in_the_stylesheet_is_used_by_the_site():
    css = re.sub(r"/\*.*?\*/", "", site_assets.CSS + site_assets.BOARD_CSS, flags=re.S)
    selectors = re.findall(r"([^{}]+)\{", css)
    classes = {c for s in selectors for c in re.findall(r"\.([A-Za-z][\w-]*)", s)}
    source = "\n".join(p.read_text() for p in (ROOT / "site").glob("*.py") if p.name != "site_assets.py")
    # The logo and the hero's lines are drawn in site_assets.py itself.
    unused = {c for c in classes - {"uflogo", "heroflow"} if not re.search(rf"(?<![\w-]){re.escape(c)}(?![\w-])", source)}
    assert unused == set() and "facts" in classes


def test_the_board_styles_take_their_greys_from_the_shared_variables():
    defined = set(re.findall(r"(--[a-z]+):", site_assets.CSS))
    used = set(re.findall(r"var\((--[a-z]+)", site_assets.CSS + site_assets.BOARD_CSS))
    assert used <= defined
    # A grey has the same digit, or pair of digits, in all three channels.
    assert not re.search(r"#(?:([0-9a-e])\1\1|([0-9a-f]{2})(?<!ff)\2\2)\b", site_assets.BOARD_CSS.replace(site_assets.DARK, ""))


def stat_cards(index):
    return {name: (value, re.sub(r"<[^>]+>", "", sub)) for value, name, sub in re.findall(
        r"<div class=stat-card><div class=v>([^<]*)</div><div class=l>([^<]*)</div><div class=sub>(.*?)</div></div>", index)}


def test_the_home_page_sums_the_board_up_in_four_figures(tmp_path):
    root = tree(tmp_path, frozen=True)
    version = json.loads((root / "suite" / "suite.json").read_text())["version"]
    build.build(tmp_path / "out", root=root)
    cards = stat_cards(read(tmp_path, "index.html"))
    assert cards["official results"] == ("0", "0 submitted, 0 pinned baselines")
    assert cards["significant records"] == ("0", "the pinned baselines still lead")
    assert cards["suite version"] == (version, "frozen (changelog)")
    add_baseline(root, "baseline-bplsd0", QL, 40)
    add_entry(root, "a1", {QL: task_result(QL, pooled(30)), SURF: task_result(SURF, pooled(5))}, record=[QL])
    add_entry(root, "a2", {QL: task_result(QL, pooled(30))}, record=[QL], extra_env={"label": "draft"})
    build.build(tmp_path / "out", root=root)
    index = read(tmp_path, "index.html")
    cards, stats = stat_cards(index), json.loads(read(tmp_path, "stats.json"))
    assert cards["official results"] == ("3", "2 submitted, 1 pinned baseline, 1 of them draft")
    assert cards["significant records"] == ("2", "every record, 1 of them draft")
    assert stats["significant_records"] == 2
    tasks = site_data.categories.tasks_of(site_data.load_board(root)["tasks"])
    assert cards["codes"][0] == str(len(tasks))
    assert index.index("</header>") < index.index("class=statsbar") < index.index("<section class=participate>")


def test_the_three_steps_are_numbered_cards(tmp_path):
    build.build(tmp_path / "out", root=tree(tmp_path))
    index = read(tmp_path, "index.html")
    block = index[index.index("<section class=participate>"):index.index("</section>")]
    assert re.findall(r"<li class=card><span class=n aria-hidden=true>(\d)</span><h3>([^<]+)</h3>", block) == [
        ("1", "Write a decoder"), ("2", "Test it locally"), ("3", "Open a pull request")]


def test_a_task_card_shows_the_headline_figures_and_folds_the_rest(tmp_path):
    build.build(tmp_path / "out", root=tree(tmp_path))
    top, details = card(read(tmp_path, "index.html"), QL).split("<details class=more><summary>Task details</summary>")
    assert re.findall(r"<dt>([^<]+)</dt>", top) == [
        "Leader, both regimes", "Best LFR on the board", "Valid entries", "Significant records"]
    assert {"Role", "Code", "Shots per basis", "Shards", "Time cap"} <= set(re.findall(r"<dt>([^<]+)</dt>", details))


def test_an_entrys_facts_are_grouped_into_cards(tmp_path):
    root = tree(tmp_path)
    r = task_result(SURF, pooled(12), self_reported={"x_decode_seconds": 1234.5, "<i>beam</i>": 4.0})
    add_entry(root, "e1", {SURF: r}, extra_env={"stage_a": {SURF: {"claimed": True, "p": 0.4}}})
    build.build(tmp_path / "out", root=root)
    page = read(tmp_path, "entries/e1.html")
    cards = dict(re.findall(r"<section class=factcard><h4>([^<]+)</h4>(.*?)</section>", page, re.S))
    assert list(cards) == ["Accuracy", "Cost", "Significance test", "Derived"]
    for title, facts in (("Accuracy", ("Block LFR", "Per basis", "Reigning record, same shots")),
                         ("Cost", ("Wall-clock", "Time cap", "Runner CPU", "Peak memory", "Self-reported")),
                         ("Significance test", ("Seed A, paired", "Verdict")), ("Derived", ("&epsilon;<sub>r</sub>", "Quop proxy (k/&epsilon;<sub>r</sub>)"))):
        assert all(f"<dt>{f}</dt>" in cards[title] for f in facts), title
    assert "<dt>X decode</dt><dd>1,234 s</dd>" in cards["Cost"] and "<dt>&lt;i&gt;beam&lt;/i&gt;</dt><dd>4</dd>" in cards["Cost"]


@pytest.mark.parametrize("value, text", [
    (None, "-"), ({}, "-"), ("<b>", "&quot;&lt;b&gt;&quot;"),
    ({"a": True, "b": [1, "<"], "c": "<x>"}, "<dl class=kv><dt>A</dt><dd>true</dd><dt>B</dt><dd>[1, &quot;&lt;&quot;]</dd>"
                                               "<dt>C</dt><dd>&lt;x&gt;</dd></dl>")])
def test_self_reported_figures_of_any_shape_are_escaped(value, text):
    assert site_pages.self_reported_rows(value) == text


def crumbs(page):
    trail = re.search(r'<nav class=crumbs aria-label="Breadcrumb"><ol role=list>(.*?)</ol></nav>', page)
    return trail and re.findall(r'<li>(?:<a href="([^"]*)">)?([^<]*)', trail[1])


def test_every_page_but_the_board_has_breadcrumbs_and_a_lower_hero(tmp_path):
    root = tree(tmp_path)
    add_entry(root, "e1", {SURF: task_result(SURF, pooled(12))})
    build.build(tmp_path / "out", root=root)
    index = read(tmp_path, "index.html")
    assert crumbs(index) is None and "<header class=hero>" in index
    assert crumbs(read(tmp_path, f"tasks/{QL}.html"))[:2] == [
        ("../index.html", "Board"), ("../index.html#qldpc-memory", "qLDPC memory")]
    assert crumbs(read(tmp_path, f"tasks/{QL}.html"))[2][1].startswith("[[72,12,6]] at p = ")
    assert "<section class=track id=qldpc-memory>" in index
    assert crumbs(read(tmp_path, "entries/e1.html")) == [("../index.html", "Board"), ("", "e1")]
    for page in ("rules.html", "faq.html", "glossary.html", "references.html", "attempts.html", "significant-records.html",
                 "compare.html"):
        text = read(tmp_path, page)
        assert crumbs(text)[0] == ("index.html", "Board") and len(crumbs(text)) == 2, page
        assert '<header class="hero compact">' in text, page
    assert crumbs(read(tmp_path, "404.html"))[0][0].startswith("https://")


def test_every_faq_answer_has_a_topic_and_an_id_a_link_can_open(tmp_path):
    assert {q for q, _ in site_pages.FAQ} <= set(site_pages.FAQ_PLACES)
    ids = [i for _, i in site_pages.FAQ_PLACES.values()]
    assert len(set(ids) | set(site_pages.FAQ_TOPICS)) == len(ids) + len(site_pages.FAQ_TOPICS)
    build.build(tmp_path / "out", root=tree(tmp_path))
    page = read(tmp_path, "faq.html")
    assert re.findall(r"<h2 id=(\w+)>", page) == ["concepts", "tasks", "submitting", "judging"]
    for q, _ in site_pages.FAQ:
        # Inside the <details>, so that a browser opens it for a link to the id.
        assert (f"<details class=faq><summary><h3>{html.escape(q)}</h3></summary><div id={site_pages.FAQ_PLACES[q][1]}>"
                in page), q


def test_the_secondary_columns_are_hidden_until_the_checkbox_above_the_table_is_ticked(tmp_path):
    root = tree(tmp_path)
    add_entry(root, "e1", {QL: task_result(QL, pooled(12))})
    add_entry(root, "e2", {QL: task_result(QL, pooled(12))}, regime="instance_specific")
    build.build(tmp_path / "out", root=root)
    page = read(tmp_path, f"tasks/{QL}.html")
    assert [lab for _, lab, c in site_pages.BOARD_COLS if "sec" not in c.split()] == [
        "Entry", "Level", "Block LFR, 95% interval", "Interval, drawn", "Failures / shots", "Time", "Authors"]
    # The checkbox, its label and the table are neighbours, which is what the style rule needs.
    boxes = re.findall(r"<input type=checkbox class=coltoggle id=([\w-]+)><label for=([\w-]+)>Show more columns "
                       r"<span class=note>\((.*?)\)</span></label><div class=boardwrap", page)
    assert boxes == [(f"more-columns-{r}",) * 2 + ("Per basis, &epsilon;<sub>r</sub>, Quop proxy (k/&epsilon;<sub>r</sub>), Peak MB",)
                     for r in ("general", "instance-specific")]
    assert ".coltoggle:not(:checked)~.boardwrap .sec{display:none}" in read(tmp_path, "style.css")
    row = page[page.index("<td data-label='Entry'>"):].split("</tr>")[0]
    assert re.findall(r"<td data-label='([^']+)' class=(?:'num sec'|sec)>", row) == ["Per basis", "\u03b5_r", "Quop proxy (k/\u03b5_r)", "Peak MB"]
    assert "<script" not in page


def test_the_home_page_shows_how_a_decoder_is_scored_above_the_tasks(tmp_path):
    build.build(tmp_path / "out", root=tree(tmp_path))
    index = read(tmp_path, "index.html")
    section = re.search(r"<section class=primer>.*?</section>", index, re.S)[0]
    assert index.index("<section class=primer>") < index.index("<section class=track")
    assert re.findall(r"<div><b>([^<]+)</b><p>[^<]", section) == [
        "Noisy circuit", "Detection events", "Decoder", "Predicted flips", "Compare with truth", "Pass or fail", "Block LFR"]
    assert section.count("<svg class=icon viewBox='0 0 64 40' aria-hidden=true>") == 7
    for svg in re.findall(r"<svg.*?</svg>", section, re.S):
        ET.fromstring(re.sub(r"=([^'\"\s>]+)", r"='\1'", svg))  # well formed once its attributes are quoted


def strips(page):
    return re.findall(r'<svg class=strip role=img aria-label="([^"]+)">(.*?)</svg>', page)


def test_each_row_draws_its_interval_over_the_reigning_records(tmp_path):
    root = tree(tmp_path)
    add_entry(root, "held", {QL: task_result(QL, pooled(40))}, record=(QL,))
    leaders = json.loads((root / "board" / "leaders.json").read_text())
    leaders["leaders"][f"{QL}|general"] = {"id": "held", "submission": "submissions/held", "decoder": "m:d"}
    (root / "board" / "leaders.json").write_text(json.dumps(leaders))
    add_entry(root, "near", {QL: task_result(QL, pooled(42))})
    add_entry(root, "far", {QL: task_result(QL, pooled(200))})
    add_entry(root, "none", {QL: task_result(QL, pooled(0, cp=0.0015))})
    build.build(tmp_path / "out", root=root)
    drawn = strips(read(tmp_path, f"tasks/{QL}.html"))
    assert len(drawn) == 4
    bands = {re.search(r"<rect class=band [^>]*>", svg)[0] for _, svg in drawn}
    assert len(bands) == 1  # the same band behind every row
    labels = [html.unescape(label) for label, _ in drawn]
    assert sum("overlaps the reigning record's" in x for x in labels) == 1
    assert sum("above the reigning record's" in x for x in labels) == 1
    assert sum("below the reigning record's" in x for x in labels) == 1
    zero = next(svg for label, svg in drawn if "below" in label)
    assert "<line class=ci x1=0.0%" in zero and "<circle class=pt cx=0.0%" in zero


def test_the_interval_note_mentions_a_band_only_where_one_is_drawn():
    assert "left of the band" in site_pages.strip_note(True) and "the reigning record's interval</" in site_pages.strip_note(True)
    assert "the band" not in site_pages.strip_note(False) and "class=band" not in site_pages.strip_note(False)


def test_an_interval_strip_needs_a_rate_and_clips_to_its_axis():
    charts = site_pages.interval_scale
    assert charts([]) is None and charts([(0.0, 0.0)]) is None
    lo, hi = charts([(0.001, 0.01)])
    assert lo < -3 and hi > -2
    svg = site_pages.interval_strip(0.5, (0.0, 1.0), None, (lo, hi), "a <b>")
    assert "x1=0.0%" in svg and "x2=100.0%" in svg and "band" not in svg and "a &lt;b&gt;" in svg


def test_the_rules_the_site_draws_are_the_evaluators():
    import evaluate
    for version in ("0.1.0", "0.2.0", "0.3.1", "1.0.0"):
        assert site_limits.rule_in_force({"suite": {"version": version}}) is evaluate.record_rule.of(version), version


@pytest.mark.parametrize("version, steps, level, bar", [("0.1.0", 3, "0.01", "5%"), ("0.2.0", 4, "0.01", "5%"), ("0.3.0", 4, "0.05", "3%")])
def test_the_rules_page_draws_the_conditions_of_the_version_in_force(tmp_path, version, steps, level, bar):
    root = tree(tmp_path)
    p = root / "suite" / "suite.json"
    suite = json.loads(p.read_text())
    suite["version"] = version
    p.write_text(json.dumps(suite))
    build.build(tmp_path / "out", root=root)
    page = read(tmp_path, "rules.html")
    flow = re.search(r"<ol class='flow rule' role=list>.*?</ol>", page, re.S)[0]
    assert flow.count("<span class=n ") == steps and ("Holds in each basis" in flow) == (steps == 4)
    assert f"family-wise &alpha; = {level}," in flow and "rejects at &alpha; = 0.05." in flow and f"by {bar} or more" in flow
    assert ("On seed A alone, and on" in flow) == (version != "0.3.0") and "seeds A and B pooled." in flow
    assert ("<b>From suite version 0.3,</b> that level is 0.05, and the cut must be at least 3%" in page) == (version != "0.3.0")
    faq = read(tmp_path, "faq.html")
    assert f"held at {level} over" in faq and f"by at least {bar}, and then" in faq
    assert ("37.5%" in faq) == (version != "0.3.0") == ("at most half of the time" not in faq)
    assert ("<b>From suite version 0.2,</b> one more step" in page) == (steps == 3)
    assert ("id=time-category" in read(tmp_path, "glossary.html")) == (steps == 4)


def test_the_site_states_the_limits_that_rules_md_states(tmp_path):
    # Site text, rules and code can each be edited alone: these are the figures a submitter plans with.
    root = tree(tmp_path)
    build.build(tmp_path / "out", root=root)
    rules, page = (ROOT / "RULES.md").read_text(), read(tmp_path, "rules.html")
    c = site_data.categories.CATEGORIES["1x"]
    limit, stop = f"{c['mean_limit']:g}", f"{c['multiplier']:g}"
    assert f"at most **{limit}**, on seed A alone and on seeds A and B pooled" in rules
    assert f"stopped at {stop}× serial BP+LSD-0's time" in rules
    level = site_limits.rule_in_force(site_data.load_board(root)).family_alpha
    assert f"family-wise α = {level:g}" in rules
    assert f"family-wise &alpha; = {level:g}" in page
    assert "on each of seeds A and B" in read(tmp_path, "glossary.html")
    assert re.search(rf"at most {re.escape(limit)} times serial BP\+LSD-0's in the same jobs, on seed A alone and on seeds A and B "
                     rf"together\. A single shard is stopped only at {re.escape(stop)} times", page)


BOTH = {"margin": 0.05, "met": True, "bases": {"X": {"reduction": 0.1, "holds": True}, "Z": {"reduction": 0.2, "holds": True}}}
SEED_A = {"claimed": True, "wins": 90, "losses": 20, "p": 1e-9, "reduction": 0.12, "holm_rejects": True}


@pytest.mark.parametrize("row, verdict, marks", [
    (SEED_A, {"significant_record": True, "p_seed_b": 0.01, "reduction_pooled": 0.11}, "yes yes yes"),
    (SEED_A, {"significant_record": True, "p_seed_b": 0.01, "reduction_pooled": 0.11, "per_basis": BOTH}, "yes yes yes yes"),
    (SEED_A, {"p_seed_b": 0.01, "reduction_pooled": 0.11, "per_basis": {**BOTH, "met": False}}, "yes yes yes no"),
    (SEED_A, {"p_seed_b": 0.2, "reduction_pooled": 0.04}, "yes no no"),
    ({**SEED_A, "holm_rejects": False, "p": 0.2}, {}, "no none none"),
    ({**SEED_A, "reduction": 0.03}, {}, "yes no none"),
    ({"claimed": True, "p": 1.0, "holm_rejects": False, "claimant_dnf": True}, {}, "none none none"),
])
def test_a_claims_steps_are_marked_from_its_envelope(tmp_path, row, verdict, marks):
    root = tree(tmp_path)
    v = {"significant_record": False, "reason": "because <so>", **verdict}
    add_entry(root, "e1", {QL: task_result(QL, pooled(12))}, extra_env={
        "stage_a": {QL: row}, "verdicts": {QL: v}, "family": [QL, SURF], "family_alpha": 0.01, "bar": 0.05})
    build.build(tmp_path / "out", root=root)
    flow = re.search(r"<ol class='flow rule' role=list>.*?</ol>", read(tmp_path, "entries/e1.html"), re.S)[0]
    outcomes = re.findall(r"<p class=outcome><span class='mk (\w+)' aria-hidden=true>[^<]+</span> <b>([^<]+)</b>", flow)
    assert " ".join(m for m, _ in outcomes) == marks
    assert all(word == {"yes": "passed", "no": "failed", "none": "not judged"}[m] for m, word in outcomes)
    assert ("<b>Significant record</b>" in flow) == v["significant_record"]
    assert "over 2 ranked tasks" in flow
    # The reason is in the diagram only when no step shows it.
    assert ("because &lt;so&gt;" in flow) == (not v["significant_record"] and "no" not in marks.split())


@pytest.mark.parametrize("cut, both, marks", [(0.02, 0.04, "yes yes yes yes"), (0.08, 0.02, "yes no yes yes"), (0.02, None, "yes none none none")])
def test_from_0_3_the_bar_is_marked_on_both_seeds_pooled_only(tmp_path, cut, both, marks):
    root = tree(tmp_path)
    v = {"significant_record": "no" not in marks and both is not None}
    if both is not None:
        v.update(p_seed_b=0.01, reduction_pooled=both, per_basis=BOTH)
    add_entry(root, "e1", {QL: task_result(QL, pooled(12))}, extra_env={
        "stage_a": {QL: {**SEED_A, "reduction": cut}}, "verdicts": {QL: v}, "family": [QL, SURF], "family_alpha": 0.05,
        "bar": 0.03, "bar_on_seed_a": False, "replication_alpha": 0.05, "basis_margin": 0.05})
    build.build(tmp_path / "out", root=root)
    flow = re.search(r"<ol class='flow rule' role=list>.*?</ol>", read(tmp_path, "entries/e1.html"), re.S)[0]
    assert " ".join(re.findall(r"<p class=outcome><span class='mk (\w+)'", flow)) == marks
    assert "by 3% or more" in flow and "On seed A alone" not in flow and "&alpha; = 0.05, shared" in flow


def test_an_entry_that_claimed_nothing_gets_no_steps(tmp_path):
    root = tree(tmp_path)
    add_entry(root, "e1", {QL: task_result(QL, pooled(12))}, extra_env={"stage_a": {QL: {"claimed": False, "p": 1.0}}})
    build.build(tmp_path / "out", root=root)
    assert "class='flow rule'" not in read(tmp_path, "entries/e1.html")


def test_the_glossary_defines_each_term_and_pages_link_its_first_use(tmp_path):
    root = tree(tmp_path)
    add_entry(root, "e1", {QL: task_result(QL, pooled(12))})
    build.build(tmp_path / "out", root=root)
    ids = re.findall(r"<div id=([\w-]+)><dt>", read(tmp_path, "glossary.html"))
    assert len(ids) == len(set(ids)) and {"code", "lfr", "shot", "basis", "shard", "regime", "paired-test", "holm", "mde",
                                          "epsilon-r", "q", "dnf"} <= set(ids)
    faq = read(tmp_path, "faq.html")
    for key, place in re.findall(r"href='(faq|rules)\.html#([\w-]+)'", read(tmp_path, "glossary.html")):
        assert f"id={place}>" in read(tmp_path, f"{key}.html"), place
    used = 0
    for page in ("index.html", "rules.html", "faq.html", f"tasks/{QL}.html", "entries/e1.html"):
        linked = re.findall(r"<a class=term href='(?:\.\./)?glossary\.html#([\w-]+)'><abbr title='[^']+'>", read(tmp_path, page))
        assert len(linked) == len(set(linked)) and set(linked) <= set(ids), page
        used += len(linked)
    assert used > 15 and "#paired-test'" in faq


def test_a_term_is_linked_once_and_never_inside_a_tag_a_link_or_code():
    terms = site_explain.Terms.__new__(site_explain.Terms)
    terms.rel, terms.seen, terms.tips = "../", set(), {"shot": "it's one", "lfr": "a rate"}
    out = terms.link("<a href='#shot' title='shot'>shot</a> <code>shot</code> a shot, a shot, LFR &lt;b&gt; DNF")
    assert out == (
        "<a href='#shot' title='shot'>shot</a> <code>shot</code> a <a class=term href='../glossary.html#shot'>"
        "<abbr title='it&#x27;s one'>shot</abbr></a>, a shot, <a class=term href='../glossary.html#lfr'>"
        "<abbr title='a rate'>LFR</abbr></a> &lt;b&gt; DNF")


def test_resolve_ref_matches_multi_word_surnames():
    import site_refs
    refs = [
        {"key": "vdb2023", "author": "van den Berg, Ewout and Temme, Kristan"},
        {"key": "vdb2024", "author": "Ewout van den Berg and Kristan Temme"},
    ]
    assert site_refs.resolve_ref("van den Berg, Temme", refs) == "vdb2023"
    assert site_refs.resolve_ref("van den Berg", [refs[1]]) == "vdb2024"
    assert site_refs.resolve_ref("van", refs) is None
    assert site_refs.resolve_ref("van den Berg, Other", refs) is None


def test_pending_entries_render_and_disappear_once_result_exists(tmp_path):
    root = tree(tmp_path, frozen=True)
    pending = {"entries": [{
        "submission_id": "pending-one",
        "state": "run",
        "stage": "awaiting official run",
        "pr_number": 352,
        "pr_url": "https://github.com/unitaryfoundation/decoder-challenge/pull/352",
        "head_sha": "a" * 40,
        "authors": ["@alice"],
        "training_regime": "general",
        "task_ids": [f"{QL}@0.2.0"],
        "claims": [QL],
    }]}
    (root / "board" / "pending.json").write_text(json.dumps(pending))
    build.build(tmp_path / "out", root=root)
    index = read(tmp_path, "index.html")
    assert "Pending official evaluation" in index
    assert "pending-one" in index
    assert "awaiting official run" in index
    stub = read(tmp_path, "entries/pending-one.html")
    assert "Pending official evaluation" in stub
    assert "No official LFR or validity verdict yet" in stub
    assert "pull/352" in stub
    task = read(tmp_path, f"tasks/{QL}.html")
    assert "Pending official evaluation" in task
    assert "entries/pending-one.html" in task

    # Once a result exists on disk, the pending entry is automatically hidden.
    add_entry(root, "pending-one", {QL: task_result(QL, pooled(10))})
    build.build(tmp_path / "out", root=root)
    assert "Pending official evaluation" not in read(tmp_path, "index.html")
    assert "Pending official evaluation" not in read(tmp_path, "entries/pending-one.html")


def test_exports_feed_and_badges(tmp_path):
    root = tree(tmp_path)
    r = task_result(QL, pooled(10))
    r["claimant"]["shot_times"] = {
        "shots": {"x": 500, "z": 500},
        "p50_seconds": 0.01, "p95_seconds": 0.02, "p99_seconds": 0.03, "max_seconds": 0.04,
    }
    add_entry(root, "e1", {QL: r}, record=[QL], extra_env={
        "held_out": {
            "qldpc-memory.30-4-6": {
                "label": "official", "p": 0.003, "shots_per_basis": 100,
                "decoders": {
                    "claimant": {"dnf": False, "wall_seconds": 1.0, "pooled": pooled(2, 200)},
                    "reference": {"dnf": False, "wall_seconds": 2.0, "pooled": pooled(4, 200)},
                },
                "paired": {"wins": 2, "losses": 0},
            }
        }
    })
    build.build(tmp_path / "out", root=root)

    data = json.loads(read(tmp_path, "leaderboard.json"))
    row = data["entries"][0]
    assert "evidence_level" in row
    assert row["shot_p50_seconds"] == 0.01
    assert row["shot_p99_seconds"] == 0.03
    assert row["shot_timed_count"] == 1000
    assert len(data["held_out"]) == 1
    assert data["held_out"][0]["code"] == "qldpc-memory.30-4-6"
    assert data["held_out"][0]["ranked"] is False

    badge = json.loads(read(tmp_path, "badges/e1.json"))
    assert badge["schemaVersion"] == 1
    assert "significant record" in badge["message"]

    rss = ET.fromstring(read(tmp_path, "feed.xml"))
    item = rss.find("./channel/item")
    assert item is not None
    desc = item.findtext("description")
    assert desc and "0.50%" in desc
    assert item.find("guid").attrib.get("isPermaLink") == "false"

    entry_html = read(tmp_path, "entries/e1.html")
    assert "img.shields.io/endpoint?url=" in entry_html and "badges/e1.json" in entry_html
    assert "e1 (general): evaluated on 1 task(s), 1 significant record(s)." in entry_html
    task_html = read(tmp_path, f"tasks/{QL}.html")
    shared = re.search(r'<meta property="?og:description"? content="([^"]*)"', task_html)
    assert shared, "no og:description"
    assert shared.group(1).endswith(" (qldpc-memory). Reigning general record: Relay-BP (baseline).")

    assert 'type="application/rss+xml"' in read(tmp_path, "index.html")
    assert "feed.xml" in read(tmp_path, "sitemap.xml")
    assert "feed.xml" in read(tmp_path, "llms.txt")
    assert "badges/" in read(tmp_path, "llms.txt")


def test_exports_rescore_and_shot_times_missing_formats(tmp_path):
    root = tree(tmp_path)
    r_missing = task_result(QL, pooled(10))
    r_missing["claimant"]["shot_times"] = {"missing": "timed out"}
    add_entry(root, "e-miss", {QL: r_missing}, extra_env={"envelope_sha256": "sha-miss"})

    r_nop99 = task_result(QL, pooled(8))
    r_nop99["claimant"]["shot_times"] = {
        "shots": {"x": 200, "z": 200},
        "p50_seconds": 0.01, "p95_seconds": 0.02, "max_seconds": 0.05,
    }
    add_entry(root, "e-nop99", {QL: r_nop99}, extra_env={"envelope_sha256": "sha-nop99"})

    rescore = {
        "date": "2026-12-28",
        "run_url": "https://example.org/rescore/1",
        "results": {
            "e-miss": {"passed": True, "envelopes": ["sha-miss"]},
            "e-nop99": {"passed": False, "envelopes": ["sha-nop99"]},
        },
    }
    rescore_path = tmp_path / "rescore.json"
    rescore_path.write_text(json.dumps(rescore))
    build.build(tmp_path / "out", root=root, rescore=rescore_path)
    rows = {r["submission_id"]: r for r in json.loads(read(tmp_path, "leaderboard.json"))["entries"]}

    assert rows["e-miss"]["shot_times_note"] == "timed out"
    assert rows["e-miss"]["shot_p50_seconds"] is None
    assert rows["e-miss"]["rescore"] == {"date": "2026-12-28", "run_url": "https://example.org/rescore/1", "passed": True}

    assert rows["e-nop99"]["shot_p99_seconds"] is None
    assert rows["e-nop99"]["shot_timed_count"] == 400
    assert rows["e-nop99"]["shot_times_note"] == "p99 omitted (fewer than 1,000 timed shots)"
    assert rows["e-nop99"]["rescore"] == {"date": "2026-12-28", "run_url": "https://example.org/rescore/1", "passed": False}


def test_task_table_shows_version_chips_and_hides_earlier_unranked_versions(tmp_path):
    root = tree(tmp_path, frozen=True)
    suite = json.loads((root / "suite" / "suite.json").read_text())
    suite["version"] = "0.2.0"
    (root / "suite" / "suite.json").write_text(json.dumps(suite))
    add_entry(root, "old-entry", {QL: task_result(QL, pooled(10))}, extra_env={"task_version": "0.1.0"})
    add_entry(root, "new-entry", {QL: task_result(QL, pooled(20))}, extra_env={"task_version": "0.2.0"})
    build.build(tmp_path / "out", root=root)
    page = read(tmp_path, f"tasks/{QL}.html")
    assert "<span class='lvl version' title='Task version'>0.1.0</span>" in page
    assert "<span class='lvl version' title='Task version'>0.2.0</span>" in page
    assert "class=vertoggle" in page
    assert "Also show results from earlier versions" in page
    assert "<tr class=oldver>" in page


def test_a_task_that_keeps_its_version_keeps_its_results_in_view(tmp_path):
    """Under a later suite version, rows are compared with the task's own version and not with the suite's."""
    root = tree(tmp_path, frozen=True)
    suite = json.loads((root / "suite" / "suite.json").read_text())
    suite["version"] = "0.3.0"
    for t in suite["tasks"]:
        t.pop("version", None)
        if t["id"].startswith(QL + "-"):
            t["version"] = "0.2.0"
    (root / "suite" / "suite.json").write_text(json.dumps(suite))
    add_entry(root, "older", {QL: task_result(QL, pooled(10))}, extra_env={"task_version": "0.1.0"})
    add_entry(root, "kept", {QL: task_result(QL, pooled(20))}, extra_env={"task_version": "0.2.0"})
    add_entry(root, "newer", {QL: task_result(QL, pooled(30))},
              extra_env={"task_version": "0.3.0", "task_versions": {QL: "0.2.0"}})
    build.build(tmp_path / "out", root=root)
    page = read(tmp_path, f"tasks/{QL}.html")
    old = re.findall(r"<tr class=oldver>.*?</tr>", page, re.S)
    assert len(old) == 1 and "older" in old[0]
    rows = {r["submission_id"]: r["task_version"] for r in json.loads(read(tmp_path, "leaderboard.json"))["entries"]}
    assert rows == {"older": "0.1.0", "kept": "0.2.0", "newer": "0.2.0"}


def test_stats_json_exports_base_tasks_and_ranked_tasks(tmp_path):
    root = tree(tmp_path, frozen=True)
    build.build(tmp_path / "out", root=root)
    stats = json.loads(read(tmp_path, "stats.json"))
    board = site_data.load_board(root)
    assert stats["ranked_tasks"] == len(board["tasks"])
    assert stats["base_tasks"] == len(site_data.categories.tasks_of(board["tasks"]))
    assert stats["tasks"] == stats["ranked_tasks"]


def test_home_baseline_gate_table_includes_color_only_baselines(tmp_path):
    root = tree(tmp_path, frozen=True)
    checks = {"passed": True, "checks": {
        "known_answer": {"passed": True, "tasks": {"color-memory.37-1-7": {"passed": True}}},
    }}
    add_entry(root, "baseline-color-only", {QL: task_result(QL, pooled(10))},
              extra_env={"checks": checks})
    rec_path = root / "board" / "results" / "baseline-color-only.json"
    rec = json.loads(rec_path.read_text())
    rec["baseline"] = True
    rec_path.write_text(json.dumps(rec))
    build.build(tmp_path / "out", root=root)
    index = read(tmp_path, "index.html")
    assert "Pinned baselines: single-fault gate" in index
    assert "baseline-color-only" in index
    assert "color-only" in index


def test_toggles_are_scoped_per_regime_table(tmp_path):
    root = tree(tmp_path, frozen=True)
    suite = json.loads((root / "suite" / "suite.json").read_text())
    suite["version"] = "0.2.0"
    (root / "suite" / "suite.json").write_text(json.dumps(suite))
    add_entry(root, "gen-old", {QL: task_result(QL, pooled(10))}, regime="general", extra_env={"task_version": "0.1.0"})
    add_entry(root, "gen-new", {QL: task_result(QL, pooled(20))}, regime="general", extra_env={"task_version": "0.2.0"})
    add_entry(root, "inst-old", {QL: task_result(QL, pooled(12))}, regime="instance_specific", extra_env={"task_version": "0.1.0"})
    add_entry(root, "inst-new", {QL: task_result(QL, pooled(18))}, regime="instance_specific", extra_env={"task_version": "0.2.0"})
    build.build(tmp_path / "out", root=root)
    page = read(tmp_path, f"tasks/{QL}.html")
    scopes = re.findall(r"<div class=tablescope>(.*?)</table></div></div>", page, re.S)
    assert len(scopes) == 2
    assert "more-columns-general" in scopes[0] and "more-columns-instance-specific" not in scopes[0]
    assert "more-columns-instance-specific" in scopes[1] and "more-columns-general" not in scopes[1]
    assert scopes[0].count("class=vertoggle") == 1 and scopes[1].count("class=vertoggle") == 1


def test_fieldnotes_published_with_banner_and_safe_tables(tmp_path):
    root = tree(tmp_path)
    fn_dir = root / "fieldnotes"
    fn_dir.mkdir(exist_ok=True)
    (fn_dir / "2026-12-30-demo-note.md").write_text(
        '---\n'
        'title: Demo fieldnote\n'
        'author: "@alice"\n'
        'kind: negative-result\n'
        f'related_tasks: [{QL}, nonexistent.task]\n'
        '---\n\n'
        'Some prose.\n\n'
        '| Decoder | Failures |\n'
        '| --- | --- |\n'
        '| `<script>alert(1)</script>` | 12 |\n'
    )
    build.build(tmp_path / "out", root=root)
    idx = read(tmp_path, "fieldnotes.html")
    assert "Research fieldnote" in idx
    assert "Demo fieldnote" in idx
    assert "fieldnotes/2026-12-30-demo-note.html" in idx
    detail = read(tmp_path, "fieldnotes/2026-12-30-demo-note.html")
    assert "Research fieldnote" in detail
    assert "not evaluated or verified by the official evaluator" in detail
    assert f"tasks/{QL}.html" in detail
    assert "nonexistent.task" not in detail
    assert "<table class=board>" in detail
    assert "<script>alert(1)</script>" not in detail
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in detail
    assert "fieldnotes.html" in read(tmp_path, "sitemap.xml")
    assert "fieldnotes/2026-12-30-demo-note.html" in read(tmp_path, "sitemap.xml")
    assert "fieldnotes.html" in read(tmp_path, "llms.txt")



def test_fieldnotes_renderer_wraps_lines_resolves_links_and_handles_real_notes():
    import site_fieldnotes
    sample = (
        "- **Bold item with\n"
        "  `code` across lines** and a\n"
        "  [sibling](2026-12-30-timing-v03-candidates.md) and\n"
        "  [repo file](../board/leaders.json).\n"
    )
    rendered = site_fieldnotes.render_fieldnote_md(sample)
    assert rendered.startswith("<ul><li>") and rendered.endswith("</li></ul>")
    assert "<p>" not in rendered
    assert "<b>Bold item with <code>code</code> across lines</b>" in rendered
    assert 'href="2026-12-30-timing-v03-candidates.html"' in rendered
    assert "/blob/main/board/leaders.json" in rendered

    repo_root = pathlib.Path(__file__).resolve().parent.parent
    notes = site_fieldnotes.load_fieldnotes(repo_root)
    assert notes
    for note in notes:
        html_out = site_fieldnotes.render_fieldnote_md(note["body"])
        assert "](" not in html_out, note["slug"]
        assert "**" not in html_out, note["slug"]


def test_the_pareto_frontier_steps_through_the_dots_no_other_beats():
    points = [("slow", "general", 4, 0.01), ("fast", "general", 0.1, 0.04), ("beaten", "general", 0.5, 0.05),
              ("same-rate-but-slower", "general", 0.2, 0.04), ("middle", "baseline", 1, 0.02), ("twin", "general", 1, 0.02)]
    assert [p[0] for p in site_charts.pareto_frontier(points)] == ["fast", "middle", "slow"]
    svg = site_charts.time_svg(points, "x", cap=10)
    at = {n: (x, y) for x, y, n in re.findall(r"<circle[^>]*cx=([\d.]+) cy=([\d.]+)[^>]*><title>([^:]+):", svg)}
    path, = re.findall(r'<path class=front d="([^"]+)"', svg)
    (fx, fy), (mx, my), (sx, sy) = (at[n] for n in ("fast", "middle", "slow"))
    assert path == (f"M{fx},{site_charts.PAD_T} H{fx} V{fy} H{mx} V{my} H{sx} V{sy} "
                    f"H{site_charts.WIDTH - site_charts.TIME_PAD_R}")
    assert "class=front" not in site_charts.time_svg(points[:1], "x")  # one dot has nothing to be compared with


def test_the_frontier_has_a_text_alternative_and_the_caption_names_each_regimes_record(tmp_path):
    root = tree(tmp_path)
    add_entry(root, "quick", {QL: timed(QL, 20, 100.0, 100.0)})
    add_entry(root, "low", {QL: timed(QL, 10, 400.0, 100.0)}, regime="instance_specific")
    add_entry(root, "beaten", {QL: timed(QL, 30, 500.0, 100.0)})
    set_leader(root, QL, "instance_specific", "low")
    build.build(tmp_path / "out", root=root)
    page = read(tmp_path, f"tasks/{QL}.html")
    section = page[page.index("<h2>Accuracy against decoding time</h2>"):]
    assert "On the Pareto frontier, from fastest to slowest: quick, low" in section
    assert "On it: quick, low." in section and "it ranks nothing" in section
    assert "is held by Relay-BP (baseline) (general) and low (instance-specific)." in section


@pytest.mark.parametrize("failures, shots", [(0, 500), (1, 500), (37, 1060), (499, 500), (500, 500)])
def test_the_per_basis_intervals_are_the_evaluators(failures, shots):
    result = {"claimant": {"bases": {f"{QL}-x-p0.004": {"failures": failures, "shots": shots}}}}
    po = site_data.basis_rates(result)["X"]
    assert po["wilson95"] == pytest.approx(stats.wilson(failures, shots), abs=1e-12)
    if not failures:
        assert po["cp_upper95"] == pytest.approx(stats.clopper_pearson_upper(failures, shots))


def on_shots(result, *names):
    """The result with one shard per name, decoded on the shots that the name stands for."""
    po, n = result["claimant"]["pooled"], len(names)
    result["stage_a"] = {"shards": [{"arrays": {"x": {"dets_sha256": name}}} for name in names]}
    result["claimant"]["shards"] = [{"pooled": {"failures": po["failures"] // n, "shots": po["shots"] // n}} for _ in names]
    return result


def compare_rows(page, label):
    table = re.search(rf"aria-label='{label} [^']*'><table.*?</table>", page, re.S)
    return [re.findall(r"<td[^>]*>(.*?)</td>", row) for row in re.findall(r"<tr[^>]*>(<td.*?)</tr>", table[0])] if table else []


def test_the_comparison_sets_counts_against_each_other_only_on_the_same_shots(tmp_path):
    root = tree(tmp_path)
    claimed = on_shots(task_result(QL, pooled(30)), "a")
    claimed["leader"] = {"id": "baseline-relaybp-v02", "pooled": pooled(40)}
    add_entry(root, "claimed", {QL: claimed}, extra_env={"stage_a": {QL: {"claimed": True, "wins": 17, "losses": 7, "p": 0.03}}})
    add_entry(root, "alone", {QL: on_shots(task_result(QL, pooled(20)), "b")}, regime="instance_specific")
    # Two baselines of one shared run; the second has one shard more.
    add_entry(root, "shared-1", {QL: on_shots(task_result(QL, pooled(24)), "c", "d")})
    add_entry(root, "shared-2", {QL: on_shots(task_result(QL, pooled(60, 3000)), "c", "d", "e")})
    add_entry(root, "invalid", {QL: on_shots(task_result(QL, pooled(1)), "a")}, extra_env={"valid_tasks": {QL: False}})
    build.build(tmp_path / "out", root=root)
    page = read(tmp_path, "compare.html")
    assert "Different shots, unless a table says otherwise." in page and "invalid</a>" not in page
    rows = [[re.sub("<[^>]+>", "", c) for c in row] for row in compare_rows(page, "Same shots on")]
    assert rows == [["claimed", "baseline-relaybp-v02", "2,000", "30", "40", "17", "7"],
                    ["shared-2", "shared-1", "2,000", "40", "24", "-", "-"]]
    # Entries of both regimes, in board order and not by rate.
    assert [re.search(r">([^<]+)</a>", row[0])[1] for row in compare_rows(page, "Entries on")] == [
        "alone", "claimed", "shared-1", "shared-2"]


def test_the_comparison_page_hides_rows_without_a_script_and_is_linked_from_the_task(tmp_path):
    root = tree(tmp_path)
    for sid in ("e1", "e2"):
        add_entry(root, sid, {QL: task_result(QL, pooled(12))})
    add_entry(root, "lone", {SURF: task_result(SURF, pooled(12))})
    build.build(tmp_path / "out", root=root)
    page = read(tmp_path, "compare.html")
    assert "<script" not in page and page.count("<section class=compare>") == 1
    for i in range(2):
        assert f".compare:has(.p{i}:not(:checked)) .r{i}{{display:none}}" in page
        assert page.count(f"class=p{i} checked>") == 1 and page.count(f"<tr class=r{i}>") == 1
    assert "None of these entries shares its shots" in page
    assert f"<h2 id='{QL}'>" in page and f"href='../compare.html#{QL}'" in read(tmp_path, f"tasks/{QL}.html")
    assert "compare.html#" not in read(tmp_path, f"tasks/{SURF}.html")


def test_the_comparison_starts_with_the_current_versions_entries_when_it_has_two(tmp_path):
    root = tree(tmp_path)
    for sid, ver in (("old", "0.1.0"), ("new-1", "0.2.0"), ("new-2", "0.2.0")):
        add_entry(root, sid, {QL: task_result(QL, pooled(12))}, extra_env={"task_versions": {QL: ver}})
    build.build(tmp_path / "out", root=root)
    assert {"old", "new-1", "new-2"} == set(re.findall(r"><span>([^<]+)</span></label>", read(tmp_path, "compare.html")))
    assert re.findall(r" checked><span>([^<]+)</span>", read(tmp_path, "compare.html")) == ["new-1", "new-2"]
