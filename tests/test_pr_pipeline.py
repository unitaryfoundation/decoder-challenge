# Provenance: copied from unitaryfoundation/synthesis-challenge
#   path: tests/test_pr_pipeline.py
#   commit: f80f39f50670e658179f6884896e9714d8677693
#   adapted: decoder-challenge's trusted files and owners; the verify_changed cases dropped (the evaluator runs elsewhere);
#     upstream's merge-queue, verifier-timeout, compatibility-sweep and calibrate-caps cases not ported (none of those exist here)
"""Tests for the trusted-checkout pipeline: validator integrity, the check runner and the workflows."""

import json
import os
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


def _case_insensitive(directory):
    """Whether ``directory``'s file system ignores case: a probe file is found under its other-case name."""
    probe = directory / "case-probe"
    probe.write_text("")
    try:
        return (directory / "CASE-PROBE").exists()
    finally:
        probe.unlink()


@pytest.mark.parametrize("rel", [".github/workflows/evil.yaml", ".github/actions/a/action.yml", "verify/sub/mod.py",
                                 "verify/extra.json", "evaluator/new.py", "runner/new.py", "container/extra.txt",
                                 "evaluator/sub/mod.py", "runner/sub/mod.py", "container/sub/extra.txt",
                                 "hostile/new.py", "baselines/helper.py", "baselines/sub/mod.py", "suite/helper.py",
                                 "suite/extra.json", "freeze/helper.py", "cli/statistics.py", "cli/sub/mod.py",
                                 "GNUmakefile", "makefile"])
def test_any_new_trusted_file_must_be_pinned(tmp_path, capsys, rel):
    if rel == "makefile" and _case_insensitive(tmp_path):
        pytest.skip("case-insensitive file system (macOS, say): writing makefile would overwrite Makefile")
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
                "runner/worker_image.py", ".github/workflows/publish-image.yml",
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
    # pr-checks.yml, and there only in the exact shape pr_checks_violations allows.
    if path.name == "pr-checks.yml":
        assert pr_checks_violations(text) == []
    else:
        assert "pull_request_target" not in text
    assert re.search(r"^permissions:\n  contents: read\n", text, re.M), "default permissions must be read-only"
    # A workflow of this repository, called by its path, runs at the caller's own commit: one caller, one callee.
    local = ["./.github/workflows/official.yml"] * 2 if path.name == "official-baselines.yml" else []
    assert re.findall(r"uses:\s*(\./\S*)", text) == local
    for uses in re.findall(r"uses:\s*(?!\./)(\S+)", text):
        assert re.fullmatch(r"[\w.-]+/[\w.-]+@[0-9a-f]{40}", uses), f"action not pinned by commit: {uses}"
    assert text.count("persist-credentials: false") == text.count("actions/checkout@")
    assert "enable-cache: true" not in text
    assert text.count("enable-cache: false") == text.count("astral-sh/setup-uv@")
    # The one secret: the results App's key, in the environment that only official.yml's publish job names
    # (tests/test_official_workflow.py holds it there).
    # official-baselines.yml passes it to the call that publishes, so both files also have a `secrets:` key.
    secrets = (["secrets:", "secrets.RESULTS_APP_PRIVATE_KEY"]
               if path.name in ("official.yml", "official-baselines.yml") else [])
    assert re.findall(r"\bsecrets\b[^\s}]*", re.sub(r"#.*", "", text)) == secrets
    # Untrusted event text reaches scripts only through the environment.
    for field in ("github.event.pull_request.body", "github.event.pull_request.title", "github.head_ref"):
        for line in text.splitlines():
            if field in line:
                assert re.match(r"\s+[A-Z_]+: \$\{\{ " + re.escape(field) + r" \}\}$", line), line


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


# --- pr-checks.yml: the only workflow on pull_request_target ---
#
# The checks job runs with the base repository's context and checks out the pull request's head commit,
# so it must treat that tree as data (issue #75). No YAML parser is installed for the tests, so this reads
# the file's structure from its indentation, strictly: any line it does not expect is a violation, and so
# is any key, step, input or command outside the allowlist below. A change to the job means a change here.

PR_CHECKS = ROOT / ".github" / "workflows" / "pr-checks.yml"
_KEY = re.compile(r"(?P<key>[A-Za-z0-9_-]+):(?:[ ](?P<value>.*))?")
_ON = {"pull_request_target": {"types": "[opened, synchronize, reopened, edited]"}, "push": {"branches": "[main]"}}
_CHECKOUT_WITH = {
    "path": "submitted",
    "ref": "${{ github.event.pull_request.head.sha }}",
    "fetch-depth": "0",
    "persist-credentials": "false",
    "allow-unsafe-pr-checkout": "true",
}
_CAPTURE_ENV = {
    "PR_BODY": "${{ github.event.pull_request.body }}",
    "PR_BASE": "${{ github.base_ref }}",
    "PR_AUTHOR": "${{ github.event.pull_request.user.login }}",
}
_CAPTURE_RUN = """\
printf '%s' "$PR_BODY" > "$RUNNER_TEMP/pr_body.md"
printf '%s' "$PR_BASE" > "$RUNNER_TEMP/pr_base"
printf '%s' "$PR_AUTHOR" > "$RUNNER_TEMP/pr_author\""""
_MERGE_RUN = """\
base=$(cat "$RUNNER_TEMP/pr_base")
git worktree add --detach ../trusted "origin/$base"
git --attr-source="origin/$base" -c user.name=pr-checks -c user.email=pr-checks@localhost \\
  merge --quiet --no-edit "origin/$base" \\
  || { echo "::error::the pull request does not merge cleanly into $base"; exit 1; }"""
_CHECKS_RUN = """\
BASE=$(cat "$RUNNER_TEMP/pr_base")
PR_AUTHOR=$(cat "$RUNNER_TEMP/pr_author")
export GIT_ATTR_SOURCE="origin/$BASE"
if [ -f verify/run_pr_checks.py ]; then
  python3 verify/run_pr_checks.py --root ../submitted --base "origin/$BASE" \\
    --author "$PR_AUTHOR" --body-file "$RUNNER_TEMP/pr_body.md"
elif [ -f verify/validator_manifest.json ]; then
  echo "::error::verify/run_pr_checks.py is missing from the trusted checkout"
  exit 1
else
  echo "the base branch has no checks yet (no verify/validator_manifest.json); skipping"
fi"""
# (step name, {key: expected value}); "with" and "env" map to their exact inputs, "uses" to a pattern.
_CHECKS_STEPS = [
    ("check out the submitted tree (data only, never run)",
     {"uses": re.compile(r"actions/checkout@[0-9a-f]{40}"), "with": _CHECKOUT_WITH}),
    ("capture the PR body, base and author", {"env": _CAPTURE_ENV, "run": _CAPTURE_RUN}),
    ("check out the trusted tree (base branch), and merge it into the submitted tree",
     {"working-directory": "submitted", "run": _MERGE_RUN}),
    # The job's own read-only token, for the duplicate check's listing of other open pull requests (#96).
    ("repository checks (from trusted/)",
     {"working-directory": "trusted", "env": {"GH_TOKEN": "${{ github.token }}"}, "run": _CHECKS_RUN}),
]
_BANNED = [
    (re.compile(r"submodules"), "submodules"),
    (re.compile(r"\blfs\b"), "lfs"),
    (re.compile(r"id-token"), "id-token"),
    (re.compile(r"hooksPath", re.I), "hooksPath"),
    (re.compile(r"PYTHONPATH"), "PYTHONPATH"),
    (re.compile(r"\bmake\b"), "make"),
    (re.compile(r"\bpip3?\b"), "pip"),
    (re.compile(r"\b(cd|pushd)\s+[\"']?(\.\./)?submitted"), "cd into submitted/"),
    (re.compile(r"(^|\s)-C\s*[\"']?(\.\./)?submitted"), "-C into submitted/"),
    (re.compile(r":\s*write\b"), "write permission"),
    (re.compile(r"secrets\."), "secret"),
]


def _scalar(value):
    """A scalar's text without a trailing comment."""
    return re.sub(r"\s+#.*$", "", value or "").strip()


def _indent(line):
    return len(line) - len(line.lstrip(" "))


def _mapping(lines, where, out):
    """{key: (value, child lines)} for a block mapping whose entries all sit at the first line's indent.

    Appends a violation to ``out`` for a line it cannot read, a duplicate key or an odd indent.
    """
    result = {}
    if not lines:
        return result
    ind = _indent(lines[0])
    key = None
    for line in lines:
        if _indent(line) > ind and key is not None:
            result[key][1].append(line)
            continue
        m = _KEY.fullmatch(line[ind:]) if _indent(line) == ind else None
        if not m:
            out.append(f"{where}: unexpected line {line.strip()!r}")
            key = None
            continue
        key = m["key"]
        if key in result:
            out.append(f"{where}: duplicate key {key!r}")
        result[key] = (m["value"] or "", [])
    for k, (value, children) in result.items():
        if children and _indent(children[0]) != ind + 2:
            out.append(f"{where}.{k}: unexpected indent")
    return result


def _sequence(lines, where, out):
    """The block mappings of a block sequence (`- key: ...` items at the first line's indent)."""
    items = []
    if not lines:
        return items
    ind = _indent(lines[0])
    for line in lines:
        if _indent(line) == ind and line[ind:].startswith("- "):
            items.append([" " * (ind + 2) + line[ind + 2:]])
        elif _indent(line) > ind + 1 and items:
            items[-1].append(line)
        else:
            out.append(f"{where}: unexpected line {line.strip()!r}")
    return [_mapping(item, f"{where}[{i}]", out) for i, item in enumerate(items)]


def _block(value, children, where, out):
    """The text of a `|` block scalar, dedented, with its comment and blank lines left out."""
    if value != "|":
        out.append(f"{where}: must be a `|` block, not {value!r}")
        return None
    ind = min((_indent(c) for c in children), default=0)
    return "\n".join(c[ind:] for c in children if not c.strip().startswith("#"))


def _flat(entry, where, out):
    """{key: value} for a mapping of plain scalars, such as `with:` or `env:`."""
    value, children = entry
    if _scalar(value):
        out.append(f"{where}: must be a block mapping, not {value!r}")
    found = {}
    for k, (v, grand) in _mapping(children, where, out).items():
        if grand:
            out.append(f"{where}.{k}: must be a plain value")
        found[k] = _scalar(v)
    return found


def _expect_keys(mapping, keys, where, out):
    if set(mapping) != set(keys):
        out.append(f"{where}: keys {sorted(mapping)}, expected exactly {sorted(keys)}")


def pr_checks_violations(text):
    """Every way ``text`` (pr-checks.yml) departs from the allowed shape, as a list of messages.

    The jobs are exactly `checks` and `sweep`; `sweep` runs only on push; `checks` has exactly the steps
    of _CHECKS_STEPS, each with exactly its keys, inputs, environment and commands; the workflow and job
    permissions are exactly read-only as now; and nothing names a submodule, LFS, an OIDC token, a hooks
    path, PYTHONPATH, make, pip, a secret, a write permission or a cd or -C into submitted/.
    """
    out = []
    lines = [line.rstrip() for line in text.splitlines()]
    if any("\t" in line for line in lines):
        out.append("tab in the file")
    lines = [line for line in lines if line.strip() and not line.lstrip().startswith("#")]
    code = "\n".join(lines)
    for pattern, what in _BANNED:
        if pattern.search(code):
            out.append(f"names {what}")
    top = _mapping(lines, "<top>", out)
    _expect_keys(top, ("name", "on", "permissions", "concurrency", "jobs"), "<top>", out)

    if "on" in top:
        on = _mapping(top["on"][1], "on", out)
        if _scalar(top["on"][0]):
            out.append("on: must be a block mapping")
        _expect_keys(on, _ON, "on", out)
        for event, settings in _ON.items():
            if event in on and _flat(on[event], f"on.{event}", out) != settings:
                out.append(f"on.{event}: expected exactly {settings}")
    if "permissions" in top and _flat(top["permissions"], "permissions", out) != {"contents": "read"}:
        out.append("permissions: the workflow's must be exactly contents: read")

    jobs = _mapping(top["jobs"][1], "jobs", out) if "jobs" in top else {}
    _expect_keys(jobs, ("checks", "sweep"), "jobs", out)

    if "sweep" in jobs:
        sweep = _mapping(jobs["sweep"][1], "sweep", out)
        _expect_keys(sweep, ("if", "runs-on", "timeout-minutes", "steps"), "sweep", out)
        if _scalar(sweep.get("if", ("",))[0]) != "github.event_name == 'push'":
            out.append("sweep: must run only on push (if: github.event_name == 'push')")

    if "checks" in jobs:
        checks = _mapping(jobs["checks"][1], "checks", out)
        _expect_keys(checks, ("if", "runs-on", "timeout-minutes", "permissions", "steps"), "checks", out)
        if _scalar(checks.get("if", ("",))[0]) != "github.event_name == 'pull_request_target'":
            out.append("checks: must run only on pull_request_target")
        if _scalar(checks.get("runs-on", ("",))[0]) != "ubuntu-24.04":
            out.append("checks: must run on ubuntu-24.04 (git 2.40 or later, for --attr-source)")
        if "permissions" in checks and (_flat(checks["permissions"], "checks.permissions", out)
                                        != {"contents": "read", "pull-requests": "read"}):
            out.append("checks.permissions: must be exactly contents: read and pull-requests: read")
        steps = _sequence(checks["steps"][1], "checks.steps", out) if "steps" in checks else []
        names = [_scalar(step.get("name", ("",))[0]) for step in steps]
        if names != [name for name, _ in _CHECKS_STEPS]:
            out.append(f"checks.steps: names {names}, expected exactly {[name for name, _ in _CHECKS_STEPS]}")
        for step, (name, expected) in zip(steps, _CHECKS_STEPS):
            where = f"checks.steps[{name}]"
            _expect_keys(step, ("name", *expected), where, out)
            for key, want in expected.items():
                if key not in step:
                    continue
                value, children = step[key]
                if key in ("with", "env"):
                    got = _flat(step[key], f"{where}.{key}", out)
                    if got != want:
                        out.append(f"{where}.{key}: {got}, expected exactly {want}")
                elif key == "run":
                    got = _block(value, children, f"{where}.run", out)
                    if got is not None and got != want:
                        out.append(f"{where}.run: the commands differ from the allowed text")
                elif isinstance(want, re.Pattern):
                    if children or not want.fullmatch(_scalar(value)):
                        out.append(f"{where}.{key}: {_scalar(value)!r} does not match {want.pattern}")
                elif children or _scalar(value) != want:
                    out.append(f"{where}.{key}: {_scalar(value)!r}, expected {want!r}")
    return out


def test_pr_checks_has_the_allowed_shape():
    assert pr_checks_violations(PR_CHECKS.read_text()) == []


_EXTRA_JOB = """
  again:
    if: github.event_name == 'pull_request_target'
    runs-on: ubuntu-24.04
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
        with:
          ref: ${{ github.event.pull_request.head.sha }}
          persist-credentials: false
      - run: python3 cli/decoder.py check
"""
_CHECKS_HEADER = "      - name: repository checks (from trusted/)\n"
_RUN_CALL = "            python3 verify/run_pr_checks.py --root ../submitted"
_MERGE_LINE = '          git --attr-source="origin/$base" -c user.name=pr-checks -c user.email=pr-checks@localhost \\\n'
# (id, old, new): each edit, applied to the real file, must be reported. The first eleven are the edits
# the review of #98 found passing every test.
MUTATIONS = [
    ("step that cds into submitted", _CHECKS_HEADER,
     "      - name: try it\n        run: (cd ../submitted && python3 cli/decoder.py check)\n" + _CHECKS_HEADER),
    ("pip install from submitted", _RUN_CALL,
     "            pip install -r ../submitted/tests/requirements.txt\n" + _RUN_CALL),
    ("make -C submitted", _RUN_CALL, "            make -C ../submitted check\n" + _RUN_CALL),
    ("PYTHONPATH on the checks", _RUN_CALL, _RUN_CALL.replace("python3", "PYTHONPATH=../submitted python3")),
    ("make setup in submitted", '          base=$(cat "$RUNNER_TEMP/pr_base")\n',
     '          base=$(cat "$RUNNER_TEMP/pr_base")\n          make setup\n'),
    ("submodules on the checkout", "          fetch-depth: 0\n", "          fetch-depth: 0\n          submodules: recursive\n"),
    ("lfs on the checkout", "          fetch-depth: 0\n", "          fetch-depth: 0\n          lfs: true\n"),
    ("hooksPath on the merge", "-c user.name=pr-checks", "-c core.hooksPath=.githooks -c user.name=pr-checks"),
    ("merge removed", _MERGE_LINE + '            merge --quiet --no-edit "origin/$base" \\\n'
     '            || { echo "::error::the pull request does not merge cleanly into $base"; exit 1; }\n', ""),
    ("id-token at the workflow level", "permissions:\n  contents: read\n",
     "permissions:\n  contents: read\n  id-token: write\n"),
    ("a second job on pull_request_target", "        run: python3 verify/check_result_bindings.py --root .\n",
     "        run: python3 verify/check_result_bindings.py --root .\n" + _EXTRA_JOB),
    # Beyond the review's list.
    ("attributes from the pull request again", '--attr-source="origin/$base" ', ""),
    ("prose check reads the pull request's attributes", '          export GIT_ATTR_SOURCE="origin/$BASE"\n', ""),
    ("credentials persisted", "          persist-credentials: false\n          # checkout refuses",
     "          persist-credentials: true\n          # checkout refuses"),
    ("contents write on the job", "      contents: read\n      pull-requests: read",
     "      contents: write\n      pull-requests: read"),
    ("another checkout input", "          fetch-depth: 0\n", "          fetch-depth: 0\n          clean: false\n"),
    ("a different action", "uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1\n        with:\n          path",
     "uses: someone/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1\n        with:\n          path"),
    ("shell override on a step", "        working-directory: trusted\n",
     "        working-directory: trusted\n        shell: python {0}\n"),
    ("checks working in submitted", "        working-directory: trusted\n", "        working-directory: submitted\n"),
    ("sweep on every event", "    if: github.event_name == 'push'\n", ""),
    ("pull_request trigger added", "  push:\n    branches: [main]\n",
     "  push:\n    branches: [main]\n  pull_request:\n"),
    ("flow-style job", "\n  sweep:\n", "\n  extra: {runs-on: ubuntu-24.04}\n  sweep:\n"),
    ("a secret in the environment", "          PR_AUTHOR: ${{ github.event.pull_request.user.login }}\n",
     "          PR_AUTHOR: ${{ github.event.pull_request.user.login }}\n          TOKEN: ${{ secrets.GITHUB_TOKEN }}\n"),
]


@pytest.mark.parametrize("old,new", [m[1:] for m in MUTATIONS], ids=[m[0] for m in MUTATIONS])
def test_pr_checks_guard_reports_each_unsafe_edit(old, new):
    text = PR_CHECKS.read_text()
    assert text.count(old) == 1, "the mutation no longer applies to pr-checks.yml; update it"
    assert pr_checks_violations(text.replace(old, new)) != []


def _merge_step():
    """The merge step's commands, as the checks job runs them."""
    return dict(_CHECKS_STEPS)["check out the trusted tree (base branch), and merge it into the submitted tree"]["run"]


def _git_at_least(*want):
    m = re.search(r"(\d+)\.(\d+)", subprocess.run(["git", "--version"], capture_output=True, text=True).stdout)
    return m is not None and tuple(map(int, m.groups())) >= want


def _union_pr(tmp_path):
    """A clone-like repo on a pull request that conflicts with main and adds `merge=union` for that file."""
    repo = tmp_path / "submitted"
    repo.mkdir()

    def git(*args):
        subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", *args], cwd=repo, check=True,
                       capture_output=True)

    git("init", "-q", "-b", "main")
    (repo / "pins.txt").write_text("a\n")
    git("add", "-A")
    git("commit", "-q", "-m", "base")
    git("checkout", "-q", "-b", "pr")
    (repo / "pins.txt").write_text("a\npr\n")
    (repo / ".gitattributes").write_text("pins.txt merge=union\n")
    (repo / "notes.md").write_text("an added line\n")
    git("add", "-A")
    git("commit", "-q", "-m", "pr")
    git("checkout", "-q", "main")
    (repo / "pins.txt").write_text("a\nmain\n")
    git("commit", "-q", "-am", "main moved")
    git("update-ref", "refs/remotes/origin/main", "main")
    git("checkout", "-q", "--detach", "pr")
    (tmp_path / "temp").mkdir()
    (tmp_path / "temp" / "pr_base").write_text("main")
    return repo


@pytest.mark.skipif(not _git_at_least(2, 40), reason="--attr-source needs git 2.40 (ubuntu-24.04 runners have it)")
@pytest.mark.parametrize("from_base", [True, False], ids=["base attributes", "pull request attributes"])
def test_the_merge_ignores_the_pull_requests_gitattributes(tmp_path, from_base):
    # A pull request's `merge=union` would let a branch that conflicts with the base merge locally, so the
    # checks would judge a tree GitHub never builds. The step reads attributes from the base instead.
    repo = _union_pr(tmp_path)
    script = _merge_step() if from_base else _merge_step().replace('--attr-source="origin/$base" ', "")
    env = {**os.environ, "RUNNER_TEMP": str(tmp_path / "temp")}
    for var in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_ATTR_SOURCE"):
        env.pop(var, None)
    done = subprocess.run(["bash", "-c", script], cwd=repo, env=env, capture_output=True, text=True)
    if from_base:
        assert done.returncode == 1
        assert "::error::the pull request does not merge cleanly into main" in done.stdout
    else:
        assert done.returncode == 0  # the attack this guards against


@pytest.mark.skipif(not _git_at_least(2, 40), reason="GIT_ATTR_SOURCE needs git 2.40 (ubuntu-24.04 runners have it)")
def test_the_prose_check_reads_the_bases_attributes(tmp_path, monkeypatch):
    import check_prose

    repo = _union_pr(tmp_path)
    (repo / ".gitattributes").write_text("*.md -diff\n")
    subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "-am", "hide"], cwd=repo,
                   check=True, capture_output=True)
    monkeypatch.delenv("GIT_ATTR_SOURCE", raising=False)
    assert ("notes.md", "an added line") not in check_prose.added_lines("origin/main", str(repo))
    monkeypatch.setenv("GIT_ATTR_SOURCE", "origin/main")
    assert ("notes.md", "an added line") in check_prose.added_lines("origin/main", str(repo))
