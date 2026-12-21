"""The official workflow's gating, read from official.yml as text (no YAML parser in the test env)."""

import pathlib
import re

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
