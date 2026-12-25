"""One decode for both rows where the entry is itself the reigning record, from suite version 0.2 (#259)."""

import json
import pathlib
import shutil
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "freeze"))
import make_baselines  # noqa: E402
from test_archive_rescore import N, TASK, TIDS, archive, one_observable, rescore, run_dir  # noqa: E402, F401
from test_official import board, candidate, edit, official, prepare  # noqa: E402, F401
from test_site import add_entry, build, pooled, task_result, tree  # noqa: E402, F401
import evaluate  # noqa: E402

OTHER = "qldpc-memory.56-6-7"
BASELINE = "baseline-relaybp"


def set_version(version):
    s = json.loads(official.SUITE.read_text())
    s["version"] = version
    for t in s["tasks"]:
        t["time_categories"] = ["10x"]
    official.SUITE.write_text(json.dumps(s))


def baseline(tmp, claims=(), attr="relaybp"):
    """The candidate freeze/make_baselines.py writes for the initial record of the qLDPC tasks."""
    c = candidate(tmp, list(claims), sid=BASELINE)
    d = c / "submissions" / BASELINE
    (d / "dec.py").unlink()
    source = make_baselines.decoder_source(attr, 30)
    (d / "decoder.py").write_text(source)
    edit(c, sid=BASELINE, baseline=True, decoder="decoder:decoder", artifact={
        "kind": "python-module", "path": "decoder.py", "sha256": official.hashlib.sha256(source.encode()).hexdigest()})
    return c


def matrix(tmp, capsys, command="leader"):
    capsys.readouterr()
    official.main([command, "--plan", str(tmp / "plan.json")])
    return [(j["task"], j["shard"]) for j in json.loads(capsys.readouterr().out)["include"]]


def test_a_baseline_that_holds_the_records_is_decoded_once(tmp_path, board, capsys):  # noqa: F811
    c = baseline(tmp_path)
    set_version("0.2.0")
    plan = prepare(c, tmp_path, sid=BASELINE)
    assert plan["own_records"] == [TASK, OTHER] == plan["tasks"] and plan["shards"] == {TASK: 16, OTHER: 16}
    assert matrix(tmp_path, capsys) == []


@pytest.mark.parametrize("attr", ["relay_nconv1", "relay_n1_g035_sf"])
def test_so_is_a_fast_relay_bp_baseline(tmp_path, board, attr):  # noqa: F811
    set_version("0.2.0")
    leaders = json.loads((board / "leaders.json").read_text())
    leaders["leaders"][f"{TASK}|initial"]["decoder"] = f"baselines:{attr}"
    (board / "leaders.json").write_text(json.dumps(leaders))
    assert prepare(baseline(tmp_path, attr=attr), tmp_path, sid=BASELINE)["own_records"] == [TASK]


@pytest.mark.parametrize("version", ["0.1.0", "0.1.3"])
def test_before_0_2_the_record_is_decoded_as_before(tmp_path, board, capsys, version):  # noqa: F811
    c = baseline(tmp_path)
    set_version(version)
    assert "own_records" not in prepare(c, tmp_path, sid=BASELINE)
    assert matrix(tmp_path, capsys) == [(t, k) for t in (TASK, OTHER) for k in range(16)]


def test_a_claimed_task_and_another_entrys_record_are_decoded(tmp_path, board, capsys):  # noqa: F811
    set_version("0.2.0")
    leaders = json.loads((board / "leaders.json").read_text())
    leaders["leaders"][f"{OTHER}|general"] = {"id": "x", "submission": "submissions/x", "decoder": "m:d"}
    (board / "leaders.json").write_text(json.dumps(leaders))
    assert prepare(baseline(tmp_path), tmp_path, sid=BASELINE)["own_records"] == [TASK]
    assert matrix(tmp_path, capsys) == [(OTHER, k) for k in range(16)]
    assert "own_records" not in prepare(baseline(tmp_path, claims=[TASK]), tmp_path, sid=BASELINE)
    assert len(matrix(tmp_path, capsys)) == 32


@pytest.mark.parametrize("change", ["code", "extra module", "not a baseline"])
def test_a_candidate_that_is_not_the_pinned_baseline_does_not_stand_for_it(tmp_path, board, capsys, change):  # noqa: F811
    set_version("0.2.0")
    c = baseline(tmp_path)
    d = c / "submissions" / BASELINE
    if change == "code":
        raw = (d / "decoder.py").read_text().replace("gamma0=0.1)", "gamma0=0.2)")
        (d / "decoder.py").write_text(raw)
        edit(c, sid=BASELINE, artifact={"kind": "python-module", "path": "decoder.py",
                                        "sha256": official.hashlib.sha256(raw.encode()).hexdigest()})
    elif change == "extra module":
        (d / "numpy.py").write_text("x = 1\n")
    else:
        edit(c, sid=BASELINE, baseline=False)
    assert "own_records" not in prepare(c, tmp_path, sid=BASELINE)
    assert "with other code than this candidate's" in capsys.readouterr().err


@pytest.mark.parametrize("change", [False, True])
def test_a_submission_that_took_the_record_is_compared_with_main(tmp_path, board, change):  # noqa: F811
    set_version("0.2.0")
    c = candidate(tmp_path, [])
    shutil.copytree(c / "submissions" / "my-decoder", official.SUBMISSIONS / "my-decoder")
    leaders = json.loads((board / "leaders.json").read_text())
    leaders["leaders"][f"{TASK}|general"] = {"id": "my-decoder", "submission": "submissions/my-decoder",
                                             "decoder": "dec:decoder"}
    (board / "leaders.json").write_text(json.dumps(leaders))
    (board / "results").mkdir()
    (board / "results" / "my-decoder.json").write_text("{}")
    if change:
        (official.SUBMISSIONS / "my-decoder" / "dec.py").write_text("decoder = None\n")
    assert prepare(c, tmp_path, "--rerun").get("own_records") == (None if change else [TASK])


# ---------------------------------------------------------------- the envelope


def edit_result(d, fn):
    r = json.loads((d / "result.json").read_text())
    fn(r)
    (d / "result.json").write_text(json.dumps(r))


def only_claimant(r):
    r.update(leader="c", decoders={"claimant": r["decoders"]["claimant"]})
    r.pop("paired", None)


def adjudicate(tmp, results, **plan):
    (results / "checks.json").write_text(json.dumps({"passed": True}))
    (tmp / "plan.json").write_text(json.dumps({"submission_id": "c", "tasks": [TASK], "claims": [], "baseline": True,
                                               "training_regime": "general", **plan}))
    evaluate.main(["adjudicate", "--claim", str(tmp / "plan.json"), "--results", str(results), "--stage", "final",
                   "--checks", str(results / "checks.json"), "--out", str(results)])
    return json.loads((results / "envelope.json").read_text())


@pytest.fixture
def results(tmp_path):
    """Two shards of seed A, decoded by the claimant alone."""
    for k, name in enumerate((f"{TASK}.A", f"{TASK}.A.s01")):
        run_dir(tmp_path / "one", "A", k + 1)
        (tmp_path / "results").mkdir(exist_ok=True)
        d = tmp_path / "results" / name
        shutil.move(tmp_path / "one" / f"{TASK}.A", d)
        for f in d.glob("arrays/*.fail-leader.npy"):
            f.unlink()
        edit_result(d, lambda r, k=k: (only_claimant(r), r.update(shard=k)))
    return tmp_path / "results"


def test_one_decode_gives_both_rows_and_rescores(tmp_path, results, capsys):
    env = adjudicate(tmp_path, results, own_records=[TASK], shards={TASK: 2})
    e = env["tasks"][TASK]
    assert e["leader"]["same_decode_as"] == "claimant" and "shards" not in e["leader"]
    assert all(e["leader"][k] == e["claimant"][k] for k in ("id", "dnf", "bases", "pooled"))
    assert e["claimant"]["pooled"]["shots"] == 4 * N
    assert not any(v["significant_record"] for v in env["verdicts"].values()) and env["valid_tasks"] == {TASK: True}
    capsys.readouterr()
    archive(results, tmp_path / "a.tar.gz", capsys)
    code, report = rescore(results, tmp_path, capsys, archive_path=tmp_path / "a.tar.gz")
    assert code == 0 and report["problems"] == [] and report["envelope_sha256_matches"]


@pytest.mark.parametrize("again", [True, False])
def test_a_dnf_rerun_counts_for_both_rows(tmp_path, results, capsys, again):
    first, rerun = results / f"{TASK}.A.s01", results / f"{TASK}.A.s01-rerun"
    shutil.copytree(first, rerun)
    dnf = {"id": "c", "dnf": True, "error": "slow", "timed_out": True, "bases": {}}
    edit_result(first, lambda r: r["decoders"].update(claimant=dnf))
    edit_result(rerun, lambda r: (r.update(rerun_of_dnf=True), again and r["decoders"].update(claimant=dnf)))
    official.main(["dnf", "--results", str(results), "--stage", "A", "--plan", str(plan_file(tmp_path))])
    assert json.loads(capsys.readouterr().out)["include"] == [{"task": TASK, "shard": 1, "role": "claimant"}]
    env = adjudicate(tmp_path, results, own_records=[TASK], shards={TASK: 2})
    e = env["tasks"][TASK]
    assert e["leader"]["dnf"] is e["claimant"]["dnf"] is again and e["leader"].get("pooled") == e["claimant"].get("pooled")
    assert [x["role"] for x in env["protocol_reruns"]] == ["claimant"] and env["fresh_seed_pair_tasks"] == []


def plan_file(tmp):
    (tmp / "claims.json").write_text(json.dumps({"claims": []}))
    return tmp / "claims.json"


def test_a_plan_that_does_not_match_the_results_is_refused(tmp_path, results):
    edit_result(results / f"{TASK}.A", lambda r: r.update(leader="other"))
    with pytest.raises(SystemExit, match="the plan says the entry is the reigning record"):
        adjudicate(tmp_path, results, own_records=[TASK], shards={TASK: 2})


def test_without_own_records_nothing_stands_in_for_the_record(tmp_path, results):
    assert adjudicate(tmp_path, results, shards={TASK: 2})["tasks"][TASK]["leader"] is None


# ---------------------------------------------------------------- the page


@pytest.mark.parametrize("own", [True, False])
def test_the_entry_page_says_when_one_decode_gives_both_rows(tmp_path, own):
    root, r = tree(tmp_path), task_result(TASK, pooled(30))
    if own:
        r["leader"] = {"id": "e", "pooled": pooled(30), "same_decode_as": "claimant"}
    add_entry(root, "e", {TASK: r})
    build.build(tmp_path / "out", root=root)
    page = (tmp_path / "out" / "entries" / "e.html").read_text()
    row = page.split("<dt>Reigning record, same shots</dt>")[1].split("</dd>")[0]
    assert ("one decode gives both rows" in row) is own
