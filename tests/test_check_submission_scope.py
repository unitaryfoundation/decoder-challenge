# Provenance: copied from unitaryfoundation/synthesis-challenge
#   path: tests/test_check_submission_scope.py
#   commit: f80f39f50670e658179f6884896e9714d8677693
#   adapted: decoder submissions (submission.json, .py modules, optional weights) and decoder-challenge's trusted paths;
#     upstream's notes/<id>.md cases replaced: a submission here carries no note, which arrives in its own pull request
"""The submission scope check: one new flat submissions/<id>/ per PR, and never trusted code with it."""

import subprocess

import pytest

import check_submission_scope as S

ENV = '{"submission_id": "x"}\n'
MODULE = "class Decoder:\n    pass\n"


def _entry(sid, module=MODULE, **extra):
    files = {f"submissions/{sid}/submission.json": ENV, f"submissions/{sid}/decoder.py": module}
    files.update({f"submissions/{sid}/{name}": body for name, body in extra.items()})
    return files


BASE = {**_entry("baseline-a"), "evaluator/evaluate.py": "x = 1\n", "README.md": "# r\n"}


def _repo(tmp_path, base_files, change):
    """Build a repo with `base_files`, then apply `change` (None deletes a path); return (root, base SHA)."""
    root = tmp_path / "repo"
    root.mkdir()

    def run(*a):
        return subprocess.run(["git", *a], cwd=root, check=True, capture_output=True, text=True)

    run("init", "-q", "-b", "work")
    run("config", "user.email", "t@example.com")
    run("config", "user.name", "t")
    for rel, content in base_files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)
    run("add", "-A")
    run("commit", "-q", "-m", "base")
    base = run("rev-parse", "HEAD").stdout.strip()
    for rel, content in change.items():
        p = root / rel
        if content is None:
            p.unlink()
        else:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(content)
    run("add", "-A")
    run("commit", "-q", "-m", "change", "--allow-empty")
    return str(root), base


def _check(tmp_path, change, base_files=BASE):
    root, base = _repo(tmp_path, base_files, change)
    return S.main(["--root", root, "--base", base])


@pytest.mark.parametrize("rel", [
    ".github/workflows/pr-checks.yml", ".githooks/pre-push", "baselines/baselines.py", "board/leaders.json",
    "container/Dockerfile", "evaluator/evaluate.py", "freeze/params.json", "hostile/hostile.py",
    "runner/sandbox.py", "schemas/submission.schema.json", "site/build.py", "suite/suite.json",
    "tests/test_evaluator.py", "verify/check_submission_scope.py", "conftest.py", "refs.bib",
    "cli/decoder.py", "cli/statistics.py", "GNUmakefile", "makefile", "Makefile",
])
def test_trusted_code_is_critical_and_not_submission_data(rel):
    assert S.is_critical(rel) and not S.is_submission(rel)


def test_submission_data_is_not_critical():
    for f in ("submissions/x/decoder.py", "submissions/x/submission.json", "submissions/README.md"):
        assert S.is_submission(f) and not S.is_critical(f), f
    assert not S.is_critical("README.md") and not S.is_critical("RULES.md")
    assert S.classify(["submissions/x/decoder.py", "runner/worker.py"]) == (1, ["runner/worker.py"])


def test_only_allowed_files_of_a_well_named_flat_directory_are_placed_right():
    good = ["submissions/x-1/submission.json", "submissions/x-1/decoder.py", "submissions/x-1/_util2.py",
            "submissions/x-1/weights.npz", "submissions/x-1/w.v2.safetensors"]
    assert S.misplaced(good) == []
    bad = [
        "submissions/README.md",
        "submissions/x-1/notes.md",
        "submissions/x-1/model.pkl",
        "submissions/x-1/lib.so",
        "submissions/x-1/my-decoder.py",
        "submissions/x-1/sub/decoder.py",
        "submissions/X-1/decoder.py",
        "submissions/-x/decoder.py",
        "submissions/" + "a" * 129 + "/decoder.py",
    ]
    assert S.misplaced(bad) == bad


def test_one_new_submission_passes(tmp_path, capsys):
    assert _check(tmp_path, _entry("alice-bp", **{"helpers.py": "X = 1\n", "w.npz": "x"})) == 0
    assert "submissions/alice-bp/" in capsys.readouterr().out


def test_a_code_pr_without_submissions_passes(tmp_path):
    assert _check(tmp_path, {"evaluator/evaluate.py": "x = 2\n", "README.md": "# s\n"}) == 0


@pytest.mark.parametrize("rel", ["evaluator/evaluate.py", "runner/worker.py", "suite/suite.json",
                                 "board/leaders.json", "tests/test_x.py", ".github/workflows/x.yml",
                                 "site/site_refs.py", "refs.bib"])
def test_a_submission_with_a_trusted_path_is_refused(tmp_path, capsys, rel):
    assert _check(tmp_path, {**_entry("alice-bp"), rel: "x = 2\n"}) == 1
    out = capsys.readouterr().out
    assert "trusted code" in out and rel in out


def test_a_deleted_entry_with_a_rule_change_is_refused(tmp_path):
    change = {p: None for p in _entry("baseline-a")}
    change["verify/check_x.py"] = "x = 2\n"
    root, base = _repo(tmp_path, BASE, change)
    assert "submissions/baseline-a/decoder.py" in S.changed_files(base, root)
    assert S.main(["--root", root, "--base", base]) == 1


def test_scratch_riding_on_a_submission_is_refused(tmp_path, capsys):
    assert _check(tmp_path, {**_entry("alice-bp"), "README.md": "# s\n"}) == 1
    out = capsys.readouterr().out
    assert "outside the submission surface" in out and "README.md" in out.split("Outside the surface:")[1]


def test_editing_an_existing_submission_is_refused(tmp_path, capsys):
    assert _check(tmp_path, {"submissions/baseline-a/decoder.py": MODULE + "X = 2\n"}) == 1
    out = capsys.readouterr().out
    assert "a correction is a new submission" in out and "submissions/baseline-a/decoder.py" in out


def test_deleting_or_renaming_an_existing_submission_is_refused(tmp_path, capsys):
    assert _check(tmp_path, {p: None for p in _entry("baseline-a")}) == 1
    assert "modifies or deletes an existing submission" in capsys.readouterr().out


def test_adding_a_file_to_an_existing_submission_is_refused(tmp_path, capsys):
    assert _check(tmp_path, {"submissions/baseline-a/extra.py": MODULE}) == 1
    assert "already exists" in capsys.readouterr().out


def test_two_new_submissions_are_refused(tmp_path, capsys):
    assert _check(tmp_path, {**_entry("alice-1"), **_entry("alice-2")}) == 1
    assert "more than one submission" in capsys.readouterr().out


def test_a_submission_without_a_module_is_refused(tmp_path, capsys):
    assert _check(tmp_path, {"submissions/alice-bp/submission.json": ENV}) == 1
    assert "at least one .py module" in capsys.readouterr().out


def test_a_submission_without_an_envelope_is_refused(tmp_path, capsys):
    assert _check(tmp_path, {"submissions/alice-bp/decoder.py": MODULE}) == 1
    assert "must hold submission.json" in capsys.readouterr().out


def test_a_subdirectory_is_refused(tmp_path, capsys):
    assert _check(tmp_path, {**_entry("alice-bp"), "submissions/alice-bp/pkg/__init__.py": ""}) == 1
    assert "submissions/alice-bp/pkg/__init__.py" in capsys.readouterr().out.split("Misplaced paths:")[1]


@pytest.mark.parametrize("name", ["model.pkl", "model.pickle", "lib.so", "notes.md", "w.npy", "w.pt"])
def test_a_file_type_outside_the_format_is_refused(tmp_path, capsys, name):
    assert _check(tmp_path, _entry("alice-bp", **{name: "x"})) == 1
    assert f"submissions/alice-bp/{name}" in capsys.readouterr().out.split("Misplaced paths:")[1]


def test_a_symlinked_module_is_refused(tmp_path, capsys):
    root, base = _repo(tmp_path, BASE, {"submissions/alice-bp/submission.json": ENV})
    (tmp_path / "repo" / "submissions" / "alice-bp" / "decoder.py").symlink_to("../baseline-a/decoder.py")
    subprocess.run(["git", "add", "-A"], cwd=root, check=True)
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "link"],
                   cwd=root, check=True)
    assert S.main(["--root", root, "--base", base]) == 1
    assert "regular" in capsys.readouterr().out


def test_an_executable_module_is_refused(tmp_path, capsys):
    root, base = _repo(tmp_path, BASE, _entry("alice-bp"))
    subprocess.run(["git", "update-index", "--chmod=+x", "submissions/alice-bp/decoder.py"], cwd=root, check=True)
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "x"],
                   cwd=root, check=True)
    assert S.main(["--root", root, "--base", base]) == 1
    assert "mode 100755" in capsys.readouterr().out


def test_an_unknown_base_fails_closed(tmp_path, capsys):
    root, _ = _repo(tmp_path, BASE, _entry("alice-bp"))
    assert S.main(["--root", root, "--base", "no-such-ref"]) == 1
    assert "failing closed" in capsys.readouterr().out


def test_classify_mode_always_exits_0(tmp_path, capsys):
    root, base = _repo(tmp_path, BASE, {**_entry("alice-bp"), "runner/worker.py": "x = 2\n"})
    assert S.main(["--root", root, "--base", base, "--classify"]) == 0
    assert "tier: 1" in capsys.readouterr().out


@pytest.mark.parametrize("rel", ["submissions/é.py", "submissions/é/decoder.py", 'submissions/a"b/decoder.py'])
def test_paths_git_would_quote_are_seen_and_refused(tmp_path, capsys, rel):
    assert _check(tmp_path, {rel: MODULE}) == 1
    assert "no submission changed" not in capsys.readouterr().out


def test_a_planted_cli_module_and_makefile_are_challenge_operations(tmp_path, capsys):
    # A module beside the CLI shadows the standard library for it, and GNU make reads GNUmakefile
    # before Makefile: a branch adding only those is trusted code, never a non-critical change.
    root, base = _repo(tmp_path, BASE, {"cli/statistics.py": "x = 1\n", "GNUmakefile": "all:\n"})
    assert S.main(["--root", root, "--base", base, "--classify"]) == 0
    out = capsys.readouterr().out
    assert "tier: 1" in out and "cli/statistics.py" in out and "GNUmakefile" in out


def test_a_note_arrives_in_its_own_pull_request(tmp_path):
    (tmp_path / "mixed").mkdir()
    (tmp_path / "alone").mkdir()
    # A submission pull request carries nothing outside submissions/<id>/, so a note with it is refused;
    # a pull request that adds only the note passes scope, and the authorship check binds it to the entry's authors.
    assert _check(tmp_path / "mixed", {**_entry("x-1"), "notes/x-1.md": "# How\n"}) == 1
    assert _check(tmp_path / "alone", {"notes/baseline-a.md": "# How\n"}) == 0
