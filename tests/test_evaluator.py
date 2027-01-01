"""The adjudication rule on synthetic results, and the output contract on bad arrays."""

import json
import pathlib
import sys

import numpy as np
import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "evaluator"))
sys.path.insert(0, str(ROOT / "runner"))
import contract  # noqa: E402
import evaluate  # noqa: E402

TASK = "qldpc-memory.72-12-6"
V01 = json.loads((ROOT / "tests" / "data" / "suite-0.1.0.json").read_text())


@pytest.fixture(autouse=True)
def the_suite_of_v0_1(monkeypatch):
    """These results have what a v0.1 verdict reads. What v0.2 adds to it is tested in files of its own."""
    s = json.loads(json.dumps(V01))
    monkeypatch.setattr(evaluate, "suite", lambda: s)


def result(task, stage, claimant_f, leader_f, wins, losses, shots=10_000, dnf=False):
    return {"label": "draft", "task": task, "stage": stage, "regime": "general", "shots_per_basis": shots,
            "cap_seconds": 100, "rerun_of_dnf": False, "all_zeros_failures": shots,
            "arrays": {}, "sealed": {"seeds": {}}, "environment": {}, "evaluator": {},
            "decoders": {"claimant": {"dnf": dnf, "pooled": None if dnf else {"failures": claimant_f, "shots": 2 * shots}},
                         "leader": {"dnf": False, "pooled": {"failures": leader_f, "shots": 2 * shots}}},
            "paired": {"wins": wins, "losses": losses}}


def write(tmp, rec):
    d = tmp / f"{rec['task']}.{rec['stage']}"
    d.mkdir(parents=True)
    (d / "result.json").write_text(json.dumps(rec))


def adjudicate(tmp, stage, tasks=(TASK,), claims=None, checks=True, regime=None):
    """Adjudicate a plan evaluated on `tasks` that claims `claims` (default: every task)."""
    claim = tmp / "claim.json"
    claim.write_text(json.dumps({"submission_id": "t", "tasks": list(tasks),
                                 "claims": list(tasks if claims is None else claims),
                                 **({"training_regime": regime} if regime else {})}))
    argv = ["adjudicate", "--claim", str(claim), "--results", str(tmp), "--stage", stage, "--out", str(tmp)]
    if stage == "final" and checks is not None:
        (tmp / "checks.json").write_text(json.dumps({"passed": checks}))
        argv += ["--checks", str(tmp / "checks.json")]
    evaluate.main(argv)
    return json.loads((tmp / ("stage-a.json" if stage == "A" else "envelope.json")).read_text())


def test_clear_improvement_becomes_a_significant_record(tmp_path):
    write(tmp_path, result(TASK, "A", 900, 1000, wins=200, losses=100))
    assert adjudicate(tmp_path, "A")["seed_b_tasks"] == [TASK]
    write(tmp_path, result(TASK, "B", 450, 500, wins=100, losses=50))
    env = adjudicate(tmp_path, "final")
    assert env["verdicts"][TASK]["significant_record"]
    assert len(env["envelope_sha256"]) == 64


def test_a_missing_seed_b_stops_final_and_is_never_a_verdict(tmp_path):
    # Official run 51219276147: seed A passed, no seed-B job ran, and the claim was published as failed.
    write(tmp_path, result(TASK, "A", 900, 1000, wins=200, losses=100))
    assert adjudicate(tmp_path, "A")["seed_b_tasks"] == [TASK]
    with pytest.raises(SystemExit, match=f"seed B is missing for {TASK}, which passed seed A"):
        adjudicate(tmp_path, "final")
    assert not (tmp_path / "envelope.json").exists()


def test_a_missing_seed_b_is_refused_when_another_task_has_its_own(tmp_path):
    other = "qldpc-memory.56-6-7"
    for task in (TASK, other):
        write(tmp_path, result(task, "A", 900, 1000, wins=200, losses=100))
    write(tmp_path, result(TASK, "B", 450, 500, wins=100, losses=50))
    with pytest.raises(SystemExit, match=f"seed B is missing for {other},"):
        adjudicate(tmp_path, "final", tasks=(TASK, other))


def test_significant_but_below_the_bar_stops_at_seed_a(tmp_path):
    # 3% fewer failures, highly significant: the 5% bar still refuses it.
    write(tmp_path, result(TASK, "A", 9700, 10000, wins=1300, losses=1000))
    rows = adjudicate(tmp_path, "A")
    assert rows["stage_a"][TASK]["holm_rejects"]
    assert rows["seed_b_tasks"] == []


def test_unclaimed_and_dnf_tasks_enter_holm_with_p_one(tmp_path):
    write(tmp_path, result(TASK, "A", 900, 1000, wins=200, losses=100))
    write(tmp_path, result("qldpc-memory.56-6-7", "A", 0, 1000, wins=1000, losses=0, dnf=True))
    rows = adjudicate(tmp_path, "A", tasks=(TASK, "qldpc-memory.56-6-7"))["stage_a"]
    assert rows["qldpc-memory.56-6-7"]["p"] == 1.0
    assert rows["qldpc-memory.48-4-7"]["p"] == 1.0 and not rows["qldpc-memory.48-4-7"]["claimed"]


def test_failed_replication_is_not_a_record(tmp_path):
    write(tmp_path, result(TASK, "A", 900, 1000, wins=200, losses=100))
    write(tmp_path, result(TASK, "B", 500, 500, wins=60, losses=60))
    assert not adjudicate(tmp_path, "final")["verdicts"][TASK]["significant_record"]


def save(out, name, arr):
    np.save(out / name, arr, allow_pickle=False)


@pytest.mark.parametrize("bad, reason", [
    (np.zeros((5, 1), dtype=np.int64), "uint8"),
    (np.zeros((4, 1), dtype=np.uint8), "shape"),
    (np.full((5, 1), 2, dtype=np.uint8), "padding"),
])
def test_contract_refuses_malformed_predictions(tmp_path, bad, reason):
    save(tmp_path, "z_pred.npy", bad)
    preds, why = contract.check_outputs(tmp_path, {"z": (5, 1)})
    assert preds is None and (reason in why or "shape" in why)


def test_contract_refuses_extra_files_and_missing_bases(tmp_path):
    save(tmp_path, "z_pred.npy", np.zeros((5, 1), dtype=np.uint8))
    assert contract.check_outputs(tmp_path, {"x": (5, 1), "z": (5, 1)})[1] == "no x_pred.npy"
    (tmp_path / "notes.txt").write_text("hi")
    assert "unexpected files" in contract.check_outputs(tmp_path, {"z": (5, 1)})[1]


def test_unclaimed_tasks_enter_holm_with_p_one_and_never_become_records(tmp_path):
    other = "qldpc-memory.56-6-7"
    for t in (TASK, other):
        write(tmp_path, result(t, "A", 900, 1000, wins=200, losses=100))
        write(tmp_path, result(t, "B", 450, 500, wins=100, losses=50))
    a = adjudicate(tmp_path, "A", tasks=(TASK, other), claims=[TASK])
    assert a["stage_a"][other]["p"] == 1.0 and not a["stage_a"][other]["claimed"]
    assert a["seed_b_tasks"] == [TASK]
    v = adjudicate(tmp_path, "final", tasks=(TASK, other), claims=[TASK])["verdicts"]
    assert v[TASK]["significant_record"] and not v[other]["significant_record"]


def test_an_entry_without_claims_is_only_listed(tmp_path):
    write(tmp_path, result(TASK, "A", 900, 1000, wins=200, losses=100))
    a = adjudicate(tmp_path, "A", claims=[])
    assert a["seed_b_tasks"] == [] and a["stage_a"][TASK]["p"] == 1.0
    env = adjudicate(tmp_path, "final", claims=[])
    assert not env["verdicts"][TASK]["significant_record"] and env["valid_tasks"][TASK]


@pytest.mark.parametrize("checks, reason", [(False, "the validity checks failed"), (None, "the validity checks failed")])
def test_an_entry_that_fails_the_checks_is_never_a_record(tmp_path, checks, reason):
    write(tmp_path, result(TASK, "A", 900, 1000, wins=200, losses=100))
    write(tmp_path, result(TASK, "B", 450, 500, wins=100, losses=50))
    env = adjudicate(tmp_path, "final", checks=checks)
    v = env["verdicts"][TASK]
    assert not v["significant_record"] and v["reason"] == reason and not env["valid"]


def test_no_better_than_all_zeros_is_never_a_record(tmp_path):
    ra = result(TASK, "A", 900, 1000, wins=200, losses=100)
    ra["all_zeros_failures"] = 900
    write(tmp_path, ra)
    write(tmp_path, result(TASK, "B", 450, 500, wins=100, losses=50))
    v = adjudicate(tmp_path, "final")["verdicts"][TASK]
    assert not v["significant_record"]


def masked(tmp, task, stage, roles, shots=1000, dirsuffix="", decoded=None, **extra):
    """A result with real failure masks: roles = {role: (n_fail_only_x, n_both, n_fail_only_y)} is awkward,
    so roles maps a role to a boolean array of per-shot failures over both bases (2 * shots). Each decode
    is of the entry the record names for its role, unless `decoded` maps the role to another id."""
    tids = [f"{task}-x-p0.004", f"{task}-z-p0.004"]
    d = tmp / f"{task}.{stage}{dirsuffix}"
    (d / "arrays").mkdir(parents=True)
    rec = {"label": "draft", "task": task, "stage": stage, "regime": "general", "shots_per_basis": shots,
           "cap_seconds": 100, "rerun_of_dnf": dirsuffix == "-rerun", "leader_is_only": dirsuffix == "-is",
           "all_zeros_failures": 2 * shots, "arrays": {t: {} for t in tids}, "sealed": {"seeds": {}},
           "environment": {}, "evaluator": {}, "claimant": "t", "leader": "baseline", "leader_is": "is-entry",
           "decoders": {}}
    rec.update(extra)
    ids = {"claimant": rec["claimant"], "leader": rec["leader"], "leader_is": rec["leader_is"]}
    ids.update(decoded or {})
    for role, fails in roles.items():
        if fails is None:
            rec["decoders"][role] = {"id": ids[role], "dnf": True}
            continue
        for i, tid in enumerate(tids):
            np.save(d / "arrays" / f"{tid}.fail-{role}.npy",
                    np.packbits(fails[i * shots:(i + 1) * shots], bitorder="little"))
        rec["decoders"][role] = {"id": ids[role], "dnf": False,
                                 "pooled": {"failures": int(fails.sum()), "shots": 2 * shots}}
    if "claimant" in roles and "leader" in roles and roles["claimant"] is not None and roles["leader"] is not None:
        c, ld = roles["claimant"], roles["leader"]
        rec["paired"] = {"wins": int((ld & ~c).sum()), "losses": int((c & ~ld).sum())}
    (d / "result.json").write_text(json.dumps(rec))
    return rec


def fails(n, idx):
    a = np.zeros(n, dtype=bool)
    a[list(idx)] = True
    return a


N = 2000  # shots over both bases
CL = fails(N, range(0, 900))            # the claimant fails on 900 shots
LD = fails(N, range(0, 1000))           # the general leader on 1000, a superset: 100 wins, 0 losses
STRONG_IS = fails(N, range(0, 880))     # an instance_specific leader the claimant does not beat
WEAK_IS = fails(N, range(0, 1200))      # one it beats by 25%


def test_general_record_with_a_shared_leader_replaces_both(tmp_path):
    write(tmp_path, result(TASK, "A", 900, 1000, wins=200, losses=100))
    write(tmp_path, result(TASK, "B", 450, 500, wins=100, losses=50))
    v = adjudicate(tmp_path, "final", regime="general")["verdicts"][TASK]
    assert v["significant_record"] and v["replaces_instance_specific"]


def test_a_general_entry_that_fails_the_checks_replaces_neither_leader(tmp_path):
    write(tmp_path, result(TASK, "A", 900, 1000, wins=200, losses=100))
    write(tmp_path, result(TASK, "B", 450, 500, wins=100, losses=50))
    v = adjudicate(tmp_path, "final", regime="general", checks=False)["verdicts"][TASK]
    assert not v["significant_record"] and not v["replaces_instance_specific"]
    assert not v["against_instance_specific"]["significant_record"]
    assert v["against_instance_specific"]["reason"] == "the validity checks failed"


@pytest.mark.parametrize("frozen, label", [(False, "draft"), (True, "official")])
def test_an_envelope_with_no_stage_a_results_follows_the_suite_label(tmp_path, monkeypatch, frozen, label):
    # Failed checks skip stage A, so the label cannot come from the results.
    s = dict(evaluate.suite(), frozen=frozen)
    monkeypatch.setattr(evaluate, "suite", lambda: s)
    env = adjudicate(tmp_path, "final", checks=False)
    assert env["label"] == label and not env["valid"]


@pytest.mark.parametrize("is_leader, replaces", [(STRONG_IS, False), (WEAK_IS, True)])
def test_separate_instance_specific_leader_is_replaced_only_if_beaten(tmp_path, is_leader, replaces):
    for stage in ("A", "B"):
        masked(tmp_path, TASK, stage, {"claimant": CL, "leader": LD})
        masked(tmp_path, TASK, stage, {"leader_is": is_leader}, dirsuffix="-is")
    a = adjudicate(tmp_path, "A", regime="general")
    assert a["seed_b_tasks"] == [TASK]
    assert a["seed_b_leader_is_tasks"] == ([TASK] if replaces else [])
    v = adjudicate(tmp_path, "final", regime="general")["verdicts"][TASK]
    assert v["significant_record"] and v["replaces_instance_specific"] is replaces


def test_paired_is_is_recomputed_after_a_claimant_rerun(tmp_path):
    masked(tmp_path, TASK, "A", {"claimant": None, "leader": LD})
    masked(tmp_path, TASK, "A", {"claimant": CL}, dirsuffix="-rerun")
    masked(tmp_path, TASK, "A", {"leader_is": WEAK_IS}, dirsuffix="-is")
    r = evaluate.load_results(tmp_path, "A")[TASK]
    assert r["rerun_of_dnf"] and r["paired"] == {"wins": 100, "losses": 0}
    assert r["paired_is"] == {"wins": 300, "losses": 0}


def test_leader_is_dnf_keeps_the_record_and_replaces_nothing(tmp_path):
    for stage in ("A", "B"):
        masked(tmp_path, TASK, stage, {"claimant": CL, "leader": LD})
    masked(tmp_path, TASK, "A", {"leader_is": None}, dirsuffix="-is")
    v = adjudicate(tmp_path, "final", regime="general")["verdicts"][TASK]
    assert v["significant_record"] and not v["replaces_instance_specific"]
    assert "DNF" in v["against_instance_specific"]["note"]


def test_leader_is_dnf_on_seed_b_replaces_nothing(tmp_path):
    for stage in ("A", "B"):
        masked(tmp_path, TASK, stage, {"claimant": CL, "leader": LD})
    masked(tmp_path, TASK, "A", {"leader_is": WEAK_IS}, dirsuffix="-is")
    masked(tmp_path, TASK, "B", {"leader_is": None}, dirsuffix="-is")
    v = adjudicate(tmp_path, "final", regime="general")["verdicts"][TASK]
    assert v["significant_record"] and not v["replaces_instance_specific"]
    assert "DNF" in v["against_instance_specific"]["reason"]
    # Only the reigning record's DNF owes the claim a fresh seed pair.
    assert "rerun_fresh_seed_pair" not in v["against_instance_specific"]


def test_seed_b_without_a_leader_is_refused_not_a_crash(tmp_path):
    write(tmp_path, result(TASK, "A", 900, 1000, wins=200, losses=100))
    rb = result(TASK, "B", 450, 500, wins=100, losses=50)
    del rb["decoders"]["leader"], rb["paired"]
    write(tmp_path, rb)
    v = adjudicate(tmp_path, "final")["verdicts"][TASK]
    assert not v["significant_record"] and "reigning record" in v["reason"]


def test_unclaimed_tasks_carry_no_instance_specific_verdict(tmp_path):
    write(tmp_path, result(TASK, "A", 900, 1000, wins=200, losses=100))
    write(tmp_path, result(TASK, "B", 450, 500, wins=100, losses=50))
    verdicts = adjudicate(tmp_path, "final", regime="general")["verdicts"]
    assert "replaces_instance_specific" in verdicts[TASK]
    assert "replaces_instance_specific" not in verdicts["qldpc-memory.56-6-7"]


def test_instance_specific_claim_never_touches_the_other_leader(tmp_path):
    rec = result(TASK, "A", 900, 1000, wins=200, losses=100)
    rec["regime"] = "instance_specific"
    write(tmp_path, rec)
    rb = result(TASK, "B", 450, 500, wins=100, losses=50)
    rb["regime"] = "instance_specific"
    write(tmp_path, rb)
    v = adjudicate(tmp_path, "final", regime="instance_specific")["verdicts"][TASK]
    assert v["significant_record"] and "replaces_instance_specific" not in v


@pytest.mark.parametrize("frozen, label", [(False, "draft"), (True, "official")])
def test_the_suite_has_a_budget_for_every_task_and_its_status_labels_envelopes(tmp_path, monkeypatch, frozen, label):
    s = dict(evaluate.suite(), frozen=frozen)
    monkeypatch.setattr(evaluate, "suite", lambda: s)
    assert s["max_iter"] == 30
    for task in evaluate.ranked_tasks():
        assert isinstance(s["shots_per_basis"][task], int) and s["shots_per_basis"][task] > 0
        assert isinstance(s["cap_seconds"][task], (int, float)) and s["cap_seconds"][task] > 0
    rec = result(TASK, "A", 900, 1000, wins=200, losses=100)
    rec["label"] = "official"
    write(tmp_path, rec)
    write(tmp_path, dict(result(TASK, "B", 450, 500, wins=100, losses=50), label="official"))
    env = adjudicate(tmp_path, "final")
    assert env["label"] == label
    assert env["task_version"] == s["version"]


def test_a_missing_instance_specific_decode_on_seed_a_is_recorded_and_stops_decide_a(tmp_path):
    # The is-a job failed or its artifact was lost: no -is result for a claimed task that needed one.
    masked(tmp_path, TASK, "A", {"claimant": CL, "leader": LD})
    rows = evaluate.stage_a({"claims": [TASK]}, evaluate.load_results(tmp_path, "A"), evaluate.record_rule.of("0.1.0"), leader="instance_specific")
    assert rows[TASK]["leader_missing"] and rows[TASK]["reason"] == evaluate.LEADER_IS_MISSING
    assert "wins" not in rows[TASK] and not rows[TASK]["to_seed_b"]
    with pytest.raises(SystemExit, match=f"is missing for {TASK} on seed A"):
        adjudicate(tmp_path, "A", regime="general")
    assert not (tmp_path / "stage-a.json").exists()


def test_a_missing_instance_specific_decode_on_seed_b_stops_final(tmp_path):
    for stage in ("A", "B"):
        masked(tmp_path, TASK, stage, {"claimant": CL, "leader": LD})
    masked(tmp_path, TASK, "A", {"leader_is": WEAK_IS}, dirsuffix="-is")
    assert adjudicate(tmp_path, "A", regime="general")["seed_b_leader_is_tasks"] == [TASK]
    with pytest.raises(SystemExit, match=f"is missing for {TASK} on seed B"):
        adjudicate(tmp_path, "final", regime="general")
    assert not (tmp_path / "envelope.json").exists()


def test_no_instance_specific_decode_is_needed_where_it_was_never_scheduled(tmp_path):
    # An unclaimed task, and a claimant DNF after its rerun: official.py leader-is schedules neither.
    other = "qldpc-memory.56-6-7"
    masked(tmp_path, TASK, "A", {"claimant": None, "leader": LD})
    masked(tmp_path, TASK, "A", {"claimant": None}, dirsuffix="-rerun")
    masked(tmp_path, other, "A", {"claimant": CL, "leader": LD})
    a = adjudicate(tmp_path, "A", tasks=(TASK, other), claims=[TASK], regime="general")
    assert a["seed_b_tasks"] == [] and not any(r.get("leader_missing") for r in a["stage_a_instance_specific"].values())


def test_a_missing_decode_after_a_successful_rerun_is_still_missing(tmp_path):
    masked(tmp_path, TASK, "A", {"claimant": None, "leader": LD})
    masked(tmp_path, TASK, "A", {"claimant": CL}, dirsuffix="-rerun")
    with pytest.raises(SystemExit, match="is missing"):
        adjudicate(tmp_path, "A", regime="general")


def test_a_dropped_leader_is_decode_is_not_missing():
    # A -is decode that arrived but was of another entry than recorded is dropped with a reason by
    # load_results; that is a recorded outcome, not a lost job, so adjudication goes on.
    r = {"regime": "general", "leader": "baseline", "leader_is": "is-entry",
         "decoders": {"claimant": {"dnf": False}, "leader": {"dnf": False}}}
    assert evaluate.leader_is_missing(r)
    r["dropped"] = [{"role": "leader_is", "decoded": "other", "recorded": "is-entry", "reason": "dropped"}]
    assert not evaluate.leader_is_missing(r)
    r["dropped"] = [{"role": "leader", "decoded": "other", "recorded": "baseline", "reason": "dropped"}]
    assert evaluate.leader_is_missing(r)


def test_a_leader_decode_of_another_entry_than_recorded_is_dropped(tmp_path):
    # A results pull request merged between stage-a and leader-a: the leader job loaded another entry.
    masked(tmp_path, TASK, "A", {"claimant": CL})
    masked(tmp_path, TASK, "A", {"leader": LD}, dirsuffix="-leader", leader="newer", leader_only=True)
    r = evaluate.load_results(tmp_path, "A")[TASK]
    assert "leader" not in r["decoders"] and "paired" not in r
    assert r["dropped"][0]["role"] == "leader" and r["dropped"][0]["decoded"] == "newer"
    assert r["dropped"][0]["recorded"] == "baseline"
    a = adjudicate(tmp_path, "A")
    assert a["stage_a"][TASK]["p"] == 1.0 and a["seed_b_tasks"] == []


def test_a_leader_is_decode_of_another_entry_than_recorded_is_dropped(tmp_path):
    masked(tmp_path, TASK, "A", {"claimant": CL, "leader": LD})
    masked(tmp_path, TASK, "A", {"leader_is": WEAK_IS}, dirsuffix="-is", decoded={"leader_is": "other"})
    r = evaluate.load_results(tmp_path, "A")[TASK]
    assert "leader_is" not in r["decoders"] and "paired_is" not in r
    assert r["dropped"] == [dict(r["dropped"][0], role="leader_is", decoded="other", recorded="is-entry")]
    assert r["paired"] == {"wins": 100, "losses": 0}


def test_seed_b_against_another_instance_specific_leader_replaces_nothing(tmp_path):
    # Seed A against is-entry, seed B against a different entry that merged in between: each job agrees
    # with its own stage's record, and the seed-B decode is still dropped, so nothing is replaced.
    masked(tmp_path, TASK, "A", {"claimant": CL, "leader": LD})
    masked(tmp_path, TASK, "A", {"leader_is": WEAK_IS}, dirsuffix="-is")
    masked(tmp_path, TASK, "B", {"claimant": CL, "leader": LD}, leader_is="later")
    masked(tmp_path, TASK, "B", {"leader_is": WEAK_IS}, dirsuffix="-is", leader_is="later")
    env = adjudicate(tmp_path, "final", regime="general")
    v = env["verdicts"][TASK]
    assert v["significant_record"] and not v["replaces_instance_specific"]
    assert env["tasks"][TASK]["stage_b"]["dropped"][0]["decoded"] == "later"
    # The verdict says why: the seed-B decode was dropped, not that seed B is missing.
    vi = v["against_instance_specific"]
    assert vi["reason"].startswith("the leader's seed-B decode was dropped")
    assert vi["dropped"][0]["role"] == "leader_is"


def test_seed_b_is_judged_against_the_leaders_stage_a_recorded(tmp_path):
    # Between the stages main moved the instance_specific record back onto the general leader, so
    # stage B recorded leader_is = leader and scheduled no -is job. Seed B must not then be judged
    # against the general leader in place of the instance_specific one stage A compared against.
    masked(tmp_path, TASK, "A", {"claimant": CL, "leader": LD})
    masked(tmp_path, TASK, "A", {"leader_is": WEAK_IS}, dirsuffix="-is")
    masked(tmp_path, TASK, "B", {"claimant": CL, "leader": LD}, leader_is="baseline")
    a = evaluate.load_results(tmp_path, "A")
    b = evaluate.load_results(tmp_path, "B", expect=a)[TASK]
    assert b["leader"] == "baseline" and b["leader_is"] == "is-entry"
    # Seed B has no decode of is-entry, and no rerun can make one: recorded with its reason, which
    # also keeps it from being read as a missing -is job.
    assert b["dropped"][0]["role"] == "leader_is" and b["dropped"][0]["decoded"] is None
    assert not evaluate.leader_is_missing(b)
    assert "leader" not in evaluate.against(b, "instance_specific")["decoders"]
    v = adjudicate(tmp_path, "final", regime="general")["verdicts"][TASK]
    assert v["significant_record"] and not v["replaces_instance_specific"]
    assert v["against_instance_specific"]["dropped"][0]["recorded"] == "is-entry"


def test_leader_decodes_of_the_recorded_entries_are_kept(tmp_path):
    masked(tmp_path, TASK, "A", {"claimant": CL})
    masked(tmp_path, TASK, "A", {"leader": LD}, dirsuffix="-leader", leader_only=True)
    masked(tmp_path, TASK, "A", {"leader_is": WEAK_IS}, dirsuffix="-is")
    r = evaluate.load_results(tmp_path, "A")[TASK]
    assert "dropped" not in r
    assert r["paired"] == {"wins": 100, "losses": 0} and r["paired_is"] == {"wins": 300, "losses": 0}


# ---------------------------------------------------------------- a DNF reigning record (RULES.md)


def leader_rerun(tmp, stage, fails_or_none, **extra):
    """The reigning record's rerun on the same inputs, in a job of its own (evaluate.py --leader-rerun)."""
    return masked(tmp, TASK, stage, {"leader": fails_or_none}, dirsuffix="-leader-rerun", leader_only=True,
                  leader_rerun_of_dnf=True, **extra)


def test_a_leader_dnf_once_that_then_finishes_is_judged_on_its_rerun(tmp_path):
    for stage in ("A", "B"):
        masked(tmp_path, TASK, stage, {"claimant": CL})
    masked(tmp_path, TASK, "A", {"leader": None}, dirsuffix="-leader", leader_only=True)
    leader_rerun(tmp_path, "A", LD)
    masked(tmp_path, TASK, "B", {"leader": LD}, dirsuffix="-leader", leader_only=True)
    r = evaluate.load_results(tmp_path, "A")[TASK]
    assert not r["decoders"]["leader"]["dnf"] and r["leader_rerun_of_dnf"]
    assert r["paired"] == {"wins": 100, "losses": 0}  # recomputed from the rerun's masks
    assert r["protocol_reruns"] == [{"kind": "dnf_confirmation", "stage": "A", "role": "leader",
                                     "first_try": {"id": "baseline", "dnf": True}, "finished": True}]
    assert adjudicate(tmp_path, "A")["seed_b_tasks"] == [TASK]
    env = adjudicate(tmp_path, "final")
    assert env["verdicts"][TASK]["significant_record"]
    assert "rerun_fresh_seed_pair" not in env["verdicts"][TASK] and env["fresh_seed_pair_tasks"] == []
    assert env["protocol_reruns"] == [dict(r["protocol_reruns"][0], task=TASK)]


def test_a_leader_always_dnf_on_seed_a_owes_the_claim_a_fresh_seed_pair(tmp_path):
    masked(tmp_path, TASK, "A", {"claimant": CL})
    masked(tmp_path, TASK, "A", {"leader": None}, dirsuffix="-leader", leader_only=True)
    leader_rerun(tmp_path, "A", None)
    a = adjudicate(tmp_path, "A")
    assert a["stage_a"][TASK]["leader_dnf"] and a["seed_b_tasks"] == []
    env = adjudicate(tmp_path, "final")
    v = env["verdicts"][TASK]
    assert not v["significant_record"] and v["rerun_fresh_seed_pair"] and "seed A" in v["reason"]
    assert env["fresh_seed_pair_tasks"] == [TASK]
    assert [(x["kind"], x.get("role"), x.get("finished")) for x in env["protocol_reruns"]] == [
        ("dnf_confirmation", "leader", False), ("fresh_seed_pair", None, None)]


def test_a_leader_always_dnf_on_seed_b_owes_the_claim_a_fresh_seed_pair(tmp_path):
    masked(tmp_path, TASK, "A", {"claimant": CL, "leader": LD})
    masked(tmp_path, TASK, "B", {"claimant": CL})
    masked(tmp_path, TASK, "B", {"leader": None}, dirsuffix="-leader", leader_only=True)
    leader_rerun(tmp_path, "B", None)
    env = adjudicate(tmp_path, "final")
    v = env["verdicts"][TASK]
    assert not v["significant_record"] and v["rerun_fresh_seed_pair"] and "seed B" in v["reason"]
    assert env["fresh_seed_pair_tasks"] == [TASK]
    assert env["protocol_reruns"][0]["stage"] == "B" and not env["protocol_reruns"][0]["finished"]


def test_a_leader_decoded_in_the_claimants_job_is_confirmed_the_same_way(tmp_path):
    masked(tmp_path, TASK, "A", {"claimant": CL, "leader": None})
    leader_rerun(tmp_path, "A", LD)
    r = evaluate.load_results(tmp_path, "A")[TASK]
    assert r["paired"] == {"wins": 100, "losses": 0} and r["protocol_reruns"][0]["role"] == "leader"


def test_a_leader_rerun_of_a_leader_that_finished_is_refused(tmp_path):
    masked(tmp_path, TASK, "A", {"claimant": CL})
    masked(tmp_path, TASK, "A", {"leader": LD}, dirsuffix="-leader", leader_only=True)
    leader_rerun(tmp_path, "A", STRONG_IS)
    with pytest.raises(ValueError, match="not DNF"):
        evaluate.load_results(tmp_path, "A")


def test_a_leader_rerun_of_another_entry_is_dropped(tmp_path):
    masked(tmp_path, TASK, "A", {"claimant": CL})
    masked(tmp_path, TASK, "A", {"leader": None}, dirsuffix="-leader", leader_only=True)
    leader_rerun(tmp_path, "A", LD, leader="newer")
    r = evaluate.load_results(tmp_path, "A")[TASK]
    assert r["decoders"]["leader"]["dnf"] and r["dropped"][0]["decoded"] == "newer"
    assert "protocol_reruns" not in r


def test_no_fresh_seed_pair_when_the_claimant_is_dnf_too(tmp_path):
    masked(tmp_path, TASK, "A", {"claimant": None, "leader": None})
    masked(tmp_path, TASK, "A", {"claimant": None}, dirsuffix="-rerun")
    leader_rerun(tmp_path, "A", None)
    env = adjudicate(tmp_path, "final")
    assert "rerun_fresh_seed_pair" not in env["verdicts"][TASK] and env["fresh_seed_pair_tasks"] == []
    assert [x["role"] for x in env["protocol_reruns"]] == ["claimant", "leader"]


def test_a_fresh_pair_rerun_covers_only_the_owed_tasks(tmp_path):
    # The rerun runs and claims only the owed task: the attempt's settled tasks stay in the first run's
    # envelope (official.py publish appends this one to that record), so nothing is carried over.
    other = "qldpc-memory.56-6-7"
    for stage in ("A", "B"):
        masked(tmp_path, TASK, stage, {"claimant": CL, "leader": LD})
    claim = tmp_path / "claim.json"
    claim.write_text(json.dumps({"submission_id": "t", "tasks": [TASK], "claims": [TASK],
                                 "protocol_rerun": {"attempt_run_url": "https://example.org/1", "tasks": [TASK],
                                                    "envelope_sha256": "ee" * 32}}))
    (tmp_path / "checks.json").write_text(json.dumps({"passed": True}))
    evaluate.main(["adjudicate", "--claim", str(claim), "--results", str(tmp_path), "--stage", "final",
                   "--checks", str(tmp_path / "checks.json"), "--out", str(tmp_path)])
    env = json.loads((tmp_path / "envelope.json").read_text())
    assert env["verdicts"][TASK]["significant_record"]
    assert env["verdicts"][other] == {"significant_record": False}  # not claimed, and nothing carried
    assert list(env["tasks"]) == [TASK] and env["stage_a"][other]["p"] == 1.0
    assert "carried_from" not in json.dumps(env)


@pytest.mark.parametrize("checks, all_zeros, reason", [
    (False, 2000, "the validity checks failed"),
    (True, 900, "not a valid entry on this task"),
])
def test_an_invalid_entry_in_the_fresh_pair_is_told_why_not_that_the_leader_was_dnf(tmp_path, checks, all_zeros,
                                                                                     reason):
    # The validity gate runs before the spent-fresh-pair rule: an entry that could not be a record on the
    # task is told so, even when the reigning record was DNF again.
    masked(tmp_path, TASK, "A", {"claimant": CL}, all_zeros_failures=all_zeros)
    masked(tmp_path, TASK, "A", {"leader": None}, dirsuffix="-leader", leader_only=True)
    leader_rerun(tmp_path, "A", None)
    claim = tmp_path / "claim.json"
    claim.write_text(json.dumps({"submission_id": "t", "tasks": [TASK], "claims": [TASK],
                                 "protocol_rerun": {"attempt_run_url": "https://example.org/1", "tasks": [TASK]}}))
    (tmp_path / "checks.json").write_text(json.dumps({"passed": checks}))
    evaluate.main(["adjudicate", "--claim", str(claim), "--results", str(tmp_path), "--stage", "final",
                   "--checks", str(tmp_path / "checks.json"), "--out", str(tmp_path)])
    env = json.loads((tmp_path / "envelope.json").read_text())
    v = env["verdicts"][TASK]
    assert not v["significant_record"] and "rerun_fresh_seed_pair" not in v
    assert v["reason"] == reason and env["fresh_seed_pair_tasks"] == []


@pytest.mark.parametrize("stage", ["A", "B"])
def test_a_leader_dnf_again_in_the_owed_fresh_pair_fails_the_claim(tmp_path, stage):
    # An attempt gets one fresh seed pair: in that rerun, a reigning record DNF again owes nothing more.
    if stage == "A":
        masked(tmp_path, TASK, "A", {"claimant": CL})
        masked(tmp_path, TASK, "A", {"leader": None}, dirsuffix="-leader", leader_only=True)
    else:
        masked(tmp_path, TASK, "A", {"claimant": CL, "leader": LD})
        masked(tmp_path, TASK, "B", {"claimant": CL})
        masked(tmp_path, TASK, "B", {"leader": None}, dirsuffix="-leader", leader_only=True)
    leader_rerun(tmp_path, stage, None)
    claim = tmp_path / "claim.json"
    claim.write_text(json.dumps({"submission_id": "t", "tasks": [TASK], "claims": [TASK],
                                 "protocol_rerun": {"attempt_run_url": "https://example.org/1", "tasks": [TASK]}}))
    (tmp_path / "checks.json").write_text(json.dumps({"passed": True}))
    evaluate.main(["adjudicate", "--claim", str(claim), "--results", str(tmp_path), "--stage", "final",
                   "--checks", str(tmp_path / "checks.json"), "--out", str(tmp_path)])
    env = json.loads((tmp_path / "envelope.json").read_text())
    v = env["verdicts"][TASK]
    assert not v["significant_record"] and "rerun_fresh_seed_pair" not in v
    assert v["reason"] == evaluate.FRESH_PAIR_SPENT % stage
    assert env["fresh_seed_pair_tasks"] == []


# ---------------------------------------------------------------- evidence levels


def level(env, task=TASK):
    return env["tasks"][task]["evidence_level"]


def test_a_dnf_task_has_no_evidence_level(tmp_path):
    write(tmp_path, result(TASK, "A", 0, 1000, wins=0, losses=0, dnf=True))
    env = adjudicate(tmp_path, "final")
    assert "evidence_level" in env["tasks"][TASK] and level(env) is None


def test_output_within_the_cap_that_fails_the_checks_is_structurally_valid(tmp_path):
    write(tmp_path, result(TASK, "A", 900, 1000, wins=200, losses=100))
    write(tmp_path, result(TASK, "B", 450, 500, wins=100, losses=50))
    assert level(adjudicate(tmp_path, "final", checks=False)) == "structurally_valid"


def test_passing_the_checks_but_not_beating_all_zeros_is_correctness_checked(tmp_path):
    ra = result(TASK, "A", 900, 1000, wins=200, losses=100)
    ra["all_zeros_failures"] = 900
    write(tmp_path, ra)
    assert level(adjudicate(tmp_path, "final")) == "correctness_checked"


def test_a_valid_entry_short_of_its_declared_shots_is_correctness_checked(tmp_path):
    ra = result(TASK, "A", 900, 1000, wins=200, losses=100)
    ra["decoders"]["claimant"]["pooled"]["shots"] -= 1
    write(tmp_path, ra)
    assert level(adjudicate(tmp_path, "final", claims=[])) == "correctness_checked"


def test_a_valid_entry_that_is_not_a_record_is_statistically_validated(tmp_path):
    write(tmp_path, result(TASK, "A", 900, 1000, wins=200, losses=100))
    write(tmp_path, result(TASK, "B", 500, 500, wins=60, losses=60))
    env = adjudicate(tmp_path, "final")
    assert not env["verdicts"][TASK]["significant_record"] and level(env) == "statistically_validated"


def test_a_significant_record_replicated_on_seed_b_is_reproduced(tmp_path):
    write(tmp_path, result(TASK, "A", 900, 1000, wins=200, losses=100))
    write(tmp_path, result(TASK, "B", 450, 500, wins=100, losses=50))
    env = adjudicate(tmp_path, "final")
    assert env["verdicts"][TASK]["significant_record"] and level(env) == "reproduced"


def test_the_evidence_level_is_bound_by_the_envelope_hash(tmp_path):
    write(tmp_path, result(TASK, "A", 900, 1000, wins=200, losses=100))
    write(tmp_path, result(TASK, "B", 450, 500, wins=100, losses=50))
    env = adjudicate(tmp_path, "final")
    body = {k: v for k, v in env.items() if k != "envelope_sha256"}
    assert evaluate.sha256_bytes(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()) \
        == env["envelope_sha256"]
    assert set(evaluate.EVIDENCE_LEVELS) == {"structurally_valid", "correctness_checked",
                                             "statistically_validated", "reproduced"}


@pytest.mark.parametrize("checks, record, zeros", [(False, True, None), (True, False, 900), (True, False, None),
                                                   (True, True, None)])
def test_the_board_derives_the_level_the_evaluator_records(tmp_path, checks, record, zeros):
    # An envelope written before evidence levels existed gets the same level from the board.
    sys.path.insert(0, str(ROOT / "site"))
    import site_data
    ra = result(TASK, "A", 900, 1000, wins=200, losses=100)
    if zeros is not None:
        ra["all_zeros_failures"] = zeros
    write(tmp_path, ra)
    write(tmp_path, result(TASK, "B", 450, 500, wins=100, losses=50) if record
          else result(TASK, "B", 500, 500, wins=60, losses=60))
    env = adjudicate(tmp_path, "final", checks=checks)
    recorded = env["tasks"][TASK].pop("evidence_level")
    assert recorded is not None and site_data.evidence_level({"envelope": env}, TASK) == recorded


# ---------------------------------------------------------------- shards


def shard(tmp, k, claimant_f, leader_f, wins, losses, stage="A", dnf=False, shots=1_000):
    rec = result(TASK, stage, claimant_f, leader_f, wins, losses, shots=shots, dnf=dnf)
    rec.update(shard=k, leader="leader", sealed={"seeds": {"x": k}})
    for role, d in rec["decoders"].items():
        d.update(id=role, cap_seconds=100, wall_seconds=10 + k, bases={})
    d = tmp / evaluate.unit_name(TASK, stage, k)
    d.mkdir(parents=True)
    (d / "result.json").write_text(json.dumps(rec))


def test_shards_are_pooled_into_one_test(tmp_path):
    for k in range(3):
        shard(tmp_path, k, 10, 20 + k, 12, 2)
    r = evaluate.load_results(tmp_path, "A", shards={TASK: 3})[TASK]
    assert r["shots_per_basis"] == 3_000 and [s["shard"] for s in r["shards"]] == [0, 1, 2]
    assert r["decoders"]["claimant"]["pooled"]["failures"] == 30
    assert r["decoders"]["leader"]["pooled"] == dict(r["decoders"]["leader"]["pooled"], failures=63, shots=6_000)
    assert r["paired"] == {"wins": 36, "losses": 6}
    assert r["decoders"]["claimant"]["wall_seconds"] == 12  # the shard closest to its cap
    assert [s["sealed"]["seeds"] for s in r["shards"]] == [{"x": 0}, {"x": 1}, {"x": 2}]


def test_one_dnf_shard_makes_the_task_dnf(tmp_path):
    shard(tmp_path, 0, 10, 20, 12, 2)
    shard(tmp_path, 1, 10, 20, 12, 2, dnf=True)
    r = evaluate.load_results(tmp_path, "A", shards={TASK: 2})[TASK]
    cl = r["decoders"]["claimant"]
    assert cl["dnf"] and "pooled" not in cl and cl["error"].startswith("shard 1:")
    assert "paired" not in r


@pytest.mark.parametrize("have, want", [((0, 2), 3), ((0, 1), 3), ((1, 2), 3), ((0, 1), 1)])
def test_a_missing_or_extra_shard_is_refused(tmp_path, have, want):
    for k in have:
        shard(tmp_path, k, 10, 20, 12, 2)
    with pytest.raises(SystemExit, match="never scored without all its shards"):
        evaluate.load_results(tmp_path, "A", shards={TASK: want})


def test_a_repeated_shard_is_refused(tmp_path):
    shard(tmp_path, 0, 10, 20, 12, 2)
    d = tmp_path / f"{TASK}.A-copy"
    d.mkdir()
    (d / "result.json").write_text((tmp_path / f"{TASK}.A" / "result.json").read_text())
    with pytest.raises(SystemExit, match="second result for shard 0"):
        evaluate.load_results(tmp_path, "A", shards={TASK: 1})


# ---------------------------------------------------------------- the per-basis condition, from suite version 0.2


def at_version(monkeypatch, version):
    s = dict(evaluate.suite(), version=version)
    monkeypatch.setattr(evaluate, "suite", lambda: s)


def by_basis(tmp, stage, claimant, leader, leader_is=None):
    """A clear pooled improvement (200 wins, 100 losses), with the given (X, Z) failures per decoder."""
    r = result(TASK, stage, sum(claimant), sum(leader), wins=200, losses=100)
    r.update(leader="baseline", leader_is="is-entry" if leader_is else "baseline")
    if leader_is:
        r["decoders"]["leader_is"] = {"dnf": False, "pooled": {"failures": sum(leader_is), "shots": 20_000}}
        r["paired_is"] = {"wins": 200, "losses": 100}
    ids = {"claimant": "t", "leader": "baseline", "leader_is": "is-entry"}
    for role, counts in (("claimant", claimant), ("leader", leader), ("leader_is", leader_is)):
        if counts:
            r["decoders"][role].update(id=ids[role], bases={
                f"{TASK}-{b}-p0.004": {"failures": f, "shots": 10_000} for b, f in zip("xz", counts)})
    write(tmp, r)


def test_from_0_2_a_record_must_hold_up_in_each_basis(tmp_path, monkeypatch):
    at_version(monkeypatch, "0.2.0")
    for stage in ("A", "B"):
        by_basis(tmp_path, stage, (350, 530), (500, 500))  # 12% better pooled, 6% worse in Z
    env = adjudicate(tmp_path, "final", regime="general")
    v = env["verdicts"][TASK]
    assert env["basis_margin"] == 0.05 and v["reduction_pooled"] == pytest.approx(0.12) and v["p_seed_b"] < 0.05
    assert not v["significant_record"] and "in the Z basis" in v["reason"] and not v["replaces_instance_specific"]
    assert v["per_basis"]["bases"]["Z"] == {"claimant_failures": 1060, "leader_failures": 1000,
                                            "reduction": pytest.approx(-0.06), "holds": False}
    assert v["per_basis"]["bases"]["X"]["holds"] and not v["per_basis"]["met"]


def test_the_basis_condition_reads_both_seeds_pooled(tmp_path, monkeypatch):
    at_version(monkeypatch, "0.2.0")
    by_basis(tmp_path, "A", (350, 540), (500, 500))  # 8% worse in Z on seed A alone, 4% on both
    by_basis(tmp_path, "B", (350, 500), (500, 500))
    v = adjudicate(tmp_path, "final", regime="general")["verdicts"][TASK]
    assert v["significant_record"] and v["per_basis"]["met"] and "reason" not in v and v["replaces_instance_specific"]


def test_the_basis_condition_applies_against_the_instance_specific_leader_too(tmp_path, monkeypatch):
    at_version(monkeypatch, "0.2.0")
    for stage in ("A", "B"):
        by_basis(tmp_path, stage, (400, 480), (500, 500), leader_is=(550, 450))  # 6.7% worse than it in Z
    v = adjudicate(tmp_path, "final", regime="general")["verdicts"][TASK]
    assert v["significant_record"] and not v["replaces_instance_specific"]
    vi = v["against_instance_specific"]
    assert "in the Z basis" in vi["reason"] and not vi["per_basis"]["met"] and v["per_basis"]["met"]


def test_before_0_2_the_bases_change_no_verdict_and_add_no_field(tmp_path, monkeypatch):
    at_version(monkeypatch, "0.1.0")
    for stage in ("A", "B"):
        by_basis(tmp_path, stage, (350, 530), (500, 500))
    env = adjudicate(tmp_path, "final", regime="general")
    assert env["verdicts"][TASK]["significant_record"]
    assert "per_basis" not in env["verdicts"][TASK] and "basis_margin" not in env


def test_the_bases_of_a_sharded_task_are_pooled_over_its_shards(tmp_path, monkeypatch):
    at_version(monkeypatch, "0.2.0")
    for stage in ("A", "B"):
        for k in range(2):
            r = result(TASK, stage, 440, 500, wins=200, losses=100)
            r.update(shard=k, claimant="claimant", leader="leader", arrays={"t": {"dets_sha256": f"{stage}{k}"}})
            for role, counts in (("claimant", (175, 265)), ("leader", (250, 250))):
                r["decoders"][role].update(id=role, bases={
                    f"{TASK}-{b}-p0.004": {"failures": f, "shots": 10_000} for b, f in zip("xz", counts)})
            d = tmp_path / evaluate.unit_name(TASK, stage, k)
            d.mkdir()
            (d / "result.json").write_text(json.dumps(r))
    ra, rb = (evaluate.load_results(tmp_path, s, shards={TASK: 2})[TASK] for s in "AB")
    v = evaluate.seed_b(ra, rb, evaluate.record_rule.of("0.2.0"))
    assert v["per_basis"]["bases"]["Z"]["claimant_failures"] == 4 * 265 and not v["significant_record"]
