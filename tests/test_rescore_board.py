"""The weekly re-score of the board: a good archive, a tampered one, a missing one, and the workflow's issue step."""

import json
import os
import pathlib
import subprocess
import textwrap

import pytest

from test_archive_rescore import archive, evaluate, one_observable, run, TIDS  # noqa: F401  (fixtures)

import rescore_board as R

ROOT = pathlib.Path(__file__).resolve().parent.parent
WORKFLOWS = ROOT / ".github" / "workflows"
needs_suite = pytest.mark.skipif(not (ROOT / "suite" / "tasks" / f"{TIDS[0]}.dem").exists(),
                                 reason="the suite is not built")


@pytest.fixture(autouse=True)
def local_releases(tmp_path, monkeypatch):
    """Releases are read from a local directory, and a retry does not wait."""
    (tmp_path / "releases").mkdir()
    monkeypatch.setattr(R, "RELEASES", (tmp_path / "releases").as_uri() + "/")
    monkeypatch.setattr(R.time, "sleep", lambda s: None)


def test_the_extras_of_a_result_are_re_scored_with_it(tmp_path, monkeypatch):
    for d in ("results", "extras"):
        (tmp_path / "board" / d).mkdir(parents=True)
        (tmp_path / "board" / d / "t.json").write_text(json.dumps({"submission_id": "t", "of": d}))
    monkeypatch.setattr(R, "check_run", lambda path, run, n: ["bad"] if run["of"] == "extras" else [])
    got = R.check_record(tmp_path / "board" / "results" / "t.json")
    assert got["problems"] == ["held-out codes and reported-only tasks: bad"] and not got["passed"]


@pytest.fixture
def board(run, tmp_path, capsys):  # noqa: F811
    """A board with one result, t, whose archive is published."""
    sha = archive(run, tmp_path / "releases" / "t.tar.gz", capsys)["sha256"]
    rec = {"submission_id": "t", "envelope": json.loads((run / "envelope.json").read_text()),
           "arrays_archive": {"url": R.RELEASES + "t.tar.gz", "sha256": sha}}
    (tmp_path / "board" / "results").mkdir(parents=True)
    save(tmp_path, rec)
    return rec


def save(root, rec):
    (root / "board" / "results" / f"{rec['submission_id']}.json").write_text(json.dumps(rec))


def outcome(root, code):
    """Run the script, check its exit code, and return (results, the report's text or None)."""
    js, md = root / "rescore.json", root / "rescore.md"
    assert R.main(["--root", str(root), "--json", str(js), "--report", str(md), "--run-url", "https://example.org/r"]) == code
    return json.loads(js.read_text())["results"], md.read_text() if md.exists() else None


@needs_suite
def test_a_good_archive_passes_and_writes_no_report(board, tmp_path):
    results, text = outcome(tmp_path, 0)
    assert results == {"t": {"passed": True, "problems": [], "envelopes": [board["envelope"]["envelope_sha256"]]}}
    assert text is None


@needs_suite
def test_a_changed_envelope_fails(board, tmp_path):
    board["envelope"]["bar"] = 0.01
    save(tmp_path, board)
    results, text = outcome(tmp_path, 1)
    assert "the rescored bar differs from the published envelope" in results["t"]["problems"]
    assert "the published envelope does not match its own envelope_sha256" in text


@needs_suite
def test_a_fresh_seed_pair_run_is_checked_against_its_own_archive(board, tmp_path):
    good = {k: board[k] for k in ("envelope", "arrays_archive")}
    board["fresh_seed_pair_runs"] = [good, {**good, "arrays_archive": None}]
    save(tmp_path, board)
    results, _ = outcome(tmp_path, 1)
    assert results["t"]["problems"] == ["fresh-seed-pair run 2: the result links no archive, so it cannot be re-scored"]
    assert len(results["t"]["envelopes"]) == 3


def test_a_tampered_archive_fails_and_is_never_opened(board, tmp_path, monkeypatch):
    monkeypatch.setattr(R, "rescore", lambda *a: pytest.fail("a tampered archive was opened"))
    with open(tmp_path / "releases" / "t.tar.gz", "ab") as fh:
        fh.write(b"x")
    results, text = outcome(tmp_path, 1)
    assert "SHA-256" in results["t"]["problems"][0] and board["arrays_archive"]["sha256"] in text
    assert text.endswith("<!-- rescore: t -->\n") and "https://example.org/r" in text


def test_a_missing_archive_fails_after_every_try(board, tmp_path, monkeypatch):
    tries = []
    real = R.urllib.request.urlopen
    monkeypatch.setattr(R.urllib.request, "urlopen", lambda *a, **k: (tries.append(1), real(*a, **k))[1])
    (tmp_path / "releases" / "t.tar.gz").unlink()
    results, _ = outcome(tmp_path, 1)
    assert "could not be downloaded" in results["t"]["problems"][0] and len(tries) == R.TRIES


@pytest.mark.parametrize("link, why", [(None, "links no archive"), ({"url": "https://example.org/a", "sha256": "0"}, "not a release asset"),
                                       ({"url": None, "sha256": "0"}, "links no archive")])
def test_a_result_without_an_archive_of_this_repository_fails(board, tmp_path, link, why):
    board["arrays_archive"] = link
    save(tmp_path, board)
    assert why in outcome(tmp_path, 1)[0]["t"]["problems"][0]


def test_an_oversized_archive_is_refused(board, tmp_path, monkeypatch):
    monkeypatch.setattr(R, "MAX_BYTES", 10)
    assert "larger than 10 bytes" in outcome(tmp_path, 1)[0]["t"]["problems"][0]


def test_a_crash_in_the_evaluator_is_a_problem(tmp_path):
    (tmp_path / "bad.json").write_text("{")
    assert "stopped with exit code 1" in R.rescore(tmp_path / "none", tmp_path / "bad.json", 0)[0]


@pytest.mark.parametrize("files", [{}, {"t.json": "{"}])
def test_an_unreadable_board_is_an_error_not_a_failed_result(tmp_path, files):
    (tmp_path / "board" / "results").mkdir(parents=True)
    for name, text in files.items():
        (tmp_path / "board" / "results" / name).write_text(text)
    assert R.main(["--root", str(tmp_path), "--json", str(tmp_path / "j"), "--report", str(tmp_path / "r")]) == 2
    assert not (tmp_path / "j").exists() and not (tmp_path / "r").exists()


def step(workflow, name):
    """The shell script of the step called ``name``."""
    text = (WORKFLOWS / workflow).read_text().split(f"- name: {name}\n")[1]
    return textwrap.dedent(text.split("run: |\n")[1].split("\n      - ")[0])


def sh(script, tmp_path, gh, **env):
    """Run a step with a stub gh that logs its arguments. The answers it gives are the case branches in ``gh``."""
    (tmp_path / "bin").mkdir()
    stub = tmp_path / "bin" / "gh"
    stub.write_text(f'#!/bin/bash\necho "$*" >> "{tmp_path}/log"\ncase "$*" in\n{gh}\nesac\n')
    stub.chmod(0o755)
    subprocess.run(["bash", "-e", "-c", script], check=True,
                   env={**os.environ, "PATH": f"{tmp_path / 'bin'}:{os.environ['PATH']}", "RUNNER_TEMP": str(tmp_path),
                        "REPO": "o/r", "TITLE": "T", **env})
    return (tmp_path / "log").read_text()


@pytest.mark.parametrize("found, before, want, never", [
    ("", "", "issue create", "issue edit"),
    ("7", "old\n<!-- rescore: a,b -->", "issue edit 7", "issue comment"),
    ("7", "old\n<!-- rescore: a -->", "issue comment 7", "issue create")])
def test_the_issue_step(tmp_path, found, before, want, never):
    (tmp_path / "rescore").mkdir()
    (tmp_path / "rescore" / "rescore.md").write_text(R.report({s: {"passed": False, "problems": ["p"]} for s in "ab"}))
    gh = f'  "issue list"*) echo "{found}" ;;\n  "issue view"*) echo "{before}" ;;'
    log = sh(step("rescore.yml", "open or update the issue"), tmp_path, gh)
    assert want in log and never not in log


def test_the_site_reads_only_runs_a_pull_request_cannot_start(tmp_path):
    script = step("site.yml", "fetch the last weekly re-score")
    assert 'select(.event == "schedule" or .event == "workflow_dispatch")' in script and "branch=main" in script
    log = sh(script, tmp_path, '  "api "*) echo 42 ;;')
    assert "run download 42 --repo o/r --name rescore" in log


def test_the_job_that_writes_issues_runs_no_repository_code():
    text = (WORKFLOWS / "rescore.yml").read_text()
    first, report = text.split("\n  report:\n")
    assert "issues: write" not in first and "issues: write" in report
    assert "checkout" not in report and "python" not in report
    assert "pull_request" not in text and "workflows: [rescore]" in (WORKFLOWS / "site.yml").read_text()
