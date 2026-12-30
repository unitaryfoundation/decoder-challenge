"""No official result without the container, no verdict from a stalled Docker, and /tmp's options (issue #233).

No Docker: `subprocess.run` or `_docker` is replaced by a stand-in.
"""

import json
import pathlib
import subprocess
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
for d in ("evaluator", "runner"):
    sys.path.insert(0, str(ROOT / d))
import evaluate  # noqa: E402
import sandbox  # noqa: E402

TASK = "surface-memory.49-1-7"
SUITE = evaluate.suite()


# ---------------------------------------------------------------- image="none"

@pytest.fixture
def no_run(monkeypatch):
    monkeypatch.setattr(sandbox, "run", lambda **kw: pytest.fail("the submission ran"))
    monkeypatch.setattr(evaluate, "check_manifest", lambda: None)
    monkeypatch.setattr(evaluate, "check_built", lambda *a: None)


@pytest.mark.parametrize("cmd", [["task", "--regime", "general", "--task", TASK, "--stage", "A"],
                                 ["held-out", "--code", "qldpc-memory.70-10-6"],
                                 ["reported", "--task", "uneven-rates.49-1-7"]])
def test_an_official_run_needs_the_container(tmp_path, no_run, monkeypatch, cmd):
    monkeypatch.setattr(evaluate.held_out, "entry_of", lambda code, pool: {"track": "qldpc-memory", "code": "70-10-6", "p": 0.003})
    monkeypatch.setattr(evaluate.held_out, "tasks", lambda code: [])
    with pytest.raises(SystemExit, match="an official result needs one"):
        evaluate.main([*cmd, "--submission", str(tmp_path), "--decoder", "d:d", "--image", "none", "--out",
                       str(tmp_path / "out")])
    assert not (tmp_path / "out").exists()


def test_a_draft_does_not_and_an_image_is_never_refused():
    evaluate.refuse_unsandboxed("none", True)
    evaluate.refuse_unsandboxed(sandbox.IMAGE, False)


@pytest.mark.parametrize("image, label", [("none", "draft"), (sandbox.IMAGE, "official")])
def test_checks_without_the_container_are_a_draft(tmp_path, monkeypatch, image, label):
    monkeypatch.setattr(evaluate, "check_manifest", lambda: None)
    monkeypatch.setattr(evaluate, "known_answer_check", lambda *a: {"passed": False})
    monkeypatch.setattr(evaluate, "environment", lambda image: {})
    monkeypatch.setattr(evaluate, "smoke_task", lambda *a: "t-z-p")
    monkeypatch.setattr(evaluate, "model_text", lambda tid: "")
    monkeypatch.setattr(evaluate, "TASKS", tmp_path)
    (tmp_path / "t-z-p.stim").write_text("M 0\nDETECTOR rec[-1]")
    monkeypatch.setattr(evaluate.Runner, "run", lambda *a: {"preds": None, "error": "x"})
    evaluate.main(["checks", "--submission", str(tmp_path), "--decoder", "d:d", "--regime", "instance_specific",
                   "--tasks", TASK, "--image", image, "--out", str(tmp_path)])
    assert json.loads((tmp_path / "checks.json").read_text())["label"] == label


# ---------------------------------------------------------------- /tmp

@pytest.mark.parametrize("version, options", [("0.1.0-draft", ""), ("0.1.0", ""), ("0.1.9", ""),
                                              ("0.2.0", ",noexec,nosuid,nodev"), ("1.0.0", ",noexec,nosuid,nodev")])
def test_tmp_names_its_options_from_v0_2(tmp_path, monkeypatch, version, options):
    monkeypatch.setattr(evaluate, "suite", lambda: {**SUITE, "version": version})
    limits = evaluate.Runner("img", tmp_path).limits
    a = sandbox.docker_args(decoder="m:d", submission=tmp_path, inputs=tmp_path, out_volume="v", name="n", **limits)
    assert a[a.index("--tmpfs") + 1] == f"/tmp:rw,size={256 if options else 64}m,mode=1777" + options
    assert ("tmp_options" in limits) is bool(options)


# ---------------------------------------------------------------- a Docker that stalls

class Docker:
    """`docker` as subprocess.run sees it, on a clock of its own. `slow` maps a verb to the seconds each of its
    calls takes, `states` lists what the polls answer: "true", "false" or "" for a failing call."""

    def __init__(self, monkeypatch, states=("false",), slow=None):
        self.now, self.states, self.slow, self.calls = 0.0, list(states), slow or {}, []
        monkeypatch.setattr(subprocess, "run", self.run)
        monkeypatch.setattr(sandbox.time, "monotonic", lambda: self.now)
        monkeypatch.setattr(sandbox.time, "sleep", self.sleep)
        monkeypatch.setattr(sandbox, "_copy_out", lambda holder, out: None)

    def sleep(self, s):
        self.now += s

    def run(self, cmd, timeout, **kw):
        poll = cmd[1] == "inspect" and "Running" in cmd[3]
        verb = "poll" if poll else cmd[1]
        self.calls.append((verb, cmd[-1]))
        took = self.slow.get(verb, 0)
        took = took.pop(0) if isinstance(took, list) else took
        self.now += min(took, timeout)
        if took > timeout:
            raise subprocess.TimeoutExpired(cmd, timeout)
        out = {"run": "cid", "inspect": "0|2026-01-01T00:00:00Z|2026-01-01T00:00:01Z"}.get(verb, "")
        if poll:
            out = self.states.pop(0) if len(self.states) > 1 else self.states[0]
        return subprocess.CompletedProcess(cmd, 1 if poll and not out else 0, out, "")

    def decode(self, tmp_path, timeout_s=100):
        return sandbox.run(timeout_s=timeout_s, decoder="m:d", submission=tmp_path, inputs=tmp_path, out=tmp_path,
                           name="n")


@pytest.mark.parametrize("verb", ["volume", "run", "poll", "kill", "wait", "inspect"])
def test_a_call_that_never_answers_is_an_infrastructure_error(tmp_path, monkeypatch, verb):
    d = Docker(monkeypatch, states=["true"] if verb == "kill" else ["false"], slow={verb: 10**6})
    with pytest.raises(sandbox.DockerTimeout, match="infrastructure error"):
        d.decode(tmp_path)
    assert d.calls[-2:] == [("rm", "n-hold"), ("volume", "n-out")]  # cleaned up all the same


def test_a_worker_whose_start_was_never_confirmed_is_removed_by_name(tmp_path, monkeypatch):
    d = Docker(monkeypatch, slow={"run": [0, 10**6]})
    with pytest.raises(sandbox.DockerTimeout):
        d.decode(tmp_path)
    assert ("rm", "n") in d.calls


def test_a_cleanup_that_never_answers_keeps_the_result(tmp_path, monkeypatch, capsys):
    r = Docker(monkeypatch, slow={"rm": 10**6}).decode(tmp_path)
    assert r["status"] == "exited" and r["exit"] == 0
    assert "docker rm" in capsys.readouterr().err


def test_a_long_run_and_a_slow_pull_are_not_cut_short(tmp_path, monkeypatch):
    d = Docker(monkeypatch, states=["true"] * 50_000 + ["false"], slow={"run": [1500, 60]})
    assert d.decode(tmp_path, timeout_s=13_500)["status"] == "exited"
    assert d.now > 12_500


def test_a_run_past_its_cap_is_still_a_timeout(tmp_path, monkeypatch):
    d = Docker(monkeypatch, states=["true"])
    assert d.decode(tmp_path)["status"] == "timeout"
    assert 100 < d.now <= 100 + 2 * sandbox.POLL_S


def test_a_late_answer_is_asked_again_before_it_times_an_entry_out(tmp_path, monkeypatch):
    # Asked at 0 s, answered at 110 s, past the 100 s cap: the container may have finished in between.
    for second, status in (("false", "exited"), ("true", "timeout")):
        d = Docker(monkeypatch, states=["true", second], slow={"poll": [110, 0]})
        assert d.decode(tmp_path)["status"] == status


def test_polls_that_fail_are_repeated_then_an_infrastructure_error(tmp_path, monkeypatch):
    assert Docker(monkeypatch, states=["true", "", "", "false"]).decode(tmp_path)["status"] == "exited"
    d = Docker(monkeypatch, states=["true", ""])
    with pytest.raises(sandbox.DockerTimeout, match="inspect` failed"):
        d.decode(tmp_path, timeout_s=10_000)
    assert d.now < sandbox.DOCKER_TIMEOUT_S + 5


def test_a_count_that_never_answers_is_an_infrastructure_error(monkeypatch):
    Docker(monkeypatch, slow={"exec": 10**6})
    with pytest.raises(sandbox.DockerTimeout):
        sandbox._count_out("h")


def test_a_stalled_docker_stops_the_checks_and_the_task_with_no_result(tmp_path, monkeypatch):
    def stalled(**kw):
        raise sandbox.DockerTimeout("infrastructure error")

    monkeypatch.setattr(sandbox, "run", stalled)
    with pytest.raises(sandbox.DockerTimeout):
        evaluate.Runner("img", tmp_path).run("s", "d:d", {}, {}, 1)
