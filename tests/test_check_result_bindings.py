"""The binding of each official result on the board to the submission directory it evaluated."""

import hashlib
import json
import pathlib
import shutil
import subprocess

import pytest

import check_result_bindings as R

ROOT = pathlib.Path(__file__).resolve().parent.parent
SHA = "ab" * 20


def tree(tmp_path, files=None, sid="alice-bp"):
    d = tmp_path / "submissions" / sid
    d.mkdir(parents=True)
    for name, body in (files or {"decoder.py": b"X = 1\n", "submission.json": b"{}\n"}).items():
        (d / name).write_bytes(body)
    return d


def board(tmp_path, records=(), leaders=None):
    b = tmp_path / "board"
    (b / "results").mkdir(parents=True)
    for rec in records:
        (b / "results" / f"{rec['submission_id']}.json").write_text(json.dumps(rec))
    (b / "leaders.json").write_text(json.dumps({"leaders": leaders or {}}))


def envelope(claim):
    """An envelope whose envelope_sha256 covers its claim, as official runs publish."""
    body = {"claim": claim}
    digest = hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return {**body, "envelope_sha256": digest}


def record(sid="alice-bp", digest=None, commit=SHA):
    return {"submission_id": sid, "submission_commit": commit, "submission_tree_sha256": digest,
            "envelope": envelope({"submission_commit": commit, "submission_tree_sha256": digest})}


def test_the_digest_is_sha256sum_of_sha256sum():
    d = ROOT / "baselines"
    if shutil.which("sha256sum") is None:
        pytest.skip("no sha256sum")
    files = sorted(p.relative_to(d).as_posix() for p in d.rglob("*") if p.is_file())
    listing = subprocess.check_output(["sha256sum", *files], cwd=d)
    assert R.tree_sha256(d) == hashlib.sha256(listing).hexdigest()


def test_the_digest_is_by_hand_what_the_docstring_says(tmp_path):
    d = tree(tmp_path, {"b.py": b"B", "a.npz": b"A"})
    lines = "".join(f"{hashlib.sha256(body).hexdigest()}  {name}\n" for name, body in [("a.npz", b"A"), ("b.py", b"B")])
    assert R.tree_sha256(d) == hashlib.sha256(lines.encode()).hexdigest()


def test_the_digest_changes_with_any_byte_or_name(tmp_path):
    a = R.tree_sha256(tree(tmp_path / "1", {"decoder.py": b"X = 1\n"}))
    assert a != R.tree_sha256(tree(tmp_path / "2", {"decoder.py": b"X = 2\n"}))
    assert a != R.tree_sha256(tree(tmp_path / "3", {"decoder2.py": b"X = 1\n"}))
    assert a != R.tree_sha256(tree(tmp_path / "4", {"decoder.py": b"X = 1\n", "extra.py": b""}))


def test_a_merged_submission_that_matches_its_result_passes(tmp_path):
    d = tree(tmp_path)
    board(tmp_path, [record(digest=R.tree_sha256(d))],
          {"qldpc-memory.72-12-6|general": {"id": "alice-bp", "submission": "submissions/alice-bp"}})
    assert R.problems(str(tmp_path)) == []


def test_a_result_whose_submission_is_not_merged_yet_passes(tmp_path):
    board(tmp_path, [record(digest="cd" * 32)])
    assert R.problems(str(tmp_path)) == []


def test_a_submission_changed_after_its_official_run_is_refused(tmp_path, capsys):
    d = tree(tmp_path)
    board(tmp_path, [record(digest=R.tree_sha256(d))])
    (d / "decoder.py").write_bytes(b"X = 2\n")
    assert R.main(["--root", str(tmp_path)]) == 1
    assert "is not the one the official run evaluated" in capsys.readouterr().out


@pytest.mark.parametrize("rec, needle", [
    (record(commit=None), "no submission_commit"),
    (record(commit="abc"), "no submission_commit"),
    ({"submission_id": "alice-bp", "submission_commit": SHA}, "no submission_tree_sha256"),
    ({**record(digest="cd" * 32), "submission_id": "bob"}, "does not match the file name"),
])
def test_an_unbound_result_is_refused(tmp_path, rec, needle):
    b = tmp_path / "board" / "results"
    b.mkdir(parents=True)
    (b / "alice-bp.json").write_text(json.dumps(rec))
    (tmp_path / "board" / "leaders.json").write_text('{"leaders": {}}')
    assert any(needle in p for p in R.problems(str(tmp_path)))


def test_a_leader_under_submissions_needs_its_directory_and_a_bound_result(tmp_path):
    leaders = {"t|general": {"id": "gone", "submission": "submissions/gone"},
               "u|general": {"id": "alice-bp", "submission": "submissions/alice-bp"},
               "v|initial": {"id": "baseline-bplsd0", "submission": "baselines"}}
    tree(tmp_path)
    board(tmp_path, [], leaders)
    found = R.problems(str(tmp_path))
    assert any("submissions/gone, which is not on this tree" in p for p in found)
    assert any("has no bound board/results/alice-bp.json" in p for p in found)
    assert not any("baselines" in p for p in found)


def test_the_repository_itself_passes():
    assert R.problems(str(ROOT)) == []


def test_preflight_runs_every_declared_task_from_the_official_plan():
    text = (ROOT / ".github" / "workflows" / "preflight.yml").read_text()
    assert "evaluator/official.py prepare" in text
    assert 'for task in "${tasks[@]}"' in text
    assert "sed -n" not in text


def test_the_sweep_and_the_official_run_use_the_binding():
    assert "check_result_bindings.py" in (ROOT / ".github" / "workflows" / "pr-checks.yml").read_text()
    official = (ROOT / ".github" / "workflows" / "official.yml").read_text()
    assert '--commit "$SHA"' in official
    assert "check_validator_integrity.py --update" in official


def test_the_digest_refuses_a_symlink_or_a_missing_directory(tmp_path):
    d = tree(tmp_path)
    (d / "inner").mkdir()
    (d / "inner" / "w.npz").write_bytes(b"x")
    R.tree_sha256(d)
    other = tmp_path / "other"
    other.mkdir()
    (d / "linked").symlink_to(other, target_is_directory=True)
    with pytest.raises(ValueError, match="is a symlink"):
        R.tree_sha256(d)
    with pytest.raises(ValueError, match="is not a directory"):
        R.tree_sha256(tmp_path / "nowhere")
    (tmp_path / "alias").symlink_to(other, target_is_directory=True)
    with pytest.raises(ValueError, match="is not a directory"):
        R.tree_sha256(tmp_path / "alias")


@pytest.mark.parametrize("entry, needle", [
    ({"id": "alice-bp", "submission": "submissions/alice-bp/"}, "either 'baselines' or exactly"),
    ({"id": "alice-bp", "submission": "submissions/a/b"}, "either 'baselines' or exactly"),
    ({"id": "alice-bp", "submission": "baseline"}, "either 'baselines' or exactly"),
    ({"id": "alice-bp"}, "either 'baselines' or exactly"),
    ({"id": "bob", "submission": "submissions/alice-bp"}, "has id 'bob' but lives in submissions/alice-bp"),
])
def test_an_unexpected_leader_entry_is_refused_not_skipped(tmp_path, entry, needle):
    d = tree(tmp_path)
    board(tmp_path, [record(digest=R.tree_sha256(d))], {"t|general": entry})
    assert any(needle in p for p in R.problems(str(tmp_path)))


def test_a_missing_leader_directory_names_the_merge_order(tmp_path):
    board(tmp_path, [record(digest="cd" * 32)], {"t|general": {"id": "alice-bp", "submission": "submissions/alice-bp"}})
    assert any("before the results pull request" in p for p in R.problems(str(tmp_path)))


def test_the_binding_must_match_the_hashed_envelope(tmp_path):
    d = tree(tmp_path)
    digest = R.tree_sha256(d)
    rec = {**record(digest=digest),
           "envelope": envelope({"submission_commit": SHA, "submission_tree_sha256": "ef" * 32})}
    board(tmp_path, [rec], {"t|general": {"id": "alice-bp", "submission": "submissions/alice-bp"}})
    found = R.problems(str(tmp_path))
    assert any("submission_tree_sha256 differs from the one in its hashed envelope" in p for p in found)
    assert any("has no bound board/results/alice-bp.json" in p for p in found)  # not recorded once it fails


def test_a_result_with_only_one_valid_field_is_not_recorded(tmp_path):
    d = tree(tmp_path)
    board(tmp_path, [record(digest=R.tree_sha256(d), commit="abc")],
          {"t|general": {"id": "alice-bp", "submission": "submissions/alice-bp"}})
    assert any("has no bound board/results/alice-bp.json" in p for p in R.problems(str(tmp_path)))


def test_the_pr_checks_run_the_binding_check():
    assert "check_result_bindings.py" in (ROOT / "verify" / "run_pr_checks.py").read_text()


def test_the_merge_order_is_stated():
    assert "Merge order:" in (ROOT / "RULES.md").read_text()
    assert "merge pull request #$PR first and this one after it" in (ROOT / ".github" / "workflows" / "official.yml").read_text()


def _fresh_pair_run(digest, commit="cd" * 20, claim_commit=None, claim_digest=None):
    return {"run_url": "https://example.org/2", "submission_commit": commit, "submission_tree_sha256": digest,
            "valid": True,
            "envelope": envelope({"submission_commit": claim_commit or commit,
                                  "submission_tree_sha256": claim_digest or digest})}


def test_a_fresh_seed_pair_run_bound_to_the_same_tree_passes(tmp_path):
    digest = R.tree_sha256(tree(tmp_path))
    rec = dict(record(digest=digest), fresh_seed_pair_runs=[_fresh_pair_run(digest)])
    board(tmp_path, [rec])
    assert R.problems(str(tmp_path)) == []


@pytest.mark.parametrize("run, needle", [
    (lambda d: _fresh_pair_run(d, commit="short"), "fresh_seed_pair_runs[0]: no submission_commit"),
    (lambda d: _fresh_pair_run("f" * 64), "fresh_seed_pair_runs[0]: submission_tree_sha256 differs from the record"),
    (lambda d: _fresh_pair_run(d, claim_commit="ef" * 20), "fresh_seed_pair_runs[0]: submission_commit differs"),
    (lambda d: _fresh_pair_run(d, claim_digest="e" * 64),
     "fresh_seed_pair_runs[0]: submission_tree_sha256 differs from the one in its hashed envelope"),
    (lambda d: {k: v for k, v in _fresh_pair_run(d).items() if k != "envelope"}, "no hashed envelope"),
])
def test_a_fresh_seed_pair_run_must_be_bound_too(tmp_path, run, needle):
    digest = R.tree_sha256(tree(tmp_path))
    rec = dict(record(digest=digest), fresh_seed_pair_runs=[_fresh_pair_run(digest), run(digest)])
    rec["fresh_seed_pair_runs"].reverse()
    board(tmp_path, [rec], {"t|general": {"id": "alice-bp", "submission": "submissions/alice-bp"}})
    out = R.problems(str(tmp_path))
    assert any(needle in p for p in out), out
    # An unbound record does not count as bound, so a reigning record that points at it fails too.
    assert any("has no bound board/results/alice-bp.json" in p for p in out)


@pytest.mark.parametrize("env, needle", [
    (None, "no hashed envelope"),
    ({"claim": {"submission_commit": SHA, "submission_tree_sha256": "cd" * 32}},
     "envelope_sha256 does not match its contents"),
    ({"claim": {}, "envelope_sha256": "e" * 64}, "envelope_sha256 does not match its contents"),
    ({"envelope_sha256": "e" * 64}, "no hashed envelope with its plan"),
])
def test_a_record_needs_a_verified_envelope(tmp_path, env, needle):
    d = tree(tmp_path)
    rec = record(digest=R.tree_sha256(d))
    if env is None:
        del rec["envelope"]
    else:
        rec["envelope"] = env
    board(tmp_path, [rec], {"t|general": {"id": "alice-bp", "submission": "submissions/alice-bp"}})
    out = R.problems(str(tmp_path))
    assert any(needle in p for p in out), out
    assert any("has no bound board/results/alice-bp.json" in p for p in out)


def test_an_envelope_edited_without_rehashing_is_refused(tmp_path):
    d = tree(tmp_path)
    rec = dict(record(digest=R.tree_sha256(d)),
               envelope=envelope({"submission_commit": SHA, "submission_tree_sha256": R.tree_sha256(d)}))
    rec["envelope"]["claim"]["submission_tree_sha256"] = "ef" * 32
    board(tmp_path, [rec], {"t|general": {"id": "alice-bp", "submission": "submissions/alice-bp"}})
    out = R.problems(str(tmp_path))
    assert any("envelope_sha256 does not match its contents" in p for p in out)
    assert any("has no bound board/results/alice-bp.json" in p for p in out)


def test_a_fresh_seed_pair_run_needs_a_verified_envelope(tmp_path):
    d = tree(tmp_path)
    digest = R.tree_sha256(d)
    run = _fresh_pair_run(digest)
    del run["envelope"]["envelope_sha256"]
    rec = dict(record(digest=digest), fresh_seed_pair_runs=[run])
    board(tmp_path, [rec], {"t|general": {"id": "alice-bp", "submission": "submissions/alice-bp"}})
    out = R.problems(str(tmp_path))
    assert any("fresh_seed_pair_runs[0]: envelope_sha256 does not match its contents" in p for p in out)
    assert any("has no bound board/results/alice-bp.json" in p for p in out)
