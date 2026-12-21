"""Official-run bookkeeping: the claim is fixed up front, the cap holds, and a win moves the leader."""

import json
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "evaluator"))
import official  # noqa: E402

SHA = "ab" * 20


def candidate(tmp, claims, authors=("@alice",), regime="general"):
    d = tmp / "candidate" / "submissions" / "my-decoder"
    d.mkdir(parents=True, exist_ok=True)
    (d / "submission.json").write_text(json.dumps({
        "decoder": "dec:decoder", "training_regime": regime, "authors": list(authors),
        "task_ids": ["qldpc-memory.72-12-6@0.1.0", "qldpc-memory.56-6-7@0.1.0"], "claims": claims}))
    return tmp / "candidate"


@pytest.fixture
def board(tmp_path, monkeypatch):
    b = tmp_path / "board"
    b.mkdir()
    (b / "leaders.json").write_text((ROOT / "board" / "leaders.json").read_text())
    s = tmp_path / "suite.json"
    s.write_text((ROOT / "suite" / "suite.json").read_text())
    monkeypatch.setattr(official, "BOARD", b)
    monkeypatch.setattr(official, "SUITE", s)
    return b


def test_prepare_fixes_the_claim_and_lists_tasks(tmp_path, board, capsys):
    c = candidate(tmp_path, ["qldpc-memory.72-12-6"])
    official.main(["prepare", "--candidate", str(c), "--id", "my-decoder", "--commit", SHA, "--out", str(tmp_path / "plan.json")])
    plan = json.loads((tmp_path / "plan.json").read_text())
    assert plan["claims"] == ["qldpc-memory.72-12-6"] and plan["tracks"] == ["qldpc-memory"]
    assert plan["task_version"] == official.suite_version()
    assert len(json.loads(capsys.readouterr().out)["include"]) == 2
    assert plan["submission_commit"] == SHA
    assert plan["submission_tree_sha256"] == official.tree_sha256(c / "submissions" / "my-decoder")


def test_prepare_refuses_a_short_commit(tmp_path, board):
    c = candidate(tmp_path, [])
    with pytest.raises(SystemExit, match="40-hex"):
        official.main(["prepare", "--candidate", str(c), "--id", "my-decoder", "--commit", "abc123",
                       "--out", str(tmp_path / "p.json")])


def test_attempt_cap(tmp_path, board):
    ver = official.suite_version()
    (board / "attempts.json").write_text(json.dumps({"attempts": [
        {"task_version": ver, "authors": ["@Alice"], "claims": ["qldpc-memory.72-12-6"], "training_regime": "general"},
        {"task_version": ver, "authors": ["@ALICE"], "claims": ["qldpc-memory.72-12-6"], "training_regime": "general"},
        {"task_version": ver, "authors": ["@alice"], "claims": ["qldpc-memory.72-12-6"], "training_regime": "general"},
    ]}))
    c = candidate(tmp_path, ["qldpc-memory.72-12-6"])
    with pytest.raises(SystemExit, match="all 3"):
        official.main(["prepare", "--candidate", str(c), "--id", "my-decoder", "--commit", SHA, "--out", str(tmp_path / "p.json")])


def test_attempt_cap_is_shared_across_both_regimes(tmp_path, board):
    ver = official.suite_version()
    (board / "attempts.json").write_text(json.dumps({"attempts": [
        {"task_version": ver, "authors": ["@Alice"], "claims": ["qldpc-memory.72-12-6"], "training_regime": "general"},
        {"task_version": ver, "authors": ["@alice"], "claims": ["qldpc-memory.72-12-6"], "training_regime": "general"},
        {"task_version": ver, "authors": ["@ALICE"], "claims": ["qldpc-memory.72-12-6"],
         "training_regime": "instance_specific"},
    ]}))
    for regime in ("general", "instance_specific"):
        c = candidate(tmp_path, ["qldpc-memory.72-12-6"], regime=regime)
        with pytest.raises(SystemExit, match="all 3"):
            official.main(["prepare", "--candidate", str(c), "--id", "my-decoder", "--commit", SHA, "--out", str(tmp_path / "p.json")])


def test_version_bump_resets_the_attempt_cap(tmp_path, board):
    old_ver = official.suite_version()
    (board / "attempts.json").write_text(json.dumps({"attempts": [
        {"task_version": old_ver, "authors": ["@Alice"], "claims": ["qldpc-memory.72-12-6"],
         "training_regime": "general"}] * 3}))
    suite_doc = json.loads(official.SUITE.read_text())
    suite_doc["version"] = "0.1.0"
    official.SUITE.write_text(json.dumps(suite_doc))
    c = candidate(tmp_path, ["qldpc-memory.72-12-6"])
    official.main(["prepare", "--candidate", str(c), "--id", "my-decoder", "--commit", SHA, "--out", str(tmp_path / "plan.json")])
    plan = json.loads((tmp_path / "plan.json").read_text())
    assert plan["task_version"] == "0.1.0"


def test_claim_outside_the_entry_is_refused(tmp_path, board):
    c = candidate(tmp_path, ["surface-memory.49-1-7"])
    with pytest.raises(SystemExit, match="claimed"):
        official.main(["prepare", "--candidate", str(c), "--id", "my-decoder", "--commit", SHA, "--out", str(tmp_path / "p.json")])


def test_publish_records_the_attempt_and_moves_the_leader(tmp_path, board):
    plan = {"submission_commit": SHA, "submission_tree_sha256": "cd" * 32,
            "submission_id": "my-decoder", "task_version": "0.1.0-draft", "decoder": "dec:decoder",
            "training_regime": "general", "authors": ["@alice"], "baseline": False, "claims": ["qldpc-memory.72-12-6"]}
    env = {"label": "official", "verdicts": {"qldpc-memory.72-12-6": {"significant_record": True},
                                             "qldpc-memory.56-6-7": {"significant_record": False}}}
    (tmp_path / "plan.json").write_text(json.dumps(plan))
    (tmp_path / "env.json").write_text(json.dumps(env))
    official.main(["publish", "--envelope", str(tmp_path / "env.json"), "--plan", str(tmp_path / "plan.json"),
                   "--run-url", "https://example.org/run"])
    leaders = json.loads((board / "leaders.json").read_text())["leaders"]
    assert leaders["qldpc-memory.72-12-6|general"]["id"] == "my-decoder"
    assert "qldpc-memory.72-12-6|instance_specific" not in leaders
    ledger = json.loads((board / "attempts.json").read_text())["attempts"]
    assert ledger[-1]["significant_records"] == ["qldpc-memory.72-12-6"]
    assert ledger[-1]["task_version"] == "0.1.0-draft"
    rec = json.loads((board / "results" / "my-decoder.json").read_text())
    assert rec["task_version"] == "0.1.0-draft"
    assert rec["submission_commit"] == SHA and rec["submission_tree_sha256"] == "cd" * 32


def test_publish_moves_both_leaders_when_a_general_record_also_beat_instance_specific(tmp_path, board):
    plan = {"submission_commit": SHA, "submission_tree_sha256": "cd" * 32,
            "submission_id": "my-decoder", "decoder": "dec:decoder", "training_regime": "general",
            "authors": ["@alice"], "baseline": False, "claims": ["qldpc-memory.72-12-6"]}
    env = {"label": "official",
           "verdicts": {"qldpc-memory.72-12-6": {"significant_record": True, "replaces_instance_specific": True}}}
    (tmp_path / "plan.json").write_text(json.dumps(plan))
    (tmp_path / "env.json").write_text(json.dumps(env))
    official.main(["publish", "--envelope", str(tmp_path / "env.json"), "--plan", str(tmp_path / "plan.json"),
                   "--run-url", "https://example.org/run"])
    leaders = json.loads((board / "leaders.json").read_text())["leaders"]
    assert leaders["qldpc-memory.72-12-6|general"]["id"] == "my-decoder"
    assert leaders["qldpc-memory.72-12-6|instance_specific"]["id"] == "my-decoder"


@pytest.mark.parametrize("label", ["draft", None])
def test_a_draft_record_is_logged_but_never_moves_a_leader(tmp_path, board, capsys, label):
    before = (board / "leaders.json").read_text()
    plan = {"submission_commit": SHA, "submission_tree_sha256": "cd" * 32,
            "submission_id": "my-decoder", "task_version": "0.1.0-draft", "decoder": "dec:decoder",
            "training_regime": "general", "authors": ["@alice"], "baseline": False, "claims": ["qldpc-memory.72-12-6"]}
    env = {"verdicts": {"qldpc-memory.72-12-6": {"significant_record": True, "replaces_instance_specific": True}}}
    if label:
        env["label"] = label
    (tmp_path / "plan.json").write_text(json.dumps(plan))
    (tmp_path / "env.json").write_text(json.dumps(env))
    official.main(["publish", "--envelope", str(tmp_path / "env.json"), "--plan", str(tmp_path / "plan.json"),
                   "--run-url", "https://example.org/run"])
    assert (board / "leaders.json").read_text() == before
    out = json.loads(capsys.readouterr().out)
    assert out["significant_records"] == ["qldpc-memory.72-12-6"] and out["leaders_moved"] == []
    row = json.loads((board / "attempts.json").read_text())["attempts"][-1]
    assert row["label"] == "draft" and row["significant_records"] == ["qldpc-memory.72-12-6"]


def _stage(res, task, stage, regime="general", leader_is="is-entry", dnf=False, suffix=""):
    d = res / f"{task}.{stage}{suffix}"
    d.mkdir(parents=True)
    (d / "result.json").write_text(json.dumps({"task": task, "regime": regime, "leader": "baseline",
                                               "leader_is": leader_is, "decoders": {"claimant": {"dnf": dnf}}}))


def _plan(tmp, claims, regime="general"):
    p = tmp / "plan.json"
    p.write_text(json.dumps({"training_regime": regime, "claims": claims}))
    return str(p)


def _leader_is(res, stage, plan, capsys):
    official.main(["leader-is", "--results", str(res), "--stage", stage, "--plan", plan])
    return [m["task"] for m in json.loads(capsys.readouterr().out)["include"]]


def test_leader_is_lists_only_general_claims_with_a_separate_instance_specific_leader(tmp_path, capsys):
    res = tmp_path / "results"
    for task, regime, leader_is in [("qldpc-memory.72-12-6", "general", "is-entry"),
                                    ("qldpc-memory.56-6-7", "general", "baseline"),
                                    ("qldpc-memory.48-4-7", "instance_specific", None)]:
        for stage in ("A", "B"):
            _stage(res, task, stage, regime, leader_is)
    plan = _plan(tmp_path, ["qldpc-memory.72-12-6", "qldpc-memory.56-6-7", "qldpc-memory.48-4-7"])
    assert _leader_is(res, "A", plan, capsys) == ["qldpc-memory.72-12-6"]
    assert _leader_is(res, "B", plan, capsys) == []  # no stage-a.json: nothing passed seed A
    (res / "stage-a.json").write_text(json.dumps({"seed_b_leader_is_tasks": ["qldpc-memory.72-12-6"]}))
    assert _leader_is(res, "B", plan, capsys) == ["qldpc-memory.72-12-6"]


def test_leader_is_schedules_only_claimed_tasks(tmp_path, capsys):
    res = tmp_path / "results"
    for task in ("qldpc-memory.72-12-6", "qldpc-memory.56-6-7"):
        _stage(res, task, "A")
    assert _leader_is(res, "A", _plan(tmp_path, ["qldpc-memory.56-6-7"]), capsys) == ["qldpc-memory.56-6-7"]
    assert _leader_is(res, "A", _plan(tmp_path, []), capsys) == []
    # An instance_specific plan never needs the other regime's leader.
    assert _leader_is(res, "A", _plan(tmp_path, ["qldpc-memory.56-6-7"], "instance_specific"), capsys) == []


def test_leader_is_waits_for_a_dnf_claimant_to_finish_its_rerun(tmp_path, capsys):
    res = tmp_path / "results"
    _stage(res, "qldpc-memory.72-12-6", "A", dnf=True)
    _stage(res, "qldpc-memory.56-6-7", "A", dnf=True)
    plan = _plan(tmp_path, ["qldpc-memory.72-12-6", "qldpc-memory.56-6-7"])
    assert _leader_is(res, "A", plan, capsys) == []  # DNF on the first try, no rerun yet
    _stage(res, "qldpc-memory.72-12-6", "A", suffix="-rerun")              # the rerun finished
    _stage(res, "qldpc-memory.56-6-7", "A", dnf=True, suffix="-rerun")     # DNF again: final
    assert _leader_is(res, "A", plan, capsys) == ["qldpc-memory.72-12-6"]


def test_a_task_bump_resets_only_that_tasks_attempt_cap(tmp_path, board):
    ver = official.suite_version()
    (board / "attempts.json").write_text(json.dumps({"attempts": [
        {"task_version": ver, "authors": ["@alice"], "training_regime": "general",
         "claims": ["qldpc-memory.72-12-6", "qldpc-memory.56-6-7"]}] * 3}))
    suite_doc = json.loads(official.SUITE.read_text())
    for t in suite_doc["tasks"]:
        if t["id"].startswith("qldpc-memory.72-12-6-"):
            t["version"] = "0.1.1"
    official.SUITE.write_text(json.dumps(suite_doc))
    assert official.task_version("qldpc-memory.72-12-6") == "0.1.1"
    assert official.task_version("qldpc-memory.56-6-7") == ver
    c = candidate(tmp_path, ["qldpc-memory.72-12-6"])
    official.main(["prepare", "--candidate", str(c), "--id", "my-decoder", "--commit", SHA, "--out", str(tmp_path / "plan.json")])
    plan = json.loads((tmp_path / "plan.json").read_text())
    assert plan["task_versions"] == {"qldpc-memory.72-12-6": "0.1.1", "qldpc-memory.56-6-7": ver}
    c = candidate(tmp_path, ["qldpc-memory.56-6-7"])
    with pytest.raises(SystemExit, match="all 3"):
        official.main(["prepare", "--candidate", str(c), "--id", "my-decoder", "--commit", SHA, "--out", str(tmp_path / "p.json")])


def test_the_ledger_row_records_each_claimed_tasks_version(tmp_path, board):
    plan = {"submission_commit": SHA, "submission_tree_sha256": "cd" * 32,
            "submission_id": "my-decoder", "decoder": "dec:decoder", "training_regime": "general",
            "authors": ["@alice"], "baseline": False, "claims": ["qldpc-memory.72-12-6"], "task_version": "0.1.0",
            "task_versions": {"qldpc-memory.72-12-6": "0.1.1", "qldpc-memory.56-6-7": "0.1.0"}}
    (tmp_path / "plan.json").write_text(json.dumps(plan))
    (tmp_path / "env.json").write_text(json.dumps({"label": "draft", "verdicts": {}}))
    official.main(["publish", "--envelope", str(tmp_path / "env.json"), "--plan", str(tmp_path / "plan.json"),
                   "--run-url", "https://example.org/run"])
    row = json.loads((board / "attempts.json").read_text())["attempts"][-1]
    assert row["task_versions"] == {"qldpc-memory.72-12-6": "0.1.1"}


@pytest.mark.parametrize("task_ids, needle", [
    ([], "task_ids is empty"),
    (["qldpc-memory.72-12-6@0.1.0", "qldpc-memory.72-12-6@0.1.0"], "names a task twice"),
])
def test_prepare_refuses_empty_or_repeated_task_ids(tmp_path, board, task_ids, needle):
    c = candidate(tmp_path, [])
    sub = c / "submissions" / "my-decoder" / "submission.json"
    doc = json.loads(sub.read_text())
    doc["task_ids"] = task_ids
    sub.write_text(json.dumps(doc))
    with pytest.raises(SystemExit, match=needle):
        official.main(["prepare", "--candidate", str(c), "--id", "my-decoder", "--commit", SHA,
                       "--out", str(tmp_path / "p.json")])
