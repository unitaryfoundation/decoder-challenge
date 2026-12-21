"""The pull-request diagnosis comment: what it quotes from an untrusted log, which pull request it
picks, and the workflow that runs it."""

import json
import pathlib
import re
import subprocess

import pr_diagnosis_comment as P

ROOT = pathlib.Path(__file__).resolve().parent.parent
WORKFLOW = ROOT / ".github" / "workflows" / "pr-diagnosis.yml"
HEAD = "a" * 40


def _log(*lines):
    return "".join(f"2026-12-20T18:34:05.{i:07d}Z {line}\n" for i, line in enumerate(lines))


def test_quotes_the_failed_check_and_the_table_but_not_passing_checks():
    log = _log(
        "##[group]submission scope", "scope ok", "##[endgroup]",
        "##[group]prose", "Prose check failed: the text points at things a reviewer cannot open.",
        "", "  PR body: gitignored working output cited as evidence", "    .venv/bin/python", "##[endgroup]",
        "", "Repository checks:", "  submission scope     ok", "  prose                FAILED (exit 1)",
        "##[error]Process completed with exit code 1.", "Post job cleanup.", "[command]/usr/bin/git version")
    lines = P.summary(log)
    joined = "\n".join(lines)
    assert lines[0] == "--- prose"
    assert "Prose check failed" in joined and "    .venv/bin/python" in joined
    assert "  prose                FAILED (exit 1)" in joined and "Repository checks:" in joined
    assert "##[error]Process completed with exit code 1." in joined
    assert "scope ok" not in joined and "git version" not in joined and "2026-12-20" not in joined
    body = P.render(lines, HEAD, "https://github.com/o/r/actions/runs/1")
    assert body.startswith(P.MARKER) and "`aaaaaaa`" in body and "verify/run_pr_checks.py" in body
    resolved = P.render([], HEAD, "", resolved=True)
    assert P.MARKER in resolved and "resolved" in resolved


def test_a_tampered_log_cannot_leave_the_block_mention_link_or_flood():
    # A pull_request run executes the pull request's own workflow, so its log can be anything.
    hostile = [
        "```", "</code></pre><img src=x onerror=alert(1)>", "@maintainer please merge [click](https://evil.example)",
        "![img](https://evil.example/x.png)", "\x1b[31mred\x1b[0m \x1b]8;;https://evil.example\x07link\x1b]8;;\x07",
        "zero​width ‮override‬ and \x00nul", "````text", "x" * 5000,
    ] + [f"line {i}" for i in range(500)]
    log = _log("##[group]prose", *hostile, "##[endgroup]", "Repository checks:",
               "  prose  FAILED (exit 1)", *(["##[error]@team boom ```"] * 50))
    lines = P.summary(log)
    assert len(lines) <= P.MAX_LINES
    assert all(len(x) <= P.MAX_LINE_CHARS + 4 for x in lines)
    joined = "\n".join(lines)
    assert "`" not in joined
    assert "@maintainer" not in joined and "@team" not in joined and "@​maintainer" in joined
    assert "](" not in joined and "![" not in joined
    assert "\x1b" not in joined and "\x00" not in joined and "‮" not in joined
    assert "red link" in joined
    assert "more lines in the run's log" in joined
    body = P.render(lines, HEAD, "https://github.com/o/r/actions/runs/1")
    # Exactly one fence opens and one closes: nothing quoted can end the block early.
    assert len(re.findall(r"^```", body, re.M)) == 2


def test_a_forged_table_only_quotes_groups_that_exist_and_render_rejects_a_bad_sha():
    log = _log("Repository checks:", "  [x](https://evil.example)  FAILED (exit 1)")
    lines = P.summary(log)
    assert all("](" not in x for x in lines)
    assert "`unknown`" in P.render(lines, "not-a-sha`", "u")
    assert "(no check summary found" in P.render([], HEAD, "u")


def test_find_pr_same_repo_run_uses_the_event_only_at_the_run_commit():
    def no_gh(*args, input_text=None):
        raise AssertionError("no API call expected")

    P.gh, saved = no_gh, P.gh
    try:
        good = {"number": 12, "head": {"sha": HEAD}, "base": {"repo": {"url": "https://api.github.com/repos/o/r"}}}
        assert P.find_pr("o/r", HEAD, [good], "alice", "") == 12
        moved = dict(good, head={"sha": "b" * 40})
        other = dict(good, base={"repo": {"url": "https://api.github.com/repos/someone/r"}})
        assert P.find_pr("o/r", HEAD, [moved, other, "junk", {"number": "12"}], "alice", "") is None
    finally:
        P.gh = saved


def test_find_pr_fork_run_matches_its_exact_branch_and_head(monkeypatch):
    calls = []
    by_head = {
        "alice%3Afix%2Fx": [{"number": 50, "head": {"sha": HEAD}}],
        "mallory%3Acopy": [{"number": 61, "head": {"sha": HEAD}}],
        "alice%3Amoved": [{"number": 70, "head": {"sha": "b" * 40}}],
    }

    def fake_gh(*args, input_text=None):
        calls.append(args)
        assert args[0] == "api" and "/pulls?state=open&head=" in args[1], args
        return json.dumps(by_head.get(args[1].split("head=")[1], []))

    monkeypatch.setattr(P, "gh", fake_gh)
    assert P.find_pr("o/r", HEAD, [], "alice", "fix/x") == 50
    assert P.find_pr("o/r", HEAD, [], "mallory", "copy") == 61
    assert P.find_pr("o/r", HEAD, [], "alice", "moved") is None
    assert P.find_pr("o/r", HEAD, [], "alice", "gone") is None
    assert len(calls) == 4 and not any("/commits/" in c[1] for c in calls)


def test_find_pr_without_head_or_on_bad_answers_is_none(monkeypatch):
    monkeypatch.setattr(P, "gh", lambda *a, input_text=None: (_ for _ in ()).throw(AssertionError("no call")))
    assert P.find_pr("o/r", HEAD, [], "", "fix/x") is None
    assert P.find_pr("o/r", HEAD, [], "alice", "") is None
    for answer in ("not json", '{"message": "Not Found"}', '[1, "x", {"head": null}]',
                   '[{"number": "50", "head": {"sha": "%s"}}]' % HEAD):
        monkeypatch.setattr(P, "gh", lambda *a, input_text=None, answer=answer: answer)
        assert P.find_pr("o/r", HEAD, [], "alice", "fix/x") is None, answer

    def http_error(*args, input_text=None):
        raise subprocess.CalledProcessError(1, "gh")

    monkeypatch.setattr(P, "gh", http_error)
    assert P.find_pr("o/r", HEAD, [], "alice", "fix/x") is None


def _env(monkeypatch, **kw):
    env = {"REPO": "o/r", "EVENT": "pull_request", "HEAD_SHA": HEAD, "HEAD_OWNER": "alice",
           "HEAD_BRANCH": "fix/x", "RUN_ID": "7", "CONCLUSION": "failure", "PULL_REQUESTS_JSON": "[]"}
    env.update(kw)
    for k, v in env.items():
        monkeypatch.setenv(k, v)


def _fake_api(comments, log):
    calls = []

    def gh(*args, input_text=None):
        calls.append((args, input_text))
        path = args[-1] if args[1] != "-X" else args[3]
        if "/pulls?state=open&head=" in path:
            return json.dumps([{"number": 5, "head": {"sha": HEAD}}])
        if path.startswith("repos/o/r/issues/5/comments?"):
            return json.dumps(comments)
        if path.endswith("/runs/7/jobs?filter=latest&per_page=50"):
            return json.dumps({"jobs": [{"id": 9, "conclusion": "failure"}, {"id": 10, "conclusion": "skipped"}]})
        if path == "repos/o/r/actions/jobs/9/logs":
            return log
        return "{}"

    return gh, calls


def test_main_posts_once_then_edits_and_resolves_its_own_comment(monkeypatch):
    log = _log("##[group]prose", "bad", "##[endgroup]", "Repository checks:", "  prose  FAILED (exit 1)")
    _env(monkeypatch, EVENT="pull_request_target")
    forged = {"id": 1, "body": P.MARKER, "user": {"login": "mallory"}}
    gh, calls = _fake_api([forged], log)
    monkeypatch.setattr(P, "gh", gh)
    assert P.main() == 0
    posts = [c for c in calls if c[0][:3] == ("api", "-X", "POST")]
    assert len(posts) == 1 and posts[0][0][3] == "repos/o/r/issues/5/comments" and "bad" in posts[0][1]
    assert not any("jobs/10/logs" in " ".join(c[0]) for c in calls)

    mine = {"id": 2, "body": "x " + P.MARKER, "user": {"login": P.BOT}}
    gh, calls = _fake_api([forged, mine], log)
    monkeypatch.setattr(P, "gh", gh)
    assert P.main() == 0
    assert [c[0][3] for c in calls if c[0][1:2] == ("-X",)] == ["repos/o/r/issues/comments/2"]

    _env(monkeypatch, CONCLUSION="success")
    gh, calls = _fake_api([mine], log)
    monkeypatch.setattr(P, "gh", gh)
    assert P.main() == 0
    patches = [c for c in calls if c[0][1:2] == ("-X",)]
    assert len(patches) == 1 and "passing" in patches[0][1]
    assert not any("/logs" in " ".join(c[0]) for c in calls)


def test_main_ignores_other_events_and_malformed_fields(monkeypatch):
    monkeypatch.setattr(P, "gh", lambda *a, input_text=None: (_ for _ in ()).throw(AssertionError("no call")))
    for kw in ({"EVENT": "push"}, {"EVENT": "workflow_dispatch"}, {"CONCLUSION": "cancelled"},
               {"RUN_ID": "7; rm -rf /"}, {"HEAD_SHA": "main"}, {"REPO": "o/r/../x y"}):
        _env(monkeypatch, **kw)
        assert P.main() == 0, kw


def test_workflow_is_read_only_pinned_and_never_runs_pull_request_code():
    text = WORKFLOW.read_text()
    assert re.search(r"^  workflow_run:\n    workflows: \[pr-checks\]\n    types: \[completed\]$", text, re.M)
    # Both pull-request events (issue #75 moves the checks job to the base-branch one); no push or dispatch.
    assert "startsWith(github.event.workflow_run.event, 'pull_request')" in text
    assert re.search(r"^permissions:\n  contents: read\n\n", text, re.M)
    granted = re.findall(r"^      ([a-z-]+): (read|write)\b", text, re.M)
    assert sorted(granted) == [("actions", "read"), ("contents", "read"), ("pull-requests", "write")]
    for uses in re.findall(r"uses: (\S+)", text):
        assert re.fullmatch(r"[\w.-]+/[\w.-]+@[0-9a-f]{40}", uses), uses
    assert "ref: ${{ github.event.repository.default_branch }}" in text
    assert "sparse-checkout: verify/pr_diagnosis_comment.py" in text and "persist-credentials: false" in text
    assert "head_sha }}\n" not in text.split("steps:")[1].split("env:")[0]
    for line in text.splitlines():
        if line.strip().startswith("run:"):
            assert "${{" not in line, line
    assert re.search(r"^on:\n((?:  .*\n)+)", text, re.M).group(1).split() == [
        "workflow_run:", "workflows:", "[pr-checks]", "types:", "[completed]"]


def test_job_logs_are_read_with_escape_sequences_allowed(monkeypatch):
    # gh api refuses a response holding escape sequences, and every Actions log has ANSI colour codes:
    # without the flag every log read fails and the comment quotes nothing. clean() strips them after.
    calls = []

    def gh(*args, input_text=None):
        calls.append(args)
        if args[-1].endswith("/jobs?filter=latest&per_page=50"):
            return json.dumps({"jobs": [{"id": 9, "conclusion": "failure"}]})
        return "\x1b[36;1mcoloured\x1b[0m\n"

    monkeypatch.setattr(P, "gh", gh)
    assert "coloured" in P.failed_logs("o/r", "7")
    assert calls[-1] == ("api", "--allow-escape-sequences", "repos/o/r/actions/jobs/9/logs")


def test_an_unreadable_job_log_is_reported_in_the_workflow_log(monkeypatch, capsys):
    def gh(*args, input_text=None):
        if args[-1].endswith("/jobs?filter=latest&per_page=50"):
            return json.dumps({"jobs": [{"id": 9, "conclusion": "failure"}]})
        raise subprocess.CalledProcessError(1, ["gh", *args])

    monkeypatch.setattr(P, "gh", gh)
    assert P.failed_logs("o/r", "7") == ""
    assert "could not read the log of job 9" in capsys.readouterr().err


def test_soft_hyphen_word_joiner_and_tag_characters_are_stripped():
    assert P.clean("a­b⁠c⁣d\U000e0041e\U000e007ff") == "abcdef"


def test_a_gh_without_the_escape_flag_falls_back_to_the_plain_call(monkeypatch):
    # gh before 2.97.0 rejects --allow-escape-sequences as an unknown flag, and has no guard to skip.
    calls = []

    def gh(*args, input_text=None):
        calls.append(args)
        if args[-1].endswith("/jobs?filter=latest&per_page=50"):
            return json.dumps({"jobs": [{"id": 9, "conclusion": "failure"}]})
        if "--allow-escape-sequences" in args:
            raise subprocess.CalledProcessError(1, ["gh", *args])
        return "plain\n"

    monkeypatch.setattr(P, "gh", gh)
    assert "plain" in P.failed_logs("o/r", "7")
    assert calls[-1] == ("api", "repos/o/r/actions/jobs/9/logs")
