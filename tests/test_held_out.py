"""The held-out codes: the public pool, the draw, the decode, and their place in the envelope (RULES.md)."""

import importlib.util
import json
import pathlib
import random
import re
import shutil
import sys
import tarfile

import numpy as np
import pytest
import stim

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "evaluator"))
sys.path.insert(0, str(ROOT / "runner"))
import evaluate  # noqa: E402
import held_out  # noqa: E402
import initial_leaders  # noqa: E402
import check_result_bindings  # noqa: E402
import official  # noqa: E402
from test_official import redeclare  # noqa: E402

# By path and under its own name: tests/test_site.py imports site/build.py as `build` in the same process.
_spec = importlib.util.spec_from_file_location("suite_build", ROOT / "suite" / "build.py")
build = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(build)

POOL = json.loads((ROOT / "suite" / "held_out.json").read_text())
PINNED = json.loads((ROOT / "suite" / "HELD_OUT_MANIFEST.json").read_text())
SUITE = json.loads((ROOT / "suite" / "suite.json").read_text())
CODE = "surface-memory.9-1-3"
TIDS = [f"{CODE}-x-p0.01", f"{CODE}-z-p0.01"]


# ---------------------------------------------------------------- the pool

def test_no_code_is_listed_twice():
    names = [held_out.name(e) for e in POOL["codes"]]
    assert len(names) == len(set(names))


def test_the_manifest_pins_exactly_the_pool():
    assert set(PINNED["tasks"]) == {t["id"] for e in POOL["codes"] for t in held_out.tasks(e)}
    assert PINNED["source"] == SUITE["source"]


def test_the_manifest_is_in_the_layout_the_builder_writes():
    assert (ROOT / "suite" / "HELD_OUT_MANIFEST.json").read_text() == build.one_line_per_task(PINNED)


def test_every_code_meets_the_rule_the_pool_states():
    rule = POOL["rule"]
    assert set(POOL["larger"]) == {"qldpc-memory.112-6-8"}  # each with its reason
    for e in POOL["codes"]:
        if held_out.name(e) in POOL["larger"]:
            assert e["starts_from"] == "0.3"
            continue
        n, _, d = (int(x) for x in re.findall(r"\d+", e["code"])[:3])
        (n0, n1), (d0, d1) = rule["n"][e["track"]], rule["d"][e["track"]]
        assert n0 <= n <= n1 and d0 <= d <= d1, e["code"]
        for t in held_out.tasks(e):
            assert PINNED["tasks"][t["id"]]["mechanisms"] <= rule["max_mechanisms"], t["id"]


def test_the_pool_has_more_codes_than_a_run_draws():
    for track, k in POOL["draw"].items():
        assert sum(e["track"] == track for e in POOL["codes"]) >= 3 * k, track
        assert POOL["shots_per_basis"][track] > 0


def test_from_v0_3_each_qldpc_code_has_a_budget_of_its_own():
    qldpc = {held_out.name(e) for e in POOL["codes"] if e["track"] == "qldpc-memory"}
    assert set(POOL["budgets"]) == {"0.3"} and set(POOL["budgets"]["0.3"]) == qldpc
    assert all(100 <= n <= 1000 and n % 50 == 0 for n in POOL["budgets"]["0.3"].values())
    for e in POOL["codes"]:
        track = POOL["shots_per_basis"][e["track"]]
        assert held_out.shots_per_basis(e, "0.2.0", POOL) == track
        assert held_out.shots_per_basis(e, "0.3.0", POOL) == POOL["budgets"]["0.3"].get(held_out.name(e), track)


def test_the_decode_takes_the_budget_of_the_suite_version(tiny, monkeypatch):
    doc = json.loads(held_out.POOL.read_text())
    held_out.POOL.write_text(json.dumps({**doc, "budgets": {"0.3": {CODE: 50}}}))
    live = evaluate.suite()
    for version, shots in (("0.2.0", 200), ("0.3.0", 50)):
        monkeypatch.setattr(evaluate, "suite", lambda version=version: {**live, "version": version})
        assert json.loads((decode(tiny) / "result.json").read_text())["shots_per_basis"] == shots


def test_the_reference_and_the_entry_fit_one_job():
    # official.yml gives the held-out job 350 minutes; the entry's cap follows the reference's wall-clock.
    assert POOL["reference_cap_seconds"] * (1 + evaluate.CAP_MULTIPLIER) <= (350 - 15) * 60


def test_a_held_out_code_declares_its_own_redundancy_to_emlint():
    entry = {"track": "qldpc-memory", "code": "42-7-6", "p": 0.004, "redundancy": {"X": 0, "Z": 2}}
    x, z = (build.lint_settings(t)["context"] for t in held_out.tasks(entry))
    assert (x["expected_redundancy"], z["expected_redundancy"]) == (0, 2)
    assert x["expected_observables"] == 7


# ---------------------------------------------------------------- the draw

@pytest.mark.parametrize("version, scored", [("0.1.0-draft", False), ("0.1.3", False), ("0.2.0-draft", True),
                                             ("0.10.0", True), ("1.0.0", True), (None, False)])
def test_held_out_codes_are_scored_from_v0_2(version, scored):
    assert held_out.in_force(version) is scored


def test_the_draw_takes_distinct_codes_of_the_entrys_tracks_only():
    got = held_out.draw(["qldpc-memory"], "0.3.0", POOL)
    assert len(set(got)) == POOL["draw"]["qldpc-memory"] and all(c.startswith("qldpc-memory.") for c in got)
    both = held_out.draw(["surface-memory", "qldpc-memory"], "0.3.0", POOL)
    assert len(set(both)) == sum(POOL["draw"].values())


@pytest.mark.parametrize("version, later", [("0.2.0", {"qldpc-memory.112-6-8"}), ("0.2.9", {"qldpc-memory.112-6-8"}),
                                            ("0.3.0", set()), ("0.10.0", set()), ("1.0.0", set())])
def test_every_code_can_be_drawn_from_the_version_it_starts_from(version, later):
    rng = random.Random(1)
    seen = {c for _ in range(600) for c in held_out.draw(["qldpc-memory", "surface-memory"], version, POOL, rng)}
    assert seen == {held_out.name(e) for e in POOL["codes"]} - later


def test_a_code_that_became_a_task_is_not_drawn():
    pool = {"draw": {"qldpc-memory": 1}, "codes": [{"track": "qldpc-memory", "code": c} for c in ("72-12-6", "48-8-8")]}
    assert {c for _ in range(50) for c in held_out.draw(["qldpc-memory"], "0.2.0", pool)} == {"qldpc-memory.48-8-8"}


def test_an_unknown_code_is_refused():
    with pytest.raises(SystemExit, match="not in the held-out pool"):
        held_out.entry_of("qldpc-memory.72-12-6")


# ---------------------------------------------------------------- the plan

@pytest.fixture
def board(tmp_path, monkeypatch):
    b = tmp_path / "board"
    (b / "results").mkdir(parents=True)
    (b / "attempts.json").write_text('{"attempts": []}')
    (b / "leaders.json").write_text(initial_leaders.text())
    monkeypatch.setattr(official, "BOARD", b)
    monkeypatch.setattr(official, "SUBMISSIONS", tmp_path / "submissions")
    suite = tmp_path / "suite.json"
    monkeypatch.setattr(official, "SUITE", suite)

    def plan(version, regime):
        suite.write_text(json.dumps({**SUITE, "version": version}))
        cand = tmp_path / f"cand-{version}-{regime}" / "submissions" / "my-decoder"
        shutil.copytree(ROOT / "submissions" / "baseline-bplsd0", cand)
        doc = json.loads((cand / "submission.json").read_text())
        doc.update(submission_id="my-decoder", authors=["@alice"], training_regime=regime)
        doc.pop("baseline")
        (cand / "submission.json").write_text(json.dumps(doc, indent=1, ensure_ascii=False) + "\n")
        redeclare(cand, version)
        out = tmp_path / "plan.json"
        official.main(["prepare", "--candidate", str(cand.parent.parent), "--id", "my-decoder", "--commit", "ab" * 20,
                       "--out", str(out)])
        return out
    return plan


def test_prepare_draws_for_a_general_entry_from_v0_2_only(board, capsys):
    out = board("0.2.0", "general")
    drawn = json.loads(out.read_text())["held_out"]
    assert json.loads(out.read_text())["extras_apart"] is True  # the results follow the verdict
    assert len(drawn) >= POOL["draw"]["qldpc-memory"]
    capsys.readouterr()
    official.main(["held-out", "--plan", str(out)])
    assert json.loads(capsys.readouterr().out) == {"include": [{"code": c} for c in drawn]}
    for version, regime in (("0.2.0", "instance_specific"), ("0.1.0", "general")):
        out = board(version, regime)
        assert "held_out" not in json.loads(out.read_text())
        capsys.readouterr()
        official.main(["held-out", "--plan", str(out)])
        assert json.loads(capsys.readouterr().out) == {"include": []}


# ---------------------------------------------------------------- the decode, the envelope and the re-score

@pytest.fixture
def tiny(tmp_path, monkeypatch):
    """A pool of one distance-3 surface code, built into a scratch directory."""
    tasks = tmp_path / "tasks"
    tasks.mkdir()
    pinned = {}
    for tid, basis in zip(TIDS, "xz"):
        circ = stim.Circuit.generated(f"surface_code:rotated_memory_{basis}", distance=3, rounds=3,
                                      after_clifford_depolarization=0.01)
        dem = circ.detector_error_model(decompose_errors=True)
        (tasks / f"{tid}.stim").write_text(str(circ))
        (tasks / f"{tid}.dem").write_text(str(dem))
        pinned[tid] = {"circuit_sha256": evaluate.sha256_bytes((tasks / f"{tid}.stim").read_bytes()),
                       "dem_sha256": evaluate.sha256_bytes((tasks / f"{tid}.dem").read_bytes()),
                       "observables": dem.num_observables}
    pool, manifest = tmp_path / "held_out.json", tmp_path / "MANIFEST.json"
    pool.write_text(json.dumps({"codes": [{"track": "surface-memory", "code": "9-1-3", "p": 0.01,
                                           "redundancy": {"X": 0, "Z": 0}}], "draw": {"surface-memory": 1},
                                "shots_per_basis": {"surface-memory": 200}, "reference_cap_seconds": 600}))
    manifest.write_text(json.dumps({"tasks": pinned}))
    monkeypatch.setattr(held_out, "POOL", pool)
    monkeypatch.setattr(held_out, "MANIFEST", manifest)
    monkeypatch.setattr(evaluate, "TASKS", tasks)
    return tmp_path


def decode(root, decoder="baselines:bplsd"):
    out = root / "results"
    evaluate.main(["held-out", "--submission", str(ROOT / "baselines"), "--submission-id", "me", "--decoder", decoder,
                   "--code", CODE, "--image", "none", "--draft-seed", "3", "--out", str(out)])
    return out / held_out.unit(CODE)


def adjudicate(root, checks=True, drawn=(CODE,), **more):
    results = root / "results"
    results.mkdir(exist_ok=True)
    (results / "checks.json").write_text(json.dumps({"passed": checks}))
    claim = root / "claim.json"
    claim.write_text(json.dumps({"submission_id": "me", "tasks": [], "claims": [], "training_regime": "general",
                                 "held_out": list(drawn), **more}))
    evaluate.main(["adjudicate", "--claim", str(claim), "--results", str(results), "--stage", "final",
                   "--checks", str(results / "checks.json"), "--out", str(results)])
    return json.loads((results / "envelope.json").read_text())


def test_a_held_out_result_is_reported_archived_and_rescored(tiny, monkeypatch, capsys):
    d = decode(tiny)
    r = json.loads((d / "result.json").read_text())
    own, ref = r["decoders"]["claimant"], r["decoders"]["reference"]
    # The same decoder on the same shots: equal masks, and no shot that only one of the two gets right.
    assert own["pooled"] == ref["pooled"] and own["pooled"]["shots"] == 400
    assert r["paired"] == {"wins": 0, "losses": 0}
    assert own["cap_seconds"] == evaluate.HELD_OUT_MIN_CAP_S  # ten times a second of decoding is less

    env = adjudicate(tiny)
    assert env["held_out"] == {CODE: r}
    # It makes nothing valid and no record.
    assert env["valid"] is False and not any(v["significant_record"] for v in env["verdicts"].values())

    results = tiny / "results"
    capsys.readouterr()
    official.main(["archive", "--results", str(results), "--out", str(tiny / "a.tar.gz")])
    assert json.loads(capsys.readouterr().out)["arrays_checked"] == 8  # two arrays and two masks per basis
    rescore = ["rescore", "--archive", str(tiny / "a.tar.gz"), "--envelope", str(results / "envelope.json")]
    assert evaluate.main(rescore) == 0, capsys.readouterr().out

    # That archive has no error models, as every one before they were kept. One that has them re-scores too.
    monkeypatch.setattr(official, "TASKS", tiny / "tasks")
    (tiny / "tasks" / "MANIFEST.json").write_text('{"tasks": {}}')
    official.main(["models", "--results", str(results), "--out", str(results)])
    official.main(["archive", "--results", str(results), "--out", str(tiny / "a.tar.gz")])
    with tarfile.open(tiny / "a.tar.gz") as tar:
        index = json.load(tar.extractfile("MODELS.json"))
        assert set(index) == {f"models/{t}.dem" for t in TIDS}
        for name, e in index.items():
            assert tar.extractfile(name).read() == (tiny / "tasks" / f"{e['model']}.dem").read_bytes()
            assert e["dem_sha256"] == evaluate.sha256_bytes(tar.extractfile(name).read())
    capsys.readouterr()
    assert evaluate.main(rescore) == 0, capsys.readouterr().out
    model = results / "models" / f"{TIDS[0]}.dem"
    text = model.read_text()
    model.write_text(text + "\n")
    capsys.readouterr()
    assert evaluate.main(["rescore", "--archive", str(results), *rescore[3:]]) == 1
    assert f"is not the pinned error model of {TIDS[0]}" in capsys.readouterr().out
    model.unlink()
    with pytest.raises(SystemExit, match="does not hold exactly the error models"):
        official.main(["archive", "--results", str(results), "--out", str(tiny / "b.tar.gz")])
    capsys.readouterr()
    assert evaluate.main(["rescore", "--archive", str(results), *rescore[3:]]) == 1
    assert "in only one of models/ and MODELS.json" in capsys.readouterr().out
    model.write_text(text)
    (tiny / "tasks" / model.name).write_text(text + "\n")
    with pytest.raises(SystemExit, match="not the pinned bytes"):
        official.main(["models", "--results", str(results), "--out", str(results)])
    (tiny / "tasks" / model.name).write_text(text)

    mask = d / "arrays" / f"{TIDS[0]}.fail-claimant.npy"
    np.save(mask, np.load(mask) ^ 1)
    capsys.readouterr()
    assert evaluate.main(["rescore", "--archive", str(results), "--envelope", str(results / "envelope.json")]) == 1
    assert "does not match its hash" in capsys.readouterr().out


def test_an_entry_that_crashes_is_dnf_and_the_reference_still_counts(tiny):
    sub = tiny / "crash"
    sub.mkdir()
    (sub / "decoder.py").write_text("raise RuntimeError('no')\n")
    out = tiny / "results"
    evaluate.main(["held-out", "--submission", str(sub), "--decoder", "decoder:d", "--code", CODE, "--image", "none",
                   "--draft-seed", "3", "--out", str(out)])
    r = json.loads((out / held_out.unit(CODE) / "result.json").read_text())
    assert r["decoders"]["claimant"]["dnf"] and "pooled" not in r["decoders"]["claimant"] and "paired" not in r
    assert not r["decoders"]["reference"]["dnf"]


def reference_ends(monkeypatch, status):
    real = evaluate.decode_entry

    def fake(run, entry, tids, dets, cap):
        if entry is evaluate.CALIBRATION:
            return {"preds": None, "error": status, "status": status, "wall_seconds": cap, "peak_memory_bytes": None}
        return real(run, entry, tids, dets, cap)
    monkeypatch.setattr(evaluate, "decode_entry", fake)


def test_a_reference_that_times_out_is_dnf_and_does_not_hold_up_the_run(tiny, monkeypatch, capsys):
    reference_ends(monkeypatch, "timeout")
    r = json.loads((decode(tiny) / "result.json").read_text())
    own, ref = r["decoders"]["claimant"], r["decoders"]["reference"]
    assert ref["dnf"] and ref["timed_out"] and not own["dnf"] and "paired" not in r
    assert own["cap_seconds"] == evaluate.CAP_MULTIPLIER * 600  # RULES.md sets this for v0.2
    adjudicate(tiny)
    results = tiny / "results"
    assert evaluate.main(["rescore", "--archive", str(results), "--envelope", str(results / "envelope.json")]) == 0


def test_from_v03_an_entry_gets_an_hour_at_most_once_the_reference_timed_out(tiny, monkeypatch):
    suite = dict(evaluate.suite(), version="0.3.0")
    monkeypatch.setattr(evaluate, "suite", lambda: suite)
    real = evaluate.decode_entry
    reference_ends(monkeypatch, "timeout")
    caps = []
    fake = evaluate.decode_entry
    monkeypatch.setattr(evaluate, "decode_entry", lambda *a: caps.append(a[-1]) or fake(*a))
    decode(tiny)
    assert caps == [600, evaluate.REFERENCE_DNF_CAP_S] and evaluate.REFERENCE_DNF_CAP_S == 3600
    monkeypatch.setattr(evaluate, "decode_entry", real)
    r = json.loads((decode(tiny) / "result.json").read_text())  # a reference that finishes: as before
    assert r["decoders"]["claimant"]["cap_seconds"] == evaluate.HELD_OUT_MIN_CAP_S


def test_a_reference_that_crashes_is_an_evaluator_error(tiny, monkeypatch):
    reference_ends(monkeypatch, "error")
    with pytest.raises(SystemExit, match="the reference decoder failed"):
        decode(tiny)


def test_a_model_that_is_not_the_pinned_one_is_refused(tiny):
    (tiny / "tasks" / f"{TIDS[0]}.dem").write_text("error(0.1) D0 L0\n")
    with pytest.raises(SystemExit, match="not the pinned bytes"):
        decode(tiny)


def test_a_lost_held_out_job_leaves_a_gap_and_failed_checks_need_none(tiny):
    env = adjudicate(tiny)
    assert env["held_out"] == {CODE: {"missing": "its job left no result"}}
    assert "held_out" not in adjudicate(tiny, checks=False)


# ---------------------------------------------------------------- published after the result

COMMIT, TREE = "ab" * 20, "cd" * 32


def publish_extras(root, results, board, archive):
    official.main(["extras", "--envelope", str(root / "results" / "envelope.json"), "--results", str(results),
                   "--run-url", "https://example.org/r", "--archive-url", "https://example.org/a", "--archive-sha256",
                   evaluate.file_sha256(archive) if archive else "0" * 64])
    return board / "extras" / "me.json"


def test_the_result_does_not_wait_for_the_extras_and_they_are_bound_to_it(tiny, monkeypatch, capsys):
    board = tiny / "board"
    (board / "results").mkdir(parents=True)
    (board / "leaders.json").write_text('{"leaders": {}}')
    monkeypatch.setattr(official, "BOARD", board)
    claim = {"extras_apart": True, "submission_commit": COMMIT, "submission_tree_sha256": TREE}
    env = adjudicate(tiny, **claim)
    assert env["extras"] == {"held_out": [CODE]} and "held_out" not in env
    decode(tiny)
    assert adjudicate(tiny, **claim) == env  # the same envelope, whether the job has ended or not
    assert "extras" not in adjudicate(tiny, checks=False, **claim)
    adjudicate(tiny, **claim)

    extras, archive = tiny / "extras", tiny / "a.tar.gz"
    extras.mkdir()
    (tiny / "results" / held_out.unit(CODE)).rename(extras / held_out.unit(CODE))
    result = {"submission_id": "me", "submission_commit": COMMIT, "submission_tree_sha256": TREE, "envelope": env}
    (board / "results" / "me.json").write_text(json.dumps(result))
    assert check_result_bindings.problems(str(tiny)) == []  # the result alone, before the extras
    official.main(["archive", "--results", str(extras), "--out", str(archive)])
    path = publish_extras(tiny, extras, board, archive)
    rec = json.loads(path.read_text())
    assert rec["held_out"] == {CODE: json.loads((extras / held_out.unit(CODE) / "result.json").read_text())}
    assert check_result_bindings.problems(str(tiny)) == []
    for source in (archive, extras):
        assert evaluate.main(["rescore", "--archive", str(source), "--envelope", str(path)]) == 0
    assert evaluate.main(["rescore", "--archive", str(tiny / "results"), "--envelope", str(tiny / "results" / "envelope.json")]) == 0

    # A changed figure is found by both checks, even with its hash made again.
    changed = json.loads(path.read_text())
    changed["held_out"][CODE]["decoders"]["claimant"]["pooled"]["failures"] += 1
    path.write_text(json.dumps(changed))
    assert any("extras_sha256" in p for p in check_result_bindings.problems(str(tiny)))
    rehash(changed)
    path.write_text(json.dumps(changed))
    assert check_result_bindings.problems(str(tiny)) == []
    capsys.readouterr()
    assert evaluate.main(["rescore", "--archive", str(archive), "--envelope", str(path)]) == 1
    assert "held_out results differ" in capsys.readouterr().out


def rehash(rec):
    rec.pop("extras_sha256")
    rec["extras_sha256"] = evaluate.sha256_bytes(json.dumps(rec, sort_keys=True, separators=(",", ":")).encode())


@pytest.mark.parametrize("key, value, needle", [
    ("submission_commit", "ef" * 20, "submission_commit differs"), ("submission_tree_sha256", "ef" * 32, "tree_sha256 differs"),
    ("held_out", {}, "not the ones the result's envelope lists"), ("submission_id", "other", "does not match the file name"),
    ("envelope_sha256", "ef" * 32, None)])  # measured with another result: the board does not show it
def test_extras_that_do_not_fit_their_result_are_refused(tiny, monkeypatch, key, value, needle):
    board = tiny / "board"
    (board / "results").mkdir(parents=True)
    (board / "leaders.json").write_text('{"leaders": {}}')
    monkeypatch.setattr(official, "BOARD", board)
    env = adjudicate(tiny, extras_apart=True, submission_commit=COMMIT, submission_tree_sha256=TREE)
    path = publish_extras(tiny, tiny / "none", board, None)  # a lost job: a gap
    rec = json.loads(path.read_text())
    assert rec["held_out"] == {CODE: {"missing": "its job left no result"}}
    assert check_result_bindings.problems(str(tiny)) == []  # its result is not merged yet
    (board / "results" / "me.json").write_text(json.dumps(
        {"submission_id": "me", "submission_commit": COMMIT, "submission_tree_sha256": TREE, "envelope": env}))
    assert check_result_bindings.problems(str(tiny)) == []
    rec[key] = value
    rehash(rec)
    path.write_text(json.dumps(rec))
    problems = check_result_bindings.problems(str(tiny))
    assert [needle in p for p in problems] == [True] if needle else problems == []
