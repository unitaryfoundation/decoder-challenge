"""The official workflow's gating, read from official.yml as text (no YAML parser in the test env)."""

import json
import os
import pathlib
import re
import shutil
import subprocess
import textwrap

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent

WF = (pathlib.Path(__file__).resolve().parent.parent / ".github" / "workflows" / "official.yml").read_text()


def job(name):
    m = re.search(rf"^  {re.escape(name)}:\n(.*?)(?=^  [a-z][a-z0-9-]*:\n|\Z)", WF, re.M | re.S)
    assert m, name
    return m.group(1)


def test_a_failed_instance_specific_decode_holds_the_verdict_until_it_is_rerun():
    # A failed is-a or is-b is a gap, never a loss: decide-a and final wait for its rerun.
    for st, consumer in (("a", "decide-a"), ("b", "final")):
        body = job(consumer)
        assert f"needs.is-{st}.result != 'failure'" in body
        assert f"needs.plan-is-{st}.result != 'failure'" in body
        assert f"plan-is-{st}, is-{st}]" in body


def test_instance_specific_decodes_are_planned_after_the_reruns_from_the_plan():
    for st, ST in (("a", "A"), ("b", "B")):
        plan = job(f"plan-is-{st}")
        assert f"needs: [prepare, dnf-{st}, rerun-{st}]" in plan
        assert f"needs.rerun-{st}.result != 'failure'" in plan
        assert "name: candidate" in plan
        assert f"leader-is --results results --stage {ST} --plan candidate/plan.json" in plan
        assert f"fromJSON(needs.plan-is-{st}.outputs.matrix)" in job(f"is-{st}")
        assert "leader-is" not in job(f"dnf-{st}")


def test_ci_runs_one_task_under_the_calibrated_cap():
    tests = (pathlib.Path(__file__).resolve().parent.parent / ".github" / "workflows" / "tests.yml").read_text()
    step = tests.split("evaluator smoke run with the calibrated cap")[1].split("- uses:")[0]
    command = [l for l in step.splitlines() if not l.strip().startswith("#")]
    assert "evaluate.py task" in step and not any("--cap-seconds" in l for l in command)
    assert '["cap_calibration"]' in step


def test_preflight_warns_on_a_timeout_and_fails_on_a_crash():
    pre = (pathlib.Path(__file__).resolve().parent.parent / ".github" / "workflows" / "preflight.yml").read_text()
    assert 'c["dnf"] and c.get("timed_out")' in pre and "::warning::" in pre
    assert "the decoder did not finish" in pre


def test_missing_checks_json_fails_the_checks_job():
    # cmd_checks writes checks.json for every decoder failure; a missing file is an evaluator
    # or host error, which must fail the job rather than record an attempt as failed checks.
    line = next(l for l in WF.splitlines() if "out/checks.json" in l and "GITHUB_OUTPUT" in l)
    assert "exists()" not in line


def test_no_job_holds_two_decoders_near_the_cap():
    # The claimant's job runs it alone; the reigning record decodes the same shots in leader-a/leader-b.
    assert "--claimant-only --out out ;;" in WF.split("stage-a|stage-b)")[1].split(";;")[0] + ";;"
    leader = WF.split("leader-a|leader-b)")[1].split(";;")[0]
    assert "--leader-only" in leader and '--inputs-from "results/$TASK.$stage"' in leader
    assert "needs.leader-a.result != 'failure'" in job("decide-a")
    assert "needs.leader-b.result != 'failure'" in job("final")
    assert "stage-a" in job("leader-a") and "stage-b" in job("leader-b")


def test_prepare_checks_the_records_bindings_on_main():
    # Every later job loads reigning records from main, so the bindings are checked before the claim is planned.
    prepare = job("prepare")
    step = prepare.index("python3 verify/check_result_bindings.py --root .")
    assert step < prepare.index("evaluator/official.py prepare")
    assert "continue-on-error" not in prepare


def test_publish_checks_the_pins_before_it_writes_and_re_pins_only_the_board():
    publish = job("publish")
    first_check = publish.index("python3 verify/check_validator_integrity.py --root .")
    for write in ("gh release", "official.py publish", "git commit", "git push", "gh pr create"):
        assert first_check < publish.index(write), write
    assert "check_validator_integrity.py --update\n" not in publish
    repin = publish.index("check_validator_integrity.py --update --only board/leaders.json")
    assert repin < publish.rindex("python3 verify/check_validator_integrity.py --root .") < publish.index("git commit")


WORKFLOWS = pathlib.Path(__file__).resolve().parent.parent / ".github" / "workflows"
# The status checks branch protection requires on main, and the workflow each comes from.
REQUIRED = {"checks": "pr-checks.yml", "tests": "tests.yml", "gonogo": "gonogo.yml", "build": "suite.yml"}


def test_publish_dispatches_every_required_check_on_the_results_branch():
    # A pull request opened with the workflow token starts no pull_request workflow.
    publish = job("publish")
    assert "actions: write" in publish
    after = publish[publish.index("gh pr create"):]
    assert 'gh workflow run pr-checks.yml --repo "$GITHUB_REPOSITORY" --ref "$branch" -f pr_number="$number"' in after
    loop = re.search(r"for wf in ([^;]+); do", after).group(1).split()
    assert sorted(loop + ["pr-checks.yml"]) == sorted(REQUIRED.values())
    for name, wf in REQUIRED.items():
        text = (WORKFLOWS / wf).read_text()
        assert re.search(r"^  workflow_dispatch:", text, re.M), wf
        assert re.search(rf"^  {name}:\n", text, re.M), (wf, name)
        assert "github.event_name == 'pull_request'\n" not in text.split(f"\n  {name}:\n")[1].split("\n  steps:")[0]


def test_a_dispatched_checks_run_judges_only_the_named_pull_requests_head():
    text = (WORKFLOWS / "pr-checks.yml").read_text()
    job_text = text.split("\n  checks:\n", 1)[1].split("\n  sweep:\n", 1)[0]
    assert "github.event_name == 'workflow_dispatch'" in job_text
    for check in ('"head.sha": os.environ["GITHUB_SHA"]', '"state": "open"', '"head.repo": os.environ["GITHUB_REPOSITORY"]'):
        assert check in job_text
    assert 'merge --quiet --no-edit "origin/$base"' in job_text


# The prepare job's guards, run through bash as the runner runs them, with a fake gh.

def step_script(marker):
    """The `run: |` block of the prepare step whose `- name:` or `- id:` line is ``marker``."""
    lines = job("prepare").splitlines()
    start = next(i for i, line in enumerate(lines) if line.strip() == marker)
    run = next(i for i in range(start, len(lines)) if lines[i].strip() == "run: |")
    indent = len(lines[run + 1]) - len(lines[run + 1].lstrip())
    body = []
    for line in lines[run + 1:]:
        if line.strip() and len(line) - len(line.lstrip()) < indent:
            break
        body.append(line)
    return textwrap.dedent("\n".join(body)) + "\n"


FAKE_GH = """#!/bin/sh
# Records its arguments, and answers `gh pr list --json ... --jq FILTER` from $FAKE_PRS through jq.
printf '%s\\n' "$*" >> "$FAKE_LOG"
[ -n "$FAKE_FAIL" ] && exit 1
while [ $# -gt 0 ]; do
  if [ "$1" = "--jq" ]; then filter="$2"; fi
  shift
done
printf '%s' "$FAKE_PRS" | jq -r "$filter"
"""


def run_guard(tmp_path, claims, prs, fail=False):
    (tmp_path / "bin").mkdir(exist_ok=True)
    gh = tmp_path / "bin" / "gh"
    gh.write_text(FAKE_GH)
    gh.chmod(0o755)
    (tmp_path / "candidate").mkdir(exist_ok=True)
    (tmp_path / "candidate" / "plan.json").write_text(json.dumps({"claims": claims}))
    env = dict(os.environ, PATH=f"{tmp_path / 'bin'}:{os.environ['PATH']}", GH_TOKEN="t",
               GITHUB_REPOSITORY="o/r", FAKE_PRS=json.dumps(prs), FAKE_LOG=str(tmp_path / "gh.log"),
               FAKE_FAIL="1" if fail else "")
    script = step_script("- name: no results pull request is pending")
    p = subprocess.run(["bash", "-e", "-o", "pipefail", "-c", script], env=env, cwd=tmp_path,
                       capture_output=True, text=True)
    log = (tmp_path / "gh.log").read_text() if (tmp_path / "gh.log").exists() else ""
    return p.returncode, p.stdout, log


needs_jq = pytest.mark.skipif(shutil.which("jq") is None, reason="the fake gh applies --jq with jq")
CLAIM = ["qldpc-memory.72-12-6"]


@needs_jq
def test_a_claiming_run_waits_for_an_open_results_pull_request(tmp_path):
    prs = [{"number": 70, "headRefName": "docs/readme"}, {"number": 81, "headRefName": "results/foo-123"}]
    code, out, log = run_guard(tmp_path, CLAIM, prs)
    assert code == 1 and "#81 results/foo-123" in out and "#70" not in out
    assert "pr list" in log and "--state open" in log and "--limit 1000" in log


@needs_jq
def test_a_fork_pull_request_on_a_results_branch_does_not_hold_a_claiming_run(tmp_path):
    # Anyone can open a fork PR from a branch named results/...; only this repository's own count.
    prs = [{"number": 90, "headRefName": "results/spoof", "isCrossRepository": True},
           {"number": 91, "headRefName": "results/foo-123", "isCrossRepository": False}]
    code, out, log = run_guard(tmp_path, CLAIM, prs)
    assert code == 1 and "#91 results/foo-123" in out and "#90" not in out
    assert "isCrossRepository" in log
    code, out, _ = run_guard(tmp_path, CLAIM, prs[:1])
    assert code == 0, out


@needs_jq
def test_a_claiming_run_starts_when_no_results_pull_request_is_open(tmp_path):
    code, out, log = run_guard(tmp_path, CLAIM, [{"number": 70, "headRefName": "docs/results-page"}])
    assert code == 0, out


def test_a_run_with_no_claim_is_not_held(tmp_path):
    code, out, log = run_guard(tmp_path, [], [{"number": 81, "headRefName": "results/foo-123"}])
    assert code == 0 and log == ""


def test_the_results_guard_fails_closed_when_gh_fails(tmp_path):
    code, out, _ = run_guard(tmp_path, CLAIM, [], fail=True)
    assert code == 1 and "failing closed" in out


def test_the_guard_runs_after_the_plan_and_before_the_candidate_is_handed_on():
    prepare = job("prepare")
    assert "pull-requests: read" in prepare
    assert prepare.index("evaluator/official.py prepare") < prepare.index("no results pull request is pending") \
        < prepare.index("actions/upload-artifact")
    assert "continue-on-error" not in prepare


def test_the_rerun_override_is_a_maintainer_input_off_by_default():
    inputs = WF.split("workflow_dispatch:", 1)[1].split("\npermissions:", 1)[0]
    rerun = inputs.split("      rerun:\n", 1)[1]
    assert "type: boolean" in rerun and "default: false" in rerun
    assert WF.count("--rerun") == 1 and WF.count("inputs.rerun") == 1
    assert "RERUN: ${{ inputs.rerun }}" in job("prepare")


def run_plan(tmp_path, rerun):
    sub = ROOT / "submissions" / "baseline-bplsd0"
    cand = tmp_path / "candidate" / "submissions" / "my-decoder"
    shutil.copytree(sub, cand)
    doc = json.loads((cand / "submission.json").read_text())
    doc.update(submission_id="my-decoder", authors=["@alice"])
    doc.pop("baseline")
    (cand / "submission.json").write_text(json.dumps(doc, indent=1, ensure_ascii=False) + "\n")
    (tmp_path / "evaluator").symlink_to(ROOT / "evaluator")
    out = tmp_path / "out"
    out.write_text("")
    env = dict(os.environ, SID="my-decoder", SHA="ab" * 20, RERUN=rerun, GITHUB_OUTPUT=str(out))
    p = subprocess.run(["bash", "-e", "-o", "pipefail", "-c", step_script("- id: plan")], env=env, cwd=tmp_path,
                       capture_output=True, text=True)
    return p, out.read_text()


def test_the_plan_step_writes_the_matrix_and_passes_no_rerun_by_default(tmp_path):
    p, out = run_plan(tmp_path, "false")
    assert p.returncode == 0, p.stderr
    assert json.loads(out.split("matrix=", 1)[1])["include"]
    assert json.loads((tmp_path / "candidate" / "plan.json").read_text())["rerun"] is False


def test_the_plan_step_passes_the_rerun_input_and_logs_it(tmp_path):
    p, out = run_plan(tmp_path, "true")
    # my-decoder has no result on main, so prepare refuses the rerun, and the step fails.
    assert p.returncode != 0 and "no result to rerun" in p.stderr
    assert "::warning::the rerun input is set" in p.stdout and "matrix=" not in out
