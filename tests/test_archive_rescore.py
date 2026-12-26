"""An official run's arrays are checked, archived reproducibly, and re-scored without resampling."""

import hashlib
import json
import pathlib
import sys

import numpy as np
import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "evaluator"))
sys.path.insert(0, str(ROOT / "runner"))
import evaluate  # noqa: E402
import initial_leaders  # noqa: E402
import official  # noqa: E402

TASK = "qldpc-memory.72-12-6"
TIDS = [f"{TASK}-x-p0.004", f"{TASK}-z-p0.004"]
N = 5_000


@pytest.fixture(autouse=True)
def one_observable(monkeypatch):
    # rescore reads each task's observable count from its model; the built suite is not needed here.
    monkeypatch.setattr(evaluate, "model_text", lambda tid: "error(0.1) D0 L0\n")


def run_dir(root, stage, seed):
    """A task result as cmd_task writes it: arrays on disk, their hashes and counts in result.json."""
    rng = np.random.default_rng(seed)
    d = root / f"{TASK}.{stage}"
    arrays = d / "arrays"
    arrays.mkdir(parents=True)
    rec = {"label": "draft", "task": TASK, "stage": stage, "regime": "general", "shots_per_basis": N,
           "cap_seconds": 100, "rerun_of_dnf": False, "leader_is_only": False, "claimant": "c", "leader": "l",
           "leader_is": None, "arrays": {}, "sealed": {"seeds": {t: seed for t in TIDS}},
           "environment": {"cpu_model": "test"}, "evaluator": {}, "decoders": {}}
    masks = {"claimant": [], "leader": []}
    zeros = 0
    for tid in TIDS:
        dets = np.packbits(rng.random((N, 9)) < 0.1, axis=1, bitorder="little")
        flips = rng.random(N) < 0.3
        obs = np.packbits(flips[:, None], axis=1, bitorder="little")
        zeros += int(flips.sum())
        np.save(arrays / f"{tid}.dets.npy", dets)
        np.save(arrays / f"{tid}.obs.npy", obs)
        rec["arrays"][tid] = {"dets_sha256": evaluate.sha_array(dets), "obs_sha256": evaluate.sha_array(obs)}
        leader = rng.random(N) < 0.10
        claimant = leader & (rng.random(N) < 0.5)
        for role, m in (("claimant", claimant), ("leader", leader)):
            packed = np.packbits(m, bitorder="little")
            np.save(arrays / f"{tid}.fail-{role}.npy", packed)
            dec = rec["decoders"].setdefault(role, {"id": role[0], "dnf": False, "error": None, "bases": {}})
            dec["bases"][tid] = {"failures": int(m.sum()), "shots": N, "mask_sha256": evaluate.sha_array(packed)}
            masks[role].append(m)
    for role in masks:
        m = np.concatenate(masks[role])
        rec["decoders"][role]["pooled"] = {"failures": int(m.sum()), "shots": 2 * N}
    c, ld = np.concatenate(masks["claimant"]), np.concatenate(masks["leader"])
    rec["paired"] = {"wins": int((ld & ~c).sum()), "losses": int((c & ~ld).sum())}
    rec["all_zeros_failures"] = zeros
    (d / "result.json").write_text(json.dumps(rec))


@pytest.fixture
def run(tmp_path):
    results = tmp_path / "results"
    run_dir(results, "A", 1)
    run_dir(results, "B", 2)
    (results / "checks.json").write_text(json.dumps({"passed": True}))
    claim = tmp_path / "plan.json"
    claim.write_text(json.dumps({"submission_id": "t", "tasks": [TASK], "claims": [TASK],
                                 "training_regime": "instance_specific"}))
    evaluate.main(["adjudicate", "--claim", str(claim), "--results", str(results), "--stage", "final",
                   "--checks", str(results / "checks.json"), "--out", str(results)])
    return results


def archive(results, out, capsys):
    official.main(["archive", "--results", str(results), "--out", str(out)])
    return json.loads(capsys.readouterr().out)


def test_the_fixture_is_a_significant_record(run):
    env = json.loads((run / "envelope.json").read_text())
    assert env["verdicts"][TASK]["significant_record"] is True


def test_npy_data_sha256_matches_sha_array(tmp_path):
    for a in (np.zeros((3, 5), np.uint8), np.arange(7, dtype=np.uint8), np.zeros((0, 2), np.uint8)):
        np.save(tmp_path / "a.npy", a)
        assert official.npy_data_sha256(tmp_path / "a.npy") == evaluate.sha_array(a)


def test_archive_is_reproducible_and_checks_every_array(run, tmp_path, capsys):
    one = archive(run, tmp_path / "one.tar.gz", capsys)
    two = archive(run, tmp_path / "two.tar.gz", capsys)
    assert one["sha256"] == two["sha256"] == hashlib.sha256((tmp_path / "one.tar.gz").read_bytes()).hexdigest()
    assert one["arrays_checked"] == 2 * (2 * len(TIDS) + 2 * len(TIDS))  # stages × (dets, obs + two masks) per basis


def test_archive_refuses_an_array_that_does_not_match_its_hash(run, tmp_path):
    np.save(run / f"{TASK}.A" / "arrays" / f"{TIDS[0]}.obs.npy", np.zeros((N, 1), np.uint8))
    with pytest.raises(SystemExit, match="obs.npy does not match"):
        official.main(["archive", "--results", str(run), "--out", str(tmp_path / "a.tar.gz")])


def test_archive_refuses_a_missing_array(run, tmp_path):
    (run / f"{TASK}.B" / "arrays" / f"{TIDS[1]}.fail-leader.npy").unlink()
    with pytest.raises(SystemExit, match="fail-leader.npy is missing"):
        official.main(["archive", "--results", str(run), "--out", str(tmp_path / "a.tar.gz")])


def name_evaluator(run, **values):
    """Give each job's environment record the fields in ``values``: {job: {field: value}}."""
    for job in (f"{TASK}.A", f"{TASK}.B"):
        edit(run, job, lambda r: r["environment"].update(values.get(job[-1], {})))
    (run / "checks.json").write_text(json.dumps({"passed": True, "environment": values.get("checks", {})}))


ONE = {"evaluator_commit": "a" * 40, "image_digest": None}


@pytest.mark.parametrize("job", ["B", "checks"])
@pytest.mark.parametrize("field, value", [("evaluator_commit", "b" * 40), ("image_digest", "r@sha256:1")])
def test_archive_refuses_a_run_of_two_evaluators_or_two_images(run, tmp_path, job, field, value):
    jobs = {"A": ONE, "B": ONE, "checks": ONE}
    name_evaluator(run, **{**jobs, job: {**ONE, field: value}})
    out = tmp_path / "a.tar.gz"
    with pytest.raises(SystemExit, match=f"nothing is published:\n  {field}: ") as e:
        official.main(["archive", "--results", str(run), "--out", str(out)])
    assert value in str(e.value) and not out.exists()


@pytest.mark.parametrize("checks", [{**ONE, "evaluator_commit": "b" * 40}, {**ONE, "evaluator_commit": None}, {}])
def test_archive_refuses_a_job_that_did_not_use_the_commit_the_run_picked(run, tmp_path, checks):
    out = tmp_path / "a.tar.gz"
    args = ["archive", "--results", str(run), "--out", str(out), "--commit", ONE["evaluator_commit"]]
    name_evaluator(run, A=ONE, B=ONE, checks=checks)
    with pytest.raises(SystemExit, match=f"the commit the run picked: {checks.get('evaluator_commit')} in checks.json"):
        official.main(args)
    assert not out.exists()
    name_evaluator(run, A=ONE, B=ONE, checks=ONE)
    official.main(args)
    # All jobs agree, but on another commit.
    out.unlink()
    with pytest.raises(SystemExit, match="the commit the run picked"):
        official.main([*args[:-1], "c" * 40])
    assert not out.exists()


def test_archive_accepts_one_evaluator_whatever_the_local_image_ids_and_older_records(run, tmp_path, capsys):
    name_evaluator(run, A={**ONE, "image_id": "sha256:1"}, B={**ONE, "image_id": "sha256:2"}, checks=ONE)
    archive(run, tmp_path / "a.tar.gz", capsys)
    # A record from before the fields existed names neither.
    name_evaluator(run, A=ONE, B=ONE, checks={"image_id": "sha256:3"})
    archive(run, tmp_path / "b.tar.gz", capsys)


def test_rescore_reproduces_the_published_envelope_from_the_archive(run, tmp_path, capsys):
    archive(run, tmp_path / "a.tar.gz", capsys)
    record = tmp_path / "record.json"
    record.write_text(json.dumps({"submission_id": "t", "envelope": json.loads((run / "envelope.json").read_text())}))
    assert evaluate.main(["rescore", "--archive", str(tmp_path / "a.tar.gz"), "--envelope", str(record)]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["problems"] == [] and report["envelope_sha256_matches"] is True
    assert report["verdicts"][TASK] is True


def test_rescore_accepts_an_envelope_published_before_evidence_levels(run, tmp_path, capsys):
    archive(run, tmp_path / "a.tar.gz", capsys)
    env = json.loads((run / "envelope.json").read_text())
    for t in env["tasks"].values():
        del t["evidence_level"]
    body = {k: v for k, v in env.items() if k != "envelope_sha256"}
    env["envelope_sha256"] = evaluate.sha256_bytes(json.dumps(body, sort_keys=True, separators=(",", ":")).encode())
    record = tmp_path / "record.json"
    record.write_text(json.dumps({"submission_id": "t", "envelope": env}))
    assert evaluate.main(["rescore", "--archive", str(tmp_path / "a.tar.gz"), "--envelope", str(record)]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["problems"] == [] and report["envelope_sha256_matches"] is True
    assert any("predates evidence levels" in n for n in report["notes"])


def test_rescore_catches_a_tampered_mask_and_a_tampered_verdict(run, tmp_path, capsys):
    env = json.loads((run / "envelope.json").read_text())
    np.save(run / f"{TASK}.A" / "arrays" / f"{TIDS[0]}.fail-claimant.npy", np.zeros(N // 8, np.uint8))
    env["verdicts"][TASK]["significant_record"] = False
    (tmp_path / "env.json").write_text(json.dumps(env))
    assert evaluate.main(["rescore", "--archive", str(run), "--envelope", str(tmp_path / "env.json")]) == 1
    problems = json.loads(capsys.readouterr().out)["problems"]
    assert any("fail-claimant.npy does not match its hash" in p for p in problems)
    assert any("rescored verdicts differ" in p for p in problems)


def rehash(env):
    body = {k: v for k, v in env.items() if k != "envelope_sha256"}
    env["envelope_sha256"] = evaluate.sha256_bytes(json.dumps(body, sort_keys=True, separators=(",", ":")).encode())
    return env


def rescore(run, tmp_path, capsys, env=None, record=None, archive_path=None):
    if record is None:
        record = env if env is not None else json.loads((run / "envelope.json").read_text())
    (tmp_path / "env.json").write_text(json.dumps(record))
    code = evaluate.main(["rescore", "--archive", str(archive_path or run), "--envelope", str(tmp_path / "env.json")])
    return code, json.loads(capsys.readouterr().out)


def edit(run, job, fn):
    p = run / job / "result.json"
    r = json.loads(p.read_text())
    fn(r)
    p.write_text(json.dumps(r))


def test_rescore_refuses_a_changed_field_outside_the_verdicts(run, tmp_path, capsys):
    env = json.loads((run / "envelope.json").read_text())
    env["tasks"][TASK]["claimant"]["pooled"]["failures"] += 1  # the verdicts and validity are unchanged
    code, report = rescore(run, tmp_path, capsys, env=rehash(env))
    assert code == 1 and "the rescored tasks differs from the published envelope" in report["problems"]


def test_rescore_refuses_an_envelope_that_does_not_match_its_own_hash(run, tmp_path, capsys):
    env = json.loads((run / "envelope.json").read_text())
    env["envelope_sha256"] = "0" * 64
    code, report = rescore(run, tmp_path, capsys, env=env)
    assert code == 1 and "the published envelope does not match its own envelope_sha256" in report["problems"]


def test_a_changed_suite_is_a_note_not_a_problem(run, tmp_path, capsys):
    env = json.loads((run / "envelope.json").read_text())
    env["task_version"] = "0.2.0-draft"  # judged by the same rules; under v0.1 it would have been by other ones
    code, report = rescore(run, tmp_path, capsys, env=rehash(env))
    assert code == 0 and report["problems"] == []
    assert any(n.startswith("task_version differs") for n in report["notes"])


def test_rescore_checks_the_archive_file_against_the_board_record(run, tmp_path, capsys):
    archive(run, tmp_path / "a.tar.gz", capsys)
    env = json.loads((run / "envelope.json").read_text())
    record = {"submission_id": "t", "arrays_archive": {"url": "u", "sha256": "0" * 64}, "envelope": env}
    code, report = rescore(run, tmp_path, capsys, record=record, archive_path=tmp_path / "a.tar.gz")
    assert code == 1 and any("does not match the archive SHA-256" in p for p in report["problems"])


def test_rescore_recounts_pooled_failures(run, tmp_path, capsys):
    edit(run, f"{TASK}.A", lambda r: r["decoders"]["claimant"]["pooled"].update(failures=0))
    code, report = rescore(run, tmp_path, capsys)
    assert code == 1 and any("claimant's pooled counts differ" in p for p in report["problems"])


def test_rescore_recounts_a_single_jobs_paired_counts(run, tmp_path, capsys):
    edit(run, f"{TASK}.A", lambda r: r["paired"].update(wins=0))
    code, report = rescore(run, tmp_path, capsys)
    assert code == 1 and f"{TASK}.A: its paired counts differ from its masks" in report["problems"]


def test_a_separate_job_must_decode_the_same_inputs(run, tmp_path, capsys):
    import shutil
    shutil.copytree(run / f"{TASK}.A", run / f"{TASK}.A-leader")
    edit(run, f"{TASK}.A-leader", lambda r: (r.update(leader_only=True),
                                              r["arrays"][TIDS[0]].update(dets_sha256="0" * 64)))
    with pytest.raises(ValueError, match="decoded other inputs"):
        evaluate.load_results(run, "A")
    problems = evaluate._check_archive(run)
    assert f"{TASK}.A-leader: decoded other inputs than {TASK}.A" in problems


def test_a_missing_array_is_a_problem_not_a_crash(run, tmp_path, capsys):
    (run / f"{TASK}.B" / "arrays" / f"{TIDS[1]}.fail-leader.npy").unlink()
    code, report = rescore(run, tmp_path, capsys)
    assert code == 1 and f"{TASK}.B/arrays/{TIDS[1]}.fail-leader.npy is missing" in report["problems"]


def test_publish_links_the_archive(tmp_path, monkeypatch):
    b = tmp_path / "board"
    b.mkdir()
    (b / "leaders.json").write_text(initial_leaders.text())
    monkeypatch.setattr(official, "BOARD", b)
    (tmp_path / "plan.json").write_text(json.dumps({"submission_id": "t", "decoder": "d:x", "authors": ["@a"],
                                                    "training_regime": "general", "baseline": False, "claims": [],
                                                    "submission_commit": "ab" * 20,
                                                    "submission_tree_sha256": "cd" * 32}))
    (tmp_path / "env.json").write_text(json.dumps({"verdicts": {}}))
    official.main(["publish", "--envelope", str(tmp_path / "env.json"), "--plan", str(tmp_path / "plan.json"),
                   "--run-url", "https://example.org/run", "--archive-url", "https://example.org/a.tar.gz",
                   "--archive-sha256", "ef" * 32])
    rec = json.loads((b / "results" / "t.json").read_text())
    assert rec["arrays_archive"] == {"url": "https://example.org/a.tar.gz", "sha256": "ef" * 32}
    assert rec["submission_commit"] == "ab" * 20  # the archive link sits beside the binding, not instead of it


def test_rescore_accepts_an_envelope_published_before_protocol_reruns(run, tmp_path, capsys):
    # Every envelope on the board before protocol reruns were recorded (the baselines included) has neither
    # field, and no evidence levels either: rescore leaves them out of the comparison, with notes.
    env = json.loads((run / "envelope.json").read_text())
    assert env["protocol_reruns"] == [] and env["fresh_seed_pair_tasks"] == []
    del env["protocol_reruns"], env["fresh_seed_pair_tasks"]
    for t in env["tasks"].values():
        del t["evidence_level"]
    code, report = rescore(run, tmp_path, capsys, record={"submission_id": "t", "envelope": rehash(env)})
    assert code == 0 and report["problems"] == [] and report["envelope_sha256_matches"] is True
    assert any("predates the record of protocol reruns" in n and "protocol_reruns and fresh_seed_pair_tasks" in n
               for n in report["notes"])


def test_rescore_run_n_checks_a_fresh_seed_pair_run_against_its_own_archive(run, tmp_path, capsys):
    out = archive(run, tmp_path / "a2.tar.gz", capsys)
    env = json.loads((run / "envelope.json").read_text())
    first = rehash(dict(env, label="the first run, with another archive"))
    record = {"submission_id": "t", "arrays_archive": {"url": "u1", "sha256": "0" * 64}, "envelope": first,
              "fresh_seed_pair_runs": [{"run_url": "u", "arrays_archive": {"url": "u2", "sha256": out["sha256"]},
                                        "envelope": env}]}
    (tmp_path / "rec.json").write_text(json.dumps(record))
    argv = ["rescore", "--archive", str(tmp_path / "a2.tar.gz"), "--envelope", str(tmp_path / "rec.json")]
    # The default, --run 0, is the first run: its archive digest is not this one.
    assert evaluate.main(argv) == 1
    assert any("does not match the archive SHA-256" in p for p in json.loads(capsys.readouterr().out)["problems"])
    assert evaluate.main(argv + ["--run", "1"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["problems"] == [] and report["envelope_sha256_matches"] is True
    with pytest.raises(SystemExit, match="holds 1 fresh-seed-pair run"):
        evaluate.main(argv + ["--run", "2"])


def worse_in_z(run, version, monkeypatch):
    """Publish the run under a suite version, after making the claimant worse than the leader in Z alone."""
    for stage in ("A", "B"):
        d = run / f"{TASK}.{stage}"
        r = json.loads((d / "result.json").read_text())
        leader = np.unpackbits(np.load(d / "arrays" / f"{TIDS[1]}.fail-leader.npy"), bitorder="little")[:N].astype(bool)
        m = leader.copy()
        m[np.flatnonzero(~leader)[:60]] = True  # about 12% more failures than the leader's 500
        packed = np.packbits(m, bitorder="little")
        np.save(d / "arrays" / f"{TIDS[1]}.fail-claimant.npy", packed)
        cl = r["decoders"]["claimant"]
        cl["bases"][TIDS[1]] = {"failures": int(m.sum()), "shots": N, "mask_sha256": evaluate.sha_array(packed)}
        cl["pooled"]["failures"] = sum(b["failures"] for b in cl["bases"].values())
        r["paired"] = evaluate._paired(d, d, r, "leader")
        (d / "result.json").write_text(json.dumps(r))
    s = dict(evaluate.suite(), version=version)
    monkeypatch.setattr(evaluate, "suite", lambda: s)
    evaluate.main(["adjudicate", "--claim", str(run.parent / "plan.json"), "--results", str(run), "--stage", "final",
                   "--checks", str(run / "checks.json"), "--out", str(run)])
    return json.loads((run / "envelope.json").read_text())


@pytest.mark.parametrize("published, now, record", [
    ("0.1.0", "0.2.0", True), ("0.2.0", "0.2.0", False), ("0.2.0", "0.3.0", False),
])
def test_a_result_is_rescored_under_the_rules_it_was_published_under(run, tmp_path, capsys, monkeypatch, published,
                                                                     now, record):
    env = worse_in_z(run, published, monkeypatch)
    assert env["verdicts"][TASK]["significant_record"] is record
    s = dict(evaluate.suite(), version=now)
    monkeypatch.setattr(evaluate, "suite", lambda: s)
    capsys.readouterr()
    code, report = rescore(run, tmp_path, capsys, env=env)
    assert code == 0 and report["problems"] == [] and report["verdicts"] == {TASK: record, **{
        t: False for t in report["verdicts"] if t != TASK}}
