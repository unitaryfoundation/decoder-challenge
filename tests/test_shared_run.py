"""Several baselines decoded in one official run, on one set of shots, from suite version 0.2 (#259)."""

import json
import os
import pathlib
import re
import shutil
import subprocess
import sys

import numpy as np
import pytest

import check_result_bindings as bindings
from test_official import SHA, board, candidate, edit, official, redeclare  # noqa: F401
from test_official_workflow import WF, needs_jq, run_block
from test_own_record import make_baselines, set_version
from test_site import build
import evaluate

ROOT = pathlib.Path(__file__).resolve().parent.parent
SHARED = (ROOT / ".github" / "workflows" / "official-baselines.yml").read_text()
RELAY, BPLSD, BPOSD, EBP = (f"baseline-{n}" for n in ("relaybp", "bplsd0", "bposd0", "ebpmatching"))
HOLDERS = {RELAY: "relaybp", EBP: "ebp_pymatching"}
QLDPC = [f"qldpc-memory.{c}" for c in ("72-12-6", "56-6-7", "48-4-7")]
SURFACE = "surface-memory.49-1-7"
COMMIT = "c" * 40


def extract(tmp, sids):
    """The candidates, with the record holders' decoder.py as freeze/make_baselines.py writes it today,
    declaring the suite version in force."""
    for sid in sids:
        d = tmp / "candidate" / "submissions" / sid
        shutil.copytree(ROOT / "submissions" / sid, d, dirs_exist_ok=True)
        redeclare(d, official.suite_version())
        if sid in HOLDERS:
            source = make_baselines.decoder_source(HOLDERS[sid], 30)
            (d / "decoder.py").write_text(source)
            edit(tmp / "candidate", sid=sid, artifact={"kind": "python-module", "path": "decoder.py",
                                                       "sha256": official.hashlib.sha256(source.encode()).hexdigest()})
    return tmp / "candidate"


def run(capsys, *argv):
    capsys.readouterr()
    official.main([str(a) for a in argv])
    return json.loads(capsys.readouterr().out)


def plan_shared(tmp, capsys, sids):
    entries = " ".join(f"{n}:{SHA}:{sid}" for n, sid in enumerate(sids, 1))
    return run(capsys, "shared", "--candidates", extract(tmp, sids), "--entries", entries)


def prepare(tmp, capsys, entry):
    """(plan, stage-a's jobs, leader-a's jobs) of one entry of the run, as official.yml's prepare gets them."""
    plan = tmp / f"plan-{entry['submission_id']}.json"
    matrix = run(capsys, "prepare", "--candidate", tmp / "candidate", "--id", entry["submission_id"], "--commit",
                 entry["commit_sha"], "--out", plan, "--shared", entry["records"])["include"]
    return plan, matrix, run(capsys, "leader", "--plan", plan)["include"]


# ---------------------------------------------------------------- the plan


@pytest.mark.parametrize("sids", [(RELAY, BPLSD, BPOSD, EBP), (BPOSD, BPLSD, RELAY), (BPLSD, BPOSD)])
def test_only_the_baseline_that_holds_a_record_decodes_it(tmp_path, board, capsys, sids):  # noqa: F811
    set_version("0.2.0")
    shared = plan_shared(tmp_path, capsys, sids)
    assert [e["submission_id"] for e in shared["include"]] == list(sids) and set(shared["tasks"]) == {*QLDPC, SURFACE}
    own = {}
    for entry in shared["include"]:
        sid, (plan, matrix, leader) = entry["submission_id"], prepare(tmp_path, capsys, entry)
        plan = json.loads(plan.read_text())
        expected = sum(16 if t in plan.get("own_records", []) else 4 for t in plan["tasks"])
        assert len(matrix) == expected <= 256 and leader == []
        assert len({(j["task"], j["shard"]) for j in matrix}) == len(matrix)
        own.update({t: sid for t in plan.get("own_records", [])})
        # The result with the record's row is named exactly when the holder takes part and is another entry.
        holders = {t: EBP if t == SURFACE else RELAY for t in plan["tasks"]}
        assert plan["shared_run"]["records"] == {t: {"id": h, "result": h} for t, h in holders.items() if h in sids and h != sid}
    assert own == {**({t: RELAY for t in QLDPC} if RELAY in sids else {}), **({SURFACE: EBP} if EBP in sids else {})}


def test_a_record_holder_whose_code_changed_does_not_stand_for_the_record(tmp_path, board, capsys):  # noqa: F811
    set_version("0.2.0")
    extract(tmp_path, [RELAY, BPLSD])
    d = tmp_path / "candidate" / "submissions" / RELAY / "decoder.py"
    d.write_text(d.read_text() + "# changed\n")
    digest = official.hashlib.sha256(d.read_bytes()).hexdigest()
    edit(tmp_path / "candidate", sid=RELAY, artifact={"kind": "python-module", "path": "decoder.py", "sha256": digest})
    shared = run(capsys, "shared", "--candidates", tmp_path / "candidate", "--entries", f"1:{SHA}:{RELAY} 2:{SHA}:{BPLSD}")
    assert [json.loads(e["records"]) for e in shared["include"]] == [{}, {}]
    plan, _, leader = prepare(tmp_path, capsys, shared["include"][0])
    assert "own_records" not in json.loads(plan.read_text()) and leader == []


@pytest.mark.parametrize("why, match", [
    ("0.1", "starts with suite version 0.2"), ("no baseline", "is not a baseline"), ("claim", "a run of its own"),
    ("twice", "listed twice"), ("short sha", "--entries must be"), ("empty", "--entries must be")])
def test_a_shared_run_takes_baselines_without_claims_only(tmp_path, board, capsys, why, match):  # noqa: F811
    set_version("0.1.0" if why == "0.1" else "0.2.0")
    c = candidate(tmp_path, [QLDPC[0]] if why == "claim" else [])
    if why != "no baseline":
        edit(c, baseline=True)
    entry = f"1:{SHA[:-1] if why == 'short sha' else SHA}:my-decoder"
    entries = {"twice": f"{entry} {entry}", "empty": " "}.get(why, entry)
    with pytest.raises(SystemExit, match=match):
        official.main(["shared", "--candidates", str(c), "--entries", entries])
    if why in ("0.1", "no baseline", "claim"):  # and the entry's own prepare refuses it again
        with pytest.raises(SystemExit, match=match):
            official.main(["prepare", "--candidate", str(c), "--id", "my-decoder", "--commit", SHA, "--shared", "{}",
                           "--out", str(tmp_path / "plan.json")])
        assert not (tmp_path / "plan.json").exists()


@pytest.mark.parametrize("records", [{SURFACE: {"id": EBP, "result": EBP}}, {QLDPC[0]: {"id": RELAY, "result": "my-decoder"}}])
def test_prepare_refuses_records_that_cannot_be_the_entrys(tmp_path, board, records):  # noqa: F811
    set_version("0.2.0")
    c = candidate(tmp_path, [])
    edit(c, baseline=True)
    with pytest.raises(SystemExit, match="--shared names a task"):
        official.main(["prepare", "--candidate", str(c), "--id", "my-decoder", "--commit", SHA, "--out",
                       str(tmp_path / "plan.json"), "--shared", json.dumps(records)])


# ---------------------------------------------------------------- the whole run, with mocked decodes


@pytest.fixture
def world(tmp_path, board, monkeypatch):  # noqa: F811
    """A suite of 3 shards at 0.2, and an evaluator that decodes with no container."""
    set_version("0.2.0")
    s = json.loads(official.SUITE.read_text())
    s.update(shards=3, shots_per_basis={t: 400 for t in (*QLDPC, SURFACE)})
    official.SUITE.write_text(json.dumps(s))
    env = {"cpu_model": "x", "evaluator_commit": COMMIT, "image_digest": None}

    def sample(tid, shots, seed):
        rng = np.random.default_rng(seed)
        dets = rng.integers(0, 256, (shots, 6), np.uint8)
        return dets, (dets[:, :1] > 127).astype(np.uint8), 1

    def decode(run_, entry, tids, dets, cap):
        # Wrong on more shots for some decoders than others, and the same on the same shots.
        bad = 40 + len(entry["id"])
        preds = {t.split("-")[-2]: (dets[t][:, :1] > 127) ^ (dets[t][:, 1:2] < bad) for t in tids}
        return {"status": "exited", "preds": preds, "error": None, "wall_seconds": 10.0, "peak_memory_bytes": 1}
    def leader_for(task, regime):  # from the records the plan reads, as in a run, where both read one checkout
        entry = json.loads((board / "leaders.json").read_text())["leaders"][f"{task}|initial"]
        return {"submission": str(ROOT / entry["submission"]), "decoder": entry["decoder"], "id": entry["id"]}
    for name, value in {"leader_for": leader_for, "suite": lambda: s, "check_manifest": lambda: None, "evaluator_commit": lambda: COMMIT,
                        "environment": lambda image: dict(env), "sample": sample, "decode_entry": decode,
                        "calibrate_cap": lambda *a: (1000.0, {"wall_seconds": 1.0}),
                        "time_single_shots": lambda *a: {}, "model_text": lambda tid: "error(0.1) D0 L0\n",
                        "redecode": lambda *a: {"passed": True}}.items():
        monkeypatch.setattr(evaluate, name, value)
    monkeypatch.setattr(official.held_out, "in_force", lambda v: False)  # those jobs are the same in any run
    return tmp_path


def evaluator(*argv):
    assert evaluate.main([str(a) for a in argv]) == 0


def draw(tmp, tasks):
    evaluator("draw", "--tasks", *tasks, "--out", tmp / "shots", "--seeds", tmp / "seeds.json")


def decode_jobs(tmp, capsys, entry, lost=()):
    """Every decode of one baseline, as official.yml's stage-a, leader-a and decide-a run them."""
    sid, (plan, matrix, leader) = entry["submission_id"], prepare(tmp, capsys, entry)
    res = tmp / "results" / sid
    for mode, jobs in (("--claimant-only", matrix), ("--leader-only", leader)):
        for j in jobs:
            unit = evaluate.unit_name(j["task"], "A", j["shard"])
            source = ("--shared-inputs", tmp / "shots" / unit) if mode == "--claimant-only" else ("--inputs-from", res / unit)
            if unit not in lost:
                evaluator("task", "--submission", tmp / "candidate" / "submissions" / sid, "--submission-id", sid,
                          "--decoder", "decoder:decoder", "--regime", "general", "--task", j["task"], "--stage", "A",
                          "--shard", j["shard"], *source, mode, "--image", "img", "--out", res)
    (res / "checks.json").write_text(json.dumps({"passed": True, "environment": evaluate.environment("img")}))
    if not lost:
        evaluator("adjudicate", "--claim", plan, "--results", res, "--stage", "A", "--out", res)


def publish(tmp, capsys, sid):
    """final and publish of one baseline."""
    res, plan, tar = tmp / "results" / sid, tmp / f"plan-{sid}.json", tmp / f"{sid}.tar.gz"
    shutil.copy(tmp / "seeds.json", res / "seeds.json")
    evaluator("adjudicate", "--claim", plan, "--results", res, "--stage", "final", "--checks", res / "checks.json",
              "--out", res)
    digest = run(capsys, "archive", "--results", res, "--out", tar, "--commit", COMMIT)["sha256"]
    run(capsys, "publish", "--envelope", res / "envelope.json", "--plan", plan, "--run-url", "https://example.org/r/9",
        "--archive-url", "https://example.org/a", "--archive-sha256", digest)
    rec = tmp / "board" / "results" / f"{sid}.json"
    capsys.readouterr()
    assert evaluate.main(["rescore", "--archive", str(tar), "--envelope", str(rec)]) == 0
    assert json.loads(capsys.readouterr().out)["envelope_sha256_matches"]
    return json.loads(rec.read_text())


def ready(tmp, capsys, shared, names, branches=()):
    for name, lines in (("artifacts", names), ("branches", branches)):
        (tmp / name).write_text("\n".join(lines))
    (tmp / "shared.json").write_text(json.dumps(shared))
    found = run(capsys, "shared-ready", "--plan", tmp / "shared.json", "--artifacts", tmp / "artifacts",
                "--branches", tmp / "branches", "--run-id", 9)
    return [e["submission_id"] for e in found["include"]]


def hashes(rec, task):
    return [s["arrays"] for s in rec["envelope"]["tasks"][task]["stage_a"]["shards"]]


def entry_text(tmp, sid):
    return (tmp / "out" / "entries" / f"{sid}.html").read_text()


def page(tmp, sid):
    (tmp / "suite").mkdir(exist_ok=True)
    shutil.copy(official.SUITE, tmp / "suite" / "suite.json")
    build.build(tmp / "out", root=tmp)
    return re.findall(r"<dt>Reigning record, same shots</dt><dd>(.*?)</dd>", entry_text(tmp, sid))


def test_the_whole_run_with_one_baseline_that_fails(world, capsys):
    tmp = world
    shared = plan_shared(tmp, capsys, [BPLSD, BPOSD, RELAY])  # nobody here holds the surface record
    draw(tmp, shared["tasks"])
    seeds = [str(s) for unit in json.loads((tmp / "seeds.json").read_text()).values() for s in unit.values()]
    assert len(set(seeds)) == 4 * 3 * 2
    for entry in shared["include"]:
        lost = [f"{QLDPC[0]}.A.s01"] if entry["submission_id"] == BPOSD else ()
        decode_jobs(tmp, capsys, entry, lost)
    # No artifact of the decodes, or of the draw, holds a seed.
    text = "".join(p.read_text() for d in ("shots", "results") for p in (tmp / d).rglob("*.json"))
    assert not any(s in text for s in seeds)
    names = [f"{s}.results-decide-a-0" for s in (BPLSD, RELAY)] + [f"{BPOSD}.results-stage-a-0", "shots"]
    assert ready(tmp, capsys, shared, names) == [BPLSD, RELAY]
    a = publish(tmp, capsys, BPLSD)
    assert "is not on the board" in page(tmp, BPLSD)[0]  # the record's row is in a result still to come
    b = publish(tmp, capsys, RELAY)
    for t in QLDPC:
        assert hashes(a, t) == hashes(b, t) and len({json.dumps(h) for h in hashes(a, t)}) == 3
        assert a["envelope"]["tasks"][t]["leader"] is None
        assert b["envelope"]["tasks"][t]["leader"]["same_decode_as"] == "claimant"
    assert a["envelope"]["tasks"][SURFACE]["leader"] is None  # its holder takes no part, so nothing decodes it
    assert a["envelope"]["tasks"][SURFACE]["leader_not_decoded"] == EBP
    assert a["valid"] and b["valid"]
    published = a["envelope"]["tasks"][SURFACE]["stage_a"]
    assert published["shared_inputs"]["evaluator_commit"] == COMMIT
    assert all(s["sealed"]["seeds"] and str(v) in seeds for s in published["shards"] for v in s["sealed"]["seeds"].values())
    assert len(page(tmp, BPLSD)) == 3 and "Reigning record, other shots" in entry_text(tmp, BPLSD)
    rows = page(tmp, BPLSD)
    record = b["envelope"]["tasks"][sorted(QLDPC)[0]]["claimant"]["pooled"]
    assert f"{record['failures']:,} / {record['shots']:,}" in rows[0] and RELAY in rows[0]
    # The failed jobs are rerun: only the baseline that failed is left to publish, on the same shots.
    decode_jobs(tmp, capsys, shared["include"][1])
    names.append(f"{BPOSD}.results-decide-a-0")
    done = [f"results/{s}-9" for s in (BPLSD, RELAY)]
    assert ready(tmp, capsys, shared, names, done) == [BPOSD]
    c = publish(tmp, capsys, BPOSD)
    assert all(hashes(c, t) == hashes(a, t) for t in (*QLDPC, SURFACE))
    assert set(c["envelope"]["claim"]["shared_run"]["records"]) == set(QLDPC) and len(page(tmp, BPOSD)) == 3
    for sid in (BPLSD, BPOSD, RELAY):
        shutil.copytree(tmp / "candidate" / "submissions" / sid, tmp / "submissions" / sid)
    assert bindings.problems(str(tmp)) == []


def test_the_record_row_is_left_out_when_the_other_result_is_on_other_shots(world, capsys):
    tmp = world
    shared = plan_shared(tmp, capsys, [BPLSD, RELAY])
    draw(tmp, shared["tasks"])
    for entry in shared["include"]:
        decode_jobs(tmp, capsys, entry)
        publish(tmp, capsys, entry["submission_id"])
    assert RELAY in page(tmp, BPLSD)[0] and "is not on the board" not in page(tmp, BPLSD)[0]
    p = tmp / "board" / "results" / f"{RELAY}.json"
    rec = json.loads(p.read_text())
    for t in rec["envelope"]["tasks"].values():
        t["stage_a"]["shards"][1]["arrays"] = {"other": {}}
    p.write_text(json.dumps(rec))
    assert "is not on the board" in page(tmp, BPLSD)[0]


def test_final_stops_without_the_seeds(world, capsys):
    shared = plan_shared(world, capsys, [EBP])
    draw(world, shared["tasks"])
    decode_jobs(world, capsys, shared["include"][0])
    (world / "seeds.json").write_text("{}")
    with pytest.raises(SystemExit, match="does not give the seeds"):
        publish(world, capsys, EBP)


@pytest.mark.parametrize("change, match", [
    ("arrays", "do not match their recorded hashes"), ("commit", "drawn at another commit"),
    ("shots", "this decode needs"), ("shard", "--shared-inputs holds shard 1"), ("stage", "for a baseline's own first decode"),
    ("0.1", "for a baseline's own first decode")])
def test_a_decode_refuses_shots_that_are_not_the_runs(world, monkeypatch, capsys, change, match):
    draw(world, [SURFACE])
    unit = world / "shots" / f"{SURFACE}.A"
    rec = json.loads((unit / "result.json").read_text())
    if change == "arrays":
        f = next(unit.glob("arrays/*.obs.npy"))
        np.save(f, 1 - np.load(f))
    elif change == "0.1":
        monkeypatch.setitem(evaluate.suite(), "version", "0.1.0")
    rec.update({"shots": {"shots_per_basis": 399}, "shard": {"shard": 1}}.get(change, {}))
    if change == "commit":
        rec["environment"]["evaluator_commit"] = "d" * 40
    (unit / "result.json").write_text(json.dumps(rec))
    with pytest.raises(SystemExit, match=match):
        evaluator("task", "--submission", world, "--decoder", "d:d", "--regime", "general", "--task", SURFACE, "--stage",
                  "B" if change == "stage" else "A", "--shared-inputs", unit, "--claimant-only", "--image", "img",
                  "--out", world / "out")


def test_draw_needs_suite_version_0_2_and_prints_no_seed(world, monkeypatch, capsys):
    draw(world, [SURFACE])
    out = capsys.readouterr()
    assert not any(str(s) in out.out + out.err for u in json.loads((world / "seeds.json").read_text()).values()
                   for s in u.values())
    monkeypatch.setitem(evaluate.suite(), "version", "0.1.0")
    with pytest.raises(SystemExit, match="start with suite version 0.2"):
        draw(world, [SURFACE])


# ---------------------------------------------------------------- the workflow


def job(name):
    return re.search(rf"^  {name}:\n(.*?)(?=^  [a-z]+:\n|\Z)", SHARED.split("\njobs:\n", 1)[1], re.M | re.S)[1]


def test_nothing_is_published_before_every_decode_has_ended():
    assert "needs: [plan, shots, decode]" in job("ready") and "needs: [plan, shots, ready]" in job("publish")
    assert "!cancelled()" in job("ready") and "needs.decode.result == 'success'" not in job("ready")  # one failure holds no other
    assert "fail-fast: false" in job("decode") and "max-parallel: 1\n" in job("decode")
    assert "shared: decode" in job("decode") and "shared: publish" in job("publish")
    # The seeds reach the call that publishes, and nothing before it.
    assert SHARED.count("needs.shots.outputs.sealed }}") == 1 and "sealed: ${{ needs.shots.outputs.sealed }}" in job("publish")
    assert "path: shots/\n" in job("shots") and '--seeds "$RUNNER_TEMP/seeds.json"' in job("shots")
    assert "\n  group: official\n" in SHARED


def test_no_baseline_reads_another_ones_artifacts():
    # GitHub keeps one list of artifacts for the whole run. An id holds no dot, so "<id>." is never a prefix of another.
    names = re.findall(r"^ +(?:name|pattern): (\S*(?:\$\{\{[^}]*\}\}\S*)*(?:results-|candidate|shots)\S*.*)$", WF, re.M)
    assert names.count("shots") == 1
    assert len(names) > 10 and all(n.startswith("${{ env.MINE }}") for n in names if n != "shots")
    assert "MINE: ${{ inputs.shared && format('{0}.', inputs.submission_id) || '' }}\n" in WF
    assert not official.SUBMISSION_ID_RE.fullmatch("a.b")


def bash(script, cwd, **env):
    return subprocess.run(["bash", "-e", "-o", "pipefail", "-c", script], cwd=cwd, capture_output=True, text=True,
                          env={**os.environ, "GITHUB_OUTPUT": str(cwd / "output"), "RUNNER_TEMP": str(cwd), **env})


def fake(tmp, name, body):
    (tmp / "bin").mkdir(exist_ok=True)
    (tmp / "bin" / name).write_text(f"#!/bin/bash\n{body}\n")
    (tmp / "bin" / name).chmod(0o755)
    return {"PATH": f"{tmp / 'bin'}:{os.environ['PATH']}"}


def test_the_draw_step_gives_the_seeds_as_an_output_only_and_stops_under_debug_logging(tmp_path):
    script = run_block(SHARED, "- name: draw the shots")
    env = fake(tmp_path, "python", f'if [ "$1" = -c ]; then exec "{sys.executable}" "$@"; fi\necho "$*" >> calls\n'
                                   'printf \'{"u":{"t":123}}\' > "${@: -1}"')
    env["SHARED"] = json.dumps({"tasks": ["a.b", "c.d"], "include": []})
    p = bash(script, tmp_path, **env, RUNNER_DEBUG="1")
    assert p.returncode == 1 and "debug logging" in p.stdout and not (tmp_path / "calls").exists()
    p = bash(script, tmp_path, **env, RUNNER_DEBUG="")
    assert p.returncode == 0 and "123" not in p.stdout + p.stderr
    assert "--tasks a.b c.d --out shots" in (tmp_path / "calls").read_text()
    assert (tmp_path / "output").read_text() == 'sealed={"u":{"t":123}}\n'


@pytest.mark.parametrize("entry, why", [
    ("7:{sha}:e", None), ("7:{sha}:e 8:{sha}:e;id", "not <pull request>"), ("7:" + "0" * 40 + ":e", "the head of pull request 7 is"),
    ("*", "not <pull request>")])
def test_the_plan_step_takes_only_the_head_commit_of_well_formed_entries(tmp_path, entry, why):
    def git(*args):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=tmp_path, check=True,
                              capture_output=True, text=True).stdout.strip()
    git("init", "-q")
    (tmp_path / "submissions" / "e").mkdir(parents=True)
    (tmp_path / "submissions" / "e" / "submission.json").write_text("{}")
    git("add", "submissions")
    git("commit", "-qm", "e")
    sha = git("rev-parse", "HEAD")
    git("update-ref", "refs/pull/7/head", sha)
    git("remote", "add", "origin", str(tmp_path))
    fake(tmp_path, "gh", f"echo {sha}")
    env = fake(tmp_path, "python3", 'echo "{\\"args\\": \\"$*\\"}"')
    p = bash(run_block(SHARED, "- name: extract the baselines and plan the run"), tmp_path, **env,
             ENTRIES=entry.format(sha=sha), GITHUB_REPOSITORY="o/r")
    assert (p.returncode == 0) == (why is None), p.stdout + p.stderr
    if why:
        assert why in p.stdout and not (tmp_path / "output").exists()
    else:
        assert (tmp_path / "candidates" / "submissions" / "e" / "submission.json").exists()
        assert (tmp_path / "output").read_text().startswith('shared={"args"')


@needs_jq
def test_the_ready_step_reads_the_runs_artifacts_and_this_repositorys_branches(tmp_path):
    prs = [{"headRefName": "results/a-9", "isCrossRepository": True}, {"headRefName": "results/b-9", "isCrossRepository": False}]
    arts = {"artifacts": [{"name": f"{s}.results-decide-a-0"} for s in "ab"]}
    env = fake(tmp_path, "gh", f"""case "$1" in api) d='{json.dumps(arts)}' ;; pr) d='{json.dumps(prs)}' ;; esac
while [ "$1" != --jq ]; do shift; done
printf '%s' "$d" | jq -r "$2\"""")
    (tmp_path / "evaluator").symlink_to(ROOT / "evaluator")
    shared = {"include": [{"submission_id": s} for s in "abc"], "tasks": []}
    p = bash(run_block(SHARED, "- id: m"), tmp_path, **env, SHARED=json.dumps(shared), GITHUB_RUN_ID="9",
             GITHUB_REPOSITORY="o/r")
    assert p.returncode == 0, p.stderr
    assert (tmp_path / "output").read_text() == 'matrix={"include": [{"submission_id": "a"}]}\n'
    assert "::warning::c is not published" in p.stderr


@pytest.mark.parametrize("name, shared", [("stage-a", "decode"), ("stage-a", ""), ("final", "publish"), ("final", ""), ("x", "")])
def test_official_ymls_evaluate_step_in_a_shared_run_and_in_any_other(tmp_path, name, shared):
    for d in ("candidate", "results"):
        (tmp_path / d).mkdir()
    (tmp_path / "candidate" / "plan.json").write_text(json.dumps(
        {"decoder": "d:d", "training_regime": "general", "tasks": ["T"]}))
    env = fake(tmp_path, "python", f'if [ "$1" = -c ]; then exec "{sys.executable}" "$@"; fi\necho "$*" >> calls')
    if name == "final":  # what adjudicate writes: here, with extras to publish in a shared run only
        (tmp_path / "out").mkdir()
        (tmp_path / "out" / "envelope.json").write_text(json.dumps({"extras": {"held_out": ["c"]}} if shared else {}))
    p = bash(run_block(WF, "id: evaluate"), tmp_path, **env, JOB=name, TASK="T", SHARD="3", ROLE="", CODE="", SID="e",
             SHARED=shared, SEALED='{"u":{"t":5}}' if shared == "publish" else "")
    if name == "x":  # an unknown job stops, and does not pass as one with nothing to do
        assert p.returncode == 1 and "no evaluation for job x" in p.stdout
        return
    assert p.returncode == 0, p.stderr
    if name == "final":
        assert (tmp_path / "output").read_text() == f"extras={'true' if shared else 'false'}\n"
    call = (tmp_path / "calls").read_text()
    assert ("--shared-inputs shots/T.A.s03 --claimant-only" in call) == (shared == "decode")
    for d in ("results", "out"):
        assert (tmp_path / d / "seeds.json").exists() == (shared == "publish")
