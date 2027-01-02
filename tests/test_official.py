"""Official-run bookkeeping: the claim is fixed up front, the cap holds, and a win moves the leader."""

import hashlib
import json
import pathlib
import shutil
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "evaluator"))
import official  # noqa: E402

sys.path.insert(0, str(ROOT / "site"))
import site_data  # noqa: E402

SHA = "ab" * 20


DECODER = b"def decoder(*args):\n    return None\n"


def write_envelope(d, doc):
    (d / "submission.json").write_text(json.dumps(doc, indent=1, ensure_ascii=False) + "\n")


def candidate(tmp, claims, authors=("@alice",), regime="general", sid="my-decoder"):
    """A candidate that passes verify/check_submissions_format.py, as an official run extracts it. It declares the
    suite version in force when it is written, as a new entry must."""
    version = official.suite_version()
    d = tmp / "candidate" / "submissions" / sid
    d.mkdir(parents=True, exist_ok=True)
    (d / "dec.py").write_bytes(DECODER)
    doc = {"schema_version": "0.1", "challenge_id": "qec.decoder", "challenge_version": version,
           "track_id": "qldpc-memory",
           "task_ids": [f"qldpc-memory.72-12-6@{version}", f"qldpc-memory.56-6-7@{version}"],
           "submission_id": sid, "authors": list(authors), "decoder": "dec:decoder", "training_regime": regime,
           "artifact": {"kind": "python-module", "path": "dec.py", "sha256": hashlib.sha256(DECODER).hexdigest()},
           "provenance": {"source_repository": "https://example.org/my-decoder", "source_revision": SHA}}
    if claims:
        doc["claims"] = claims
    write_envelope(d, doc)
    return tmp / "candidate"


def edit(c, sid="my-decoder", **fields):
    sub = c / "submissions" / sid / "submission.json"
    doc = json.loads(sub.read_text())
    doc.update(fields)
    write_envelope(sub.parent, doc)


def redeclare(d, version):
    """The entry at ``d``, with this suite version in every field that names one."""
    doc = json.loads((d / "submission.json").read_text())
    doc.update(challenge_version=version, task_ids=[f"{t.split('@')[0]}@{version}" for t in doc["task_ids"]])
    write_envelope(d, doc)


def prepare(c, tmp, *extra, sid="my-decoder"):
    official.main(["prepare", "--candidate", str(c), "--id", sid, "--commit", SHA,
                   "--out", str(tmp / "plan.json"), *extra])
    return json.loads((tmp / "plan.json").read_text())


@pytest.fixture
def board(tmp_path, monkeypatch):
    b = tmp_path / "board"
    b.mkdir()
    # v0.1's suite and records: a test of what a later version adds sets that version itself.
    data = ROOT / "tests" / "data"
    (b / "leaders.json").write_text((data / "leaders-0.1.0.json").read_text())
    s = tmp_path / "suite.json"
    s.write_text((data / "suite-0.1.0.json").read_text())
    subs = tmp_path / "main-submissions"
    subs.mkdir()
    monkeypatch.setattr(official, "BOARD", b)
    monkeypatch.setattr(official, "SUITE", s)
    monkeypatch.setattr(official, "SUBMISSIONS", subs)
    return b


def test_prepare_fixes_the_claim_and_lists_tasks(tmp_path, board, capsys):
    c = candidate(tmp_path, ["qldpc-memory.72-12-6"])
    official.main(["prepare", "--candidate", str(c), "--id", "my-decoder", "--commit", SHA, "--out", str(tmp_path / "plan.json")])
    plan = json.loads((tmp_path / "plan.json").read_text())
    assert plan["claims"] == ["qldpc-memory.72-12-6"] and plan["tracks"] == ["qldpc-memory"]
    assert plan["task_version"] == official.suite_version()
    assert len(json.loads(capsys.readouterr().out)["include"]) == 16 + 1  # the claimed task's shards, and one for the other
    assert plan["submission_commit"] == SHA
    assert plan["submission_tree_sha256"] == official.tree_sha256(c / "submissions" / "my-decoder")


def test_an_unclaimed_run_is_prepared_as_any_other(tmp_path, board):
    c = candidate(tmp_path, [])
    plans = [prepare(c, tmp_path, *extra) for extra in (("--unclaimed",), ())]
    for plan in plans:
        plan.pop("held_out", None)  # drawn at random for each run, from suite version 0.2
    assert plans[0] == plans[1]


@pytest.mark.parametrize("extra", [(), ("--rerun",)])
def test_a_claiming_entry_never_leaves_the_queue_of_claiming_runs(tmp_path, board, extra):
    if extra:
        (board / "results").mkdir()
        (board / "results" / "my-decoder.json").write_text("{}")
    c = candidate(tmp_path, ["qldpc-memory.72-12-6"])
    with pytest.raises(SystemExit, match="claims qldpc-memory.72-12-6, so its run must wait"):
        prepare(c, tmp_path, "--unclaimed", *extra)
    assert not (tmp_path / "plan.json").exists()


def test_a_baseline_never_leaves_the_queue_of_claiming_runs(tmp_path, board):
    # It claims nothing, but runs in every shard of every task, as a claim does.
    c = candidate(tmp_path, [])
    edit(c, baseline=True)
    with pytest.raises(SystemExit, match="is a baseline"):
        prepare(c, tmp_path, "--unclaimed")


def test_an_unclaimed_rerun_replaces_its_result(tmp_path, board):
    (board / "results").mkdir()
    (board / "results" / "my-decoder.json").write_text("{}")
    c = candidate(tmp_path, [])
    assert prepare(c, tmp_path, "--unclaimed", "--rerun")["rerun"] is True
    with pytest.raises(SystemExit, match="already on main"):
        prepare(c, tmp_path, "--unclaimed")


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


def test_a_task_that_keeps_its_version_keeps_its_attempts(tmp_path, board):
    """The switch to v0.3 changes the suite's version and not that of an unchanged task, so its attempts go on."""
    task, used = "qldpc-memory.72-12-6", {"authors": ["@Alice"], "training_regime": "general", "task_version": "0.2.0"}
    suite_doc = json.loads(official.SUITE.read_text())
    suite_doc["version"] = "0.3.0"
    for t in suite_doc["tasks"]:
        if t["id"].startswith(task + "-"):
            t["version"] = "0.2.0"
        else:
            t.pop("version", None)
    official.SUITE.write_text(json.dumps(suite_doc))

    def prepare(attempts):
        (board / "attempts.json").write_text(json.dumps({"attempts": [{**used, "claims": [task]}] * attempts}))
        c = candidate(tmp_path, [task])
        official.main(["prepare", "--candidate", str(c), "--id", "my-decoder", "--commit", SHA, "--out", str(tmp_path / "plan.json")])
        return json.loads((tmp_path / "plan.json").read_text())

    plan = prepare(2)
    assert plan["task_version"] == "0.3.0" and plan["task_versions"][task] == "0.2.0"
    assert set(plan["task_versions"].values()) <= {"0.2.0", "0.3.0"}
    with pytest.raises(SystemExit, match="all 3"):
        prepare(3)


def test_version_bump_resets_the_attempt_cap(tmp_path, board):
    old_ver = official.suite_version()
    (board / "attempts.json").write_text(json.dumps({"attempts": [
        {"task_version": old_ver, "authors": ["@Alice"], "claims": ["qldpc-memory.72-12-6"],
         "training_regime": "general"}] * 3}))
    suite_doc = json.loads(official.SUITE.read_text())
    suite_doc["version"] = new_ver = old_ver + ".next"
    for t in suite_doc["tasks"]:  # a task with a version of its own would keep its attempts
        t.pop("version", None)
    official.SUITE.write_text(json.dumps(suite_doc))
    c = candidate(tmp_path, ["qldpc-memory.72-12-6"])
    official.main(["prepare", "--candidate", str(c), "--id", "my-decoder", "--commit", SHA, "--out", str(tmp_path / "plan.json")])
    plan = json.loads((tmp_path / "plan.json").read_text())
    assert plan["task_version"] == new_ver


def test_claim_outside_the_entry_is_refused(tmp_path, board):
    c = candidate(tmp_path, ["surface-memory.49-1-7"])
    with pytest.raises(SystemExit, match="not one of the tasks in task_ids"):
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
    ([], "task_ids needs at least 1 item"),
    (["qldpc-memory.72-12-6@0.1.0", "qldpc-memory.72-12-6@0.1.0"], "is listed twice"),
])
def test_prepare_refuses_empty_or_repeated_task_ids(tmp_path, board, task_ids, needle):
    c = candidate(tmp_path, [])
    edit(c, task_ids=task_ids)
    with pytest.raises(SystemExit, match=needle):
        prepare(c, tmp_path)


# The candidate is checked by the trusted checkout's rules before any plan is written (#67).

@pytest.mark.parametrize("fields, needle", [
    ({"decoder": "--evil"}, "module:attribute"),
    ({"decoder": "dec:decoder;rm"}, "module:attribute"),
    ({"authors": []}, "authors needs at least 1 item"),
    ({"authors": ["alice"]}, "GitHub @handles"),
    ({"authors": ["@a b"]}, "GitHub @handles"),
    ({"claims": ["qldpc-memory.72-12-6", "qldpc-memory.72-12-6"]}, "listed twice"),
    ({"claims": [7]}, "claims must be"),
    ({"claims": "qldpc-memory.72-12-6"}, "claims"),
    ({"training_regime": "tuned"}, "training_regime"),
    ({"submission_id": "someone-else"}, "submission_id"),
])
def test_prepare_refuses_a_malformed_envelope(tmp_path, board, fields, needle):
    c = candidate(tmp_path, ["qldpc-memory.72-12-6"])
    edit(c, **fields)
    with pytest.raises(SystemExit, match=needle):
        prepare(c, tmp_path)
    assert not (tmp_path / "plan.json").exists()


def test_the_extra_field_checks_hold_even_when_check_dir_passes(tmp_path, board, monkeypatch):
    # prepare checks the fields its plan reads itself, so a gap in check_dir cannot reach the plan.
    monkeypatch.setattr(official.submission_format, "check_dir", lambda *args: [])
    for fields, needle in [({"authors": []}, "authors must be"), ({"decoder": "-x"}, "module:attribute"),
                           ({"claims": ["qldpc-memory.72-12-6"] * 2}, "claims names a task twice"),
                           ({"training_regime": "x"}, "training_regime"), ({"submission_id": "other"}, "--id")]:
        c = candidate(tmp_path, ["qldpc-memory.72-12-6"])
        edit(c, **fields)
        with pytest.raises(SystemExit, match=needle):
            prepare(c, tmp_path)


def test_prepare_refuses_a_canonical_form_slip_or_a_bad_artifact_hash(tmp_path, board):
    c = candidate(tmp_path, [])
    sub = c / "submissions" / "my-decoder" / "submission.json"
    sub.write_text(json.dumps(json.loads(sub.read_text())))
    with pytest.raises(SystemExit, match="canonical form"):
        prepare(c, tmp_path)
    c = candidate(tmp_path, [])
    edit(c, artifact={"kind": "python-module", "path": "dec.py", "sha256": "00" * 32})
    with pytest.raises(SystemExit, match="artifact.sha256"):
        prepare(c, tmp_path)


@pytest.mark.parametrize("name, data, needle", [
    ("dec.py", b"def decoder(:\n", "does not parse"),
    ("helper.py", b"x = 1\0", "NUL bytes"),
    ("big.py", b"#" * 1_000_001, "cap for a module"),
    ("w.npz", b"PK\x03\x04not a zip", "w.npz"),
    ("w.safetensors", b"\xff" * 16, "w.safetensors"),
    ("w.pkl", b"x", "not a file a submission may hold"),
])
def test_prepare_refuses_bad_modules_and_weights(tmp_path, board, name, data, needle):
    c = candidate(tmp_path, [])
    d = c / "submissions" / "my-decoder"
    (d / name).write_bytes(data)
    if name == "dec.py":
        edit(c, artifact={"kind": "python-module", "path": "dec.py", "sha256": hashlib.sha256(data).hexdigest()})
    with pytest.raises(SystemExit, match=needle):
        prepare(c, tmp_path)


def test_prepare_refuses_a_symlink_or_a_subdirectory(tmp_path, board):
    c = candidate(tmp_path, [])
    d = c / "submissions" / "my-decoder"
    (d / "link.py").symlink_to(d / "dec.py")
    with pytest.raises(SystemExit, match="not a regular file"):
        prepare(c, tmp_path)
    (d / "link.py").unlink()
    (d / "sub").mkdir()
    with pytest.raises(SystemExit, match="not a regular file"):
        prepare(c, tmp_path)


def test_prepare_refuses_a_missing_candidate_or_a_bad_id(tmp_path, board):
    c = candidate(tmp_path, [])
    with pytest.raises(SystemExit, match="not a directory"):
        prepare(c, tmp_path, sid="other-decoder")
    with pytest.raises(SystemExit, match="--id"):
        prepare(c, tmp_path, sid="../my-decoder")


def test_the_candidate_is_checked_with_the_trusted_checkouts_code():
    # official.py imports its checks from its own checkout's verify/, never from the candidate.
    assert pathlib.Path(official.submission_format.__file__).resolve() == ROOT / "verify" / "check_submissions_format.py"


# One official run per submission id, unless a maintainer asks for a deliberate rerun (#68).

def test_prepare_refuses_an_id_whose_result_is_on_main(tmp_path, board):
    (board / "results").mkdir()
    (board / "results" / "my-decoder.json").write_text("{}")
    c = candidate(tmp_path, ["qldpc-memory.72-12-6"])
    with pytest.raises(SystemExit, match="already on main"):
        prepare(c, tmp_path)
    assert not (tmp_path / "plan.json").exists()


def test_the_rerun_flag_allows_it_and_says_so(tmp_path, board, capsys):
    (board / "results").mkdir()
    (board / "results" / "my-decoder.json").write_text("{}")
    c = candidate(tmp_path, [])
    plan = prepare(c, tmp_path, "--rerun")
    assert plan["rerun"] is True
    assert "deliberate rerun of my-decoder" in capsys.readouterr().err


def test_the_rerun_flag_is_refused_with_nothing_to_rerun(tmp_path, board):
    c = candidate(tmp_path, [])
    with pytest.raises(SystemExit, match="no result to rerun"):
        prepare(c, tmp_path, "--rerun")
    assert prepare(c, tmp_path)["rerun"] is False  # off by default


def test_a_merged_submission_is_run_only_as_it_stands_on_main(tmp_path, board):
    # A baseline merged before its run: the same directory on main is normal.
    c = candidate(tmp_path, [])
    shutil.copytree(c / "submissions" / "my-decoder", official.SUBMISSIONS / "my-decoder")
    prepare(c, tmp_path)
    # A candidate that differs from the directory on main is refused.
    (c / "submissions" / "my-decoder" / "helper.py").write_bytes(b"x = 1\n")
    with pytest.raises(SystemExit, match="differs from the candidate"):
        prepare(c, tmp_path)


def test_publish_refuses_to_replace_a_result_unless_the_plan_is_a_rerun(tmp_path, board):
    plan = {"submission_commit": SHA, "submission_tree_sha256": "cd" * 32, "submission_id": "my-decoder",
            "decoder": "dec:decoder", "training_regime": "general", "authors": ["@alice"], "baseline": False,
            "claims": []}
    (tmp_path / "env.json").write_text(json.dumps({"label": "draft", "verdicts": {}}))
    (board / "results").mkdir()
    (board / "results" / "my-decoder.json").write_text("{}")
    args = ["publish", "--envelope", str(tmp_path / "env.json"), "--plan", str(tmp_path / "plan.json"),
            "--run-url", "https://example.org/run"]
    (tmp_path / "plan.json").write_text(json.dumps(plan))
    with pytest.raises(SystemExit, match="already on main"):
        official.main(args)
    (tmp_path / "plan.json").write_text(json.dumps(dict(plan, rerun=True)))
    official.main(args)
    rec = json.loads((board / "results" / "my-decoder.json").read_text())
    assert rec["run_url"] == "https://example.org/run"
    assert "previous_run_url" not in rec  # the replaced record named no run


def test_a_deliberate_rerun_names_the_run_it_replaces(tmp_path, board):
    # A rerun of an entry with no claims writes no ledger row: the record itself keeps the earlier run.
    plan = {"submission_commit": SHA, "submission_tree_sha256": "cd" * 32, "submission_id": "my-decoder",
            "decoder": "dec:decoder", "training_regime": "general", "authors": ["@alice"], "baseline": False,
            "claims": [], "rerun": True}
    (tmp_path / "plan.json").write_text(json.dumps(plan))
    (tmp_path / "env.json").write_text(json.dumps({"label": "draft", "verdicts": {}, "envelope_sha256": "11" * 32}))
    (board / "results").mkdir()
    (board / "results" / "my-decoder.json").write_text(json.dumps(
        {"submission_id": "my-decoder", "run_url": "https://example.org/first",
         "envelope": {"envelope_sha256": "ee" * 32}}))
    official.main(["publish", "--envelope", str(tmp_path / "env.json"), "--plan", str(tmp_path / "plan.json"),
                   "--run-url", "https://example.org/second"])
    rec = json.loads((board / "results" / "my-decoder.json").read_text())
    assert rec["run_url"] == "https://example.org/second"
    assert rec["previous_run_url"] == "https://example.org/first"
    assert rec["previous_envelope_sha256"] == "ee" * 32
    assert rec["envelope"]["envelope_sha256"] == "11" * 32  # the new envelope is untouched
    assert not (board / "attempts.json").exists()


def _merged_before_the_freeze(tmp_path, board, label="draft"):
    """An entry that claims T1, merged with a result of that label, whose author has used every attempt."""
    c = candidate(tmp_path, ["qldpc-memory.72-12-6"])
    shutil.copytree(c / "submissions" / "my-decoder", official.SUBMISSIONS / "my-decoder")
    (board / "results").mkdir()
    (board / "results" / "my-decoder.json").write_text(json.dumps(
        {"submission_id": "my-decoder", "run_url": "https://example.org/draft",
         "submission_tree_sha256": official.tree_sha256(c / "submissions" / "my-decoder"), "envelope": {"label": label}}))
    used = [{"submission_id": f"other{i}", "authors": ["@alice"], "claims": ["qldpc-memory.72-12-6"],
             "task_version": official.suite_version()} for i in range(official.MAX_ATTEMPTS)]
    (board / "attempts.json").write_text(json.dumps({"attempts": used}))
    return c


def _set_frozen(frozen):
    suite = json.loads(official.SUITE.read_text())
    official.SUITE.write_text(json.dumps(dict(suite, frozen=frozen)))


def test_the_rerun_of_an_entry_merged_before_the_freeze_uses_no_attempt(tmp_path, board):
    c = _merged_before_the_freeze(tmp_path, board)
    _set_frozen(True)
    plan = prepare(c, tmp_path, "--rerun")  # over the cap, and allowed
    assert plan["uses_attempt"] is False
    env = {"label": "official", "verdicts": {T1: {"significant_record": False}}}
    rows = _publish(tmp_path, board, plan, env, "https://example.org/rerun")
    assert rows[-1]["uses_attempt"] is False and rows[-1]["submission_id"] == "my-decoder"
    version = official.suite_version()
    assert site_data.attempts_used(rows, "my-decoder", ["@alice"], T1, version) == official.MAX_ATTEMPTS
    # The marked row counts for nobody: with one of the others gone, the author has an attempt left.
    (board / "attempts.json").write_text(json.dumps({"attempts": rows[1:]}))
    assert "uses_attempt" not in prepare(candidate(tmp_path, [T1], sid="new-one"), tmp_path, sid="new-one")
    # The result is official now, so another rerun is an attempt like any other.
    (board / "attempts.json").write_text(json.dumps({"attempts": rows}))
    with pytest.raises(SystemExit, match="all 3"):
        prepare(c, tmp_path, "--rerun")


@pytest.mark.parametrize("case", ["draft suite", "official result", "changed entry", "not merged"])
def test_no_other_rerun_is_free(tmp_path, board, case):
    c = _merged_before_the_freeze(tmp_path, board, "official" if case == "official result" else "draft")
    _set_frozen(case != "draft suite")
    if case == "changed entry":
        (c / "submissions" / "my-decoder" / "helper.py").write_bytes(b"x = 1\n")
    if case == "not merged":
        shutil.rmtree(official.SUBMISSIONS / "my-decoder")
    with pytest.raises(SystemExit, match="all 3"):
        prepare(c, tmp_path, "--rerun")


def test_an_attempt_count_skips_the_draft_row_of_the_same_entry():
    rows = [{"submission_id": "e", "authors": ["@a"], "claims": [T1], "task_version": v} for v in ("0.1.0-draft", "0.1.0")]
    assert [site_data.attempts_used(rows, "e", ["@a"], T1, v) for v in ("0.1.0-draft", "0.1.0")] == [1, 1]


# ---------------------------------------------------------------- a DNF reigning record (RULES.md)

T1, T2 = "qldpc-memory.72-12-6", "qldpc-memory.56-6-7"


def _decoders(res, task, stage, suffix="", **dnf):
    d = res / f"{task}.{stage}{suffix}"
    d.mkdir(parents=True)
    (d / "result.json").write_text(json.dumps({"task": task, "decoders": {r: {"dnf": v} for r, v in dnf.items()}}))


def _dnf(res, stage, capsys, plan=None):
    official.main(["dnf", "--results", str(res), "--stage", stage] + (["--plan", plan] if plan else []))
    jobs = json.loads(capsys.readouterr().out)["include"]
    assert all(j.pop("shard") == 0 for j in jobs)
    return jobs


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
    assert json.loads(capsys.readouterr().out)["include"] == [{"task": T2, "shard": k} for k in range(16)]  # stdout: the matrix only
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
    # Nothing owed: the id has had its run (#68), and a deliberate rerun is a new attempt, under the cap.
    with pytest.raises(SystemExit, match="already on main"):
        _prepare(tmp_path, c)
    with pytest.raises(SystemExit, match="all 3"):
        prepare(c, tmp_path, "--rerun")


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
    (c / "submissions" / "my-decoder" / "helper.py").write_bytes(b"x = 2\n")  # a valid change to the tree
    with pytest.raises(SystemExit, match="already on main"):  # not the owed pair, so the #68 guard applies
        _prepare(tmp_path, c)
    plan2 = prepare(c, tmp_path, "--rerun")
    assert "protocol_rerun" not in plan2 and plan2["claims"] == [T2] and plan2["rerun"]


def test_an_owed_fresh_seed_pair_runs_without_and_refuses_the_rerun_input(tmp_path, board):
    # The owed pair is the same attempt on an id whose result is on main by design: #68's
    # already-recorded guard does not apply, and --rerun (a new attempt) is refused for it.
    c = candidate(tmp_path, [T2])
    plan = _prepare(tmp_path, c)
    env = {"label": "official", "verdicts": {T2: {"significant_record": False, "rerun_fresh_seed_pair": True}},
           "protocol_reruns": [], "fresh_seed_pair_tasks": [T2]}
    _publish(tmp_path, board, plan, env, "https://example.org/1")
    assert _prepare(tmp_path, c)["protocol_rerun"]["tasks"] == [T2]
    with pytest.raises(SystemExit, match="takes no --rerun"):
        prepare(c, tmp_path, "--rerun")
    with pytest.raises(SystemExit, match="must wait for the other claiming runs"):
        prepare(c, tmp_path, "--unclaimed")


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


@pytest.mark.parametrize("moved, refused", [("qldpc-memory.72-12-6|general", True),
                                            ("qldpc-memory.72-12-6|instance_specific", True),
                                            ("qldpc-memory.56-6-7|general", False)])  # a task it does not claim
def test_a_verdict_against_a_record_that_has_moved_is_not_published(tmp_path, board, moved, refused):
    plan = prepare(candidate(tmp_path, ["qldpc-memory.72-12-6"]), tmp_path)
    assert plan["leaders"]["qldpc-memory.72-12-6|initial"]["id"] == "baseline-relaybp"
    doc = json.loads((board / "leaders.json").read_text())
    doc["leaders"][moved] = {"id": "other", "submission": "submissions/other", "decoder": "d:d"}
    (board / "leaders.json").write_text(json.dumps(doc))
    (tmp_path / "env.json").write_text(json.dumps({"label": "official", "valid": True, "verdicts": {}}))
    args = ["publish", "--envelope", str(tmp_path / "env.json"), "--plan", str(tmp_path / "plan.json"), "--run-url", "u"]
    if refused:
        with pytest.raises(SystemExit, match="has moved on main"):
            official.main(args)
    else:
        official.main(args)
    assert (board / "results" / "my-decoder.json").exists() is not refused
    assert (board / "attempts.json").exists() is not refused


def test_a_claimed_task_gets_the_suites_shards_and_an_unclaimed_one_gets_one():
    plan = {"shards": {"a": 2, "b": 1}}
    assert official.shard_jobs(plan, ["a", "b"]) == [{"task": "a", "shard": 0}, {"task": "a", "shard": 1},
                                                     {"task": "b", "shard": 0}]


# ---------------------------------------------------------------- a claim on a merged entry (--claim-tasks)

def _merged_without_claims(tmp_path, board, label="official", **fields):
    c = candidate(tmp_path, [])
    edit(c, **fields)
    d = c / "submissions" / "my-decoder"
    shutil.copytree(d, official.SUBMISSIONS / "my-decoder")
    (board / "results").mkdir()
    (board / "results" / "my-decoder.json").write_text(json.dumps(
        {"submission_id": "my-decoder", "run_url": "https://example.org/0", "envelope": {"label": label, "envelope_sha256": "ee" * 32},
         "submission_tree_sha256": official.tree_sha256(d)}))
    return c


def _claim(c, tmp_path, tasks, *extra):
    return prepare(c, tmp_path, "--rerun", "--claim-tasks", tasks, *extra)


def _lost(plan):
    return {"label": "official", "envelope_sha256": "aa" * 32, "claim": plan, "verdicts": {t: {"significant_record": False} for t in plan["tasks"]}}


def test_a_merged_entry_can_claim_later_as_a_normal_attempt(tmp_path, board):
    c = _merged_without_claims(tmp_path, board)
    plan = _claim(c, tmp_path, f" {T1}  ")
    asked = prepare(candidate(tmp_path / "b", [T1], sid="other"), tmp_path, sid="other")  # the same claim, made in submission.json
    assert plan["claims"] == [T1] and plan["rerun"] is True and "uses_attempt" not in plan
    assert {k: plan[k] for k in ("claims", "tasks", "shards", "leaders")} == {k: asked[k] for k in ("claims", "tasks", "shards", "leaders")}
    rows = _publish(tmp_path, board, plan, _lost(plan), "https://example.org/1")
    assert [r["claims"] for r in rows] == [[T1]]
    rec = json.loads((board / "results" / "my-decoder.json").read_text())
    assert rec["previous_run_url"] == "https://example.org/0" and rec["run_url"] == "https://example.org/1"
    # A second rerun cannot leave out the claim that the first one made, and counts again, up to the cap.
    for args in (("--rerun",), ("--rerun", "--claim-tasks", T2)):
        with pytest.raises(SystemExit, match=f"claimed {T1} in an earlier rerun"):
            prepare(c, tmp_path, *args)
    assert _claim(c, tmp_path, f"{T2} {T1}")["claims"] == [t for t in plan["tasks"] if t in (T1, T2)]
    for n in (2, 3):
        rows = _publish(tmp_path, board, plan, _lost(plan), f"https://example.org/{n}")
    assert len(rows) == 3
    with pytest.raises(SystemExit, match="all 3"):
        _claim(c, tmp_path, T1)


def test_a_later_claim_is_never_free(tmp_path, board):
    c = _merged_without_claims(tmp_path, board, label="draft")
    _set_frozen(True)
    assert prepare(c, tmp_path, "--rerun")["uses_attempt"] is False  # the plain rerun of a draft result is
    assert "uses_attempt" not in _claim(c, tmp_path, T1)


def test_a_record_won_by_a_later_claim_is_not_rerun(tmp_path, board):
    c = _merged_without_claims(tmp_path, board)
    plan = _claim(c, tmp_path, T1)
    env = dict(_lost(plan), verdicts={T1: {"significant_record": True}})
    _publish(tmp_path, board, plan, env, "https://example.org/1")
    assert json.loads((board / "leaders.json").read_text())["leaders"][f"{T1}|general"]["id"] == "my-decoder"
    for args in (("--rerun",), ("--rerun", "--claim-tasks", f"{T1} {T2}")):
        with pytest.raises(SystemExit, match="won a record when it was rerun"):
            prepare(c, tmp_path, *args)


def test_a_later_claim_can_be_owed_a_fresh_seed_pair(tmp_path, board):
    c = _merged_without_claims(tmp_path, board)
    plan = _claim(c, tmp_path, f"{T1} {T2}")
    _publish(tmp_path, board, plan, dict(_lost(plan), fresh_seed_pair_tasks=[T2]), "https://example.org/1")
    again = prepare(c, tmp_path)
    assert again["claims"] == again["tasks"] == [T2] and again["protocol_rerun"]["tasks"] == [T2]
    with pytest.raises(SystemExit, match="owed a fresh seed pair, which claims its tasks"):
        prepare(c, tmp_path, "--unclaimed")
    with pytest.raises(SystemExit, match="takes no --rerun"):
        _claim(c, tmp_path, T2)


@pytest.mark.parametrize("tasks", ["", "surface-memory.49-1-7", "nonsense", f"{T1} {T1}"])
def test_a_later_claim_names_tasks_of_the_entry(tmp_path, board, tasks):
    c = _merged_without_claims(tmp_path, board)
    with pytest.raises(SystemExit, match="name one or more of the entry's tasks"):
        _claim(c, tmp_path, tasks)


def test_a_later_claim_is_refused_where_it_does_not_apply(tmp_path, board):
    c = _merged_without_claims(tmp_path, board)
    with pytest.raises(SystemExit, match="without --unclaimed"):
        _claim(c, tmp_path, T1, "--unclaimed")
    with pytest.raises(SystemExit, match="already on main"):
        prepare(c, tmp_path, "--claim-tasks", T1)
    for fields in ({"claims": [T1]}, {"baseline": True}):
        other = tmp_path / next(iter(fields))
        shutil.copytree(c, other)
        edit(other, **fields)
        with pytest.raises(SystemExit, match="submission.json claims no task"):
            _claim(other, tmp_path, T1)
    # Changed since its result, in the candidate, on main or in both.
    d, on_main = c / "submissions" / "my-decoder", official.SUBMISSIONS / "my-decoder"
    (d / "helper.py").write_bytes(b"x = 1\n")
    with pytest.raises(SystemExit, match="unchanged since its official result"):
        _claim(c, tmp_path, T1)
    (on_main / "helper.py").write_bytes(b"x = 1\n")
    with pytest.raises(SystemExit, match="unchanged since its official result"):
        _claim(c, tmp_path, T1)
    shutil.rmtree(on_main)
    with pytest.raises(SystemExit, match="must be merged"):
        _claim(c, tmp_path, T1)
