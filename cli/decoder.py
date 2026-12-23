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
    uv run cli/decoder.py bench <id> [--task T ...] [--shots N] [--seed N] [--against leader|BASELINE] [--unsandboxed]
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
- `bench` mirrors no workflow: it decodes development shots with the entry and
  an opponent, through the evaluator's own runner, and compares them.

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
import hashlib  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import pathlib  # noqa: E402
import re  # noqa: E402
import shutil  # noqa: E402
import signal  # noqa: E402
import subprocess  # noqa: E402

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
# bench's sampling seeds are 62 hashed bits on top of this offset, so they lie in [2^62, 2^63): above every
# seed the evaluator can draw (evaluate.py fresh_seed, 62 random bits) and every freeze range (freeze/common.py).
BENCH_SEED_BASE = 1 << 62
BENCH_SHOTS = 200
BENCH_NOTICE = ("local draft data on development shots: not an official result, never on the board, "
                "and not evidence for a claim")

sys.path.insert(0, str(ROOT / "verify"))
sys.path.insert(0, str(ROOT / "site"))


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
    """[(name, track)] of the scored and reference tasks, in suite order."""
    names = {}
    for t in (s or suite())["tasks"]:
        if t.get("role") in ("scored", "reference"):
            names.setdefault(f"{t['track']}.{t['code']}", t["track"])
    return list(names.items())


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
    return json.loads(path.read_text())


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
        tasks = [n for n, track in ranked_tasks(s) if args.track in ("all", track)]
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
    author = args.author
    if not author and args.id:
        authors = envelope(args.id).get("authors") or []
        author = authors[0].lstrip("@") if authors else None
    body = pathlib.Path(args.body_file) if args.body_file else None
    if body is None and args.id and (tmp / f"pr-body-{args.id}.md").is_file():
        body = tmp / f"pr-body-{args.id}.md"  # the description `pr` drafted, as it will be filed
    if body is None:
        body = tmp / "pr-body.md"
        body.write_text(draft_body(args.id)["body"] if args.id else "A change checked locally.\n", encoding="utf-8")
    if args.offline or not author:
        results = offline_checks(out, ROOT, base, body)
        if not args.offline:
            results.update({n: "skipped (no --author)" for n in ("authorship", "prose")})
        code = 1 if any(v.startswith("FAILED") for v in results.values()) else 0
        out.say("", "Repository checks" + (" (offline)" if args.offline else "") + ":",
                *(f"  {n:<20} {v}" for n, v in results.items()))
    else:
        cmd = [sys.executable, str(ROOT / "verify" / "run_pr_checks.py"), "--root", str(ROOT), "--base", base,
               "--author", author, "--body-file", str(body)]
        out.say("$ " + " ".join(cmd))
        p = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
        out.say(p.stdout.rstrip(), p.stderr.rstrip())
        code, results = p.returncode, parse_pr_checks(p.stdout)
    return finish(out, {"ok": code == 0, "id": args.id, "base": base, "author": author, "body_file": str(body),
                        "checks": results})


# ---------------------------------------------------------------- preflight


def preflight_dir(sid):
    return ROOT / "build" / "preflight" / sid


def submission_files(sid):
    """The files of submissions/<id>/ that a submission may hold, which preflight copies and runs."""
    from check_submission_scope import is_submission_file

    return [f for f in sorted(sub_dir(sid).iterdir())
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
                           "--regime", plan["training_regime"], "--tracks", *plan["tracks"], "--out", res])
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
        if code != 0 or (row.get("dnf") and not row.get("timed_out")):
            failed = True
    summary["ok"] = not failed
    (work / "preflight.json").write_text(json.dumps(summary, indent=1) + "\n")
    print_preflight(out, summary)
    return finish(out, summary)


def project_seconds(wall, meta, shots, full):
    """The wall-clock at `full` shots per basis of a decode that took `wall` seconds for `shots`.

    The evaluator's own prediction (evaluate.py calibrate_cap): the fixed cost and the compile time once,
    the decode time per shot times the budget. Without the harness's timings, all of the wall-clock
    scales with the shots, which overstates a decoder with a slow compile step."""
    comp, dec = harness_seconds(meta)
    if dec > 0:
        return max(0.0, wall - comp - dec) + comp + dec / shots * full
    return wall * full / shots


def harness_seconds(meta):
    """(compile, decode) seconds over both bases, as runner/worker.py reports them; zeros without them."""
    try:
        return tuple(sum(float(v) for k, v in (meta or {}).items() if k.endswith(f"_{part}_seconds"))
                     for part in ("compile", "decode"))
    except (TypeError, ValueError):
        return 0.0, 0.0


def task_summary(path, task, s, shots, target, regime):
    try:
        c = json.loads(path.read_text())["decoders"]["claimant"]
    except (OSError, ValueError, KeyError):
        return {"dnf": True, "error": "no result.json"}
    full = (s.get("shots_per_basis") or {}).get(task)
    cap = (s.get("cap_seconds") or {}).get(task)
    row = {"dnf": c["dnf"], "timed_out": c.get("timed_out", False), "error": c.get("error"),
           "wall_seconds": c.get("wall_seconds"), "peak_memory_bytes": c.get("peak_memory_bytes")}
    if c.get("pooled"):
        row.update(failures=c["pooled"]["failures"], shots=c["pooled"]["shots"], lfr=c["pooled"]["lfr"],
                   wilson95=c["pooled"]["wilson95"])
    if row["wall_seconds"] and full and cap:
        proj = project_seconds(row["wall_seconds"], c.get("self_reported"), shots, full)
        row.update(full_shots_per_basis=full, draft_cap_seconds=cap, projected_seconds=round(proj, 1),
                   within_draft_cap=proj <= cap)
    if target:
        lead = target["leaders"].get(regime) or {}
        row["reigning_record"] = {"name": lead.get("name"), "lfr": lead.get("lfr")}
    return row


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
                     f"{r['full_shots_per_basis']} shots/basis vs draft cap {r['draft_cap_seconds']:,} s"
                     + ("" if r["within_draft_cap"] else "  OVER"))
        out.say(line)
    out.say("preflight " + ("passed" if sm["ok"] else "FAILED"))


# ---------------------------------------------------------------- bench


def in_venv():
    """Whether this interpreter is .venv's own: bench samples with stim and tests with scipy."""
    return os.path.abspath(sys.executable) == os.path.abspath(VENV_PY)


def bench_seed(tid, seed):
    """The sampling seed of one basis of a task for the user's --seed (see BENCH_SEED_BASE)."""
    h = hashlib.sha256(f"decoder-challenge bench|{tid}|{seed}".encode()).digest()
    return BENCH_SEED_BASE + (int.from_bytes(h[:8], "big") >> 2)


def refuse_unsandboxed(sid):
    """Why submissions/<id>/ may not run outside the container, or None.

    AGENTS.md: another entry's decoder.py is untrusted and runs only in the container. Every entry already on
    the base branch is refused, the user's own too, since nothing here can tell whose it is. For the rest the
    user answers: the help says the option is for a decoder they wrote."""
    base = default_base()
    if git("rev-parse", "--verify", "--quiet", f"{base}^{{commit}}") is None:
        return (f"--unsandboxed needs {base}, to tell your own draft from a merged entry: run `git fetch`, "
                "or leave the option out")
    if git("cat-file", "-e", f"{base}:submissions/{sid}") is not None:
        return (f"submissions/{sid}/ is already on {base}. A merged entry's code is untrusted and runs only in the "
                "worker container: leave out --unsandboxed, which is for a draft of your own")
    return None


def bench_opponent(evaluate, s, task, regime, against):
    """The entry to compare with: {id, submission, decoder, trusted, reigning_record}.

    `trusted` holds only for the pinned decoders of baselines/baselines.py. A reigning record that is a
    contributed entry is not, and never runs outside the container."""
    leader = evaluate.leader_for(task, regime)
    entry = leader
    if against != "leader":
        key, track = against.removeprefix("baseline-"), task.split(".", 1)[0]
        usable = [k for k, b in s["baselines"].items() if track in b["tracks"]]
        if key not in usable:
            raise SystemExit(f"--against {against}: for {task} it must be `leader` or one of {', '.join(usable)}")
        entry = {"id": f"baseline-{key}", "submission": str(ROOT / "baselines"),
                 "decoder": s["baselines"][key]["module"]}
    pinned = {b["module"] for b in s["baselines"].values()}
    return {**entry, "reigning_record": entry["id"] == leader["id"],
            "trusted": pathlib.Path(entry["submission"]) == ROOT / "baselines" and entry["decoder"] in pinned}


def bench_rate(stats, mask):
    f, n = int(mask.sum()), len(mask)
    return {"failures": f, "shots": n, "lfr": f / n, "wilson95": stats.wilson(f, n),
            **({"cp_upper95": stats.clopper_pearson_upper(f, n)} if f == 0 else {})}


def bench_pair(stats, own, opp):
    """The paired comparison of two failure masks over the same shots. A win is a shot only the opponent
    fails. The reduction's interval is the Wilson interval of the wins' share of the discordant shots, at
    the observed discordance ratio r: the reduction is r times (2 x share - 1)."""
    wins, losses = int((opp & ~own).sum()), int((own & ~opp).sum())
    n, f = wins + losses, int(opp.sum())
    r = n / f if f else None
    return {"wins": wins, "losses": losses, "both_fail": int((own & opp).sum()),
            "p_value": stats.mcnemar_one_sided(wins, losses),
            "relative_reduction": stats.relative_reduction(int(own.sum()), f), "discordance_ratio": r,
            "relative_reduction_ci95": [r * (2 * q - 1) for q in stats.wilson(wins, n)] if r else None}


def bench_projection(pair, opponent, failures):
    """The chance that a claim clears the official bar if the observed reduction and r are the true ones,
    at `failures` expected failures of the reigning record on one official seed (site/site_limits.py).

    `chance_range` is the same at the ends of the reduction's 95% interval. Everything is None, with a
    `reason`, where the shots cannot say."""
    import site_limits

    out = {"expected_failures": failures, "chance": None, "chance_range": None, "mde": None}
    needed = site_limits.wins_needed(0, site_limits.ALPHA_A)
    n, r = pair["wins"] + pair["losses"], pair["discordance_ratio"]
    if not opponent["reigning_record"]:
        return {**out, "reason": "a claim is judged against the reigning record, and this opponent is not it"}
    if not failures:
        return {**out, "reason": "the reigning record's failure rate at the official budget is not known"}
    if r is None:
        return {**out, "reason": "the opponent failed on none of these shots, so there is no reduction to "
                                 "estimate: use more shots"}
    if n < needed:
        return {**out, "reason": f"only {n} discordant shot(s), and the seed-A test cannot reject on fewer than "
                                 f"{needed}: use more shots"}

    def chance(delta):  # no better than the leader: at most ALPHA_A x ALPHA_B, about 1 in 8,000
        return site_limits.record_power(failures, r, delta) if delta > 0 else 0.0
    return {**out, "chance": chance(pair["relative_reduction"]),
            "chance_range": [chance(d) for d in pair["relative_reduction_ci95"]], "mde": site_limits.mde(failures, r)}


def bench_timing(own, serial, serial_shots, shots, full, multiplier):
    """The entry's time at the official budget against serial BP+LSD-0's on this machine, or None."""
    if own["dnf"] or not own["wall_seconds"]:
        return None
    mine = project_seconds(own["wall_seconds"], own["self_reported"], shots, full)
    ref = project_seconds(serial["wall_seconds"], serial["self_reported"], serial_shots, full)
    return {"budget_shots_per_basis": full, "projected_seconds": mine, "serial_projected_seconds": ref,
            "serial_shots_per_basis": serial_shots, "ratio_to_serial": mine / ref, "cap_ratio": multiplier,
            "local_cap_seconds": multiplier * ref, "within_cap": mine <= multiplier * ref}


def bench_task(evaluate, out, args, s, board, entry, regime, opponent, task, runner):
    """One task: serial BP+LSD-0 for the time limit, then the entry, then the opponent, on the same shots.

    `runner(trusted)` gives the evaluator's Runner that a decoder may use."""
    import numpy as np
    import site_limits

    stats = evaluate.stats
    pair = evaluate.task_pair(task)
    tids, basis = [t["id"] for t in pair], {t["id"]: t["basis"] for t in pair}
    shots, full, nominal = args.shots, s["shots_per_basis"][task], s["cap_seconds"][task]
    dets, obs, nobs = {}, {}, {}
    for tid in tids:
        dets[tid], obs[tid], nobs[tid] = evaluate.sample(tid, shots, bench_seed(tid, args.seed))

    def decode(who, d, limit):
        out.say(f"{task}: {who['id']}, {len(d[tids[0]])} shots per basis, limit {limit:,.0f} s ...")
        r = evaluate.decode_entry(runner(who["trusted"]), who, tids, d, limit)
        if r["wall_seconds"] is not None:
            out.say(f"{task}: {who['id']} took {r['wall_seconds']:.1f} s")
        comp, dec = harness_seconds(r.get("self_reported"))
        rec = {"id": who["id"], "dnf": r["preds"] is None, "timed_out": r.get("status") == "timeout",
               "error": r["error"], "sandboxed": runner(who["trusted"]).image != evaluate.sandbox.UNSANDBOXED,
               "wall_seconds": r["wall_seconds"], "compile_seconds": comp or None, "decode_seconds": dec or None,
               "self_reported": r.get("self_reported"), "peak_memory_bytes": r["peak_memory_bytes"]}
        if rec["dnf"]:
            return rec, None
        masks = {basis[t]: evaluate.failure_mask(r["preds"][t.split("-")[-2]], obs[t][:len(d[t])], nobs[t])[0]
                 for t in tids}
        rec.update(pooled=bench_rate(stats, np.concatenate(list(masks.values()))),
                   bases={b: bench_rate(stats, m) for b, m in masks.items()})
        return rec, masks

    # The serial reference sets the time limit, as in an official job. As the opponent it decodes every shot.
    serial_entry = {**evaluate.CALIBRATION, "id": "baseline-bplsd0", "trusted": True}
    is_serial = opponent["trusted"] and opponent["decoder"] == serial_entry["decoder"]
    k = shots if is_serial else evaluate.calibration_shots(shots)
    serial, serial_masks = decode(serial_entry, {t: dets[t][:k] for t in tids},
                                  evaluate.calibration_timeout(nominal) * max(1, k / full))
    if serial["dnf"]:
        raise SystemExit(f"{task}: serial BP+LSD-0, the time reference, gave no result: {serial['error']}")
    limit = max(evaluate.HELD_OUT_MIN_CAP_S, evaluate.CAP_MULTIPLIER * project_seconds(
        serial["wall_seconds"], serial["self_reported"], k, shots))
    own, own_masks = decode(entry, dets, limit)
    row = {"shots_per_basis": shots, "limit_seconds": limit, "entry_result": own,
           "opponent": {**opponent, "submission": pathlib.Path(opponent["submission"]).relative_to(ROOT).as_posix()},
           "opponent_result": None, "paired": None, "paired_bases": None, "projection": None,
           "timing": bench_timing(own, serial, k, shots, full, evaluate.CAP_MULTIPLIER)}
    if own["dnf"]:
        return {**row, "no_comparison": "the entry gave no result, so the opponent was not run"}
    row["opponent_result"], opp_masks = (serial, serial_masks) if is_serial else decode(opponent, dets, limit)
    if opp_masks is None:
        return {**row, "no_comparison": "the opponent gave no result"}
    row["paired"] = bench_pair(stats, *(np.concatenate([m[b] for b in own_masks]) for m in (own_masks, opp_masks)))
    row["paired_bases"] = {b: bench_pair(stats, own_masks[b], opp_masks[b]) for b in own_masks}
    margin = stats.basis_margin(s["version"])
    if margin is not None:
        row["basis_condition"] = stats.basis_condition(
            *({b: int(m[b].sum()) for b in m} for m in (own_masks, opp_masks)), margin)
    row["projection"] = bench_projection(row["paired"], opponent, site_limits.expected_failures(board, task, regime))
    return row


def cmd_bench(args, out):
    from check_submission_scope import SUBMISSION_ID_RE

    sid = args.id
    if not SUBMISSION_ID_RE.fullmatch(sid):
        return fail(out, f"{sid!r} is not a submission id")
    doc = envelope(sid)
    if args.unsandboxed and (why := refuse_unsandboxed(sid)):
        return fail(out, why)
    py = need_venv()
    need_suite()
    if not in_venv():
        # Replaced, not started as a child, so that stopping this command stops the bench.
        sys.stdout.flush()
        os.execv(py, [str(py), str(pathlib.Path(__file__).resolve()), *args.argv])
    # Ended by a signal, such as a tool's time limit, it still removes its container on the way out.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    sys.path.insert(0, str(ROOT / "evaluator"))
    import evaluate
    import site_data

    s = suite()
    ranked = [n for n, _ in ranked_tasks(s)]
    declared = [t.split("@", 1)[0] for t in doc.get("task_ids", [])]
    tasks = list(dict.fromkeys(args.task or declared))
    if not tasks or not set(tasks) <= set(ranked):
        return fail(out, f"not ranked tasks: {[t for t in tasks if t not in ranked]}; the ranked tasks are {ranked}")
    if not re.fullmatch(r"[\w.]+:[\w.]+", str(doc.get("decoder"))):
        return fail(out, f"submissions/{sid}/submission.json: decoder must be <module>:<attribute>")
    regime = doc.get("training_regime", "general")
    opponents = {t: bench_opponent(evaluate, s, t, regime, args.against) for t in tasks}
    evaluate.check_manifest()
    contained = not args.unsandboxed or any(not o["trusted"] for o in opponents.values())
    if contained and not args.no_build:
        if out.run([sys.executable, "runner/worker_image.py", "prepare", "--or-build", "--tag", IMAGE]) != 0:
            return fail(out, "could not pull or build the worker image, and "
                        + ("the opponent is a contributed entry, which runs only in the container"
                           if args.unsandboxed else "the decoders run in it by default"))
    out.say(f"bench: {BENCH_NOTICE}")
    if args.unsandboxed:
        out.say(f"bench: submissions/{sid}/ runs outside the container, with your account's full permissions")
        out.say(*(f"bench: {o['id']} is a contributed entry, so it stays in the container"
                  for o in {o["id"]: o for o in opponents.values() if not o["trusted"]}.values()))
    board = site_data.load_board(ROOT)
    res = {"ok": False, "label": "draft", "official": False, "notice": BENCH_NOTICE, "id": sid, "regime": regime,
           "files_sha256": submission_digest(sid), "seed": args.seed, "against": args.against,
           "unsandboxed": args.unsandboxed, "tasks": {}}
    with evaluate.sandbox.work_dir(IMAGE) as wd:
        wd = pathlib.Path(wd)
        os.chmod(wd, 0o755)
        # Only the files a submission may hold, copied before anything runs, so that an edit made during
        # the bench does not reach a later task.
        copy = wd / "entry"
        copy.mkdir()
        for f in submission_files(sid):
            shutil.copy2(f, copy / f.name)
        # What this command may run outside the container: the entry on --unsandboxed, and pinned baselines.
        entry = {"id": sid, "submission": str(copy), "decoder": doc["decoder"], "trusted": args.unsandboxed}
        runners = {}

        def runner(trusted):
            image = evaluate.sandbox.UNSANDBOXED if args.unsandboxed and trusted else IMAGE
            if image not in runners:
                (wd / f"runs{len(runners)}").mkdir()
                runners[image] = evaluate.Runner(image, wd / f"runs{len(runners)}")
            return runners[image]
        for task in tasks:
            res["tasks"][task] = row = bench_task(evaluate, out, args, s, board, entry, regime, opponents[task],
                                                  task, runner)
            print_bench(out, sid, args, task, row)
    res["ok"] = all(r["paired"] is not None for r in res["tasks"].values())
    out.say("", f"This is {BENCH_NOTICE}. Shots you tune on flatter the result: confirm it on another --seed.")
    return finish(out, res)


def print_bench(out, sid, args, task, row):
    opp = row["opponent"]
    out.say("", f"{task} (draft, {row['shots_per_basis']} development shots per basis, seed {args.seed}) against "
                f"{opp['id']}" + (", the reigning record" if opp["reigning_record"] else ""))
    for d in (row["entry_result"], row["opponent_result"]):
        if not d:
            continue
        if d["dnf"]:
            out.say(f"  {d['id']}: no result, so no failure rate"
                    + (" (the local time limit: 10x serial BP+LSD-0 on these shots, at least 600 s)"
                       if d["timed_out"] else "") + f": {d['error']}")
            continue
        out.say(f"  {d['id']}" + ("" if d["sandboxed"] else " (outside the container)"))
        for name, x in (("pooled", d["pooled"]), *d["bases"].items()):
            lo, hi = x["wilson95"]
            out.say(f"    {name:<7} LFR {x['lfr']:.4f} [{lo:.4f}, {hi:.4f}] ({x['failures']}/{x['shots']})"
                    + (f"  no failures: rate below {x['cp_upper95']:.4f} at 95%" if "cp_upper95" in x else ""))
        out.say("    time    " + ", ".join(f"{k} {v:.1f} s" for k, v in (
            ("total", d["wall_seconds"]), ("compile", d["compile_seconds"]), ("decode", d["decode_seconds"]))
            if v is not None))
    if row["paired"]:
        for name, x in (("pooled", row["paired"]), *row["paired_bases"].items()):
            line = f"  {name:<7} wins {x['wins']}, losses {x['losses']}, both fail {x['both_fail']}"
            if x["relative_reduction_ci95"]:
                lo, hi = x["relative_reduction_ci95"]
                line += (f"; reduction {x['relative_reduction']:+.1%} [{lo:+.1%}, {hi:+.1%}], "
                         f"r {x['discordance_ratio']:.2f}")
            if name == "pooled":
                line += f"; McNemar p {x['p_value']:.2g} (one-sided)"
            out.say(line)
        if not row.get("basis_condition", {"met": True})["met"]:
            out.say("  warning: one basis fails over the per-basis margin more often than the opponent "
                    "(RULES.md, \"Significant records\")")
        pr = row["projection"]
        if pr["chance"] is None:
            out.say(f"  chance of a significant record: not projected; {pr['reason']}")
        else:
            lo, hi = pr["chance_range"]
            out.say(f"  chance of a significant record at the official budget, if this reduction and r are the "
                    f"true ones: {pr['chance']:.0%} ({lo:.0%} to {hi:.0%} over the reduction's 95% interval)")
            out.say("  smallest reduction with an 80% chance at this r: "
                    + ("none" if pr["mde"] is None else f"{pr['mde']:.1%}"))
    else:
        out.say(f"  no comparison: {row['no_comparison']}")
    if t := row["timing"]:
        out.say(f"  time at {t['budget_shots_per_basis']} shots per basis: ~{t['projected_seconds']:,.0f} s, "
                f"{t['ratio_to_serial']:.2f}x serial BP+LSD-0 (cap {t['cap_ratio']}x, ~{t['local_cap_seconds']:,.0f} s "
                f"on this machine; from {t['serial_shots_per_basis']} serial shots per basis)"
                + ("" if t["within_cap"] else "  OVER THE CAP")
                + ("; measured outside the container, so only indicative" if args.unsandboxed else ""))


# ---------------------------------------------------------------- targets


def targets_data():
    import site_data
    from site_limits import DISCORDANCE, expected_failures, leader_rate, mde  # the board prints the same figures

    board = site_data.load_board(ROOT)
    rows = []
    for name, entry in board["tasks"].items():
        shots, cap = site_data.task_budget(board, name)
        shards = board["suite"].get("shards", 1)
        leaders = {}
        for regime in site_data.REGIMES:
            lead, initial = site_data.leader(board, name, regime)
            lfr, source = leader_rate(board, name, regime)
            failures = expected_failures(board, name, regime)
            leaders[regime] = {
                "id": (lead or {}).get("id"), "name": site_data.leader_name(lead), "initial": initial,
                "lfr": lfr, "lfr_source": source, "expected_failures": round(failures, 1) if failures else None,
                "mde": {f"r={r:g}": (round(m, 4) if (m := mde(failures, r)) is not None else None)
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
            "no reduction up to r, the most that can occur, gets there)")
    for t in data["tasks"]:
        out.say(f"{t['task']}  ({t['role']}, p={t['p']}, {t['shards']} shards of {t['shots_per_basis']} shots/basis, "
                f"draft cap {t['cap_seconds']:,} s)")
        for regime, lead in t["leaders"].items():
            lfr = "-" if lead["lfr"] is None else f"{lead['lfr']:.4f}"
            m = "  ".join(f"MDE({k}) " + ("-" if v is None else f"{v:.1%}") for k, v in lead["mde"].items())
            out.say(f"  {regime:<18} {lead['name'] or '-'}  LFR {lfr}  {m}")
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
                 "| task | LFR | 95% interval | time (s) | projected at the budget (s) | draft cap (s) |\n"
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


def at_least(low):
    def parse(text):
        value = int(text)
        if value < low:
            raise argparse.ArgumentTypeError(f"{value} is below {low}")
        return value
    return parse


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
    sel.add_argument("--track", choices=("qldpc-memory", "surface-memory", "all"), default="qldpc-memory",
                     help="enter every ranked task of this track (default: qldpc-memory)")
    sel.add_argument("--task", action="append", help="a ranked task, <track>.<code>; repeat for more")
    p.add_argument("--claim", action="append", help="claim a significant record on this task (uses an attempt)")
    p.add_argument("--regime", choices=("general", "instance_specific"), default="general")
    p.add_argument("--method", help="what the decoder does, in a sentence (submission.json description)")
    p.add_argument("--source-repository", default="unpublished")
    p.add_argument("--source-revision", default="unpublished")
    p.add_argument("--agent-model", help="the AI model that helped, if any")
    p.add_argument("--agent-harness", help="the AI tool that helped, if any")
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

    p = sub.add_parser("bench", parents=[common], help="compare the entry with the reigning record or a baseline on "
                                                       "the same local development shots (draft)")
    p.add_argument("id")
    p.add_argument("--task", action="append", help="only this ranked task (repeatable; default: every declared task)")
    p.add_argument("--shots", type=at_least(1), default=BENCH_SHOTS, help=f"shots per basis (default {BENCH_SHOTS})")
    p.add_argument("--seed", type=at_least(0), default=0,
                   help="which development shots to sample (default 0); never an evaluator seed")
    p.add_argument("--against", default="leader", metavar="leader|BASELINE",
                   help="the opponent: the task's reigning record (default) or a baseline of suite/suite.json, "
                        "such as bplsd0")
    p.add_argument("--unsandboxed", action="store_true",
                   help="run the entry outside the container, with your account's permissions: only for a decoder "
                        "you wrote. A merged entry is refused, and a contributed opponent stays in the container")
    p.add_argument("--no-build", action="store_true", help="reuse the worker image already pulled or built")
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
    args.argv = argv  # bench runs itself again under .venv
    try:
        return args.fn(args, out)
    except SystemExit as e:
        if isinstance(e.code, str):
            return fail(out, e.code)
        raise


if __name__ == "__main__":
    sys.exit(main())
