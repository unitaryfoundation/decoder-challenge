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


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """A copy of what `new`, `format` and `pr` read, with the CLI pointed at it."""
    for rel in ("suite/suite.json", "suite/tasks/MANIFEST.json", ".github/pull_request_template.md"):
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
    assert doc["task_ids"] == [f"{t}@0.1.0" for t in tasks if t.startswith("qldpc-memory.")]
    # The model is written in the spelling the authorship check accepts.
    assert doc["provenance"]["agent_model"] == "Claude Opus 4.8" and doc["provenance"]["agent_harness"] == "h"
    assert "claims" not in doc
    # The stub is a sinter.Decoder bound at the name the envelope gives.
    assert "class Decoder(sinter.Decoder)" in (d / "decoder.py").read_text()


def test_new_selects_tracks_tasks_and_claims(repo, capsys):
    code, out = run(capsys, "new", "both", "--author", "a", "--track", "all")
    assert code == 0 and out["submission"]["track_id"] == "all"
    assert len(out["submission"]["task_ids"]) == len(cli.ranked_tasks())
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


def test_mde_matches_the_rules():
    # RULES.md, "Shot budgets": about 6.3% at F = 5,300 r, whatever r is.
    for r in site_limits.DISCORDANCE:
        assert site_limits.mde(5300 * r, r) == pytest.approx(0.063, abs=0.001)
    assert site_limits.mde(1000, 0.3) < site_limits.mde(100, 0.3) < site_limits.mde(100, 1.0)
    assert site_limits.mde(0, 0.3) is None and site_limits.mde(None, 1.0) is None
    assert site_limits.mde(1, 1.0) is None  # no reduction up to 100% is detectable


@pytest.mark.parametrize("failures", [20, 50, 100, 200, 500, 2000])
def test_mde_never_exceeds_r(failures):
    # The relative reduction is (wins - losses) / F <= r: an MDE above r cannot occur and is None.
    for r in site_limits.DISCORDANCE:
        m = site_limits.mde(failures, r)
        assert m is None or m <= r
    assert site_limits.mde(35, 0.3) is None and site_limits.mde(35, 1.0) is not None


@pytest.mark.parametrize("failures, r", [(41, 0.3), (41, 1.0), (55, 0.3), (79, 1.0), (300, 0.3), (300, 1.0)])
def test_mde_has_80_percent_power_under_the_evaluators_test(failures, r):
    # RULES.md, "Significant records", with its thresholds written out: p <= 0.01 / 4 and a cut of at
    # least 5% on seed A, p <= 0.05 on seed B, and a cut of at least 5% on both seeds together.
    delta, seeds = site_limits.mde(failures, r), 40_000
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
        assert site_limits.mde(at, r) == pytest.approx(site_limits.mde(at + 1, r), rel=0.03)


def test_targets_reads_the_board(capsys):
    code, out = run(capsys, "targets")
    assert code == 0
    s = json.loads((ROOT / "suite" / "suite.json").read_text())
    leaders = json.loads((ROOT / "board" / "leaders.json").read_text())["leaders"]
    board = site_data.load_board(ROOT)
    assert [t["task"] for t in out["tasks"]] == [n for n, _ in cli.ranked_tasks(s)]
    for t in out["tasks"]:
        assert t["shots_per_basis"] == s["shots_per_basis"][t["task"]]
        assert t["cap_seconds"] == s["cap_seconds"][t["task"]]
        for regime, lead in t["leaders"].items():
            want = leaders.get(f"{t['task']}|{regime}") or leaders[f"{t['task']}|initial"]
            assert lead["id"] == want["id"]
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

sys.path.insert(0, str(ROOT / "evaluator"))
import evaluate  # noqa: E402

TASK = "qldpc-memory.72-12-6"
CONTRIBUTED = {"id": "someone-else", "submission": str(ROOT / "submissions" / "someone-else"), "decoder": "decoder:decoder"}


@pytest.fixture
def bench(tmp_path, monkeypatch, capsys):
    """`bench mine` with every decode replaced: `fails` maps an entry id to the shots it fails in (X, Z),
    or to an error result. Records which decoder ran in which image."""
    entry = tmp_path / "mine"
    entry.mkdir()
    (entry / "decoder.py").write_text("raise SystemExit('never imported here')\n")
    (entry / "submission.json").write_text(json.dumps({
        "task_ids": [f"{TASK}@0.1.0"], "decoder": "decoder:decoder", "training_regime": "general"}))
    monkeypatch.setattr(cli, "sub_dir", lambda sid: entry)
    monkeypatch.setattr(cli, "need_venv", lambda: sys.executable)
    monkeypatch.setattr(cli, "in_venv", lambda: True)
    monkeypatch.setattr(cli.signal, "signal", lambda *a: None)  # the tests' own handlers stay
    monkeypatch.setattr(cli, "refuse_unsandboxed", lambda sid: None)

    class Bench:
        fails, ran, commands, wall = {}, [], [], {}

    def sample(tid, shots, seed):
        return np.zeros((shots, 1), np.uint8), np.zeros((shots, 1), np.uint8), 1

    def decode_entry(run, who, tids, dets, cap):
        Bench.ran.append((who["id"], run.image, len(dets[tids[0]]), cap))
        f = Bench.fails.get(who["id"], ((), ()))
        wall = Bench.wall.get(who["id"], 10.0)
        base = {"status": "exited", "error": None, "wall_seconds": wall, "peak_memory_bytes": None,
                "self_reported": {"x_compile_seconds": 1, "z_compile_seconds": 1, "x_decode_seconds": (wall - 4) / 2,
                                  "z_decode_seconds": (wall - 4) / 2}}
        if isinstance(f, dict):
            return {**base, "preds": None, "self_reported": None, **f}
        preds = {}
        for tid, shots in zip(tids, f):
            p = np.zeros((len(dets[tid]), 1), bool)
            p[[i for i in shots if i < len(p)]] = True
            preds[tid.split("-")[-2]] = p
        return {**base, "preds": preds}
    monkeypatch.setattr(evaluate, "sample", sample)
    monkeypatch.setattr(evaluate, "decode_entry", decode_entry)
    monkeypatch.setattr(cli.Out, "run", lambda self, cmd, **kw: Bench.commands.append([str(c) for c in cmd]) or 0)
    Bench.fails, Bench.ran, Bench.commands, Bench.wall = {}, [], [], {}

    def go(*argv):
        code = cli.main(["--json", "bench", "mine", *argv])
        cap = capsys.readouterr()
        return code, json.loads(cap.out), cap.err
    Bench.go = staticmethod(go)
    return Bench


def test_bench_reports_the_evaluators_statistics(bench):
    # Opponent: 60 failures in X and 40 in Z. The entry shares 40 and 30 of them, and fails 5 and 5 others.
    bench.fails = {"baseline-bposd0": (range(60), range(40)),
                   "mine": ([*range(40), *range(100, 105)], [*range(30), *range(100, 105)])}
    code, out, text = bench.go("--shots", "500")
    row = out["tasks"][TASK]
    assert code == 0 and out["ok"] and out["label"] == "draft" and out["official"] is False
    assert "not an official result" in out["notice"] and "local draft data" in text
    stats, own, pair = evaluate.stats, row["entry_result"], row["paired"]
    assert (own["pooled"]["failures"], own["pooled"]["shots"]) == (80, 1000)
    assert own["pooled"]["wilson95"] == pytest.approx(stats.wilson(80, 1000))
    assert own["bases"]["X"]["wilson95"] == pytest.approx(stats.wilson(45, 500))
    assert (pair["wins"], pair["losses"], pair["both_fail"]) == (30, 10, 70)
    assert pair["p_value"] == stats.mcnemar_one_sided(30, 10)
    assert pair["relative_reduction"] == pytest.approx(0.2) and pair["discordance_ratio"] == pytest.approx(0.4)
    lo, hi = pair["relative_reduction_ci95"]
    assert lo < 0.2 < hi <= 0.4
    assert [(row["paired_bases"][b]["wins"], row["paired_bases"][b]["losses"]) for b in "XZ"] == [(20, 5), (10, 5)]
    # The projection is site_limits' power at the official budget, not at the bench's shots.
    failures = site_limits.expected_failures(site_data.load_board(ROOT), TASK)
    pr = row["projection"]
    assert pr["expected_failures"] == failures
    assert pr["chance"] == site_limits.record_power(failures, 0.4, pair["relative_reduction"])
    assert pr["chance_range"] == [site_limits.record_power(failures, 0.4, d) if d > 0 else 0.0 for d in (lo, hi)]
    assert pr["mde"] == site_limits.mde(failures, pair["discordance_ratio"])


def test_the_projected_chance_at_the_mde_is_80_percent():
    m = site_limits.mde(800, 0.4)
    pair = {"wins": 50, "losses": 20, "discordance_ratio": 0.4, "relative_reduction": m, "relative_reduction_ci95": [-0.1, m]}
    pr = cli.bench_projection(pair, {"reigning_record": True}, 800)
    assert pr["chance"] == pytest.approx(site_limits.POWER, abs=1e-6)
    assert pr["chance_range"] == [0.0, pr["chance"]]


def test_bench_projects_the_time_against_serial_bplsd0(bench):
    # 2 s fixed, 2 s compile, and decoding: 6 s for the reference's 300 shots, 60 s for the entry's 400.
    bench.fails = {"baseline-bposd0": (range(20), ())}
    bench.wall = {"mine": 64.0}
    _, out, text = bench.go("--shots", "400")
    t = out["tasks"][TASK]["timing"]
    full = cli.suite()["shots_per_basis"][TASK]
    assert t["serial_shots_per_basis"] == 300 and t["budget_shots_per_basis"] == full
    assert t["serial_projected_seconds"] == pytest.approx(4 + 6 / 300 * full)
    assert t["projected_seconds"] == pytest.approx(4 + 60 / 400 * full)
    assert t["ratio_to_serial"] == pytest.approx(t["projected_seconds"] / t["serial_projected_seconds"])
    assert t["within_cap"] and t["cap_ratio"] == evaluate.CAP_MULTIPLIER and "OVER THE CAP" not in text
    bench.wall = {"mine": 400.0}
    _, out, text = bench.go("--shots", "400")
    assert not out["tasks"][TASK]["timing"]["within_cap"] and "OVER THE CAP" in text


def test_bench_zero_failures_give_no_reduction_and_no_chance(bench):
    bench.fails = {"mine": ([3], ())}
    code, out, text = bench.go("--shots", "100")
    row = out["tasks"][TASK]
    assert code == 0 and row["opponent_result"]["pooled"]["cp_upper95"] == evaluate.stats.clopper_pearson_upper(0, 200)
    assert row["paired"]["relative_reduction"] is None and row["paired"]["discordance_ratio"] is None
    assert row["projection"]["chance"] is None and "failed on none" in row["projection"]["reason"]
    assert "not projected" in text and "no failures: rate below" in text
    # Neither fails: the same, with a p-value of 1.
    bench.fails = {}
    row = bench.go("--shots", "100")[1]["tasks"][TASK]
    assert row["paired"]["p_value"] == 1.0 and row["projection"]["chance"] is None


def test_bench_too_few_discordant_shots_give_no_chance(bench):
    # Eight wins and no loss cannot reject at 0.0025, whatever the reduction; nine can.
    for wins, projected in ((8, False), (9, True)):
        bench.fails = {"baseline-bposd0": (range(10), ()), "mine": (range(wins, 10), ())}
        pr = bench.go("--shots", "100")[1]["tasks"][TASK]["projection"]
        assert (pr["chance"] is not None) == projected
        assert projected or "8 discordant" in pr["reason"] and "fewer than 9" in pr["reason"]
    # An opponent that fails the very same shots leaves nothing to compare.
    bench.fails = {"baseline-bposd0": (range(10), ()), "mine": (range(10), ())}
    row = bench.go("--shots", "100")[1]["tasks"][TASK]
    assert row["paired"]["discordance_ratio"] == 0 and row["paired"]["relative_reduction_ci95"] is None
    assert row["projection"]["chance"] is None


@pytest.mark.parametrize("result, timed_out", [
    ({"status": "timeout", "error": "no result within the 600 s cap"}, True),
    ({"status": "exited", "error": "exit 1: boom"}, False)])
def test_bench_without_a_result_reports_no_rate(bench, result, timed_out):
    bench.fails = {"mine": result}
    code, out, text = bench.go("--shots", "100")
    row = out["tasks"][TASK]
    assert code == 1 and not out["ok"]
    assert row["entry_result"]["dnf"] and row["entry_result"]["timed_out"] == timed_out
    assert "pooled" not in row["entry_result"]
    assert row["paired"] is None and row["projection"] is None and row["timing"] is None
    assert "baseline-bposd0" not in [r[0] for r in bench.ran]  # nothing to compare with: not run
    assert "no result, so no failure rate" in text and result["error"] in text
    assert ("the local time limit" in text) == timed_out


def test_bench_opponent_without_a_result(bench):
    bench.fails = {"mine": (range(5), ()), "baseline-bposd0": {"status": "timeout", "error": "no result"}}
    code, out, _ = bench.go("--shots", "100")
    row = out["tasks"][TASK]
    assert code == 1 and row["paired"] is None and row["entry_result"]["pooled"]["failures"] == 5
    assert row["timing"] and row["no_comparison"] == "the opponent gave no result"


def test_bench_stops_when_the_time_reference_fails(bench):
    bench.fails = {"baseline-bplsd0": {"status": "exited", "error": "exit 1"}}
    code, out, _ = bench.go("--shots", "100")
    assert code == 1 and "time reference" in out["error"] and len(bench.ran) == 1


def test_bench_against_a_baseline_projects_no_record(bench):
    bench.fails = {"baseline-bplsd0": (range(40), range(40)), "mine": (range(10), range(10))}
    _, out, _ = bench.go("--shots", "400", "--against", "bplsd0")
    row = out["tasks"][TASK]
    assert row["paired"]["wins"] == 60 and not row["opponent"]["reigning_record"]
    assert row["projection"]["chance"] is None and "reigning record" in row["projection"]["reason"]
    # The reference is the opponent here: it runs once, on every shot.
    assert [(r[0], r[2]) for r in bench.ran] == [("baseline-bplsd0", 400), ("mine", 400)]
    # Named by its id, the reigning record is still the reigning record.
    assert bench.go("--shots", "100", "--against", "baseline-bposd0")[1]["tasks"][TASK]["opponent"]["reigning_record"]
    code, out, _ = bench.go("--against", "pymatching")  # not a baseline of this track
    assert code == 1 and "bplsd0, bposd0" in out["error"]


def test_bench_runs_in_the_container_by_default(bench):
    code, out, _ = bench.go("--shots", "50")
    assert code == 0 and {image for _, image, _, _ in bench.ran} == {cli.IMAGE}
    assert bench.commands == [[sys.executable, "runner/worker_image.py", "prepare", "--or-build", "--tag", cli.IMAGE]]
    bench.commands.clear()
    bench.go("--shots", "50", "--no-build")
    assert bench.commands == []


def test_bench_unsandboxed_runs_only_the_entry_and_pinned_baselines_outside(bench, monkeypatch):
    none = evaluate.sandbox.UNSANDBOXED
    _, out, text = bench.go("--shots", "50", "--unsandboxed")
    assert {image for _, image, _, _ in bench.ran} == {none} and bench.commands == []
    assert "outside the container" in text and not out["tasks"][TASK]["entry_result"]["sandboxed"]
    # A reigning record that someone contributed stays in the container.
    monkeypatch.setattr(evaluate, "leader_for", lambda task, regime: dict(CONTRIBUTED))
    bench.ran.clear()
    _, out, text = bench.go("--shots", "50", "--unsandboxed")
    assert {who: image for who, image, _, _ in bench.ran} == {
        "baseline-bplsd0": none, "mine": none, "someone-else": cli.IMAGE}
    assert "someone-else is a contributed entry, so it stays in the container" in text
    assert out["tasks"][TASK]["opponent_result"]["sandboxed"]
    # Without the worker image, the command refuses rather than run it here.
    monkeypatch.setattr(cli.Out, "run", lambda self, cmd, **kw: 1)
    bench.ran.clear()
    code, out, _ = bench.go("--shots", "50", "--unsandboxed")
    assert code == 1 and "contributed entry, which runs only in the container" in out["error"] and bench.ran == []


@pytest.mark.parametrize("entry", [
    CONTRIBUTED, {**CONTRIBUTED, "decoder": "baselines:bposd"},
    {"id": "x", "submission": str(ROOT / "baselines"), "decoder": "other:decoder"}])
def test_only_pinned_baselines_are_trusted(monkeypatch, entry):
    monkeypatch.setattr(evaluate, "leader_for", lambda task, regime: dict(entry))
    assert not cli.bench_opponent(evaluate, cli.suite(), TASK, "general", "leader")["trusted"]
    assert cli.bench_opponent(evaluate, cli.suite(), TASK, "general", "bposd0")["trusted"]


def test_bench_refuses_to_run_a_merged_entry_outside_the_container(monkeypatch, capsys):
    # The entry is read from the base branch, so --unsandboxed never runs another author's merged decoder.
    monkeypatch.setattr(cli, "default_base", lambda: "HEAD")
    monkeypatch.setattr(evaluate, "decode_entry", lambda *a: pytest.fail("a decoder ran"))
    code, out = run(capsys, "bench", "ebp-pymatching", "--unsandboxed")
    assert code == 1 and "untrusted and runs only in the worker container" in out["error"]
    assert cli.refuse_unsandboxed("a-new-draft") is None
    # With no base branch to tell, it refuses as well.
    monkeypatch.setattr(cli, "default_base", lambda: "origin/no-such-branch")
    assert "git fetch" in cli.refuse_unsandboxed("a-new-draft")
    # A path is not an id: it would name a merged entry the base branch check does not see.
    assert "not a submission id" in run(capsys, "bench", "./ebp-pymatching", "--unsandboxed")[1]["error"]


def test_bench_seeds_are_apart_from_the_evaluators_and_the_freezes(monkeypatch):
    sys.path.insert(0, str(ROOT / "freeze"))
    import common
    drawn = []
    monkeypatch.setattr(evaluate.secrets, "randbits", lambda bits: drawn.append(bits) or 0)
    evaluate.fresh_seed()
    top = max(common.SEED_RANGES.values()) + (2 ** 32 + 1) * 10_000_000  # seed_for: 32 hashed bits x 10^7 + chunk
    seeds = {cli.bench_seed(t["id"], n) for t in cli.suite()["tasks"] for n in range(50)}
    assert len(seeds) == 50 * len(cli.suite()["tasks"])  # no two tasks, bases or --seed values share one
    assert min(seeds) >= cli.BENCH_SEED_BASE >= 2 ** drawn[0] > top
    assert max(seeds) < 2 ** 64  # what Stim accepts


def test_bench_reruns_itself_under_the_venv(monkeypatch):
    # The CLI runs with the standard library alone; bench needs .venv's stim and scipy.
    calls = []

    def execv(path, cmd):
        calls.append((path, cmd))
        raise SystemExit(3)  # the real one never returns
    monkeypatch.setattr(cli.os, "execv", execv)
    monkeypatch.setattr(cli, "need_venv", lambda: "/venv/python")
    monkeypatch.setattr(cli, "need_suite", lambda: None)
    monkeypatch.setattr(cli, "in_venv", lambda: False)
    argv = ["--json", "bench", "ebp-pymatching", "--shots", "5"]
    with pytest.raises(SystemExit) as e:
        cli.main(argv)
    assert e.value.code == 3
    assert calls == [("/venv/python", ["/venv/python", str(ROOT / "cli" / "decoder.py"), *argv])]


@pytest.mark.parametrize("argv", [["--shots", "0"], ["--seed", "-1"], ["--shots", "x"]])
def test_bench_refuses_bad_numbers(capsys, argv):
    code, out = run(capsys, "bench", "x", *argv)
    assert code == 2 and argv[0] in out["error"]
