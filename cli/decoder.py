#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# dependencies = []
# ///
"""decoder: set up, scaffold, check and preflight a decoder submission locally, the way CI does.

    uv run cli/decoder.py setup [--board PATH]
    uv run cli/decoder.py new <id> --author @you [--track T | --task T ...] [--regime R] [--method TEXT]
    uv run cli/decoder.py check [<id>] [--author LOGIN] [--base REF] [--body-file F] [--offline] [--pre-push]
    uv run cli/decoder.py preflight <id> [--task T ...] [--shots N] [--no-build]
    uv run cli/decoder.py bench <id> [--task T ...] [--shots N] [--seed N] [--seeds N]
                                     [--against leader|baseline|<entry id>|<directory>] [--plan] [--unsandboxed]
    uv run cli/decoder.py targets
    uv run cli/decoder.py pr <id> [--tries TEXT] [--method TEXT] [--no-ai] [--out FILE]
    uv run cli/decoder.py format <id>
    uv run cli/decoder.py hooks

Every command takes --json and then prints one JSON document on stdout (the
output of the tools it runs goes to stderr). The script itself needs only the
standard library: `setup` creates .venv from the hash-locked requirements, and
the steps that need stim, numpy or the worker image run in .venv or in Docker,
with the same commands the workflows run:

- `setup` mirrors the environment and suite steps of .github/workflows/tests.yml;
- `check` runs verify/run_pr_checks.py as .github/workflows/pr-checks.yml does;
- `preflight` runs evaluator/official.py prepare, then evaluator/evaluate.py
  checks and task in the worker image, as .github/workflows/preflight.yml does;
- `bench` runs evaluator/evaluate.py task once per decoder and seed, on the same draft shots.

Nothing here is run by CI on a pull request, and no result it prints is
official: the board ranks only what the trusted evaluator measures.
"""

import sys

# The integrity check this CLI runs needs Python 3.11 (glob's include_hidden). Say so in one line on an
# older interpreter, such as the python3 the pre-push hook falls back to without uv.
if sys.version_info < (3, 11):
    sys.exit(f"cli/decoder.py needs Python 3.11 or later, and this is {sys.version.split()[0]}: "
             "install uv (https://docs.astral.sh/uv/) or a newer python3")
# Run as a script, Python puts the script's own directory first on sys.path, so a module planted next
# to this file (cli/statistics.py, say) would shadow the standard library's. Drop it before any import.
# Under -P or -I it is not there to drop. The modules imported later come from the standard library or
# from verify/ and site/, which the integrity check pins.
if __name__ == "__main__" and not sys.flags.safe_path and sys.path:
    del sys.path[0]

import argparse  # noqa: E402
import concurrent.futures  # noqa: E402
import hashlib  # noqa: E402
import json  # noqa: E402
import math  # noqa: E402
import os  # noqa: E402
import pathlib  # noqa: E402
import re  # noqa: E402
import shutil  # noqa: E402
import subprocess  # noqa: E402
import tempfile  # noqa: E402
from statistics import NormalDist  # noqa: E402

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent
REPO = "unitaryfoundation/decoder-challenge"
BOARD_URL = "https://github.com/unitaryfoundation/qldpc-challenge"
VENV_PY = ROOT / ".venv" / "bin" / "python"
REQUIREMENTS = ("container/requirements.txt", "suite/requirements-build.txt", "tests/requirements.txt")
IMAGE = "decoder-challenge-worker:local"  # runner/sandbox.py IMAGE, the evaluator's default --image
# preflight.yml's fixed settings: a few shots per basis on every declared task, a fixed public seed,
# and a fixed 900 s cap that only warns (the official cap is calibrated per runner).
PREFLIGHT_SHOTS = 50
PREFLIGHT_CAP_S = 900
PREFLIGHT_SEED = 20261219
# bench: draft shots of its own, apart from the preflight's. Official seeds are drawn inside the official run,
# so no local seed can be one.
BENCH_SHOTS = 500
BENCH_CAP_S = 3600
BENCH_SEED = 1
SEED_STRIDE = 2  # evaluate.py samples the X basis with the draft seed and the Z basis with the next one
TIMING_SHOTS = 300  # evaluator/evaluate.py CALIBRATION_MIN_SHOTS: enough to time serial BP+LSD-0
UNSANDBOXED = "none"  # runner/sandbox.py UNSANDBOXED: a plain subprocess, with no isolation
# Below this many failures of the reigning record, or discordant shots, bench gives no chance of a record.
CHANCE_MIN = 20
# The shot guidance of bench: the shots at which its own one-sided test gives p < LOCAL_ALPHA in LOCAL_POWER of runs.
LOCAL_ALPHA = 0.05
LOCAL_POWER = 0.8
GUIDE_REDUCTIONS = (0.2, 0.1)

sys.path.insert(0, str(ROOT / "verify"))
sys.path.insert(0, str(ROOT / "site"))
sys.path.insert(0, str(ROOT / "evaluator"))


# ---------------------------------------------------------------- output


class Out:
    """Human lines on stdout, or (with --json) human lines on stderr and one JSON document on stdout."""

    def __init__(self, as_json):
        self.json = as_json
        self.stream = sys.stderr if as_json else sys.stdout

    def say(self, *lines):
        for line in lines:
            print(line, file=self.stream, flush=True)

    def run(self, cmd, **kw):
        """Run a command from the repository root, its output on this stream; returns the exit code."""
        self.say("$ " + " ".join(str(c) for c in cmd))
        try:
            self.stream.fileno()
        except (AttributeError, OSError, ValueError):
            stream = None  # a stream without a file descriptor (a test's capture): pass the output through
        else:
            stream = self.stream
        try:
            p = subprocess.run([str(c) for c in cmd], cwd=kw.pop("cwd", ROOT), stdout=stream or subprocess.PIPE,
                               stderr=stream or subprocess.STDOUT, text=True, **kw)
        except FileNotFoundError as e:
            self.say(f"cannot run {cmd[0]}: {e}")
            return 127
        if stream is None and p.stdout:
            self.say(p.stdout.rstrip())
        return p.returncode


def finish(out, payload):
    if out.json:
        print(json.dumps(payload, indent=1, default=str))
    return 0 if payload.get("ok", True) else 1


def fail(out, message, **extra):
    out.say(f"FAILED: {message}")
    return finish(out, {"ok": False, "error": message, **extra})


# ---------------------------------------------------------------- repository data


def suite():
    return json.loads((ROOT / "suite" / "suite.json").read_text())


def ranked_tasks(s=None):
    """[(name, track)] of the ranked tasks, in suite order. From suite version 0.2 a task has one name per time
    category it is ranked in (evaluator/categories.py)."""
    import categories

    return [(n, n.split(".", 1)[0]) for n in categories.ranked(s or suite())]


def git(*args, check=False):
    p = subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True)
    if check and p.returncode:
        raise SystemExit(f"git {' '.join(args)} failed: {p.stderr.strip()}")
    return p.stdout.strip() if p.returncode == 0 else None


def default_base():
    """`<remote>/main` for the remote that points at this repository (origin when none does)."""
    for line in (git("remote", "-v") or "").splitlines():
        parts = line.split()
        if len(parts) >= 3 and parts[2] == "(fetch)":
            url = parts[1].lower().removesuffix("/").removesuffix(".git")
            if url.endswith("github.com/" + REPO) or url.endswith("github.com:" + REPO):
                if git("rev-parse", "--verify", "--quiet", f"refs/remotes/{parts[0]}/main") is not None:
                    return f"{parts[0]}/main"
    return "origin/main"


def sub_dir(sid):
    return ROOT / "submissions" / sid


def envelope(sid):
    path = sub_dir(sid) / "submission.json"
    if not path.is_file():
        raise SystemExit(f"no submissions/{sid}/submission.json; scaffold one with `new {sid}`")
    return read_envelope(path, f"submissions/{sid}/submission.json")


def read_envelope(path, name):
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError) as e:  # ValueError covers bad JSON and bad UTF-8
        raise SystemExit(f"{name} cannot be read as JSON: {e}")
    if not isinstance(doc, dict):
        raise SystemExit(f"{name} must hold a JSON object")
    return doc


def canonical(doc):
    """The envelope's one accepted form (verify/check_submissions_format.py)."""
    return json.dumps(doc, indent=1, ensure_ascii=False) + "\n"


def need_venv():
    if not VENV_PY.exists():
        raise SystemExit(".venv is missing; run `uv run cli/decoder.py setup` first")
    return VENV_PY


def need_suite():
    man = json.loads((ROOT / "suite" / "tasks" / "MANIFEST.json").read_text())["tasks"]
    missing = [t for t in man if not (ROOT / "suite" / "tasks" / f"{t}.dem").exists()]
    if missing:
        raise SystemExit(f"the suite is not built ({len(missing)} task models missing); run `setup` first")


# ---------------------------------------------------------------- setup


def cmd_setup(args, out):
    s = suite()
    commit = s["source"]["commit"]
    board = pathlib.Path(args.board).resolve() if args.board else ROOT / "build" / "qldpc-challenge"
    steps = []

    def step(name, code):
        steps.append({"step": name, "ok": code == 0})
        return code == 0

    uv = shutil.which("uv")
    if not uv:
        return fail(out, "uv is not on PATH; install it from https://docs.astral.sh/uv/", steps=steps)
    ok = True
    if not VENV_PY.exists():
        ok = step("venv", out.run([uv, "venv", "--python", "3.12", ".venv"]))
    reqs = [a for r in REQUIREMENTS for a in ("-r", r)]
    ok = ok and step("install", out.run([uv, "pip", "install", "--python", VENV_PY, "--require-hashes", *reqs]))
    if ok:
        if not (board / ".git").exists():
            board.parent.mkdir(parents=True, exist_ok=True)
            ok = step("clone board", out.run(["git", "clone", "--quiet", "--filter=blob:none", "--no-checkout",
                                              BOARD_URL, board]))
        if ok and out.run(["git", "-C", board, "cat-file", "-e", f"{commit}^{{commit}}"]) != 0:
            ok = step("fetch pinned commit", out.run(["git", "-C", board, "fetch", "--quiet", "origin", commit]))
    # suite/build.py fails on any byte of drift from suite/tasks/MANIFEST.json: that is the check.
    ok = ok and step("build suite and check MANIFEST.json", out.run([VENV_PY, "suite/build.py", "--board", board]))
    out.say("setup " + ("done" if ok else "FAILED") + f": .venv, the board at {commit[:12]} in {board}, "
            "and the suite under suite/tasks/")
    return finish(out, {"ok": ok, "board": str(board), "board_commit": commit, "python": str(VENV_PY),
                        "steps": steps})


# ---------------------------------------------------------------- new

STUB = '''"""{sid}: a decoder for the Decoder Challenge.

A sinter.Decoder in pure Python (SUBMIT.md). Only compile_decoder_for_dem is
called. It runs on one CPU, with no network and a read-only file system, and
may import only the packages pinned in container/requirements.txt.

This starting point is a plain serial BP+LSD-0 decoder, the challenge's own
time-cap reference, so it passes the validity checks as written. Replace it
with your method.
"""

import numpy as np
import scipy.sparse as sp
import sinter
from ldpc import BpLsdDecoder


def check_matrices(dem):
    """The check matrix, the observable matrix and the priors: one column per error mechanism."""
    rows, cols, orows, ocols, priors = [], [], [], [], []
    for j, inst in enumerate(e for e in dem.flattened() if e.type == "error"):
        dets, obs = set(), set()
        for t in inst.targets_copy():
            if t.is_relative_detector_id():
                dets ^= {{t.val}}
            elif t.is_logical_observable_id():
                obs ^= {{t.val}}
        rows += sorted(dets)
        cols += [j] * len(dets)
        orows += sorted(obs)
        ocols += [j] * len(obs)
        priors.append(inst.args_copy()[0])
    n = len(priors)
    H = sp.csr_matrix((np.ones(len(rows), np.uint8), (rows, cols)), shape=(dem.num_detectors, n))
    L = sp.csr_matrix((np.ones(len(orows), np.uint8), (orows, ocols)), shape=(dem.num_observables, n))
    return H, L, np.array(priors)


class Compiled(sinter.CompiledDecoder):
    def __init__(self, dem):
        self.H, self.L, priors = check_matrices(dem)
        self.num_dets, self.num_obs = dem.num_detectors, dem.num_observables
        self.bp = BpLsdDecoder(self.H, error_channel=list(priors), bp_method="minimum_sum",
                               ms_scaling_factor=0.625, max_iter=30, schedule="serial", lsd_order=0)

    def decode_shots_bit_packed(self, *, bit_packed_detection_event_data):
        dets = np.unpackbits(bit_packed_detection_event_data, axis=1, bitorder="little")[:, :self.num_dets]
        predictions = np.zeros((len(dets), self.num_obs), dtype=np.uint8)
        for i, syndrome in enumerate(dets):
            predictions[i] = (self.L @ self.bp.decode(syndrome)) % 2
        # uint8, bit-packed little-endian, padding bits zero
        return np.packbits(predictions, axis=1, bitorder="little")


class Decoder(sinter.Decoder):
    def compile_decoder_for_dem(self, *, dem):
        return Compiled(dem)


decoder = Decoder()
'''


def handle(a):
    a = a.strip()
    return a if a.startswith("@") else "@" + a


def cmd_new(args, out):
    import attribution
    import check_authorship
    from check_submission_scope import SUBMISSION_ID_RE

    sid = args.id
    if not SUBMISSION_ID_RE.fullmatch(sid):
        return fail(out, f"{sid!r} is not a submission id: 1-128 lowercase letters, digits and hyphens")
    if sid.startswith("baseline-"):
        return fail(out, "ids starting with baseline- are reserved for the pinned baselines")
    d = sub_dir(sid)
    if d.exists() and not args.force:
        return fail(out, f"submissions/{sid}/ already exists (entries are immutable; pick a new id, or --force "
                         "to overwrite an unmerged draft)")
    s = suite()
    names = [n for n, _ in ranked_tasks(s)]
    if args.task:
        bad = [t for t in args.task if t not in names]
        if bad:
            return fail(out, f"not a ranked task: {bad}; the ranked tasks are {names}")
        tasks = list(dict.fromkeys(args.task))
    else:
        import categories

        # The 10x category, and 1x for a task ranked there alone: an entry meant to be fast names <task>.1x itself.
        tasks = [n for n, track in ranked_tasks(s) if args.track in ("all", track)
                 and (n == categories.task_of(n) or categories.task_of(n) not in names)]
        if not tasks:
            return fail(out, f"suite version {s['version']} has no ranked task on {args.track}")
    tracks = sorted({t.split(".", 1)[0] for t in tasks})
    track = tracks[0] if len(tracks) == 1 else "all"
    claims = list(dict.fromkeys(args.claim or []))
    if not set(claims) <= set(tasks):
        return fail(out, "every --claim must be one of the entry's tasks")
    version = s["version"].split("-", 1)[0]
    module = STUB.format(sid=sid).encode()
    doc = {
        "schema_version": "0.1",
        "challenge_id": s["challenge_id"],
        "challenge_version": version,
        "track_id": track,
        "task_ids": [f"{t}@{version}" for t in tasks],
        **({"claims": claims} if claims else {}),
        "submission_id": sid,
        "authors": [handle(a) for a in args.author],
        "decoder": "decoder:decoder",
        "training_regime": args.regime,
        **({"description": args.method} if args.method else {}),
        "artifact": {"kind": "python-module", "path": "decoder.py", "sha256": hashlib.sha256(module).hexdigest()},
        "provenance": {
            "source_repository": args.source_repository,
            "source_revision": args.source_revision,
            # The authorship check accepts a model only in its canonical spelling (verify/attribution.py).
            **({"agent_model": attribution.canonical_model(args.agent_model)} if args.agent_model else {}),
            **({"agent_harness": args.agent_harness} if args.agent_harness else {}),
            **({"paper": args.paper} if args.paper else {}),
            **({"kind": args.kind} if args.kind else {}),
        },
    }
    why = check_authorship.attribution_violation(doc)
    if why:
        return fail(out, f"the authorship check would refuse this entry: {why}")
    d.mkdir(parents=True, exist_ok=True)
    (d / "decoder.py").write_bytes(module)
    (d / "submission.json").write_text(canonical(doc), encoding="utf-8")
    code = out.run([sys.executable, "verify/check_submissions_format.py", "--files", f"submissions/{sid}"])
    out.say(f"wrote submissions/{sid}/decoder.py and submission.json ({len(tasks)} task(s), {args.regime})",
            "Edit decoder.py, then run `format` to refresh artifact.sha256, `preflight` and `check`.")
    return finish(out, {"ok": code == 0, "id": sid, "path": f"submissions/{sid}", "files": ["decoder.py",
                        "submission.json"], "submission": doc, "format_ok": code == 0})


# ---------------------------------------------------------------- format


def cmd_format(args, out):
    """Refresh artifact.sha256 from the decoder module and rewrite the envelope in canonical form."""
    doc = envelope(args.id)
    module = sub_dir(args.id) / doc.get("artifact", {}).get("path", "decoder.py")
    changed = []
    if module.is_file():
        sha = hashlib.sha256(module.read_bytes()).hexdigest()
        if doc.get("artifact", {}).get("sha256") != sha:
            doc.setdefault("artifact", {})["sha256"] = sha
            changed.append("artifact.sha256")
    path = sub_dir(args.id) / "submission.json"
    text = path.read_text(encoding="utf-8")
    if text != canonical(json.loads(text)):
        changed.append("canonical form")
    if text != canonical(doc):
        path.write_text(canonical(doc), encoding="utf-8")
    code = out.run([sys.executable, "verify/check_submissions_format.py", "--files", f"submissions/{args.id}"])
    out.say(f"submissions/{args.id}/submission.json: " + (", ".join(changed) + " updated" if changed else "unchanged"))
    return finish(out, {"ok": code == 0, "id": args.id, "updated": changed})


# ---------------------------------------------------------------- check


def parse_pr_checks(text):
    """{check name: outcome} from run_pr_checks.py's closing summary."""
    res, on = {}, False
    for line in text.splitlines():
        if line.strip() == "Repository checks:":
            on = True
        elif on and line.startswith("  ") and line.strip():
            name, _, outcome = line.strip().partition("  ")
            res[name.strip()] = outcome.strip()
    return res


ZERO_SHA = re.compile(r"0+")


def pushed_commits(lines):
    """The commits a push sends, from the lines git gives a pre-push hook on stdin.

    Each line is `<local ref> <local sha> <remote ref> <remote sha>`. A deletion has an all-zero local
    sha and sends nothing, so it is skipped. Returns [(local ref, sha)], each sha once."""
    seen, refs = set(), []
    for line in lines:
        parts = line.split()
        if len(parts) != 4 or ZERO_SHA.fullmatch(parts[1]) or parts[1] in seen:
            continue
        seen.add(parts[1])
        refs.append((parts[0], parts[1]))
    return refs


def offline_checks(out, root, base, body):
    """The checks that need neither the pull request's author nor its description, run as CI runs them
    on the tree at `root` against `base`: {check name: outcome}. The checks are the tree's own, as if
    it were checked out, so a pushed commit is judged the same whichever branch is checked out."""
    import run_pr_checks

    plan = run_pr_checks.plan(argparse.Namespace(root=str(root), base=base, author="offline", body_file=str(body)))
    results = {}
    for name, script, extra in plan:
        if name in ("authorship", "prose"):
            results[name] = "skipped (offline)"
            continue
        path = pathlib.Path(root) / "verify" / script
        if not path.is_file():
            results[name] = f"skipped (verify/{script} is not in this commit)"
            continue
        p = subprocess.run([sys.executable, str(path), *extra], cwd=root, capture_output=True, text=True)
        results[name] = "ok" if p.returncode == 0 else f"FAILED (exit {p.returncode})"
        if p.returncode:
            out.say((p.stdout + p.stderr).rstrip()[-3000:])
    return results


def check_commit(out, sha, base, body):
    """offline_checks on commit `sha`: in this checkout when it is HEAD and the tree is clean, otherwise
    in a temporary detached worktree of that commit, so the checks read what is pushed."""
    if sha == git("rev-parse", "HEAD") and not git("status", "--porcelain"):
        return offline_checks(out, ROOT, base, body)
    tree = ROOT / "build" / "cli" / f"push-{sha[:12]}"
    git("worktree", "remove", "--force", str(tree))
    shutil.rmtree(tree, ignore_errors=True)
    if git("worktree", "add", "--detach", "--quiet", str(tree), sha) is None:
        return {"checkout": f"FAILED (could not check out {sha[:12]})"}
    try:
        return offline_checks(out, tree, base, body)
    finally:
        git("worktree", "remove", "--force", str(tree))


def cmd_check(args, out):
    base = args.base or default_base()
    if git("rev-parse", "--verify", "--quiet", base) is None:
        return fail(out, f"{base} is not a known ref; run `git fetch` first or pass --base")
    tmp = ROOT / "build" / "cli"
    tmp.mkdir(parents=True, exist_ok=True)
    if args.pre_push:
        # The commits being pushed, not the branch that happens to be checked out.
        refs = pushed_commits(sys.stdin.read().splitlines())
        body = tmp / "pr-body.md"
        body.write_text("A change checked locally.\n", encoding="utf-8")
        pushed = []
        for ref, sha in refs:
            out.say(f"pre-push: checking {ref} at {sha[:12]} against {base}")
            results = check_commit(out, sha, base, body)
            pushed.append({"ref": ref, "sha": sha, "checks": results,
                           "ok": not any(v.startswith("FAILED") for v in results.values())})
            out.say(*(f"  {n:<20} {v}" for n, v in results.items()))
        if not refs:
            out.say("pre-push: nothing to check (only deletions)")
        ok = all(r["ok"] for r in pushed)
        if not ok:
            out.say("pre-push: refused; fix the failures above, or skip once with `git push --no-verify`")
        return finish(out, {"ok": ok, "base": base, "pushed": pushed})
    if args.id:
        envelope(args.id)
        dirty = git("status", "--porcelain", "--", f"submissions/{args.id}")
        if dirty:
            return fail(out, f"submissions/{args.id}/ has uncommitted changes; the checks read the committed "
                             "diff against the base, as CI does, so commit them first", uncommitted=dirty.splitlines())
    author = args.author.lstrip("@") if args.author else None
    body = pathlib.Path(args.body_file) if args.body_file else None
    if body is None and args.id and (tmp / f"pr-body-{args.id}.md").is_file():
        body = tmp / f"pr-body-{args.id}.md"  # the description `pr` drafted, as it will be filed
    has_body = body is not None
    if body is None:
        body = tmp / "pr-body.md"
        body.write_text("A change checked locally.\n", encoding="utf-8")
    if args.offline or not author or not has_body:
        results = offline_checks(out, ROOT, base, body)
        if not args.offline:
            missing = []
            if not author:
                results["authorship"] = "skipped (no --author)"
                missing.append("--author <login of whoever opens the pull request>")
            if not has_body:
                results["prose"] = "skipped (no --body-file)"
                missing.append("--body-file <pr-body.md>")
            # A check CI runs and this did not is no pass, unless --offline asked for it.
        code = 1 if not args.offline or any(v.startswith("FAILED") for v in results.values()) else 0
        out.say("", "Repository checks" + (" (offline)" if args.offline else " (partial)") + ":",
                *(f"  {n:<20} {v}" for n, v in results.items()))
        if not args.offline:
            out.say("", f"Not complete (partial): pass {' and '.join(missing)} to run the skipped "
                    "checks, or --offline to leave them out.")
    else:
        cmd = [sys.executable, str(ROOT / "verify" / "run_pr_checks.py"), "--root", str(ROOT), "--base", base,
               "--author", author, "--body-file", str(body)]
        out.say("$ " + " ".join(cmd))
        p = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
        out.say(p.stdout.rstrip(), p.stderr.rstrip())
        code, results = p.returncode, parse_pr_checks(p.stdout)
    skipped = [n for n, v in results.items() if v.startswith("skipped")]
    return finish(out, {"ok": code == 0, "id": args.id, "base": base, "author": author,
                        "body_file": str(body) if has_body else None,
                        "partial": bool(skipped),
                        "checks": results, "skipped_checks": skipped})


# ---------------------------------------------------------------- preflight


def preflight_dir(sid):
    return ROOT / "build" / "preflight" / sid


def submission_files(sid):
    """The files of submissions/<id>/ that a submission may hold, which preflight copies and runs."""
    return allowed_files(sub_dir(sid))


def allowed_files(directory):
    from check_submission_scope import is_submission_file

    return [f for f in sorted(directory.iterdir())
            if f.is_file() and not f.is_symlink() and is_submission_file(f.name)]


def submission_digest(sid):
    """SHA-256 over the name and SHA-256 of each file of submissions/<id>/ that preflight runs, so a
    preflight result can tell whether it is still about the files on disk."""
    h = hashlib.sha256()
    for f in submission_files(sid):
        h.update(f"{f.name}\0{hashlib.sha256(f.read_bytes()).hexdigest()}\n".encode())
    return h.hexdigest()


def cmd_preflight(args, out):
    py = need_venv()
    need_suite()
    sid = args.id
    envelope(sid)
    s = suite()
    work = preflight_dir(sid)
    shutil.rmtree(work, ignore_errors=True)
    cand, res = work / "candidate", work / "out"
    # preflight.yml takes submissions/<id>/ from the pull request with git archive; here it is the working
    # tree, so a change is preflighted before it is committed. Only the files a submission may hold are copied.
    (cand / "submissions" / sid).mkdir(parents=True)
    for f in submission_files(sid):
        shutil.copy2(f, cand / "submissions" / sid / f.name)
    # The digest of what was run: `pr` drops this result once the files no longer match it.
    summary = {"ok": False, "id": sid, "label": "draft", "shots_per_basis": args.shots, "cap_seconds": args.cap_seconds,
               "draft_seed": PREFLIGHT_SEED, "image": IMAGE, "files_sha256": submission_digest(sid)}
    if not args.no_build:
        if out.run([sys.executable, "runner/worker_image.py", "prepare", "--or-build", "--tag", IMAGE]) != 0:
            return fail(out, "could not pull or build the worker image", **summary)
    commit = git("rev-parse", "HEAD") or "0" * 40
    plan_path = work / "plan.json"
    if out.run([py, "evaluator/official.py", "prepare", "--candidate", cand, "--id", sid, "--commit", commit,
                "--out", plan_path]) != 0:
        return fail(out, "evaluator/official.py prepare refused the entry (see above)", **summary)
    plan = json.loads(plan_path.read_text())
    tasks = plan["tasks"]
    if args.task:
        bad = [t for t in args.task if t not in tasks]
        if bad:
            return fail(out, f"--task {bad} is not among the entry's tasks {tasks}", **summary)
        tasks = [t for t in tasks if t in args.task]
    summary.update(decoder=plan["decoder"], regime=plan["training_regime"], tasks={}, claims=plan["claims"])
    sub = cand / "submissions" / sid
    checks_code = out.run([py, "evaluator/evaluate.py", "checks", "--submission", sub, "--decoder", plan["decoder"],
                           "--regime", plan["training_regime"], "--tasks", *plan["tasks"], "--out", res])
    gates = {}
    try:
        rec = json.loads((res / "checks.json").read_text())
        gates = {k: {"passed": v.get("passed"), **({"reason": v["reason"]} if v.get("reason") else {})}
                 for k, v in rec["checks"].items()}
    except (OSError, ValueError, KeyError):
        pass
    summary["checks"] = {"passed": checks_code == 0 and bool(gates) and all(g["passed"] for g in gates.values()),
                         "gates": gates}
    tgt = {t["task"]: t for t in targets_data()["tasks"]}
    failed = not summary["checks"]["passed"]
    for task in tasks:
        code = out.run([py, "evaluator/evaluate.py", "task", "--submission", sub, "--submission-id", sid,
                        "--decoder", plan["decoder"], "--regime", plan["training_regime"], "--task", task,
                        "--stage", "A", "--shots", args.shots, "--cap-seconds", args.cap_seconds,
                        "--draft-seed", PREFLIGHT_SEED, "--claimant-only", "--out", res])
        summary["tasks"][task] = row = task_summary(res / f"{task}.A" / "result.json", task, s, args.shots, tgt.get(task),
                                                    plan["training_regime"])
        row["other_category"] = other_category(s, task, plan["tasks"], row.get("nominal_multiple"))
        if code != 0 or (row.get("dnf") and not row.get("timed_out")):
            failed = True
    summary["ok"] = not failed
    (work / "preflight.json").write_text(json.dumps(summary, indent=1) + "\n")
    print_preflight(out, summary)
    return finish(out, summary)


def task_summary(path, task, s, shots, target, regime):
    try:
        c = json.loads(path.read_text())["decoders"]["claimant"]
    except (OSError, ValueError, KeyError):
        return {"dnf": True, "error": "no result.json"}
    import categories

    full, cap = categories.budget(s, task)
    limits = categories.CATEGORIES[categories.category_of(task)]
    if cap and limits["mean_limit"]:
        cap = cap * limits["mean_limit"] / limits["multiplier"]  # what decides there, not the cap of one job
    row = {"dnf": c["dnf"], "timed_out": c.get("timed_out", False), "error": c.get("error"),
           "wall_seconds": c.get("wall_seconds"), "peak_memory_bytes": c.get("peak_memory_bytes")}
    if c.get("pooled"):
        row.update(failures=c["pooled"]["failures"], shots=c["pooled"]["shots"], lfr=c["pooled"]["lfr"],
                   wilson95=c["pooled"]["wilson95"])
    if row["wall_seconds"] and full and cap:
        # The evaluator's own prediction (evaluate.py calibrate_cap): the fixed cost and the compile time
        # once, the decode time per shot times the budget. Without the harness's timings, all of the
        # wall-clock scales with the shots, which overstates a decoder with a slow compile step.
        meta = c.get("self_reported") or {}
        try:
            comp = sum(float(v) for k, v in meta.items() if k.endswith("_compile_seconds"))
            dec = sum(float(v) for k, v in meta.items() if k.endswith("_decode_seconds"))
        except (TypeError, ValueError):
            comp = dec = 0.0
        if dec > 0:
            proj = max(0.0, row["wall_seconds"] - comp - dec) + comp + dec / shots * full
        else:
            proj = row["wall_seconds"] * full / shots
        row.update(full_shots_per_basis=full, draft_cap_seconds=cap, projected_seconds=round(proj, 1),
                   within_draft_cap=proj <= cap,
                   nominal_multiple=round(proj / cap * (limits["mean_limit"] or limits["multiplier"]), 2))
    if target:
        lead = target["leaders"].get(regime) or {}
        row["reigning_record"] = {"name": lead.get("name"), "lfr": lead.get("lfr")}
    return row


def other_category(s, task, entered, multiple):
    """The same task in the other time category, if a decoder at this multiple of serial BP+LSD-0's time fits it and the
    entry does not name it, else None. Each category has its own record (RULES.md, "Time categories")."""
    import categories

    if not multiple:
        return None
    base, here = categories.split(task)
    for name in categories.ranked(s):
        if name not in entered and categories.task_of(name) == base and categories.category_of(name) != here:
            limits = categories.CATEGORIES[categories.category_of(name)]
            if multiple <= (limits["mean_limit"] or limits["multiplier"]):
                return name
    return None


def say_other_category(out, row, multiple):
    """Tell the author of an entry that fits both time categories, and names one, about the other."""
    if name := row.get("other_category"):
        out.say(f"  at about {multiple:.2f}x serial BP+LSD-0's time this decoder also fits {name}, which the entry does not "
                "name.", "  It has a record of its own. To enter it now, add it to task_ids; later, file the same decoder under "
                "a new id.")


def print_preflight(out, sm):
    out.say("", f"Preflight of submissions/{sm['id']} (draft, {sm['shots_per_basis']} shots per basis, seed "
                f"{sm['draft_seed']}; not an official result)")
    gates = sm.get("checks", {}).get("gates", {})
    out.say("Validity gates: " + ("passed" if sm.get("checks", {}).get("passed") else "FAILED"))
    for name, g in gates.items():
        out.say(f"  {name:<14} {'ok' if g['passed'] else 'FAILED'}" + (f"  ({g['reason']})" if g.get("reason") else ""))
    for task, r in sm.get("tasks", {}).items():
        if r.get("dnf"):
            what = "no result within the preflight cap (warning only)" if r.get("timed_out") else f"DNF: {r.get('error')}"
            out.say(f"  {task:<24} {what}")
            continue
        lo, hi = r.get("wilson95", (None, None))
        line = f"  {task:<24} LFR {r['lfr']:.4f} [{lo:.4f}, {hi:.4f}] ({r['failures']}/{r['shots']})"
        rec = r.get("reigning_record") or {}
        if rec.get("lfr") is not None:
            line += f"  record {rec['lfr']:.4f}"
        if "projected_seconds" in r:
            line += (f"  time {r['wall_seconds']:.1f} s -> ~{r['projected_seconds']:,.0f} s at "
                     f"{r['full_shots_per_basis']} shots/basis vs nominal cap {r['draft_cap_seconds']:,} s"
                     + ("" if r["within_draft_cap"] else "  OVER"))
        out.say(line)
        say_other_category(out, r, r.get("nominal_multiple"))
    out.say("preflight " + ("passed" if sm["ok"] else "FAILED"))


# ---------------------------------------------------------------- bench


def bench_opponent(board, task, regime, against, sid=None):
    """What `--against` names on a task: {id, name, submission, decoder, pinned}, and for a local draft also
    {draft, authors, declared_id}. pinned is true for code from baselines/, which the integrity check pins;
    anything else is a submission's, and untrusted unless it is the user's own draft. sid: the entry
    benched, which is never its own opponent."""
    import site_data

    initial = board["leaders"][f"{task}|initial"]
    if against not in ("leader", "baseline"):
        opp = named_opponent(board, against)
        if opp["pinned"] or task in {str(t).split("@", 1)[0] for t in opp["task_ids"]}:
            return opp
        return {**opp, "note": f"{opp['id']} does not enter this task, so it may do badly here or fail"}
    lead = initial if against == "baseline" else site_data.leader(board, task, regime)[0]
    note = None
    if lead["id"] == sid and initial["id"] != sid:
        lead, note = initial, f"{sid} holds this record itself, so it is compared with the task's best pinned baseline"
    return {**board_opponent(lead), **({"note": note} if note else {})}


def board_opponent(lead):
    import site_data

    return {"id": lead["id"], "name": site_data.leader_name(lead), "submission": lead["submission"],
            "decoder": lead["decoder"], "pinned": lead["submission"] == "baselines"}


def named_opponent(board, against):
    """The opponent of `--against <entry id>` or `--against <directory>`, as bench_opponent gives it. A merged
    entry's id and the path of its directory in this checkout name the same opponent."""
    path = pathlib.Path(against).expanduser().resolve()
    if "/" not in against and (against in board["entries"] or sub_dir(against).is_dir()):
        path = sub_dir(against).resolve()
    name = path.name
    here = path == sub_dir(name).resolve()
    if here:
        # The initial records run from baselines/, which is pinned and may run without the container.
        for lead in board["leaders"].values():
            if lead["id"] == name and lead["submission"] == "baselines":
                return board_opponent(lead)
    if not (path / "submission.json").is_file():
        raise SystemExit(f"--against {against}: not leader, baseline, an entry or a directory with a submission.json. "
                         f"The entries on the board are {', '.join(sorted(board['entries']))}")
    doc = read_envelope(path / "submission.json", f"{path}/submission.json")
    if not isinstance(doc.get("decoder"), str):
        raise SystemExit(f"{path}/submission.json names no decoder")
    opp = {"id": name, "submission": str(path), "decoder": doc["decoder"], "pinned": False}
    declared = doc["task_ids"] if isinstance(doc.get("task_ids"), list) else []
    if here and (name in board["entries"] or merged(name)):
        return {**board_opponent(opp), "task_ids": declared}
    authors = doc.get("authors")
    return {**opp, "name": f"{name} (local draft)", "draft": True, "task_ids": declared, "declared_id": doc.get("submission_id"),
            "authors": authors if isinstance(authors, list) else []}


def known_rate(board, task, opponent):
    """(pooled LFR, source) the opponent is known to have on the task, or (None, None)."""
    import site_data
    from site_limits import leader_rate

    if opponent.get("draft"):
        return None, None
    for regime in site_data.REGIMES:
        if (site_data.leader(board, task, regime)[0] or {}).get("id") == opponent["id"]:
            return leader_rate(board, task, regime)
    entry = board["entries"].get(opponent["id"])
    pooled = (((site_data.task_result(entry, task) if entry else None) or {}).get("claimant") or {}).get("pooled")
    return (pooled["lfr"], f"board/results/{opponent['id']}.json") if pooled else (None, None)


def shots_to_see(lfr, bases, reduction, r):
    """Shots per basis, over all seeds, at which bench shows a true relative reduction: its paired test gives
    p < LOCAL_ALPHA in LOCAL_POWER of runs. With F opponent failures the estimated reduction has a standard
    error of about sqrt(r / F), as in site/site_limits.py. Rounded up to two digits; None when the
    reduction is above r, the most that can occur."""
    if not lfr or not r or reduction > r:
        return None
    exact = r * (_z_sum() / reduction) ** 2 / (lfr * bases)
    step = 10 ** max(0, math.floor(math.log10(exact)) - 1)
    return math.ceil(exact / step) * step


def smallest_visible(failures, r):
    """The smallest true reduction that a run with this many opponent failures shows, or None."""
    reduction = _z_sum() * math.sqrt(r / failures) if failures and r else None
    return reduction if reduction and reduction <= r else None


def _z_sum():
    return NormalDist().inv_cdf(1 - LOCAL_ALPHA) + NormalDist().inv_cdf(LOCAL_POWER)


def bench_plan(board, task, opponent, shots):
    """What a run of this many shots per basis, over all seeds, can show, from the opponent's known rate. r, which
    the run itself measures, is unknown before it, so each figure is given at both ends of DISCORDANCE."""
    from site_limits import DISCORDANCE

    lfr, source = known_rate(board, task, opponent)
    bases = len(board["tasks"][task]["bases"])
    failures = lfr * bases * shots if lfr else None
    return {"opponent_lfr": lfr, "opponent_lfr_source": source, "total_shots_per_basis": shots,
            "expected_opponent_failures": round(failures, 1) if failures else None,
            "smallest_visible_reduction": {f"r={r:g}": smallest_visible(failures, r) for r in DISCORDANCE},
            "shots_per_basis_to_see": {f"{d:g}": {f"r={r:g}": shots_to_see(lfr, bases, d, r) for r in DISCORDANCE}
                                       for d in GUIDE_REDUCTIONS}}


def print_plan(out, task, opponent, plan, args):
    out.say("", f"Plan for {task}, against {opponent['name']}: {args.shots:,} shots per basis"
                + (f" on each of {args.seeds} seeds, {plan['total_shots_per_basis']:,} in all" if args.seeds > 1 else ""))
    if opponent.get("note"):
        out.say(f"  {opponent['note']}")
    if not plan["opponent_lfr"]:
        out.say("  The opponent has no official failure rate here, so bench says how many shots you need after the run.")
        return
    out.say(f"  {opponent['name']} fails {plan['opponent_lfr']:.2%} of shots, so expect it to fail about "
            f"{plan['expected_opponent_failures']:,.0f} times.")
    # The range is over r, from decoders that mostly fail on the same shots to ones that fail on different shots.
    low, high = plan["smallest_visible_reduction"].values()
    if low or high:
        out.say("  A run of this size usually detects only a reduction of that rate by "
                + (f"{low:.0%} to {high:.0%}" if low and high else f"{low or high:.0%}") + " or more.")
    else:
        out.say("  That is too few failures to show any improvement.")
    for d, need in plan["shots_per_basis_to_see"].items():
        out.say(f"  To detect a {float(d):.0%} reduction: about " + " to ".join(f"{n:,}" for n in need.values())
                + " shots per basis, all seeds together.")


def merged(sid):
    """Whether submissions/<id>/ is on the base branch. None when that branch is not known here."""
    base = default_base()
    if git("rev-parse", "--verify", "--quiet", base) is None:
        return None
    return bool(git("ls-tree", base, "--", f"submissions/{sid}"))


def unsandboxed_refusal(sid, opponents, authors=()):
    """Why `bench --unsandboxed` may not run, or None. Without the container a decoder has this user's
    files and network, so only the user's own unmerged drafts and the pinned baselines may run that way."""
    others = sorted({o["id"] for o in opponents.values() if not o["pinned"] and not o.get("draft")})
    if others:
        return (f"--unsandboxed would run {', '.join(others)}, another entry's untrusted code, outside the container: "
                "leave the option out, or pass --against baseline")
    on_base = merged(sid)
    if on_base is None:
        return f"--unsandboxed needs {default_base()} to tell your new entry from a merged one; run `git fetch` first"
    if on_base:
        return (f"submissions/{sid}/ is already merged, so it is treated as another entry's untrusted code: "
                "leave out --unsandboxed. To work on a variant of your own entry without the container, copy it to "
                "a new id")
    handles = {str(a).lstrip("@").lower() for a in authors}
    for o in opponents.values():
        if not o.get("draft"):
            continue
        if any(merged(name) for name in {o["id"], o["declared_id"]} if isinstance(name, str) and name):
            return (f"{o['submission']} has the id of a merged entry, so it is treated as another entry's untrusted "
                    "code: leave out --unsandboxed, or give your own draft an id of its own")
        if not handles & {str(a).lstrip("@").lower() for a in o["authors"]}:
            return (f"{o['submission']} names none of the authors of submissions/{sid}/, so it is treated as another "
                    "person's untrusted code: leave out --unsandboxed")
    return None


def record_chance(pooled, failures, alpha, rule):
    """The chance of a significant record if the true reduction were the one observed, and at both ends of its
    95% interval; or None when too few shots tell the two decoders apart. failures: the reigning record's,
    expected on one official seed."""
    from site_limits import record_power

    r, ci = pooled["discordance_ratio"], pooled["reduction_ci95"]
    if not failures or not ci or min(pooled["opponent"]["failures"], pooled["wins"] + pooled["losses"]) < CHANCE_MIN:
        return None

    def at(delta):
        return record_power(failures, r, min(delta, r), alpha, rule) if delta > 0 else 0.0

    return {"low": at(ci[0]), "observed": at(pooled["reduction"]), "high": at(ci[1])}


def cmd_bench(args, out):
    if args.shots < 1:
        return fail(out, "--shots must be at least 1")
    if args.seed < 0:
        return fail(out, "--seed must not be negative")
    if args.seeds < 1:
        return fail(out, "--seeds must be at least 1")
    if args.out:
        work = pathlib.Path(args.out).resolve()
        if work.exists() and (not work.is_dir() or any(work.iterdir())):
            return fail(out, f"--out {work} is not an empty directory")
        work.mkdir(parents=True, exist_ok=True)
        return run_bench(args, out, work)
    with tempfile.TemporaryDirectory(prefix="decoder-bench-") as tmp:
        return run_bench(args, out, pathlib.Path(tmp))


def run_bench(args, out, work):
    import site_data
    from check_result_bindings import tree_sha256
    from site_limits import alpha_a, expected_failures, rule_in_force

    sid, sub = args.id, envelope(args.id)
    regime, s, board = sub["training_regime"], suite(), site_data.load_board(ROOT)
    ranked = {name for name, _ in ranked_tasks(s)}
    tasks = list(dict.fromkeys(args.task or [t.split("@", 1)[0] for t in sub["task_ids"]]))
    bad = [t for t in tasks if t not in ranked]
    if bad or not tasks:
        return fail(out, f"unknown tasks {bad}; the ranked tasks are {sorted(ranked)}" if bad else "the entry names no task")
    opponents = {t: bench_opponent(board, t, regime, args.against, sid) for t in tasks}
    if same := [t for t, o in opponents.items() if o["id"] == sid and not o.get("draft")
                or pathlib.Path(o["submission"]) == sub_dir(sid).resolve()]:
        return fail(out, f"on {', '.join(same)} this would compare {sid} with itself: pick other tasks with --task, "
                         "or another opponent with --against <entry id>")
    if args.unsandboxed and (why := unsandboxed_refusal(sid, opponents, sub.get("authors") or ())):
        return fail(out, why)
    seeds = [args.seed + SEED_STRIDE * i for i in range(args.seeds)]
    # Known before any decoding: what this many shots can show, and how many would show more.
    plans = {t: bench_plan(board, t, opponents[t], args.shots * args.seeds) for t in tasks}
    for t in tasks:
        print_plan(out, t, opponents[t], plans[t], args)
    if any(p["opponent_lfr"] for p in plans.values()):
        out.say("", "Of two figures, the first is for decoders that mostly fail on the same shots, the second for ones that do not.",
                "Add shots with --shots, or in parts with --seeds: the time cap is per seed.")
    out.say("")
    summary = {"ok": False, "id": sid, "label": "local draft, never official", "regime": regime, "against": args.against,
               "shots_per_basis": args.shots, "seed": args.seed, "seeds": seeds,
               "next_seed": seeds[-1] + SEED_STRIDE, "cap_seconds": args.cap_seconds,
               "sandboxed": not args.unsandboxed, "files_sha256": submission_digest(sid), "tasks": {}}
    if args.plan:
        summary.update(ok=True, planned_only=True, tasks={
            t: {"opponent": opponent_row(opponents[t]), "plan": plans[t]} for t in tasks})
        return finish(out, summary)
    py = need_venv()
    need_suite()
    sources = {}  # where each opponent's code runs from: baselines/, or a copy of its files
    for o in opponents.values():
        if o["pinned"]:
            sources[o["id"]] = ROOT / o["submission"]
        elif o["id"] not in sources:
            sources[o["id"]] = copy_submission(ROOT / o["submission"], work / "opponents" / o["id"])
            judged = None if o.get("draft") else (board["entries"].get(o["id"]) or {}).get("submission_tree_sha256")
            if judged and tree_sha256(sources[o["id"]]) != judged:
                return fail(out, f"submissions/{o['id']}/ here differs from the files its official result is for: restore "
                                 f"it with `git checkout {default_base()} -- submissions/{o['id']}`")
    image = UNSANDBOXED if args.unsandboxed else IMAGE
    if not args.unsandboxed and not args.no_build:
        if out.run([sys.executable, "runner/worker_image.py", "prepare", "--or-build", "--tag", IMAGE]) != 0:
            return fail(out, "could not pull or build the worker image")
    mine = copy_submission(sub_dir(sid), work / "candidate" / sid)

    def decode(task, seed, role, submission, decoder, entry_id, shots):
        """One decoder on the task's draft shots of one seed: (its output directory, its task_summary)."""
        res = work / f"seed-{seed}" / role if len(seeds) > 1 else work / role
        out.run([py, "evaluator/evaluate.py", "task", "--submission", submission, "--submission-id", entry_id,
                 "--decoder", decoder, "--regime", regime, "--task", task, "--stage", "A", "--shots", shots,
                 "--cap-seconds", args.cap_seconds, "--draft-seed", seed, "--claimant-only", "--image", image,
                 "--out", res])
        d = res / f"{task}.A"
        return d, task_summary(d / "result.json", task, s, shots, None, regime)

    ok = True
    for task in tasks:
        opp = opponents[task]
        row = {"opponent": opponent_row(opp), "dnf": {}, "time": {}, "plan": plans[task]}
        summary["tasks"][task] = row
        runs, ref = [], {}
        for seed in seeds:
            jobs = [(task, seed, "claimant", mine, sub["decoder"], sid, args.shots),
                    (task, seed, "opponent", sources[opp["id"]], opp["decoder"], opp["id"], args.shots)]
            if seed == seeds[0]:  # the speeds are measured once, on the first seed
                jobs.append((task, seed, "reference", ROOT / "baselines", "baselines:bplsd", "baseline-bplsd0",
                             min(args.shots, TIMING_SHOTS)))
            # Side by side where a core each is free: quicker, and a busy machine then slows all three alike, which
            # keeps the time ratio fair. Each decoder has one CPU in the container either way.
            with concurrent.futures.ThreadPoolExecutor(len(jobs) if (os.cpu_count() or 1) > len(jobs) else 1) as pool:
                done = dict(zip((j[2] for j in jobs), pool.map(lambda job: decode(*job), jobs)))
            for role, (_, t) in done.items():
                if t["dnf"]:
                    row["dnf"][role] = f"{t.get('error')} (seed {seed})" if len(seeds) > 1 else t.get("error")
                if seed == seeds[0]:
                    row["time"][role] = {k: t.get(k) for k in ("wall_seconds", "projected_seconds")}
            if seed == seeds[0]:
                ref = done["reference"][1]
            runs.append((done["claimant"][0], done["opponent"][0]))
            if {"claimant", "opponent"} & set(row["dnf"]):
                break  # the seeds are only ever reported together, so the rest would be wasted
        base = ref.get("projected_seconds")
        for role in ("claimant", "opponent"):
            proj = row["time"][role]["projected_seconds"]
            row["time"][role]["vs_serial_bplsd0"] = round(proj / base, 2) if proj and base else None
        row["other_category"] = other_category(s, task, {*tasks, *(t.split("@", 1)[0] for t in sub["task_ids"])},
                                               row["time"]["claimant"]["vs_serial_bplsd0"])
        if row["dnf"]:
            ok = False
        if {"claimant", "opponent"} & set(row["dnf"]):
            continue
        cmd = [str(py), "-P", str(ROOT / "cli" / "paired.py"), "--claimant", *(str(c) for c, _ in runs),
               "--opponent", *(str(o) for _, o in runs)]
        p = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
        if p.returncode:
            return fail(out, f"{task}: could not compare the two runs: {p.stderr.strip()[-500:]}", **summary)
        row.update(json.loads(p.stdout))
        for seed, x in zip(seeds, row["seeds"]):
            x["seed"] = seed
        pooled, r = row["pooled"], row["pooled"]["discordance_ratio"]
        if min(pooled["opponent"]["failures"], pooled["wins"] + pooled["losses"]) >= CHANCE_MIN:
            lfr = plans[task]["opponent_lfr"] or pooled["opponent"]["lfr"]
            row["shots_per_basis_to_see"] = {f"{d:g}": shots_to_see(lfr, len(row["bases"]), d, r) for d in GUIDE_REDUCTIONS}
        if args.against == "leader" and not opp.get("note"):
            row["record_chance"] = record_chance(row["pooled"], expected_failures(board, task, regime), alpha_a(board, task),
                                                 rule_in_force(board))
    summary["ok"] = ok
    if args.out:
        (work / "bench.json").write_text(json.dumps(summary, indent=1) + "\n")
    print_bench(out, summary)
    return finish(out, summary)


def copy_submission(source, target):
    """Copy the files a submission may hold, and only those, as preflight does."""
    target.mkdir(parents=True)
    for f in allowed_files(source):
        shutil.copy2(f, target / f.name)
    return target


def opponent_row(opp):
    return {"id": opp["id"], "name": opp["name"], "local_draft": bool(opp.get("draft")),
            **({"note": opp["note"]} if opp.get("note") else {})}


def in_words(pooled):
    """The paired test in a sentence, for a reader new to it."""
    if pooled["p_value"] < LOCAL_ALPHA:
        return f"your decoder did better, by more than luck easily explains (p below {LOCAL_ALPHA:g})"
    if pooled["p_value_worse"] < LOCAL_ALPHA:
        return f"your decoder did worse, by more than luck easily explains (p below {LOCAL_ALPHA:g})"
    return "no clear difference: a gap this small can be luck at this number of shots"


def print_bench(out, sm):
    seeds = sm["seeds"]
    which = (f"on each of {len(seeds)} seeds, {', '.join(map(str, seeds))}, all pooled" if len(seeds) > 1 else f"seed {sm['seed']}")
    out.say("", f"Bench of submissions/{sm['id']}: LOCAL DRAFT, never an official result ({sm['shots_per_basis']} shots per "
                f"basis, {which}, " + ("in the worker image" if sm["sandboxed"] else "without the container") + ")")

    def rate(x):
        return f"{x['lfr']:.4f} [{x['wilson95'][0]:.4f}, {x['wilson95'][1]:.4f}] ({x['failures']})"

    def pct(x):
        return "-" if x is None else f"{x:+.1%}"

    import categories

    chances, timed = False, f" on seed {seeds[0]}" if len(seeds) > 1 else ""
    for task, r in sm["tasks"].items():
        limit = categories.CATEGORIES[categories.category_of(task)]
        limit, what = limit["mean_limit"] or limit["multiplier"], "limit" if limit["mean_limit"] else "cap"
        out.say("", f"{task}  against {r['opponent']['name']}")
        for role, why in r["dnf"].items():
            out.say(f"  {role} did not finish: {why}")
        if "pooled" in r:
            out.say(f"  result: {in_words(r['pooled'])}")
        for name, x in [("pooled", r["pooled"]), *r["bases"].items()] if "pooled" in r else []:
            ci, ratio = x["reduction_ci95"], x["discordance_ratio"]
            out.say(f"  {name:<7} LFR {rate(x['claimant'])} vs {rate(x['opponent'])} in {x['shots']} shots",
                    f"          {x['wins']} wins, {x['losses']} losses, p = {x['p_value']:.2g}; reduction {pct(x['reduction'])}"
                    + (f" [{pct(ci[0])}, {pct(ci[1])}]" if ci else "")
                    + f"; r = {'-' if ratio is None else f'{ratio:.2f}'}")
        if "pooled" in r and len(seeds) > 1:
            out.say("  wins-losses of each seed, for information only: "
                    + ", ".join(f"{x['wins']}-{x['losses']}" for x in r["seeds"]))
        if "shots_per_basis_to_see" in r:
            out.say("  shots per basis to detect a true reduction at this r, all seeds together: " + ", ".join(
                f"{float(d):.0%} about {n:,}" if n else f"{float(d):.0%} cannot occur"
                for d, n in r["shots_per_basis_to_see"].items()))
        for role in ("claimant", "opponent"):
            t = r["time"][role]
            if t["vs_serial_bplsd0"] is not None:
                over = f"  OVER THE {what.upper()}" if role == "claimant" and t["vs_serial_bplsd0"] > limit else ""
                out.say(f"  {role:<9} {t['wall_seconds']:.1f} s here{timed}; at the full budget about {t['vs_serial_bplsd0']:.2f}x "
                        f"serial BP+LSD-0 (the {what} is {limit:g}x){over}")
        say_other_category(out, r, r["time"]["claimant"]["vs_serial_bplsd0"])
        if r.get("record_chance"):
            c, chances = r["record_chance"], True
            out.say(f"  chance of a significant record: {c['low']:.0%} to {c['high']:.0%} ({c['observed']:.0%} if the true "
                    "reduction is the one observed)")
        elif "record_chance" in r:
            out.say(f"  chance of a significant record: not given: it needs {CHANCE_MIN} failures of the record and {CHANCE_MIN} shots that tell them apart; raise --shots or --seeds")
    out.say("")
    if chances:
        out.say("The chance is for one claim at the full budget, over the 95% interval of the reduction.")
    if any("pooled" in r for r in sm["tasks"].values()):
        out.say("These figures are too good if you picked this variant as the best of several on these shots, or kept "
                "adding seeds until", f"they looked good. Then confirm it once on new shots, with --seed {sm['next_seed']}.")
    if not sm["sandboxed"]:
        out.say("Timings without the container are rough: `preflight` or a run without --unsandboxed measures them in the image.")
    out.say("bench " + ("finished" if sm["ok"] else "FAILED: a decoder did not finish"))


# ---------------------------------------------------------------- targets


def targets_data():
    import site_data
    from site_limits import DISCORDANCE, alpha_a, expected_failures, leader_rate, mde, record_power, rule_in_force  # the board prints the same figures

    board = site_data.load_board(ROOT)
    rule = rule_in_force(board)
    rows = []
    for name, entry in board["tasks"].items():
        shots, cap = site_data.task_budget(board, name)
        shards = board["suite"].get("shards", 1)
        alpha = alpha_a(board, name)
        leaders = {}
        for regime in site_data.REGIMES:
            lead, initial = site_data.leader(board, name, regime)
            lfr, source = leader_rate(board, name, regime)
            failures = expected_failures(board, name, regime)
            leaders[regime] = {
                "id": (lead or {}).get("id"), "name": site_data.leader_name(lead), "initial": initial,
                "lfr": lfr, "lfr_source": source, "expected_failures": round(failures, 1) if failures else None,
                "mde": {f"r={r:g}": (round(m, 4) if (m := mde(failures, r, alpha, rule)) is not None else None)
                        for r in DISCORDANCE},
                "power_5": {f"r={r:g}": (round(record_power(failures, r, 0.05, alpha, rule), 4) if failures else None)
                            for r in DISCORDANCE},
                "power_10": {f"r={r:g}": (round(record_power(failures, r, 0.10, alpha, rule), 4) if failures else None)
                             for r in DISCORDANCE},
            }
        rows.append({"task": name, "track": entry["track"], "code": entry["code"], "p": entry["p"],
                     "role": entry["role"], "shots_per_basis": shots, "shards": shards, "cap_seconds": cap, "leaders": leaders})
    return {"status": board["status"], "main_run": (board.get("main_run") or {}).get("run"), "tasks": rows}


def cmd_targets(args, out):
    from site_limits import POWER

    data = targets_data()
    out.say(f"Reigning records ({data['status']}; LFR pooled over both bases; MDE: the smallest relative "
            f"reduction that is a significant record with {POWER:.0%} probability at this budget; '-' where "
            "no reduction up to r, the most that can occur, gets there; power(5%) / power(10%) are the chance "
            "a true 5% or 10% cut wins)")
    for t in data["tasks"]:
        out.say(f"{t['task']}  ({t['role']}, p={t['p']}, {t['shards']} shards of {t['shots_per_basis']} shots/basis, "
                f"nominal cap {t['cap_seconds']:,} s)")
        for regime, lead in t["leaders"].items():
            lfr = "-" if lead["lfr"] is None else f"{lead['lfr']:.4f}"
            f_txt = "-" if lead["expected_failures"] is None else f"{lead['expected_failures']:,.1f}"
            m = "  ".join(f"MDE({k}) " + ("-" if v is None else f"{v:.2%}") for k, v in lead["mde"].items())
            p5 = "  ".join(f"P5({k}) " + ("-" if v is None else f"{v:.1%}") for k, v in lead["power_5"].items())
            p10 = "  ".join(f"P10({k}) " + ("-" if v is None else f"{v:.1%}") for k, v in lead["power_10"].items())
            out.say(f"  {regime:<18} {lead['name'] or '-'}  LFR {lfr}  F {f_txt}  {m}  {p5}  {p10}")
    return finish(out, {"ok": True, **data})


# ---------------------------------------------------------------- pr

TEMPLATE = ROOT / ".github" / "pull_request_template.md"


def template_fields():
    """The template's paragraphs, its comment removed: [(label or None, text)].

    label is a field's bold marker with its closing punctuation, for `**Label:**` and for a question
    such as `**What does this entry try?**`."""
    text = re.sub(r"<!--.*?-->\s*", "", TEMPLATE.read_text(encoding="utf-8"), flags=re.S)
    paras = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    return [((m.group(1) if (m := re.match(r"\*\*(.+?[:?])\*\*", p)) else None), p) for p in paras]


def format_check(sid):
    """Run verify/check_submissions_format.py on submissions/<id>/: (passed, its output)."""
    p = subprocess.run([sys.executable, str(ROOT / "verify" / "check_submissions_format.py"), "--files",
                        f"submissions/{sid}"], cwd=ROOT, capture_output=True, text=True)
    return p.returncode == 0, (p.stdout + p.stderr).strip()


def current_preflight(sid, notes):
    """The last preflight of submissions/<id>/, or None when there is none or it ran other files."""
    pf = preflight_dir(sid) / "preflight.json"
    try:
        sm = json.loads(pf.read_text())
    except (OSError, ValueError):
        notes.append(f"no preflight results; run `preflight {sid}` to add them")
        return None
    if sm.get("id") != sid or sm.get("files_sha256") != submission_digest(sid):
        notes.append(f"the last preflight ran other files than submissions/{sid}/ holds now, so its results are "
                     f"left out; run `preflight {sid}` again to add them")
        return None
    return sm


def draft_body(sid, method=None, tries=None, no_ai=False):
    """The pull-request body: the template's fields filled from submission.json, the format check run
    now and the last preflight of these exact files. Returns {body, notes, has_preflight, format_ok}."""
    doc = envelope(sid)
    tasks = [t.split("@", 1)[0] for t in doc.get("task_ids", [])]
    claims = doc.get("claims") or []
    prov = doc.get("provenance") or {}
    method = method or doc.get("description")
    notes = []
    regime = doc.get("training_regime")
    why = ("it works from the detector error model alone" if regime == "general"
           else "it was tuned or trained on these tasks")
    # AI assistance is always a deliberate statement: what provenance records, or "none" only with --no-ai.
    if prov.get("agent_model") or prov.get("agent_harness"):
        ai = (", ".join(x for x in (prov.get("agent_model"), prov.get("agent_harness")) if x)
              + ", also recorded in provenance.agent_model and provenance.agent_harness")
    else:
        ai = "none" if no_ai else None
    claim = (f"; claims a significant record on {', '.join(f'`{c}`' for c in claims)}" if claims
             else "; no significant-record claim")
    format_ok, format_out = format_check(sid)
    local = (f"`python3 verify/check_submissions_format.py --files submissions/{sid}` "
             + ("passed" if format_ok else "FAILED"))
    if not format_ok:
        notes.append(f"the format check fails on submissions/{sid}/ (run `format {sid}`, then `pr` again): "
                     + (format_out.splitlines() or ["see verify/check_submissions_format.py"])[-1])
    extra = []
    sm = current_preflight(sid, notes)
    if sm:
        chk = sm.get("checks", {})
        local += (f", and `python evaluator/evaluate.py checks --submission submissions/{sid} --decoder "
                  f"{sm.get('decoder')} --regime {sm.get('regime')}` " + ("passed" if chk.get("passed") else "failed")
                  + " (" + ", ".join(f"{k} {'ok' if g['passed'] else 'failed'}" for k, g in chk.get("gates", {}).items())
                  + ")")
        extra = [f"Local draft run in the worker image, {sm['shots_per_basis']} shots per basis, seed "
                 f"{sm['draft_seed']} (not an official result):",
                 "| task | LFR | 95% interval | time (s) | projected at the budget (s) | nominal cap (s) |\n"
                 "|---|---|---|---|---|---|\n" + "\n".join(
                     f"| `{t}` | DNF | | | | |" if r.get("dnf") else
                     f"| `{t}` | {r['lfr']:.4f} | [{r['wilson95'][0]:.4f}, {r['wilson95'][1]:.4f}] | "
                     f"{r.get('wall_seconds') or 0:.1f} | {r.get('projected_seconds', '-')} | "
                     f"{r.get('draft_cap_seconds', '-')} |" for t, r in sm.get("tasks", {}).items())]
    # What the entry tries is the entrant's own statement and nothing in submission.json says it, so
    # without --tries the template's placeholder stays and a note asks for it, as for Method.
    values = {
        "What does this entry try": tries,
        "Decoder": f"`{doc.get('decoder')}`, a `sinter.Decoder` in pure Python",
        "Training regime": f"`{regime}`: {why}",
        "Tasks": ", ".join(f"`{t}`" for t in tasks) + claim,
        "Method": method,
        "Local check": local + ".",
        "AI assistance": ai,
    }
    hints = {"Method": ": pass --method or add a description to submission.json",
             "What does this entry try": ": pass --tries",
             "AI assistance": (": record the model and tool in provenance.agent_model and "
                               "provenance.agent_harness of submission.json, or pass --no-ai if no AI helped")}
    out = []
    for label, text in template_fields():
        if label is None:
            out.append(text)
            continue
        name = label[:-1]
        if values.get(name):
            out.append(f"**{label}** {values[name]}")
        else:
            out.append(text)
            notes.append(f"fill in the {name!r} field" + hints.get(name, ""))
        if name == "Local check":
            out += extra
    return {"body": "\n\n".join(out) + "\n", "notes": notes, "has_preflight": bool(sm), "format_ok": format_ok}


def cmd_pr(args, out):
    d = draft_body(args.id, args.method, args.tries, args.no_ai)
    body, notes = d["body"], d["notes"]
    dest = pathlib.Path(args.out) if args.out else ROOT / "build" / "cli" / f"pr-body-{args.id}.md"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(body, encoding="utf-8")
    if not out.json:
        out.say(body)
    for n in notes:
        out.say(f"note: {n}")
    out.say(f"wrote {dest}; open the pull request with `gh pr create --body-file {dest}`")
    return finish(out, {"ok": d["format_ok"], "id": args.id, "body_file": str(dest), "body": body,
                        "has_preflight": d["has_preflight"], "format_ok": d["format_ok"], "notes": notes})


# ---------------------------------------------------------------- hooks


def cmd_hooks(args, out):
    code = out.run(["git", "config", "core.hooksPath", ".githooks"])
    out.say("git now runs .githooks/pre-push: the offline pull-request checks before every push "
            "(skip once with `git push --no-verify`)")
    return finish(out, {"ok": code == 0, "hooks_path": ".githooks"})


# ---------------------------------------------------------------- main


class ArgError(Exception):
    """An argument error, raised instead of argparse's exit so that --json can still print JSON."""

    def __init__(self, parser, message):
        super().__init__(message)
        self.parser = parser


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ArgError(self, message)


def parser():
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--json", action="store_true", default=argparse.SUPPRESS,
                        help="print one JSON document on stdout; tool output goes to stderr")
    # The top level has its own --json: an action shared through `parents` would share its default too.
    ap = Parser(prog="decoder", description=__doc__.splitlines()[0])
    ap.add_argument("--json", action="store_true", help="the same as --json after the command")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("setup", parents=[common], help="create .venv, fetch the board and build the suite")
    p.add_argument("--board", help="an existing clone of qldpc-challenge (default: build/qldpc-challenge)")
    p.set_defaults(fn=cmd_setup)

    p = sub.add_parser("new", parents=[common], help="scaffold submissions/<id>/ with a decoder stub")
    p.add_argument("id")
    p.add_argument("--author", action="append", required=True,
                   help="GitHub handle; repeat for co-authors. Include whoever opens the pull request")
    sel = p.add_mutually_exclusive_group()
    sel.add_argument("--track", choices=("qldpc-memory", "surface-memory", "color-memory", "logical-gates", "all"), default="qldpc-memory",
                     help="enter every ranked task of this track (default: qldpc-memory)")
    sel.add_argument("--task", action="append", help="a ranked task, <track>.<code>, or <track>.<code>.1x in the 1x time "
                     "category from suite version 0.2; repeat for more")
    p.add_argument("--claim", action="append", help="claim a significant record on this task (uses an attempt)")
    p.add_argument("--regime", choices=("general", "instance_specific"), default="general")
    p.add_argument("--method", help="what the decoder does, in a sentence (submission.json description)")
    p.add_argument("--source-repository", default="unpublished")
    p.add_argument("--source-revision", default="unpublished")
    p.add_argument("--agent-model", help="the AI model that helped, if any")
    p.add_argument("--agent-harness", help="the AI tool that helped, if any")
    p.add_argument("--paper", help="an https:// link to the paper the method comes from, if any")
    p.add_argument("--kind", choices=("original", "reimplementation", "extension"),
                   help="your own method, a published one, or a published one changed or combined with others")
    p.add_argument("--force", action="store_true", help="overwrite an existing, unmerged submissions/<id>/")
    p.set_defaults(fn=cmd_new)

    p = sub.add_parser("format", parents=[common], help="refresh artifact.sha256 and rewrite submission.json canonically")
    p.add_argument("id")
    p.set_defaults(fn=cmd_format)

    p = sub.add_parser("check", parents=[common], help="run verify/run_pr_checks.py on the branch, as CI does")
    p.add_argument("id", nargs="?", help="the submission the branch adds (sets the default author and body)")
    p.add_argument("--author", help="GitHub login that opens the pull request (default: the first author)")
    p.add_argument("--base", help="base ref (default: <remote>/main of this repository, else origin/main)")
    p.add_argument("--body-file", help="the pull-request description (default: the one `pr` wrote, else drafted as `pr` does)")
    p.add_argument("--offline", action="store_true", help="skip the authorship and prose checks")
    p.add_argument("--pre-push", action="store_true",
                   help="read the pushed refs from stdin, as git gives them to a pre-push hook, and check each "
                        "pushed commit (implies --offline; deletions pass)")
    p.set_defaults(fn=cmd_check)

    p = sub.add_parser("preflight", parents=[common], help="run the evaluator's checks and a short draft run in the "
                                                          "worker image, as preflight.yml does")
    p.add_argument("id")
    p.add_argument("--task", action="append", help="only this task (repeatable; default: every declared task)")
    p.add_argument("--shots", type=int, default=PREFLIGHT_SHOTS, help=f"shots per basis (default {PREFLIGHT_SHOTS})")
    p.add_argument("--cap-seconds", type=int, default=PREFLIGHT_CAP_S,
                   help=f"cap per task run (default {PREFLIGHT_CAP_S}, as in preflight.yml)")
    p.add_argument("--no-build", action="store_true", help="reuse the worker image already pulled or built")
    p.set_defaults(fn=cmd_preflight)

    p = sub.add_parser("bench", parents=[common], help="compare the entry with the reigning record on the same local "
                                                       "draft shots: failures, paired test, speed")
    p.add_argument("id")
    p.add_argument("--task", action="append", help="only this ranked task (repeatable; default: every declared task)")
    p.add_argument("--shots", type=int, default=BENCH_SHOTS, help=f"shots per basis (default {BENCH_SHOTS})")
    p.add_argument("--seed", type=int, default=BENCH_SEED,
                   help=f"draft seed (default {BENCH_SEED}); use a new one to confirm a variant you picked")
    p.add_argument("--seeds", type=int, default=1, metavar="N",
                   help="decode --shots on each of N seeds, counting up from --seed in steps of 2, and pool them all "
                        "(default 1)")
    p.add_argument("--against", default="leader", metavar="OPPONENT",
                   help="leader: the reigning record of the entry's regime (default); baseline: the task's best pinned "
                        "baseline; an entry's id; or the directory of another local draft (./leader for one of that name)")
    p.add_argument("--plan", action="store_true", help="only say what this many shots can show, and decode nothing")
    p.add_argument("--cap-seconds", type=int, default=BENCH_CAP_S, help=f"cap per decoder and task (default {BENCH_CAP_S})")
    p.add_argument("--unsandboxed", action="store_true",
                   help="run without the container, which is quicker but gives the code your files and network: only "
                        "for your own unmerged drafts, against a pinned baseline or each other")
    p.add_argument("--no-build", action="store_true", help="reuse the worker image already pulled or built")
    p.add_argument("--out", help="keep the results in this new or empty directory (default: a temporary one, removed)")
    p.set_defaults(fn=cmd_bench)

    p = sub.add_parser("targets", parents=[common], help="each task's reigning record, LFR, cap and MDE")
    p.set_defaults(fn=cmd_targets)

    p = sub.add_parser("pr", parents=[common], help="draft the pull-request body from the template and preflight")
    p.add_argument("id")
    p.add_argument("--method", help="what the decoder does (default: submission.json description)")
    p.add_argument("--tries", help="what the entry tries, for the template's first field (no default: "
                                   "the placeholder stays until you say it)")
    p.add_argument("--no-ai", action="store_true",
                   help="state that no AI helped; without it, and with no agent_model or agent_harness in "
                        "submission.json, the AI assistance field keeps its placeholder")
    p.add_argument("--out", help="where to write the body (default: build/cli/pr-body-<id>.md)")
    p.set_defaults(fn=cmd_pr)

    p = sub.add_parser("hooks", parents=[common], help="make git run .githooks/pre-push")
    p.set_defaults(fn=cmd_hooks)
    return ap


def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    try:
        args = parser().parse_args(argv)
    except ArgError as e:
        # With --json, an argument error is one JSON document too, with argparse's exit code.
        if "--json" in argv:
            print(json.dumps({"ok": False, "error": str(e), "usage": e.parser.format_usage().strip()}, indent=1))
        else:
            e.parser.print_usage(sys.stderr)
            print(f"{e.parser.prog}: error: {e}", file=sys.stderr)
        return 2
    out = Out(args.json)
    try:
        return args.fn(args, out)
    except SystemExit as e:
        if isinstance(e.code, str):
            return fail(out, e.code)
        raise


if __name__ == "__main__":
    sys.exit(main())
