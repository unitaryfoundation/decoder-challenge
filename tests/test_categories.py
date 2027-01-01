"""The time categories (evaluator/categories.py, RULES.md "Time categories"): in force from suite version 0.2 only."""

import importlib.util
import json
import pathlib
import shutil
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "evaluator"))
sys.path.insert(0, str(ROOT / "runner"))
sys.path.insert(0, str(ROOT / "site"))
import build  # noqa: E402
import categories  # noqa: E402
import check_pr_duplicates  # noqa: E402  (verify/ is on the path, see conftest.py)
import check_submissions_format as fmt  # noqa: E402
import evaluate  # noqa: E402
import official  # noqa: E402
import site_data  # noqa: E402
import site_limits  # noqa: E402
import site_pages  # noqa: E402
from test_cap_calibration import TIDS, FakeRunner, dets  # noqa: E402
from test_evaluator import adjudicate, result  # noqa: E402
from test_official import SHA, board, candidate, edit, prepare  # noqa: E402, F401  (board is a fixture)

LIVE = json.loads((ROOT / "tests" / "data" / "suite-0.1.0.json").read_text())  # v0.1, before any category
LEADERS = ROOT / "tests" / "data" / "leaders-0.1.0.json"
TASKS = list(LIVE["shots_per_basis"])
T, FAST = TASKS[0], TASKS[0] + ".1x"
ONLY = "qldpc-memory.104-30-8"  # ranked in the 1x category alone


def suite(version="0.2.0"):
    """The v0.1 suite under another version, with 1x budgets and one more task, ranked in 1x alone."""
    s = json.loads(json.dumps(dict(LIVE, version=version)))
    s["tasks"] += [{"id": f"{ONLY}-{b.lower()}-p0.003", "track": "qldpc-memory", "code": "104-30-8", "basis": b,
                    "p": 0.003, "role": "scored", "time_categories": ["1x"]} for b in "XZ"]
    s["time_categories"] = {"1x": {"shots_per_basis": {**{t: 10 * n for t, n in LIVE["shots_per_basis"].items()}, ONLY: 900},
                                   "cap_seconds": dict.fromkeys([*TASKS, ONLY], 9000)}}
    return s


@pytest.fixture
def v02(monkeypatch):
    s = suite()
    monkeypatch.setattr(evaluate, "suite", lambda: s)
    return s


# ---------------------------------------------------------------- names and budgets

@pytest.mark.parametrize("version", ["0.1.0-draft", "0.1.0", "0.1.9"])
def test_before_0_2_only_the_plain_names_are_ranked(version):
    assert categories.ranked(dict(LIVE, version=version)) == TASKS
    # Even with the v0.2 budgets already in the file, no 1x name exists.
    assert categories.ranked(suite(version)) == TASKS + [ONLY]


def test_from_0_2_a_task_has_a_name_in_each_category_it_is_ranked_in():
    names = categories.ranked(suite())
    assert names == TASKS + [f"{t}.1x" for t in TASKS] + [f"{ONLY}.1x"]
    assert {c: len(n) for c, n in categories.families(names).items()} == {"10x": 4, "1x": 5}


def test_a_name_gives_its_task_and_category():
    assert categories.split(T) == (T, "10x") and categories.split(FAST) == (T, "1x")
    assert categories.name_in(T, "10x") == T and categories.name_in(T, "1x") == FAST
    assert categories.tasks_of([T, FAST, f"{ONLY}.1x"]) == [T, ONLY]


def test_budgets_are_set_per_task_and_category():
    s = suite()
    assert categories.budget(s, T) == (LIVE["shots_per_basis"][T], LIVE["cap_seconds"][T])
    assert categories.budget(s, FAST) == (10 * LIVE["shots_per_basis"][T], 9000)
    assert categories.budget(LIVE, FAST) == (None, None)


@pytest.mark.parametrize("bad", [["2x"], []])
def test_a_task_in_an_unknown_category_or_in_none_is_refused(bad):
    s = suite()
    for t in s["tasks"][-2:]:
        t["time_categories"] = bad
    with pytest.raises(SystemExit, match="time_categories"):
        categories.ranked(s)


def test_the_two_bases_must_agree_on_the_categories():
    s = suite()
    del s["tasks"][-1]["time_categories"]
    with pytest.raises(SystemExit, match="same in both bases"):
        categories.ranked(s)


# ---------------------------------------------------------------- the cap of one job

def test_the_10x_category_is_the_evaluators_own_cap():
    assert categories.multiplier(T) == evaluate.CAP_MULTIPLIER


def test_a_1x_job_is_stopped_well_above_the_limit(monkeypatch):
    monkeypatch.setattr(evaluate, "model_text", lambda tid: "error(0.1) D0 L0\n")
    run = FakeRunner(per_shot=0.5, compile_s=2.0, fixed=1.0)
    cap, cal = evaluate.calibrate_cap(run, TIDS, dets(5_000), 5_000, 9_000, categories.multiplier(FAST))
    assert cal["multiplier"] == 1.5 and cap == pytest.approx(1.5 * 5_005)
    # A tenth of the shots, so 1.5 tenths of the serial time at the ceiling (9,000 s).
    assert run.calls[0]["cap"] == pytest.approx(1_350)


def test_a_slow_codes_calibration_is_not_cut_short_in_the_1x_category():
    # [[104,30,8]] needs about 2,455 s for the 300 calibration shots per basis, and 730 fit in 6,000 s.
    timeout = evaluate.calibration_timeout(9_000, categories.multiplier(FAST), evaluate.calibration_shots(730) / 730)
    assert timeout > 2 * 2_455
    assert evaluate.calibration_timeout(9_000) == 1_350  # the 10x category, as in v0.1


def test_the_reference_decoder_meets_the_1x_limit_at_its_measured_spread():
    # Serial BP+LSD-0 can hold a 1x record: every job at the slowest multiple measured (1.033) is still within it.
    assert categories.time_check(FAST, timed(*[1.033] * 16))["met"]


@pytest.mark.parametrize("shots", [650, 730, 5_000])
def test_a_1x_job_fits_the_time_limit_of_a_hosted_job(shots):
    share = evaluate.calibration_shots(shots) / shots
    ceiling = 9_000 * evaluate.CAP_CEILING
    assert ceiling + evaluate.calibration_timeout(9_000, categories.multiplier(FAST), share) <= (350 - 15) * 60


@pytest.mark.parametrize("version, fits", [("0.2.0", False), ("0.3.0", True)])
@pytest.mark.parametrize("shots", [220, 350, 640])
def test_a_budget_under_650_fits_a_1x_job_only_from_v0_3(monkeypatch, shots, version, fits):
    monkeypatch.setattr(evaluate, "suite", lambda: {"version": version})
    m = categories.multiplier(FAST)
    share = evaluate.calibration_shots(shots, m) / shots
    longest = 9_000 * evaluate.CAP_CEILING + evaluate.calibration_timeout(9_000, m, share)
    assert (longest <= (350 - 15) * 60) is (fits or shots == 640)  # at 640, 300 shots just fit too


def test_a_task_command_refuses_a_category_the_suite_does_not_rank(tmp_path, monkeypatch):
    monkeypatch.setattr(evaluate, "suite", lambda: LIVE)
    monkeypatch.setattr(evaluate, "check_manifest", lambda: None)
    with pytest.raises(SystemExit, match="does not rank this task in that time category"):
        evaluate.main(["task", "--submission", "x", "--decoder", "a:b", "--regime", "general", "--task", FAST,
                       "--stage", "A", "--shots", "5", "--cap-seconds", "5", "--out", str(tmp_path)])


# ---------------------------------------------------------------- the verdict

def timed(*multiples, serial=1000.0):
    return {"shards": [{"wall_seconds": m * serial, "cap_calibration": {"predicted_serial_seconds": serial}}
                       for m in multiples]}


def test_the_time_that_counts_is_the_total_over_the_shards():
    assert categories.time_check(T, timed(9.0)) is None  # in the 10x category, the job's cap is the whole rule
    # Two slow runners do not decide, and neither does serial BP+LSD-0's own spread around 1.
    assert categories.time_check(FAST, timed(*[0.8] * 14, 1.4, 1.4))["met"]
    assert categories.time_check(FAST, timed(0.97, 1.03, 1.02, 1.04))["met"]
    late = categories.time_check(FAST, timed(1.0, 1.2))
    assert late["multiple"] == pytest.approx(1.1) and late["limit"] == 1.05 and not late["met"]


def test_an_unmeasured_time_does_not_meet_the_limit():
    late = categories.time_check(FAST, {"wall_seconds": 10.0})
    assert late["multiple"] is None and not late["met"] and "not measured" in categories.over_limit(late)


def write_both(tmp, name, times, wins=200, losses=100):
    """A clear improvement on both seeds, decoded at the given multiples of serial BP+LSD-0's time."""
    for stage, m in zip("AB", times):
        r = result(name, stage, 900, 1000, wins=wins, losses=losses)
        cl, ld = (r["decoders"][k] for k in ("claimant", "leader"))
        cl.update(wall_seconds=m * 1000, cap_calibration={"predicted_serial_seconds": 1000.0})
        for d, n in ((cl, 450), (ld, 500)):
            d["bases"] = {f"{T}-{b}-p0.004": {"failures": n, "shots": 10_000} for b in "xz"}
        d = tmp / f"{name}.{stage}"
        d.mkdir(parents=True)
        (d / "result.json").write_text(json.dumps(r))


def test_a_1x_record(tmp_path, v02):
    write_both(tmp_path, FAST, (0.9, 0.95))
    env = adjudicate(tmp_path, "final", tasks=(FAST,), regime="general")
    v = env["verdicts"][FAST]
    assert v["significant_record"] and v["replaces_instance_specific"] and env["valid_tasks"] == {FAST: True}
    assert v["time_pooled"]["multiple"] == pytest.approx(0.925) and env["tasks"][FAST]["time"]["met"]
    assert not env["verdicts"][T]["significant_record"]  # it moves nothing in the 10x category
    assert env["families"]["1x"] == [f"{t}.1x" for t in [*TASKS, ONLY]] and env["families"]["10x"] == TASKS


def test_an_entry_over_the_limit_on_seed_a_is_not_valid_there(tmp_path, v02):
    write_both(tmp_path, FAST, (1.2, 0.9))
    assert adjudicate(tmp_path, "A", tasks=(FAST,), regime="general")["seed_b_tasks"] == []
    env = adjudicate(tmp_path, "final", tasks=(FAST,), regime="general")
    assert env["stage_a"][FAST]["p"] == 1.0 and env["valid_tasks"] == {FAST: False}
    assert "1.200 times" in env["verdicts"][FAST]["reason"]
    assert env["tasks"][FAST]["evidence_level"] == "correctness_checked"


def test_an_unclaimed_entry_over_the_limit_is_told_why(tmp_path, v02):
    write_both(tmp_path, FAST, (1.2, 0.9))
    env = adjudicate(tmp_path, "final", tasks=(FAST,), claims=(), regime="general")
    assert not env["valid"] and "the limit is 1.05" in env["verdicts"][FAST]["reason"]


def test_an_entry_over_the_limit_on_both_seeds_together_sets_no_record(tmp_path, v02):
    write_both(tmp_path, FAST, (1.04, 1.3))
    v = adjudicate(tmp_path, "final", tasks=(FAST,), regime="general")["verdicts"][FAST]
    assert not v["significant_record"] and not v["replaces_instance_specific"]
    assert v["reason"].startswith("on seeds A and B pooled, it took 1.170 times")


def test_an_entry_over_the_limit_is_owed_no_fresh_seed_pair(tmp_path, v02):
    write_both(tmp_path, FAST, (1.2, 0.9))
    p = tmp_path / f"{FAST}.A" / "result.json"
    r = json.loads(p.read_text())
    r["decoders"]["leader"] = {"dnf": True}
    del r["paired"]
    p.write_text(json.dumps(r))
    env = adjudicate(tmp_path, "final", tasks=(FAST,), regime="general")
    assert env["fresh_seed_pair_tasks"] == [] and "1.200 times" in env["verdicts"][FAST]["reason"]
    # In an attempt's fresh seed pair too, the limit stays the reason, and no seed's DNF is named instead (#331).
    (tmp_path / "claim.json").write_text(json.dumps({
        "submission_id": "t", "tasks": [FAST], "claims": [FAST], "training_regime": "general",
        "protocol_rerun": {"attempt_run_url": "https://example.org/1", "tasks": [FAST]}}))
    evaluate.main(["adjudicate", "--claim", str(tmp_path / "claim.json"), "--results", str(tmp_path), "--stage", "final",
                   "--checks", str(tmp_path / "checks.json"), "--out", str(tmp_path)])
    v = json.loads((tmp_path / "envelope.json").read_text())["verdicts"][FAST]
    assert "1.200 times" in v["reason"] and "DNF" not in v["reason"]


def test_each_category_is_a_holm_family_of_its_own(tmp_path, v02):
    # 32 wins to 13 is p = 0.0033: under 0.01 alone, over 0.01 / 4 and 0.01 / 5.
    write_both(tmp_path, T, (5.0, 5.0), wins=32, losses=13)
    write_both(tmp_path, FAST, (0.9, 0.9), wins=300, losses=100)
    rows = adjudicate(tmp_path, "A", tasks=(T, FAST), regime="general")["stage_a"]
    assert 0.0025 < rows[T]["p"] < 0.01 / 3
    # In one family of 9 or in none, the clear 1x result would not have changed this one either way; what shows
    # the split is that its rejection does not loosen the 10x family's first step to 0.01 / 3.
    assert rows[FAST]["holm_rejects"] and not rows[T]["holm_rejects"]


def test_the_10x_level_does_not_depend_on_the_1x_tasks(tmp_path, v02):
    # 0.01 / 9 < p < 0.01 / 4: a record's first step in the family of the four 10x tasks, and not in one of nine.
    write_both(tmp_path, T, (5.0, 5.0), wins=45, losses=20)
    row = adjudicate(tmp_path, "A", tasks=(T,), regime="general")["stage_a"][T]
    assert 0.01 / 9 < row["p"] < 0.01 / 4 and row["holm_rejects"]


def test_under_0_1_the_envelope_has_none_of_this(tmp_path, monkeypatch):
    monkeypatch.setattr(evaluate, "suite", lambda: LIVE)
    write_both(tmp_path, T, (5.0, 5.0))
    env = adjudicate(tmp_path, "final", regime="general")
    assert env["family"] == TASKS and list(env["stage_a"]) == TASKS and "families" not in env
    assert "time" not in env["stage_a"][T] and "time" not in env["tasks"][T] and "time_pooled" not in env["verdicts"][T]


def test_a_v0_1_result_rescored_under_0_2_keeps_its_family_and_verdict(tmp_path, monkeypatch):
    import argparse

    monkeypatch.setattr(evaluate, "suite", lambda: LIVE)
    # 0.01 / 5 < p < 0.01 / 4: a record among four tasks, and not among the five of a later 10x family.
    write_both(tmp_path, T, (5.0, 5.0), wins=42, losses=19)
    old = adjudicate(tmp_path, "final", regime="general")
    assert 0.002 < old["stage_a"][T]["p"] < 0.0025 and old["verdicts"][T]["significant_record"]
    later = suite()
    for t in later["tasks"][-2:]:
        del t["time_categories"]  # a fifth task in the 10x category
    monkeypatch.setattr(evaluate, "suite", lambda: later)
    out = tmp_path / "again"
    evaluate.cmd_adjudicate(argparse.Namespace(
        claim=str(tmp_path / "claim.json"), results=str(tmp_path), stage="final", checks=str(tmp_path / "checks.json"),
        out=str(out), rules_version=old["task_version"], family=old["family"]))
    new = json.loads((out / "envelope.json").read_text())
    for key in set(old) | set(new):
        if key not in ("task_version", "task_versions", "envelope_sha256"):  # the suite's own fields
            assert new.get(key) == old.get(key), key


def test_the_single_fault_gate_checks_a_task_once_for_both_categories(monkeypatch):
    calls = []
    s = suite()
    monkeypatch.setattr(evaluate, "suite", lambda: s)

    def gate(run, args, tids, sample=None, cap=None):
        calls.append((tids[0].rsplit("-", 2)[0], cap(200)))
        return {"passed": True}
    monkeypatch.setattr(evaluate, "single_fault_gate", gate)
    args = type("A", (), {"regime": "instance_specific"})
    got = evaluate.known_answer_check(None, s, args, [FAST, T])
    assert list(got["tasks"]) == [T] and calls == [(T, evaluate.task_gate_cap(s, T, 200))]


# ---------------------------------------------------------------- the plan, the ledger and the records

def on_suite(s):
    official.SUITE.write_text(json.dumps(s))
    monkey = official.BOARD / "leaders.json"
    doc = json.loads(monkey.read_text())
    for t in [*TASKS, ONLY]:
        doc["leaders"][f"{t}.1x|initial"] = {"id": "baseline-bplsd0", "submission": "baselines", "decoder": "baselines:bplsd"}
    monkey.write_text(json.dumps(doc))


@pytest.fixture
def ranked_02(board, monkeypatch):  # noqa: F811
    on_suite(suite())
    # The checks read the trusted checkout's schema and the ranked names prepare passes them, not the live suite.
    return board


def fast_candidate(tmp, claims, names=(T, FAST)):
    c = candidate(tmp, [])
    edit(c, task_ids=[f"{n}@{official.suite_version()}" for n in names], **({"claims": list(claims)} if claims else {}))
    return c


def test_an_entry_claims_each_category_by_name(tmp_path, ranked_02):
    plan = prepare(fast_candidate(tmp_path, (T, FAST)), tmp_path)
    assert plan["claims"] == [T, FAST] and plan["shards"] == {T: 16, FAST: 16} and plan["tracks"] == ["qldpc-memory"]
    assert set(plan["leaders"]) == {f"{n}|{r}" for n in (T, FAST) for r in ("general", "instance_specific", "initial")}
    plan = prepare(fast_candidate(tmp_path, (FAST,)), tmp_path)
    assert plan["claims"] == [FAST] and plan["shards"] == {T: 1, FAST: 16}


def test_attempts_are_counted_per_category(tmp_path, ranked_02):
    def ledger(*claims):
        (ranked_02 / "attempts.json").write_text(json.dumps({"attempts": [
            {"task_version": "0.2.0", "authors": ["@alice"], "claims": [n], "training_regime": "general"} for n in claims]}))
    ledger(T, T, T, FAST, FAST)
    assert prepare(fast_candidate(tmp_path, (FAST,)), tmp_path)["claims"] == [FAST]
    with pytest.raises(SystemExit, match=f"has used all 3 significant-record attempts on {T} "):
        prepare(fast_candidate(tmp_path, (T,)), tmp_path)
    ledger(FAST, FAST, FAST)
    with pytest.raises(SystemExit, match=f"attempts on {FAST} "):
        prepare(fast_candidate(tmp_path, (T, FAST)), tmp_path)


def test_a_1x_name_is_refused_before_0_2(tmp_path, board):  # noqa: F811
    with pytest.raises(SystemExit, match="is not a ranked task"):
        prepare(fast_candidate(tmp_path, (FAST,)), tmp_path)


def test_a_category_without_a_budget_or_a_first_record_stops_prepare(tmp_path, ranked_02):
    s = suite()
    del s["time_categories"]["1x"]["shots_per_basis"][T]
    official.SUITE.write_text(json.dumps(s))
    with pytest.raises(SystemExit, match="no shot budget or cap"):
        prepare(fast_candidate(tmp_path, ()), tmp_path)
    official.SUITE.write_text(json.dumps(suite()))
    (ranked_02 / "leaders.json").write_text(LEADERS.read_text())
    with pytest.raises(SystemExit, match="no initial record"):
        prepare(fast_candidate(tmp_path, ()), tmp_path)


def test_prepare_asks_for_neither_before_0_2(tmp_path, board):  # noqa: F811
    (board / "leaders.json").write_text('{"leaders": {}}')
    assert prepare(fast_candidate(tmp_path, (), names=(T,)), tmp_path)["shards"] == {T: 1}


def test_a_run_too_large_for_one_matrix_is_refused(tmp_path, ranked_02, monkeypatch):
    monkeypatch.setattr(official, "MAX_JOBS", 31)
    with pytest.raises(SystemExit, match="needs 32 jobs at once"):
        prepare(fast_candidate(tmp_path, (T, FAST)), tmp_path)


def test_a_1x_record_moves_the_1x_leader_alone(tmp_path, ranked_02):
    prepare(fast_candidate(tmp_path, (T, FAST)), tmp_path)
    env = {"label": "official", "verdicts": {T: {"significant_record": False},
                                             FAST: {"significant_record": True, "replaces_instance_specific": True}}}
    (tmp_path / "env.json").write_text(json.dumps(env))
    before = json.loads((ranked_02 / "leaders.json").read_text())["leaders"]
    official.main(["publish", "--envelope", str(tmp_path / "env.json"), "--plan", str(tmp_path / "plan.json"),
                   "--run-url", "https://example.org/run"])
    after = json.loads((ranked_02 / "leaders.json").read_text())["leaders"]
    assert {k for k in after if after[k] != before.get(k)} == {f"{FAST}|general", f"{FAST}|instance_specific"}
    row = json.loads((ranked_02 / "attempts.json").read_text())["attempts"][0]
    assert row["claims"] == [T, FAST] and row["significant_records"] == [FAST]
    assert row["task_versions"] == {T: "0.2.0", FAST: "0.2.0"}


def test_a_result_directory_name_is_one_an_artifact_may_hold():
    assert not set(evaluate.unit_name(FAST, "A", 3)) & set('":<>|*?\\/')


def test_the_same_decoder_is_a_duplicate_in_the_same_category_only():
    def entry(*names):
        doc = {"decoder": "d:x", "task_ids": [f"{n}@0.2.0" for n in names]}
        return check_pr_duplicates.identity({"d.py": b"x = 1\n", "submission.json": json.dumps(doc).encode()})
    (slow, on_slow), (fast, on_fast), (both, on_both) = entry(T), entry(FAST), entry(T, FAST)
    assert slow == fast == both
    assert not on_slow & on_fast  # a new measurement, with its own shots, record and attempts
    assert on_slow & on_both == {f"{T}@0.2.0"} and on_fast & on_both == {f"{FAST}@0.2.0"}


def test_the_format_check_ranks_what_the_evaluator_does(tmp_path):
    assert fmt.ranked_tasks() == categories.ranked(json.loads((ROOT / "suite" / "suite.json").read_text()))
    (tmp_path / "suite").mkdir()
    (tmp_path / "suite" / "suite.json").write_text(json.dumps(suite()))
    assert fmt.ranked_tasks(str(tmp_path)) == categories.ranked(suite())


# ---------------------------------------------------------------- the board

@pytest.fixture
def site_02(tmp_path):
    root = tmp_path / "repo"
    (root / "suite").mkdir(parents=True)
    (root / "suite" / "suite.json").write_text(json.dumps(suite()))
    (root / "board" / "results").mkdir(parents=True)
    shutil.copy(LEADERS, root / "board" / "leaders.json")
    doc = json.loads((root / "board" / "leaders.json").read_text())
    for t in [*TASKS, ONLY]:
        doc["leaders"][f"{t}.1x|initial"] = {"id": "baseline-bplsd0", "submission": "baselines", "decoder": "baselines:bplsd"}
    (root / "board" / "leaders.json").write_text(json.dumps(doc))

    def one(f, shots, multiple, limit):
        lfr = f / shots
        return {"claimant": {"dnf": False, "wall_seconds": 1000 * multiple, "peak_memory_bytes": 2**27,
                             "cap_calibration": {"predicted_serial_seconds": 1000.0},
                             "pooled": {"failures": f, "shots": shots, "lfr": lfr, "wilson95": [lfr / 2, lfr * 2]},
                             "bases": {f"{T}-{b}-p0.004": {"failures": f // 2, "shots": shots // 2} for b in "xz"}},
                "derived": {}, **({"time": {"limit": 1.05, "multiple": multiple, "met": True}} if limit else {})}
    env = {"label": "official", "task_version": "0.2.0", "valid_tasks": {T: True, FAST: True}, "verdicts": {},
           "tasks": {T: one(30, 2_000, 0.9, False), FAST: one(300, 20_000, 0.91, True)}}
    (root / "board" / "results" / "quick.json").write_text(json.dumps({
        "submission_id": "quick", "decoder": "m:d", "training_regime": "general", "authors": ["@a"], "baseline": False,
        "run_url": "https://example.org/r", "envelope": env}))
    return root


def test_each_category_has_a_page_that_links_the_other(site_02, tmp_path):
    build.build(tmp_path / "out", root=site_02)
    slow, fast = ((tmp_path / "out" / "tasks" / f"{n}.html").read_text() for n in (T, FAST))
    assert "within 10x time" in slow and f"href='{FAST}.html'" in slow
    assert "within 1x time" in fast and f"href='{T}.html'" in fast and "1.05&times;" in fast
    assert not (tmp_path / "out" / "tasks" / f"{ONLY}.html").exists()
    assert (tmp_path / "out" / "tasks" / f"{ONLY}.1x.html").exists()
    entry = (tmp_path / "out" / "entries" / "quick.html").read_text()
    assert entry.count("<dt>Time limit</dt>") == 1 and "0.910&times; (within the limit of 1.05&times;)" in entry
    assert f"tasks/{FAST}.html" in (tmp_path / "out" / "index.html").read_text()


def test_each_category_has_a_time_chart_of_its_own_results_and_record(site_02):
    b = site_data.load_board(site_02)
    slow, fast = site_pages.time_chart(b, T), site_pages.time_chart(b, FAST)
    assert slow.count("<title>quick") == fast.count("<title>quick") == 1
    assert "0.9&times;" in slow and "0.91&times;" not in slow and "0.91&times;" in fast
    assert "within 10x time is held by Relay-BP (baseline) (both regimes)" in slow and "within 1x time" not in slow
    assert "within 1x time is held by BP+LSD-0 (baseline) (both regimes)" in fast and "within 10x time" not in fast
    assert ">time cap</text>" in slow and ">time cap</text>" not in fast


def test_the_detectable_reduction_uses_the_level_of_the_tasks_own_category(site_02):
    b = site_data.load_board(site_02)
    assert site_limits.alpha_a(b, T) == 0.01 / 4 and site_limits.alpha_a(b, FAST) == 0.01 / 5
    (site_02 / "suite" / "suite.json").write_text(json.dumps(LIVE))
    assert site_limits.alpha_a(site_data.load_board(site_02), T) == site_limits.ALPHA_A


def test_the_board_of_v0_1_says_nothing_of_categories(site_02):
    (site_02 / "suite" / "suite.json").write_text(json.dumps(LIVE))
    b = site_data.load_board(site_02)
    page = site_pages.task_page(b, T)
    assert list(b["tasks"]) == TASKS and "Time category" not in page and "within 1x" not in page


# The variants version 0.3 plans on codes that already have a task or a gate model: track, code, variant, rate.
VARIANTS = [("surface-memory", "49-1-7", "erasure", 0.02), ("surface-memory", "49-1-7", "xzzx", 0.007),
            ("surface-memory", "49-1-7", "low", 0.0015), ("qldpc-memory", "72-12-6", "low", 0.003),
            ("qldpc-memory", "30-4-6", "si1000", 0.0025), ("qldpc-memory", "30-4-6", "erasure", 0.01)]


def variant(track, code, name, p):
    slug = f"{track}.{code}" + (f"-{name}" if name else "")
    return [{"id": f"{slug}-{b.lower()}-p{p}", "track": track, "code": code, "basis": b, "p": p, "role": "scored"} for b in "XZ"]


def test_a_variant_of_a_ranked_code_is_a_task_of_its_own(monkeypatch):
    s = json.loads((ROOT / "suite" / "suite.json").read_text())
    before = categories.ranked(s)
    s["tasks"] += [t for v in VARIANTS for t in variant(*v)]
    names = categories.ranked(s)
    assert len(names) == len(set(names)) == len(before) + 2 * len(VARIANTS) and set(before) < set(names)
    monkeypatch.setattr(evaluate, "suite", lambda: s)
    for track, code, name, p in VARIANTS:
        for ranked in (f"{track}.{code}-{name}", f"{track}.{code}-{name}.1x"):
            assert [(t["basis"], t["p"], t["code"]) for t in evaluate.task_pair(ranked)] == [("X", p, code), ("Z", p, code)]
    for name in before:  # and the task that was there keeps its own models
        assert not {t["id"] for t in evaluate.task_pair(name)} & {t["id"] for v in VARIANTS for t in variant(*v)}


@pytest.mark.parametrize("track, code, p", [("qldpc-memory", "72-12-6", 0.003), ("qldpc-memory", "30-4-6", 0.0025),
                                            ("qldpc-memory", "72-12-6", 0.004)])
def test_two_tasks_with_one_name_are_refused(track, code, p):
    """The first has a ranked task already, the second a gate model. The third has the ranked task's own rate, as a task
    with other noise could, so even its ids are taken."""
    s = json.loads((ROOT / "suite" / "suite.json").read_text())
    s["tasks"] += variant(track, code, "", p)
    with pytest.raises(SystemExit, match="would both be named"):
        categories.ranked(s)


@pytest.mark.parametrize("change", [{"id": "qldpc-memory.72-12-6.low-x-p0.003"}, {"p": 0.004}, {"basis": "Z"}, {"code": "72-12-7"},
                                    {"id": "qldpc-memory.72-12-6-Low-x-p0.003"}, {"track": "surface-memory"}])
def test_an_id_that_contradicts_its_task_is_refused(change):
    with pytest.raises(SystemExit, match="a task's id must be"):
        categories.check_names([{**variant("qldpc-memory", "72-12-6", "low", 0.003)[0], **change}])


def test_the_tasks_of_the_next_version_have_free_names():
    tasks = [json.loads((ROOT / "suite" / f).read_text())["tasks"] for f in ("suite.json", "next.json")]
    categories.check_names(tasks[0] + tasks[1])


def test_building_the_next_version_refuses_a_repeated_id_before_it_writes_a_file(tmp_path, monkeypatch):
    """A second task on a code at the same rate, with other noise, has the same ids, so it would overwrite the circuit
    files of the first: with one of them in the suite in force, or with both in the next version."""
    spec = importlib.util.spec_from_file_location("suite_build_names", ROOT / "suite" / "build.py")
    suite_build = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(suite_build)
    monkeypatch.setattr(suite_build, "HERE", tmp_path)
    monkeypatch.setattr(suite_build, "build", lambda *a, **k: pytest.fail("built before the names were checked"))
    task = variant("qldpc-memory", "72-12-6", "", 0.003)
    for now, later in ((task, task), ([], task + task)):
        (tmp_path / "suite.json").write_text(json.dumps({"tasks": now}))
        (tmp_path / "next.json").write_text(json.dumps({"tasks": later}))
        with pytest.raises(SystemExit, match="would both be named qldpc-memory.72-12-6"):
            suite_build.main(["--board", str(tmp_path), "--next"])


def test_a_task_version_is_the_tasks_own_or_the_suites_and_the_same_in_both_bases():
    suite = {"version": "0.3.0", "tasks": [
        {"id": "a.1-1-1-x-p0.1", "version": "0.2.0"}, {"id": "a.1-1-1-z-p0.1", "version": "0.2.0"},
        {"id": "a.1-1-1-low-x-p0.1"}, {"id": "a.1-1-1-low-z-p0.1"}]}
    assert categories.task_version(suite, "a.1-1-1") == categories.task_version(suite, "a.1-1-1.1x") == "0.2.0"
    assert categories.task_version(suite, "a.1-1-1-low") == "0.3.0"
    del suite["tasks"][1]["version"]  # one basis alone is a mistake too, not the other's version
    with pytest.raises(SystemExit, match="different versions"):
        categories.task_version(suite, "a.1-1-1")
