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

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("decoder_cli", ROOT / "cli" / "decoder.py")
cli = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cli)

import check_submissions_format as fmt  # noqa: E402  (verify/ is on the path, see conftest.py)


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
    code, out = run(capsys, "pr", "x", "--tries", "Whether a second BP pass helps.")
    body = out["body"]
    assert code == 0 and "<!--" not in body and "-->" not in body
    labels = [label for label, _ in cli.template_fields() if label]
    assert labels and all(f"**{label}**" in body for label in labels)
    assert "**What does this entry try?** Whether a second BP pass helps." in body
    assert "`decoder:decoder`" in body and "`general`" in body and "`qldpc-memory.72-12-6`" in body
    assert "Belief propagation, then something clever." in body
    assert "**AI assistance:** none" in body
    assert "<" not in body.replace("<id>", "")  # no template placeholder is left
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


def test_pr_reports_the_preflight(repo, capsys):
    run(capsys, "new", "x", "--author", "a", "--method", "m.")
    pf = repo / "build" / "preflight" / "x"
    pf.mkdir(parents=True)
    (pf / "preflight.json").write_text(json.dumps({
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
    for r in cli.DISCORDANCE:
        assert cli.mde(5300 * r, r) == pytest.approx(0.063, abs=0.001)
    assert cli.mde(1000, 0.3) < cli.mde(100, 0.3) < cli.mde(100, 1.0)
    assert cli.mde(0, 0.3) is None and cli.mde(None, 1.0) is None
    assert cli.mde(1, 1.0) is None  # no reduction up to 100% is detectable


def test_targets_reads_the_board(capsys):
    code, out = run(capsys, "targets")
    assert code == 0
    s = json.loads((ROOT / "suite" / "suite.json").read_text())
    leaders = json.loads((ROOT / "board" / "leaders.json").read_text())["leaders"]
    assert [t["task"] for t in out["tasks"]] == [n for n, _ in cli.ranked_tasks(s)]
    for t in out["tasks"]:
        assert t["shots_per_basis"] == s["shots_per_basis"][t["task"]]
        assert t["cap_seconds"] == s["cap_seconds"][t["task"]]
        for regime, lead in t["leaders"].items():
            want = leaders.get(f"{t['task']}|{regime}") or leaders[f"{t['task']}|initial"]
            assert lead["id"] == want["id"]
            assert 0 < lead["lfr"] < 1 and lead["lfr_source"]
            assert lead["expected_failures"] == pytest.approx(2 * t["shots_per_basis"] * lead["lfr"], abs=0.1)
            assert set(lead["mde"]) == {"r=0.3", "r=1"}
            m03, m1 = lead["mde"]["r=0.3"], lead["mde"]["r=1"]
            assert m03 is None or m1 is None or m03 < m1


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


def test_the_hook_runs_the_offline_checks():
    hook = ROOT / ".githooks" / "pre-push"
    assert hook.stat().st_mode & stat.S_IXUSR
    text = hook.read_text()
    assert text.startswith("#!/bin/sh") and "cli/decoder.py check --offline" in text
    assert subprocess.run(["sh", "-n", str(hook)]).returncode == 0


def test_makefile_targets_and_the_pinned_python():
    make = (ROOT / "Makefile").read_text()
    for target in ("test", "preflight", "site", "setup", "check", "hooks", "targets"):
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
