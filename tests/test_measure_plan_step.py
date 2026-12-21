"""The measure workflow's plan step, run through bash as the runner runs it, sets every output."""

import os
import pathlib
import subprocess

import re
import textwrap

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
TEXT = (ROOT / ".github" / "workflows" / "measure.yml").read_text()


def plan_step_script():
    """The `run: |` block of the plan job's step `p`, read as text (the tests have no YAML parser)."""
    lines = TEXT.splitlines()
    start = next(i for i, line in enumerate(lines) if line.strip() == "- id: p")
    run = next(i for i in range(start, len(lines)) if lines[i].strip() == "run: |")
    indent = len(lines[run + 1]) - len(lines[run + 1].lstrip())
    body = []
    for line in lines[run + 1:]:
        if line.strip() and len(line) - len(line.lstrip()) < indent:
            break
        body.append(line)
    return textwrap.dedent("\n".join(body)) + "\n"


def declared_outputs():
    block = TEXT.split("  plan:", 1)[1].split("    steps:", 1)[0]
    return set(re.findall(r"^      (\w+): \$\{\{ steps\.p\.outputs", block, re.M))


def run_plan_step(phase, tmp_path):
    out = tmp_path / "out"
    out.write_text("")
    env = dict(os.environ, INPUT_PHASE="", REF_NAME=f"measure/{phase}-1", GITHUB_OUTPUT=str(out))
    subprocess.run(["bash", "-e", "-c", plan_step_script()], env=env, cwd=ROOT, check=True)
    return dict(line.split("=", 1) for line in out.read_text().splitlines())


@pytest.mark.parametrize("phase, reads, stage", [("sweep", "true", "screen"), ("tune", "false", ""),
                                                 ("timing", "false", "")])
def test_the_plan_step_sets_every_output(phase, reads, stage, tmp_path):
    out = run_plan_step(phase, tmp_path)
    declared = declared_outputs()
    assert len(declared) == 8 and declared <= set(out), declared - set(out)
    assert out["phase"] == phase and out["reads_runs"] == reads and out["stage"] == stage
    if phase == "sweep":
        assert out["source_run"] and out["timing_run"] and out["timing_run_2"] == ""
