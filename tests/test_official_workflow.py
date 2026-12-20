"""The official workflow's gating, read from official.yml as text (no YAML parser in the test env)."""

import pathlib
import re

WF = (pathlib.Path(__file__).resolve().parent.parent / ".github" / "workflows" / "official.yml").read_text()


def job(name):
    m = re.search(rf"^  {re.escape(name)}:\n(.*?)(?=^  [a-z][a-z0-9-]*:\n|\Z)", WF, re.M | re.S)
    assert m, name
    return m.group(1)


def test_a_failed_instance_specific_decode_never_blocks_the_claim():
    # A failed is-a or is-b only means the instance_specific leader is not replaced.
    assert "needs.is-a.result" not in job("decide-a")
    assert "needs.is-b.result" not in job("final")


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
