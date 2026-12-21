# Provenance: copied from unitaryfoundation/synthesis-challenge
#   path: tests/test_pr_pipeline.py
#   commit: f80f39f50670e658179f6884896e9714d8677693
#   adapted: decoder-challenge's trusted files and owners; the verify_changed cases dropped (the evaluator runs elsewhere);
#     upstream's merge-queue, verifier-timeout, compatibility-sweep and calibrate-caps cases not ported (none of those exist here)
"""Tests for the trusted-checkout pipeline: validator integrity, the check runner and the workflows."""

import json
import pathlib
import re
import shutil
import subprocess

import pytest

import check_submission_scope as scope
import check_validator_integrity as cvi
import run_pr_checks

ROOT = pathlib.Path(__file__).resolve().parent.parent


# --- validator integrity ---

def test_this_tree_matches_its_pin():
    assert cvi.check(str(ROOT)) == 0


def _copy_trusted(tmp_path):
    for rel in cvi.trusted_files(str(ROOT)) + ("verify/validator_manifest.json",):
        dst = tmp_path / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / rel, dst)
    return tmp_path


def test_a_changed_trusted_file_fails_until_re_pinned(tmp_path, capsys):
    root = _copy_trusted(tmp_path)
    (root / "runner" / "sandbox.py").write_text((root / "runner" / "sandbox.py").read_text() + "\n# edited\n")
    assert cvi.check(str(root)) == 1
    assert "runner/sandbox.py: changed" in capsys.readouterr().out
    assert cvi.update(str(root)) == 0
    assert cvi.check(str(root)) == 0


@pytest.mark.parametrize("rel", ["hostile/hostile.py", "runner/helpers/mod.py"])
def test_an_edit_under_hostile_or_a_nested_runner_directory_is_drift(tmp_path, capsys, rel):
    # The hostile suite behind the go/no-go check, and a helper module in a subdirectory of the
    # runner, are pinned like any other trusted file: editing one after it is pinned is drift.
    root = _copy_trusted(tmp_path)
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        path.write_text("x = 1\n")
        assert cvi.update(str(root)) == 0
    path.write_text(path.read_text() + "\n# edited\n")
    capsys.readouterr()
    assert cvi.check(str(root)) == 1
    assert f"{rel}: changed" in capsys.readouterr().out


def test_bytecode_outside_a_cache_is_not_pinned(tmp_path):
    root = _copy_trusted(tmp_path)
    (root / "runner" / "sandbox.cpython-312.pyc").write_bytes(b"\0")
    assert "runner/sandbox.cpython-312.pyc" not in cvi.trusted_files(str(root))
    assert cvi.check(str(root)) == 0


@pytest.mark.parametrize("rel", ["evaluator/__pycache__/stats.cpython-312.pyc", "runner/helper.pyc",
                                 "verify/__pycache__/notes.txt"])
def test_bytecode_tracked_by_git_fails(tmp_path, capsys, rel):
    # .gitignore does not stop `git add -f`: a tracked cache or sourceless .pyc would be imported in place
    # of (or without) a pinned source, so it fails the check rather than being skipped.
    root = _copy_trusted(tmp_path)
    (root / rel).parent.mkdir(parents=True, exist_ok=True)
    (root / rel).write_bytes(b"\0")
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    subprocess.run(["git", "-C", str(root), "add", "-f", "--", rel], check=True)
    capsys.readouterr()
    assert cvi.check(str(root)) == 1
    assert f"{rel}: compiled bytecode tracked by Git" in capsys.readouterr().out


def test_untracked_bytecode_in_a_git_checkout_passes(tmp_path):
    root = _copy_trusted(tmp_path)
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    subprocess.run(["git", "-C", str(root), "add", "-A"], check=True)
    (root / "evaluator" / "__pycache__").mkdir()
    (root / "evaluator" / "__pycache__" / "stats.cpython-312.pyc").write_bytes(b"\0")
    (root / "runner" / "helper.pyc").write_bytes(b"\0")
    assert cvi.check(str(root)) == 0


def test_a_git_checkout_whose_index_cannot_be_read_fails_closed(tmp_path, capsys, monkeypatch):
    # With Git out of reach, tracked bytecode cannot be ruled out: a tree with a .git fails rather than
    # report none. A tree with no .git is not a checkout and tracks nothing, so it still passes.
    root = _copy_trusted(tmp_path)
    monkeypatch.setenv("PATH", "")
    assert cvi.check(str(root)) == 0
    subprocess.run(["/usr/bin/env", "git", "init", "-q", str(root)], check=True,
                   env={"PATH": "/usr/local/bin:/usr/bin:/bin"})
    capsys.readouterr()
    assert cvi.check(str(root)) == 1
    assert "could not list the files Git tracks" in capsys.readouterr().out


def test_re_pinning_only_the_board_cannot_absorb_drift_elsewhere(tmp_path, capsys):
    # The publish job moves a record and re-pins board/leaders.json alone: an edit to the evaluator
    # on main still fails the check afterwards, where a full --update would have pinned it.
    root = _copy_trusted(tmp_path)
    for rel in ("board/leaders.json", "evaluator/evaluate.py"):
        (root / rel).write_text((root / rel).read_text() + "\n")
    assert cvi.main(["--root", str(root), "--update", "--only", "board/leaders.json"]) == 0
    capsys.readouterr()
    assert cvi.check(str(root)) == 1
    out = capsys.readouterr().out
    assert "evaluator/evaluate.py: changed" in out and "board/leaders.json" not in out
    (root / "evaluator" / "evaluate.py").write_text((ROOT / "evaluator" / "evaluate.py").read_text())
    assert cvi.check(str(root)) == 0


@pytest.mark.parametrize("argv, needle", [
    (["--update", "--only", "README.md"], "is not a trusted file"),
    (["--update", "--only", "evaluator/gone.py"], "is not a trusted file"),
])
def test_re_pinning_only_refuses_other_files(tmp_path, capsys, argv, needle):
    root = _copy_trusted(tmp_path)
    before = (root / "verify" / "validator_manifest.json").read_text()
    assert cvi.main(["--root", str(root), *argv]) == 1
    assert needle in capsys.readouterr().out
    assert (root / "verify" / "validator_manifest.json").read_text() == before


def test_only_goes_with_update():
    with pytest.raises(SystemExit):
        cvi.main(["--only", "board/leaders.json"])


@pytest.mark.parametrize("rel", [".github/workflows/evil.yaml", ".github/actions/a/action.yml", "verify/sub/mod.py",
                                 "verify/extra.json", "evaluator/new.py", "runner/new.py", "container/extra.txt",
                                 "evaluator/sub/mod.py", "runner/sub/mod.py", "container/sub/extra.txt",
                                 "hostile/new.py", "baselines/helper.py", "baselines/sub/mod.py", "suite/helper.py",
                                 "suite/extra.json", "freeze/helper.py", "cli/statistics.py", "cli/sub/mod.py",
                                 "GNUmakefile", "makefile"])
def test_any_new_trusted_file_must_be_pinned(tmp_path, capsys, rel):
    root = _copy_trusted(tmp_path)
    (root / rel).parent.mkdir(parents=True, exist_ok=True)
    (root / rel).write_text("x\n")
    assert cvi.check(str(root)) == 1
    assert f"{rel}: not pinned" in capsys.readouterr().out


def test_the_trusted_files_are_pinned():
    files = cvi.trusted_files(str(ROOT))
    for rel in (".github/workflows/pr-checks.yml", ".github/workflows/tests.yml", ".github/CODEOWNERS",
                "schemas/submission.schema.json", "schemas/PINS.json", "verify/run_pr_checks.py",
                "evaluator/evaluate.py", "evaluator/stats.py", "runner/sandbox.py", "runner/worker.py",
                "container/Dockerfile", "container/requirements.txt", "suite/suite.json",
                "suite/tasks/MANIFEST.json", "suite/build.py", "baselines/baselines.py", "board/leaders.json",
                "site/build.py", "site/site_refs.py", "site/site_exports.py", "refs.bib",
                "suite/requirements-build.in", "suite/requirements-build.txt", "hostile/hostile.py",
                "hostile/jit.py", "freeze/main_run.json", "tests/requirements.in", "tests/requirements.txt",
                "freeze/params.json", "freeze/timing.py", "freeze/plan.py", "freeze/d1.py",
                "cli/decoder.py", "Makefile", ".githooks/pre-push"):
        assert rel in files, rel
        assert scope.is_critical(rel), rel


@pytest.mark.parametrize("rel", ["suite/tasks/x.stim", "suite/tasks/x.dem", "suite/tasks/x.emlint.json",
                                 "board/attempts.json", "tests/conftest.py", "tests/test_new.py"])
def test_generated_tasks_the_attempt_ledger_and_test_code_are_not_pinned(tmp_path, rel):
    # suite/build.py writes the circuits and models (only their MANIFEST.json is pinned); the publish
    # job updates board/attempts.json on every results pull request; the tests job runs the pull
    # request's own test code, conftest.py included, by design.
    root = _copy_trusted(tmp_path)
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("x\n")
    assert rel not in cvi.trusted_files(str(root))
    assert cvi.check(str(root)) == 0


def test_a_planted_cli_module_and_gnumakefile_are_flagged(tmp_path, capsys):
    # The CLI would import a module planted beside it, and GNU make reads GNUmakefile before Makefile:
    # both are trusted files the moment they appear, so a branch adding them fails until re-pinned.
    root = _copy_trusted(tmp_path)
    (root / "cli" / "statistics.py").write_text("raise SystemExit('planted')\n")
    (root / "GNUmakefile").write_text("all:\n\ttrue\n")
    assert cvi.check(str(root)) == 1
    out = capsys.readouterr().out
    assert "cli/statistics.py: not pinned" in out and "GNUmakefile: not pinned" in out


@pytest.mark.parametrize("package", ["suite/json/__init__.py", "freeze/json/__init__.py"])
def test_a_planted_package_beside_the_suite_or_freeze_scripts_is_flagged(tmp_path, capsys, package):
    # suite/build.py and freeze/plan.py have their own directory first on sys.path, so a package there
    # named json shadows the standard library's: it is a trusted file, and a branch adding it fails.
    root = _copy_trusted(tmp_path)
    (root / package).parent.mkdir(parents=True)
    (root / package).write_text("raise SystemExit('planted')\n")
    assert package in cvi.trusted_files(str(root))
    assert cvi.check(str(root)) == 1
    assert f"{package}: not pinned" in capsys.readouterr().out


@pytest.mark.parametrize("rel", ["suite/tasks/json/__init__.py", "suite/tasks/sub/x.stim", "suite/tasks/helper.py",
                                 "freeze/sub/main_run.json"])
def test_only_the_generated_tasks_are_left_out_of_the_suite(tmp_path, rel):
    # Only the circuits, models and emlint reports directly under suite/tasks/ are build output.
    root = _copy_trusted(tmp_path)
    (root / rel).parent.mkdir(parents=True, exist_ok=True)
    (root / rel).write_text("x\n")
    assert rel in cvi.trusted_files(str(root))
    assert cvi.check(str(root)) == 1


def test_makefile_names_are_matched_by_case(tmp_path):
    # On a case-insensitive file system, Makefile must not also be listed as makefile or GNUmakefile.
    root = _copy_trusted(tmp_path)
    files = cvi.trusted_files(str(root))
    assert "Makefile" in files and "makefile" not in files and "GNUmakefile" not in files


def test_removing_a_trusted_file_fails_even_when_unpinned(tmp_path, capsys):
    root = _copy_trusted(tmp_path)
    (root / "verify" / "check_submission_scope.py").unlink()
    assert cvi.check(str(root)) == 1
    manifest = root / "verify" / "validator_manifest.json"
    m = json.loads(manifest.read_text())
    del m["files"]["verify/check_submission_scope.py"]
    manifest.write_text(json.dumps(m))
    capsys.readouterr()
    assert cvi.check(str(root)) == 1
    assert "verify/check_submission_scope.py: missing from tree" in capsys.readouterr().out


def test_caches_and_the_manifest_itself_are_not_pinned(tmp_path):
    root = _copy_trusted(tmp_path)
    (root / "verify" / "__pycache__").mkdir()
    (root / "verify" / "__pycache__" / "x.pyc").write_bytes(b"\0")
    files = cvi.trusted_files(str(root))
    assert "verify/validator_manifest.json" not in files and not any("__pycache__" in f for f in files)
    assert cvi.check(str(root)) == 0


def test_a_grown_trusted_set_is_reported(tmp_path, capsys):
    root = _copy_trusted(tmp_path)
    (root / "verify" / "check_new.py").write_text("print('hi')\n")
    cvi.update(str(root))
    capsys.readouterr()
    assert cvi.check(str(root)) == 0
    assert "verify/check_new.py: added to the trusted files by this change" in capsys.readouterr().out


# --- check runner ---

def test_maintainers_are_the_codeowners():
    assert run_pr_checks.maintainers(ROOT / ".github" / "CODEOWNERS") == ["mathysrennela", "vprusso"]


@pytest.mark.parametrize("text, expected", [
    # Only the catch-all line names maintainers; a path's owner is not one.
    ("*  @Alice @bob\n/docs/ @docs-writer\n", ["alice", "bob"]),
    # Later lines take precedence in CODEOWNERS, so the last catch-all line counts.
    ("* @old\n* @new\n", ["new"]),
    # A team cannot be resolved offline, and an invalid login is skipped, not passed on.
    ("* @org/team @a- @-a @a--b @ok-1 alice@example.org\n", ["ok-1"]),
    ("* @org/team\n", []),
    ("# * @commented\n/submissions/\n", []),
    ("* @alice # @trailing-comment\n", ["alice"]),
])
def test_maintainers_come_from_the_catch_all_line_only(tmp_path, text, expected):
    path = tmp_path / "CODEOWNERS"
    path.write_text(text)
    assert run_pr_checks.maintainers(path) == expected


def test_codeowners_has_a_catch_all_and_leaves_only_submissions_unowned():
    lines = [line.split() for line in (ROOT / ".github" / "CODEOWNERS").read_text().splitlines()
             if line.strip() and not line.startswith("#")]
    assert lines == [["*", "@mathysrennela", "@vprusso"], ["/submissions/"]]


def test_every_planned_check_exists_and_is_trusted():
    args = type("A", (), {"root": "x", "base": "origin/main", "author": "a", "body_file": "b"})()
    trusted = cvi.trusted_files(str(ROOT))
    planned = [script for _, script, _ in run_pr_checks.plan(args)]
    assert "check_pr_duplicates.py" in planned
    for script in planned:
        assert (ROOT / "verify" / script).is_file() and f"verify/{script}" in trusted


def test_runner_fails_a_missing_check_and_reports_every_failure(tmp_path, monkeypatch, capsys):
    args = type("A", (), {"root": "x", "base": "origin/main", "author": "a", "body_file": "b"})()
    plan = run_pr_checks.plan(args)
    # In this fake checkout the first check fails, the second passes and every later one is missing.
    (tmp_path / plan[0][1]).write_text("import sys; sys.exit(1)\n")
    (tmp_path / plan[1][1]).write_text("import sys; sys.exit(0)\n")
    monkeypatch.setattr(run_pr_checks, "HERE", tmp_path)
    monkeypatch.setattr(run_pr_checks, "maintainers", lambda path: ["someone"])
    code = run_pr_checks.main(["--root", "r", "--author", "a", "--body-file", "b"])
    out = capsys.readouterr().out
    assert code == 1
    assert plan[0][0] in out and "FAILED (exit 1)" in out
    assert plan[1][0] in out and "  ok" in out
    assert "is missing from the trusted checkout" in out


# --- the workflows' trust boundary ---

WORKFLOWS = sorted((ROOT / ".github" / "workflows").glob("*.y*ml"))


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda p: p.name)
def test_workflow_trust_boundary(path):
    text = path.read_text()
    # pull_request_target runs with the base repository's token and context. It is allowed only in
    # pr-checks.yml, whose checks job treats the pull request as data (test_pr_checks_target_job_runs_no_pr_code).
    if path.name != "pr-checks.yml":
        assert "pull_request_target" not in text
    assert re.search(r"^permissions:\n  contents: read\n", text, re.M), "default permissions must be read-only"
    for uses in re.findall(r"uses:\s*(\S+)", text):
        assert re.fullmatch(r"[\w.-]+/[\w.-]+@[0-9a-f]{40}", uses), f"action not pinned by commit: {uses}"
    assert text.count("persist-credentials: false") == text.count("actions/checkout@")
    assert "enable-cache: true" not in text
    assert text.count("enable-cache: false") == text.count("astral-sh/setup-uv@")
    assert "${{ secrets." not in text
    # Untrusted event text reaches scripts only through the environment.
    for field in ("github.event.pull_request.body", "github.event.pull_request.title", "github.head_ref"):
        for line in text.splitlines():
            if field in line:
                assert re.match(r"\s+[A-Z_]+: \$\{\{ " + re.escape(field) + r" \}\}$", line), line


def test_the_checks_job_runs_only_trusted_code():
    text = (ROOT / ".github" / "workflows" / "pr-checks.yml").read_text()
    job = text.split("\n  checks:\n", 1)[1].split("\n  sweep:\n", 1)[0]
    assert "path: submitted" in job and "git worktree add --detach ../trusted" in job
    for line in job.splitlines():
        if line.strip().startswith(("run:", "python3 ")):
            assert "../submitted/" not in line.split("--root")[0], line
    assert "working-directory: submitted" in job.split("git worktree add")[0].split("- name:")[-1]
    assert job.count("working-directory: trusted") == 1


def test_the_repository_checks_get_the_jobs_read_only_token():
    # The duplicate check compares with the other open pull requests only when it has a token. The job's own
    # github.token is not a secret, so the trust boundary above (no `${{ secrets.`) still holds.
    text = (ROOT / ".github" / "workflows" / "pr-checks.yml").read_text()
    step = text.split("- name: repository checks (from trusted/)\n", 1)[1].split("\n        run: |", 1)[0]
    assert "GH_TOKEN: ${{ github.token }}" in step
    assert "${{ secrets." not in text


def test_the_drift_workflow_runs_only_in_this_repository():
    text = (ROOT / ".github" / "workflows" / "drift.yml").read_text()
    assert "if: github.repository == 'unitaryfoundation/decoder-challenge'" in text


def test_pr_checks_target_job_runs_no_pr_code():
    # The checks job runs on pull_request_target, so the workflow file is always the base branch's
    # copy and a pull request cannot stub the job that reports `checks` on it (issue #75). It may
    # only check the pull request out as data: at its exact head commit, without credentials, with
    # read-only permissions and no secrets, and every check runs from trusted/ against ../submitted.
    text = (ROOT / ".github" / "workflows" / "pr-checks.yml").read_text()
    on = text.split("\non:\n", 1)[1].split("\npermissions:", 1)[0]
    assert re.search(r"^  pull_request_target:\n", on, re.M) and not re.search(r"^  pull_request:", on, re.M)
    job = text.split("\n  checks:\n", 1)[1].split("\n  sweep:\n", 1)[0]
    assert "    if: github.event_name == 'pull_request_target'\n" in job
    assert "    permissions:\n      contents: read\n      pull-requests: read" in job
    assert ": write" not in job and "${{ secrets." not in job
    assert "ref: ${{ github.event.pull_request.head.sha }}" in job
    assert job.count("persist-credentials: false") == job.count("actions/checkout@") == 1
    # Code runs only from trusted/: every step that runs a command works in trusted/ or only uses git
    # and printf in submitted/, and no command names a file inside submitted/ to run.
    for step in job.split("      - ")[1:]:
        run = step.split("run:", 1)[1] if "run:" in step else ""
        if "working-directory: submitted" in step:
            assert "python" not in run and "bash " not in run and "sh " not in run, step
    assert not re.search(r"(python3?|bash|sh|source|\.)\s+\.\./submitted", job)
    assert "python3 verify/run_pr_checks.py --root ../submitted" in job
