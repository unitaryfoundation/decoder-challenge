"""The weekly suite and schema drift report, with a planted drift, and the suite workflow step that writes it."""

import hashlib
import json
import os
import pathlib
import shutil
import subprocess
import textwrap

import pytest

import suite_drift_report as R

ROOT = pathlib.Path(__file__).resolve().parent.parent
WORKFLOW = (ROOT / ".github" / "workflows" / "suite.yml").read_text()


def _tree(tmp_path):
    """A copy of the pinned manifest and the vendored schemas, plus a built manifest equal to the pin."""
    (tmp_path / "suite" / "tasks").mkdir(parents=True)
    shutil.copy(ROOT / "suite" / "tasks" / "MANIFEST.json", tmp_path / "suite" / "tasks" / "MANIFEST.json")
    shutil.copytree(ROOT / "schemas", tmp_path / "schemas")
    built = tmp_path / "built-MANIFEST.json"
    shutil.copy(ROOT / "suite" / "tasks" / "MANIFEST.json", built)
    return built


def test_no_drift_means_no_report(tmp_path):
    built = _tree(tmp_path)
    assert R.report(tmp_path, built, "success") is None
    assert R.main(["--root", str(tmp_path), "--built", str(built), "--out", str(tmp_path / "r.md")]) == 0
    assert not (tmp_path / "r.md").exists()


def test_planted_suite_drift_is_reported(tmp_path):
    built = _tree(tmp_path)
    m = json.loads(built.read_text())
    tid = sorted(m["tasks"])[0]
    m["tasks"][tid]["dem_sha256"] = "0" * 64
    m["stim_version"] = "0.0.planted"
    m["tasks"]["planted-task"] = {"dem_sha256": "1" * 64}
    built.write_text(json.dumps(m))
    out = tmp_path / "r.md"
    assert R.main(["--root", str(tmp_path), "--built", str(built), "--build-result", "failure",
                   "--run-url", "https://example.invalid/run/1", "--out", str(out)]) == 1
    text = out.read_text()
    assert "## Suite" in text and "## Schemas" not in text
    assert f"`{tid}` `dem_sha256`: built `\"{'0' * 64}\"`" in text
    assert "`stim_version`: built `\"0.0.planted\"`" in text
    assert "`planted-task`: built but not pinned" in text
    assert "result `failure`" in text and "Run: https://example.invalid/run/1" in text


def test_provisional_circuit_checks_are_compared_only_under_the_pinned_emlint():
    pinned = json.loads((ROOT / "suite" / "tasks" / "MANIFEST.json").read_text())
    built = json.loads(json.dumps(pinned))
    tid = sorted(built["tasks"])[0]
    built["tasks"][tid]["emlint_provisional"] = {"CIRC999": "pass"}
    (line,) = R.suite_drift(built, pinned)
    assert f"`{tid}` `emlint_provisional`" in line
    built["emlint"] = "emlint 9.9.9"
    (line,) = R.suite_drift(built, pinned)
    assert line.startswith("- `emlint`")


def test_planted_schema_drift_is_reported(tmp_path):
    built = _tree(tmp_path)
    schema = tmp_path / "schemas" / "submission.schema.json"
    schema.write_bytes(schema.read_bytes() + b"\n")
    (tmp_path / "schemas" / "extra.schema.json").write_text("{}")
    text = R.report(tmp_path, built, "success")
    assert "## Schemas" in text and "## Suite" not in text
    assert "`schemas/submission.schema.json`: SHA-256" in text and "does not match its pin" in text
    assert "`schemas/extra.schema.json`: not pinned" in text
    schema.unlink()
    assert "`schemas/submission.schema.json`: pinned but missing" in R.report(tmp_path, built, "success")


def test_a_build_that_left_no_manifest_is_reported(tmp_path):
    _tree(tmp_path)
    text = R.report(tmp_path, tmp_path / "missing.json", "failure")
    assert "the build finished with result `failure`" in text and "left no manifest" in text
    built = _tree(tmp_path / "again")
    text = R.report(tmp_path / "again", built, "failure")
    assert "but its manifest matches" in text


def test_the_pins_in_this_tree_match():
    assert R.schema_drift(ROOT / "schemas") == []
    pins = json.loads((ROOT / "schemas" / "PINS.json").read_text())
    for name, digest in pins.items():
        assert hashlib.sha256((ROOT / "schemas" / name).read_bytes()).hexdigest() == digest


def _step_script(name):
    """The `run: |` block of the suite workflow step with this name, read as text (no YAML parser here)."""
    lines = WORKFLOW.splitlines()
    start = next(i for i, line in enumerate(lines) if line.strip() == f"- name: {name}")
    run = next(i for i in range(start, len(lines)) if lines[i].strip() == "run: |")
    indent = len(lines[run + 1]) - len(lines[run + 1].lstrip())
    body = []
    for line in lines[run + 1:]:
        if line.strip() and len(line) - len(line.lstrip()) < indent:
            break
        body.append(line)
    return textwrap.dedent("\n".join(body)) + "\n"


def _run_step(tmp_path, root):
    out = tmp_path / "out"
    out.write_text("")
    env = dict(os.environ, RUNNER_TEMP=str(tmp_path), GITHUB_OUTPUT=str(out), BUILD_RESULT="success",
               RUN_URL="https://example.invalid/run/2")
    script = _step_script("compare the suite and the schemas with their pins")
    script = script.replace("verify/suite_drift_report.py --root .",
                            f"{ROOT / 'verify' / 'suite_drift_report.py'} --root {root}")
    subprocess.run(["bash", "-e", "-c", script], env=env, cwd=ROOT, check=True)
    return dict(line.split("=", 1) for line in out.read_text().splitlines())


def test_the_workflow_step_sets_the_code_and_writes_the_report(tmp_path):
    root = tmp_path / "tree"
    built = _tree(root)
    (tmp_path / "built").mkdir()
    shutil.copy(built, tmp_path / "built" / "built-MANIFEST.json")
    assert _run_step(tmp_path, root) == {"code": "0"}
    assert not (tmp_path / "drift.md").exists()
    m = json.loads(built.read_text())
    m["source"] = {"planted": True}
    (tmp_path / "built" / "built-MANIFEST.json").write_text(json.dumps(m))
    assert _run_step(tmp_path, root) == {"code": "1"}
    text = (tmp_path / "drift.md").read_text()
    assert "`source`: built" in text and "Run: https://example.invalid/run/2" in text


def test_only_the_scheduled_report_job_can_write_issues():
    build, report = WORKFLOW.split("\n  build:\n", 1)[1].split("\n  report:\n", 1)
    assert "issues:" not in WORKFLOW.split("\njobs:\n", 1)[0] and "issues:" not in build
    assert "issues: write" in report and "pull-requests" not in WORKFLOW and "gh pr" not in WORKFLOW
    assert "github.event_name == 'schedule'" in report.splitlines()[1]
    assert "\n  pull_request:\n  push:\n" in WORKFLOW
    for name in ("compare the suite and the schemas with their pins", "open or update the drift issue"):
        assert "'" not in _step_script(name).replace(f"'{_issue_query()}'", "")


def test_a_script_error_exits_2_not_1(tmp_path, capsys):
    built = _tree(tmp_path)
    (tmp_path / "suite" / "tasks" / "MANIFEST.json").unlink()
    out = tmp_path / "r.md"
    assert R.main(["--root", str(tmp_path), "--built", str(built), "--out", str(out)]) == 2
    assert "::error::" in capsys.readouterr().out and not out.exists()
    (tmp_path / "suite" / "tasks" / "MANIFEST.json").write_text("not json")
    assert R.main(["--root", str(tmp_path), "--built", str(built), "--out", str(out)]) == 2
    (tmp_path / "suite" / "tasks" / "MANIFEST.json").write_text("[1, 2]")
    assert R.main(["--root", str(tmp_path), "--built", str(built), "--out", str(out)]) == 2
    (tmp_path / "suite" / "tasks" / "MANIFEST.json").write_text('{"tasks": [1]}')
    assert R.main(["--root", str(tmp_path), "--built", str(built), "--out", str(out)]) == 2
    assert not out.exists()


@pytest.mark.parametrize("payload", ["[1, 2]", "3", "null", '"text"'])
def test_a_built_manifest_that_is_not_an_object_is_drift(tmp_path, payload):
    built = _tree(tmp_path)
    built.write_text(payload)
    out = tmp_path / "r.md"
    assert R.main(["--root", str(tmp_path), "--built", str(built), "--out", str(out)]) == 1
    assert "the built manifest is not a JSON object" in out.read_text()


def test_non_object_tasks_in_the_built_manifest_are_drift(tmp_path):
    built = _tree(tmp_path)
    m = json.loads(built.read_text())
    tid = sorted(m["tasks"])[0]
    m["tasks"][tid] = [1]
    built.write_text(json.dumps(m))
    assert f"`{tid}`: built `[1]` is not a JSON object" in R.report(tmp_path, built, "success")
    m["tasks"] = "none"
    built.write_text(json.dumps(m))
    assert "`tasks`: built `\"none\"` is not a JSON object" in R.report(tmp_path, built, "success")


def test_pins_that_are_not_an_object_are_drift(tmp_path):
    built = _tree(tmp_path)
    (tmp_path / "schemas" / "PINS.json").write_text("[]")
    out = tmp_path / "r.md"
    assert R.main(["--root", str(tmp_path), "--built", str(built), "--out", str(out)]) == 1
    assert "`schemas/PINS.json` is not a JSON object" in out.read_text()


def test_the_workflow_step_reports_a_script_error_as_code_2(tmp_path):
    root = tmp_path / "tree"
    built = _tree(root)
    (tmp_path / "built").mkdir()
    shutil.copy(built, tmp_path / "built" / "built-MANIFEST.json")
    (root / "suite" / "tasks" / "MANIFEST.json").write_text("[]")
    assert _run_step(tmp_path, root) == {"code": "2"}
    assert not (tmp_path / "drift.md").exists()


def test_the_error_step_fails_on_anything_but_0_or_1():
    lines = WORKFLOW.splitlines()
    i = lines.index("      - name: fail when the report could not be written")
    step = "\n".join(lines[i:i + 4])
    assert "if: steps.drift.outputs.code != '0' && steps.drift.outputs.code != '1'" in step
    assert "run: exit 1" in step


def test_the_issue_step_needs_the_report_file():
    script = _step_script("open or update the drift issue")
    guard = 'if [ ! -f "$RUNNER_TEMP/drift.md" ]; then'
    assert guard in script and script.index(guard) < script.index("gh issue")
    assert "exit 1" in script.split(guard, 1)[1].split("fi", 1)[0]


def _issue_query():
    """The jq expression the issue step passes to `gh issue list -q`."""
    script = _step_script("open or update the drift issue")
    return script.split("-q '", 1)[1].split("'", 1)[0]


def test_the_issue_step_selects_only_an_exact_title():
    script = _step_script("open or update the drift issue")
    assert "--json number,title" in script and "env.TITLE" in _issue_query()
    assert '--title "$TITLE"' in script
    title = "Suite or schema drift on the weekly check"
    assert f"TITLE: {title}" in WORKFLOW
    jq = shutil.which("jq")
    if jq is None:
        pytest.skip("jq is not installed")

    def pick(issues):
        r = subprocess.run([jq, "-r", _issue_query()], input=json.dumps(issues), text=True,
                           capture_output=True, check=True, env=dict(os.environ, TITLE=title))
        return r.stdout.strip()

    assert pick([{"number": 7, "title": f"Re: {title} (old)"}, {"number": 9, "title": title}]) == "9"
    assert pick([{"number": 7, "title": f"{title}, again"}]) == ""
    assert pick([]) == ""
