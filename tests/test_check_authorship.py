# Provenance: copied from unitaryfoundation/synthesis-challenge
#   path: tests/test_check_authorship.py
#   commit: f80f39f50670e658179f6884896e9714d8677693
#   adapted: decoder envelopes and modules as fixtures; maintainers are decoder-challenge's CODEOWNERS; the committed-baselines case dropped (none are committed as submissions);
#     upstream's notes/<id>.md binding cases adapted (a note arrives in its own pull request, so every touched note is bound)
"""Tests for check_authorship.py.

Builds a throwaway git repo whose base commit holds one existing entry by
@alice, then adds submission directories on a branch and checks which ones bind
to the PR author. The check reads only submission.json, so the fixtures are
synthetic envelopes next to a stub module.
"""

import copy
import json
import os
import subprocess

import pytest

import check_authorship

ENVELOPE = {
    "schema_version": "0.1.0",
    "challenge_id": "qec.decoder",
    "challenge_version": "0.1.0-draft",
    "track_id": "qldpc-memory",
    "task_ids": ["qldpc-memory.72-12-6@0.1.0-draft"],
    "submission_id": "bob-bp",
    "authors": ["@bob"],
    "training_regime": "general",
    "decoder": "decoder:Decoder",
    "artifact": {"kind": "sinter-decoder", "path": "decoder.py", "sha256": "0" * 64},
    "provenance": {"source_repository": "https://example.org/bob/repo", "source_revision": "0" * 40},
}
MAINTAINERS = "mathysrennela,vprusso"


def git(td, *args):
    subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t", *args], cwd=td, check=True,
                   capture_output=True)


def write_file(td, rel, content):
    path = os.path.join(td, rel)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(content)


def write_submission(td, sub_id, doc):
    write_file(td, f"submissions/{sub_id}/submission.json", json.dumps(doc, indent=1))
    write_file(td, f"submissions/{sub_id}/decoder.py", "class Decoder:\n    pass\n")


def envelope(**changes):
    doc = copy.deepcopy(ENVELOPE)
    for key, value in changes.items():
        if key.startswith("prov_"):
            doc["provenance"][key[5:]] = value
        else:
            doc[key] = value
    return doc


@pytest.fixture
def repo(tmp_path):
    """A repo on branch 'change' off 'main', where main holds @alice's entry."""
    td = str(tmp_path)
    git(td, "init", "-q", "-b", "main")
    write_submission(td, "alice-bp", envelope(submission_id="alice-bp", authors=["@alice"]))
    git(td, "add", "-A")
    git(td, "commit", "-q", "-m", "base")
    git(td, "checkout", "-q", "-b", "change")
    return td


def run(td, author="bob", *extra):
    git(td, "add", "-A")
    git(td, "commit", "-q", "--allow-empty", "-m", "change")
    return check_authorship.main(["--author", author, "--root", td, "--base", "main", *extra])


CASES = [
    # (name, envelope changes, author, extra args, expect_ok)
    ("PR author listed binds", {}, "bob", (), True),
    ("PR author among co-authors binds", {"authors": ["@carol", "@bob"]}, "bob", (), True),
    ("handle match is case-insensitive", {"authors": ["@Bob"]}, "BOB", (), True),
    ("--author given with @ binds", {}, "@bob", (), True),
    ("PR author not listed rejected", {"authors": ["@alice"]}, "bob", (), False),
    ("handle without @ rejected, not a baseline", {"authors": ["bob"]}, "bob", (), False),
    ("handle with a space rejected", {"authors": ["@bob smith"]}, "bob", (), False),
    ("handle with invalid characters rejected", {"authors": ["@bob_smith"]}, "bob", (), False),
    ("handle with trailing hyphen rejected", {"authors": ["@bob-"]}, "bob", (), False),
    ("handle with surrounding space rejected", {"authors": [" @bob"]}, "bob", (), False),
    ("one malformed co-author rejects the entry", {"authors": ["@bob", "carol"]}, "bob", (), False),
    ("empty authors rejected", {"authors": []}, "bob", (), False),
    ("authors not an array rejected", {"authors": "@bob"}, "bob", (), False),
    ("non-string author rejected", {"authors": ["@bob", 7]}, "bob", (), False),
    ("model name as author rejected", {"authors": ["@bob", "Claude Opus 5.5"]}, "bob", (), False),
    ("tool name as author rejected", {"authors": ["@bob", "Claude Code"]}, "bob", (), False),
    ("model-named handle as author rejected", {"authors": ["@bob", "@GPT-6"]}, "bob", (), False),
    ("canonical agent_model accepted",
     {"prov_agent_model": "Claude Opus 5.5", "prov_agent_harness": "Claude Code"}, "bob", (), True),
    ("ensemble agent_model accepted", {"prov_agent_model": "Claude Opus 5.5, GPT-6"}, "bob", (), True),
    ("non-canonical agent_model rejected", {"prov_agent_model": "Mimo-V2.6-Flash"}, "bob", (), False),
    ("unversioned agent_model rejected", {"prov_agent_model": "Claude"}, "bob", (), False),
    ("harness suffix in agent_model rejected", {"prov_agent_model": "Claude Opus 5.5 (Claude Code)"}, "bob", (), False),
    ("non-string agent_model rejected", {"prov_agent_model": ["Claude Opus 5.5"]}, "bob", (), False),
    ("empty agent_harness rejected", {"prov_agent_harness": ""}, "bob", (), False),
    ("qldpc-style provenance.model rejected", {"prov_model": "Claude Opus 5.5"}, "bob", (), False),
    ("baseline flag by a non-maintainer rejected", {"baseline": True}, "bob", ("--maintainers", MAINTAINERS), False),
    ("baseline flag with no allow-list rejected", {"baseline": True}, "bob", (), False),
    ("baseline flag by a maintainer binds",
     {"baseline": True, "authors": ["@vprusso"]}, "vprusso", ("--maintainers", MAINTAINERS), True),
    ("maintainer allow-list is case-insensitive",
     {"baseline": True, "authors": ["@VPrusso"]}, "vprusso", ("--maintainers", "MathysRennela,@VPrusso"), True),
    ("a maintainer's baseline must still list them",
     {"baseline": True, "authors": ["@alice"]}, "vprusso", ("--maintainers", MAINTAINERS), False),
    ("baseline false is an ordinary submission", {"baseline": False}, "bob", (), True),
    ("non-boolean baseline rejected", {"baseline": "true"}, "bob", ("--maintainers", "bob"), False),
]


@pytest.mark.parametrize("name,changes,author,extra,expect_ok", CASES, ids=[c[0] for c in CASES])
def test_added_submission(repo, name, changes, author, extra, expect_ok):
    write_submission(repo, "bob-bp", envelope(**changes))
    assert (run(repo, author, *extra) == 0) == expect_ok


def test_existing_entries_are_left_alone(repo):
    # Rewriting @alice's existing entry is not this check's business.
    write_submission(repo, "alice-bp", envelope(submission_id="alice-bp", authors=["@mallory", "bob"]))
    assert run(repo, "bob") == 0


def test_only_added_directories_are_checked(repo, capsys):
    write_submission(repo, "alice-bp", envelope(submission_id="alice-bp", authors=["bad handle"]))
    write_submission(repo, "bob-bp", envelope())
    assert run(repo, "bob") == 0
    out = capsys.readouterr().out
    assert "ok    submissions/bob-bp" in out and "skip  submissions/alice-bp" in out


def test_each_added_directory_is_checked(repo):
    write_submission(repo, "bob-bp", envelope())
    write_submission(repo, "carol-bp", envelope(submission_id="carol-bp", authors=["@carol"]))
    assert run(repo, "bob") == 1


def test_moved_entry_counts_as_added(repo):
    git(repo, "mv", "submissions/alice-bp", "submissions/alice-bp-v2")
    assert run(repo, "bob") == 1
    assert check_authorship.main(["--author", "alice", "--root", repo, "--base", "main"]) == 0


def test_added_directory_without_envelope_rejected(repo):
    write_file(repo, "submissions/bob-bp/decoder.py", "class Decoder:\n    pass\n")
    assert run(repo, "bob") == 1


def test_malformed_envelope_rejected(repo):
    write_file(repo, "submissions/bob-bp/submission.json", '{"authors": ["@bob"],')
    assert run(repo, "bob") == 1


def test_duplicate_keys_rejected(repo):
    write_file(repo, "submissions/bob-bp/submission.json", '{"authors": ["@alice"], "authors": ["@bob"]}')
    assert run(repo, "bob") == 1


def test_non_object_envelope_rejected(repo):
    write_file(repo, "submissions/bob-bp/submission.json", '["@bob"]')
    assert run(repo, "bob") == 1


def test_symlinked_envelope_rejected(repo):
    write_file(repo, "elsewhere.json", json.dumps(envelope()))
    os.makedirs(os.path.join(repo, "submissions", "bob-bp"))
    os.symlink("../../elsewhere.json", os.path.join(repo, "submissions", "bob-bp", "submission.json"))
    assert run(repo, "bob") == 1


def test_no_added_submissions_passes(repo):
    write_file(repo, "README.md", "docs only\n")
    assert run(repo, "bob") == 0


def test_bad_base_fails_closed(repo):
    write_submission(repo, "bob-bp", envelope())
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "change")
    assert check_authorship.main(["--author", "bob", "--root", repo, "--base", "no-such-ref"]) == 1


def test_base_without_submissions_dir(tmp_path):
    td = str(tmp_path)
    git(td, "init", "-q", "-b", "main")
    write_file(td, "README.md", "start\n")
    git(td, "add", "-A")
    git(td, "commit", "-q", "-m", "base")
    git(td, "checkout", "-q", "-b", "change")
    write_submission(td, "bob-bp", envelope())
    assert run(td, "bob") == 0
    assert check_authorship.main(["--author", "carol", "--root", td, "--base", "main"]) == 1


def test_missing_or_malformed_author_is_a_usage_error(repo):
    assert check_authorship.main(["--root", repo, "--base", "main"]) == 2
    assert check_authorship.main(["--author", "bob smith", "--root", repo, "--base", "main"]) == 2
    assert check_authorship.main(["--author", "bob", "--maintainers", "a b", "--root", repo]) == 2


def test_explicit_paths_skip_the_diff(tmp_path):
    write_submission(str(tmp_path), "bob-bp", envelope())
    sub = tmp_path / "submissions" / "bob-bp"
    assert check_authorship.main(["--author", "bob", str(sub)]) == 0
    assert check_authorship.main(["--author", "bob", str(sub / "submission.json")]) == 0
    assert check_authorship.main(["--author", "carol", str(sub)]) == 1



# The official run's results pull request is opened with the workflow token, or by the results App.
BOTS = ["github-actions[bot]", "decoder-challenge-results[bot]"]


@pytest.mark.parametrize("bot", BOTS)
def test_a_bot_opened_results_pr_with_no_submission_passes(repo, bot):
    # It changes board/, and the manifest when a record moved.
    write_file(repo, "board/results/x.json", "{}\n")
    write_file(repo, "board/leaders.json", "{}\n")
    write_file(repo, "verify/validator_manifest.json", "{}\n")
    assert run(repo, bot, "--maintainers", MAINTAINERS) == 0


@pytest.mark.parametrize("bot", BOTS)
def test_a_bot_can_never_add_a_submission(repo, capsys, bot):
    write_submission(repo, "bob-bp", envelope(authors=["@" + bot.removesuffix("[bot]")]))
    assert run(repo, bot, "--maintainers", MAINTAINERS) == 1
    assert f"do not include @{bot}" in capsys.readouterr().out


@pytest.mark.parametrize("bot", BOTS)
def test_a_bot_can_never_change_a_workflow(repo, bot):
    write_file(repo, ".github/workflows/tests.yml", "on: push\n")
    assert run(repo, bot, "--maintainers", MAINTAINERS) == 1


@pytest.mark.parametrize("author", ["github actions[bot]", "[bot]", "a[bot]x", "bob[robot]"])
def test_malformed_bot_logins_are_still_refused(repo, author):
    assert run(repo, author) == 2


def test_a_bot_is_never_a_maintainer(repo):
    assert run(repo, "bob", "--maintainers", "github-actions[bot]") == 2


def test_a_note_by_an_entry_author_binds(repo, capsys):
    write_file(repo, "notes/alice-bp.md", "# How it works\n")
    assert run(repo, "alice") == 0
    assert "ok    notes/alice-bp.md" in capsys.readouterr().out


def test_a_note_by_someone_else_is_refused(repo, capsys):
    # The board shows the note as written by the entry's authors, so only they may file it.
    write_file(repo, "notes/alice-bp.md", "# How it works\n")
    assert run(repo, "bob", "--maintainers", MAINTAINERS) == 1
    assert "only by its authors ['@alice'], not @bob" in capsys.readouterr().out


def test_a_maintainer_may_moderate_any_note(repo, capsys):
    # Maintainers may add, change or remove any note, for moderation, and the output names that rule.
    write_file(repo, "notes/alice-bp.md", "# How it works\n")
    assert run(repo, "vprusso", "--maintainers", MAINTAINERS) == 0
    assert "notes/alice-bp.md: rule: maintainer" in capsys.readouterr().out
    os.remove(os.path.join(repo, "notes", "alice-bp.md"))
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "back")
    write_file(repo, "notes/alice-bp.md", "# by alice\n")
    assert run(repo, "alice", "--maintainers", MAINTAINERS) == 0
    assert "notes/alice-bp.md: rule: author of alice-bp" in capsys.readouterr().out


def test_a_non_author_non_maintainer_is_still_refused(repo, capsys):
    write_file(repo, "notes/alice-bp.md", "# How it works\n")
    assert run(repo, "bob", "--maintainers", MAINTAINERS) == 1
    assert "only by its authors ['@alice'], not @bob" in capsys.readouterr().out


def test_note_binding_fails_closed_without_the_diff(repo):
    write_file(repo, "notes/alice-bp.md", "# How it works\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "note")
    assert check_authorship.main(["--author", "vprusso", "--maintainers", MAINTAINERS, "--root", repo,
                                  "--base", "no-such-ref"]) == 1


def test_changing_or_removing_a_note_is_bound_too(repo):
    write_file(repo, "notes/alice-bp.md", "# v1\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "note")
    git(repo, "branch", "-f", "main")
    write_file(repo, "notes/alice-bp.md", "# v2\n")
    assert run(repo, "bob") == 1
    assert run(repo, "alice") == 0
    os.remove(os.path.join(repo, "notes", "alice-bp.md"))
    assert run(repo, "bob") == 1
    assert run(repo, "alice") == 0


def test_a_renamed_note_binds_both_ids(repo):
    write_submission(repo, "bob-bp", envelope())
    write_file(repo, "notes/alice-bp.md", "# v1\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "entries")
    git(repo, "branch", "-f", "main")
    git(repo, "mv", "notes/alice-bp.md", "notes/bob-bp.md")
    assert run(repo, "bob") == 1
    assert run(repo, "alice") == 1


def test_a_note_without_an_entry_is_refused(repo, capsys):
    write_file(repo, "notes/nobody.md", "# orphan\n")
    assert run(repo, "bob") == 1
    assert "no entry submissions/nobody/" in capsys.readouterr().out


@pytest.mark.parametrize("rel", ["notes/README.md", "notes/alice-bp/extra.md", "notes/Alice-bp.md", "notes/alice-bp.txt"])
def test_other_paths_under_notes_are_for_maintainers(repo, rel):
    write_file(repo, rel, "text\n")
    assert run(repo, "alice") == 1
    assert run(repo, "vprusso", "--maintainers", MAINTAINERS) == 0


# --- changes under .github/ (issue #75) ---

def test_a_maintainer_may_change_github(repo, capsys):
    write_file(repo, ".github/workflows/tests.yml", "name: tests\n")
    assert run(repo, "vprusso", "--maintainers", MAINTAINERS) == 0
    assert "ok    .github/workflows/tests.yml: PR author @vprusso is a maintainer" in capsys.readouterr().out


@pytest.mark.parametrize("rel", [".github/workflows/tests.yml", ".github/workflows/stub-checks.yml", ".github/CODEOWNERS"])
def test_a_non_maintainer_may_not_change_github(repo, capsys, rel):
    # tests, gonogo and build run on pull_request from the pull request's own workflow files, so an outside
    # author's change there could stub them; the checks job, from the base, flags it.
    write_file(repo, rel, "stub\n")
    assert run(repo, "bob", "--maintainers", MAINTAINERS) == 1
    out = capsys.readouterr().out
    assert f"{rel}: @bob is not a maintainer" in out
    assert "may merge it only after reading it, using the admin bypass" in out


def test_moving_a_file_out_of_github_counts(repo):
    write_file(repo, ".github/workflows/tests.yml", "name: tests\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "workflow")
    git(repo, "branch", "-f", "main")
    git(repo, "mv", ".github/workflows/tests.yml", "tests.yml")
    assert run(repo, "bob", "--maintainers", MAINTAINERS) == 1


def test_a_submission_only_pr_is_unaffected_by_the_github_rule(repo, capsys):
    write_submission(repo, "bob-bp", envelope())
    assert run(repo, "bob", "--maintainers", MAINTAINERS) == 0
    assert ".github" not in capsys.readouterr().out


def test_github_changes_fail_closed_without_the_diff(repo):
    write_file(repo, ".github/workflows/tests.yml", "name: tests\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "workflow")
    assert check_authorship.main(["--author", "vprusso", "--maintainers", MAINTAINERS, "--root", repo,
                                  "--base", "no-such-ref"]) == 1
