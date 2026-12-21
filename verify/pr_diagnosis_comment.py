# Provenance: copied from unitaryfoundation/synthesis-challenge
#   path: verify/pr_diagnosis_comment.py
#   commit: f80f39f50670e658179f6884896e9714d8677693
#   adapted: reads the failed jobs' logs through the jobs API and quotes the failed checks' groups (this repository's checks print no fixed vocabulary); strips control and ANSI sequences and caps the log read; accepts runs from either pull-request event; checks the event's pull request against the run's head and this repository; points at run_pr_checks.py to reproduce
"""Post or update one diagnosis comment on a pull request whose pr-checks run failed.

Runs from .github/workflows/pr-diagnosis.yml on the default branch, under
workflow_run: it never checks out or executes the pull request's code. Its
only input from the pull request is the failed run's job logs, read through
the GitHub API, and treated as untrusted data. A pull_request run executes
the pull request's own copy of the workflow, so its log may say anything.
The comment quotes only the summary table of run_pr_checks.py, the output of
the checks it marks FAILED and the runner's error lines, each bounded, inside
one fenced block that no line can close: backticks are replaced, control and
ANSI sequences stripped, and `@` mentions and `](` links broken. One comment per pull request, marked with MARKER and written by
github-actions[bot], is edited in place on every run; a later successful run
marks it resolved. It covers the pr-checks workflow only: tests, gonogo and the
suite build report on their own. An official run's results pull request is
checked by its own pull_request runs once a maintainer approves them, so it
gets one too.

Environment (from the workflow, never interpolated into a shell command):
GH_TOKEN, REPO, EVENT, HEAD_SHA, HEAD_OWNER, HEAD_BRANCH, RUN_ID, CONCLUSION,
PULL_REQUESTS_JSON. Standard library and the gh CLI only.
"""

import json
import os
import re
import subprocess
import sys
import urllib.parse

MARKER = "<!-- decoder-pr-diagnosis -->"
BOT = "github-actions[bot]"
EVENTS = ("pull_request", "pull_request_target")
MAX_LINES = 80           # quoted lines in the comment, in all
MAX_GROUP_LINES = 25     # quoted lines from one failed check's output
MAX_LINE_CHARS = 300
# Of each job's log, the tail parsed, where the summary is. It bounds what is parsed, not what is
# read: gh buffers the whole log first, and the workflow's 10-minute timeout bounds that.
MAX_LOG_BYTES = 4_000_000
MAX_JOBS = 10
MAX_COMMENT_PAGES = 30

_TIMESTAMP = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?Z ?")
_ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)?|\x1b.")
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff\xad"
                      r"\U000e0000-\U000e007f]")  # soft hyphen, word joiner and invisible operators, tag block
_ROW = re.compile(r"^  (\S(?:.*\S)?) {2,}(ok|FAILED\b.*)$")
_SHA = re.compile(r"^[0-9a-f]{40}$")


def gh(*args, input_text=None):
    return subprocess.run(["gh", *args], check=True, capture_output=True, encoding="utf-8", errors="replace",
                          input=input_text).stdout


def clean(line: str) -> str:
    """One log line without its timestamp, escape sequences or control characters."""
    line = _ANSI.sub("", line)
    line = _TIMESTAMP.sub("", line)
    return _CONTROL.sub("", line).rstrip()


def neutralise(line: str) -> str:
    """Make a cleaned log line inert inside the comment's fenced block.

    The comment opens its block with a backtick fence, and only a line of
    backticks can close it, so replacing every backtick keeps the whole quote
    inside the block, where GitHub renders no HTML, link, image or mention.
    Mentions and link syntax are broken as well, so a quote moved out of the
    block stays inert.
    """
    line = line[:MAX_LINE_CHARS]
    line = line.replace("`", "'")
    line = line.replace("@", "@\u200b").replace("](", "]\u200b(").replace("![", "!\u200b[")
    return line


def summary(log: str):
    """The lines worth quoting from a failed run's log, neutralised and bounded.

    run_pr_checks.py wraps each check's output in a ::group:: (`##[group]` in
    the log) and ends with a table of outcomes. Quoted: that table, the output
    of each check the table marks FAILED, and the runner's `##[error]` lines.
    """
    lines = [clean(raw) for raw in log.splitlines()]
    groups, current, table, errors = {}, None, [], []
    in_table = False
    for text in lines:
        if text.startswith("##[group]"):
            current = text[len("##[group]"):].strip()
            groups.setdefault(current, [])
            in_table = False
            continue
        if text.startswith("##[endgroup]"):
            current = None
            continue
        if text.startswith("##[error]"):
            errors.append(text)
            continue
        if text == "Repository checks:":
            table, in_table = [text], True
            continue
        if in_table:
            if _ROW.match(text):
                table.append(text)
                continue
            in_table = False
        if current is not None and text.strip():
            groups[current].append(text)
    failed = [m.group(1) for m in map(_ROW.match, table[1:]) if m and m.group(2).startswith("FAILED")]
    out = []
    for name in failed:
        body = groups.get(name, [])
        out.append(f"--- {name}")
        out.extend(body[:MAX_GROUP_LINES])
        if len(body) > MAX_GROUP_LINES:
            out.append(f"... {len(body) - MAX_GROUP_LINES} more lines in the run's log")
    out.extend(table)
    out.extend(errors[-10:])
    if len(out) > MAX_LINES:
        out = out[:MAX_LINES - 1] + ["... (cut; the run's log has the rest)"]
    return [neutralise(x) for x in out]


def render(lines, head_sha, run_url, resolved=False):
    sha = head_sha[:7] if _SHA.match(head_sha or "") else "unknown"
    if resolved:
        return f"{MARKER}\n**pr-checks: passing** at `{sha}`. The earlier failures are resolved. The other required checks report on their own.\n"
    body = "\n".join(lines) or "(no check summary found in the log; open the run for details)"
    return (f"{MARKER}\n**pr-checks failed** at `{sha}`. [The run]({run_url}) has the full log.\n\n"
            f"```text\n{body}\n```\n\n"
            "To reproduce, commit, write the pull request description to a file and run "
            "`python3 verify/run_pr_checks.py --root . --base origin/main --author <your login> "
            "--body-file <pr-body.md>`. SUBMIT.md and CONTRIBUTING.md say what each check refuses.\n")


def existing_comment(repo, pr):
    for page in range(1, MAX_COMMENT_PAGES + 1):
        comments = json.loads(gh("api", f"repos/{repo}/issues/{pr}/comments?per_page=100&page={page}"))
        for c in comments:
            if MARKER in (c.get("body") or "") and (c.get("user") or {}).get("login") == BOT:
                return c["id"]
        if len(comments) < 100:
            break
    return None


def find_pr(repo: str, head: str, prs: list, head_owner: str = "", head_branch: str = ""):
    """The number of the open PR this workflow_run belongs to, or None.

    A same-repository run names its PR in the event's `pull_requests`; one is
    taken only if its head is the commit that ran and its base is this
    repository. A fork's run carries an empty array, so it is looked up by the
    exact branch it came from: the open PR whose head is
    `<head_owner>:<head_branch>`, accepted only if that head is still the
    commit that ran. This holds for pull_request_target runs too, whose run
    records the pull request's head branch and commit. There is deliberately
    no lookup by commit alone (`/commits/{sha}/pulls`, or scanning open PRs for
    the SHA): anyone can push an existing commit to a fork and open a PR from
    it, and a SHA match would then move another PR's diagnosis comment. Any API
    error or unexpected answer means no PR, so no comment, rather than a wrong one.
    """
    for item in prs if isinstance(prs, list) else []:
        if not isinstance(item, dict) or not isinstance(item.get("number"), int):
            continue
        base_url = ((item.get("base") or {}).get("repo") or {}).get("url") or ""
        if (item.get("head") or {}).get("sha") == head and base_url.endswith(f"/repos/{repo}"):
            return item["number"]
    if not (head_owner and head_branch):
        return None
    q = urllib.parse.quote(f"{head_owner}:{head_branch}", safe="")
    try:
        found = json.loads(gh("api", f"repos/{repo}/pulls?state=open&head={q}"))
    except (subprocess.CalledProcessError, json.JSONDecodeError) as e:
        print(f"could not look up the pull request for the run's head branch: {type(e).__name__}")
        return None
    if not isinstance(found, list):
        return None
    for item in found:
        if isinstance(item, dict) and (item.get("head") or {}).get("sha") == head \
                and isinstance(item.get("number"), int):
            return item["number"]
    return None


def _job_log(repo, job_id):
    """One job's log, or None. Every Actions log holds ANSI colour codes, and gh api refuses a response
    with escape sequences unless passed --allow-escape-sequences (since gh 2.97.0), even into a pipe;
    an older gh does not know the flag and refuses it, so the plain call is the fallback. clean() strips
    the sequences either way."""
    path = f"repos/{repo}/actions/jobs/{job_id}/logs"
    for args in (("api", "--allow-escape-sequences", path), ("api", path)):
        try:
            return gh(*args)
        except subprocess.CalledProcessError:
            continue
    return None


def failed_logs(repo, run_id):
    """The tail of each failed job's log in the run, joined."""
    jobs = json.loads(gh("api", f"repos/{repo}/actions/runs/{run_id}/jobs?filter=latest&per_page=50"))
    logs = []
    for job in (jobs.get("jobs") or [])[:MAX_JOBS]:
        if job.get("conclusion") != "failure" or not isinstance(job.get("id"), int):
            continue
        text = _job_log(repo, job["id"])
        if text is None:
            print(f"could not read the log of job {job['id']}; it is not quoted", file=sys.stderr)
            continue
        logs.append(text[-MAX_LOG_BYTES:])
    return "\n".join(logs)


def main():
    repo, head = os.environ["REPO"], os.environ["HEAD_SHA"]
    run_id, conclusion = os.environ["RUN_ID"], os.environ["CONCLUSION"]
    event = os.environ.get("EVENT", "")
    if event not in EVENTS or conclusion not in ("success", "failure"):
        print("not a pull request run that passed or failed; nothing to do")
        return 0
    if not (re.fullmatch(r"[\w.-]+/[\w.-]+", repo) and run_id.isdigit() and _SHA.match(head)):
        print("unexpected event fields; nothing to do")
        return 0
    try:
        prs = json.loads(os.environ.get("PULL_REQUESTS_JSON") or "[]")
    except json.JSONDecodeError:
        prs = []
    pr = find_pr(repo, head, prs, os.environ.get("HEAD_OWNER", ""), os.environ.get("HEAD_BRANCH", ""))
    if pr is None:
        print("no open pull request at this run's commit; nothing to do")
        return 0
    cid = existing_comment(repo, pr)
    if conclusion == "success":
        if cid:
            gh("api", "-X", "PATCH", f"repos/{repo}/issues/comments/{cid}", "-F", "body=@-",
               input_text=render([], head, "", resolved=True))
        return 0
    body = render(summary(failed_logs(repo, run_id)), head, f"https://github.com/{repo}/actions/runs/{run_id}")
    if cid:
        gh("api", "-X", "PATCH", f"repos/{repo}/issues/comments/{cid}", "-F", "body=@-", input_text=body)
    else:
        gh("api", "-X", "POST", f"repos/{repo}/issues/{pr}/comments", "-F", "body=@-", input_text=body)
    return 0


if __name__ == "__main__":
    sys.exit(main())
