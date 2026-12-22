"""The preflight step that extracts the added submission, run against a local origin.

The step diffs the pull request against its merge base with the base branch. The test clones the origin
to the depth preflight.yml asks actions/checkout for, so a shallow checkout fails here as it does on a
runner: the merge base of a branch cut from an older main is then out of reach.
"""

import os
import pathlib
import re
import subprocess

import pytest

WORKFLOW = pathlib.Path(__file__).resolve().parent.parent / ".github" / "workflows" / "preflight.yml"
STEP = "- name: extract the added submission from the pull request\n"
IDENTITY = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@localhost", "GIT_COMMITTER_NAME": "t",
            "GIT_COMMITTER_EMAIL": "t@localhost"}


def _script(text):
    """The step's `run:` block, dedented."""
    body = text.split(STEP, 1)[1].split("        run: |\n", 1)[1]
    lines = []
    for line in body.splitlines():
        if line.strip() and not line.startswith(" " * 10):
            break
        lines.append(line[10:])
    return "\n".join(lines)


def _depth(text):
    """The fetch-depth of the trusted checkout; actions/checkout defaults to 1, and 0 is everything."""
    checkout = text.split("- name: check out the base branch as the trusted tree\n", 1)[1].split("\n      - ", 1)[0]
    m = re.search(r"^\s+fetch-depth: (\d+)$", checkout, re.M)
    return int(m.group(1)) if m else 1


def _git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, env={**os.environ, **IDENTITY}, check=True,
                          capture_output=True, text=True).stdout.strip()


def _commit(repo, path, body):
    f = repo / path
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(body)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", path)


def _origin(tmp_path, ids=("entry-a",), orphan=False):
    """An origin whose pull request 7 is cut from a main 20 commits old, and that pull request's head."""
    origin = tmp_path / "origin"
    origin.mkdir()
    _git(origin, "init", "-q", "-b", "main")
    _commit(origin, "README.md", "start\n")
    _git(origin, "checkout", "-q", *(["--orphan", "pr"] if orphan else ["-b", "pr"]))
    for sid in ids:
        _commit(origin, f"submissions/{sid}/decoder.py", "x = 1\n")
    head = _git(origin, "rev-parse", "HEAD")
    _git(origin, "update-ref", "refs/pull/7/head", head)
    _git(origin, "checkout", "-q", "main")
    # Entries merged to main meanwhile: a two-dot diff would see them too.
    for i in range(20):
        _commit(origin, f"submissions/merged-{i}/decoder.py", f"x = {i}\n")
    return origin, head


def _run(tmp_path, origin, head, depth, script):
    trusted = tmp_path / "trusted"
    limit = [] if depth == 0 else ["--depth", str(depth)]
    _git(tmp_path, "clone", "-q", *limit, "--branch", "main", f"file://{origin}", str(trusted))
    env = {**os.environ, "HEAD_SHA": head, "PR": "7", "BASE": "main", "GITHUB_ENV": str(tmp_path / "env")}
    return subprocess.run(["bash", "-e", "-c", script], cwd=trusted, env=env, capture_output=True, text=True)


def test_a_branch_cut_from_an_older_main_is_extracted(tmp_path):
    text = WORKFLOW.read_text()
    origin, head = _origin(tmp_path)
    p = _run(tmp_path, origin, head, _depth(text), _script(text))
    assert p.returncode == 0, p.stdout + p.stderr
    assert (tmp_path / "env").read_text() == "SID=entry-a\n"
    assert [d.name for d in (tmp_path / "candidate" / "submissions").iterdir()] == ["entry-a"]


def test_a_shallow_checkout_is_what_the_full_history_avoids(tmp_path):
    origin, head = _origin(tmp_path)
    p = _run(tmp_path, origin, head, 1, _script(WORKFLOW.read_text()))
    assert p.returncode != 0 and "no merge base with main" in p.stdout


@pytest.mark.parametrize("kw, message", [
    ({"ids": ("entry-a", "entry-b")}, "expected one added submission, found 2"),
    ({"orphan": True}, "no merge base with main"),
])
def test_two_entries_or_an_unrelated_history_are_refused(tmp_path, kw, message):
    text = WORKFLOW.read_text()
    origin, head = _origin(tmp_path, **kw)
    p = _run(tmp_path, origin, head, _depth(text), _script(text))
    assert p.returncode != 0 and message in p.stdout, p.stdout + p.stderr
