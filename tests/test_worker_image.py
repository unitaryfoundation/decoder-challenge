"""Which worker image a run uses: the pin in suite/suite.json, the image's sources, and what falls back to a build."""

import json
import pathlib
import re
import shutil
import subprocess
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "evaluator"))
sys.path.insert(0, str(ROOT / "runner"))
import evaluate  # noqa: E402
import sandbox  # noqa: E402
import worker_image as W  # noqa: E402

WORKFLOWS = ROOT / ".github" / "workflows"
REF = W.REPOSITORY + "@sha256:" + "a" * 64
LOCAL = "decoder-challenge-worker@sha256:" + "b" * 64  # what Docker's containerd store lists for a local build


def test_the_pinned_image_was_built_from_this_trees_sources():
    # Fails when container/ or runner/worker.py changes under a pin; the message says what to do.
    assert W.stale() is None, W.stale()


@pytest.fixture
def tree(tmp_path, monkeypatch):
    shutil.copytree(ROOT / "container", tmp_path / "container")
    (tmp_path / "runner").mkdir()
    shutil.copy(ROOT / "runner" / "worker.py", tmp_path / "runner")
    (tmp_path / "suite").mkdir()
    shutil.copy(ROOT / "suite" / "suite.json", tmp_path / "suite")
    pin(tmp_path, None)
    monkeypatch.setattr(W, "ROOT", tmp_path)
    # The functions' default root is the repository's: bind it to this tree.
    for name in ("source_digest", "pinned", "stale"):
        fn = getattr(W, name)
        monkeypatch.setattr(W, name, lambda root=tmp_path, fn=fn: fn(root))
    monkeypatch.setattr(W.time, "sleep", lambda s: None)
    monkeypatch.setattr(W.platform, "machine", lambda: "x86_64")
    return tmp_path


def pin(tree, value):
    p = tree / "suite" / "suite.json"
    s = json.loads(p.read_text())
    s["worker_image"] = value
    p.write_text(json.dumps(s))


class FakeDocker:
    """`docker` for worker_image: ``registry`` maps a reference to the sources its label names."""

    def __init__(self, registry=()):
        self.registry, self.calls = dict(registry), []
        self.images = {}  # name -> (label, RepoDigests)
        self.tags_keep_digest = True

    def __call__(self, cmd, **kw):
        assert cmd[0] == "docker"
        self.calls.append(cmd[1])
        out, code = "", 0
        if cmd[1] == "pull":
            ref = cmd[-1]
            assert cmd == ["docker", "pull", "--platform", "linux/amd64", ref]
            if ref in self.registry:
                self.images[ref] = (self.registry[ref], [ref])
            else:
                code = 1
        elif cmd[1] == "tag":
            self.images[cmd[3]] = (self.images[cmd[2]][0], [LOCAL, *self.images[cmd[2]][1]] if self.tags_keep_digest else [LOCAL])
        elif cmd[1] == "build":
            label = next(a.split("=", 1)[1] for a in cmd if a.startswith(W.SOURCE_LABEL))
            self.images[cmd[cmd.index("-t") + 1]] = (label, [LOCAL])
        elif cmd[1:3] == ["image", "inspect"]:
            if cmd[-1] in self.images:
                label, digests = self.images[cmd[-1]]
                out = json.dumps(digests) if "RepoDigests" in cmd[4] else label
            else:
                code = 1
        else:
            raise AssertionError(cmd)
        return subprocess.CompletedProcess(cmd, code, out, "")


@pytest.fixture
def docker(monkeypatch):
    fake = FakeDocker()
    monkeypatch.setattr(W.subprocess, "run", fake)
    return fake


def test_the_source_digest_changes_with_the_images_sources_only(tree):
    base = W.source_digest()
    (tree / "runner" / "sandbox.py").write_text("x")
    (tree / "container" / ".DS_Store").write_text("x")
    (tree / "container" / "requirements.in").write_text("# a comment\n")
    assert W.source_digest() == base
    seen = {base}
    for rel in ("container/Dockerfile", "container/requirements.txt", "runner/worker.py"):
        (tree / rel).write_text((tree / rel).read_text() + "\n")
        seen.add(W.source_digest())
    assert len(seen) == 4


def copied(dockerfile):
    """The files of the build context a Dockerfile uses. Any way in other than `COPY <file> <target>` is refused
    rather than guessed at: this has to change with such a Dockerfile."""
    text = re.sub(r"\\\n", " ", re.sub(r"^\s*#.*\n", "", dockerfile, flags=re.M))
    out = []
    for line in filter(None, map(str.strip, text.splitlines())):
        word, rest = line.split(None, 1)
        assert word.upper() in ("FROM", "COPY", "RUN", "ENV", "USER", "WORKDIR"), line
        assert "--mount" not in rest, line
        if word.upper() == "COPY":
            m = re.fullmatch(r"([\w./-]+) /[\w./-]+", rest)
            assert m and not rest.startswith("-") and (ROOT / m.group(1)).is_file(), line
            out.append(m.group(1))
    return out


def test_the_source_digest_covers_every_file_the_dockerfile_copies():
    text = (ROOT / "container" / "Dockerfile").read_text()
    assert sorted(W.SOURCES) == sorted(["container/Dockerfile", *copied(text)])
    assert copied(text + "copy \\\n  runner/contract.py /runner/contract.py\n")[-1] == "runner/contract.py"
    for line in ("COPY runner /runner", "COPY --chown=1 runner/worker.py /x", "ADD runner/worker.py /x", "COPY . /x",
                 "RUN --mount=type=bind,source=runner,target=/r true", "COPY runner/worker.py runner/contract.py /x/"):
        with pytest.raises(AssertionError):
            copied(text + line + "\n")


def test_changed_sources_under_a_pin_say_to_publish_and_re_pin(tree):
    pin(tree, {"reference": REF, "source_sha256": W.source_digest()})
    assert W.stale() is None
    (tree / "runner" / "worker.py").write_text("changed")
    assert "publish a new image" in W.stale() and "pin that one" in W.stale() and "to null" in W.stale()
    pin(tree, None)
    assert W.stale() is None


@pytest.mark.parametrize("bad", [
    REF, {}, {"reference": REF}, {"reference": REF, "source_sha256": "x"},
    {"reference": W.REPOSITORY + ":latest", "source_sha256": "c" * 64},
    {"reference": "ghcr.io/someone/else@sha256:" + "a" * 64, "source_sha256": "c" * 64},
    {"reference": REF + "\n", "source_sha256": "c" * 64},
    {"reference": REF, "source_sha256": "c" * 64, "tag": "x"},
])
def test_a_malformed_pin_is_an_error_never_no_pin(tree, docker, bad):
    pin(tree, bad)
    with pytest.raises(SystemExit, match="worker_image"):
        W.prepare(W.IMAGE, or_build=True)
    assert docker.calls == []


def test_without_a_pin_the_image_is_built_and_has_no_registry_digest(tree, docker):
    W.prepare(W.IMAGE)
    assert "pull" not in docker.calls and "build" in docker.calls
    assert W.registry_digest(W.IMAGE) is None
    # An absent field is no pin either.
    p = tree / "suite" / "suite.json"
    p.write_text(json.dumps({k: v for k, v in json.loads(p.read_text()).items() if k != "worker_image"}))
    assert W.pinned() is None


def test_a_pinned_image_is_pulled_and_recorded(tree, docker):
    src = W.source_digest()
    docker.registry[REF] = src
    pin(tree, {"reference": REF, "source_sha256": src})
    W.prepare(W.IMAGE)
    assert "build" not in docker.calls
    assert W.registry_digest(W.IMAGE) == REF
    # An image built here never takes the pinned digest, whatever suite.json says.
    W.build(W.IMAGE)
    assert W.registry_digest(W.IMAGE) is None


@pytest.mark.parametrize("case, needle", [("missing", "cannot pull"), ("label", "labelled with sources"),
                                          ("stale", "built from other sources")])
def test_an_unusable_pinned_image_stops_the_run_and_only_or_build_builds(tree, docker, capsys, case, needle):
    src = W.source_digest()
    if case != "missing":
        docker.registry[REF] = "d" * 64 if case == "label" else src
    pin(tree, {"reference": REF, "source_sha256": src})
    if case == "stale":
        (tree / "container" / "Dockerfile").write_text("FROM scratch\n")
    with pytest.raises(SystemExit, match=needle):
        W.prepare(W.IMAGE)
    assert "build" not in docker.calls and W.IMAGE not in docker.images
    assert docker.calls.count("pull") == {"missing": W.PULL_TRIES, "label": 1, "stale": 0}[case]
    W.prepare(W.IMAGE, or_build=True)
    assert "build" in docker.calls and needle in capsys.readouterr().out
    assert W.registry_digest(W.IMAGE) is None


def test_a_tag_that_is_not_the_pinned_image_stops_the_run(tree, docker):
    src = W.source_digest()
    docker.registry[REF] = src
    docker.tags_keep_digest = False
    pin(tree, {"reference": REF, "source_sha256": src})
    with pytest.raises(SystemExit, match="could not tag"):
        W.prepare(W.IMAGE)


def test_or_build_does_not_pull_on_another_architecture(tree, docker, monkeypatch):
    monkeypatch.setattr(W.platform, "machine", lambda: "arm64")
    pin(tree, {"reference": REF, "source_sha256": W.source_digest()})
    W.prepare(W.IMAGE, or_build=True)
    assert "pull" not in docker.calls and "build" in docker.calls


def test_the_summary_is_the_exact_edit_of_suite_json(tree, docker):
    src = W.source_digest()
    docker.images["pushed"] = (src, [REF])
    text = W.summary("pushed")
    entry = re.search(r"```json\n(.*?)\n```", text, re.S).group(1)
    # In the committed file, whatever it pins now, the entry goes in place of the old one.
    old = re.compile(r'^ "worker_image": (?:null|\{.*?^ \}),$', re.M | re.S)
    new, n = old.subn(entry, (ROOT / "suite" / "suite.json").read_text())
    assert n == 1
    assert new == json.dumps(json.loads(new), indent=1, ensure_ascii=False) + "\n"
    (tree / "suite" / "suite.json").write_text(new)
    assert W.pinned() == {"reference": REF, "source_sha256": src}
    # Not pushed, or built from another tree: no summary.
    docker.images["built"] = (src, [LOCAL])
    docker.images["other"] = ("d" * 64, [REF])
    for image in ("built", "other"):
        with pytest.raises(SystemExit):
            W.summary(image)


def test_the_default_tag_is_the_sandboxs():
    assert W.IMAGE == sandbox.IMAGE


def test_the_base_image_is_pinned_by_digest_with_its_tag():
    froms = re.findall(r"^FROM (.*)$", (ROOT / "container" / "Dockerfile").read_text(), re.M)
    assert froms and all(re.fullmatch(r"python:3\.12\.\d+-slim-bookworm@sha256:[0-9a-f]{64}", f) for f in froms)


def test_the_image_limits_blas_to_one_thread():
    # The container has one CPU but sees all of its host's cores, and OpenBLAS starts a thread per core (#192).
    # worker.py imports NumPy before the submission, so an entry cannot set this for itself.
    env = re.findall(r"^ENV (.*)$", (ROOT / "container" / "Dockerfile").read_text(), re.M)
    assert "OPENBLAS_NUM_THREADS=1" in " ".join(env).split()
    worker = (ROOT / "runner" / "worker.py").read_text()
    assert worker.index("import numpy") < worker.index("importlib.import_module(")


def test_results_record_the_registry_digest_and_the_evaluators_commit(monkeypatch):
    monkeypatch.setattr(sandbox, "_docker", lambda *a: subprocess.CompletedProcess(a, 0, "sha256:1\n", ""))
    monkeypatch.setattr(W, "registry_digest", lambda image: REF)
    monkeypatch.setattr(evaluate, "evaluator_commit", lambda: "c" * 40)
    env = evaluate.environment("img")
    assert (env["image_id"], env["image_digest"], env["evaluator_commit"]) == ("sha256:1", REF, "c" * 40)
    assert evaluate.environment(sandbox.UNSANDBOXED)["image_digest"] is None


def test_a_timing_receipt_records_the_registry_digest(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "freeze"))
    timing = pytest.importorskip("timing")
    monkeypatch.setattr(sandbox, "_docker", lambda *a: subprocess.CompletedProcess(a, 0, "sha256:1\n", ""))
    monkeypatch.setattr(W, "registry_digest", lambda image: REF if image == "img" else None)
    monkeypatch.setattr(timing, "time_decoder", lambda tasks, d, *a: {"decoder": d})
    timing.main(["--task", "surface-memory.49-1-7", "--decoders", "bplsd", "--image", "img", "--out", str(tmp_path)])
    rec = json.loads((tmp_path / "timing-surface-memory.49-1-7.json").read_text())
    assert (rec["image_id"], rec["image_digest"]) == ("sha256:1", REF)


def test_the_evaluators_commit_is_the_checkouts(tmp_path, monkeypatch):
    def git(*a):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "-C", str(tmp_path), *a],
                              check=True, capture_output=True, text=True).stdout.strip()
    monkeypatch.setattr(evaluate, "ROOT", tmp_path)
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))
    assert evaluate.evaluator_commit() is None
    git("init", "-q")
    (tmp_path / "f").write_text("1")
    git("add", "f")
    git("commit", "-q", "-m", "x")
    git("tag", "-a", "v1", "-m", "v1")
    head = git("rev-parse", "HEAD")
    (tmp_path / "untracked").write_text("1")
    assert evaluate.evaluator_commit() == head
    (tmp_path / "f").write_text("2")
    assert evaluate.evaluator_commit() == head + "-dirty"
    # A tree exported into a directory of another repository has no commit of its own to name.
    (tmp_path / "export").mkdir()
    monkeypatch.setattr(evaluate, "ROOT", tmp_path / "export")
    assert evaluate.evaluator_commit() is None


# --- the workflows ---


def test_runs_choose_the_image_through_the_script_and_never_fall_back():
    for name in ("official.yml", "preflight.yml", "measure.yml", "pinned-image.yml"):
        text = (WORKFLOWS / name).read_text()
        assert text.count("python3 runner/worker_image.py prepare") == 1, name
        assert "docker build" not in text, name
    for path in WORKFLOWS.iterdir():
        assert "--or-build" not in path.read_text(), path.name


def test_the_checks_of_a_change_to_the_image_build_the_pull_requests_tree():
    for name in ("tests.yml", "gonogo.yml"):
        text = (WORKFLOWS / name).read_text()
        assert "docker build -t decoder-challenge-worker:local -f container/Dockerfile ." in text, name
        assert "worker_image.py" not in text, name


def test_the_pinned_image_is_checked_weekly_and_when_the_pin_changes():
    text = (WORKFLOWS / "pinned-image.yml").read_text()
    on = text.split("\non:\n", 1)[1].split("\npermissions:", 1)[0]
    assert "  schedule:\n" in on and "  workflow_dispatch:\n" in on
    assert "  push:\n    branches: [main]\n    paths: [suite/suite.json]\n" in on
    assert "pull_request" not in on  # it checks what main pins, never a pull request's tree
    gonogo, report = text.split("\n  gonogo:\n", 1)[1].split("\n  report:\n", 1)
    # The check runs on the image prepare pulled, after it, and a failed pull stops the job.
    steps = [re.sub(r"^(- )?run: ", "", line.strip()) for line in gonogo.splitlines()]
    pull = steps.index("python3 runner/worker_image.py prepare")
    check = steps.index(".venv/bin/python runner/gonogo.py --report gonogo-report.json --seed-canary 987654321")
    assert pull < check
    for way_on in ("continue-on-error", "|| true", "set +e", "--image"):
        assert way_on not in gonogo, way_on
    assert "write" not in gonogo  # read-only; only the report may write, and only issues
    assert re.findall(r"^ +([a-z-]+): write", report, re.M) == ["issues"]
    assert "needs: gonogo" in report and "always()" in report


def test_only_a_manual_run_on_main_publishes():
    text = (WORKFLOWS / "publish-image.yml").read_text()
    on = text.split("\non:\n", 1)[1].split("\npermissions:", 1)[0]
    assert on.strip() == "workflow_dispatch:"
    assert "github.ref == 'refs/heads/main'" in text
    assert f"REPOSITORY: {W.REPOSITORY}\n" in text
    assert re.findall(r"^ +([a-z-]+): write", text, re.M) == ["packages"]
    others = [p.name for p in WORKFLOWS.iterdir() if "packages: write" in p.read_text()]
    assert others == ["publish-image.yml"]


def test_publishing_checks_the_sources_first_and_summarizes_only_a_pushed_image():
    # With Docker's containerd store, `summary` cannot tell a pushed tag from one that was only built.
    text = (WORKFLOWS / "publish-image.yml").read_text()
    lines = [re.sub(r"^(- )?run: ", "", line.strip()) for line in text.splitlines()]
    order = [
        "python3 verify/check_validator_integrity.py --root .",
        'python3 runner/worker_image.py build --tag "$tag" --revision "$GITHUB_SHA"',
        'docker run --rm --network none --read-only --tmpfs /tmp "$TAG" python -c \\',
        'docker push "$TAG"',
        "docker logout ghcr.io",
        'python3 runner/worker_image.py summary --image "$TAG" | tee -a "$GITHUB_STEP_SUMMARY"',
    ]
    assert [line for line in lines if line in order] == order
    # A step that fails stops the job.
    for way_on in ("continue-on-error", "always()", "|| true", "set +e"):
        assert way_on not in text
