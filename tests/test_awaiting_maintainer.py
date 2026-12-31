"""The issue that lists the submissions waiting for a maintainer (verify/awaiting_maintainer.py)."""

import json
import pathlib
import re

import pytest

import awaiting_maintainer as A

ROOT = pathlib.Path(__file__).resolve().parent.parent
REPO = "o/r"
HEAD = "a" * 40


class FakeGh:
    """The API as awaiting_maintainer asks for it: reads by path, and every write recorded."""

    def __init__(self, pulls=(), files=None, preflight=None, runs=(), issues=(), source=None, shared=()):
        self.shared = shared
        self.pulls, self.files, self.preflight = pulls, files or {}, preflight or {}
        self.runs, self.issues, self.source, self.writes = runs, issues, source, []

    def __call__(self, *args, data=None):
        if "-X" in args:
            self.writes.append((args[args.index("-X") + 1], args[-1], data))
            return "{}"
        path = args[2]
        if "/actions/workflows/official.yml/runs" in path:
            out = [{"title": t} for s, t in self.runs if f"status={s}&" in path]
        elif "/actions/workflows/official-baselines.yml/runs" in path:
            out = [{"title": t} for s, t in self.shared if f"status={s}&" in path]
        elif m := re.search(r"/pulls/(\d+)/files", path):
            out = [{"name": f} for f in self.files.get(int(m.group(1)), [])]
        elif "/check-runs" in path:
            out = [{"conclusion": c} for c in self.preflight.get(path.split("/commits/")[1][:40], [])]
        elif "/commits?path=" in path:
            out = [{"sha": "c" * 40}] if self.source else []
        elif path.endswith("/pulls"):
            out = [{"number": self.source[0], "head": self.source[1], "merged": "2026-12-22T00:00:00Z"}]
        elif "/pulls?state=open" in path:
            out = list(self.pulls)
        elif "/issues?state=open" in path:
            out = list(self.issues)
        else:
            raise AssertionError(path)
        return "\n".join(json.dumps(o) for o in out)


def _pr(number, head=HEAD, branch="patch-1", frm="someone/fork", draft=False, by="someone"):
    return {"number": number, "draft": draft, "head": head, "branch": branch, "from": frm, "by": by}


def _tree(tmp_path, merged=(), done=()):
    (tmp_path / "submissions").mkdir()
    (tmp_path / "board" / "results").mkdir(parents=True)
    (tmp_path / ".github").mkdir()
    (tmp_path / ".github" / "CODEOWNERS").write_text("# owners\n* @one @two\n/submissions/\n")
    for sid in {*merged, *done}:
        (tmp_path / "submissions" / sid).mkdir()
    for sid in done:
        (tmp_path / "board" / "results" / f"{sid}.json").write_text("{}")
    return tmp_path


def _entries(monkeypatch, tmp_path, fake, **tree):
    monkeypatch.setattr(A, "gh", fake)
    return A.entries(REPO, _tree(tmp_path, **tree))


ENTRY = {7: ["submissions/new/submission.json", "submissions/new/decoder.py"]}


@pytest.mark.parametrize("preflight, state", [([], "approve"), (["success"], "run"), (["failure"], "author"), ([None], "author")])
def test_an_open_pull_request_waits_for_approval_a_run_or_its_author(monkeypatch, tmp_path, preflight, state):
    fake = FakeGh([_pr(7)], ENTRY, {HEAD: preflight})
    assert _entries(monkeypatch, tmp_path, fake) == [("new", state, 7, HEAD)]


def test_a_merged_entry_without_a_result_needs_a_run_and_one_with_a_result_does_not(monkeypatch, tmp_path):
    fake = FakeGh(source=(5, HEAD))
    assert _entries(monkeypatch, tmp_path, fake, merged=["late"], done=["old"]) == [("late", "run", 5, HEAD)]
    text = A.report(REPO, [("late", "run", 5, HEAD)])
    assert f"-f pr_number=5 -f commit_sha={HEAD} -f submission_id=late" in text
    assert "Start the run by hand" in A.step(REPO, "late", "run", None, None)


def test_a_shared_run_of_baselines_is_a_run_of_each(monkeypatch, tmp_path):
    title = f"official baselines 3:{'b' * 40}:other 7:{HEAD}:new"
    fake = FakeGh([_pr(7)], ENTRY, {HEAD: ["success"]}, shared=[("queued", title)])
    assert _entries(monkeypatch, tmp_path, fake) == [("new", "running", 7, HEAD)]


def test_a_shared_run_with_a_title_cut_short_warns_about_the_baselines_it_may_hold(monkeypatch, tmp_path):
    # GitHub keeps about 500 characters of a run's title. The last name here is only the start of one.
    title = f"official baselines 3:{'b' * 40}:base-a 4:{'b' * 40}:base..."
    root = _tree(tmp_path, merged=["base", "base-a", "base-b", "entry"])
    for sid in ("base", "base-a", "base-b", "entry"):
        (root / "submissions" / sid / "submission.json").write_text(json.dumps({"baseline": sid != "entry"}))
    monkeypatch.setattr(A, "gh", FakeGh(source=(5, HEAD), shared=[("in_progress", title)]))
    found = A.entries(REPO, root)
    assert [(sid, state) for sid, state, _, _ in found] == [
        ("base", "shared"), ("base-a", "running"), ("base-b", "shared"), ("entry", "run")]
    text = A.step(REPO, *found[2])
    assert "gh workflow run" not in text and "before starting" in text
    assert A.keys(found) == ["entry:run"]  # nobody is asked to act on the baselines


@pytest.mark.parametrize("status", ["queued", "in_progress", "pending", "waiting"])
def test_an_entry_whose_run_is_queued_or_in_progress_needs_nothing(monkeypatch, tmp_path, status):
    fake = FakeGh([_pr(7)], ENTRY, {HEAD: ["success"]}, runs=[(status, "official new"), (status, "official")])
    found = _entries(monkeypatch, tmp_path, fake)
    assert found == [("new", "running", 7, HEAD)] and A.keys(found) == []


def test_a_results_pull_request_is_the_next_step_and_a_fork_cannot_pose_as_one(monkeypatch, tmp_path):
    fake = FakeGh([_pr(9, branch="results/late-one-123", frm=REPO, by=A.BOT), _pr(10, branch="results/fake-1")],
                  source=(5, HEAD))
    assert _entries(monkeypatch, tmp_path, fake, merged=["late-one"]) == [("late-one", "result", 9, None)]
    assert "Close and reopen it" in A.step(REPO, "late-one", "result", 9, None)


def test_a_results_pull_request_opened_by_the_app_needs_only_the_merge(monkeypatch, tmp_path):
    fake = FakeGh([_pr(9, branch="results/late-one-123", frm=REPO, by="decoder-results[bot]")], source=(5, HEAD))
    found = _entries(monkeypatch, tmp_path, fake, merged=["late-one"])
    assert found == [("late-one", "merge", 9, None)] and A.keys(found) == ["late-one:merge"]
    text = A.report(REPO, found)
    assert "#9. Merge it once its checks are green" in text and "reopen" not in text
    assert "<!-- awaiting: late-one:merge -->" in text and A.MARKER.search(text)


def test_the_run_step_names_the_unclaimed_input():
    text = A.step(REPO, "new", "run", 7, HEAD)
    command, note = text.split("  ```\n\n")
    assert "unclaimed" not in command and "claims no task and is not a baseline, add `-f unclaimed=true`" in note


def test_drafts_and_pull_requests_without_a_new_entry_are_ignored(monkeypatch, tmp_path):
    files = {7: ENTRY[7], 8: ["README.md"], 9: ["submissions/old/submission.json"],
             10: ["submissions/Bad `id`/submission.json", "submissions/x/y/submission.json"]}
    fake = FakeGh([_pr(7, draft=True), _pr(8), _pr(9), _pr(10)], files)
    assert _entries(monkeypatch, tmp_path, fake, done=["old"]) == []


def _main(monkeypatch, tmp_path, fake, **tree):
    monkeypatch.setattr(A, "gh", fake)
    assert A.main(["--repo", REPO, "--root", str(_tree(tmp_path, **tree))]) == 0
    return fake.writes


def _issue(marker, title=A.TITLE, by=A.BOT):
    return {"number": 3, "title": title, "body": f"x\n<!-- awaiting: {marker} -->", "by": by, "pull": False}


def test_the_first_waiting_entry_opens_the_issue_and_mentions_the_maintainers(monkeypatch, tmp_path):
    (method, path, data), = _main(monkeypatch, tmp_path, FakeGh([_pr(7)], ENTRY))
    assert (method, path) == ("POST", "repos/o/r/issues") and data["title"] == A.TITLE
    assert data["body"].startswith("@one @two") and "<!-- awaiting: new:approve -->" in data["body"]


def test_no_issue_is_opened_when_nothing_needs_a_maintainer(monkeypatch, tmp_path):
    assert _main(monkeypatch, tmp_path, FakeGh([_pr(7)], ENTRY, {HEAD: ["failure"]})) == []


def test_an_update_comments_only_when_an_entry_newly_needs_a_step(monkeypatch, tmp_path):
    same = FakeGh([_pr(7)], ENTRY, issues=[_issue("new:approve")])
    assert [w[0] for w in _main(monkeypatch, tmp_path, same)] == ["PATCH"]


def test_a_new_state_comments_and_an_empty_list_keeps_the_issue_open(monkeypatch, tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    ready = FakeGh([_pr(7)], ENTRY, {HEAD: ["success"]}, issues=[_issue("new:approve")])
    patch, comment = _main(monkeypatch, tmp_path / "a", ready)
    assert patch[2]["state"] == "open" and comment[1] == "repos/o/r/issues/3/comments" and "`new`" in comment[2]["body"]
    (method, _, data), = _main(monkeypatch, tmp_path / "b", FakeGh(issues=[_issue("new:run")]))
    assert method == "PATCH" and data["state"] == "open"
    assert "Nothing is waiting for a maintainer right now." in data["body"]


def test_preflight_running_state_preserves_prior_keys_and_avoids_reping(monkeypatch, tmp_path):
    # First run: preflight passed -> pinged new:run.
    # Second run: preflight re-run in progress (status=in_progress, conclusion=None).
    assert A.classify_preflight([{"status": "in_progress", "conclusion": None}]) == "preflight"
    assert A.classify_preflight([{"status": "queued", "conclusion": None}]) == "preflight"
    assert A.classify_preflight([{"status": "completed", "conclusion": "failure"}]) == "author"
    assert A.classify_preflight([{"status": "completed", "conclusion": "success"}]) == "run"
    assert A.classify_preflight([]) == "approve"
    orig_call = FakeGh.__call__

    def call_with_status(self, *args, data=None):
        if "-X" not in args and "/check-runs" in args[2]:
            return json.dumps({"status": "in_progress", "conclusion": None})
        return orig_call(self, *args, data=data)

    monkeypatch.setattr(FakeGh, "__call__", call_with_status)
    fake = FakeGh([_pr(7)], ENTRY, issues=[_issue("new:run")])
    writes = _main(monkeypatch, tmp_path, fake)
    assert [w[0] for w in writes] == ["PATCH"]
    assert "<!-- awaiting: new:run -->" in writes[0][2]["body"]
    assert "Preflight is queued or running on #7" in writes[0][2]["body"]


def test_pending_out_writes_merged_metadata(monkeypatch, tmp_path):
    root = _tree(tmp_path, merged=["late"])
    (root / "submissions" / "late" / "submission.json").write_text(json.dumps({
        "authors": ["@alice"], "training_regime": "general",
        "task_ids": ["qldpc-memory.72-12-6@0.2.0"], "claims": ["qldpc-memory.72-12-6"],
    }))
    out = tmp_path / "pending.json"
    monkeypatch.setattr(A, "gh", FakeGh(source=(5, HEAD)))
    assert A.main(["--repo", REPO, "--root", str(root), "--dry-run", "--pending-out", str(out)]) == 0
    data = json.loads(out.read_text())
    assert len(data["entries"]) == 1
    entry = data["entries"][0]
    assert entry["submission_id"] == "late"
    assert entry["state"] == "run"
    assert entry["stage"] == "awaiting official run"
    assert entry["authors"] == ["@alice"]
    assert entry["pr_number"] == 5


def test_only_the_bots_own_issue_is_read_back(monkeypatch, tmp_path):
    fake = FakeGh([_pr(7)], ENTRY, issues=[_issue("new:approve", by="mallory"), _issue("new:approve", title="other")])
    (method, path, _), = _main(monkeypatch, tmp_path, fake)
    assert (method, path) == ("POST", "repos/o/r/issues")


def test_the_maintainers_come_from_codeowners():
    assert len(A.maintainers(ROOT)) == 2


def test_the_workflow_reads_main_only_and_the_official_run_names_its_entry_and_queues():
    wf = (ROOT / ".github" / "workflows" / "awaiting.yml").read_text()
    assert "ref: ${{ github.event.repository.default_branch }}" in wf and "github.event.workflow_run" not in wf
    assert re.findall(r"^      (\S+): write", wf, re.M) == ["issues"]
    names = re.search(r"workflows: \[(.*)\]", wf).group(1).split(", ")
    for name in names:
        assert (ROOT / ".github" / "workflows" / f"{name}.yml").read_text().count(f"\nname: {name}\n") + \
            (ROOT / ".github" / "workflows" / f"{name}.yml").read_text().startswith(f"name: {name}\n") == 1, name
    official = (ROOT / ".github" / "workflows" / "official.yml").read_text()
    # The id must be readable from the run's name, and a third start must not cancel the second.
    assert "\nrun-name: official ${{ inputs.submission_id }}\n" in official
    assert re.search(r"^concurrency:\n  group: .*\n  cancel-in-progress: false\n  queue: max\n", official, re.M)
