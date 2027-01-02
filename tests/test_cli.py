"""The contributor CLI, cli/decoder.py: everything that runs without Docker or the network.

`setup` and `preflight` drive uv, git, Docker and the evaluator, which the workflows test on their own;
here the pieces they are built from are tested: the scaffold, the format refresh, the PR body, the
reigning-record table and its MDE, the preflight summary, and the hook and Makefile wiring.
"""

import importlib.util
import json
import os
import pathlib
import shutil
import stat
import subprocess
import sys

import numpy as np
import pytest
from scipy.stats import binom

ROOT = pathlib.Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("decoder_cli", ROOT / "cli" / "decoder.py")
cli = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cli)

import check_submissions_format as fmt  # noqa: E402  (verify/ is on the path, see conftest.py)

sys.path.insert(0, str(ROOT / "site"))
import site_data  # noqa: E402
import site_limits  # noqa: E402
import categories  # noqa: E402  (evaluator/ is on the path, from the CLI)
import initial_leaders  # noqa: E402


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """A copy of what `new`, `format` and `pr` read, with the CLI pointed at it."""
    for rel in ("suite/suite.json", "suite/tasks/MANIFEST.json", ".github/pull_request_template.md",
                "evaluator/categories.py"):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / rel, tmp_path / rel)
    for rel in ("verify", "schemas"):
        shutil.copytree(ROOT / rel, tmp_path / rel, ignore=shutil.ignore_patterns("__pycache__"))
    (tmp_path / "submissions").mkdir()
    monkeypatch.setattr(cli, "ROOT", tmp_path)
    monkeypatch.setattr(cli, "TEMPLATE", tmp_path / ".github" / "pull_request_template.md")
    return tmp_path


def run(capsys, *argv):
    code = cli.main(["--json", *argv])
    return code, json.loads(capsys.readouterr().out)


def test_json_is_accepted_before_and_after_the_command():
    p = cli.parser()
    assert p.parse_args(["--json", "targets"]).json
    assert p.parse_args(["targets", "--json"]).json
    assert not p.parse_args(["targets"]).json


def test_every_command_takes_json():
    p = cli.parser()
    for name, sp in p._subparsers._group_actions[0].choices.items():
        assert any("--json" in a.option_strings for a in sp._actions), name


def test_new_scaffolds_an_entry_that_passes_the_format_check(repo, capsys):
    code, out = run(capsys, "new", "my-decoder", "--author", "someone", "--author", "@other",
                    "--method", "A test decoder.", "--agent-model", "claude-opus-4-8", "--agent-harness", "h")
    assert code == 0 and out["ok"] and out["format_ok"]
    d = repo / "submissions" / "my-decoder"
    assert sorted(p.name for p in d.iterdir()) == ["decoder.py", "submission.json"]
    tasks = fmt.ranked_tasks(str(ROOT))
    assert fmt.check_dir(str(d), tasks) == []
    doc = json.loads((d / "submission.json").read_text())
    assert doc["authors"] == ["@someone", "@other"]
    assert doc["track_id"] == "qldpc-memory"
    # Each task once: in the 10x category, or in the 1x one where that is the only one.
    own = [t for t in tasks if t.startswith("qldpc-memory.") and (t.removesuffix(".1x") == t or t.removesuffix(".1x") not in tasks)]
    assert doc["task_ids"] == [f"{t}@0.2.0" for t in own] and len(own) == 7
    # The model is written in the spelling the authorship check accepts.
    assert doc["provenance"]["agent_model"] == "Claude Opus 4.8" and doc["provenance"]["agent_harness"] == "h"
    assert "claims" not in doc
    # The stub is a sinter.Decoder bound at the name the envelope gives.
    assert "class Decoder(sinter.Decoder)" in (d / "decoder.py").read_text()


def test_new_records_the_paper_and_the_kind_of_entry(repo, capsys):
    paper = "https://arxiv.org/abs/2506.01779"
    code, out = run(capsys, "new", "from-a-paper", "--author", "a", "--paper", paper, "--kind", "reimplementation")
    assert code == 0 and out["format_ok"]
    assert out["submission"]["provenance"]["paper"] == paper
    assert out["submission"]["provenance"]["kind"] == "reimplementation"
    code, out = run(capsys, "new", "no-paper", "--author", "a")
    assert code == 0 and not {"paper", "kind"} & set(out["submission"]["provenance"])


def test_new_selects_tracks_tasks_and_claims(repo, capsys):
    code, out = run(capsys, "new", "both", "--author", "a", "--track", "all")
    assert code == 0 and out["submission"]["track_id"] == "all"
    assert len(out["submission"]["task_ids"]) == len({n.removesuffix(".1x") for n, _ in cli.ranked_tasks()})
    code, out = run(capsys, "new", "surf", "--author", "a", "--task", "surface-memory.49-1-7",
                    "--claim", "surface-memory.49-1-7", "--regime", "instance_specific")
    assert code == 0 and out["format_ok"]
    assert out["submission"]["track_id"] == "surface-memory"
    assert out["submission"]["claims"] == ["surface-memory.49-1-7"]
    assert out["submission"]["training_regime"] == "instance_specific"


@pytest.mark.parametrize("argv, why", [
    (["new", "Bad_Id", "--author", "a"], "not a submission id"),
    (["new", "x", "--author", "a b"], "authorship check"),
    (["new", "x", "--author", "a", "--agent-model", "Claude"], "authorship check"),
    (["new", "baseline-x", "--author", "a"], "reserved"),
    (["new", "x", "--author", "a", "--task", "qldpc-memory.1-1-1"], "not a ranked task"),
    (["new", "x", "--author", "a", "--task", "qldpc-memory.48-4-7", "--claim", "qldpc-memory.72-12-6"],
     "--claim"),
])
def test_new_refuses(repo, capsys, argv, why):
    code, out = run(capsys, *argv)
    assert code == 1 and not out["ok"] and why in out["error"]


def test_new_says_when_a_track_has_no_task_yet(repo, capsys):
    shutil.copy(ROOT / "tests" / "data" / "suite-0.1.0.json", repo / "suite" / "suite.json")
    code, out = run(capsys, "new", "c", "--author", "a", "--track", "color-memory")
    assert code and not out["ok"] and "no ranked task on color-memory" in json.dumps(out)


def test_new_never_overwrites_without_force(repo, capsys):
    assert run(capsys, "new", "x", "--author", "a")[0] == 0
    code, out = run(capsys, "new", "x", "--author", "a")
    assert code == 1 and "already exists" in out["error"]
    assert run(capsys, "new", "x", "--author", "a", "--force")[0] == 0


def test_format_refreshes_the_artifact_hash(repo, capsys):
    run(capsys, "new", "x", "--author", "a")
    d = repo / "submissions" / "x"
    (d / "decoder.py").write_text((d / "decoder.py").read_text() + "\n# tuned\n")
    assert fmt.check_dir(str(d), fmt.ranked_tasks(str(ROOT))) != []
    code, out = run(capsys, "format", "x")
    assert code == 0 and out["updated"] == ["artifact.sha256"]
    assert fmt.check_dir(str(d), fmt.ranked_tasks(str(ROOT))) == []


def test_pr_fills_every_template_field_and_drops_the_comment(repo, capsys):
    run(capsys, "new", "x", "--author", "a", "--method", "Belief propagation, then something clever.")
    code, out = run(capsys, "pr", "x", "--tries", "Whether a second BP pass helps.", "--no-ai")
    body = out["body"]
    assert code == 0 and "<!--" not in body and "-->" not in body
    labels = [label for label, _ in cli.template_fields() if label]
    assert labels and all(f"**{label}**" in body for label in labels)
    assert "**What does this entry try?** Whether a second BP pass helps." in body
    assert "`decoder:decoder`" in body and "`general`" in body and "`qldpc-memory.72-12-6`" in body
    assert "Belief propagation, then something clever." in body
    assert "**AI assistance:** none" in body
    assert "<" not in body.replace("<id>", "")  # no template placeholder is left
    assert out["format_ok"] and "--files submissions/x` passed" in body
    assert not out["has_preflight"] and any("preflight" in n for n in out["notes"])
    assert pathlib.Path(out["body_file"]).read_text() == body


def test_pr_without_tries_keeps_the_question_and_says_so(repo, capsys):
    # What the entry tries is the entrant's statement: the CLI never invents it.
    run(capsys, "new", "x", "--author", "a", "--method", "m.")
    _, out = run(capsys, "pr", "x")
    assert "**What does this entry try?** <the idea it tests" in out["body"]
    assert any("What does this entry try" in n and "--tries" in n for n in out["notes"])


def test_pr_without_a_method_keeps_the_template_line_and_says_so(repo, capsys):
    run(capsys, "new", "x", "--author", "a")
    _, out = run(capsys, "pr", "x")
    assert any("Method" in n for n in out["notes"])


def test_pr_never_says_no_ai_unless_told(repo, capsys):
    # Without agent_model or agent_harness in provenance, the AI field keeps its placeholder and a note
    # asks for a deliberate answer; "none" only with --no-ai; the recorded model and tool otherwise.
    run(capsys, "new", "x", "--author", "a", "--method", "m.")
    _, out = run(capsys, "pr", "x", "--tries", "t.")
    assert "**AI assistance:** <none, or the model and tool" in out["body"]
    assert "**AI assistance:** none" not in out["body"]
    assert any("AI assistance" in n and "--no-ai" in n for n in out["notes"])
    _, out = run(capsys, "pr", "x", "--tries", "t.", "--no-ai")
    assert "**AI assistance:** none" in out["body"]
    run(capsys, "new", "y", "--author", "a", "--method", "m.", "--agent-model", "claude-opus-4-8",
        "--agent-harness", "h")
    _, out = run(capsys, "pr", "y", "--tries", "t.", "--no-ai")
    assert "**AI assistance:** Claude Opus 4.8, h, also recorded" in out["body"]


def test_pr_runs_the_format_check_and_reports_a_failure(repo, capsys):
    run(capsys, "new", "x", "--author", "a", "--method", "m.")
    env = repo / "submissions" / "x" / "submission.json"
    doc = json.loads(env.read_text())
    doc["artifact"]["sha256"] = "0" * 64
    env.write_text(json.dumps(doc, indent=2) + "\n")
    code, out = run(capsys, "pr", "x", "--tries", "t.", "--no-ai")
    assert code == 1 and not out["ok"] and not out["format_ok"]
    assert "--files submissions/x` FAILED" in out["body"] and "passed" not in out["body"].split("**AI")[0]
    assert any("format check fails" in n for n in out["notes"])


def _write_preflight(repo, sid, **extra):
    pf = repo / "build" / "preflight" / sid
    pf.mkdir(parents=True, exist_ok=True)
    (pf / "preflight.json").write_text(json.dumps({
        "id": sid, "ok": True, "decoder": "decoder:decoder", "regime": "general", "shots_per_basis": 50,
        "draft_seed": 20261219, "files_sha256": cli.submission_digest(sid),
        "checks": {"passed": True, "gates": {"known_answer": {"passed": True}}},
        "tasks": {"qldpc-memory.72-12-6": {"dnf": False, "lfr": 0.05, "wilson95": [0.02, 0.1],
                                           "wall_seconds": 3.0, "projected_seconds": 31.8,
                                           "draft_cap_seconds": 9000}}, **extra}))


def test_pr_drops_a_preflight_of_other_files(repo, capsys):
    run(capsys, "new", "x", "--author", "a", "--method", "m.")
    _write_preflight(repo, "x")
    _, out = run(capsys, "pr", "x", "--no-ai")
    assert out["has_preflight"]
    d = repo / "submissions" / "x"
    (d / "decoder.py").write_text((d / "decoder.py").read_text() + "\nraise RuntimeError\n")
    assert run(capsys, "format", "x")[0] == 0
    _, out = run(capsys, "pr", "x", "--no-ai")
    assert not out["has_preflight"] and "evaluator/evaluate.py checks" not in out["body"]
    assert "0.0500" not in out["body"]
    assert any("other files" in n and "preflight x" in n for n in out["notes"])
    # A preflight from before the digest was recorded is dropped too.
    _write_preflight(repo, "x", files_sha256=None)
    assert not run(capsys, "pr", "x", "--no-ai")[1]["has_preflight"]


def test_pr_reports_the_preflight(repo, capsys):
    run(capsys, "new", "x", "--author", "a", "--method", "m.")
    pf = repo / "build" / "preflight" / "x"
    pf.mkdir(parents=True)
    (pf / "preflight.json").write_text(json.dumps({
        "files_sha256": cli.submission_digest("x"),
        "id": "x", "ok": True, "decoder": "decoder:decoder", "regime": "general", "shots_per_basis": 50,
        "draft_seed": 20261219, "checks": {"passed": True, "gates": {"known_answer": {"passed": True}}},
        "tasks": {"qldpc-memory.72-12-6": {"dnf": False, "lfr": 0.05, "wilson95": [0.02, 0.1],
                                           "wall_seconds": 3.0, "projected_seconds": 31.8,
                                           "draft_cap_seconds": 9000},
                  "qldpc-memory.56-6-7": {"dnf": True}}}))
    _, out = run(capsys, "pr", "x")
    assert out["has_preflight"]
    assert "evaluator/evaluate.py checks" in out["body"] and "known_answer ok" in out["body"]
    assert "| `qldpc-memory.72-12-6` | 0.0500 | [0.0200, 0.1000] | 3.0 | 31.8 | 9000 |" in out["body"]
    assert "| `qldpc-memory.56-6-7` | DNF |" in out["body"]


V02 = site_limits.record_rule.of("0.2.0")
V01_LEVEL = V02.family_alpha / 4  # one claimed task among the four of v0.1, whose levels and bars v0.2 keeps


def test_mde_matches_the_rules():
    # RULES.md, "Shot budgets": about 6.3% at F = 5,300 r, whatever r is.
    alpha = 0.01 / 4
    for r in site_limits.DISCORDANCE:
        assert site_limits.mde(5300 * r, r, alpha, V02) == pytest.approx(0.063, abs=0.001)
    assert site_limits.mde(1000, 0.3, alpha, V02) < site_limits.mde(100, 0.3, alpha, V02) < site_limits.mde(100, 1.0, alpha, V02)
    assert site_limits.mde(0, 0.3, alpha, V02) is None and site_limits.mde(None, 1.0, alpha, V02) is None
    assert site_limits.mde(1, 1.0, alpha, V02) is None  # no reduction up to 100% is detectable


@pytest.mark.parametrize("failures", [20, 50, 100, 200, 500, 2000])
def test_mde_never_exceeds_r(failures):
    # The relative reduction is (wins - losses) / F <= r: an MDE above r cannot occur and is None.
    for r in site_limits.DISCORDANCE:
        m = site_limits.mde(failures, r, V01_LEVEL, V02)
        assert m is None or m <= r
    assert site_limits.mde(35, 0.3, V01_LEVEL, V02) is None and site_limits.mde(35, 1.0, V01_LEVEL, V02) is not None


@pytest.mark.parametrize("failures, r", [(41, 0.3), (41, 1.0), (55, 0.3), (79, 1.0), (300, 0.3), (300, 1.0)])
def test_mde_has_80_percent_power_under_the_evaluators_test(failures, r):
    # RULES.md, "Significant records", with its thresholds written out: p <= 0.01 / 4 and a cut of at
    # least 5% on seed A, p <= 0.05 on seed B, and a cut of at least 5% on both seeds together.
    delta, seeds = site_limits.mde(failures, r, V01_LEVEL, V02), 40_000
    rng = np.random.default_rng(0)
    wins = rng.poisson(failures * (r + delta) / 2, (2, seeds))
    losses = rng.poisson(failures * (r - delta) / 2, (2, seeds))
    p = binom.sf(wins - 1, wins + losses, 0.5)  # evaluator/stats.py, mcnemar_one_sided
    net = wins - losses
    record = (p[0] <= 0.0025) & (net[0] >= 0.05 * failures) & (p[1] <= 0.05) & (net.sum(0) >= 0.1 * failures)
    assert record.mean() == pytest.approx(0.8, abs=0.02)


def test_the_exact_and_approximate_limits_meet():
    at = site_limits.EXACT_UP_TO
    for r in site_limits.DISCORDANCE:
        assert site_limits.mde(at, r, V01_LEVEL, V02) == pytest.approx(
            site_limits.mde(at + 1, r, V01_LEVEL, V02), rel=0.03)


@pytest.mark.parametrize("failures", [150, 5_000, 50_000, 10**6, 10**7, 10**9])
def test_mde_and_record_power_at_large_failures(failures):
    from scipy.integrate import quad
    from scipy.stats import norm

    alpha = 0.01 / 7
    r = 1.0
    m = site_limits.mde(failures, r, alpha, V02)
    assert m is not None and 0.05 < m < r
    # Independent quadrature in standardized u-coordinates.
    sd = (r / failures) ** 0.5
    za, zb = norm.ppf(1 - alpha), norm.ppf(1 - V02.replication_alpha)
    lo = max(za * sd, V02.bar)

    def ref_power(delta):
        u_lo = max(-12.0, (lo - delta) / sd)
        if u_lo >= 12.0:
            return 0.0
        val, _ = quad(lambda u: norm.pdf(u) * (1 - norm.cdf((max(zb * sd, 2 * V02.bar - (delta + sd * u)) - delta) / sd)),
                      u_lo, 12.0, epsabs=1e-9, epsrel=1e-9)
        return val

    assert site_limits.record_power(failures, r, m, alpha, V02) == pytest.approx(ref_power(m), abs=1e-5)
    assert site_limits.record_power(failures, r, m, alpha, V02) == pytest.approx(site_limits.POWER, abs=1e-4)
    # Monotone near MDE and strictly decreasing MDE with larger F.
    eps = min(0.01, sd)
    assert site_limits.record_power(failures, r, m - eps, alpha, V02) < site_limits.record_power(failures, r, m, alpha, V02)
    assert site_limits.record_power(failures, r, m + eps, alpha, V02) > site_limits.record_power(failures, r, m, alpha, V02)
    if failures >= 10**6:
        assert site_limits.record_power(failures, r, 0.05, alpha, V02) == pytest.approx(0.375, abs=1e-3)
        assert m < 0.052


def test_the_chance_bench_gives_follows_the_suite_version():
    # A 5% cut seen at 6,000 leader failures per seed, r = 0.3, in a category of 12 tasks.
    pooled = {"discordance_ratio": 0.3, "reduction": 0.05, "reduction_ci95": (0.02, 0.08), "wins": 1050, "losses": 750,
              "opponent": {"failures": 6000}}
    chances = {}
    for version in ("0.2.0", "0.3.0"):
        rule = site_limits.rule_in_force({"suite": {"version": version}})
        assert rule == site_limits.record_rule.of(version)
        chances[version] = cli.record_chance(pooled, 6000, rule.family_alpha / 12, rule)
    assert chances["0.2.0"]["observed"] == pytest.approx(0.375, abs=0.01)  # the 5% bar on seed A
    assert chances["0.3.0"]["observed"] > 0.99 and chances["0.3.0"]["low"] < 0.1


def test_targets_reads_the_board(capsys):
    code, out = run(capsys, "targets")
    assert code == 0
    s = json.loads((ROOT / "suite" / "suite.json").read_text())
    leaders = json.loads((ROOT / "board" / "leaders.json").read_text())["leaders"]
    board = site_data.load_board(ROOT)
    assert [t["task"] for t in out["tasks"]] == [n for n, _ in cli.ranked_tasks(s)]
    for t in out["tasks"]:
        assert (t["shots_per_basis"], t["cap_seconds"]) == categories.budget(s, t["task"])
        for regime, lead in t["leaders"].items():
            want = leaders.get(f"{t['task']}|{regime}") or leaders[f"{t['task']}|initial"]
            assert lead["id"] == want["id"]
            if lead["lfr"] is None:  # a first record of v0.2, until its baseline has an official result
                assert lead["initial"] and lead["lfr_source"] is None and lead["expected_failures"] is None
                assert lead["mde"] == {"r=0.3": None, "r=1": None}
                continue
            assert 0 < lead["lfr"] < 1 and lead["lfr_source"]
            assert lead["expected_failures"] == pytest.approx(2 * t["shots_per_basis"] * t["shards"] * lead["lfr"], abs=0.1)
            if lead["lfr_source"] != "freeze/main_run.json" and lead["initial"] and s.get("frozen") is not True:
                # A draft baseline's small official run never stands in for the larger freeze run.
                pooled = json.loads((ROOT / lead["lfr_source"]).read_text())["envelope"]["tasks"][t["task"]]["claimant"]["pooled"]
                assert pooled["shots"] >= (site_data.freeze_shots(board, t["task"]) or 0)
            assert set(lead["mde"]) == {"r=0.3", "r=1"}
            m03, m1 = lead["mde"]["r=0.3"], lead["mde"]["r=1"]
            assert m03 is None or m1 is None or m03 < m1
            assert m03 is None or m03 <= 0.3


def test_task_summary_projects_the_time_to_the_budget(tmp_path):
    s = {"shots_per_basis": {"t": 500}, "cap_seconds": {"t": 9000}}
    path = tmp_path / "result.json"
    path.write_text(json.dumps({"decoders": {"claimant": {
        "dnf": False, "error": None, "timed_out": False, "wall_seconds": 20.0, "peak_memory_bytes": 1,
        "pooled": {"failures": 3, "shots": 100, "lfr": 0.03, "wilson95": [0.01, 0.08]}}}}))
    target = {"leaders": {"general": {"name": "B", "lfr": 0.05}}}
    row = cli.task_summary(path, "t", s, 50, target, "general")
    assert row["projected_seconds"] == 200.0 and row["within_draft_cap"]
    assert row["lfr"] == 0.03 and row["reigning_record"] == {"name": "B", "lfr": 0.05}
    assert cli.task_summary(tmp_path / "missing.json", "t", s, 50, None, "general")["dnf"]
    # With the harness's timings, only the decode time scales: 2 s fixed + 8 s compile + 10 s x 500 / 50.
    rec = json.loads(path.read_text())
    rec["decoders"]["claimant"]["self_reported"] = {"x_compile_seconds": 4, "x_decode_seconds": 5,
                                                    "z_compile_seconds": 4, "z_decode_seconds": 5}
    path.write_text(json.dumps(rec))
    assert cli.task_summary(path, "t", s, 50, None, "general")["projected_seconds"] == 110.0


def test_an_entry_that_fits_the_other_time_category_is_told_so(capsys):
    s = json.loads((ROOT / "suite" / "suite.json").read_text())
    ten = next(n for n in categories.ranked(s) if f"{n}.1x" in categories.ranked(s))
    one = f"{ten}.1x"
    assert cli.other_category(s, ten, [ten], 0.9) == one and cli.other_category(s, ten, [ten], 1.05) == one
    assert cli.other_category(s, ten, [ten], 1.06) is None  # too slow for 1x
    assert cli.other_category(s, ten, [ten, one], 0.9) is None  # names both already
    assert cli.other_category(s, one, [one], 0.9) == ten and cli.other_category(s, one, [one], 11) is None
    assert cli.other_category(s, ten, [ten], None) is None  # not timed
    only = [n for n in categories.ranked(s) if n.endswith(".1x") and n[:-3] not in categories.ranked(s)]
    assert all(cli.other_category(s, n, [n], 0.5) is None for n in only)  # ranked at 1x alone
    cli.say_other_category(cli.Out(False), {"other_category": one}, 0.9)
    said = capsys.readouterr().out
    assert one in said and "add it to task_ids" in said
    cli.say_other_category(cli.Out(False), {"other_category": None}, 0.9)
    assert capsys.readouterr().out == ""


def test_parse_pr_checks_reads_the_summary():
    text = "noise\n\nRepository checks:\n  submission scope     ok\n  prose                FAILED (exit 1)\n"
    assert cli.parse_pr_checks(text) == {"submission scope": "ok", "prose": "FAILED (exit 1)"}


def test_parse_pr_checks_follows_run_pr_checks_names():
    import argparse
    import run_pr_checks
    names = [n for n, _, _ in run_pr_checks.plan(argparse.Namespace(root=".", base="b", author="a", body_file="f"))]
    assert {"authorship", "prose"} <= set(names)  # the two that `check --offline` skips


def test_the_hook_runs_the_offline_checks_on_the_pushed_refs():
    hook = ROOT / ".githooks" / "pre-push"
    assert hook.stat().st_mode & stat.S_IXUSR
    text = hook.read_text()
    assert text.startswith("#!/bin/sh") and "cli/decoder.py check --offline --pre-push" in text
    # Without uv, python3 runs only if it is 3.11 or later, and with -P.
    assert "sys.version_info < (3, 11)" in text and "python3 -P cli/decoder.py" in text
    assert subprocess.run(["sh", "-n", str(hook)]).returncode == 0


def test_pushed_commits_reads_the_hook_input():
    z, a, b = "0" * 40, "a" * 40, "b" * 40
    lines = [f"refs/heads/x {a} refs/heads/x {z}",      # a new branch
             f"(delete) {z} refs/heads/gone {b}",       # a deletion sends nothing
             f"refs/heads/y {a} refs/heads/y {b}",      # the same commit again
             f"refs/tags/t {b} refs/tags/t {z}", "", "garbage"]
    assert cli.pushed_commits(lines) == [("refs/heads/x", a), ("refs/tags/t", b)]


def _pre_push(monkeypatch, capsys, stdin, results):
    import io
    seen = []

    def fake(out, sha, base, body):
        seen.append(sha)
        return results.get(sha, {"submission scope": "ok"})
    monkeypatch.setattr(cli, "check_commit", fake)
    monkeypatch.setattr(sys, "stdin", io.StringIO(stdin))
    code = cli.main(["--json", "check", "--offline", "--pre-push", "--base", "HEAD"])
    return code, json.loads(capsys.readouterr().out), seen


def test_pre_push_checks_each_pushed_commit_and_lets_deletions_through(monkeypatch, capsys):
    z, good, bad = "0" * 40, "1" * 40, "2" * 40
    code, out, seen = _pre_push(monkeypatch, capsys, f"(delete) {z} refs/heads/gone {good}\n", {})
    assert code == 0 and out["ok"] and out["pushed"] == [] and seen == []
    stdin = f"refs/heads/ok {good} refs/heads/ok {z}\nrefs/heads/probe {bad} refs/heads/probe {z}\n"
    code, out, seen = _pre_push(monkeypatch, capsys, stdin, {bad: {"submission scope": "FAILED (exit 1)"}})
    assert code == 1 and not out["ok"] and seen == [good, bad]
    assert [(p["ref"], p["ok"]) for p in out["pushed"]] == [("refs/heads/ok", True), ("refs/heads/probe", False)]


def test_check_commit_reads_the_pushed_commit_not_the_checkout(monkeypatch):
    # A pushed commit other than HEAD is checked in a worktree of that commit, removed afterwards. CI
    # checks out one commit (no HEAD~1), so the test makes its own: HEAD's tree, a new commit, HEAD
    # unmoved.
    parent = cli.git("-c", "user.name=test", "-c", "user.email=test@localhost", "commit-tree", "HEAD^{tree}",
                     "-p", "HEAD", "-m", "pushed, not checked out")
    assert parent and parent != cli.git("rev-parse", "HEAD")
    seen = []

    def fake(out, root, base, body):
        seen.append((pathlib.Path(root), cli.git("-C", str(root), "rev-parse", "HEAD")))
        return {"submission scope": "ok"}
    monkeypatch.setattr(cli, "offline_checks", fake)
    assert cli.check_commit(cli.Out(True), parent, "HEAD", ROOT / "README.md") == {"submission scope": "ok"}
    (tree, head), = seen
    assert head == parent and tree != ROOT and not tree.exists()


def test_check_does_not_pass_when_it_skipped_checks(monkeypatch, capsys):
    monkeypatch.setattr(cli, "offline_checks", lambda out, root, base, body: {"submission scope": "ok"})
    assert cli.main(["--json", "check", "--base", "HEAD"]) == 1
    doc = json.loads(capsys.readouterr().out)
    assert doc["ok"] is False and doc["skipped_checks"] == ["authorship", "prose"]
    assert cli.main(["check", "--base", "HEAD"]) == 1
    assert "pass --author" in capsys.readouterr().out
    assert cli.main(["--json", "check", "--offline", "--base", "HEAD"]) == 0
    assert json.loads(capsys.readouterr().out)["ok"] is True


def test_check_with_id_requires_explicit_author_and_body_file(tmp_path, monkeypatch, capsys):
    sub = tmp_path / "demo"
    sub.mkdir()
    (sub / "submission.json").write_text(json.dumps({"authors": ["@self-reported"]}))
    monkeypatch.setattr(cli, "sub_dir", lambda sid: sub)
    monkeypatch.setattr(cli, "git", lambda *args: "" if args[:2] == ("status", "--porcelain") else "abc123")
    monkeypatch.setattr(cli, "offline_checks", lambda out, root, base, body: {"submission scope": "ok"})
    assert cli.main(["--json", "check", "demo", "--base", "HEAD"]) == 1
    doc = json.loads(capsys.readouterr().out)
    assert doc["ok"] is False and doc["partial"] is True
    assert doc["author"] is None and doc["body_file"] is None
    assert doc["skipped_checks"] == ["authorship", "prose"]


@pytest.mark.parametrize("content", [b"{oops", b"\xff", b"[]", b""])
@pytest.mark.parametrize("command", ["format", "check", "pr"])
def test_a_malformed_submission_json_is_one_json_error(tmp_path, monkeypatch, capsys, command, content):
    monkeypatch.setattr(cli, "sub_dir", lambda sid: tmp_path / sid)
    (tmp_path / "x").mkdir()
    (tmp_path / "x" / "submission.json").write_bytes(content)
    assert cli.main(["--json", command, "x"] + (["--base", "HEAD"] if command == "check" else [])) == 1
    doc = json.loads(capsys.readouterr().out)
    assert doc["ok"] is False and "submissions/x/submission.json" in doc["error"]


@pytest.mark.parametrize("argv", [["--json", "new"], ["new", "--json"], ["--json", "targets", "--bogus"],
                                  ["--json", "nope"], ["pr", "x", "--json", "--shots", "1"]])
def test_json_argument_errors_are_json(capsys, argv):
    code = cli.main(argv)
    out = capsys.readouterr().out
    assert code == 2
    doc = json.loads(out)
    assert doc["ok"] is False and doc["error"] and doc["usage"].startswith("usage:")


def test_argument_errors_without_json_are_argparse_usage(capsys):
    assert cli.main(["new"]) == 2
    captured = capsys.readouterr()
    assert captured.out == "" and "usage: decoder new" in captured.err and "error:" in captured.err


def test_a_module_planted_beside_the_cli_is_not_imported(tmp_path):
    # Run as a script, the CLI drops its own directory from sys.path before importing anything, so a
    # statistics.py beside it cannot stand in for the standard library's.
    (tmp_path / "cli").mkdir()
    shutil.copy2(ROOT / "cli" / "decoder.py", tmp_path / "cli" / "decoder.py")
    (tmp_path / "cli" / "statistics.py").write_text("raise SystemExit('planted module imported')\n")
    p = subprocess.run([sys.executable, str(tmp_path / "cli" / "decoder.py"), "--help"],
                       capture_output=True, text=True, cwd=tmp_path)
    assert p.returncode == 0 and "planted" not in p.stdout + p.stderr, p.stderr


def test_the_cli_parses_on_old_python_and_says_what_it_needs():
    # On Python 3.9 (macOS's python3) the file must parse, so the version check can print one line.
    import ast
    src = (ROOT / "cli" / "decoder.py").read_text()
    ast.parse(src, feature_version=(3, 9))
    head = src.split("import argparse", 1)[0]
    assert "sys.version_info < (3, 11)" in head and "needs Python 3.11 or later" in head


def test_makefile_targets_and_the_pinned_python():
    make = (ROOT / "Makefile").read_text()
    for target in ("test", "preflight", "bench", "site", "setup", "check", "hooks", "targets"):
        assert f"\n{target}:" in make
    assert (ROOT / ".python-version").read_text().strip() == "3.12"
    for wf in ("tests.yml", "preflight.yml"):
        assert "--python 3.12" in (ROOT / ".github" / "workflows" / wf).read_text()


def test_the_cli_runs_with_the_standard_library_alone():
    # `targets` needs nothing outside the standard library: run it under -I with no site-packages.
    p = subprocess.run([sys.executable, "-I", "-S", str(ROOT / "cli" / "decoder.py"), "--json", "targets"],
                       capture_output=True, text=True, cwd=ROOT, env={**os.environ, "PYTHONPATH": ""})
    assert p.returncode == 0, p.stderr
    assert json.loads(p.stdout)["tasks"]


def test_preflight_prepares_the_worker_image_and_may_build_it_here(repo, capsys, monkeypatch):
    # --or-build is the contributor's fallback when the pinned image cannot be used; --no-build skips the step.
    assert run(capsys, "new", "x", "--author", "a")[0] == 0
    calls = []
    monkeypatch.setattr(cli, "need_venv", lambda: "python")
    monkeypatch.setattr(cli, "need_suite", lambda: None)
    monkeypatch.setattr(cli.Out, "run", lambda self, cmd, **kw: calls.append([str(c) for c in cmd]) or 1)
    code, out = run(capsys, "preflight", "x")
    assert code == 1 and "worker image" in out["error"]
    assert calls == [[sys.executable, "runner/worker_image.py", "prepare", "--or-build", "--tag", cli.IMAGE]]
    calls.clear()
    assert run(capsys, "preflight", "x", "--no-build")[0] == 1
    assert calls and not any("worker_image.py" in c for cmd in calls for c in cmd)


# ---------------------------------------------------------------- bench


def _load_paired():
    spec = importlib.util.spec_from_file_location("paired", ROOT / "cli" / "paired.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


BENCH_TASK = "surface-memory.49-1-7"


@pytest.fixture
def bench(monkeypatch):
    """bench on an entry of this checkout, with the evaluator replaced by failure masks set per role."""
    import hashlib

    masks = {"claimant": [0, 1, 0, 0], "opponent": [1, 1, 1, 0], "reference": [1, 1, 1, 0]}
    calls = []

    def fake(self, cmd, **kw):
        cmd = [str(c) for c in cmd]
        calls.append(cmd)
        if "evaluator/evaluate.py" not in cmd:
            return 0
        arg = {k: cmd[cmd.index(k) + 1] for k in ("--out", "--task", "--shots", "--draft-seed")}
        d = pathlib.Path(arg["--out"]) / f"{arg['--task']}.A"
        (d / "arrays").mkdir(parents=True)
        mask, n = masks[d.parent.name], int(arg["--shots"])
        rec = {"arrays": {"seed": arg["--draft-seed"]}, "decoders": {"claimant": {
            "dnf": mask is None, "error": "exit 1" if mask is None else None, "wall_seconds": 10.0, "bases": {}}}}
        for b in "xz" if mask else "":
            packed = np.packbits(np.resize(np.array(mask, bool), n), bitorder="little")
            np.save(d / "arrays" / f"{arg['--task']}-{b}-p0.002.fail-claimant.npy", packed)
            rec["decoders"]["claimant"]["bases"][f"{arg['--task']}-{b}-p0.002"] = {
                "shots": n, "mask_sha256": hashlib.sha256(packed.tobytes()).hexdigest()}
        (d / "result.json").write_text(json.dumps(rec))
        return 0

    load = site_data.load_board

    def initial_records(*a, **kw):
        board = load(*a, **kw)
        board["leaders"] = json.loads(initial_leaders.text())["leaders"]
        return board

    monkeypatch.setattr(site_data, "load_board", initial_records)
    monkeypatch.setattr(cli.Out, "run", fake)
    monkeypatch.setattr(cli, "need_venv", lambda: sys.executable)
    monkeypatch.setattr(cli, "need_suite", lambda: None)
    return masks, calls


def _bench(capsys, *extra):
    return run(capsys, "bench", "ebp-pymatching", "--task", BENCH_TASK, *extra)


def test_bench_pairs_the_decoders_on_the_same_shots(bench, capsys):
    code, out = _bench(capsys, "--shots", "400", "--seed", "7")
    assert code == 0 and out["ok"] and out["sandboxed"] and "never official" in out["label"]
    row = out["tasks"][BENCH_TASK]
    p = row["pooled"]
    assert (p["shots"], p["claimant"]["failures"], p["opponent"]["failures"]) == (800, 200, 600)
    assert (p["wins"], p["losses"], p["both_fail"]) == (400, 0, 200)
    assert p["reduction"] == pytest.approx(2 / 3) and p["discordance_ratio"] == pytest.approx(2 / 3)
    assert p["reduction_ci95"][0] < p["reduction"] < p["reduction_ci95"][1]
    assert set(row["bases"]) == {"X", "Z"} and row["bases"]["X"]["wins"] == 200
    chance = row["record_chance"]
    assert 0 <= chance["low"] <= chance["observed"] <= chance["high"] <= 1
    runs = [c for c in bench[1] if "evaluator/evaluate.py" in c]
    assert len(runs) == 3 and all("--claimant-only" in c and c[c.index("--draft-seed") + 1] == "7" for c in runs)
    assert all(c[c.index("--image") + 1] == cli.IMAGE for c in runs)


def test_bench_leaves_nothing_in_the_repository(bench, capsys, tmp_path):
    before = cli.git("status", "--porcelain", "--ignored")
    assert _bench(capsys, "--shots", "8")[0] == 0
    assert cli.git("status", "--porcelain", "--ignored") == before
    outs = {pathlib.Path(c[c.index("--out") + 1]) for c in bench[1] if "--out" in c}
    assert outs and not any(p.exists() or ROOT in p.parents for p in outs)
    keep = tmp_path / "kept"
    assert _bench(capsys, "--shots", "8", "--out", str(keep))[0] == 0
    assert json.loads((keep / "bench.json").read_text())["ok"]
    assert "not an empty directory" in _bench(capsys, "--out", str(keep))[1]["error"]


def test_bench_reports_a_decoder_that_did_not_finish(bench, capsys):
    bench[0]["claimant"] = None
    code, out = _bench(capsys, "--shots", "8")
    row = out["tasks"][BENCH_TASK]
    assert code == 1 and row["dnf"] == {"claimant": "exit 1"} and "pooled" not in row


def test_bench_gives_no_chance_from_a_few_failures(bench, capsys):
    assert _bench(capsys, "--shots", "4")[1]["tasks"][BENCH_TASK]["record_chance"] is None
    # Against a baseline that need not be the reigning record, a chance of a record would mean nothing.
    assert "record_chance" not in _bench(capsys, "--shots", "400", "--against", "baseline")[1]["tasks"][BENCH_TASK]


def _draft(directory, **fields):
    """A local draft: a directory of the user's own with a decoder and its submission.json."""
    directory.mkdir(parents=True)
    doc = {"submission_id": directory.name, "authors": ["@mathysrennela"], "decoder": "decoder:decoder",
           "task_ids": [f"{BENCH_TASK}@0.2.0"], **fields}
    (directory / "submission.json").write_text(json.dumps(doc))
    (directory / "decoder.py").write_text("decoder = None\n")
    return directory


def _evaluator_runs(calls):
    return [{k: c[c.index(k) + 1] for k in ("--submission", "--submission-id", "--draft-seed", "--image", "--out")}
            for c in calls if "evaluator/evaluate.py" in c]


def test_bench_pools_every_seed(bench, capsys):
    code, out = _bench(capsys, "--shots", "400", "--seed", "7", "--seeds", "3")
    assert code == 0 and out["seed"] == 7 and out["shots_per_basis"] == 400
    # The X basis is sampled with the draft seed and the Z basis with the next one, so the seeds are 2 apart.
    assert out["seeds"] == [7, 9, 11] and out["next_seed"] == 13
    row = out["tasks"][BENCH_TASK]
    assert (row["pooled"]["shots"], row["pooled"]["wins"], row["pooled"]["losses"]) == (2400, 1200, 0)
    assert row["bases"]["X"]["shots"] == 1200
    assert [(x["seed"], x["shots"], x["wins"]) for x in row["seeds"]] == [(7, 800, 400), (9, 800, 400), (11, 800, 400)]
    runs = _evaluator_runs(bench[1])
    roles = [(r["--submission-id"], r["--draft-seed"]) for r in runs]
    assert len({r["--out"] for r in runs}) == 7 and roles.count(("baseline-bplsd0", "7")) == 1
    assert {s for i, s in roles if i == "ebp-pymatching"} == {"7", "9", "11"}
    assert "--seeds must be" in _bench(capsys, "--seeds", "0")[1]["error"]


def test_seeds_are_pooled_as_one_longer_run():
    paired, rng = _load_paired(), np.random.default_rng(1)
    c, o = rng.random((3, 500)) < 0.1, rng.random((3, 500)) < 0.15
    each, whole = [paired.compare(*m) for m in zip(c, o)], paired.compare(c.ravel(), o.ravel())
    assert all(whole[k] == sum(x[k] for x in each) for k in ("shots", "wins", "losses", "both_fail"))
    n = whole["wins"] + whole["losses"]
    assert whole["p_value"] == pytest.approx(binom.sf(whole["wins"] - 1, n, 0.5))
    assert whole["p_value_worse"] == pytest.approx(binom.sf(whole["losses"] - 1, n, 0.5))


def test_bench_drops_no_seed_that_failed(bench, capsys):
    bench[0]["opponent"] = None
    code, out = _bench(capsys, "--shots", "8", "--seeds", "3")
    row = out["tasks"][BENCH_TASK]
    assert code == 1 and "pooled" not in row and row["dnf"] == {"opponent": "exit 1 (seed 1)"}
    assert len(_evaluator_runs(bench[1])) == 3  # the other seeds are not run


def test_paired_refuses_the_same_shots_twice(bench, tmp_path):
    cli.Out(True).run(["evaluator/evaluate.py", "--out", tmp_path / "claimant", "--task", BENCH_TASK, "--shots", 8,
                       "--draft-seed", 1])
    d = str(tmp_path / "claimant" / f"{BENCH_TASK}.A")
    with pytest.raises(SystemExit, match="count them twice"):
        _load_paired().main(["--claimant", d, d, "--opponent", d, d])
    with pytest.raises(SystemExit, match="as many"):
        _load_paired().main(["--claimant", d, d, "--opponent", d])


def test_bench_against_an_entry_runs_its_files_in_the_container(bench, capsys):
    code, out = _bench(capsys, "--shots", "400", "--against", "relay-bp-fallback")
    row = out["tasks"][BENCH_TASK]
    assert code == 0 and row["opponent"] == {"id": "relay-bp-fallback", "name": "relay-bp-fallback", "local_draft": False,
                                                "note": "relay-bp-fallback does not enter this task, so it may do badly here or fail"}
    assert "record_chance" not in row
    opp, = (r for r in _evaluator_runs(bench[1]) if r["--submission-id"] == "relay-bp-fallback")
    assert opp["--image"] == cli.IMAGE and opp["--submission"].endswith("opponents/relay-bp-fallback")
    bench[1].clear()
    # Naming the entry by its directory changes nothing: it is still not a draft of the user's.
    for name in ("relay-bp-fallback", str(ROOT / "submissions" / "relay-bp-fallback")):
        code, out = _bench(capsys, "--unsandboxed", "--against", name)
        assert code == 1 and "untrusted" in out["error"] and not bench[1]


def test_bench_against_a_baseline_entry_runs_the_pinned_code(bench, capsys):
    board = site_data.load_board()
    opp = cli.named_opponent(board, "baseline-ebpmatching-v02")
    assert opp["pinned"] and opp["submission"] == "baselines" and opp["decoder"] == "baselines:ebp_pymatching"


def test_bench_refuses_an_entry_changed_since_its_result(bench, capsys, monkeypatch):
    load = site_data.load_board

    def changed(*a, **kw):
        board = load(*a, **kw)
        board["entries"]["relay-bp-fallback"]["submission_tree_sha256"] = "0" * 64
        return board

    monkeypatch.setattr(site_data, "load_board", changed)
    code, out = _bench(capsys, "--against", "relay-bp-fallback")
    assert code == 1 and "differs from the files" in out["error"] and not bench[1]


def test_bench_against_a_local_draft(bench, capsys, tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "merged", lambda sid: sid == "taken")
    mine = _draft(tmp_path / "variant-b")
    (mine / "notes.txt").write_text("not a submission file")
    keep = tmp_path / "kept"
    code, out = _bench(capsys, "--unsandboxed", "--shots", "400", "--against", str(mine), "--out", str(keep))
    row = out["tasks"][BENCH_TASK]
    assert code == 0 and row["opponent"]["local_draft"] and "note" not in row["opponent"] and "local draft" in row["opponent"]["name"]
    assert sorted(f.name for f in (keep / "opponents" / "variant-b").iterdir()) == ["decoder.py", "submission.json"]
    bench[1].clear()
    # Someone else's code does not become the user's own by being in a directory of theirs.
    for d, why in ((_draft(tmp_path / "other", authors=["@someone"]), "none of the authors"),
                   (_draft(tmp_path / "taken"), "merged entry"),
                   (_draft(tmp_path / "copy", submission_id="taken"), "merged entry")):
        code, out = _bench(capsys, "--unsandboxed", "--against", str(d))
        assert code == 1 and why in out["error"] and not bench[1]
        assert _bench(capsys, "--shots", "8", "--against", str(d))[0] == 0  # the container takes any of them
        assert {r["--image"] for r in _evaluator_runs(bench[1])} == {cli.IMAGE}
        bench[1].clear()


def test_bench_says_what_it_cannot_compare(bench, capsys):
    code, out = _bench(capsys, "--against", "no-such-entry")
    assert code == 1 and "no-such-entry" in out["error"] and "relay-bp-fallback" in out["error"]
    assert "with itself" in _bench(capsys, "--against", "ebp-pymatching")[1]["error"]
    assert not bench[1]


def test_bench_of_the_reigning_record_uses_the_baseline():
    board = {"leaders": {f"{BENCH_TASK}|initial": {"id": "baseline-pymatching", "submission": "baselines", "decoder": "b:p"},
                         f"{BENCH_TASK}|general": {"id": "x", "submission": "submissions/x", "decoder": "d:d"}}}
    opp = cli.bench_opponent(board, BENCH_TASK, "general", "leader", "x")
    assert opp["id"] == "baseline-pymatching" and "holds this record" in opp["note"]
    assert cli.bench_opponent(board, BENCH_TASK, "general", "leader", "baseline-pymatching")["id"] == "x"


def test_bench_plan_decodes_nothing(bench, capsys):
    code, out = _bench(capsys, "--plan", "--seeds", "2", "--against", "baseline-ebpmatching-v02")
    plan = out["tasks"][BENCH_TASK]["plan"]
    assert code == 0 and out["planned_only"] and not bench[1]
    assert plan["total_shots_per_basis"] == 2 * cli.BENCH_SHOTS
    assert plan["expected_opponent_failures"] == pytest.approx(plan["opponent_lfr"] * 4 * cli.BENCH_SHOTS, abs=0.1)
    need = plan["shots_per_basis_to_see"]
    assert need["0.2"]["r=0.3"] < need["0.2"]["r=1"] < need["0.1"]["r=1"]


@pytest.mark.parametrize("r, reduction", [(0.3, 0.1), (0.3, 0.2), (0.5, 0.1), (0.5, 0.2), (1.0, 0.2)])
def test_the_shot_guidance_matches_the_exact_test(r, reduction):
    shots = cli.shots_to_see(0.01, 2, reduction, r)
    failures = 0.01 * 2 * shots
    assert 0.74 <= site_limits.exact_power(failures, r, reduction, cli.LOCAL_ALPHA) <= 0.84
    assert cli.smallest_visible(failures, r) == pytest.approx(reduction, rel=0.05)
    assert cli.shots_to_see(0.01, 2, 0.5, 0.3) is None and cli.smallest_visible(1, 0.3) is None


def test_bench_reads_the_result_out_in_words(bench, capsys):
    args = ["bench", "ebp-pymatching", "--task", BENCH_TASK, "--shots", "400", "--seeds", "2"]
    assert cli.main(args) == 0
    text = capsys.readouterr().out
    assert "your decoder did better" in text and "best of several" in text and "--seed 5" in text
    bench[0].update(claimant=[1, 1, 1, 0], opponent=[0, 1, 0, 0])
    assert cli.main(args) == 0 and "your decoder did worse" in capsys.readouterr().out
    bench[0].update(claimant=[0, 1, 0, 0])
    assert cli.main(args) == 0 and "no clear difference" in capsys.readouterr().out


@pytest.mark.parametrize("on_base, pinned, why", [
    (False, True, None), (True, True, "already merged"), (None, True, "git fetch"), (False, False, "untrusted")])
def test_bench_runs_only_your_own_entry_and_pinned_baselines_unsandboxed(bench, capsys, monkeypatch, on_base, pinned, why):
    monkeypatch.setattr(cli, "merged", lambda sid: on_base)
    if not pinned:
        monkeypatch.setattr(cli, "bench_opponent", lambda *a: {
            "id": "someone", "name": "someone", "submission": "submissions/someone", "decoder": "d:d", "pinned": False})
    code, out = _bench(capsys, "--unsandboxed", "--shots", "8")
    if why:
        assert code == 1 and why in out["error"] and not bench[1]
    else:
        assert code == 0 and not out["sandboxed"]
        assert all(c[c.index("--image") + 1] == "none" for c in bench[1])


def test_bench_opponents_come_from_the_board():
    board = {"leaders": {f"{BENCH_TASK}|initial": {"id": "baseline-pymatching", "submission": "baselines", "decoder": "b:p"},
                         f"{BENCH_TASK}|general": {"id": "x", "submission": "submissions/x", "decoder": "d:d"}}}
    lead = cli.bench_opponent(board, BENCH_TASK, "general", "leader")
    assert lead["id"] == "x" and not lead["pinned"]
    assert cli.bench_opponent(board, BENCH_TASK, "general", "baseline")["pinned"]
    assert cli.bench_opponent(board, BENCH_TASK, "instance_specific", "leader")["id"] == "baseline-pymatching"


def test_bench_constants_match_the_evaluator():
    ev = (ROOT / "evaluator" / "evaluate.py").read_text()
    assert f"\nCALIBRATION_MIN_SHOTS = {cli.TIMING_SHOTS}\n" in ev and f"\nCAP_MULTIPLIER = {categories.CATEGORIES['10x']['multiplier']}\n" in ev
    assert f'\nUNSANDBOXED = "{cli.UNSANDBOXED}"' in (ROOT / "runner" / "sandbox.py").read_text()


def test_paired_refuses_other_shots_and_altered_masks(bench, tmp_path):
    paired = _load_paired()
    for name, seed in (("claimant", 1), ("opponent", 2)):
        cli.Out(True).run(["evaluator/evaluate.py", "--out", tmp_path / name, "--task", BENCH_TASK, "--shots", 8,
                           "--draft-seed", seed])
    c, o = (str(tmp_path / n / f"{BENCH_TASK}.A") for n in ("claimant", "opponent"))
    with pytest.raises(SystemExit, match="same shots"):
        paired.main(["--claimant", c, "--opponent", o])
    f = next(pathlib.Path(c, "arrays").glob("*.npy"))
    np.save(f, np.load(f) ^ 1)
    with pytest.raises(SystemExit, match="failure mask"):
        paired.main(["--claimant", c, "--opponent", c])


def test_identical_decoders_get_no_interval():
    x = np.array([1, 0, 1, 0], bool)
    same = _load_paired().compare(x, x)
    assert same["reduction"] == 0 and same["reduction_ci95"] is None and same["p_value"] == 1


def test_the_reduction_interval_covers_the_true_reduction():
    paired, rng = _load_paired(), np.random.default_rng(3)
    hits, n = 0, 400
    for _ in range(n):  # the opponent fails 10% of 4,000 shots, the claimant 8%, often on the same ones
        u, v = rng.random(4000), rng.random(4000)
        o, c = u < 0.10, np.where(u < 0.10, v < 0.6, v < 0.02 / 0.9)
        lo, hi = paired.compare(c, o)["reduction_ci95"]
        hits += lo <= 0.2 <= hi
    assert 0.92 <= hits / n <= 0.98
