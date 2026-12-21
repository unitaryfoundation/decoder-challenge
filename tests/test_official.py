"""Official-run bookkeeping: the claim is fixed up front, the cap holds, and a win moves the leader."""

import json
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "evaluator"))
import official  # noqa: E402

sys.path.insert(0, str(ROOT / "site"))
import site_data  # noqa: E402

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


# ---------------------------------------------------------------- a DNF reigning record (RULES.md)

T1, T2 = "qldpc-memory.72-12-6", "qldpc-memory.56-6-7"


def _decoders(res, task, stage, suffix="", **dnf):
    d = res / f"{task}.{stage}{suffix}"
    d.mkdir(parents=True)
    (d / "result.json").write_text(json.dumps({"task": task, "decoders": {r: {"dnf": v} for r, v in dnf.items()}}))


def _dnf(res, stage, capsys, plan=None):
    official.main(["dnf", "--results", str(res), "--stage", stage] + (["--plan", plan] if plan else []))
    return json.loads(capsys.readouterr().out)["include"]


def test_dnf_lists_a_dnf_leader_of_a_claimed_task_for_its_rerun(tmp_path, capsys):
    res = tmp_path / "results"
    _decoders(res, T1, "A", claimant=False)
    _decoders(res, T1, "A", "-leader", leader=True)
    _decoders(res, T2, "A", claimant=True)
    _decoders(res, T2, "A", "-leader", leader=True)
    assert _dnf(res, "A", capsys, _plan(tmp_path, [T1])) == [{"task": T2, "role": "claimant"},
                                                             {"task": T1, "role": "leader"}]
    assert _dnf(res, "A", capsys, _plan(tmp_path, [])) == [{"task": T2, "role": "claimant"}]
    # A leader decoded in the claimant's own job is read from there.
    res2 = tmp_path / "r2"
    _decoders(res2, T1, "B", claimant=False, leader=True)
    assert _dnf(res2, "B", capsys, _plan(tmp_path, [T1])) == [{"task": T1, "role": "leader"}]


def _publish(tmp, board, plan, env, url, archive=None):
    (tmp / "plan.json").write_text(json.dumps(plan))
    (tmp / "env.json").write_text(json.dumps(env))
    official.main(["publish", "--envelope", str(tmp / "env.json"), "--plan", str(tmp / "plan.json"),
                   "--run-url", url] + (["--archive-url", archive, "--archive-sha256", "aa" * 32] if archive else []))
    return json.loads((board / "attempts.json").read_text())["attempts"]


def _result(task, lfr, **stage_b):
    return {"claimant": {"dnf": False, "pooled": {"failures": int(lfr * 2000), "shots": 2000, "lfr": lfr}},
            "stage_a": {"shots_per_basis": 1000}, **({"stage_b": stage_b} if stage_b else {})}


def _first_run(plan):
    """Run 1 of the attempt: a record on T1, and T2 owed a fresh seed pair (the reigning record DNF)."""
    confirm = {"kind": "dnf_confirmation", "stage": "A", "role": "leader", "task": T2,
               "first_try": {"id": "baseline", "dnf": True}, "finished": False}
    return {"label": "official", "envelope_sha256": "ee" * 32, "claim": plan, "checks": {"passed": True},
            "tasks": {T1: _result(T1, 0.01, seed="B1"), T2: _result(T2, 0.02)},
            "valid_tasks": {T1: True, T2: True},
            "stage_a": {T1: {"claimed": True, "p": 1e-4}, T2: {"claimed": True, "p": 1.0}},
            "verdicts": {T1: {"significant_record": True},
                         T2: {"significant_record": False, "rerun_fresh_seed_pair": True, "reason": "DNF"}},
            "protocol_reruns": [confirm, {"kind": "fresh_seed_pair", "task": T2, "reason": "DNF"}],
            "fresh_seed_pair_tasks": [T2]}


def _prepare(tmp, c):
    official.main(["prepare", "--candidate", str(c), "--id", "my-decoder", "--commit", SHA,
                   "--out", str(tmp / "plan.json")])
    return json.loads((tmp / "plan.json").read_text())


def test_a_fresh_seed_pair_is_owed_and_rerun_under_the_same_attempt(tmp_path, board, capsys):
    c = candidate(tmp_path, [T1, T2])
    plan = _prepare(tmp_path, c)
    assert "protocol_rerun" not in plan
    env1 = _first_run(plan)
    rows = _publish(tmp_path, board, plan, env1, "https://example.org/1", archive="https://example.org/a1")
    assert len(rows) == 1 and rows[0]["fresh_seed_pair"] == [T2] and rows[0]["significant_records"] == [T1]
    assert [x["kind"] for x in rows[0]["protocol_reruns"]] == ["dnf_confirmation", "fresh_seed_pair"]
    assert rows[0]["protocol_reruns"][0]["run_url"] == "https://example.org/1"
    leaders = json.loads((board / "leaders.json").read_text())["leaders"]
    assert leaders[f"{T1}|general"]["id"] == "my-decoder" and f"{T2}|general" not in leaders
    first = json.loads((board / "results" / "my-decoder.json").read_text())
    # The author has used all three attempts on T2 since; the owed rerun is the same attempt, so it runs.
    ledger = json.loads((board / "attempts.json").read_text())
    ledger["attempts"] = [dict(rows[0], submission_id="other", fresh_seed_pair=[])] * 2 + ledger["attempts"]
    (board / "attempts.json").write_text(json.dumps(ledger))
    capsys.readouterr()
    plan2 = _prepare(tmp_path, c)
    # Run 2 runs and claims only the owed task: T1 is settled, and is never decoded again.
    assert plan2["claims"] == [T2] and plan2["tasks"] == [T2]
    assert plan2["protocol_rerun"] == {"attempt_run_url": "https://example.org/1", "envelope_sha256": "ee" * 32,
                                       "tasks": [T2]}
    assert json.loads(capsys.readouterr().out)["include"] == [{"task": T2}]  # stdout: the matrix only
    # Run 2 decodes T2 alone, on fresh seeds A and B, and wins it.
    env2 = {"label": "official", "envelope_sha256": "ff" * 32, "claim": plan2, "checks": {"passed": True},
            "tasks": {T2: _result(T2, 0.015, seed="B2")}, "valid_tasks": {T2: True},
            "stage_a": {T1: {"claimed": False, "p": 1.0}, T2: {"claimed": True, "p": 1e-4}},
            "verdicts": {T1: {"significant_record": False}, T2: {"significant_record": True}},
            "protocol_reruns": [], "fresh_seed_pair_tasks": []}
    rows = _publish(tmp_path, board, plan2, env2, "https://example.org/2", archive="https://example.org/a2")
    # The record keeps run 1 whole, and appends run 2 with its own commit, archive and envelope.
    rec = json.loads((board / "results" / "my-decoder.json").read_text())
    assert {k: v for k, v in rec.items() if k != "fresh_seed_pair_runs"} == first
    assert rec["fresh_seed_pair_runs"] == [{
        "run_url": "https://example.org/2", "submission_commit": SHA,
        "submission_tree_sha256": plan2["submission_tree_sha256"], "valid": True,
        "arrays_archive": {"url": "https://example.org/a2", "sha256": "aa" * 32}, "envelope": env2}]
    # The ledger: the same row, the union of its records, and nothing owed any more.
    mine = [r for r in rows if r["submission_id"] == "my-decoder"]
    assert len(rows) == 3 and len(mine) == 1
    assert mine[0]["significant_records"] == [T1, T2] and mine[0]["fresh_seed_pair"] == []
    assert mine[0]["protocol_reruns"][-1] == {"kind": "fresh_seed_pair_run", "tasks": [T2],
                                              "run_url": "https://example.org/2", "significant_records": [T2]}
    leaders = json.loads((board / "leaders.json").read_text())["leaders"]
    assert leaders[f"{T1}|general"]["id"] == leaders[f"{T2}|general"]["id"] == "my-decoder"
    # The board reads T1 from run 1 and T2 from run 2.
    eff = site_data.effective_envelope(rec)
    assert eff["tasks"][T1]["stage_b"]["seed"] == "B1" and eff["tasks"][T2]["stage_b"]["seed"] == "B2"
    assert eff["verdicts"][T1]["significant_record"] and eff["verdicts"][T2]["significant_record"]
    assert eff["stage_a"][T1]["claimed"] and eff["stage_a"][T2]["p"] == 1e-4
    assert eff["fresh_seed_pair_tasks"] == [] and eff["task_runs"] == {T2: "https://example.org/2"}
    # Nothing owed: the next run is a new attempt, and the cap applies.
    with pytest.raises(SystemExit, match="all 3"):
        _prepare(tmp_path, c)


def test_failed_checks_in_the_fresh_pair_leave_the_settled_task_untouched(tmp_path, board):
    c = candidate(tmp_path, [T1, T2])
    plan = _prepare(tmp_path, c)
    _publish(tmp_path, board, plan, _first_run(plan), "https://example.org/1")
    first = json.loads((board / "results" / "my-decoder.json").read_text())
    plan2 = _prepare(tmp_path, c)
    # The checks fail in run 2, so it decodes nothing: no tasks, no valid task, no record.
    env2 = {"label": "official", "claim": plan2, "checks": {"passed": False}, "tasks": {}, "valid_tasks": {},
            "valid": False, "stage_a": {T2: {"claimed": True, "p": 1.0}},
            "verdicts": {T2: {"significant_record": False}}, "protocol_reruns": [], "fresh_seed_pair_tasks": []}
    rows = _publish(tmp_path, board, plan2, env2, "https://example.org/2")
    rec = json.loads((board / "results" / "my-decoder.json").read_text())
    assert {k: v for k, v in rec.items() if k != "fresh_seed_pair_runs"} == first
    assert rec["fresh_seed_pair_runs"][0]["valid"] is False
    assert rows[0]["significant_records"] == [T1] and rows[0]["fresh_seed_pair"] == []
    leaders = json.loads((board / "leaders.json").read_text())["leaders"]
    assert leaders[f"{T1}|general"]["id"] == "my-decoder" and f"{T2}|general" not in leaders
    eff = site_data.effective_envelope(rec)
    assert eff["tasks"][T1] == first["envelope"]["tasks"][T1] and eff["valid_tasks"][T1] is True
    assert eff["verdicts"][T1]["significant_record"] and T2 not in eff["tasks"]
    assert eff["valid_tasks"].get(T2) is None and eff["valid"] is True


def test_a_changed_submission_is_a_new_attempt_not_the_owed_rerun(tmp_path, board):
    c = candidate(tmp_path, [T2])
    plan = _prepare(tmp_path, c)
    env = {"label": "official", "verdicts": {T2: {"significant_record": False, "rerun_fresh_seed_pair": True}},
           "protocol_reruns": [], "fresh_seed_pair_tasks": [T2]}
    _publish(tmp_path, board, plan, env, "https://example.org/1")
    (c / "submissions" / "my-decoder" / "dec.py").write_text("# changed\n")
    plan2 = _prepare(tmp_path, c)
    assert "protocol_rerun" not in plan2 and plan2["claims"] == [T2]


def test_the_owed_rerun_waits_for_the_earlier_results_pull_request(tmp_path, board):
    c = candidate(tmp_path, [T2])
    plan = _prepare(tmp_path, c)
    env = {"label": "official", "verdicts": {T2: {"significant_record": False, "rerun_fresh_seed_pair": True}},
           "protocol_reruns": [], "fresh_seed_pair_tasks": [T2]}
    _publish(tmp_path, board, plan, env, "https://example.org/1")
    (board / "results" / "my-decoder.json").unlink()
    with pytest.raises(SystemExit, match="merge its results pull request first"):
        _prepare(tmp_path, c)


def test_a_fresh_pair_rerun_that_still_owes_a_pair_is_refused_at_publish(tmp_path, board):
    # The evaluator fails such a claim (one fresh seed pair per attempt); publish refuses to owe a second.
    c = candidate(tmp_path, [T2])
    plan = _prepare(tmp_path, c)
    env = {"label": "official", "verdicts": {T2: {"significant_record": False, "rerun_fresh_seed_pair": True}},
           "protocol_reruns": [], "fresh_seed_pair_tasks": [T2]}
    _publish(tmp_path, board, plan, env, "https://example.org/1")
    plan2 = _prepare(tmp_path, c)
    assert plan2["protocol_rerun"]["tasks"] == [T2]
    before = {p.name: p.read_text() for p in (board / "results").iterdir()}
    before.update({p.name: p.read_text() for p in board.glob("*.json")})
    with pytest.raises(SystemExit, match="an attempt gets one"):
        _publish(tmp_path, board, plan2, env, "https://example.org/2")
    # A refused publish writes nothing.
    after = {p.name: p.read_text() for p in (board / "results").iterdir()}
    after.update({p.name: p.read_text() for p in board.glob("*.json")})
    assert after == before
