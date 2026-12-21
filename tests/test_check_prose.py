# Provenance: copied from unitaryfoundation/synthesis-challenge
#   path: tests/test_check_prose.py
#   commit: f80f39f50670e658179f6884896e9714d8677693
#   adapted: decoder-challenge paths in the fixtures; the `synth submit` footer case replaced by an HTML comment; weights instead of circuits left out of the added lines;
#     the unfilled-template cases use this repository's template, with a guard against placeholders the rule does not know; upstream's fieldnote modify, delete and frontmatter cases not ported
"""Tests for verify/check_prose.py.

Fixtures are synthetic (written to a temp tree) so the suite does not depend on
which notes happen to be committed. That holds for the negative cases too:
asserting that a *real* note fails makes the suite depend on that note staying
broken, and repairing it turns the test red. The positive PR-body case runs
against the real repository, because the committed paths a submission PR cites
resolving is a property worth holding live.
"""

import pathlib
import re
import subprocess
import sys

import pytest

import check_prose

# An organisation repository that is not listed as public, built at runtime so
# that no added line of this file names it (the check scans added lines too).
UNLISTED_REPO = "unitaryfoundation" + "/internal-notes"

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "verify" / "check_prose.py"


def problems_for(text, root, note_id=None):
    out = []
    check_prose.check_text(text, "t.md", str(root), out, note_id=note_id)
    return [why for _, why, _ in out]


def run(*args, cwd=ROOT):
    return subprocess.run(
        [sys.executable, str(SCRIPT), *map(str, args)], cwd=cwd, capture_output=True, text=True, check=False
    )


def git(root, *args):
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=root, check=True, capture_output=True
    )


@pytest.fixture
def tree(tmp_path):
    (tmp_path / "evaluator").mkdir()
    (tmp_path / "evaluator" / "stats.py").write_text("")
    sub = tmp_path / "submissions" / "baseline-x"
    sub.mkdir(parents=True)
    (sub / "decoder.py").write_text("")
    return tmp_path


# --- check_text ---------------------------------------------------------------


def test_path_that_exists_resolves(tree):
    assert problems_for("built with `evaluator/stats.py`", tree) == []


def test_module_function_form_resolves(tree):
    assert problems_for("call `evaluator/stats.wilson`", tree) == []


def test_file_symbol_form_resolves(tree):
    assert problems_for("see `evaluator/stats.py::wilson`", tree) == []


def test_a_call_on_a_module_resolves_to_the_module(tree):
    assert problems_for("`evaluator/stats.py::wilson(failures, shots)`", tree) == []


def test_submission_directory_resolves(tree):
    assert problems_for("entry in `submissions/baseline-x/`, file `submissions/baseline-x/decoder.py`", tree) == []


def test_missing_path_is_caught(tree):
    assert problems_for("tuned with `tools/bp_wrap.py`", tree) == ["path does not exist in this tree"]


def test_missing_path_is_allowed_when_an_external_source_is_named(tree):
    assert problems_for("tuned with `tools/bp_wrap.py` from https://github.com/org/repo", tree) == []


def test_pinned_external_artifact_passes(tree):
    assert problems_for("taken from github.com/org/repo @ 82fb695, `decoders/bp/osd.py`", tree) == []


def test_repo_path_is_caught_even_with_an_external_source_named(tree):
    assert problems_for("built with `verify/missing.py`, see https://arxiv.org/abs/2607.14091", tree) == [
        "path does not exist in this tree"
    ]


def test_external_artifact_under_a_same_named_directory_still_passes(tree):
    assert problems_for("`suite/h2_terms.dat` from github.com/a/b @ 1234abc", tree) == []


@pytest.mark.parametrize(
    "cited",
    ["receipts/x.json", "build/out.txt", "_site/index.html", ".venv/bin/python", "verify/__pycache__/v.pyc"],
)
def test_gitignored_output_is_caught_even_with_an_external_source_named(tree, cited):
    assert problems_for(f"evidence in `{cited}` see https://example.com", tree) == [
        "gitignored working output cited as evidence"
    ]


def test_gitignored_output_is_caught_bare_and_even_when_it_exists(tree):
    (tree / "receipts").mkdir()
    (tree / "receipts" / "x.json").write_text("{}")
    assert problems_for("see receipts/x.json", tree) == ["gitignored working output cited as evidence"]


def test_root_gitignore_patterns_apply(tree):
    (tree / ".gitignore").write_text("# scratch\nscratch/\n*.tmp\nverify/local_*.py\n!keep.tmp\n")
    assert problems_for("see `scratch/run1/out.json`", tree) == ["gitignored working output cited as evidence"]
    assert problems_for("see `verify/x.tmp`", tree) == ["gitignored working output cited as evidence"]
    assert problems_for("see `verify/local_fit.py`", tree) == ["gitignored working output cited as evidence"]
    assert problems_for("see `verify/keep.tmp` from https://example.com", tree) == []


def test_ignored_name_inside_another_word_is_not_ignored(tree):
    (tree / "evaluator" / "rebuild.py").write_text("")
    assert problems_for("see `evaluator/rebuild.py`", tree) == []


@pytest.mark.parametrize(
    "text", ["ran /Users/me/scratch/search.py", "see /home/me/x.py", "in /tmp/run/out.txt", "at C:\\work\\x.py"]
)
def test_absolute_local_path_is_caught(tree, text):
    assert "absolute local path" in problems_for(text, tree)


UNLISTED = "names a repository that is not listed as public"


@pytest.mark.parametrize("text", [f"as specified in {UNLISTED_REPO}",
                                  f"see https://github.com/{UNLISTED_REPO}/issues/1",
                                  f"cloned from {UNLISTED_REPO}.git"])
def test_unlisted_org_repository_is_caught(tree, text):
    assert problems_for(text, tree) == [UNLISTED]


@pytest.mark.parametrize("text", ["copied from unitaryfoundation/qldpc-challenge",
                                  "see https://github.com/unitaryfoundation/mitiq/pull/3",
                                  "on https://github.com/unitaryfoundation/synthesis-challenge."])
def test_public_org_repository_is_allowed(tree, text):
    assert problems_for(text, tree) == []


def test_other_owners_are_not_this_check(tree):
    assert problems_for("see someone/whatever for a related idea", tree) == []


def test_session_url_is_caught(tree):
    assert "session URL" in problems_for("https://claude.ai/code/session_01ABC", tree)


def test_scaffolding_is_caught(tree):
    assert "leftover scaffolding" in problems_for("<!-- describe the decoder here -->", tree)


def test_unticked_checkbox_is_caught(tree):
    assert "leftover scaffolding" in problems_for("- [ ] verified", tree)


def test_arxiv_id_is_not_treated_as_a_path(tree):
    assert problems_for("see quant-ph/9601029 for the original", tree) == []


def test_placeholder_path_is_not_treated_as_a_path(tree):
    assert problems_for("writes `submissions/<id>/decoder.py`", tree) == []


def test_repo_path_inside_a_backticked_command_is_caught(tree):
    assert problems_for("check it with `python3 evaluator/evaluate.py submissions/baseline-x/`", tree) == [
        "path does not exist in this tree"
    ]


def test_command_naming_existing_repo_paths_passes(tree):
    assert problems_for("run `uv run python evaluator/stats.py submissions/baseline-x/`", tree) == []


def test_note_for_an_existing_submission_passes(tree):
    assert problems_for("How baseline-x was tuned.", tree, note_id="baseline-x") == []


def test_note_for_a_missing_submission_is_caught(tree):
    assert problems_for("How it was found.", tree, note_id="no-such-entry") == ["note names no submission"]


# --- CLI ------------------------------------------------------------------------


def test_sample_pr_body_passes_against_the_real_tree(tmp_path):
    body = tmp_path / "body.md"
    body.write_text(
        "Checked with `evaluator/evaluate.py` against `suite/suite.json`; the baselines are\n"
        "`baselines/baselines.py`, and the rules are in `RULES.md`.\n"
    )
    r = run("--files", "--body-file", body)
    assert r.returncode == 0, r.stdout
    assert "prose check ok" in r.stdout


TEMPLATE = ROOT / ".github" / "pull_request_template.md"

# What a contributor writes in place of each placeholder of the template. The
# entry is an existing one, so the filled-in body cites a path the real tree has.
TEMPLATE_FILLS = {
    "<the idea it tests, what it does that the entries on the board do not, and which regime's record it aims at: "
    "`general` or `instance_specific`>": "Ordered-statistics post-processing at a higher order, for the `general` record.",
    "**Decoder:** `<module>:<attribute>`": "**Decoder:** `decoder:Decoder`",
    "`general` or `instance_specific`, and why": "`general`: it reads only the detector error model",
    "`<track>.<code>` for each task": "`qldpc-memory.72-12-6` for each task",
    "<what the decoder does, in a sentence or two>": "Belief propagation with ordered-statistics post-processing.",
    "--decoder <module>:<attribute>": "--decoder decoder:Decoder",
    "--regime <regime>": "--regime general",
    "<none, or the model and tool, also recorded in provenance.agent_model and provenance.agent_harness>": "none",
    "submissions/<id>": "submissions/baseline-bposd0",
}


def _template_without_comment():
    body = TEMPLATE.read_text()
    start, end = body.find("<!--"), body.find("-->")
    return body[:start] + body[end + 3:] if start >= 0 else body


def test_untouched_pull_request_template_is_refused():
    r = run("--files", "--body-file", TEMPLATE)
    assert r.returncode == 1, r.stdout
    assert "unfilled pull request template placeholder" in r.stdout


def test_filled_in_pull_request_template_passes(tmp_path):
    # The trap this guards against: a contributor who fills in every field and
    # keeps the template's guidance must not be refused for the guidance itself.
    body = _template_without_comment()
    for placeholder, fill in TEMPLATE_FILLS.items():
        assert placeholder in body, f"template no longer carries {placeholder!r}; update TEMPLATE_FILLS"
        body = body.replace(placeholder, fill)
    path = tmp_path / "body.md"
    path.write_text(body)
    r = run("--files", "--body-file", path)
    assert r.returncode == 0, r.stdout
    assert "prose check ok" in r.stdout


def _filled_template(*, skip=()):
    body = _template_without_comment()
    for placeholder, fill in TEMPLATE_FILLS.items():
        if placeholder not in skip:
            body = body.replace(placeholder, fill)
    return body


def test_every_template_placeholder_is_known():
    # A `<...>` span the template gains must be added to TEMPLATE_FILLS, which then requires the rule in
    # verify/check_prose.py to catch it (test_each_unfilled_template_placeholder_is_caught). Without this,
    # a new placeholder is left in a filled-in body and the prose check passes it.
    left = re.findall(r"<[^<>\n]*>", _filled_template())
    assert left == [], f"the template carries placeholders TEMPLATE_FILLS does not know: {left}"


@pytest.mark.parametrize("placeholder", list(TEMPLATE_FILLS))
def test_each_unfilled_template_placeholder_is_caught(tmp_path, placeholder):
    path = tmp_path / "body.md"
    path.write_text(_filled_template(skip=(placeholder,)))
    r = run("--files", "--body-file", path)
    assert r.returncode == 1, r.stdout
    assert "unfilled pull request template placeholder" in r.stdout


# The partial fills of the Local check line and the restyled fields from the review of #84: each one,
# with every other field filled in, used to pass the prose check.
@pytest.mark.parametrize("old, new", [
    # submissions/<id> left in both commands of the Local check line.
    ("submissions/baseline-bposd0", "submissions/<id>"),
    # --decoder <module>:<attribute> left in the second command once <regime> is filled.
    ("--decoder decoder:Decoder", "--decoder <module>:<attribute>"),
    # The Decoder line unfilled but restyled.
    ("**Decoder:** `decoder:Decoder`", "**Decoder**: `<module>:<attribute>`"),
    ("**Decoder:** `decoder:Decoder`", "Decoder: `<module>:<attribute>`"),
    # The Tasks placeholder without backticks.
    ("`qldpc-memory.72-12-6` for each task", "<track>.<code> for each task"),
    # The training regime left as the template's choice, with ", and why" deleted.
    ("`general`: it reads only the detector error model", "`general` or `instance_specific`"),
])
def test_partial_and_restyled_template_fills_are_caught(tmp_path, old, new):
    body = _filled_template()
    assert old in body
    path = tmp_path / "body.md"
    path.write_text(body.replace(old, new))
    r = run("--files", "--body-file", path)
    assert r.returncode == 1, r.stdout
    assert "unfilled pull request template placeholder" in r.stdout


def test_a_filled_body_may_name_placeholders_elsewhere(tmp_path):
    body = _filled_template() + (
        "\nEach entry lives in `submissions/<id>/`, and the evaluator takes `--decoder <module>:<attribute>`;"
        " the `training_regime` is `general` or `instance_specific`.\n")
    path = tmp_path / "body.md"
    path.write_text(body)
    r = run("--files", "--body-file", path)
    assert r.returncode == 0, r.stdout


@pytest.mark.parametrize("text", ["each entry lives in `submissions/<id>/`",
                                  "run it with `--decoder <module>:<attribute>`",
                                  "set `training_regime` to `general` or `instance_specific`",
                                  "the Local check line runs on `submissions/<id>` and takes `--regime <regime>`"])
def test_placeholders_outside_the_template_are_not_scaffolding(tree, text):
    assert problems_for(text, tree) == []


def _refused(tmp_path, body):
    path = tmp_path / "body.md"
    path.write_text(body)
    r = run("--files", "--body-file", path)
    return r.returncode == 1 and "unfilled pull request template placeholder" in r.stdout, r.stdout


# The Local check commands left as the template has them, with every other field filled in.
_LOCAL_CHECK_UNFILLED = ("submissions/<id>", "--decoder <module>:<attribute>", "--regime <regime>")


# Second review of #94, note 3: the Local check rule no longer depends on the label's styling.
@pytest.mark.parametrize("old, new", [
    ("**Local check:**", "Local check:"),
    ("**Local check:**", "**Local checks:**"),
    ("**Local check:**", "__Local check:__"),
    ("**Local check:** ", "**Local check:**\n\n"),
])
def test_an_unfilled_local_check_is_caught_however_its_label_is_styled(tmp_path, old, new):
    body = _filled_template(skip=_LOCAL_CHECK_UNFILLED)
    assert old in body
    refused, out = _refused(tmp_path, body.replace(old, new))
    assert refused, out


# Note 3, continued: placeholders left in the correctly labelled paragraph, written another way.
@pytest.mark.parametrize("old, new", [
    ("submissions/baseline-bposd0", "submissions/<id>/"),
    ("--decoder decoder:Decoder", "--decoder=<module>:<attribute>"),
    ("--decoder decoder:Decoder", "--decoder  <module>:<attribute>"),
    ("--regime general", "--regime=<regime>"),
])
def test_a_rewritten_placeholder_in_the_local_check_is_caught(tmp_path, old, new):
    body = _filled_template()
    assert old in body
    refused, out = _refused(tmp_path, body.replace(old, new))
    assert refused, out


# Note 4: the same gap in the other fields, closed by one rule for any `<...>` outside code and for
# code spans made of placeholders alone, rather than a pattern per field.
@pytest.mark.parametrize("old, new", [
    ("**Decoder:** `decoder:Decoder`", "**Decoder:** <module>:<attribute>"),
    ("**Decoder:** `decoder:Decoder`", "**Decoder (entry point):** `<module>:<attribute>`"),
    ("`qldpc-memory.72-12-6` for each task", "`<track>.<code>` per task"),
    ("Belief propagation with ordered-statistics post-processing.", "<what the decoder does>"),
    ("Ordered-statistics post-processing at a higher order, for the `general` record.", "<the idea>"),
    ("**AI assistance:** none", "**AI assistance:** <none>"),
    # Escaped or written as entities, a placeholder still renders as one.
    ("**AI assistance:** none", "**AI assistance:** \\<none\\>"),
    ("**AI assistance:** none", "**AI assistance:** &lt;none&gt;"),
    ("**AI assistance:** none", "**AI assistance:** `<the model and tool>`"),
])
def test_a_shortened_or_unstyled_placeholder_in_another_field_is_caught(tmp_path, old, new):
    body = _filled_template()
    assert old in body
    refused, out = _refused(tmp_path, body.replace(old, new))
    assert refused, out


@pytest.mark.parametrize("extra", [
    # Paths, flags and single words with a placeholder, in code.
    "Each entry lives in `submissions/<id>/`, its note in `notes/<id>.md`, and `<id>` is lowercase.",
    "The evaluator takes `--decoder <module>:<attribute>` and `--regime <regime>`; see `refs/pull/<n>/head`.",
    "```sh\npython evaluator/evaluate.py checks --submission submissions/<id> --decoder <module>:<attribute>\n```",
    # Markup GitHub renders, an autolink, an e-mail address and comparisons.
    "<details>\n<summary>Timings</summary>\n\nAll under the cap.<br>\n</details>",
    "See <https://unitaryfoundation.github.io/decoder-challenge/> for the board.",
    "Co-Authored-By: A Person <a.person@example.org>",
    "The LFR is p < 0.01 here and 3 > 2 there, with p<0.05 on the smaller code.",
    "The table uses <sub>subscripts</sub> and <code>inline code</code>.",
    # A placeholder-only spec named mid-paragraph, as the description of #84 did, is not a field.
    "Prose that names `submissions/<id>/` or a `<module>:<attribute>` decoder spec elsewhere still passes.",
])
def test_a_filled_body_with_ordinary_angle_brackets_passes(tmp_path, extra):
    path = tmp_path / "body.md"
    path.write_text(_filled_template() + "\n" + extra + "\n")
    r = run("--files", "--body-file", path)
    assert r.returncode == 0, r.stdout


def test_a_trusted_change_body_naming_placeholders_in_code_passes(tmp_path):
    path = tmp_path / "body.md"
    path.write_text(
        "The prose check now refuses a `<...>` span outside code. The **Local check** paragraph of a\n"
        "submission's description still names `submissions/<id>` in its commands, and `cli/decoder.py pr <id>`\n"
        "fills each `**Label:**` field of `.github/pull_request_template.md`. A label written as\n"
        "`**Local check:**` or `Local checks:` is found, and `--decoder=<module>:<attribute>` in it is refused.\n")
    r = run("--files", "--body-file", path)
    assert r.returncode == 0, r.stdout


def test_placeholders_in_a_note_are_not_the_body_rule(tree):
    # The template's placeholders are a PR body's: a note may name them in its prose.
    assert problems_for("Each entry is a <module>:<attribute> pair; <the idea> comes first.", tree) == []


# Note 6: a field directly under the Local check paragraph, with no blank line between, is not part of it.
def test_a_field_under_the_local_check_paragraph_is_not_part_of_it(tmp_path):
    body = _filled_template().replace(
        "\n\n**AI assistance:**",
        "\n**Notes:** the decoder is named as `--decoder <module>:<attribute>` in general.\n\n**AI assistance:**")
    assert "**Notes:**" in body
    path = tmp_path / "body.md"
    path.write_text(body)
    r = run("--files", "--body-file", path)
    assert r.returncode == 0, r.stdout


# Note 5: the Local check search is linear in the body's length. A body near GitHub's cap made of
# repeated labels took 2.7 s with the earlier pattern, against 0.07 s for a normal body.
@pytest.mark.parametrize("unit", ["**Local check:** x ", "**Local check:** x\n", "Local check: <a\n", "`a", "<a"])
def test_the_placeholder_rules_are_linear_in_the_body(tmp_path, unit):
    import time

    body = unit * (64_600 // len(unit))
    start = time.perf_counter()
    check_prose.check_text(body, check_prose.BODY_LABEL, str(tmp_path), [], body=True)
    assert time.perf_counter() - start < 1.5


@pytest.mark.parametrize(
    "cited, why",
    [
        ("/Users/x/foo.py", "absolute local path"),
        ("receipts/x.json", "gitignored working output cited as evidence"),
    ],
)
def test_sample_pr_body_fails_against_the_real_tree(tmp_path, cited, why):
    body = tmp_path / "body.md"
    body.write_text(f"Checked with `evaluator/evaluate.py`; evidence in {cited}\n")
    r = run("--files", "--body-file", body)
    assert r.returncode == 1
    assert f"PR body: {why}" in r.stdout
    assert cited in r.stdout


def test_body_problem_is_labelled_and_points_at_the_pr_description(tmp_path):
    body = tmp_path / "body.md"
    body.write_text("Research note: `notes/no-such-entry.md`\n")
    r = run("--root", tmp_path, "--files", "--body-file", body)
    assert r.returncode == 1
    assert "PR body:" in r.stdout
    assert "editing the PR body" in r.stdout


def test_file_only_problem_does_not_blame_the_pr_body(tmp_path):
    note = tmp_path / "n.md"
    note.write_text("Built with `tools/bp_wrap.py`\n")
    r = run("--root", tmp_path, "--files", note)
    assert r.returncode == 1
    assert "editing the PR body" not in r.stdout


def test_note_citing_gitignored_output_fails_end_to_end(tmp_path):
    (tmp_path / "submissions" / "baseline-x").mkdir(parents=True)
    (tmp_path / "notes").mkdir()
    (tmp_path / "notes" / "baseline-x.md").write_text("evidence in `receipts/run1/` see https://example.com\n")
    r = run("--root", tmp_path, "--files", "notes/baseline-x.md")
    assert r.returncode == 1
    assert "gitignored working output" in r.stdout


def test_template_is_exempt_and_bare_root_passes(tmp_path):
    (tmp_path / "notes").mkdir()
    (tmp_path / "notes" / "TEMPLATE.md").write_text("<!-- fill in --> TODO\n")
    r = run("--root", tmp_path, "--files", "notes/TEMPLATE.md")
    assert r.returncode == 0, r.stdout


def test_diff_with_no_notes_directories_passes(tmp_path):
    """notes/ and fieldnotes/ need not exist: a PR that adds neither has nothing to check."""
    git(tmp_path, "init", "-q")
    git(tmp_path, "symbolic-ref", "HEAD", "refs/heads/main")
    (tmp_path / "README.md").write_text("x\n")
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-q", "-m", "base")
    git(tmp_path, "checkout", "-q", "-b", "feature")
    (tmp_path / "submissions" / "e").mkdir(parents=True)
    (tmp_path / "submissions" / "e" / "decoder.py").write_text("x\n")
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-q", "-m", "add")
    r = run("--root", tmp_path, "--base", "main", "--pr-author", "t")
    assert r.returncode == 0, r.stdout
    assert "0 file(s) checked" in r.stdout
    r = run("--root", tmp_path, "--all")
    assert r.returncode == 0, r.stdout


def test_bad_base_fails_closed(tmp_path):
    git(tmp_path, "init", "-q")
    r = run("--root", tmp_path, "--base", "no-such-ref")
    assert r.returncode == 1
    assert "failing closed" in r.stdout


def test_all_sweeps_committed_prose_only_and_report_groups_by_target(tmp_path):
    git(tmp_path, "init", "-q")
    for entry in ("a", "b", "c"):
        (tmp_path / "submissions" / entry).mkdir(parents=True)
    (tmp_path / "notes").mkdir()
    (tmp_path / "notes" / "a.md").write_text("built with `verify/missing.py`\n")
    (tmp_path / "notes" / "b.md").write_text("clean\n")
    (tmp_path / "notes" / "c.md").write_text("uncommitted, with `verify/missing.py`\n")
    git(tmp_path, "add", "notes/a.md", "notes/b.md")
    git(tmp_path, "commit", "-q", "-m", "x")
    report = tmp_path / "report.md"
    r = run("--root", tmp_path, "--all", "--report", report)
    assert r.returncode == 1
    assert "notes/a.md" in r.stdout and "notes/c.md" not in r.stdout
    body = report.read_text()
    assert "over 2 committed" in body
    assert "1 problem(s) in 1 file(s)" in body
    assert "`verify/missing.py` in 1 file(s): `notes/a.md`" in body


# --- fieldnote attribution --------------------------------------------------------


def fieldnote_repo(tmp_path, text, modify=False):
    git(tmp_path, "init", "-q")
    git(tmp_path, "symbolic-ref", "HEAD", "refs/heads/main")
    (tmp_path / "README.md").write_text("x\n")
    if modify:
        (tmp_path / "fieldnotes").mkdir()
        (tmp_path / "fieldnotes" / "2026-12-01-x.md").write_text('---\nauthor: "@someone"\n---\n\nold\n')
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-q", "-m", "base")
    git(tmp_path, "checkout", "-q", "-b", "feature")
    (tmp_path / "fieldnotes").mkdir(exist_ok=True)
    (tmp_path / "fieldnotes" / "2026-12-01-x.md").write_text(text)
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-q", "-m", "note")
    return run("--root", tmp_path, "--base", "main", "--pr-author", "Alice")


def test_added_fieldnote_crediting_the_pr_author_passes(tmp_path):
    r = fieldnote_repo(tmp_path, '---\ntitle: x\nauthor: "@alice"\n---\n\nA finding.\n')
    assert r.returncode == 0, r.stdout


def test_added_fieldnote_crediting_someone_else_fails(tmp_path):
    r = fieldnote_repo(tmp_path, '---\nauthor: "@bob"\n---\n\nA finding.\n')
    assert r.returncode == 1
    assert "fieldnote author does not match the PR author" in r.stdout


def test_added_fieldnote_without_frontmatter_fails(tmp_path):
    r = fieldnote_repo(tmp_path, "A finding.\n")
    assert r.returncode == 1
    assert "fieldnote has no frontmatter" in r.stdout


def test_modified_fieldnote_is_exempt_from_attribution(tmp_path):
    r = fieldnote_repo(tmp_path, '---\nauthor: "@someone"\n---\n\nold, typo fixed\n', modify=True)
    assert r.returncode == 0, r.stdout


# --- the allow-list over added lines and commit messages ---

def _git_repo(tmp_path):
    import subprocess

    root = tmp_path / "repo"
    root.mkdir()

    def git(*a):
        subprocess.run(["git", *a], cwd=root, check=True, capture_output=True)

    git("init", "-q", "-b", "main")
    git("config", "user.email", "t@example.org")
    git("config", "user.name", "t")
    (root / "README.md").write_text("# r\n")
    git("add", "-A")
    git("commit", "-qm", "base")
    git("switch", "-qc", "pr")
    return root, git


def _run_diff_mode(root):
    return check_prose.main(["--root", str(root), "--base", "main"])


def test_added_line_naming_an_unlisted_repository_is_refused(tmp_path, capsys):
    root, git = _git_repo(tmp_path)
    (root / "verify").mkdir()
    (root / "verify" / "x.py").write_text(f"# copied from {UNLISTED_REPO}\nx = 1\n")
    git("add", "-A")
    git("commit", "-qm", "add x")
    assert _run_diff_mode(root) == 1
    out = capsys.readouterr().out
    assert "verify/x.py (added line)" in out and f"{UNLISTED_REPO}" in out


def test_submission_provenance_naming_an_unlisted_repository_is_refused(tmp_path, capsys):
    root, git = _git_repo(tmp_path)
    d = root / "submissions" / "entry"
    d.mkdir(parents=True)
    (d / "submission.json").write_text('{"provenance": {"source_repository": '
                                       f'"https://github.com/{UNLISTED_REPO}"}}}}\n')
    git("add", "-A")
    git("commit", "-qm", "add entry")
    assert _run_diff_mode(root) == 1
    assert "submissions/entry/submission.json (added line)" in capsys.readouterr().out


def test_commit_message_naming_an_unlisted_repository_is_refused(tmp_path, capsys):
    root, git = _git_repo(tmp_path)
    (root / "a.md").write_text("plain\n")
    git("add", "-A")
    git("commit", "-qm", f"Port the check from {UNLISTED_REPO}")
    assert _run_diff_mode(root) == 1
    out = capsys.readouterr().out
    assert "message" in out and f"{UNLISTED_REPO}" in out


def test_public_names_other_owners_and_weights_pass(tmp_path, capsys):
    root, git = _git_repo(tmp_path)
    (root / "a.md").write_text("Copied from unitaryfoundation/qldpc-challenge; see someone/private-thing.\n")
    d = root / "submissions" / "entry"
    d.mkdir(parents=True)
    (d / "w.npz").write_text(f"PK\n{UNLISTED_REPO}\n")
    git("add", "-A")
    git("commit", "-qm", "Copy from unitaryfoundation/qldpc-challenge")
    assert _run_diff_mode(root) == 0, capsys.readouterr().out


def test_lines_already_on_the_base_are_not_rescanned(tmp_path, capsys):
    root, git = _git_repo(tmp_path)
    git("switch", "-q", "main")
    (root / "old.md").write_text(f"from {UNLISTED_REPO}\n")
    git("add", "-A")
    git("commit", "-qm", "old")
    git("switch", "-q", "pr")
    git("merge", "-q", "main", "-m", "merge main")
    (root / "new.md").write_text("fresh\n")
    git("add", "-A")
    git("commit", "-qm", "new")
    # The base is main's tip: only the PR's own lines and commits count.
    assert _run_diff_mode(root) == 0, capsys.readouterr().out


def test_an_unknown_base_fails_closed_for_the_line_scan(tmp_path, capsys):
    root, git = _git_repo(tmp_path)
    assert check_prose.main(["--root", str(root), "--base", "no-such-ref"]) == 1


def test_a_bare_private_name_is_caught_by_its_hash(tree, monkeypatch):
    import hashlib

    fake = "secret-" + "project"
    monkeypatch.setattr(check_prose, "PRIVATE_NAME_SHA256",
                        frozenset({hashlib.sha256(fake.encode()).hexdigest()}))
    assert problems_for(f"as specified in {fake}, section 4", tree) == ["names a repository that is not listed as public"]
    assert problems_for(f"see {fake.upper()}.", tree) == ["names a repository that is not listed as public"]
    assert problems_for(f"see {fake}-mirror and my-{fake}", tree) == []


def test_the_private_name_hashes_are_well_formed():
    assert all(len(h) == 64 and int(h, 16) >= 0 for h in check_prose.PRIVATE_NAME_SHA256)


# Built at runtime, so no added line of this file carries the reference itself.
@pytest.mark.parametrize("text", ["see internal-notes" + "#18 for the plan", "tracked in Some-Repo" + "#4."])
def test_bare_issue_reference_to_an_unlisted_repository_is_refused(tree, text):
    assert problems_for(text, tree) == ["names a repository that is not listed as public"]


@pytest.mark.parametrize("text", ["fixed in qldpc-challenge#12067", "see unitaryfoundation/mitiq#3", "C# code",
                                  "PR #4 and issue #18 here", "see https://github.com/quantumlib/Cirq/pull/1",
                                  "compared run" + "#1 with experiment" + "#2"])
def test_listed_and_local_references_pass(tree, text):
    assert problems_for(text, tree) == []



def test_a_github_merge_line_names_a_branch_not_a_repository():
    import check_prose as C
    org = "unitary" + "foundation"  # built at runtime, so this file names no repository itself
    line = f"Merge pull request #14 from {org}/claude/workflows\n\nAdd the workflows"
    assert C.unlisted_repositories(line)  # read raw, the owner and branch look like a repository
    cleaned = C.GITHUB_MERGE_LINE.sub(r"\1<owner>/\2", line)
    assert C.unlisted_repositories(cleaned) == []
    assert "claude/workflows" in cleaned  # the branch text is still there to scan
    # A repository named anywhere else in the message is still caught.
    named = cleaned + f"\nSee {org}/some-private-repo for details."
    assert C.unlisted_repositories(C.GITHUB_MERGE_LINE.sub(r"\1<owner>/\2", named))
