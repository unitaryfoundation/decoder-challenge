"""Which suite version an entry may declare, before and after a switch such as 0.1 to 0.2 (issue #218).

A new entry declares the version in force. An entry that has its official result keeps the version it was judged
under, so the maintainers can run it again. What decides is the trusted checkout, never the submitted tree."""

import json
import pathlib
import shutil
import subprocess
import sys

import pytest

import check_submissions_format as F
from test_official import board, candidate, edit, official, prepare, redeclare  # noqa: F401
from test_own_record import set_version

ROOT = pathlib.Path(__file__).resolve().parent.parent
MERGED = sorted(p.stem for p in (ROOT / "board" / "results").glob("*.json"))
OLD = "baseline-bplsd0"  # judged under 0.1


# ---------------------------------------------------------------- the rule


@pytest.mark.parametrize("version, in_force, judged, ok", [
    ("0.1.0", "0.1.0", False, True), ("0.1.0-draft", "0.1.0", False, True), ("0.1.7", "0.1.0", False, True),
    ("0.2.0", "0.1.0", False, False), ("0.2.0", "0.1.0", True, False), ("0.10.0", "0.1.0", False, False),
    ("0.2.0", "0.2.0", False, True), ("0.2.0", "0.2.0-draft", False, True), ("0.1.0", "0.2.0", False, False),
    ("0.1.0", "0.2.0", True, True), ("0.3.0", "0.2.0", True, False), ("0.2.0", "0.10.0", True, True),
    ("0.1", "0.2.0", True, False), ("", "0.2.0", True, False), ("v0.1.0", "0.2.0", True, False),
    ("0.01.0", "0.2.0", True, False)])
def test_the_version_an_entry_may_declare(version, in_force, judged, ok):
    assert (F.version_problem(version, in_force, judged) is None) is ok


def test_a_suite_version_of_another_form_fails_closed():
    with pytest.raises(ValueError, match="is not <major>.<minor>.<patch>"):
        F.version_problem("0.2.0", "next", True)


# ---------------------------------------------------------------- as CI runs it: the trusted copy, on --root


@pytest.fixture
def ci(tmp_path):
    """(trusted, submitted, check): two trees like those of the checks job, and the format check of the first,
    run on the second. ``trusted`` holds real entries and results; ``submitted`` starts as a copy of it."""
    trusted, submitted = tmp_path / "trusted", tmp_path / "submitted"
    for d in ("verify", "evaluator", "schemas", "board", "submissions"):
        shutil.copytree(ROOT / d, trusted / d, ignore=shutil.ignore_patterns("__pycache__"))
    (trusted / "suite").mkdir()
    shutil.copy(ROOT / "suite" / "suite.json", trusted / "suite")

    def check(version, sid, change=None):
        suite = trusted / "suite" / "suite.json"
        suite.write_text(json.dumps({**json.loads(suite.read_text()), "version": version}))
        shutil.rmtree(submitted, ignore_errors=True)
        shutil.copytree(trusted, submitted)
        if change:
            change(submitted)
        p = subprocess.run([sys.executable, str(trusted / "verify" / "check_submissions_format.py"), "--root",
                            str(submitted), "--files", f"submissions/{sid}"], capture_output=True, text=True)
        return p.returncode, p.stdout + p.stderr
    return trusted, submitted, check


def new_entry(version, sid="new-entry"):
    """A pull request that files a judged entry's decoder under a new id."""
    def change(root):
        d = root / "submissions" / sid
        shutil.copytree(root / "submissions" / OLD, d)
        edit(root, sid=sid, submission_id=sid)
        redeclare(d, version)
    return change


@pytest.mark.parametrize("in_force, version, ok", [
    ("0.1.0", "0.1.0", True), ("0.1.0", "0.2.0", False), ("0.2.0", "0.2.0", True), ("0.2.0", "0.1.0", False)])
def test_a_new_entry_declares_the_version_in_force(ci, in_force, version, ok):
    code, out = ci[2](in_force, "new-entry", new_entry(version))
    assert (code == 0) is ok, out
    assert ok or f"challenge_version '{version}' must start with '{in_force[:4]}'" in out


@pytest.mark.parametrize("in_force", ["0.1.0", "0.2.0"])
def test_every_judged_entry_stays_valid(ci, in_force):
    """Under the version it was judged under and every later one. An earlier one refuses it."""
    checked = 0
    for sid in MERGED:
        declared = json.loads((ROOT / "submissions" / sid / "submission.json").read_text())["challenge_version"]
        ok = F.minor_version(declared) <= F.minor_version(in_force)
        code, out = ci[2](in_force, sid)
        assert (code == 0) is ok, out
        assert ok or f"challenge_version '{declared}' must start with '{in_force[:4]}'" in out
        checked += ok
    assert checked


def test_an_edited_entry_is_no_longer_the_judged_one(ci):
    def change(root):
        with open(root / "submissions" / OLD / "helper.py", "w") as f:
            f.write("X = 1\n")
    code, out = ci[2]("0.2.0", OLD, change)
    assert code == 1 and "unchanged since its official result" in out


def test_a_pull_request_cannot_vouch_for_its_own_entry(ci):
    # It brings a result of its own, bound to its entry, and turns its copy of the suite back.
    def change(root):
        new_entry("0.1.0")(root)
        record = {"submission_id": "new-entry", "submission_tree_sha256": F.tree_sha256(str(root / "submissions" / "new-entry"))}
        (root / "board" / "results" / "new-entry.json").write_text(json.dumps(record))
        suite = root / "suite" / "suite.json"
        suite.write_text(json.dumps({**json.loads(suite.read_text()), "version": "0.1.0"}))
        assert F.has_result(str(root / "submissions" / "new-entry"), str(root / "board" / "results"))
    code, out = ci[2]("0.2.0", "new-entry", change)
    assert code == 1 and "must start with '0.2.'" in out


def test_an_old_entry_merged_without_a_result_is_not_a_judged_one(ci):
    trusted, _, check = ci
    new_entry("0.1.0")(trusted)  # say its checks were green from before the switch
    code, out = check("0.2.0", "new-entry")
    assert code == 1 and "unchanged since its official result" in out


@pytest.mark.parametrize("version", ["next", None])
def test_an_unreadable_suite_version_fails_closed(ci, version):
    code, out = ci[2](version, OLD)
    assert code == 1 and "failing closed" in out


@pytest.mark.parametrize("in_force, needle", [("0.1.0", "$.artifact.oci_image is not allowed"),
                                              ("0.2.0", "artifact.oci_image is not allowed")])
def test_an_image_of_its_own_is_refused_under_every_version(ci, in_force, needle):
    def change(root):
        new_entry(in_force)(root)
        doc = json.loads((root / "submissions" / "new-entry" / "submission.json").read_text())
        edit(root, sid="new-entry", artifact={**doc["artifact"], "oci_image": "x"})
    code, out = ci[2](in_force, "new-entry", change)
    assert code == 1 and needle in out


# ---------------------------------------------------------------- the official run


def judged(tmp, board, sid=OLD):  # noqa: F811
    """The candidate of a rerun: the merged entry, unchanged, with its result on main."""
    for d in (official.SUBMISSIONS / sid, tmp / "candidate" / "submissions" / sid):
        shutil.copytree(ROOT / "submissions" / sid, d)
    (board / "results").mkdir()
    shutil.copy(ROOT / "board" / "results" / f"{sid}.json", board / "results")
    return tmp / "candidate"


@pytest.mark.parametrize("version", ["0.1.0", "0.2.0"])
def test_prepare_reruns_a_judged_baseline(tmp_path, board, version):  # noqa: F811
    c = judged(tmp_path, board)
    set_version(version)
    plan = prepare(c, tmp_path, "--rerun", sid=OLD)
    assert plan["task_version"] == version and set(plan["task_versions"].values()) == {version}
    with pytest.raises(SystemExit, match="already on main"):
        prepare(c, tmp_path, sid=OLD)


def test_prepare_refuses_a_new_entry_of_an_earlier_version(tmp_path, board):  # noqa: F811
    set_version("0.1.0")
    c = candidate(tmp_path, [])
    set_version("0.2.0")
    for on_main in (False, True):  # merging it does not make it a judged one
        if on_main:
            shutil.copytree(c / "submissions" / "my-decoder", official.SUBMISSIONS / "my-decoder")
        for extra in ((), ("--rerun",)):
            with pytest.raises(SystemExit, match="unchanged since its official result"):
                prepare(c, tmp_path, *extra)
    redeclare(c / "submissions" / "my-decoder", "0.2.0")
    shutil.rmtree(official.SUBMISSIONS / "my-decoder")
    assert prepare(c, tmp_path)["task_version"] == "0.2.0"


def test_prepare_refuses_a_judged_entry_that_changed(tmp_path, board):  # noqa: F811
    c = judged(tmp_path, board)
    set_version("0.2.0")
    edit(c, sid=OLD, description="Another decoder.")
    with pytest.raises(SystemExit, match="unchanged since its official result"):
        prepare(c, tmp_path, "--rerun", sid=OLD)
