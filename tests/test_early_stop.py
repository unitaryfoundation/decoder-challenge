"""A claim whose entry fails over 10% more often than the reigning record is known to stops before the record is decoded,
from suite version 0.2. An author's first three stopped claims on a task use no attempt (RULES.md, "Early stop")."""

import itertools
import json
import shutil

import pytest

from test_categories import suite, write_both
from test_official import SHA, _first_run, _prepare, _publish, board, candidate, official, prepare, site_data  # noqa: F401
from test_official_workflow import WF, job, run_block, subprocess, sys
from test_own_record import adjudicate, make_baselines, set_version
from test_shared_run import evaluator, world  # noqa: F401
from test_site import add_entry, build, pooled, task_result, tree

import early_stop  # noqa: E402  (evaluator/ is on the path from test_official on)
import evaluate  # noqa: E402

T, OTHER = "qldpc-memory.72-12-6", "qldpc-memory.56-6-7"
RELAY = "baseline-relaybp"
RUN = "https://example.org/r/1"


# ---------------------------------------------------------------- the rule


def known(failures=1000, shots=20_000, **more):
    return {"id": "record", "failures": failures, "shots": shots, "envelopes": ["e"], **more}


def decodes(*failures, shots=100, dnf=()):
    return [{"dnf": k in dnf, "pooled": None if k in dnf else {"failures": f, "shots": shots}} for k, f in enumerate(failures)]


@pytest.mark.parametrize("failures, shots, stops", [
    (1100, 20_000, False), (1101, 20_000, True), (550, 10_000, False), (551, 10_000, True), (0, 20_000, False),
    # One failure either side of the bar at a size where floating point can no longer tell them apart.
    (11 * 10**18, 2 * 10**20, False), (11 * 10**18 + 1, 2 * 10**20, True)])
def test_the_bar_is_10_percent_above_the_known_rate_exactly(failures, shots, stops):
    assert early_stop.too_many(failures, shots, known()) is stops


def test_each_task_is_decided_on_all_its_shards():
    plan = {"known_rates": {"a": known(), "b": known(), "c": {"id": "record", "missing": "none"}}, "shards": {"a": 2, "b": 2, "c": 2}}
    got = early_stop.stopped(plan, {"a": decodes(9, 9), "b": decodes(5, 5), "c": decodes(90, 90)})
    assert got == {"a": {"failures": 18, "shots": 200, "known": known()}}
    # A first try that was DNF gives no rate yet, so the claim goes on.
    assert early_stop.stopped(plan, {"a": decodes(9, 9, dnf=(1,))}) == {}
    assert early_stop.stopped(plan, {}) == {} == early_stop.stopped({"shards": {"a": 2}}, {"a": decodes(9, 9)})
    with pytest.raises(SystemExit, match="the plan gives it 2 shards, and the results hold 1"):
        early_stop.stopped(plan, {"a": decodes(9)})


# ---------------------------------------------------------------- the pinned rate


def record(failures=600, shots=2400, sid=RELAY, tasks=(T, OTHER), version="0.2.0", label="official", valid=True, tree_sha=None):
    """board/results/<sid>.json of a baseline that ran under this suite version."""
    row = {"claimant": {"dnf": False, "pooled": {"failures": failures, "shots": shots}}}
    return {"submission_id": sid, "submission_tree_sha256": tree_sha, "envelope": {
        "label": label, "task_versions": dict.fromkeys(tasks, version), "valid_tasks": dict.fromkeys(tasks, valid),
        "tasks": {t: json.loads(json.dumps(row)) for t in tasks}, "envelope_sha256": "ab"}}


def test_the_known_rate_pools_every_seed_of_the_records_own_runs():
    rec, lead = record(), {"id": RELAY}
    assert early_stop.known_rate(rec, lead, T, "0.2.0") == {"id": RELAY, "failures": 600, "shots": 2400, "envelopes": ["ab"]}
    rec["envelope"]["tasks"][T]["stage_b"] = {"claimant": {"dnf": False, "pooled": {"failures": 50, "shots": 2400}}}
    second = record(failures=7)["envelope"]
    second["tasks"][T]["stage_b"] = {"claimant": {"dnf": True}}
    rec["fresh_seed_pair_runs"] = [{"envelope": dict(second, envelope_sha256="cd")}]
    assert early_stop.known_rate(rec, lead, T, "0.2.0") == {"id": RELAY, "failures": 657, "shots": 7200, "envelopes": ["ab", "cd"]}


@pytest.mark.parametrize("rec, why", [
    (None, "no official result"), (record(version="0.1.0"), "no official result"), (record(label="draft"), "no official"),
    (record(valid=False), "no official"), (record(tasks=(OTHER,)), "no official"), (record(failures=99), "hold 99 failures")])
def test_without_a_rate_to_trust_the_plan_says_why(rec, why):
    got = early_stop.known_rate(rec, {"id": RELAY}, T, "0.2.0")
    assert "failures" not in got and why in got["missing"]
    assert early_stop.stopped({"known_rates": {T: got}, "shards": {T: 1}}, {T: decodes(100)}) == {}


def pin_record(board_dir, **kw):  # noqa: F811
    """The record's submission, as freeze/make_baselines.py writes it, and its official result, both on main."""
    d = official.SUBMISSIONS / RELAY
    shutil.copytree(evaluate.ROOT / "submissions" / RELAY, d)
    (d / "decoder.py").write_text(make_baselines.decoder_source("relaybp", 30))
    (board_dir / "results").mkdir(exist_ok=True)
    (board_dir / "results" / f"{RELAY}.json").write_text(json.dumps(record(tree_sha=official.tree_sha256(d), **kw)))
    return d


def test_prepare_pins_the_rate_of_each_claimed_task(tmp_path, board):  # noqa: F811
    set_version("0.2.0")
    pin_record(board)
    rates = prepare(candidate(tmp_path, [T]), tmp_path)["known_rates"]
    assert rates == {T: {"id": RELAY, "failures": 600, "shots": 2400, "envelopes": ["ab"]}}
    assert "known_rates" not in prepare(candidate(tmp_path, []), tmp_path)


@pytest.mark.parametrize("change", ["the submission", "the result", "the pinned baseline"])
def test_a_result_of_other_code_than_the_records_gives_no_rate(tmp_path, board, change, monkeypatch):  # noqa: F811
    set_version("0.2.0")
    d = pin_record(board)
    if change == "the submission":
        (d / "decoder.py").write_text("decoder = None\n")
    elif change == "the result":
        (board / "results" / f"{RELAY}.json").write_text(json.dumps(record(tree_sha="0" * 64)))
    else:
        doc = json.loads((board / "leaders.json").read_text())
        doc["leaders"][f"{T}|initial"]["decoder"] = "baselines:relay_nconv5"
        (board / "leaders.json").write_text(json.dumps(doc))
    assert "of other code" in prepare(candidate(tmp_path, [T]), tmp_path)["known_rates"][T]["missing"]


def test_before_0_2_no_rate_is_pinned(tmp_path, board):  # noqa: F811
    pin_record(board, version="0.1.0")
    assert "known_rates" not in prepare(candidate(tmp_path, [T]), tmp_path)


# ---------------------------------------------------------------- the verdict


@pytest.fixture
def v02(monkeypatch):
    monkeypatch.setattr(evaluate, "suite", lambda: suite())


def judge(tmp, rates, names=(T, OTHER), **plan):
    # Each task has 900 failures against the record's 1,000 on 20,000 shots a seed.
    return adjudicate(tmp, tmp, tasks=list(names), claims=list(names), shards=dict.fromkeys(names, 1),
                      known_rates=rates, baseline=False, **plan)


def drop_leader(tmp, name):
    for stage in "AB":
        p = tmp / f"{name}.{stage}" / "result.json"
        r = json.loads(p.read_text())
        r["leader"] = "record"
        del r["decoders"]["leader"], r["paired"]
        p.write_text(json.dumps(r))


def test_a_stopped_claim_is_no_record_and_leaves_the_other_claim_as_it_was(tmp_path, v02):
    for name in (T, OTHER):
        write_both(tmp_path, name, (1, 1))
    both = judge(tmp_path, {T: known(819), OTHER: known(819)})
    assert all(both["verdicts"][t]["significant_record"] for t in (T, OTHER)) and "stopped_early_tasks" not in both
    # One failure fewer in the known rate, and 900 of 20,000 is over the bar. The record's decode is then not needed.
    drop_leader(tmp_path, OTHER)
    env = judge(tmp_path, {T: known(819), OTHER: known(818)})
    assert env["stopped_early_tasks"] == [OTHER]
    v, row = env["verdicts"][OTHER], env["stage_a"][OTHER]
    assert not v["significant_record"] and v["stopped_early"] and "stopped early: it failed on 900 of 20,000" in v["reason"]
    assert row["p"] == 1.0 and row["claimed"] and not row["to_seed_b"] and row["stopped_early"]["known"] == known(818)
    assert env["tasks"][OTHER]["leader"] is None and env["tasks"][OTHER]["leader_not_decoded"] == "record"
    assert env["valid_tasks"][OTHER] and env["tasks"][OTHER]["evidence_level"] == "statistically_validated"
    # The other claim is judged as if this task had not been claimed at all.
    assert env["verdicts"][T] == both["verdicts"][T] and env["fresh_seed_pair_tasks"] == []
    unclaimed = adjudicate(tmp_path, tmp_path, tasks=[T, OTHER], claims=[T], shards={T: 1, OTHER: 1}, baseline=False)
    assert env["stage_a"][T] == unclaimed["stage_a"][T] and env["verdicts"][T] == unclaimed["verdicts"][T]


@pytest.mark.parametrize("rate", [1, 818, 819, 10_000])
@pytest.mark.parametrize("wins, losses", [(200, 100), (110, 100), (100, 200)])
def test_a_stop_only_ever_takes_a_record_away(tmp_path, v02, rate, wins, losses):
    for name in (T, OTHER):
        write_both(tmp_path, name, (1, 1), wins=wins, losses=losses)
    free = judge(tmp_path, {})
    env = judge(tmp_path, {T: known(rate)})
    for t in (T, OTHER):
        assert env["verdicts"][t]["significant_record"] <= free["verdicts"][t]["significant_record"]
    assert ("stopped_early_tasks" in env) == (rate <= 818)


def test_a_lost_decode_of_the_record_is_not_taken_for_a_stop(tmp_path, v02):
    write_both(tmp_path, T, (1, 1))
    drop_leader(tmp_path, T)
    with pytest.raises(SystemExit, match="the reigning record's decode is missing"):
        judge(tmp_path, {T: known(819)}, names=(T,))
    with pytest.raises(SystemExit, match="the reigning record's decode is missing"):
        judge(tmp_path, {T: {"id": "record", "missing": "none"}}, names=(T,))


def test_a_stopped_general_claim_needs_no_instance_specific_leader(tmp_path, v02, capsys):
    write_both(tmp_path, T, (1, 1))
    for stage in "AB":
        p = tmp_path / f"{T}.{stage}" / "result.json"
        p.write_text(json.dumps(dict(json.loads(p.read_text()), leader="record", leader_is="other")))

    def planned(rates):
        (tmp_path / "p.json").write_text(json.dumps({"claims": [T], "training_regime": "general", "shards": {T: 1},
                                                     "known_rates": rates}))
        capsys.readouterr()
        official.main(["leader-is", "--results", str(tmp_path), "--stage", "A", "--plan", str(tmp_path / "p.json")])
        return json.loads(capsys.readouterr().out)["include"]
    assert planned({T: known(819)}) == [{"task": T, "shard": 0}] and planned({T: known(818)}) == []
    with pytest.raises(SystemExit, match="instance_specific leader's own decode"):
        judge(tmp_path, {T: known(819)}, names=(T,))
    env = judge(tmp_path, {T: known(818)}, names=(T,))
    assert env["verdicts"][T]["replaces_instance_specific"] is False
    assert env["stage_a_instance_specific"][T]["p"] == 1.0


def test_a_claimant_dnf_on_its_first_try_is_not_stopped(tmp_path, v02):
    write_both(tmp_path, T, (1, 1))
    first = tmp_path / f"{T}.A"
    again = json.loads((first / "result.json").read_text())
    dnf = json.loads(json.dumps(again))
    dnf["decoders"]["claimant"] = {"id": "c", "dnf": True, "error": "slow", "bases": {}, "pooled": None}
    del dnf["paired"]
    (first / "result.json").write_text(json.dumps(dnf))
    (tmp_path / f"{T}.A-rerun").mkdir()
    (tmp_path / f"{T}.A-rerun" / "result.json").write_text(json.dumps(dict(again, rerun_of_dnf=True)))
    plan = {"known_rates": {T: known(818)}, "shards": {T: 1}}
    assert official.stops_early(plan, tmp_path) == {}  # what leader-a's plan sees: no rate yet
    merged = {T: {"rerun_of_dnf": True, "decoders": {"claimant": again["decoders"]["claimant"]}}}
    assert evaluate.stopped_early(plan, merged) == {}  # and the verdict, once the rerun finished


# ---------------------------------------------------------------- the ledger


def stopped_env(tasks, stops, won=()):
    return {"label": "official", "envelope_sha256": "ee" * 32, "tasks": {}, "valid_tasks": dict.fromkeys(tasks, True),
            "verdicts": {t: {"significant_record": t in won} for t in tasks}, "stopped_early_tasks": list(stops)}


def row(kind="full", task=T, authors=("@alice",), version="0.2.0", sid="x", **more):
    return {"submission_id": sid, "task_version": version, "authors": list(authors), "claims": [task],
            **({"stopped_early": [task]} if kind == "stop" else {}), **more}


def ledger_of(board_dir, rows):
    (board_dir / "attempts.json").write_text(json.dumps({"attempts": rows}))


def test_the_first_three_stopped_claims_use_no_attempt_and_the_fourth_does(tmp_path, board):  # noqa: F811
    set_version("0.2.0")
    c = candidate(tmp_path, [T, OTHER])
    plan = prepare(c, tmp_path)
    used = []
    for n in range(6):
        plan["submission_id"] = f"e{n}"
        rows = _publish(tmp_path, board, plan, stopped_env((T, OTHER), [T, OTHER] if n % 2 else [T]), RUN)
        used.append([site_data.attempts_used(rows, f"e{n}", ["@Alice"], t, "0.2.0") for t in (T, OTHER)])
        if n == 4:
            # T is at 2 and OTHER, which ran in full in every other run, is at its limit.
            assert prepare(candidate(tmp_path, [T]), tmp_path)["claims"] == [T]
            with pytest.raises(SystemExit, match=f"@alice has used all 3 significant-record attempts on {OTHER}"):
                prepare(candidate(tmp_path, [T, OTHER]), tmp_path)
    assert used == [[0, 1], [0, 1], [0, 2], [1, 2], [2, 3], [3, 3]]
    assert [r["stopped_early"] for r in rows] == [[T], [T, OTHER]] * 3 and all(r["claims"] == [T, OTHER] for r in rows)
    with pytest.raises(SystemExit, match=f"all 3 significant-record attempts on {T}"):
        prepare(candidate(tmp_path, [T]), tmp_path)


def test_no_order_of_claims_gives_an_author_more_than_six(tmp_path, board):  # noqa: F811
    set_version("0.2.0")
    c, longest = candidate(tmp_path, [T]), 0
    for kinds in itertools.product(("full", "stop"), repeat=7):
        rows = []
        for kind in kinds:
            if early_stop.attempts_used(rows, "@alice", T, "0.2.0") >= official.MAX_ATTEMPTS:
                break
            rows.append(row(kind))
        longest = max(longest, len(rows))
        counts = {early_stop.attempts_used(p, "@alice", T, "0.2.0") for p in (rows, rows[::-1], sorted(rows, key=len))}
        assert counts == {3} == {rows.count(row()) + max(0, rows.count(row("stop")) - 3)}
    assert longest == 6
    # A full claim that a fresh seed pair turns into a stopped one makes no room for a seventh.
    for full in range(4):
        rows = [row()] * full + [row("stop")] * (6 - full)
        for turned in range(full + 1):
            assert early_stop.attempts_used(rows[turned:] + [row("stop")] * turned, "@alice", T, "0.2.0") >= 3
    ledger_of(board, [row("stop")] * 5)
    prepare(c, tmp_path)
    ledger_of(board, [row("stop")] * 6)
    with pytest.raises(SystemExit, match="all 3"):
        prepare(c, tmp_path)


@pytest.mark.parametrize("rows, used", [
    ([row("stop")] * 3 + [row("stop", version="0.1.0")] * 3, 0), ([row("stop")] * 3 + [row("stop", task=OTHER)] * 3, 0),
    ([row("stop")] * 3 + [row("stop", task=f"{T}.1x")] * 3, 0), ([row("stop", uses_attempt=False)] * 5, 0),
    ([row(label="draft")] * 3 + [row(label="official")], 1), ([row("stop", label="draft")] * 5, 0),
    ([row(uses_attempt=False)] + [row()], 1), ([row("stop", training_regime=r) for r in ("general", "instance_specific")] * 2, 1),
    # Every author of an entry carries its claims, so an entry is refused when one of them has none left.
    ([row("stop", authors=("@bob",))] * 5 + [row("stop", authors=("@Bob", "@alice"))], 3),
    ([row("stop", authors=("@bob",))] * 2 + [row("stop")] * 2, 0)])
def test_the_planner_and_the_board_count_alike(tmp_path, board, rows, used):  # noqa: F811
    set_version("0.2.0")
    ledger_of(board, rows)
    authors = ("@alice", "@bob")
    c = candidate(tmp_path, [T], authors=authors)
    assert site_data.attempts_used(rows, "last", authors, T, "0.2.0") == used
    if used < 3:
        assert prepare(c, tmp_path)["claims"] == [T]
    else:
        with pytest.raises(SystemExit, match="@bob has used all 3"):
            prepare(c, tmp_path)


def test_a_deliberate_rerun_of_a_stopped_claim_counts_like_any_other(tmp_path, board):  # noqa: F811
    set_version("0.2.0")
    c = candidate(tmp_path, [T])
    plan = prepare(c, tmp_path)
    _publish(tmp_path, board, plan, stopped_env([T], [T]), RUN)
    for n in range(2, 7):
        rows = _publish(tmp_path, board, prepare(c, tmp_path, "--rerun"), stopped_env([T], [T]), f"{RUN}{n}")
        assert early_stop.attempts_used(rows, "@alice", T, "0.2.0") == max(0, n - 3)
        assert site_data.attempts_used(rows, plan["submission_id"], ["@alice"], T, "0.2.0") == max(0, n - 3)
    with pytest.raises(SystemExit, match="all 3"):
        prepare(c, tmp_path, "--rerun")


def test_board_counts_up_to_an_entrys_last_row():
    rows = [
        row("full", sid="entry-a"),
        row("full", sid="entry-b"),
        row("full", sid="entry-a"),
        row("full", sid="entry-c"),
    ]
    assert site_data.attempts_used(rows, "entry-a", ["@alice"], T, "0.2.0") == 3
    assert site_data.attempts_used(rows, "entry-b", ["@alice"], T, "0.2.0") == 2
    assert site_data.attempts_used(rows, "entry-c", ["@alice"], T, "0.2.0") == 4


def test_before_0_2_every_claim_uses_an_attempt(tmp_path, board):  # noqa: F811
    ledger_of(board, [row(version="0.1.0")] * 2)
    c = candidate(tmp_path, [T])
    prepare(c, tmp_path)
    ledger_of(board, [row(version="0.1.0")] * 3)
    with pytest.raises(SystemExit, match="all 3"):
        prepare(c, tmp_path)


def test_a_run_with_no_stop_writes_the_row_it_wrote_before(tmp_path, board):  # noqa: F811
    plan = prepare(candidate(tmp_path, [T]), tmp_path)
    env = stopped_env([T], [])
    del env["stopped_early_tasks"]
    assert "stopped_early" not in _publish(tmp_path, board, plan, env, RUN)[0]


def test_a_stop_in_an_owed_fresh_seed_pair_is_marked_on_the_attempts_own_row(tmp_path, board):  # noqa: F811
    set_version("0.2.0")
    plan = _prepare(tmp_path, candidate(tmp_path, [T, OTHER]))
    _publish(tmp_path, board, plan, _first_run(plan), "https://example.org/1")
    again = _prepare(tmp_path, tmp_path / "candidate")
    assert again["claims"] == [OTHER] and set(again["known_rates"]) == {OTHER}
    env = dict(stopped_env([OTHER], [OTHER]), claim=again, stage_a={}, fresh_seed_pair_tasks=[])
    rows = _publish(tmp_path, board, again, env, "https://example.org/2")
    assert len(rows) == 1 and rows[0]["stopped_early"] == [OTHER] and rows[0]["significant_records"] == [T]


def test_a_stop_in_the_fresh_pair_keeps_the_first_runs_stop(tmp_path, board):  # noqa: F811
    set_version("0.2.0")
    plan = _prepare(tmp_path, candidate(tmp_path, [T, OTHER]))
    first = _first_run(plan)
    first["verdicts"][T] = {"significant_record": False}
    first["stopped_early_tasks"] = [T]
    _publish(tmp_path, board, plan, first, "https://example.org/1")
    again = _prepare(tmp_path, tmp_path / "candidate")
    env = dict(stopped_env([OTHER], [OTHER]), claim=again, stage_a={}, fresh_seed_pair_tasks=[])
    rows = _publish(tmp_path, board, again, env, "https://example.org/2")
    assert len(rows) == 1 and rows[0]["stopped_early"] == [T, OTHER]


# ---------------------------------------------------------------- the workflow


def test_the_early_stop_job_plans_the_records_decodes(tmp_path):
    (tmp_path / "candidate").mkdir()
    (tmp_path / "candidate" / "plan.json").write_text(json.dumps({
        "task_version": "0.2.0", "tasks": [T, OTHER], "claims": [T, OTHER], "shards": {T: 2, OTHER: 2},
        "known_rates": {T: known(), OTHER: known()}}))
    for t, f in ((T, 9), (OTHER, 5)):
        for k, d in enumerate(decodes(f, f)):
            p = tmp_path / "results" / evaluate.unit_name(t, "A", k)
            p.mkdir(parents=True)
            (p / "result.json").write_text(json.dumps({"task": t, "shard": k, "decoders": {"claimant": d},
                                                       "sealed": {"seeds": {"x": 987654321}}}))
    for d in ("evaluator", "verify"):
        (tmp_path / d).symlink_to(evaluate.ROOT / d)
    script = run_block(WF.split("\n  early-stop-a:\n", 1)[1], "- id: m")
    p = subprocess.run(["bash", "-e", "-o", "pipefail", "-c", script], cwd=tmp_path, capture_output=True, text=True,
                       env={**evaluate.os.environ, "GITHUB_OUTPUT": str(tmp_path / "out")})
    assert p.returncode == 0, p.stderr
    matrix = json.loads((tmp_path / "out").read_text().split("matrix=", 1)[1])
    assert matrix == {"include": [{"task": OTHER, "shard": k} for k in range(2)]}
    assert "stopped early: it failed on 18 of 200" in p.stderr and "987654321" not in p.stdout + p.stderr


@pytest.mark.parametrize("rates, want", [(None, "false"), ({T: {"id": "r", "missing": "none"}}, "false"),
                                         ({T: {"id": "r", "missing": "none"}, OTHER: known()}, "true")])
def test_prepare_asks_for_that_job_only_with_a_known_rate(tmp_path, rates, want):
    line = next(x for x in job("prepare").splitlines() if x.strip().startswith("early_stop=$("))
    (tmp_path / "candidate").mkdir()
    (tmp_path / "candidate" / "plan.json").write_text(json.dumps({} if rates is None else {"known_rates": rates}))
    p = subprocess.run(["bash", "-e", "-c", line + '\necho "$early_stop"'], cwd=tmp_path, capture_output=True, text=True)
    assert p.stdout.strip() == want, p.stderr


# ---------------------------------------------------------------- a whole claiming run on fabricated decodes


def test_the_whole_run_of_two_claims_one_of_them_stopped(world, monkeypatch, capsys):  # noqa: F811
    tmp, board_dir = world, world / "board"
    pin_record(board_dir)  # it failed on 600 of 2,400 shots
    c = candidate(tmp, [T, OTHER])
    of_256 = {("my-decoder", T): 30, ("my-decoder", OTHER): 100}  # the record: 64

    def decode(run_, entry, tids, dets, cap):
        bad = of_256.get((entry["id"], tids[0].rsplit("-", 2)[0]), 64)
        preds = {t.split("-")[-2]: (dets[t][:, :1] > 127) ^ (dets[t][:, 1:2] < bad) for t in tids}
        return {"status": "exited", "preds": preds, "error": None, "wall_seconds": 10.0, "peak_memory_bytes": 1}
    monkeypatch.setattr(evaluate, "decode_entry", decode)

    def official_step(*argv):
        capsys.readouterr()
        official.main([str(a) for a in argv])
        out = capsys.readouterr()
        return json.loads(out.out), out.err
    plan, res = tmp / "plan.json", tmp / "results"
    matrix, _ = official_step("prepare", "--candidate", c, "--id", "my-decoder", "--commit", SHA, "--out", plan)
    before, _ = official_step("leader", "--plan", plan)
    assert before == matrix and len(matrix["include"]) == 6

    def decode_stage(stage, mode, jobs):
        for j in jobs["include"]:
            source = () if mode == "--claimant-only" else ("--inputs-from", res / evaluate.unit_name(j["task"], stage, j["shard"]))
            evaluator("task", "--submission", c / "submissions" / "my-decoder", "--submission-id", "my-decoder", "--decoder",
                      "dec:decoder", "--regime", "general", "--task", j["task"], "--stage", stage, "--shard", j["shard"],
                      *source, mode, "--image", "img", "--out", res)
    decode_stage("A", "--claimant-only", matrix)
    leader, said = official_step("leader", "--plan", plan, "--results", res)
    assert {j["task"] for j in leader["include"]} == {T} and len(leader["include"]) == 3 and OTHER in said
    seeds = [str(v) for p in res.rglob("result.json") for v in json.loads(p.read_text())["sealed"]["seeds"].values()]
    assert len(set(seeds)) == 12 and not any(s in said for s in seeds)
    decode_stage("A", "--leader-only", leader)
    assert official_step("dnf", "--results", res, "--stage", "A", "--plan", plan)[0] == {"include": []}
    assert official_step("leader-is", "--results", res, "--stage", "A", "--plan", plan)[0] == {"include": []}
    evaluator("adjudicate", "--claim", plan, "--results", res, "--stage", "A", "--out", res)
    stage_b, _ = official_step("stage-b", "--plan", plan, "--stage-a", res / "stage-a.json")
    assert {j["task"] for j in stage_b["include"]} == {T}
    decode_stage("B", "--claimant-only", stage_b)
    decode_stage("B", "--leader-only", stage_b)
    (res / "checks.json").write_text(json.dumps({"passed": True, "environment": evaluate.environment("img")}))
    evaluator("adjudicate", "--claim", plan, "--results", res, "--stage", "final", "--checks", res / "checks.json", "--out", res)
    digest = official_step("archive", "--results", res, "--out", tmp / "a.tar.gz", "--commit", "c" * 40)[0]["sha256"]
    done, _ = official_step("publish", "--envelope", res / "envelope.json", "--plan", plan, "--run-url", RUN,
                            "--archive-url", "https://example.org/a", "--archive-sha256", digest)
    assert done["leaders_moved"] == [T]
    rec = board_dir / "results" / "my-decoder.json"
    assert evaluate.main(["rescore", "--archive", str(tmp / "a.tar.gz"), "--envelope", str(rec)]) == 0
    assert json.loads(capsys.readouterr().out)["envelope_sha256_matches"]
    row = json.loads((board_dir / "attempts.json").read_text())["attempts"][0]
    assert row["claims"] == [T, OTHER] and row["stopped_early"] == [OTHER] and row["significant_records"] == [T]

    (tmp / "suite").mkdir(exist_ok=True)
    shutil.copy(official.SUITE, tmp / "suite" / "suite.json")
    (board_dir / "results" / f"{RELAY}.json").unlink()  # fabricated: too bare for a page of its own
    build.build(tmp / "out", root=tmp)
    entry, ledger = ((tmp / "out" / p).read_text() for p in ("entries/my-decoder.html", "attempts.html"))
    part = entry.split(f"{OTHER}.html")[1].split("<h3>")[0]
    assert "25.00% (600 / 2,400)" in part and "the claim stopped early" in part
    assert "Seed A, paired" not in part and "Seed A, paired" in entry.split(f"{T}.html")[1]
    assert "stopped early: <a" in ledger and "Each later one uses one." in ledger
    b = site_data.load_board(tmp)["entries"]["my-decoder"]
    assert b["attempts"] == {T: 1, OTHER: 0}
    # The author's next plan: the record on T is now this entry's, and its own result gives the known rate.
    shutil.copytree(c / "submissions" / "my-decoder", official.SUBMISSIONS / "my-decoder")
    (c / "submissions" / "next").mkdir()
    nxt = prepare(candidate(tmp, [T], sid="next"), tmp, sid="next")["known_rates"][T]
    tasks = json.loads(rec.read_text())["envelope"]["tasks"][T]
    assert nxt["id"] == "my-decoder" and nxt["shots"] == 4800
    assert nxt["failures"] == sum(x["claimant"]["pooled"]["failures"] for x in (tasks, tasks["stage_b"]))


# ---------------------------------------------------------------- the board


def test_a_ledger_with_no_stopped_claim_reads_as_before(tmp_path):
    root = tree(tmp_path)
    add_entry(root, "e", {T: task_result(T, pooled(30))})
    rows = [{"submission_id": "e", "task_version": "0.1.0", "authors": ["@a"], "claims": [T], "significant_records": []}]
    (root / "board" / "attempts.json").write_text(json.dumps({"attempts": rows}))
    build.build(tmp_path / "out", root=root)
    assert "stopped early" not in (tmp_path / "out" / "attempts.html").read_text()
    assert "stopped early" not in (tmp_path / "out" / "entries" / "e.html").read_text()
