"""The official workflow's gating, read from official.yml as text (no YAML parser in the test env)."""

import functools
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import textwrap

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent

WF = (pathlib.Path(__file__).resolve().parent.parent / ".github" / "workflows" / "official.yml").read_text()


@functools.cache
def job(name):
    m = re.search(rf"^  {re.escape(name)}:\n(.*?)(?=^  [a-z][a-z0-9-]*:\n|\Z)", WF, re.M | re.S)
    assert m, name
    return m.group(1)


# GitHub's rule for when a job runs, applied to the conditions in official.yml. An `if:` with no status function,
# or no `if:`, means success(), and success() is false when any job up the whole needs chain was skipped, failed or
# cancelled, not only a direct one. Run 51219276147 skipped a planned stage-b that way, after a skipped rerun-a.

JOBS = re.findall(r"^  ([a-z][a-z0-9-]*):\n    (?:runs-on|needs|if):", WF.split("\njobs:\n", 1)[1], re.M)
# The jobs that run only when an earlier job's matrix plans them, with that job.
PLANNER = {"leader-a": "prepare", "early-stop-a": "prepare", "held-out": "prepare", "reported": "prepare", "rerun-a": "dnf-a", "is-a": "plan-is-a", "stage-b": "decide-a", "rerun-b": "dnf-b", "is-b": "plan-is-b"}
EXTRAS = {"held-out", "reported"}  # what no verdict reads
B_JOBS = {"stage-b", "leader-b", "dnf-b", "rerun-b", "plan-is-b", "is-b"}


@functools.cache
def needs(name):
    m = re.search(r"^    needs: \[?([^]\n]+)\]?$", job(name), re.M)
    return [n.strip() for n in m[1].split(",")] if m else []


@functools.cache
def ancestors(name):
    return {a for n in needs(name) for a in {n} | ancestors(n)}


@functools.cache
def condition(name):
    m = re.search(r"^    if: (?:>-\n((?:      .*\n)+)|(.*)\n)", job(name), re.M)
    return " ".join((m[1] or m[2]).split()) if m else ""


def job_runs(name, results, outputs, cancelled=False, shared=""):
    """Whether GitHub starts the job, given the results and outputs of the jobs before it. `shared` is the input a
    run of official-baselines.yml passes; a run started by hand has none."""
    expr = condition(name)
    implicit = not re.search(r"\b(always|cancelled|failure|success)\(\)", expr)
    if implicit and (cancelled or any(results[a] != "success" for a in ancestors(name))):
        return False
    if not expr:
        return True
    assert set(re.findall(r"needs\.([a-z-]+)\.", expr)) <= set(needs(name)), f"{name} reads a job it does not need"

    def first(matrix):
        include = json.loads(matrix)["include"]  # an empty output is an error here, as fromJSON('') is
        return include[0] if include else None

    code = re.sub(r"fromJSON\(([^()]+)\)\.include\[0\]", r"first(\1)", expr)
    code = re.sub(r"needs\.([a-z-]+)\.outputs\.(\w+)", r"output('\1', '\2')", code)
    code = re.sub(r"needs\.([a-z-]+)\.result", r"results['\1']", code)
    code = code.replace("inputs.shared", "shared").replace("&&", " and ").replace("||", " or ").replace("null", "None")
    code = re.sub(r"!(?!=)", " not ", code)
    return bool(eval(code, {"__builtins__": {}}, {
        "results": results, "first": first, "shared": shared, "output": lambda n, k: outputs.get((n, k), ""),
        "always": lambda: True, "cancelled": lambda: cancelled}))


def simulate(planned=frozenset(), checks_pass=True, forced=None, shared=""):
    """{job: result} of a run. `planned`: the jobs of PLANNER that have something to do. `forced`: {job: result}
    for jobs that end otherwise than their condition says (failure, cancelled, or skipped by a bad condition)."""
    results, outputs = {}, {}
    for name in JOBS:
        runs = job_runs(name, results, outputs, shared=shared)
        results[name] = (forced or {}).get(name, "success") if runs else "skipped"
        if results[name] != "success":
            continue
        if name == "early-stop-a":
            outputs[name, "matrix"] = json.dumps({"include": [{"task": "t", "shard": 0}] if "leader-a" in planned else []})
        if name == "checks":
            outputs[name, "passed"] = str(checks_pass).lower()
        if name == "final":
            outputs[name, "extras"] = str(bool(planned & EXTRAS) and checks_pass).lower()
        for target, planner in PLANNER.items():
            if target == "early-stop-a" and name == "prepare":
                # It is planned for a claim, so there is a reigning record to decode. Its own matrix says whether any
                # claim goes on, which here is whether leader-a is planned.
                outputs[name, "early_stop"] = str(target in planned).lower()
                if target in planned:
                    outputs[name, "leader"] = json.dumps({"include": [{"task": "t", "shard": 0}]})
            elif planner == name:
                outputs[name, {"leader-a": "leader", "held-out": "held_out", "reported": "reported"}.get(target, "matrix")] = json.dumps({"include": [{"task": "t", "shard": 0}] if target in planned else []})
    return results


PLANS = [{j for k, j in enumerate(PLANNER) if n >> k & 1} for n in range(2 ** len(PLANNER))]


def expected_jobs(planned):
    out = {"prepare", "checks", "stage-a", "dnf-a", "plan-is-a", "decide-a", "final", "publish"}
    out |= planned & {"leader-a", "early-stop-a", "held-out", "reported", "rerun-a", "is-a"}
    if planned & EXTRAS:
        out |= {"extras"}
    if "stage-b" in planned:
        out |= {"stage-b", "leader-b", "dnf-b", "plan-is-b"} | planned & {"rerun-b", "is-b"}
    return out


def ran(results):
    return {j for j, r in results.items() if r != "skipped"}


def test_the_model_reads_every_job():
    assert set(JOBS) == set(re.findall(r"^  ([a-z][a-z0-9-]*):\n", WF.split("\njobs:\n", 1)[1], re.M))
    assert expected_jobs(set(PLANNER)) == set(JOBS)


def test_a_claim_that_passes_seed_a_gets_seed_b_when_nothing_needed_a_rerun():
    # Run 51219276147: rerun-a and is-a had nothing to do, and decide-a planned stage-b.
    results = simulate({"stage-b"})
    assert results["rerun-a"] == results["is-a"] == "skipped" and results["decide-a"] == "success"
    assert ran(results) == expected_jobs({"stage-b"})


@pytest.mark.parametrize("planned", PLANS, ids=lambda p: "+".join(sorted(p)) or "nothing")
def test_each_job_runs_exactly_when_it_is_planned(planned):
    assert ran(simulate(planned)) == expected_jobs(planned)


@pytest.mark.parametrize("outcome", ["failure", "cancelled", "skipped"])
def test_a_planned_job_that_did_not_succeed_holds_the_verdict(outcome):
    # A gap is never a loss: whatever else is planned, decide-a and final wait for the job's rerun.
    for planned in PLANS:
        for name in expected_jobs(planned) - {"publish", "extras"} - EXTRAS:
            results = simulate(planned, forced={name: outcome})
            if name != "final":
                assert results["final"] == "skipped", (name, planned)
            assert results["publish"] == "skipped", (name, planned)
            if "decide-a" not in ancestors(name) | {name}:
                assert results["decide-a"] == "skipped", (name, planned)


@pytest.mark.parametrize("name", ["reported", "held-out"])
@pytest.mark.parametrize("outcome", ["failure", "cancelled", "skipped"])
def test_a_job_whose_results_are_only_reported_holds_nothing_when_it_fails(name, outcome):
    for planned in PLANS:
        if name in planned:
            results = simulate(planned, forced={name: outcome})
            assert {j: r for j, r in results.items() if j != name} == {
                j: r for j, r in simulate(planned).items() if j != name}
            assert results["extras"] == "success"  # the rest is published, with a gap
    # Neither read nor waited for, by anything that decides or publishes the verdict.
    assert f"needs.{name}" not in WF and name in needs("extras")
    assert not {name, "extras"} & (ancestors("publish") | {"publish"})


def test_the_extras_are_published_after_the_result_and_only_then():
    assert simulate({"held-out"}, forced={"publish": "failure"})["extras"] == "skipped"
    assert "extras" not in ran(simulate({"reported"}, checks_pass=False))
    assert ran(simulate({"reported"}, shared="publish")) == {"final", "publish", "extras"}


def test_no_job_that_decides_or_archives_the_verdict_downloads_the_extras():
    # A run's archive would otherwise depend on which of them had ended by then.
    name, = re.findall(r"^ +name: (.*-\$\{\{ strategy.job-index \}\})$", WF, re.M)
    assert "(github.job == 'held-out' || github.job == 'reported') && 'extras' || 'results'" in name
    patterns = set(re.findall(r"^ +pattern: (.*)$", WF.replace(job("extras"), ""), re.M))
    assert patterns == {"${{ env.MINE }}results-*", "${{ env.MINE }}results-final-*"}
    assert set(re.findall(r"^ +pattern: (.*)$", job("extras"), re.M)) == {"${{ env.MINE }}extras-*", "${{ env.MINE }}results-final-*"}


def test_the_extras_job_runs_mains_scripts_only_and_holds_no_results_branch():
    body = job("extras")
    assert set(re.findall(r"python3? (\S+\.py)", body)) == {"verify/check_validator_integrity.py", "evaluator/official.py"}
    assert "candidate" not in body and "secrets." not in body
    assert body.index("check_validator_integrity.py") < body.index("gh release upload") < body.index("git push")
    assert '--commit "$MAIN_SHA"' in body and 'branch="extras/$SID-$GITHUB_RUN_ID"' in body
    # prepare holds a claiming run for the open branches under results/ alone.
    assert 'startswith("results/")' in job("prepare")


def test_a_shared_run_decodes_first_and_publishes_in_a_second_call():
    early = {"held-out", "reported", "leader-a", "rerun-a"}  # what a baseline, which claims nothing, can have planned
    for planned in PLANS:
        if planned <= early:
            assert ran(simulate(planned, shared="decode")) == expected_jobs(planned) - {"final", "publish", "extras"}
    assert ran(simulate(checks_pass=False, shared="decode")) == {"prepare", "checks", "decide-a"}
    assert ran(simulate(shared="publish")) == {"final", "publish"}
    assert ran(simulate(shared="publish", forced={"final": "failure"})) == {"final"}
    assert simulate(shared="publish", forced={"final": "failure"})["publish"] == "skipped"


def test_an_entry_that_fails_the_checks_is_published_with_no_fresh_shots():
    assert ran(simulate(checks_pass=False)) == {"prepare", "checks", "decide-a", "final", "publish"}


def test_every_job_after_an_optional_one_states_its_own_condition():
    for name in JOBS:
        if ancestors(name) & set(PLANNER):
            assert re.search(r"\b(always|cancelled)\(\)", condition(name)), name


def test_a_cancelled_run_starts_no_more_decodes():
    results = dict.fromkeys(JOBS, "success")
    outputs = {(p, "matrix"): '{"include": [{"task": "t", "shard": 0}]}' for p in PLANNER.values()}
    for name in B_JOBS | {"is-a", "plan-is-a"}:
        assert job_runs(name, results, outputs) and not job_runs(name, results, outputs, cancelled=True), name


def test_only_the_jobs_with_no_earlier_results_go_on_after_a_failed_download():
    # A lost rerun would leave its first try's DNF standing, so any later job stops instead.
    settings = [l.split("continue-on-error:")[1].strip() for l in WF.splitlines() if "continue-on-error:" in l]
    # The other one is publish's App token, which has a fallback and downloads nothing.
    assert settings == ["${{ github.job == 'checks' || github.job == 'stage-a' }}", "true"]
    assert job("publish").count("continue-on-error: true") == 1
    for name in ("checks", "stage-a"):
        assert re.search(r"needs: (prepare|\[prepare, checks\])\n", job(name)), name


def test_instance_specific_decodes_are_planned_after_the_reruns_from_the_plan():
    for st, ST in (("a", "A"), ("b", "B")):
        plan = job(f"plan-is-{st}")
        assert f"needs: [prepare, dnf-{st}, rerun-{st}]" in plan
        assert "name: ${{ env.MINE }}candidate" in plan
        assert f"leader-is --results results --stage {ST} --plan candidate/plan.json" in plan
        assert f"fromJSON(needs.plan-is-{st}.outputs.matrix)" in job(f"is-{st}")
        assert "leader-is" not in job(f"dnf-{st}")


def test_ci_runs_one_task_under_the_calibrated_cap():
    tests = (pathlib.Path(__file__).resolve().parent.parent / ".github" / "workflows" / "tests.yml").read_text()
    step = tests.split("evaluator smoke run with the calibrated cap")[1].split("- uses:")[0]
    command = [l for l in step.splitlines() if not l.strip().startswith("#")]
    assert "evaluate.py task" in step and not any("--cap-seconds" in l for l in command)
    assert '["cap_calibration"]' in step


def _tests_scope(tmp_path, files, event="pull_request", merge=True):
    """The `run` output of tests.yml's first step on a merge commit that brings in `files`."""
    text = (WORKFLOWS / "tests.yml").read_text()
    step = text.split("        id: scope\n", 1)[1].split("        run: |\n", 1)[1].split("\n      - ", 1)[0]
    repo = tmp_path / "repo"

    def git(*args):
        subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.org",
                        "-c", "commit.gpgsign=false", *args], check=True, capture_output=True)
    repo.mkdir()
    git("init", "-q", "-b", "main")
    (repo / "suite.json").write_text("{}")
    git("add", "-A")
    git("commit", "-qm", "base")
    git("switch", "-qc", "pr")
    for name in files:
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text("changed")
    git("add", "-A")
    git("commit", "-qm", "pr", "--allow-empty")
    if merge:
        git("switch", "-q", "main")
        git("merge", "-q", "--no-ff", "-m", "merge", "pr")
    out = tmp_path / "output"
    p = subprocess.run(["bash", "-e", "-c", textwrap.dedent(step)], cwd=repo, capture_output=True, text=True,
                       env=dict(os.environ, EVENT=event, GITHUB_OUTPUT=str(out)))
    return out.read_text().strip() if p.returncode == 0 else "failed"


@pytest.mark.parametrize("files, run", [
    (["submissions/x/decoder.py", "submissions/x/submission.json"], "false"),
    (["board/results/x.json"], "false"),
    (["board/extras/x.json"], "false"),
    (["docs/submissions/x.md"], "false"),
    (["submissions/x/decoder.py", "board/results/x.json"], "false"),
    (["README.md"], "false"),
    (["RULES.md"], "false"),
    (["CONTRIBUTING.md"], "false"),
    (["CITATION.cff"], "false"),
    (["refs.bib"], "false"),
    (["README.md", "CONTRIBUTING.md", "CITATION.cff", "refs.bib"], "false"),
    (["submissions/x/decoder.py", "suite.json"], "true"),
    (["README.md", "suite.json"], "true"),
    (["submissions.py"], "true"), ([], "true")])
def test_only_a_pull_request_that_changes_nothing_but_submissions_skips_the_tests(tmp_path, files, run):
    assert _tests_scope(tmp_path, files) == f"run={run}"


def test_a_push_always_runs_the_tests_and_an_unreadable_diff_fails_the_job(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    assert _tests_scope(tmp_path / "a", ["submissions/x/decoder.py"], event="push") == "run=true"
    assert _tests_scope(tmp_path / "b", ["submissions/x/decoder.py"], merge=False) == "failed"


def test_every_later_step_of_the_tests_job_follows_the_scope_step():
    # The job itself has no `if:`: a required job that is skipped as a whole would count as passed.
    head, steps = (WORKFLOWS / "tests.yml").read_text().split("    steps:\n", 1)
    assert "if:" not in head.split("\njobs:\n", 1)[1]
    steps = re.split(r"(?m)^      - ", steps)[1:]
    assert "actions/checkout@" in steps[0] and "id: scope" in steps[1] and len(steps) > 5
    assert all("steps.scope.outputs.run == 'true'" in s for s in steps[2:])


def test_preflight_warns_on_a_timeout_and_fails_on_a_crash():
    pre = (pathlib.Path(__file__).resolve().parent.parent / ".github" / "workflows" / "preflight.yml").read_text()
    assert 'c["dnf"] and c.get("timed_out")' in pre and "::warning::" in pre
    assert "the decoder did not finish" in pre


def test_missing_checks_json_fails_the_checks_job():
    # cmd_checks writes checks.json for every decoder failure; a missing file is an evaluator
    # or host error, which must fail the job rather than record an attempt as failed checks.
    line = next(l for l in WF.splitlines() if "out/checks.json" in l and "GITHUB_OUTPUT" in l)
    assert "exists()" not in line


def test_every_matrix_leaves_runners_for_other_repositories():
    # The organization's repositories share 60 hosted runners, and GitHub caps one matrix at a time, not a run (#258).
    matrices = [name for name in JOBS if "\n    strategy:\n" in job(name)]
    assert set(matrices) == (set(PLANNER) - {"early-stop-a"}) | {"stage-a", "leader-b"}
    for name in matrices:
        assert re.findall(r"^      max-parallel: (\d+)$", job(name), re.M) == ["20"], name
    assert "at most 20 at once" in (ROOT / "RULES.md").read_text()


def test_no_job_holds_two_decoders_near_the_cap():
    # The claimant's job runs it alone; the reigning record decodes the same shots in leader-a/leader-b.
    assert "--claimant-only --out out ;;" in WF.split("stage-a|stage-b)")[1].split(";;")[0] + ";;"
    leader = WF.split("leader-a|leader-b)")[1].split(";;")[0]
    assert "--leader-only" in leader and '--inputs-from "results/$(unit "$stage")"' in leader
    assert "needs.leader-a.result == 'success'" in job("decide-a")
    assert "needs.leader-b.result == 'success'" in job("final")
    assert "stage-a" in job("leader-a") and "stage-b" in job("leader-b")


def test_prepare_checks_the_records_bindings_on_main():
    # Every later job loads reigning records from main, so the bindings are checked before the claim is planned.
    prepare = job("prepare")
    step = prepare.index("python3 verify/check_result_bindings.py --root .")
    assert step < prepare.index("evaluator/official.py prepare")
    assert "continue-on-error" not in prepare


DUP_STEP = "- name: the decoder is not already on main or in another open pull request"


def test_prepare_refuses_a_decoder_already_on_main_before_the_plan():
    # A pull request's number is not its filing order, so pr-checks may have passed a copy of a decoder that
    # reached main later: prepare compares again, with main as it is now, before any compute is spent.
    prepare = job("prepare")
    step = prepare.index(DUP_STEP)
    assert prepare.index("git archive") < step < prepare.index("evaluator/official.py prepare")
    script = step_script(DUP_STEP)
    assert 'verify/check_pr_duplicates.py --root . --base HEAD --candidate "candidate/submissions/$SID"' in script
    # ... and with the other open pull requests, excluding the run's own (#96, second review, note 3).
    assert '--repo "$GITHUB_REPOSITORY" --pr-number "$PR"' in script
    block = prepare[step:prepare.index("\n      - ", step + 1)]
    assert "GH_TOKEN: ${{ github.token }}" in block and "PR: ${{ inputs.pr_number }}" in block
    # The listing needs the job's read access to pull requests, and nothing more.
    assert "    permissions:\n      contents: read\n      pull-requests: read\n" in prepare


def _git(cwd, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=cwd, check=True,
                   capture_output=True)


_FAKE_GH = """#!/usr/bin/env python3
# Stands in for gh: the open pull requests and their files, as the duplicate check's --jq prints them.
import json, os, sys
url = next(a for a in sys.argv if a.startswith("repos/"))
prs = json.loads(os.environ["FAKE_PRS"])
if "/files" in url:
    n = url.split("/pulls/")[1].split("/")[0]
    print("\\n".join(prs[n]["files"]))
else:
    for n, pr in prs.items():
        print(json.dumps({"number": int(n), "author": "x", "title": "t", "head": pr["head"], "branch": "b",
                          "head_repo": "o/r"}))
"""


def _run_dup_step(tmp_path, sid, others=None):
    """Run the prepare step's duplicate check, with gh stubbed and the other PRs' heads served by origin."""
    others = others or {}
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    (bindir / "gh").write_text(_FAKE_GH)
    (bindir / "gh").chmod(0o755)
    origin = tmp_path / "origin.git"
    if not origin.exists():
        _git(tmp_path, "init", "-q", "--bare", str(origin))
        _git(tmp_path, "remote", "add", "origin", str(origin))
    prs = {"7": {"head": "0" * 40, "files": [f"submissions/{sid}/decoder.py"]}}  # the run's own PR
    for number, (oid, files) in others.items():
        _git(tmp_path, "checkout", "-q", "-B", f"p{number}", "main")
        d = tmp_path / "submissions" / oid
        d.mkdir(parents=True)
        for name, data in files.items():
            (d / name).write_bytes(data)
        _git(tmp_path, "add", "-A", "submissions")
        _git(tmp_path, "commit", "-q", "-m", oid)
        _git(tmp_path, "push", "-q", str(origin), f"HEAD:refs/pull/{number}/head")
        _git(tmp_path, "checkout", "-q", "main")
        prs[str(number)] = {"head": "0" * 40, "files": [f"submissions/{oid}/{n}" for n in files]}
    env = dict(os.environ, SID=sid, PR="7", GITHUB_REPOSITORY="o/r", GH_TOKEN="t", FAKE_PRS=json.dumps(prs),
               PATH=f"{bindir}{os.pathsep}{os.environ['PATH']}")
    return subprocess.run(["bash", "-e", "-o", "pipefail", "-c", step_script(DUP_STEP)],
                          env=env, cwd=tmp_path, capture_output=True, text=True)


def _main_with_baseline(tmp_path):
    sub = ROOT / "submissions" / "baseline-bplsd0"
    shutil.copytree(sub, tmp_path / "submissions" / "baseline-bplsd0")
    shutil.copytree(ROOT / "verify", tmp_path / "verify", ignore=shutil.ignore_patterns("__pycache__"))
    (tmp_path / "evaluator").mkdir()
    shutil.copy(ROOT / "evaluator" / "categories.py", tmp_path / "evaluator")  # what verify/ imports from there
    (tmp_path / "suite").mkdir()
    shutil.copy(ROOT / "suite" / "suite.json", tmp_path / "suite")  # the duplicate check reads the tasks' versions
    (tmp_path / ".gitignore").write_text("candidate/\nbin/\norigin.git/\n")
    _git(tmp_path, "init", "-q", "-b", "main")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "main")
    return sub


def _candidate(tmp_path, sub, sid, change):
    cand = tmp_path / "candidate" / "submissions" / sid
    shutil.copytree(sub, cand)
    for module in cand.glob("*.py"):
        module.write_bytes(module.read_bytes() + change)
    return cand


@pytest.mark.parametrize("sid, change, refused", [
    ("my-decoder", b"", True),  # a copy of an entry on main under a new id
    ("my-decoder", b"# changed\n", False),  # a different decoder
    ("baseline-bplsd0", b"", False),  # a deliberate rerun of the entry itself
])
def test_the_duplicate_step_compares_the_candidate_with_main(tmp_path, sid, change, refused):
    sub = _main_with_baseline(tmp_path)
    _candidate(tmp_path, sub, sid, change)
    p = _run_dup_step(tmp_path, sid)
    assert (p.returncode != 0) == refused, p.stdout + p.stderr
    if refused:
        assert "submissions/baseline-bplsd0/ on the board" in p.stdout
    else:
        assert "or in the 0 other open PR(s)" in p.stdout  # its own PR, #7, is not another


def test_the_duplicate_step_stops_on_another_open_pr_with_the_same_decoder(tmp_path):
    # Two open PRs with one decoder could both pass if both runs were prepared before either merged: prepare
    # stops on the other one whatever the numbers, here a higher one, until a maintainer picks one.
    sub = _main_with_baseline(tmp_path)
    cand = _candidate(tmp_path, sub, "my-decoder", b"# mine\n")
    copy = {f.name: f.read_bytes() for f in cand.iterdir()}
    p = _run_dup_step(tmp_path, "my-decoder", {30: ("copy-1", copy)})
    assert p.returncode == 1, p.stdout + p.stderr
    assert "submissions/copy-1/ in open PR #30" in p.stdout and "a maintainer picks one" in p.stdout.lower()
    # A different decoder in another open PR does not stop it.
    other = dict(copy, **{n: d + b"# other\n" for n, d in copy.items() if n.endswith(".py")})
    tmp2 = tmp_path / "second"
    tmp2.mkdir()
    sub = _main_with_baseline(tmp2)
    _candidate(tmp2, sub, "my-decoder", b"# mine\n")
    p = _run_dup_step(tmp2, "my-decoder", {30: ("other-1", other)})
    assert p.returncode == 0, p.stdout + p.stderr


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


def _results_body(tmp_path, moved, deliberate, previous="", app="false"):
    """The results pull request's body, as the publish step builds it, with gh pr create stubbed."""
    publish = job("publish")
    block = publish[publish.index("# The body of the results pull request"):publish.index("gh pr create")]
    script = textwrap.dedent(block) + 'printf "%s" "$body"\n'
    env = dict(os.environ, APP=app, moved=moved, deliberate=deliberate, previous=previous, PR="40", SID="s",
               RUN_URL="https://example.org/run/2", commit="c" * 40, tree="d" * 64)
    return subprocess.run(["bash", "-e", "-c", script], env=env, cwd=tmp_path,
                          capture_output=True, text=True, check=True).stdout


def test_publish_dispatches_no_workflow_and_tells_the_maintainer_to_approve_the_runs(tmp_path):
    # A workflow_dispatch run does not count toward required status checks, and a dispatched pr-checks run
    # shared the pull request's concurrency group, so it could cancel the pull request's own run. The results
    # pull request's pull_request runs wait for a maintainer's approval instead, and its body says so.
    publish = job("publish")
    assert "actions: write" not in publish
    assert "gh workflow run" not in publish
    assert 'gh pr create --base main --head "$branch" --title "Official result: $SID" --body "$body"' in publish
    body = _results_body(tmp_path, "false", "false")
    assert "Merge pull request #40 at that commit" in body
    assert "a maintainer closes and reopens this pull request" in body
    assert "Approving the waiting runs does not help: checks never runs that way." in body
    # The exact list, so dropping one check from it fails here ("required checks" alone would match checks).
    assert "(checks, tests, gonogo, build)" in body
    assert set(REQUIRED) == {"checks", "tests", "gonogo", "build"}


def test_a_moved_record_tells_the_maintainer_to_merge_the_submission_before_the_runs(tmp_path):
    body = _results_body(tmp_path, "true", "false")
    assert "re-pins board/leaders.json" in body
    # The approval sentence itself orders the steps: merge #40, then close and reopen; not approve first.
    approve = body[body.index("Opened by github-actions[bot]"):]
    assert approve.index("merge pull request #40 first") < approve.index("close and reopen this pull request")
    assert "Do not approve the waiting workflow runs before that" in approve
    assert "approve the waiting workflow runs on this pull request, or" not in body
    assert "(checks, tests, gonogo, build)" in approve


@pytest.mark.parametrize("moved", ["false", "true"])
def test_a_deliberate_rerun_has_no_merge_step_and_names_the_run_it_replaces(tmp_path, moved):
    # The submission's pull request merged with the first run: a rerun's body has nothing to merge first.
    body = _results_body(tmp_path, moved, "true", previous="https://example.org/run/1")
    assert "deliberate rerun" in body and "replaces the result of the earlier official run https://example.org/run/1" in body
    assert "previous_run_url" in body
    assert "Merge pull request" not in body and "merge pull request #40 first" not in body
    assert "is already merged" in body
    assert "a maintainer closes and reopens this pull request" in body


@pytest.mark.parametrize("deliberate", ["false", "true"])
@pytest.mark.parametrize("moved", ["false", "true"])
def test_a_pull_request_of_the_app_asks_for_no_close_and_reopen_unless_the_checks_ran_too_early(tmp_path, moved, deliberate):
    body = _results_body(tmp_path, moved, deliberate, previous="https://example.org/run/1", app="true")
    assert "Its required checks (checks, tests, gonogo, build) start by themselves." in body
    assert "github-actions[bot]" not in body and "waiting" not in body
    # Everything before the sentences on how the checks start is the same on both paths.
    today = _results_body(tmp_path, moved, deliberate, previous="https://example.org/run/1")
    common = today[:today.index(" Opened by github-actions[bot]")]
    assert body.startswith(common)
    if (moved, deliberate) == ("true", "false"):
        assert "merge pull request #40 first and this one after it" in body
        assert "If they started before pull request #40 was merged, they fail: merge it, then close and reopen" in body
    else:
        assert "reopen" not in body


def test_the_app_token_is_minted_after_the_archive_and_used_for_the_push_and_the_pull_request_only():
    publish = job("publish")
    steps = re.split(r"^      - ", publish, flags=re.M)
    mint, = [s for s in steps if "actions/create-github-app-token@" in s]
    assert re.search(r"uses: actions/create-github-app-token@[0-9a-f]{40} # v", mint)
    assert "if: vars.RESULTS_APP_CLIENT_ID != ''\n" in mint  # not set up: skipped, and its outputs are empty
    assert "continue-on-error: true\n" in mint  # no token: the result still arrives, with the workflow token
    # This repository only, and these two permissions only (with none named, the token gets all the App has).
    assert "owner: ${{ github.repository_owner }}\n" in mint
    assert "repositories: ${{ github.event.repository.name }}\n" in mint
    assert re.findall(r"^ +(permission-\S+: \S+)$", mint, re.M) == ["permission-contents: write",
                                                                   "permission-pull-requests: write"]
    assert [s for s in steps if "steps.app." in s] == [steps[-1]] and steps[-2] == mint
    assert "git push" in steps[-1] and "gh pr create" in steps[-1] and "gh release" not in steps[-1]
    assert "GH_TOKEN: ${{ steps.app.outputs.token || github.token }}\n" in steps[-1]
    assert "APP: ${{ steps.app.outputs.token != '' }}\n" in steps[-1]
    archive, = [s for s in steps if "gh release create" in s]
    assert "GH_TOKEN: ${{ github.token }}\n" in archive


def test_only_publish_can_read_the_app_key():
    publish = job("publish")
    assert "    environment:\n      name: official-results\n      deployment: false\n" in publish
    everything = {p.name: p.read_text() for p in WORKFLOWS.glob("*.yml")}
    assert publish in everything["official.yml"]
    everything["official.yml"] = everything["official.yml"].replace(publish, "")
    # A called workflow gets no secret its caller does not pass. The call that decodes passes none.
    everything["official.yml"] = everything["official.yml"].replace(
        "    secrets:\n      RESULTS_APP_PRIVATE_KEY:\n        required: false\n", "")
    before, call = everything["official-baselines.yml"].split("\n  publish:\n")
    passed = "    secrets:\n      RESULTS_APP_PRIVATE_KEY: ${{ secrets.RESULTS_APP_PRIVATE_KEY }}\n"
    assert call.endswith(passed) and "shared: publish\n" in call and "shared: decode\n" in before
    everything["official-baselines.yml"] = before + call.removesuffix(passed)
    for name, text in everything.items():
        assert "RESULTS_APP" not in text and "official-results" not in text, name
        assert "secrets: inherit" not in text and "toJSON(secrets)" not in text, name
    # publish runs main's scripts only: nothing from the candidate, which it reads as data.
    assert set(re.findall(r"python3? (\S+\.py)", re.sub(r'--notes ".*"', "", publish))) == {
        "verify/check_validator_integrity.py", "evaluator/official.py"}
    assert "candidate/submissions" not in publish


def test_nothing_a_results_branch_or_pull_request_starts_can_start_an_official_run():
    # The App's push and pull request fire events, unlike the workflow token's.
    on = {p.name: p.read_text().split("\non:\n", 1)[1].split("\npermissions:", 1)[0] for p in WORKFLOWS.glob("*.yml")}
    assert re.findall(r"^  (\w+):", on["official.yml"], re.M) == ["workflow_call", "workflow_dispatch"]
    assert re.findall(r"^  (\w+):", on["official-baselines.yml"], re.M) == ["workflow_dispatch"]
    assert {n for n, p in ((p.name, p.read_text()) for p in WORKFLOWS.glob("*.yml"))
            if "workflows/official.yml\n" in p} == {"official-baselines.yml"}
    started = {n for n, text in on.items() if re.search(r"^  pull_request(_target)?:", text, re.M)}
    assert started == {*REQUIRED.values(), "preflight.yml"}
    assert 'paths: ["submissions/**"]' in on["preflight.yml"]  # a results pull request changes none
    for name, text in on.items():
        push = re.search(r"^  push:\n((?:    .*\n?)*)", text, re.M)
        assert not push or any(f"branches: [{b}]" in push[1] for b in ('main', '"measure/**"', '"scout/**"')), name
    for p in WORKFLOWS.glob("*.yml"):
        assert "gh workflow run official" not in p.read_text(), p.name


def test_contributing_names_the_environment_and_credentials_the_workflow_reads():
    text = (ROOT / "CONTRIBUTING.md").read_text().split("### The results App", 1)[1].split("\n### ", 1)[0]
    for name in ("official-results", "RESULTS_APP_CLIENT_ID", "RESULTS_APP_PRIVATE_KEY"):
        assert f"`{name}`" in text and name in job("publish")


def test_publish_reads_the_rerun_flag_and_the_previous_run_for_the_body():
    publish = job("publish")
    assert "get('rerun')" in publish and "get('previous_run_url')" in publish
    assert publish.index("official.py publish") < publish.index("get('previous_run_url')")


def test_the_required_checks_run_on_pull_requests_and_publish_dispatches_none_of_them():
    for name, wf in REQUIRED.items():
        text = (WORKFLOWS / wf).read_text()
        on = text.split("\non:\n", 1)[1].split("\npermissions:", 1)[0]
        # pr-checks runs its checks job on pull_request_target (issue #75), the others on pull_request.
        assert re.search(r"^  pull_request_target:" if wf == "pr-checks.yml" else r"^  pull_request:", on, re.M), wf
        assert re.search(rf"^  {name}:\n", text, re.M), (wf, name)
        # Only publish ever dispatched these two; gonogo and suite keep their own manual trigger.
        if wf in ("pr-checks.yml", "tests.yml"):
            assert "workflow_dispatch" not in on, wf
    checks = (WORKFLOWS / "pr-checks.yml").read_text()
    assert "inputs.pr_number" not in checks
    # Kept for the duplicate check, which lists the other open pull requests (#96).
    assert "      pull-requests: read" in checks
    assert "    if: github.event_name == 'pull_request_target'\n" in checks


def test_contributing_documents_the_maintainers_approval_of_a_results_pull_request():
    text = (ROOT / "CONTRIBUTING.md").read_text()
    section = text.split("## Results and reigning records", 1)[1].split("\n## ", 1)[0]
    assert "has to close and reopen it" in section and "closes and reopens the results pull request" in section
    assert "a results pull request gets no `checks` run at all" in section


# The prepare job's guards, run through bash as the runner runs them, with a fake gh.

def step_script(marker, of="prepare"):
    """The `run: |` block of the step of job ``of`` whose `- name:` or `- id:` line is ``marker``."""
    lines = job(of).splitlines()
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
               GITHUB_REPOSITORY="o/r", SID="my-decoder", FAKE_PRS=json.dumps(prs), FAKE_LOG=str(tmp_path / "gh.log"),
               FAKE_FAIL="1" if fail else "")
    script = step_script("- name: no results pull request is pending")
    p = subprocess.run(["bash", "-e", "-o", "pipefail", "-c", script], env=env, cwd=tmp_path,
                       capture_output=True, text=True)
    log = (tmp_path / "gh.log").read_text() if (tmp_path / "gh.log").exists() else ""
    return p.returncode, p.stdout, log


needs_jq = pytest.mark.skipif(shutil.which("jq") is None, reason="the fake gh applies --jq with jq")
CLAIM = ["qldpc-memory.72-12-6"]


LEDGER = "board/attempts.json"


def _results_pr(number, sid, *more):
    files = [{"path": f} for f in (f"board/results/{sid}.json", *more)]
    return {"number": number, "headRefName": f"results/{sid}-123", "isCrossRepository": False, "files": files}


@needs_jq
@pytest.mark.parametrize("files, held", [
    ([{"path": "board/results/foo.json"}], False),  # from a run with no claim: no ledger, no leaders
    ([{"path": "board/results/foo.json"}, {"path": LEDGER}], True),
    ([{"path": "board/leaders.json"}], True),
    ([], True),  # files unknown: fail closed
    (None, True),
])
def test_a_claiming_run_does_not_wait_for_the_result_of_an_unclaimed_run(tmp_path, files, held):
    code, out, _ = run_guard(tmp_path, CLAIM, [dict(_results_pr(81, "foo"), files=files)])
    assert code == held and ("#81" in out) == held, out


@needs_jq
@pytest.mark.parametrize("claims", [[], ["qldpc-memory.72-12-6"]])
def test_any_run_waits_for_an_open_result_of_its_own_id(tmp_path, claims):
    # Two runs of one id: the second starts once the first is done, and must not draw again before it is merged.
    near = [_results_pr(80, "my-decoder-2"), _results_pr(81, "not-my-decoder")]
    code, out, _ = run_guard(tmp_path, claims, near)
    assert code == 0, out
    code, out, _ = run_guard(tmp_path, claims, [*near, _results_pr(82, "my-decoder")])
    assert code == 1 and "#82 results/my-decoder-123" in out and "#80" not in out and "#81" not in out


PUBLISHED_STEP = "- name: this run has not published its result yet"


def run_published_guard(tmp_path, prs, fail=False, marker=PUBLISHED_STEP, of="publish"):
    (tmp_path / "bin").mkdir()
    gh = tmp_path / "bin" / "gh"
    gh.write_text(FAKE_GH)
    gh.chmod(0o755)
    env = dict(os.environ, PATH=f"{tmp_path / 'bin'}:{os.environ['PATH']}", GH_TOKEN="t", GITHUB_REPOSITORY="o/r",
               GITHUB_RUN_ID="123", SID="my-decoder", FAKE_PRS=json.dumps(prs), FAKE_LOG=str(tmp_path / "gh.log"),
               FAKE_FAIL="1" if fail else "")
    p = subprocess.run(["bash", "-e", "-o", "pipefail", "-c", step_script(marker, of)], env=env,
                       cwd=tmp_path, capture_output=True, text=True)
    return p.returncode, p.stdout, (tmp_path / "gh.log").read_text()


@needs_jq
@pytest.mark.parametrize("fork, refused", [(False, True), (True, False)])
def test_publish_stops_when_this_run_has_a_results_pull_request(tmp_path, fork, refused):
    code, out, log = run_published_guard(tmp_path, [{"number": 82, "isCrossRepository": fork}])
    assert code == refused and ("#82" in out) == refused, out
    assert "--head results/my-decoder-123 " in log and "--state all" in log


@needs_jq
def test_a_run_publishes_its_extras_once(tmp_path):
    for n, (prs, fail, refused) in enumerate([([], False, False), ([{"number": 82, "isCrossRepository": False}], False, True),
                                              ([{"number": 82, "isCrossRepository": True}], False, False), ([], True, True)]):
        d = tmp_path / str(n)
        d.mkdir()
        code, out, log = run_published_guard(d, prs, fail, "- name: this run has not published its extras yet", "extras")
        assert code == refused, out
        assert "--head extras/my-decoder-123 " in log and "--state all" in log


@needs_jq
def test_publish_goes_on_when_this_run_has_no_results_pull_request(tmp_path):
    # Also a rerun after publish itself failed: the archive may be there, but no result names it yet.
    code, out, _ = run_published_guard(tmp_path, [])
    assert code == 0, out


def test_the_published_guard_fails_closed_and_runs_before_the_archive_is_replaced(tmp_path):
    code, out, _ = run_published_guard(tmp_path, [], fail=True)
    assert code == 1 and "failing closed" in out
    publish = job("publish")
    assert publish.index(PUBLISHED_STEP) < publish.index("official.py archive") < publish.index("gh release upload")


def _group(unclaimed, sid):
    """The concurrency group GitHub computes: `a && b || c` as in its expressions, on a boolean input."""
    expr = re.search(r"^  group: \$\{\{ (.*) \}\}$", WF, re.M).group(1)
    expr = expr.removeprefix("inputs.shared && format('official-shared-{0}-{1}', inputs.shared, inputs.submission_id) || ")
    m = re.fullmatch(r"inputs\.unclaimed && format\('([^']+)', inputs\.submission_id\) \|\| '([^']+)'", expr)
    return m[1].replace("{0}", sid) if unclaimed else m[2]


def test_unclaimed_runs_queue_per_id_and_all_others_in_one_line():
    assert _group(False, "a") == _group(False, "b") == "official"
    assert _group(True, "a") == _group(True, "a") != _group(True, "b")
    assert "official" not in {_group(True, sid) for sid in ("", "a", "official")}
    # A typed input with a default: a dispatch that says nothing joins the one line.
    unclaimed = WF.split("\n      unclaimed:\n", 1)[1].split("\npermissions:", 1)[0]
    assert "        type: boolean\n        default: false\n" in unclaimed


@needs_jq
def test_a_claiming_run_waits_for_an_open_results_pull_request(tmp_path):
    prs = [{"number": 70, "headRefName": "docs/readme"}, _results_pr(81, "foo", LEDGER)]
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


@needs_jq
def test_a_run_with_no_claim_is_not_held(tmp_path):
    code, out, _ = run_guard(tmp_path, [], [_results_pr(81, "foo"), _results_pr(82, "bar", LEDGER)])
    assert code == 0 and "claims no task" in out


@pytest.mark.parametrize("claims", [[], ["qldpc-memory.72-12-6"]])
def test_the_results_guard_fails_closed_when_gh_fails(tmp_path, claims):
    code, out, _ = run_guard(tmp_path, claims, [], fail=True)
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


def run_plan(tmp_path, rerun, unclaimed="false", claim_tasks="", **fields):
    sub = ROOT / "submissions" / "baseline-bplsd0"
    cand = tmp_path / "candidate" / "submissions" / "my-decoder"
    shutil.copytree(sub, cand)
    doc = json.loads((cand / "submission.json").read_text())
    version = json.loads((ROOT / "suite" / "suite.json").read_text())["version"]
    doc.update(submission_id="my-decoder", authors=["@alice"], challenge_version=version,
               task_ids=[f"{t.split('@')[0]}@{version}" for t in doc["task_ids"]], **fields)
    doc.pop("baseline")
    (cand / "submission.json").write_text(json.dumps(doc, indent=1, ensure_ascii=False) + "\n")
    (tmp_path / "evaluator").symlink_to(ROOT / "evaluator")
    out = tmp_path / "out"
    out.write_text("")
    env = dict(os.environ, SID="my-decoder", SHA="ab" * 20, RERUN=rerun, UNCLAIMED=unclaimed, CLAIM_TASKS=claim_tasks,
               GITHUB_OUTPUT=str(out))
    p = subprocess.run(["bash", "-e", "-o", "pipefail", "-c", step_script("- id: plan")], env=env, cwd=tmp_path,
                       capture_output=True, text=True)
    return p, out.read_text()


def test_the_plan_step_writes_the_matrix_and_passes_no_rerun_by_default(tmp_path):
    p, out = run_plan(tmp_path, "false")
    assert p.returncode == 0, p.stderr
    outputs = dict(line.split("=", 1) for line in out.splitlines())
    assert json.loads(outputs["matrix"])["include"]
    assert json.loads(outputs["leader"]) == {"include": []}  # it claims nothing, so no reigning record is decoded
    assert json.loads(outputs["held_out"])["include"] and json.loads(outputs["reported"])["include"]
    assert json.loads((tmp_path / "candidate" / "plan.json").read_text())["rerun"] is False


def test_the_plan_step_passes_the_rerun_input_and_logs_it(tmp_path):
    p, out = run_plan(tmp_path, "true")
    # my-decoder has no result on main, so prepare refuses the rerun, and the step fails.
    assert p.returncode != 0 and "no result to rerun" in p.stderr
    assert "::warning::the rerun input is set" in p.stdout and "matrix=" not in out


def test_the_plan_step_passes_the_tasks_a_merged_entry_now_claims(tmp_path):
    p, out = run_plan(tmp_path, "false", claim_tasks="a $(touch x) b")
    # Passed on as one argument, and read by prepare alone.
    assert p.returncode != 0 and "--claim-tasks: name one or more of the entry's tasks" in p.stderr and "matrix=" not in out
    assert not (tmp_path / "x").exists()
    assert "CLAIM_TASKS: ${{ inputs.claim_tasks }}\n" in job("prepare") and WF.count("inputs.claim_tasks") == 1


@pytest.mark.parametrize("unclaimed", ["true", ""])
def test_the_plan_step_refuses_a_claim_outside_the_claiming_queue(tmp_path, unclaimed):
    p, out = run_plan(tmp_path, "false", unclaimed, claims=["qldpc-memory.72-12-6"])
    assert p.returncode != 0 and "start it again without the unclaimed input" in p.stderr and "matrix=" not in out
    (tmp_path / "b").mkdir()
    p, out = run_plan(tmp_path / "b", "false", "true")
    assert p.returncode == 0 and "matrix=" in out, p.stderr
    assert "UNCLAIMED: ${{ inputs.unclaimed }}\n" in job("prepare")


# ---------------------------------------------------------------- DNF reruns, run through bash

ROOT = pathlib.Path(__file__).resolve().parent.parent


def run_block(text, marker):
    """The `run: |` block of the first step at or after the line `marker`, dedented (no YAML parser)."""
    lines = text.splitlines()
    start = next(i for i, line in enumerate(lines) if line.strip() == marker)
    run = next(i for i in range(start, len(lines)) if lines[i].strip() == "run: |")
    indent = len(lines[run + 1]) - len(lines[run + 1].lstrip())
    body = []
    for line in lines[run + 1:]:
        if line.strip() and len(line) - len(line.lstrip()) < indent:
            break
        body.append(line)
    return textwrap.dedent("\n".join(body)) + "\n"


def test_dnf_a_and_dnf_b_wait_for_the_leader_and_read_the_plan():
    for st, ST in (("a", "A"), ("b", "B")):
        body = job(f"dnf-{st}")
        assert f"needs: [prepare, stage-{st}, {'early-stop-a, ' if st == 'a' else ''}leader-{st}]" in body and "name: ${{ env.MINE }}candidate" in body
        assert f"dnf --results results --stage {ST} --plan candidate/plan.json" in body


def test_the_dnf_step_lists_a_leader_dnf_for_its_rerun(tmp_path):
    res = tmp_path / "results"
    for suffix, decoders in (("", {"claimant": {"dnf": False}}), ("-leader", {"leader": {"dnf": True}})):
        d = res / f"qldpc-memory.72-12-6.A{suffix}"
        d.mkdir(parents=True)
        (d / "result.json").write_text(json.dumps({"task": "qldpc-memory.72-12-6", "decoders": decoders}))
    (tmp_path / "candidate").mkdir()
    (tmp_path / "candidate" / "plan.json").write_text(json.dumps({"claims": ["qldpc-memory.72-12-6"]}))
    (tmp_path / "evaluator").symlink_to(ROOT / "evaluator")
    (tmp_path / "verify").symlink_to(ROOT / "verify")
    out = tmp_path / "out"
    out.write_text("")
    script = run_block(WF.split("\n  dnf-a:\n", 1)[1], "- id: m")
    subprocess.run(["bash", "-e", "-c", script], env=dict(os.environ, GITHUB_OUTPUT=str(out)), cwd=tmp_path, check=True)
    matrix = json.loads(out.read_text().split("matrix=", 1)[1])
    assert matrix == {"include": [{"task": "qldpc-memory.72-12-6", "shard": 0, "role": "leader"}]}


@pytest.mark.parametrize("role, mode", [("claimant", "--claimant-only"), ("leader", "--leader-rerun"), ("", None)])
def test_the_rerun_job_reruns_the_decode_that_was_dnf(tmp_path, role, mode):
    # The evaluate step as rerun-a runs it, with `python` stubbed: the plan reads go to the real
    # interpreter, and the evaluator call is recorded instead of run.
    (tmp_path / "candidate").mkdir()
    (tmp_path / "candidate" / "plan.json").write_text(json.dumps(
        {"decoder": "dec:decoder", "training_regime": "general", "tasks": ["qldpc-memory.72-12-6"]}))
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    log = tmp_path / "calls"
    stub = bin_ / "python"
    stub.write_text(f'#!/bin/bash\nif [ "$1" = -c ]; then exec "{sys.executable}" "$@"; fi\n'
                    f'printf "%s\\n" "$*" >> "{log}"\n')
    stub.chmod(0o755)
    script = run_block(WF, "id: evaluate")
    env = dict(os.environ, PATH=f"{bin_}:{os.environ['PATH']}", JOB="rerun-a", TASK="qldpc-memory.72-12-6",
               ROLE=role, SID="my-decoder", GITHUB_OUTPUT=str(tmp_path / "gh-out"))
    p = subprocess.run(["bash", "-e", "-c", script], env=env, cwd=tmp_path, capture_output=True, text=True)
    if mode is None:
        assert p.returncode != 0 and "unknown rerun role" in p.stdout
        assert not log.exists()
        return
    assert p.returncode == 0, p.stderr
    call = log.read_text().strip()
    assert call.startswith("evaluator/evaluate.py task ") and f" {mode} " in call
    assert '--inputs-from results/qldpc-memory.72-12-6.A' in call and "--stage A" in call


@pytest.mark.parametrize("protocol, runs, want", [(False, None, ""), (True, 0, " --run 1"), (True, 1, " --run 2")])
def test_the_archive_notes_name_a_fresh_seed_pair_run_for_rescore(tmp_path, protocol, runs, want):
    # The archive step's rescore hint: a fresh-seed-pair run is appended after the runs on main, so it is --run N.
    line = re.search(r"^ *(rerun=\$\(python3 -c .*)$", job("publish"), re.M).group(1)
    assert "'" not in line.split("'", 2)[1]  # no apostrophe inside the single-quoted program
    (tmp_path / "candidate").mkdir()
    (tmp_path / "candidate" / "plan.json").write_text(json.dumps({"protocol_rerun": {"tasks": ["t"]}} if protocol else {}))
    (tmp_path / "board" / "results").mkdir(parents=True)
    rec = {"submission_id": "s"}
    if runs is not None:
        rec["fresh_seed_pair_runs"] = [{}] * runs
    (tmp_path / "board" / "results" / "s.json").write_text(json.dumps(rec))
    p = subprocess.run(["bash", "-e", "-c", line + '\nprintf "%s" "$rerun"'], env=dict(os.environ, SID="s"),
                       cwd=tmp_path, capture_output=True, text=True, check=True)
    assert p.stdout == want
    assert "--envelope board/results/$SID.json$rerun" in job("publish")


def test_every_scoring_job_uses_the_commit_of_main_that_prepare_picked():
    # A merge during a run must not score the claimant and the reigning record with different evaluators.
    prepare = job("prepare")
    assert "main_sha: ${{ steps.main.outputs.sha }}" in prepare
    checkout, record = prepare.index("ref: ${{ inputs.main_sha || 'main' }}\n"), prepare.index("id: main\n")
    assert checkout < record and "run:" not in prepare[checkout:record]  # nothing moves HEAD in between
    names = re.findall(r"^  ([a-z][a-z0-9-]*):\n", WF[WF.index("\njobs:\n"):], re.M)
    assert {"checks", "stage-a", "leader-a", "stage-b", "leader-b", "final"} <= set(names)
    for name in set(names) - {"prepare", "publish", "extras"}:
        body = job(name)
        assert re.search(r"needs: (prepare$|\[prepare, )", body, re.M), name  # else the output is empty
        refs = re.findall(r"^ +ref: (.*)$", body, re.M)
        assert body.count("uses: actions/checkout@") == len(refs), name
        assert refs or "steps: *evaluator" in body, name
        assert set(refs) <= {"${{ needs.prepare.outputs.main_sha }}",
                             "${{ inputs.main_sha || needs.prepare.outputs.main_sha }}"}, name
    # publish and extras add their files to the board as it is on main by then.
    for name in ("publish", "extras"):
        assert re.findall(r"^ +ref: (.*)$", job(name), re.M) == ["main"]


def step(body, start):
    """The shell script of the step of ``body`` that contains ``start``."""
    script = body[body.index(start):].split("        run: |\n", 1)[1]
    return textwrap.dedent(re.match(r"(?: {10}.*\n|\n)+", script).group(0))


def run_step(script, cwd, **env):
    return subprocess.run(["bash", "-e", "-c", script], cwd=cwd, capture_output=True, text=True,
                          env={"PATH": os.environ["PATH"], "HOME": str(cwd), "GITHUB_OUTPUT": str(cwd / "output"), **env})


def git(cwd, *args):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=cwd, check=True,
                          capture_output=True, text=True).stdout.strip()


def test_prepare_records_the_commit_or_stops(tmp_path):
    script = step(job("prepare"), "id: main\n")
    assert run_step(script, tmp_path).returncode != 0  # not a checkout: no empty output
    assert not (tmp_path / "output").exists()
    git(tmp_path, "init", "-q")
    git(tmp_path, "commit", "-q", "--allow-empty", "-m", "a")
    assert run_step(script, tmp_path).returncode == 0
    assert (tmp_path / "output").read_text() == f"sha={git(tmp_path, 'rev-parse', 'HEAD')}\n"


def test_a_run_started_on_another_official_workflow_is_refused(tmp_path):
    script = step(job("prepare"), "name: this workflow is the one on main")
    up, clone = tmp_path / "up", tmp_path / "clone"
    wf = up / ".github" / "workflows" / "official.yml"
    wf.parent.mkdir(parents=True)
    git(up, "init", "-q", "-b", "main")
    git(up, "config", "uploadpack.allowAnySHA1InWant", "true")  # as GitHub allows
    shas = []
    for text, other in (("a", "1"), ("a", "2"), ("b", "2")):
        wf.write_text(text)
        (up / "other").write_text(other)
        git(up, "add", ".")
        git(up, "commit", "-q", "-m", text + other)
        shas.append(git(up, "rev-parse", "HEAD"))
    git(tmp_path, "clone", "-q", "--depth=1", up.as_uri(), str(clone))
    on_main = {"GITHUB_REF": "refs/heads/main"}
    assert run_step(script, clone, GITHUB_SHA=shas[2], **on_main).returncode == 0
    # publish's environment admits main only, so a run on another branch stops before it spends any compute.
    r = run_step(script, clone, GITHUB_SHA=shas[2], GITHUB_REF="refs/heads/patch")
    assert r.returncode == 1 and "start the run on main" in r.stdout
    r = run_step(script, clone, GITHUB_SHA=shas[1], **on_main)
    assert r.returncode == 1 and "start a new run" in r.stdout
    git(up, "reset", "-q", "--hard", shas[1])  # main moved, but not this workflow
    shutil.rmtree(clone)
    git(tmp_path, "clone", "-q", "--depth=1", up.as_uri(), str(clone))
    assert run_step(script, clone, GITHUB_SHA=shas[0], **on_main).returncode == 0


def test_publish_checks_that_every_job_used_the_recorded_commit():
    publish = job("publish")
    assert "MAIN_SHA: ${{ inputs.main_sha || needs.prepare.outputs.main_sha }}" in publish
    assert re.search(r'official\.py archive --results results .*--commit "\$MAIN_SHA"', publish)


@pytest.mark.parametrize("shard, unit", [("0", "T.A"), ("3", "T.A.s03"), ("15", "T.A.s15")])
def test_the_workflow_names_a_shards_results_as_the_evaluator_does(shard, unit):
    sys.path.insert(0, str(ROOT / "evaluator"))
    from shards import unit_name

    line = next(l.strip() for l in WF.splitlines() if l.strip().startswith("unit() {"))
    p = subprocess.run(["bash", "-e", "-c", f'{line}\nunit A'], env=dict(os.environ, TASK="T", SHARD=shard),
                       capture_output=True, text=True, check=True)
    assert p.stdout.strip() == unit == unit_name("T", "A", int(shard))


def test_every_job_whose_decodes_are_archived_keeps_their_error_models():
    script = step_script("- name: evaluate", "checks")
    for name, results in (("held-out", "out"), ("reported", "out"), ("final", "results")):
        part = script.split(f"  {name})\n", 1)[1].split(";;", 1)[0]
        assert f"python evaluator/official.py models --results {results} --out out" in part, name
