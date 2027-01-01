"""The duplicate check: one decoder, one entry per task, across the board and the open PRs.

No network: GitHub's listing is faked, and the PR heads are fetched from a local "origin" that
serves refs/pull/<n>/head the way GitHub does.
"""

import json
import os
import subprocess

import check_pr_duplicates as D
import pytest
import run_pr_checks

DEC = b"import sinter\n\nclass D(sinter.Decoder):\n    pass\n\ndecoder = D()\n"
OTHER = DEC + b"# changed\n"
T1, T2, T3 = "qldpc-memory.72-12-6@0.1.0", "qldpc-memory.56-6-7@0.1.0", "surface-memory.49-1-7@0.1.0"


def meta(tasks, decoder="decoder:decoder", **extra):
    doc = {"decoder": decoder, "task_ids": list(tasks), "authors": ["@alice"], **extra}
    return (json.dumps(doc, indent=1) + "\n").encode()


def entry(tasks=(T1,), code=DEC, decoder="decoder:decoder", weights=None, **extra):
    files = {"submission.json": meta(tasks, decoder, **extra), "decoder.py": code}
    if weights is not None:
        files["w.npz"] = weights
    return files


def test_the_identity_is_the_entry_point_modules_and_weights():
    ident, tasks = D.identity(entry((T1, T2)))
    assert tasks == {T1, T2}
    # Authors, provenance and tasks are not part of the decoder.
    assert D.identity(entry((T3,), authors=["@bob"]))[0] == ident
    assert D.identity(entry(code=OTHER))[0] != ident
    assert D.identity(entry(decoder="decoder:other"))[0] != ident
    assert D.identity(entry(weights=b"a"))[0] != D.identity(entry(weights=b"b"))[0] != ident
    # A module is identified by its contents, not its name: renaming decoder.py to dec.py with the entry
    # point to match is the same decoder. Renaming it without the entry point leaves the entry module unnamed.
    assert D.identity({"submission.json": meta((T1,), "dec:decoder"), "dec.py": DEC})[0] == ident
    renamed = {"submission.json": meta((T1,)), "decoder2.py": DEC}
    assert D.identity(renamed)[0] != ident
    # The same attribute of a different module of the same set is a different decoder.
    pair = {"a.py": DEC, "b.py": OTHER}
    assert (D.identity({"submission.json": meta((T1,), "a:decoder"), **pair})[0]
            != D.identity({"submission.json": meta((T1,), "b:decoder"), **pair})[0])
    # Helper modules and weights count by name and contents: two that exchange contents are another decoder,
    # and the entry module renamed with them is still caught.
    helpers = {"submission.json": meta((T1,)), "decoder.py": DEC, "h1.py": b"x = 1\n", "h2.py": b"x = 2\n"}
    swapped = dict(helpers, **{"h1.py": b"x = 2\n", "h2.py": b"x = 1\n"})
    assert D.identity(helpers)[0] != D.identity(swapped)[0]
    weights = dict(entry(), **{"a.npz": b"1", "b.npz": b"2"})
    assert D.identity(weights)[0] != D.identity(dict(weights, **{"a.npz": b"2", "b.npz": b"1"}))[0]
    moved = {"submission.json": meta((T1,), "main:decoder"), "main.py": DEC, "h1.py": b"x = 1\n", "h2.py": b"x = 2\n"}
    assert D.identity(moved)[0] == D.identity(helpers)[0]
    # Left to review, as the docstring says: an appended comment or an unused module changes the identity.
    assert D.identity({**entry(), "unused.py": b"x = 1\n"})[0] != ident
    # No module, no identity; a submission.json that does not parse has no tasks.
    assert D.identity({"submission.json": meta((T1,)), "w.npz": b"a"})[0] is None
    assert D.identity({"submission.json": b"{not json", "decoder.py": DEC})[1] == frozenset()
    assert D.identity({"submission.json": b"[1]", "decoder.py": DEC})[1] == frozenset()


def test_only_entry_files_count():
    assert D.entry_of("submissions/alice-1/decoder.py") == "alice-1"
    for p in ("submissions/decoder.py", "submissions/a/b/decoder.py", "submissions/Alice/decoder.py",
              "verify/decoder.py"):
        assert D.entry_of(p) is None, p


def _ident(files):
    return D.identity(files)


def test_matches_and_verdict():
    mine = {"x": _ident(entry((T1, T2)))}
    others = [(None, "baseline", *_ident(entry((T2, T3)))), (None, "x", *_ident(entry((T1,)))),
              (10, "y", *_ident(entry((T3,)))), (30, "z", *_ident(entry((T1,)))),
              (5, "w", *_ident(entry((T1,), code=OTHER)))]
    found = D.matches(mine, others)
    # The base entry at the PR's own id is the one it replaces; a different decoder never matches.
    assert found == [("x", None, "baseline", [T2]), ("x", 10, "y", []), ("x", 30, "z", [T1])]
    code, lines = D.verdict(found, 20, {10: {"author": "a"}, 30: {"author": "b"}})
    assert code == 1
    assert lines[0].startswith("::error::submissions/x/") and "on the board" in lines[0] and T2 in lines[0]
    assert lines[1].startswith("note:") and "#10" in lines[1]
    assert lines[2].startswith("::warning::") and "#30" in lines[2]
    assert "not filing order" in lines[2] and "which head carried this decoder first" in lines[2]


def test_a_task_that_kept_its_version_is_one_measurement_under_every_suite_version():
    kept = {"qldpc-memory.72-12-6": "0.2.0"}
    name, one = "qldpc-memory.72-12-6", "qldpc-memory.72-12-6.1x"
    got = D.measured({f"{name}@0.1.0", f"{name}@0.2.0", f"{name}@0.3.0", f"{one}@0.10.0", "x.new-1-1@0.3.0"}, kept)
    assert got == {f"{name}@0.1.0", f"{name}@0.2.0", f"{one}@0.2.0", "x.new-1-1@0.3.0"}
    assert D.measured({"garbled"}, kept) == {"garbled"}
    # So a v0.2 decoder filed again under v0.3 is refused on that task, and v0.1's is still another measurement.
    for old, code in (("0.2.0", 1), ("0.1.0", 0)):
        mine = {"again": ("same", D.measured({f"{name}@0.3.0"}, kept))}
        others = [(None, "first", "same", D.measured({f"{name}@{old}"}, kept))]
        assert D.verdict(D.matches(mine, others), 20, {})[0] == code


def test_the_later_filing_is_refused_and_an_unknown_number_refuses_any():
    found = [("x", 10, "y", [T1])]
    assert D.verdict(found, 20, {})[0] == 1
    assert D.verdict(found, 5, {})[0] == 0
    assert D.verdict(found, 0, {})[0] == 1
    code, lines = D.verdict([("x", None, "b", [])], 20, {})
    assert code == 0 and len(lines) == 1 and lines[0].startswith("note:")
    assert D.verdict([], 20, {}) == (0, [])


def _git(cwd, *args):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=cwd, check=True,
                          capture_output=True).stdout


def _put(root, ident, files):
    d = os.path.join(root, "submissions", ident)
    os.makedirs(d, exist_ok=True)
    for name, data in files.items():
        with open(os.path.join(d, name), "wb") as f:
            f.write(data)


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """main holds baseline-b (DEC on T1 and T2); a PR branch adds whatever the test puts."""
    for var in ("GITHUB_ACTIONS", "GH_TOKEN", "GITHUB_TOKEN"):
        monkeypatch.delenv(var, raising=False)
    root = str(tmp_path / "repo")
    os.makedirs(root)
    _put(root, "baseline-b", entry((T1, T2)))
    _git(root, "init", "-q", "-b", "main")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "base")
    _git(root, "checkout", "-q", "-b", "pr")
    return root


def _commit(root, ident, files):
    _put(root, ident, files)
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", ident)


def test_main_refuses_a_copy_of_a_board_entry_on_a_shared_task(repo, capsys):
    _commit(repo, "alice-1", entry((T2, T3)))
    assert D.main(["--root", repo, "--base", "main"]) == 1
    out = capsys.readouterr().out
    assert "::error::submissions/alice-1/" in out and "submissions/baseline-b/" in out and T2 in out
    assert "base branch only" in out


def test_main_notes_the_same_decoder_on_other_tasks(repo, capsys):
    _commit(repo, "alice-1", entry((T3,)))
    assert D.main(["--root", repo, "--base", "main"]) == 0
    assert "note: submissions/alice-1/" in capsys.readouterr().out


def test_main_passes_a_new_decoder_and_a_pr_without_submissions(repo, capsys):
    _commit(repo, "alice-1", entry((T1,), code=OTHER))
    assert D.main(["--root", repo, "--base", "main"]) == 0
    _git(repo, "checkout", "-q", "main")
    _git(repo, "checkout", "-q", "-b", "docs")
    with open(os.path.join(repo, "README.md"), "w") as f:
        f.write("x\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "docs")
    assert D.main(["--root", repo, "--base", "main"]) == 0
    assert "nothing to compare" in capsys.readouterr().out


def test_a_candidate_directory_is_compared_with_the_base_only(repo, tmp_path, capsys, monkeypatch):
    # The official run's prepare job: the extracted submission against main as it is now.
    _git(repo, "checkout", "-q", "main")
    monkeypatch.setattr(D, "open_prs", lambda *a: (_ for _ in ()).throw(AssertionError("no call")))
    for ident, files, code in (("alice-1", entry((T2, T3)), 1), ("alice-1", entry((T3,)), 0),
                               ("alice-2", entry((T1,), code=OTHER), 0), ("baseline-b", entry((T1, T2)), 0)):
        cand = tmp_path / "candidate" / ident
        cand.mkdir(parents=True, exist_ok=True)
        for name, data in files.items():
            (cand / name).write_bytes(data)
        assert D.main(["--root", repo, "--base", "HEAD", "--candidate", str(cand)]) == code, ident
        out = capsys.readouterr().out
        if code:
            assert "::error::submissions/alice-1/" in out and "submissions/baseline-b/ on the board" in out


def test_main_fails_closed_on_a_bad_base(repo, capsys):
    _commit(repo, "alice-1", entry((T3,)))
    assert D.main(["--root", repo, "--base", "no-such-ref"]) == 1


@pytest.fixture
def github(repo, tmp_path, monkeypatch):
    """A local origin serving refs/pull/<n>/head: #10 adds a copy of alice-1, #30 a different decoder."""
    origin = str(tmp_path / "origin.git")
    _git(tmp_path, "init", "-q", "--bare", origin)
    other = str(tmp_path / "other")
    _git(tmp_path, "clone", "-q", repo, other)
    _git(other, "checkout", "-q", "main")
    for number, ident, files in ((10, "bob-1", entry((T3,), authors=["@bob"])),
                                 (30, "carol-1", entry((T3,), code=OTHER))):
        _git(other, "checkout", "-q", "-B", f"p{number}", "main")
        _commit(other, ident, files)
        _git(other, "push", "-q", origin, f"p{number}:refs/pull/{number}/head")
    _git(repo, "remote", "add", "origin", origin)
    prs = {10: {"author": "bob", "title": "t"}, 30: {"author": "carol", "title": "t"}}
    monkeypatch.setattr(D, "open_prs", lambda r, exclude: {n: p for n, p in prs.items() if n != exclude})
    monkeypatch.setattr(D, "pr_entries", lambda r, n: {10: ["bob-1"], 30: ["carol-1"]}[n])
    return repo


def test_main_fetches_open_pr_heads_and_refuses_the_later_filing(github, capsys):
    _commit(github, "alice-1", entry((T3,)))
    assert D.main(["--root", github, "--base", "main", "--repo", "o/r", "--pr-number", "20"]) == 1
    out = capsys.readouterr().out
    assert "::error::submissions/alice-1/" in out and "#10 by bob" in out and "carol" not in out
    assert not _git(github, "for-each-ref", "refs/pr-dup/").strip()
    assert D.main(["--root", github, "--base", "main", "--repo", "o/r", "--pr-number", "5"]) == 0
    assert "::warning::" in capsys.readouterr().out


def test_a_local_run_skips_its_own_open_pr(github, monkeypatch, capsys):
    # A local run with --repo and no --pr-number, on a branch whose PR (#20) is already open: #20 is this PR,
    # not another filing of the same decoder, and the order against the other open PRs is #20's.
    _commit(github, "alice-1", entry((T1,), code=OTHER + b"# alice\n"))
    head = _git(github, "rev-parse", "HEAD").decode().strip()
    origin = _git(github, "remote", "get-url", "origin").decode().strip()
    _git(github, "push", "-q", origin, f"HEAD:refs/pull/20/head")
    prs = {10: {"author": "bob", "title": "t", "head": "0" * 40}, 20: {"author": "alice", "title": "t", "head": head}}
    monkeypatch.setattr(D, "open_prs", lambda r, exclude: {n: p for n, p in prs.items() if n != exclude})
    monkeypatch.setattr(D, "pr_entries", lambda r, n: {10: ["bob-1"], 20: ["alice-1"]}[n])
    assert D.main(["--root", github, "--base", "main", "--repo", "o/r"]) == 0
    out = capsys.readouterr().out
    assert "open PR #20 is the checked-out branch" in out and "::error::" not in out
    # A copy of #10's decoder is still refused, as the later filing #20.
    _commit(github, "alice-2", entry((T3,)))
    prs[20]["head"] = _git(github, "rev-parse", "HEAD").decode().strip()
    _git(github, "push", "-q", "-f", origin, "HEAD:refs/pull/20/head")
    assert D.main(["--root", github, "--base", "main", "--repo", "o/r"]) == 1
    out = capsys.readouterr().out
    assert "waits until #10" in out and "#20 by" not in out


def test_main_fails_closed_when_github_does_not_answer(github, monkeypatch, capsys):
    _commit(github, "alice-1", entry((T3,)))

    def down(*a, **k):
        raise subprocess.CalledProcessError(1, "gh", stderr="HTTP 502")

    monkeypatch.setattr(D, "open_prs", down)
    assert D.main(["--root", github, "--base", "main", "--repo", "o/r", "--pr-number", "20"]) == 1
    assert "Failing closed" in capsys.readouterr().out
    monkeypatch.setattr(D, "open_prs", lambda r, e: {99: {"author": "x", "title": "t"}})
    monkeypatch.setattr(D, "pr_entries", lambda r, n: ["gone"])
    assert D.main(["--root", github, "--base", "main", "--repo", "o/r", "--pr-number", "20"]) == 1


def test_main_skips_open_prs_with_a_warning_when_ci_gives_no_token(github, monkeypatch, capsys):
    _commit(github, "alice-1", entry((T3,)))
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setattr(D, "open_prs", lambda *a: (_ for _ in ()).throw(AssertionError("no call")))
    assert D.main(["--root", github, "--base", "main", "--repo", "o/r", "--pr-number", "20"]) == 0
    assert "::warning::no GH_TOKEN" in capsys.readouterr().out


def test_run_pr_checks_passes_the_repo_and_the_event_pr_number(tmp_path, monkeypatch):
    event = tmp_path / "event.json"
    for doc, number in (({"pull_request": {"number": 42}}, 42), ({"inputs": {"pr_number": "7"}}, 7),
                        ({"inputs": {"pr_number": "7; x"}}, 0), ([], 0), ({"pull_request": None}, 0)):
        event.write_text(json.dumps(doc))
        assert run_pr_checks.event_pr_number(event) == number, doc
    assert run_pr_checks.event_pr_number(tmp_path / "missing.json") == 0
    args = type("A", (), {"root": "r", "base": "origin/main", "author": "a", "body_file": "b",
                          "repo": "o/r", "pr_number": 42})()
    step = {name: extra for name, _, extra in run_pr_checks.plan(args)}["duplicates"]
    assert step == ["--root", "r", "--base", "origin/main", "--repo", "o/r", "--pr-number", "42"]


def test_a_local_commit_on_top_of_the_pushed_head_is_still_its_own_pr(github, monkeypatch, capsys):
    # Commit, preflight, then push: the run sees one commit more than #20's head. #20 is still this PR,
    # by its head being an ancestor of HEAD, or by its branch name for a PR from this repository.
    _commit(github, "alice-1", entry((T1,), code=OTHER + b"# alice\n"))
    pushed = _git(github, "rev-parse", "HEAD").decode().strip()
    _commit(github, "alice-1", entry((T1,), code=OTHER + b"# alice, again\n"))
    origin = _git(github, "remote", "get-url", "origin").decode().strip()
    _git(github, "push", "-q", origin, f"{pushed}:refs/pull/20/head")
    prs = {10: {"author": "bob", "title": "t", "head": "0" * 40},
           20: {"author": "alice", "title": "t", "head": pushed, "branch": "elsewhere", "same_repo": False}}
    monkeypatch.setattr(D, "open_prs", lambda r, exclude: {n: dict(p) for n, p in prs.items() if n != exclude})
    monkeypatch.setattr(D, "pr_entries", lambda r, n: {10: ["bob-1"], 20: ["alice-1"]}[n])
    assert D.main(["--root", github, "--base", "main", "--repo", "o/r"]) == 0
    out = capsys.readouterr().out
    assert "open PR #20 is the checked-out branch" in out and "::error::" not in out
    # By branch name: #20's head is not known locally, but it is the branch "pr" of this repository.
    prs[20].update(head="1" * 40, branch="pr", same_repo=True)
    assert D.own_pr({n: dict(p) for n, p in prs.items()}, github) == 20
    # A fork's branch of the same name is not this one.
    prs[20].update(same_repo=False)
    assert D.own_pr({n: dict(p) for n, p in prs.items()}, github) == 0
    # Two ancestors are ambiguous: neither is taken for this PR.
    base = _git(github, "rev-parse", "main").decode().strip()
    assert D.own_pr({20: {"head": pushed}, 21: {"head": base}}, github) == 0


def _push_pr(root, number, ident, stage, gitlink=False):
    """Push a PR head to the local origin whose submissions/<ident>/ is built by `stage(dir)`.

    With `gitlink`, its decoder.py is a submodule's commit (mode 160000), with no .gitmodules.
    """
    origin = _git(root, "remote", "get-url", "origin").decode().strip()
    _git(root, "checkout", "-q", "-B", f"p{number}", "main")
    d = os.path.join(root, "submissions", ident)
    os.makedirs(d)
    stage(d)
    _git(root, "add", "-A")
    if gitlink:
        _git(root, "update-index", "--add", "--cacheinfo", f"160000,{'1' * 40},submissions/{ident}/decoder.py")
    _git(root, "commit", "-q", "-m", ident)
    _git(root, "push", "-q", origin, f"p{number}:refs/pull/{number}/head")
    _git(root, "checkout", "-q", "pr")


def _envelope_only(d):
    with open(os.path.join(d, "submission.json"), "wb") as f:
        f.write(meta((T3,)))


def _symlink(d):
    with open(os.path.join(d, "submission.json"), "wb") as f:
        f.write(meta((T3,)))
    os.symlink("../../README.md", os.path.join(d, "decoder.py"))


def test_another_prs_gitlink_or_symlink_is_a_warning_not_a_failure(github, monkeypatch, capsys):
    # A gitlink (mode 160000) or a symbolic link (120000) in another PR used to crash every PR's check.
    _push_pr(github, 40, "mallory-1", _envelope_only, gitlink=True)
    _push_pr(github, 50, "mallory-2", _symlink)
    prs = {10: {"author": "bob", "title": "t"}, 40: {"author": "m", "title": "t"}, 50: {"author": "m", "title": "t"}}
    monkeypatch.setattr(D, "open_prs", lambda r, exclude: {n: p for n, p in prs.items() if n != exclude})
    monkeypatch.setattr(D, "pr_entries", lambda r, n: {10: ["bob-1"], 40: ["mallory-1"], 50: ["mallory-2"]}[n])
    _commit(github, "alice-1", entry((T3,), code=OTHER + b"# alice\n"))
    assert D.main(["--root", github, "--base", "main", "--repo", "o/r", "--pr-number", "60"]) == 0
    out = capsys.readouterr().out
    assert "::warning::submissions/mallory-1/ in open PR #40 could not be read (decoder.py has mode 160000" in out
    assert "::warning::submissions/mallory-2/ in open PR #50 could not be read (decoder.py has mode 120000" in out
    # The readable PRs are still compared: a copy of #10's decoder is refused.
    _commit(github, "alice-2", entry((T3,)))
    assert D.main(["--root", github, "--base", "main", "--repo", "o/r", "--pr-number", "60"]) == 1
    assert "waits until #10" in capsys.readouterr().out


def test_this_prs_own_unreadable_entry_fails_closed(repo, capsys):
    d = os.path.join(repo, "submissions", "alice-1")
    os.makedirs(d)
    with open(os.path.join(d, "submission.json"), "wb") as f:
        f.write(meta((T3,)))
    os.symlink("../baseline-b/decoder.py", os.path.join(d, "decoder.py"))
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "link")
    assert D.main(["--root", repo, "--base", "main"]) == 1
    assert "could not read submissions/alice-1/ (decoder.py is not a regular file)" in capsys.readouterr().out


def test_an_unparsable_cat_file_answer_is_a_value_error(monkeypatch):
    for out in (b"abc\n", b"abc commit 5\nxxxxx\n", b"abc blob x\n", b"abc blob 99\nshort\n", b""):
        monkeypatch.setattr(D, "_run", lambda *a, **k: out)
        with pytest.raises(ValueError):
            D._read_blobs(["git"], ["abc"])


def test_a_candidate_is_compared_with_every_other_open_pr(github, tmp_path, capsys):
    # The official run's prepare job: a copy in any other open PR on a shared task stops the run, whatever
    # the numbers, until a maintainer picks one; the run's own PR is excluded by its number.
    cand = tmp_path / "candidate" / "alice-1"
    cand.mkdir(parents=True)
    for name, data in entry((T3,)).items():
        (cand / name).write_bytes(data)
    args = ["--root", github, "--base", "main", "--candidate", str(cand), "--repo", "o/r"]
    assert D.main([*args, "--pr-number", "5"]) == 1
    out = capsys.readouterr().out
    assert "in open PR #10 by bob" in out and "a maintainer picks one" in out.lower()
    assert D.main([*args, "--pr-number", "10"]) == 0  # #10 is the run's own PR
    # Without --pr-number its own PR could be taken for another: refused.
    assert D.main(args) == 1
    assert "needs --pr-number" in capsys.readouterr().out
