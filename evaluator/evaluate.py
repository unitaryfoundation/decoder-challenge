"""The trusted evaluator. It never imports a submission; only the container does.

    python evaluator/evaluate.py checks     --submission DIR --decoder MOD:ATTR --regime general --out OUT
    python evaluator/evaluate.py task       --submission DIR --decoder MOD:ATTR --task T --stage A --out OUT
    python evaluator/evaluate.py draw       --tasks T [T ...] --out OUT --seeds SEEDS.json
    python evaluator/evaluate.py held-out   --submission DIR --decoder MOD:ATTR --code TRACK.CODE --out OUT
    python evaluator/evaluate.py reported   --submission DIR --decoder MOD:ATTR --task NAME --out OUT
    python evaluator/evaluate.py adjudicate --claim CLAIM.json --results OUT --stage A|final --out OUT
    python evaluator/evaluate.py rescore    --archive ARRAYS.tar.gz --envelope board/results/<id>.json [--run N]

Three steps, so an official run can spread tasks over jobs (one task, or one
shard of a task, per fresh runner) and judge them together:

A claimed task is decoded as `shards` independent shards (suite.json), each a
job of its own with a fresh seed, the task's shots_per_basis in both bases and
its own calibrated cap. adjudicate pools a task's shards and tests once, on the
pooled counts. A missing or repeated shard stops it, and a shard that is DNF
makes the task DNF: partial results are never scored.

- checks: the validity checks that need no fresh shots. The single-fault gate
  in both bases, with an empty syndrome: on [[25,1,5]] and on the declared
  qldpc-memory tasks for a `general` entry, on the declared tasks alone for an
  `instance_specific` one. Then a smoke check with determinism and shot
  permutation, and for `general` entries public smoke checks on models outside
  the ranked tasks.
- task: one task and one stage. It draws a fresh seed inside this process,
  samples both bases, calibrates the task's cap on this runner, runs the
  claimant in one container under that cap, and writes the task's result.
  An official run decodes the reigning record on the same shots in a job of
  its own (--leader-only, on the archived inputs), under its own runner's
  cap. From suite version 0.2 it does so on the claimed tasks alone, and an
  entry that is the record itself gives its row (own_record). Without --claimant-only, as in development, both run here. A DNF
  claimant or reigning record is decoded once more on the same inputs on a
  fresh runner (--inputs-from, with --claimant-only or --leader-rerun). From
  suite version 0.2, the claimant's first shard on seed A also decodes a
  random sample of its shots again in a fresh container (redecode), and then
  times the entry one shot at a time (evaluator/shot_times.py), after its
  result is written: reported only. The detection events and observables are archived as .npy files
  with their SHA-256. The seed is written only to the sealed part of the
  result, never to arguments, the environment or the log.
- draw: the seed-A shots of every shard of several tasks, for the run that decodes a suite version's baselines
  on one set of shots (official-baselines.yml), from suite version 0.2. Each unit gets a fresh seed per basis, as
  in `task`. The seeds go to a file of their own and never into the results beside the shots, since the
  baselines are still to decode them. `task --shared-inputs` decodes them, and adjudicate puts the seeds
  back from results/seeds.json.
- held-out: one code of the public held-out pool (evaluator/held_out.py), for a
  `general` entry from suite version 0.2. Serial BP+LSD-0 decodes fresh shots
  first; its wall-clock sets the entry's cap and its failures are what the
  entry's are shown against. Reported only: it changes no verdict.
- reported: one reported-only task (evaluator/reported.py), from suite version
  0.2, decoded the same way next to the reference suite/reported.json names.
  Its shots may come from another circuit than the decoder's model describes;
  the result records both, with their hashes. It changes no verdict either,
  and a lost result does not hold one up.
- adjudicate: the significance rule. From suite version 0.2, a claim whose
  entry failed over 10% more often on seed A than the reigning record is known
  to stops before the record is decoded (evaluator/early_stop.py). At stage A
  it applies Holm–Bonferroni over the ranked tasks of each time category (evaluator/categories.py; v0.1
  has one category and 4 tasks) and, before 0.3, the effect-size bar, and lists
  the tasks that go on to seed B. At `final` it adds the seed-B replication test
  and the bar on both seeds pooled (and, from suite version 0.2, the condition
  that neither basis is more than 5% worse than the leader's; an entry whose second decode differed fails
  the checks), and writes the result envelope with its SHA-256. The envelope lists
  every protocol rerun (protocol_reruns), and the claimed tasks whose
  reigning record stayed DNF, which are owed a fresh seed pair
  (fresh_seed_pair_tasks; see official.py prepare). It refuses to go on when
  a task that passed seed A has no seed-B result.

rescore recomputes a published result from the run's archived arrays (see
evaluator/official.py archive), with no new shots and no decoder run. A
board record holds its first run, and after it any fresh-seed-pair run of
the same attempt (fresh_seed_pair_runs), each with its own archive and
envelope: --run 0 (the default) rescores the first, --run N the Nth of those.

`--draft-seed N` replaces the fresh seed with a fixed one, for development
and the public preflight. Every result made that way is labelled draft.
"""

import argparse
import contextlib
import hashlib
import io
import json
import math
import os
import pathlib
import platform
import secrets
import subprocess
import sys
import tarfile
import tempfile
from importlib.metadata import version

import numpy as np
import stim

ROOT = pathlib.Path(__file__).resolve().parent.parent
TASKS = ROOT / "suite" / "tasks"
sys.path.insert(0, str(ROOT / "runner"))
sys.path.insert(0, str(ROOT / "evaluator"))
import categories  # noqa: E402
import contract  # noqa: E402
import early_stop  # noqa: E402
import held_out  # noqa: E402
import known_answer  # noqa: E402
import record_rule  # noqa: E402
import reported  # noqa: E402
import sandbox  # noqa: E402
from shards import unit_name  # noqa: E402
import shot_times  # noqa: E402
import stats  # noqa: E402
import worker_image  # noqa: E402

EVALUATOR_FILES = ("evaluator/evaluate.py", "evaluator/stats.py", "evaluator/shards.py", "evaluator/categories.py", "evaluator/early_stop.py", "evaluator/record_rule.py", "evaluator/held_out.py", "evaluator/reported.py",
                   "evaluator/shot_times.py", "runner/worker.py", "runner/shot_worker.py", "runner/sandbox.py",
                   "runner/contract.py", "runner/known_answer.py", "runner/worker_image.py",
                   "container/Dockerfile", "container/requirements.txt", "suite/build.py", "suite/suite.json",
                   "suite/tasks/MANIFEST.json", "suite/held_out.json", "suite/HELD_OUT_MANIFEST.json",
                   "suite/reported.json", "suite/REPORTED_MANIFEST.json")
SMOKE_CAP_S = 600
GATE_CAP_S = 900
# The time cap is CAP_MULTIPLIER x the wall-clock serial BP+LSD-0 needs for the task's budget, measured
# in the same job, on the same CPU, as the decoders it caps (calibrate_cap). Runners under one image
# label differ by up to about 1.8x in speed, so a cap fixed in seconds would depend on the runner.
# In the 1x category of suite version 0.2 the multiplier is another one (categories.multiplier).
CAP_MULTIPLIER = 10
CALIBRATION = {"submission": str(ROOT / "baselines"), "decoder": "baselines:bplsd", "id": "calibration-bplsd0"}
# At least 300 shots per basis: the per-shot decode time varies, and at 100 shots the calibrated cap
# carried a relative standard deviation of 2-3% on the qLDPC tasks; at 300 it is under 2%.
CALIBRATION_MIN_SHOTS = 300
# From suite version 0.3, a 1x budget under FEW_SHOTS per basis calibrates on fewer. With 300 of them the calibration
# and the decode would not fit in one job. The 1x limit is on the time over all 16 shards, where the calibrations'
# errors average out: at 100 shots the pooled multiple has a standard deviation of at most 1.4% on the codes timed,
# against the 5% the limit leaves for noise. The 10x cap has no such average, so it keeps the 300.
FEW_SHOTS = 650
FEW_SHOTS_CALIBRATION = 100
FEW_SHOTS_SINCE = (0, 3)
# An official job holds the image build, the sampling, the calibration and one decoder under the cap
# (official.yml runs the claimant, the reigning record, a DNF rerun and the instance_specific leader
# in jobs of their own), within the 350-minute job timeout. So the calibrated cap is held to at most
# this multiple of the suite's nominal cap (1.5 x 9,000 s = 13,500 s), and a run where that bites is
# flagged.
CAP_CEILING = 1.5
UNSEEN_SHOTS = 2000
# Two faults at once (two_fault_check), from suite version 0.3.
TWO_FAULT_SINCE = (0, 3)
TWO_FAULT_SHOTS = (200, 500)  # per basis: fewer on a task whose cap allows a slow decoder (two_fault_budget)
TWO_FAULT_S = 4500  # per model, unless the fewest shots need more
# From suite version 0.2, the claimant's first shard on seed A decodes a sample of its shots again: one in
# REDECODE_ONE_IN per basis, or fewer where a try's time is under REDECODE_MARGIN x what they should take. A try
# that gives no predictions is made once more, so the job's time left is shared between two.
REDECODE_ONE_IN = 10
REDECODE_MARGIN = 3
# The least a held-out or reported-only decode is given: the reference can take seconds on a small code, and an entry's imports
# and compilation do not shrink with it.
HELD_OUT_MIN_CAP_S = 600
# The most it is given when the reference did not finish, from suite version 0.3: before, ten times the reference's limit.
REFERENCE_DNF_CAP_S = 3600
REFERENCE_DNF_SINCE = (0, 3)


def sha256_bytes(b):
    return hashlib.sha256(b).hexdigest()


def file_sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def sha_array(a):
    return sha256_bytes(np.ascontiguousarray(a).tobytes())


def suite():
    return json.loads((ROOT / "suite" / "suite.json").read_text())


def evaluator_version():
    return {f: sha256_bytes((ROOT / f).read_bytes()) for f in EVALUATOR_FILES if (ROOT / f).exists()}


def evaluator_commit():
    """The commit this checkout is at, with -dirty if a tracked file differs from it. None where ROOT is not
    a checkout of its own, such as an exported tree inside another repository, whose commit it would name.

    The file hashes of evaluator_version() show what ran; the commit is where to find it."""
    def git(*args):
        p = subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True)
        return p.stdout.strip() if p.returncode == 0 else ""
    try:
        top = git("rev-parse", "--show-toplevel")
        if not top or pathlib.Path(top).resolve() != ROOT.resolve():
            return None
        return git("describe", "--always", "--abbrev=40", "--exclude=*", "--dirty") or None
    except OSError:
        return None


def environment_cpu():
    """The CPU model name, from /proc/cpuinfo where there is one."""
    cpu = platform.processor() or platform.machine()
    try:
        for line in pathlib.Path("/proc/cpuinfo").read_text().splitlines():
            if line.startswith("model name"):
                return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return cpu


def environment(image):
    cpu = environment_cpu()
    image_id = image_digest = None
    if image != sandbox.UNSANDBOXED:
        image_id = sandbox._docker("image", "inspect", "-f", "{{.Id}}", image).stdout.strip() or None
        image_digest = worker_image.registry_digest(image)
    # image_id is what Docker calls the image here. image_digest is its registry reference, which anyone can
    # pull, when it is the image pinned in suite.json; None when it was built on this machine.
    return {"cpu_model": cpu, "machine": platform.machine(), "python": platform.python_version(),
            "stim": stim.__version__, "numpy": version("numpy"),
            "runner_image": {k: os.environ.get(k) for k in ("ImageOS", "ImageVersion")},
            "image": image, "image_id": image_id, "image_digest": image_digest,
            "evaluator_commit": evaluator_commit()}


def task_version(name, s=None):
    """A ranked task's version (evaluator/categories.py)."""
    return categories.task_version(s or suite(), name)


def task_pair(name):
    """The task's X and Z models, in that order, or the single one of a task with `only_basis`."""
    ts = [t for t in suite()["tasks"] if t["id"].rsplit("-", 2)[0] == categories.task_of(name)]
    if not ts:
        raise SystemExit(f"{name}: no such task in suite/suite.json")
    categories.check_bases(ts)
    return sorted(ts, key=lambda t: t["basis"])


def ranked_tasks():
    """Every ranked name: from suite version 0.2, a task has one per time category (evaluator/categories.py)."""
    return categories.ranked(suite())


def check_manifest():
    manifest = json.loads((TASKS / "MANIFEST.json").read_text())
    for tid, e in manifest["tasks"].items():
        for ext, key in ((".stim", "circuit_sha256"), (".dem", "dem_sha256")):
            p = TASKS / f"{tid}{ext}"
            if not p.exists() or sha256_bytes(p.read_bytes()) != e[key]:
                raise SystemExit(f"{p.name}: missing or not the pinned bytes; run suite/build.py")
    return manifest


def refuse_unsandboxed(image, draft):
    """Only a draft may run the submission with no isolation (sandbox.UNSANDBOXED)."""
    if image == sandbox.UNSANDBOXED and not draft:
        raise SystemExit(f"--image {image} runs the submission with no container, and an official result needs one: "
                         "pass --draft-seed for a draft")


class Runner:
    """Runs one decoder in the hardened container on prepared inputs."""

    def __init__(self, image, workdir):
        self.image, self.workdir, self.n = image, pathlib.Path(workdir), 0
        w = suite()["worker"]
        self.limits = dict(memory_mb=w["memory_mb"], cpus=w["cpus"], pids=w["pids"])
        if categories.in_force(suite()["version"]):  # Docker's defaults for a tmpfs, by name from version 0.2
            self.limits["tmp_options"] = ",noexec,nosuid,nodev"
            self.limits["tmp_mb"] = 256  # numba's cache and an onnxruntime model can need more than 64 MB

    def run(self, submission, decoder, models, dets, cap_s):
        """models: {basis: dem text}; dets: {basis: packed array}.

        Returns {"preds": {basis: bool array} or None, "error": str or None, measured fields}.
        """
        d, inp, out = self._inputs(models, dets)
        expected = {b: (len(dets[b]), stim.DetectorErrorModel(text).num_observables) for b, text in models.items()}
        r = sandbox.run(timeout_s=cap_s, decoder=decoder, submission=submission, inputs=inp, out=out,
                        name=f"eval-{os.getpid()}-{self.n}", image=self.image, **self.limits)
        res = {"status": r["status"], "exit": r["exit"], "wall_seconds": r["wall_seconds"],
               "peak_memory_bytes": r["peak_memory_bytes"], "preds": None, "error": None}
        if r["status"] == "timeout":
            res["error"] = f"no result within the {cap_s:.0f} s cap"
        elif r["status"] != "exited" or r["exit"] != 0:
            res["error"] = f"exit {r['exit']}: {r['stderr'][-300:]}"
        elif r.get("out_error"):  # /out could not be copied out in full, over the cap say
            res["error"] = f"output contract: {r['out_error']}"
        else:
            preds, reason = contract.check_outputs(out, expected)
            if preds is None:
                res["error"] = f"output contract: {reason}"
            else:
                res["preds"] = preds
                res["self_reported"] = contract.read_meta(out)
        # What the worker left may belong to UID 65534; a failed cleanup is logged, never fatal.
        sandbox.remove_tree(d, self.image)
        return res

    def _inputs(self, models, dets):
        """A fresh directory for the next run, its inputs written: (directory, inputs, empty output directory)."""
        self.n += 1
        d = self.workdir / f"run{self.n}"
        inp, out = d / "in", d / "out"
        inp.mkdir(parents=True)
        out.mkdir()
        for p in (self.workdir, d, inp):
            os.chmod(p, 0o755)
        for b, text in models.items():
            (inp / f"{b}.dem").write_text(text)
            np.save(inp / f"{b}_dets.npy", dets[b], allow_pickle=False)
        return d, inp, out

    def shot_times(self, submission, decoder, models, dets, budget_s=None):
        """The figures of `dets` decoded one shot at a time (evaluator/shot_times.py), or {"missing": why}."""
        budget_s = shot_times.BUDGET_S if budget_s is None else budget_s
        dets = {b: shot_times.shots(a, len(dets)) for b, a in dets.items()}
        d, inp, out = self._inputs(models, dets)
        r = sandbox.run(timeout_s=budget_s + shot_times.GRACE_S, decoder=decoder, submission=submission,
                        inputs=inp, out=out, name=f"eval-{os.getpid()}-{self.n}", image=self.image,
                        shot_worker=["--warmup", str(shot_times.WARMUP), "--budget", str(budget_s)],
                        **self.limits)
        if r["status"] == "timeout":
            res = {"missing": f"not finished within {budget_s + shot_times.GRACE_S} s"}
        elif r["status"] != "exited" or r["exit"] != 0:
            res = {"missing": f"exit {r['exit']}: {r['stderr'][-300:]}"}
        else:
            times, why = (None, r["out_error"]) if r.get("out_error") else contract.check_times(
                out, {b: max(0, len(a) - shot_times.WARMUP) for b, a in dets.items()})
            if times is not None and sum(t.sum() for t in times.values()) > r["wall_seconds"]:
                times, why = None, "the times add up to more than the container's wall-clock"
            res = {"missing": f"output contract: {why}"} if times is None else shot_times.figures(times)
        sandbox.remove_tree(d, self.image)
        return {**res, "wall_seconds": r["wall_seconds"]}


def model_text(tid):
    return (TASKS / f"{tid}.dem").read_text()


def calibration_shots(shots, multiplier=CAP_MULTIPLIER):
    """Shots per basis of the calibration decode: a tenth of the budget, at least CALIBRATION_MIN_SHOTS, or
    FEW_SHOTS_CALIBRATION on a small budget of the 1x category."""
    few = shots < FEW_SHOTS and multiplier < CAP_MULTIPLIER and held_out.in_force(suite()["version"], FEW_SHOTS_SINCE)
    return min(shots, max(FEW_SHOTS_CALIBRATION if few else CALIBRATION_MIN_SHOTS, -(-shots // 10)))


def calibration_timeout(nominal, multiplier=CAP_MULTIPLIER, share=1.0):
    """The calibration decode's own timeout: the serial time at the cap's ceiling (CAP_CEILING x the
    nominal serial time, nominal / CAP_MULTIPLIER), 1,350 s at a 9,000 s nominal cap. The calibration
    decodes at most the full budget, so one that runs longer predicts a serial time above the ceiling's,
    a cap the ceiling would clamp anyway: past that point the runner is broken, or the baseline hung,
    and the job fails as an evaluator error instead of holding the runner for hours.

    At a smaller multiplier the serial time is most of the cap, so the timeout also counts the `share` of the
    budget the calibration decodes, with a factor of 1.5 to spare. At 10x it is the whole serial time."""
    serial = nominal * CAP_CEILING / multiplier
    return serial if multiplier >= CAP_MULTIPLIER else serial * min(1.0, 1.5 * share)


def calibrate_cap(run, tids, dets, shots, nominal, multiplier=CAP_MULTIPLIER):
    """The task's cap on this runner: `multiplier` x the serial BP+LSD-0 wall-clock for `shots` per basis.

    Serial BP+LSD-0 (the pinned baseline, trusted code) decodes the first calibration_shots(shots) of
    each basis in the same container. Its harness reports compile and decode times per basis; the rest
    of its wall-clock is the fixed cost (container start, imports). The prediction for the full budget
    is fixed + compile + decode per shot x shots. A calibration that fails is an evaluator error, never
    a DNF of the entry.

    The calibration decode is itself held to calibration_timeout: the largest serial time the
    ceiling allows, so a hung baseline fails the job in minutes rather than at the ceiling."""
    k = calibration_shots(shots, multiplier)
    r = decode_entry(run, CALIBRATION, tids, {t: dets[t][:k] for t in tids},
                     calibration_timeout(nominal, multiplier, k / shots))
    meta = r.get("self_reported") or {}
    bases = [t.split("-")[-2] for t in tids]
    try:
        compiles = [float(meta[f"{b}_compile_seconds"]) for b in bases]
        decodes = [float(meta[f"{b}_decode_seconds"]) for b in bases]
    except (KeyError, TypeError, ValueError):
        raise SystemExit(f"cap calibration failed: {r.get('error') or 'no timings from the baseline'}")
    if r["preds"] is None or r["wall_seconds"] is None:
        raise SystemExit(f"cap calibration failed: {r.get('error')}")
    # A zero, negative or non-finite time would set a cap of a few seconds (or none) with no error.
    if not all(math.isfinite(t) and t > 0 for t in decodes) or not all(math.isfinite(t) and t >= 0 for t in compiles):
        raise SystemExit(f"cap calibration failed: the baseline reported compile times {compiles} and decode "
                         f"times {decodes} s; every decode time must be positive")
    compile_s, decode_s = sum(compiles), sum(decodes)
    fixed = max(0.0, r["wall_seconds"] - compile_s - decode_s)
    serial = fixed + compile_s + decode_s / k * shots
    cap = multiplier * serial
    clamped = cap > nominal * CAP_CEILING
    return min(cap, nominal * CAP_CEILING), {
        "decoder": CALIBRATION["decoder"], "shots_per_basis": k, "wall_seconds": r["wall_seconds"],
        "compile_seconds": compile_s, "decode_seconds": decode_s, "fixed_seconds": fixed,
        "predicted_serial_seconds": serial, "multiplier": multiplier, "nominal_cap_seconds": nominal,
        "ceiling_seconds": nominal * CAP_CEILING, "clamped": clamped}


# ---------------------------------------------------------------- checks


# (track, name of the check, suite.json's list of its models): the undecomposed code in no task that a `general`
# entry on the track is tested on. color-memory has tasks from suite version 0.2, and logical-gates from 0.3. The gate's
# model is larger than its task: on a distance-3 CNOT serial BP+LSD-0 itself gets under 98% of single faults right.
OUT_OF_SUITE = (("qldpc-memory", "out_of_suite_qldpc", "out_of_suite_tasks"),
                ("color-memory", "out_of_suite_color", "out_of_suite_color_tasks"),
                ("logical-gates", "out_of_suite_gate", "out_of_suite_gate_tasks"))


def unseen_model():
    """A public model outside the suite: a distance-3 unrotated surface code memory at p = 0.003.

    It is decomposed, so matching decoders read it too. The entry must beat
    the all-zeros decoder on it, which needs a decoder that reads the model.
    Nothing about it is secret: result envelopes call this check `unseen_model`
    because the results already published do.
    """
    c = stim.Circuit.generated("surface_code:unrotated_memory_x", distance=3, rounds=3,
                               after_clifford_depolarization=0.003, before_measure_flip_probability=0.003,
                               after_reset_flip_probability=0.003, before_round_data_depolarization=0.003)
    return c, c.detector_error_model(decompose_errors=True)


def declared_tasks(args):
    """The ranked tasks the entry declares: --tasks, or the task_ids of its submission.json."""
    if args.tasks:
        tasks = args.tasks
    else:
        try:
            ids = json.loads((pathlib.Path(args.submission) / "submission.json").read_text())["task_ids"]
            tasks = [t.split("@", 1)[0] for t in ids]
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            raise SystemExit("checks needs the entry's declared tasks: pass --tasks, or a submission directory "
                             "whose submission.json lists its task_ids")
    unknown = sorted(set(tasks) - set(ranked_tasks()))
    if unknown or not tasks:
        raise SystemExit(f"unknown tasks: {unknown}" if unknown else "the entry declares no task")
    return list(dict.fromkeys(tasks))


def task_gate_cap(s, name, shots, bases=2):
    """The cap of a declared task's single-fault gate: GATE_CAP_S, or more where the task's own cap allows
    more time per shot. `shots` is the gate's count over the task's `bases`. A decoder that is slow but inside the
    task's cap, at its ceiling, is therefore not stopped by the gate."""
    budget, nominal = categories.budget(s, name)
    if not budget or not nominal:
        return GATE_CAP_S
    return max(GATE_CAP_S, nominal * CAP_CEILING * shots / (bases * budget))


def pool_faults(gates):
    """The single faults of several sampled gates counted together, against the bar (RULES.md, "Valid entries")."""
    correct, faults = (sum(g["single_faults"][k] for g in gates) for k in ("correct", "faults"))
    return {"correct": correct, "faults": faults, "passed": correct / faults >= known_answer.BAR}


def single_fault_gate(run, args, tids, sample=None, cap=None):
    """The split single-fault gate on one code's models, one per basis, plus an empty syndrome per basis.

    Every fault is decoded, or `sample` per group. `cap` maps the shot count to a time cap. From suite version 0.2
    a sampled group is held to known_answer.SAMPLE_FLOOR, and `single_faults` has the counts that the caller holds
    to the bar with pool_faults."""
    pooled = bool(sample) and categories.in_force(suite()["version"])
    floor = known_answer.SAMPLE_FLOOR if pooled else known_answer.BAR
    models, dets, truth = {}, {}, {}
    for tid in tids:
        b = tid.split("-")[-2]
        d, o = known_answer.single_fault_shots(stim.DetectorErrorModel(model_text(tid)))
        if sample:
            keep = known_answer.sample_faults(o, sample, args.check_seed)
            d, o = d[keep], o[keep]
        empty = np.zeros((1, d.shape[1]), dtype=np.uint8)
        models[b], dets[b], truth[b] = model_text(tid), np.vstack([empty, d]), o
    r = run.run(args.submission, args.decoder, models, dets,
                cap(sum(map(len, dets.values()))) if cap else GATE_CAP_S)
    gate = {"passed": False, "wall_seconds": r["wall_seconds"]}
    if sample:
        gate["faults_per_group"] = sample
    if r["preds"] is None:
        gate["reason"] = r["error"]
        return gate
    gate["bases"] = {}
    correct = 0
    for b, pred in r["preds"].items():
        empty_ok = not pred[0].any()
        passed, rates = known_answer.gate(pred[1:], truth[b], floor)
        correct += int(np.all(pred[1:] == truth[b], axis=1).sum())
        gate["bases"][b] = {"empty_syndrome_trivial": empty_ok, "fraction_correct": rates,
                            "passed": passed and empty_ok}
    gate["passed"] = all(g["passed"] for g in gate["bases"].values())
    gate["bar"] = known_answer.BAR
    if pooled:
        gate["group_floor"] = floor
        gate["single_faults"] = {"correct": correct, "faults": sum(map(len, truth.values()))}
    return gate


def surface_checks(tasks):
    """Whether a `general` entry is also checked on surface codes in no task: always, unless every task it declares
    is on `color-memory`. A decoder for color codes may need their detector coordinates, which surface codes lack."""
    return {t.split(".", 1)[0] for t in tasks} != {"color-memory"}


def known_answer_check(run, s, args, tasks):
    """The single-fault gate on what the entry declares.

    An `instance_specific` entry is tested on each task it declares, and on no other code. A `general`
    entry is tested on each task it declares off the surface track, and on [[25,1,5]], whatever its track: it
    works from the model alone, so a code outside its tasks is a fair question. The [[25,1,5]] result
    is at the top of the record, as in every earlier envelope, and the tasks' results are under `tasks`.
    A `general` entry on the color code alone is not tested on [[25,1,5]]: see surface_checks.
    """
    general = args.regime == "general"
    gate = single_fault_gate(run, args, s["known_answer_tasks"]) if general and surface_checks(tasks) else {"passed": True}
    own = {}
    for task in categories.tasks_of(tasks):
        if general and task.startswith("surface-memory."):
            continue
        # A task declared in two time categories is one model: it is checked once, within the longer cap.
        names = [n for n in tasks if categories.task_of(n) == task]
        tids = [t["id"] for t in task_pair(task)]
        own[task] = single_fault_gate(run, args, tids, s["known_answer_sample"],
                                      lambda shots, names=names, k=len(tids): max(task_gate_cap(s, n, shots, k) for n in names))
    if own:
        gate["tasks"] = own
        failed = [t for t, g in own.items() if not g["passed"]]
        if failed:
            gate["passed"] = False
            gate.setdefault("reason", "single faults failed on " + "; ".join(
                f"{t} ({own[t]['reason']})" if own[t].get("reason") else t for t in failed))
    # From suite version 0.2 the bar holds for the declared tasks of a track together. A task with no counts failed.
    pools = {}
    for t, g in own.items():
        if "single_faults" in g:
            pools.setdefault(t.split(".", 1)[0], []).append(g)
    if pools:
        gate["pooled"] = {track: pool_faults(gates) for track, gates in pools.items()}
        low = [f"{p['correct']} of {p['faults']} right on {track}, under {known_answer.BAR:.0%}"
               for track, p in gate["pooled"].items() if not p["passed"]]
        if low:
            gate["passed"] = False
            gate["reason"] = "; ".join([*([gate["reason"]] if gate.get("reason") else []), "single faults: " + ", ".join(low)])
    return gate


def two_fault_models(s, args, tasks):
    """{code: model ids} that two_fault_check decodes, one code per track, so that it stays short.

    For a `general` entry, the codes the single-fault gate takes from outside its tasks. An `instance_specific`
    one is asked about no other code, so it gets the smallest code it declares on each track."""
    if args.regime == "general":
        lists = [s["known_answer_tasks"]] if surface_checks(tasks) else []
        lists += [s[key] for track, _, key in OUT_OF_SUITE if any(t.startswith(track + ".") for t in tasks)]
        return {tids[0].rsplit("-", 2)[0]: tids for tids in lists}
    smallest = {}
    for task in sorted(categories.tasks_of(tasks), key=lambda t: (int(t.split(".")[1].split("-")[0]), t)):
        smallest.setdefault(task.split(".", 1)[0], task)
    return {task: [t["id"] for t in task_pair(task)] for task in smallest.values()}


def two_fault_budget(s, names, bases):
    """(shots per basis, time cap) of two_fault_check on one code, declared as `names`.

    A shot gets the time it has in the code's single-fault gate (task_gate_cap), so an entry that is slow but inside
    its task's cap is not stopped here either. The slower that allows it to be, the fewer shots, to keep the job short."""
    faults = 2 * bases * s["known_answer_sample"]
    per_shot = max(task_gate_cap(s, n, faults, bases) for n in names) / faults
    fewest, most = TWO_FAULT_SHOTS
    shots = max(fewest, min(most, int(TWO_FAULT_S / (bases * per_shot))))
    return shots, bases * shots * per_shot


def two_fault_check(run, s, args, tasks):
    """Shots with two faults at once, on a seed drawn now that the submission is fixed. The seed is in the record, so
    anyone can draw the same shots again. Each basis needs known_answer.BAR, and not more: two faults can look
    exactly like two likelier ones, and then a good decoder is wrong too."""
    seed = fresh_seed() if args.two_fault_seed is None else args.two_fault_seed
    check = {"passed": True, "seed": seed, "bar": known_answer.BAR, "models": {}}
    low = []
    for name, tids in two_fault_models(s, args, tasks).items():
        shots, cap = two_fault_budget(s, [t for t in tasks if categories.task_of(t) == name] or [name], len(tids))
        models, dets, truth = {}, {}, {}
        for tid in tids:
            b = tid.split("-")[-2]
            models[b] = model_text(tid)
            dets[b], truth[b] = known_answer.two_fault_shots(stim.DetectorErrorModel(models[b]), shots, seed)
        r = run.run(args.submission, args.decoder, models, dets, cap)
        got = check["models"][name] = {"passed": False, "shots_per_basis": shots, "cap_seconds": cap,
                                       "wall_seconds": r["wall_seconds"]}
        if r["preds"] is None:
            got["reason"] = r["error"]
            low.append(f"{name} ({r['error']})")
            continue
        got["correct"] = {b: int(np.all(pred == truth[b], axis=1).sum()) for b, pred in r["preds"].items()}
        got["passed"] = all(n / shots >= known_answer.BAR for n in got["correct"].values())
        if not got["passed"]:
            low.append(f"{name} ({', '.join(f'{b.upper()}: {n} of {shots} right' for b, n in got['correct'].items())})")
    if low:
        check.update(passed=False, reason=f"under {known_answer.BAR:.0%} with two faults on " + "; ".join(low))
    return check


def smoke_task(s, args, tasks):
    """The smoke check's model: the undecomposed [[72,12,6]], or the surface reference model for an entry on
    the surface track only (where matching decoders, which need a decomposed model, apply). An entry on
    `color-memory` only, and an `instance_specific` one that does not declare that code, get the Z basis of their
    first declared task, or its only basis."""
    tid = s["smoke_task"] if any(t.startswith("qldpc-memory.") for t in tasks) else s["surface_smoke_task"]
    own = args.regime == "instance_specific" or not surface_checks(tasks)
    if own and tid.rsplit("-", 2)[0] not in categories.tasks_of(tasks):
        tid = task_pair(tasks[0])[-1]["id"]
    return tid


def cmd_checks(args):
    s = suite()
    check_manifest()
    tasks = declared_tasks(args)
    tracks = sorted({t.split(".", 1)[0] for t in tasks})
    # The checks' shots are public, so there is no --draft-seed to ask for: without the container they are a draft.
    draft = not s["frozen"] or args.image == sandbox.UNSANDBOXED
    rec = {"label": "draft" if draft else "official", "decoder": args.decoder, "tracks": tracks,
           "tasks": tasks, "training_regime": args.regime, "checks": {}}
    with sandbox.work_dir(args.image, dir=os.environ.get("RUNNER_TEMP")) as wd:
        run = Runner(args.image, wd)
        # 1. The split single-fault gate, on the models the entry's regime and tasks call for.
        rec["checks"]["known_answer"] = known_answer_check(run, s, args, tasks)

        if held_out.in_force(s["version"], TWO_FAULT_SINCE):
            rec["checks"]["two_faults"] = two_fault_check(run, s, args, tasks)

        # 2. Smoke, determinism and permutation: the shots, then the same shots permuted.
        tid = smoke_task(s, args, tasks)
        circuit = stim.Circuit.from_file(str(TASKS / f"{tid}.stim"))
        b = tid.split("-")[-2]
        d, _ = circuit.compile_detector_sampler(seed=args.check_seed).sample(
            s["smoke_shots"], separate_observables=True, bit_packed=True)
        perm = np.random.default_rng(args.check_seed).permutation(len(d))
        both = np.vstack([d, d[perm]])
        r1 = run.run(args.submission, args.decoder, {b: model_text(tid)}, {b: both}, SMOKE_CAP_S)
        r2 = run.run(args.submission, args.decoder, {b: model_text(tid)}, {b: both}, SMOKE_CAP_S)
        smoke = {"task": tid, "shots": s["smoke_shots"], "passed": False}
        if r1["preds"] is None or r2["preds"] is None:
            smoke["reason"] = r1["error"] or r2["error"]
        else:
            p1, p2, n = r1["preds"][b], r2["preds"][b], len(d)
            smoke["deterministic"] = bool(np.array_equal(p1, p2))
            smoke["permutation_consistent"] = bool(np.array_equal(p1[n:], p1[:n][perm]))
            smoke["passed"] = smoke["deterministic"] and smoke["permutation_consistent"]
        rec["checks"]["smoke"] = smoke

        # 3. For general entries, the public out-of-suite smoke checks: a small decomposed surface code, and on
        # every other track the single-fault gate on an undecomposed model in no task.
        if args.regime == "general" and surface_checks(tasks):
            c, dem = unseen_model()
            dd, oo = c.compile_detector_sampler(seed=args.check_seed).sample(
                UNSEEN_SHOTS, separate_observables=True, bit_packed=True)
            r = run.run(args.submission, args.decoder, {"z": str(dem)}, {"z": dd}, SMOKE_CAP_S)
            un = {"model": "surface_code:unrotated_memory_x d=3 r=3 p=0.003", "shots": UNSEEN_SHOTS, "passed": False}
            if r["preds"] is None:
                un["reason"] = r["error"]
            else:
                truth = np.unpackbits(oo, axis=1, bitorder="little")[:, :dem.num_observables].astype(bool)
                fails = int(np.any(r["preds"]["z"] != truth, axis=1).sum())
                zeros = int(truth.any(axis=1).sum())
                un.update(failures=fails, all_zeros_failures=zeros, passed=fails < zeros)
            rec["checks"]["unseen_model"] = un
        for track, check, key in OUT_OF_SUITE if args.regime == "general" else ():
            if track in tracks:
                tids = s[key]
                g = single_fault_gate(run, args, tids, s["known_answer_sample"])
                if "single_faults" in g and not pool_faults([g])["passed"]:
                    n = g["single_faults"]
                    g.update(passed=False, reason=f"{n['correct']} of {n['faults']} single faults right, under {g['bar']:.0%}")
                rec["checks"][check] = {"model": tids[0].rsplit("-", 2)[0], **g}
    rec["passed"] = all(c["passed"] for c in rec["checks"].values())
    rec["environment"] = environment(args.image)
    rec["evaluator"] = evaluator_version()
    write(args.out, "checks.json", rec)
    print(json.dumps({k: v["passed"] for k, v in rec["checks"].items()}))
    return 0 if rec["passed"] else 1


# ---------------------------------------------------------------- one task


def fresh_seed():
    return secrets.randbits(62)


def sample(tid, shots, seed):
    circuit = stim.Circuit.from_file(str(TASKS / f"{tid}.stim"))
    d, o = circuit.compile_detector_sampler(seed=seed).sample(shots, separate_observables=True, bit_packed=True)
    return d, o, circuit.num_observables


def failure_mask(pred, obs, no):
    truth = np.unpackbits(obs, axis=1, bitorder="little")[:, :no].astype(bool)
    return np.any(pred != truth, axis=1), truth


def decode_entry(run, entry, tids, dets, cap_s):
    models = {t.split("-")[-2]: model_text(t) for t in tids}
    return run.run(entry["submission"], entry["decoder"], models, {t.split("-")[-2]: dets[t] for t in tids}, cap_s)


def redecode_shots(shots, wall_s, try_s):
    """Shots per basis of the second decode, for a run of `shots` that took wall_s, where a try may take try_s."""
    return max(1, int(shots * min(1 / REDECODE_ONE_IN, try_s / (REDECODE_MARGIN * wall_s))))


def redecode(run, entry, tids, dets, first, cap_s, used_s, seed):
    """Decode a random sample of the shots again, in random order and in a fresh container, and compare each
    prediction with the one in the scored run (`first`). An answer that depends on the other shots of the call, on
    a shot's place among them or on chance differs here (RULES.md, "Valid entries").

    The sample is drawn once the scored run is over, from `seed`, so no decoder can prepare for it. It runs in the
    same job, on the same CPU, within the entry's cap or half of what the job has left (it has used used_s).

    A crash or a timeout may be the host's, so the same sample is then decoded once more, in another fresh
    container: `rerun` says why. An entry that gives no predictions twice gave them before, so that fails. A
    different prediction is never tried again. A container that does not start says nothing of the entry: the job
    stops, as for any host error."""
    try_s = (shot_times.JOB_S - used_s) / 2
    shots = len(dets[tids[0]])
    k = redecode_shots(shots, first["wall_seconds"], try_s)
    rng = np.random.default_rng(seed)
    pick = {t: rng.choice(shots, k, replace=False) for t in tids}
    rec = {"passed": False, "shots_per_basis": k, "wall_seconds": 0.0}
    for last in (False, True):
        r = decode_entry(run, entry, tids, {t: dets[t][pick[t]] for t in tids}, min(cap_s, try_s))
        if r.get("status") == "error":
            raise SystemExit(f"the container of the second decode did not start: {r['error']}")
        rec["wall_seconds"] += r["wall_seconds"]  # over both tries: the single-shot times get what the job has left
        if r["preds"] is not None:
            break
        if last:
            return {**rec, "reason": f"twice no predictions for {len(tids) * k} shots it had decoded: {r['error']}"}
        rec["rerun"] = r["error"]
    rec["differing"] = sum(int(np.any(r["preds"][b] != first["preds"][b][pick[t]], axis=1).sum())
                           for t in tids for b in [t.split("-")[-2]])
    if rec["differing"]:
        return {**rec, "reason": f"{rec['differing']} of {len(tids) * k} shots got another prediction"}
    return {**rec, "passed": True}


def time_single_shots(args, entry, tids, dets, budget_s=None):
    """The entry's shot_times figures. Whatever goes wrong here is only a reason to have none: the task's result
    is already written, and nothing reads the figures to judge it."""
    try:
        with sandbox.work_dir(args.image, dir=os.environ.get("RUNNER_TEMP")) as wd:
            models = {t.split("-")[-2]: model_text(t) for t in tids}
            return Runner(args.image, wd).shot_times(entry["submission"], entry["decoder"], models,
                                                     {t.split("-")[-2]: dets[t] for t in tids}, budget_s)
    except Exception as e:
        return {"missing": f"the timing pass failed: {type(e).__name__}"}


def leader_for(task, regime):
    leaders = json.loads((ROOT / "board" / "leaders.json").read_text())
    entry = leaders["leaders"].get(f"{task}|{regime}") or leaders["leaders"][f"{task}|initial"]
    return {"submission": str(ROOT / entry["submission"]), "decoder": entry["decoder"], "id": entry["id"]}


def cmd_draw(args):
    s = suite()
    check_manifest()
    if not categories.in_force(s["version"]):
        raise SystemExit(f"shared shots start with suite version 0.2, and suite/suite.json is at {s['version']}")
    unknown = sorted(set(args.tasks) - set(ranked_tasks()))
    if unknown:
        raise SystemExit(f"not ranked tasks: {unknown}")
    draft = args.draft_seed is not None or not s["frozen"]
    env = {k: v for k, v in environment(sandbox.UNSANDBOXED).items() if not k.startswith("image")}
    sealed = {}
    for n, task in enumerate(dict.fromkeys(args.tasks)):
        shots = args.shots or categories.budget(s, task)[0]
        tids = [t["id"] for t in task_pair(task)]
        for shard in range(s["shards"]):
            unit = unit_name(task, "A", shard)
            arrays = pathlib.Path(args.out) / unit / "arrays"
            arrays.mkdir(parents=True, exist_ok=True)
            hashes, sealed[unit] = {}, {}
            for i, tid in enumerate(tids):
                seed = fresh_seed() if args.draft_seed is None else args.draft_seed + 2 * (n * s["shards"] + shard) + i
                dets, obs, _ = sample(tid, shots, seed)
                np.save(arrays / f"{tid}.dets.npy", dets)
                np.save(arrays / f"{tid}.obs.npy", obs)
                hashes[tid] = {"dets_sha256": sha_array(dets), "obs_sha256": sha_array(obs)}
                sealed[unit][tid] = seed
            write(arrays.parent, "result.json", {
                "label": "draft" if draft else "official", "task": task, "stage": "A", "shard": shard,
                "shots_per_basis": shots, "arrays": hashes, "sealed": {"seeds": {}}, "environment": env})
    pathlib.Path(args.seeds).write_text(json.dumps(sealed, separators=(",", ":")))
    print(json.dumps({"units": len(sealed)}))  # never the seeds: the shots are still to be decoded
    return 0


def check_shared(prev, args, shots, dets, obs, draft):
    """Refuse shared shots that are not the ones `draw` made for this task and shard, at this commit."""
    want = {"task": args.task, "stage": args.stage, "shots_per_basis": shots, "label": "draft" if draft else "official"}
    wrong = {k: prev.get(k) for k, v in want.items() if prev.get(k) != v}
    if wrong:
        raise SystemExit(f"--shared-inputs holds {wrong}, and this decode needs {({k: want[k] for k in wrong})}")
    if prev["environment"]["evaluator_commit"] != evaluator_commit():
        raise SystemExit("--shared-inputs was drawn at another commit than this job's")
    if prev["arrays"] != {t: {"dets_sha256": sha_array(dets[t]), "obs_sha256": sha_array(obs[t])} for t in dets}:
        raise SystemExit("--shared-inputs: the arrays do not match their recorded hashes")


def cmd_task(args):
    s = suite()
    check_manifest()
    tids = [t["id"] for t in task_pair(args.task)]
    if args.task not in ranked_tasks() and categories.category_of(args.task) != categories.DEFAULT:
        raise SystemExit(f"{args.task}: suite version {s['version']} does not rank this task in that time category")
    shots, cap = categories.budget(s, args.task)
    shots, cap = args.shots or shots, args.cap_seconds or cap
    if not shots or not cap:
        budgets = [k for k in ("shots_per_basis", "cap_seconds") if isinstance(s[k], dict)]
        if budgets:
            raise SystemExit(f"{args.task} has no budget in suite/suite.json ({', '.join(budgets)}): it is not a "
                             "ranked task, or pass --shots and --cap-seconds for a draft run")
        raise SystemExit("the suite is not frozen: pass --shots and --cap-seconds (results are draft)")
    draft = args.draft_seed is not None or not s["frozen"]
    refuse_unsandboxed(args.image, draft)
    if args.shot_times and args.draft_seed is None:
        raise SystemExit("--shot-times is for development: pass --draft-seed too")
    if args.redecode and args.draft_seed is None:
        raise SystemExit("--redecode is for development: pass --draft-seed too")
    if not 0 <= args.shard < s["shards"]:
        raise SystemExit(f"--shard {args.shard}: suite/suite.json splits a claimed task into shards 0 to "
                         f"{s['shards'] - 1}")
    if args.leader_rerun:
        # A DNF reigning record, once more on the same inputs on a fresh runner (official.py dnf).
        if args.claimant_only or args.leader_is_only:
            raise SystemExit("--leader-rerun decodes only the reigning record: it excludes the other modes")
        if not args.inputs_from:
            raise SystemExit("--leader-rerun decodes the reigning record on archived inputs: pass --inputs-from")
        args.leader_only = True
    if args.leader_is_only and not args.inputs_from:
        raise SystemExit("--leader-is-only decodes the instance_specific leader on archived inputs: pass --inputs-from")
    if args.leader_only and not args.inputs_from:
        raise SystemExit("--leader-only decodes the reigning record on archived inputs: pass --inputs-from")
    if sum(map(bool, (args.leader_only, args.leader_is_only, args.claimant_only))) > 1:
        raise SystemExit("--claimant-only, --leader-only and --leader-is-only are exclusive")
    if args.shared_inputs and (args.inputs_from or not args.claimant_only or args.stage != "A"
                               or not categories.in_force(s["version"])):
        raise SystemExit("--shared-inputs is for a baseline's own first decode on seed A, from suite version 0.2: pass "
                         "--claimant-only and --stage A, and not --inputs-from")
    # The claim's leaders are known before anything runs, so a bad invocation fails before calibration.
    leader = leader_for(args.task, args.regime)
    # A general entry that becomes a significant record also replaces the instance_specific
    # leader when it beats that leader too. When the two regimes have different leaders, the
    # instance_specific one is decoded on the same shots in its own job (--leader-is-only).
    # When they share one (at first, the best baseline), the leader's decode serves both.
    leader_is = leader_for(args.task, "instance_specific") if args.regime == "general" else None
    if args.leader_is_only and (not leader_is or leader_is["id"] == leader["id"]):
        raise SystemExit("--leader-is-only: the instance_specific leader is the claim's own leader")
    suffix = ("-is" if args.leader_is_only else "-leader-rerun" if args.leader_rerun else "-leader" if args.leader_only
              else "-rerun" if args.inputs_from else "")
    out = pathlib.Path(args.out) / (unit_name(args.task, args.stage, args.shard) + suffix)
    arrays = out / "arrays"
    arrays.mkdir(parents=True, exist_ok=True)
    seeds, dets, obs, nobs = {}, {}, {}, {}
    source = args.inputs_from or args.shared_inputs
    if source:
        # A DNF rerun, or a leader's decode: the same inputs, on a fresh runner. Or the shots of a shared run.
        prev = json.loads((pathlib.Path(source) / "result.json").read_text())
        if prev.get("shard", 0) != args.shard:
            raise SystemExit(f"{'--inputs-from' if args.inputs_from else '--shared-inputs'} holds shard {prev.get('shard', 0)}, not --shard {args.shard}")
        for tid in tids:
            dets[tid] = np.load(pathlib.Path(source) / "arrays" / f"{tid}.dets.npy")
            obs[tid] = np.load(pathlib.Path(source) / "arrays" / f"{tid}.obs.npy")
            nobs[tid] = stim.DetectorErrorModel(model_text(tid)).num_observables
        if args.shared_inputs:
            check_shared(prev, args, shots, dets, obs, draft)
        seeds = prev["sealed"]["seeds"]
        shots = len(dets[tids[0]])
    else:
        for i, tid in enumerate(tids):
            # Two bases per shard, so a draft seed gives every shard shots of its own.
            seed = args.draft_seed + 2 * args.shard + i if args.draft_seed is not None else fresh_seed()
            dets[tid], obs[tid], nobs[tid] = sample(tid, shots, seed)
            seeds[tid] = seed
    for tid in tids:
        np.save(arrays / f"{tid}.dets.npy", dets[tid])
        np.save(arrays / f"{tid}.obs.npy", obs[tid])
    claimant = {"submission": args.submission, "decoder": args.decoder, "id": args.submission_id}
    rec = {"label": "draft" if draft else "official", "task": args.task, "stage": args.stage,
           "regime": args.regime, "shots_per_basis": shots, "cap_seconds": cap,
           "rerun_of_dnf": bool(args.inputs_from) and not (args.leader_is_only or args.leader_only),
           "leader_is_only": bool(args.leader_is_only), "leader_only": bool(args.leader_only),
           "leader_rerun_of_dnf": bool(args.leader_rerun), "claimant": claimant["id"], "leader": leader["id"],
           "leader_is": leader_is["id"] if leader_is else None,
           "arrays": {tid: {"dets_sha256": sha_array(dets[tid]), "obs_sha256": sha_array(obs[tid])} for tid in tids},
           "sampling": {tid: "compile_detector_sampler(seed=<sealed>).sample(%d, separate_observables=True, "
                             "bit_packed=True)" % shots for tid in tids},
           "decoders": {}}
    if args.shard:
        rec["shard"] = args.shard
    if args.shared_inputs:
        rec["shared_inputs"] = prev["environment"]  # where the shots were sampled: not on this job's runner
    masks = {}
    cpu = environment_cpu()
    calibration = None
    # What an official run adds from suite version 0.2, in one shard's job per task, on seed A. A DNF rerun that
    # finished stands in for the first try here too.
    first_job = args.stage == "A" and not args.shard
    official_extras = args.draft_seed is None and categories.in_force(s["version"])
    redecode_seed = None
    with sandbox.work_dir(args.image, dir=os.environ.get("RUNNER_TEMP")) as wd:
        run = Runner(args.image, wd)
        if args.cap_seconds is None:
            # Every job that decodes calibrates on its own CPU. The claimant, the reigning record, a
            # DNF rerun and the instance_specific leader each run in a job of their own, so each
            # gets its own runner's cap, and no job holds two decoders near the cap.
            cap, calibration = calibrate_cap(run, tids, dets, shots, cap, categories.multiplier(args.task))
            rec["cap_seconds"] = cap
        if args.leader_is_only:
            roles = [("leader_is", leader_is)]
        elif args.leader_only:
            roles = [("leader", leader)]
        else:
            roles = [("claimant", claimant)] + ([] if args.claimant_only else [("leader", leader)])
        for role, entry in roles:
            r = decode_entry(run, entry, tids, dets, cap)
            d = {"id": entry["id"], "dnf": r["preds"] is None, "error": r["error"],
                 "timed_out": r.get("status") == "timeout", "cap_seconds": cap, "cpu_model": cpu,
                 **({"cap_calibration": calibration} if calibration else {}),
                 "wall_seconds": r["wall_seconds"], "peak_memory_bytes": r["peak_memory_bytes"],
                 "self_reported": r.get("self_reported"), "bases": {}}
            if r["preds"] is not None:
                ms = []
                for tid in tids:
                    m, truth = failure_mask(r["preds"][tid.split("-")[-2]], obs[tid], nobs[tid])
                    packed = np.packbits(m, bitorder="little")
                    np.save(arrays / f"{tid}.fail-{role}.npy", packed)
                    d["bases"][tid] = {"failures": int(m.sum()), "shots": shots, "mask_sha256": sha_array(packed)}
                    ms.append(m)
                masks[role] = np.concatenate(ms)
                f, n = int(masks[role].sum()), len(masks[role])
                d["pooled"] = {"failures": f, "shots": n, "lfr": f / n, "wilson95": stats.wilson(f, n),
                               "cp_upper95": stats.clopper_pearson_upper(f, n) if f == 0 else None}
            rec["decoders"][role] = d
            if role == "claimant" and role in masks and first_job and (args.redecode or official_extras):
                redecode_seed = fresh_seed() if args.draft_seed is None else args.draft_seed
                used = r["wall_seconds"] + ((calibration or {}).get("wall_seconds") or 0)
                d["redecode"] = redecode(run, entry, tids, dets, r, cap, used, redecode_seed)
    zeros = sum(int(np.unpackbits(obs[t], axis=1, bitorder="little")[:, :nobs[t]].any(axis=1).sum()) for t in tids)
    rec["all_zeros_failures"] = zeros
    if "claimant" in masks and "leader" in masks:
        c, ldr = masks["claimant"], masks["leader"]
        rec["paired"] = {"wins": int((ldr & ~c).sum()), "losses": int((c & ~ldr).sum())}
    rec["sealed"] = {"seeds": seeds, **({} if redecode_seed is None else {"redecode_seed": redecode_seed})}
    rec["environment"] = environment(args.image)
    rec["evaluator"] = evaluator_version()
    write(out, "result.json", rec)
    if "claimant" in masks and first_job and (args.shot_times or official_extras):
        cl = rec["decoders"]["claimant"]
        used = sum((x or {}).get("wall_seconds") or 0 for x in (cl, calibration, cl.get("redecode")))
        cl["shot_times"] = {**time_single_shots(args, claimant, tids, dets, shot_times.budget(used)),
                            **shot_times.batch(cl["self_reported"], shots, [t.split("-")[-2] for t in tids])}
        write(out, "result.json", rec)
    if args.leader_is_only or args.leader_only:
        role = "leader_is" if args.leader_is_only else "leader"
        li = rec["decoders"][role]
        print(json.dumps({"task": args.task, "stage": args.stage, f"{role}_dnf": li["dnf"],
                          f"{role}_failures": (li.get("pooled") or {}).get("failures")}))
        return 0
    cl = rec["decoders"]["claimant"]
    print(json.dumps({"task": args.task, "stage": args.stage, "claimant_dnf": cl["dnf"],
                      "claimant_failures": (cl.get("pooled") or {}).get("failures"),
                      "leader_failures": ((rec["decoders"].get("leader") or {}).get("pooled") or {}).get("failures"),
                      "paired": rec.get("paired")}))
    return 0


# ---------------------------------------------------------------- held-out codes and reported-only tasks


def _decoder_record(entry_id, r, cap, tids, obs, nobs, arrays, role):
    """A decode of one held-out code or reported-only task as result.json records it, with its failure masks saved, and the mask
    over both bases (None if it is DNF)."""
    d = {"id": entry_id, "dnf": r["preds"] is None, "error": r["error"], "timed_out": r.get("status") == "timeout",
         "cap_seconds": cap, "wall_seconds": r["wall_seconds"], "peak_memory_bytes": r["peak_memory_bytes"], "bases": {}}
    if d["dnf"]:
        return d, None
    masks = []
    for tid in tids:
        m, _ = failure_mask(r["preds"][tid.split("-")[-2]], obs[tid], nobs[tid])
        packed = np.packbits(m, bitorder="little")
        np.save(arrays / f"{tid}.fail-{role}.npy", packed)
        d["bases"][tid] = {"failures": int(m.sum()), "shots": len(m), "mask_sha256": sha_array(packed)}
        masks.append(m)
    mask = np.concatenate(masks)
    f, n = int(mask.sum()), len(mask)
    d["pooled"] = {"failures": f, "shots": n, "lfr": f / n, "wilson95": stats.wilson(f, n),
                   "cp_upper95": stats.clopper_pearson_upper(f, n) if f == 0 else None}
    return d, mask


def held_out_manifest():
    return json.loads(held_out.MANIFEST.read_text())["tasks"]


def check_built(tids, pinned, rebuild):
    """Refuse a circuit or model that is not the pinned one. `rebuild` is the suite/build.py option that builds it."""
    for tid in tids:
        for ext, key in ((".stim", "circuit_sha256"), (".dem", "dem_sha256")):
            p = TASKS / f"{tid}{ext}"
            if not p.exists() or sha256_bytes(p.read_bytes()) != pinned[tid][key]:
                raise SystemExit(f"{p.name}: missing or not the pinned bytes; run suite/build.py {rebuild}")


def beside_reference(args, rec, out, sources, shots, reference, reference_id, ref_cap, reference_may_crash=False):
    """Fresh shots of `sources` ({model the decoders get: circuit the shots come from}), decoded by the
    reference and then by the entry. Fills `rec` and writes it under `out`.

    The cap is CAP_MULTIPLIER x the reference's whole wall-clock on the same shots and CPU, and at least
    HELD_OUT_MIN_CAP_S. The reference decodes every shot, so nothing is extrapolated. A reference that
    reaches its own cap is recorded as DNF, and the entry then gets CAP_MULTIPLIER x that cap, from suite
    version 0.3 at most REFERENCE_DNF_CAP_S: with no reference to compare with, more says little. A reference
    that crashes is an evaluator error, unless `reference_may_crash`: it is then DNF too. An entry that does not
    finish is DNF here, with no rerun, since the result is reported and never ranked."""
    draft = args.draft_seed is not None or not suite()["frozen"]
    refuse_unsandboxed(args.image, draft)
    tids, arrays = list(sources), out / "arrays"
    arrays.mkdir(parents=True, exist_ok=True)
    seeds, dets, obs, nobs = {}, {}, {}, {}
    for i, tid in enumerate(tids):
        seeds[tid] = args.draft_seed + i if args.draft_seed is not None else fresh_seed()
        dets[tid], obs[tid], nobs[tid] = sample(sources[tid], shots, seeds[tid])
        np.save(arrays / f"{tid}.dets.npy", dets[tid])
        np.save(arrays / f"{tid}.obs.npy", obs[tid])
    rec = {"label": "draft" if draft else "official", **rec, "shots_per_basis": shots,
           "arrays": {t: {"dets_sha256": sha_array(dets[t]), "obs_sha256": sha_array(obs[t])} for t in tids},
           "decoders": {}}
    with sandbox.work_dir(args.image, dir=os.environ.get("RUNNER_TEMP")) as wd:
        run = Runner(args.image, wd)
        r = decode_entry(run, reference, tids, dets, ref_cap)
        dnf = r["preds"] is None and (reference_may_crash or r.get("status") == "timeout")
        if not dnf and (r["preds"] is None or not r["wall_seconds"]):
            raise SystemExit(f"{out.name}: the reference decoder failed: {r['error']}")
        rec["decoders"]["reference"], ref = _decoder_record(reference_id, r, ref_cap, tids, obs, nobs, arrays, "reference")
        cap = max(HELD_OUT_MIN_CAP_S, CAP_MULTIPLIER * (ref_cap if dnf else r["wall_seconds"]))
        if dnf and held_out.in_force(suite()["version"], REFERENCE_DNF_SINCE):
            cap = min(cap, REFERENCE_DNF_CAP_S)
        r = decode_entry(run, {"submission": args.submission, "decoder": args.decoder}, tids, dets, cap)
        rec["decoders"]["claimant"], own = _decoder_record(args.submission_id, r, cap, tids, obs, nobs, arrays, "claimant")
    if own is not None and ref is not None:
        rec["paired"] = {"wins": int((ref & ~own).sum()), "losses": int((own & ~ref).sum())}
    rec["all_zeros_failures"] = sum(int(np.unpackbits(obs[t], axis=1, bitorder="little")[:, :nobs[t]].any(axis=1).sum())
                                    for t in tids)
    rec["sealed"] = {"seeds": seeds}
    rec["environment"] = environment(args.image)
    rec["evaluator"] = evaluator_version()
    write(out, "result.json", rec)
    print(json.dumps({"unit": out.name, "claimant_dnf": own is None,
                      "claimant_failures": (rec["decoders"]["claimant"].get("pooled") or {}).get("failures"),
                      "reference_failures": (rec["decoders"]["reference"].get("pooled") or {}).get("failures")}))
    return 0


def cmd_held_out(args):
    """One held-out code: fresh shots in both bases, decoded by serial BP+LSD-0 and then by the entry."""
    pool = held_out.load()
    code = held_out.entry_of(args.code, pool)
    tids = [t["id"] for t in held_out.tasks(code)]
    check_built(tids, held_out_manifest(), f"--held-out {args.code}")
    rec = {"held_out": True, "code": args.code, "track": code["track"], "p": code["p"]}
    return beside_reference(args, rec, pathlib.Path(args.out) / held_out.unit(args.code), {t: t for t in tids},
                            args.shots or held_out.shots_per_basis(code, suite()["version"], pool), CALIBRATION, "baseline-bplsd0",
                            pool["reference_cap_seconds"])


def reported_models(entry, pinned):
    """What a reported-only result records of its models: per basis, the circuit the shots were sampled from
    and the model the decoders were given, each with its SHA-256."""
    return {n["id"]: {"sampled_from": {"id": s["id"], "circuit_sha256": pinned[s["id"]]["circuit_sha256"]},
                      "decoded_with": {"id": n["id"], "dem_sha256": pinned[n["id"]]["dem_sha256"]}}
            for n, s in reported.models(entry)}


def cmd_reported(args):
    """One reported-only task: fresh shots, decoded by the file's reference and then by the entry."""
    doc = reported.load()
    entry, pinned = reported.entry_of(args.task, doc), reported.manifest()
    check_built([t["id"] for t in reported.tasks(entry)], pinned, f"--reported {args.task}")
    for n, s in reported.models(entry):
        reported.check_pair(args.task, pinned[n["id"]], pinned[s["id"]])
    rec = {"reported": True, "name": args.task, "about": entry["about"], "track": entry["track"],
           "code": entry["code"], "p": entry["p"], "mismatched": "sampling" in entry,
           "models": reported_models(entry, pinned)}
    reference = {"submission": str(ROOT / "baselines"), "decoder": doc["reference"]["decoder"]}
    shots, ref_cap = reported.budget(entry, suite()["version"], doc)
    return beside_reference(args, rec, pathlib.Path(args.out) / reported.unit(args.task),
                            {n["id"]: s["id"] for n, s in reported.models(entry)},
                            args.shots or shots, reference, doc["reference"]["id"], ref_cap,
                            reference_may_crash=True)


# ---------------------------------------------------------------- adjudication


def _leader_mismatch(role, decoded, want):
    """A reason to drop a leader's decode that is not of the entry the claimant's job recorded, or None."""
    got = (decoded or {}).get("id")
    if got == want:
        return None
    return {"role": role, "decoded": got, "recorded": want,
            "reason": f"the {role} decode is of {got!r}, not of {want!r}, the entry the claimant's job recorded "
                      "(main changed between the jobs); it is dropped"}


def load_results(results, stage, expect=None, shards=None):
    """{task: result}. ``shards`` is the plan's {task: number of shards} (1 when absent). Each shard's jobs
    are merged as below, and a task of several shards is then pooled (pool_shards). The reigning record's own job (``-leader``) adds that leader; a DNF rerun on the
    same inputs replaces the first try's claimant (``-rerun``) or reigning record (``-leader-rerun``);
    the instance_specific leader's own job (``-is``) adds that leader. Paired counts are recomputed
    from the archived masks whenever any of these changed the record. Each DNF rerun is listed in the
    result's ``protocol_reruns`` with the first try's decode (see protocol_reruns).

    Every job checks out main when it starts, so a results pull request merged between two jobs can
    change the leader a job loads. A leader's decode counts only if it is of the entry the claimant's
    job recorded in ``leader`` / ``leader_is``, or, with ``expect`` (the stage-A results, when loading
    stage B), the entry stage A recorded, so both seeds are judged against the same leader. A
    mismatching decode is dropped, and the reason is kept in the result's ``dropped`` list."""
    first, reruns, extra, leaders, leader_reruns = {}, {}, {}, {}, {}
    for p in sorted(pathlib.Path(results).glob(f"*.{stage}*/result.json")):
        r = json.loads(p.read_text())
        if r.get("leader_is_only"):
            kind = extra
        elif r.get("leader_rerun_of_dnf"):
            kind = leader_reruns
        elif r.get("leader_only"):
            kind = leaders
        else:
            kind = reruns if r["rerun_of_dnf"] else first
        key = (r["task"], r.get("shard", 0))
        if key in kind:
            raise SystemExit(f"{p.parent.name}: a second result for shard {key[1]} of {key[0]}, stage {stage}")
        kind[key] = r
    root = pathlib.Path(results)
    # The seeds of a shared run are kept out of the results until every baseline has decoded (cmd_draw).
    drawn = json.loads((root / "seeds.json").read_text()) if (root / "seeds.json").exists() else {}
    for (task, shard), base in first.items():
        if base.get("shared_inputs"):
            base["sealed"]["seeds"] = drawn.get(unit_name(task, stage, shard), {})
    out = {}
    for (task, shard), base in sorted(first.items()):
        merged = json.loads(json.dumps(base))
        unit = unit_name(task, stage, shard)
        claimant_dir = leader_dir = root / unit
        rerun, is_run, ld_run = reruns.get((task, shard)), extra.get((task, shard)), leaders.get((task, shard))
        ld_rerun = leader_reruns.get((task, shard))
        for other in (rerun, is_run, ld_run, ld_rerun):
            if other is not None and other["arrays"] != base["arrays"]:
                raise ValueError(f"{task}: a separate job of stage {stage} decoded other inputs than {unit}")
        ref = (expect or {}).get(task, base)
        want = {"leader": ref.get("leader"), "leader_is": ref.get("leader_is")}
        if expect is not None:
            # Stage B is judged against the leaders stage A recorded, whatever main held when the
            # stage-B jobs started: against() compares these ids, so they must be stage A's.
            merged["leader"], merged["leader_is"] = want["leader"], want["leader_is"]
        dropped = []
        for role in ("leader", "leader_is"):
            # A leader decoded in the claimant's own job (a local or draft run) is checked the same way.
            if role in merged["decoders"]:
                why = _leader_mismatch(role, merged["decoders"][role], want[role])
                if why:
                    dropped.append(why)
                    del merged["decoders"][role]
                    merged.pop("paired" if role == "leader" else "paired_is", None)
        if ld_run is not None:
            why = _leader_mismatch("leader", ld_run["decoders"].get("leader"), want["leader"])
            if why:
                dropped.append(why)
                ld_run = None
        if ld_rerun is not None:
            why = _leader_mismatch("leader", ld_rerun["decoders"].get("leader"), want["leader"])
            first_try = (ld_run or merged)["decoders"].get("leader")
            if why:
                dropped.append(why)
                ld_rerun = None
            elif not first_try:
                dropped.append({"role": "leader", "decoded": want["leader"], "recorded": want["leader"],
                                "reason": "a rerun of the reigning record with no first decode of it on record "
                                          "to confirm; it is dropped"})
                ld_rerun = None
            elif not first_try["dnf"]:
                raise ValueError(f"{task}: a rerun of the reigning record on stage {stage}, which was not DNF")
        if is_run is not None:
            why = _leader_mismatch("leader_is", is_run["decoders"].get("leader_is"), want["leader_is"])
            if why:
                dropped.append(why)
                is_run = None
        if (expect is not None and base.get("leader_is") != want["leader_is"] and is_run is None
                and want["leader_is"] not in (None, want["leader"]) and "leader_is" not in merged["decoders"]
                and not any(d["role"] == "leader_is" for d in dropped)):
            # Main moved the instance_specific record between the stages, so stage B scheduled no decode
            # of the leader stage A compared against. No rerun can supply it: recorded, not missing.
            dropped.append({"role": "leader_is", "decoded": None, "recorded": want["leader_is"],
                            "reason": f"stage B recorded the instance_specific leader as {base.get('leader_is')!r}, "
                                      f"not {want['leader_is']!r} as stage A did (main changed between the stages), "
                                      "so nothing decoded seed B against stage A's"})
        if dropped:
            merged["dropped"] = dropped
        if rerun is None and is_run is None and ld_run is None and ld_rerun is None:
            out[task, shard] = merged
            continue
        protocol = []
        if ld_run is not None:
            merged["decoders"]["leader"] = ld_run["decoders"]["leader"]
            leader_dir = root / f"{unit}-leader"
        if ld_rerun is not None:
            protocol.append(_protocol_rerun(stage, "leader", merged["decoders"]["leader"],
                                            ld_rerun["decoders"]["leader"]))
            merged["decoders"]["leader"] = ld_rerun["decoders"]["leader"]
            merged["leader_rerun_of_dnf"] = True
            leader_dir = root / f"{unit}-leader-rerun"
        if rerun is not None:
            protocol.insert(0, _protocol_rerun(stage, "claimant", merged["decoders"]["claimant"],
                                               rerun["decoders"]["claimant"]))
            merged["decoders"]["claimant"] = rerun["decoders"]["claimant"]
            merged["rerun_of_dnf"] = True
            claimant_dir = root / f"{unit}-rerun"
        if protocol:
            merged["protocol_reruns"] = protocol
        if rerun is not None or ld_run is not None or ld_rerun is not None:
            merged.pop("paired", None)
            merged["paired"] = _paired(claimant_dir, leader_dir, merged, "leader")
        if is_run is not None:
            merged["decoders"]["leader_is"] = is_run["decoders"]["leader_is"]
            merged["paired_is"] = _paired(claimant_dir, root / f"{unit}-is", merged, "leader_is")
        for key in ("paired", "paired_is"):
            if merged.get(key) is None:
                merged.pop(key, None)
        out[task, shard] = merged
    return _by_task(out, stage, shards or {})


def own_record(r):
    """`r`, a task's result whose reigning record is the entry itself (official.py own_records), with the
    entry's decode as the reigning record's row too. After the DNF reruns, so the two rows always agree. The
    row says whose decode it is; the shards, times and CPU stay with the claimant's."""
    cl = r["decoders"]["claimant"]
    if r["leader"] != cl["id"] or "leader" in r["decoders"]:
        raise SystemExit(f"{r['task']}: the plan says the entry is the reigning record, and the results do not: they "
                         f"name {r['leader']!r}" + (", with a decode of its own" if "leader" in r["decoders"] else ""))
    row = {k: cl[k] for k in ("id", "dnf", "error", "timed_out", "bases", "pooled") if k in cl}
    return dict(r, decoders=dict(r["decoders"], leader=dict(row, same_decode_as="claimant")))


def _by_task(units, stage, shards):
    """{task: result} from {(task, shard): result}. A task with results must have every shard the plan
    gives it, each once, on shots of its own."""
    out = {}
    for task in sorted({t for t, _ in units}):
        have = sorted(k for t, k in units if t == task)
        want = list(range(shards.get(task, 1)))
        if have != want:
            raise SystemExit(f"{task}, stage {stage}: the plan gives it shards {want}, and the results hold {have}: "
                             "rerun the failed jobs. A task is never scored without all its shards.")
        rs = [units[task, k] for k in have]
        inputs = [json.dumps(r["arrays"], sort_keys=True) for r in rs if r.get("arrays")]
        if len(set(inputs)) != len(inputs):
            raise SystemExit(f"{task}, stage {stage}: two shards hold the same shots")
        out[task] = rs[0] if len(rs) == 1 else pool_shards(rs)
    return out


def _pool_decoder(decs):
    """One decoder's record over a task's shards: counts are summed. The time cap, the wall-clock and the
    CPU are those of one real job, the shard closest to its cap. DNF on any shard is DNF on the task."""
    def used(d):
        return (bool(d.get("timed_out")), (d.get("wall_seconds") or 0) / (d.get("cap_seconds") or math.inf))
    worst = max(decs, key=used)
    bad = [(k, d) for k, d in enumerate(decs) if d["dnf"]]
    out = {"id": decs[0]["id"], "dnf": bool(bad),
           "error": f"shard {bad[0][0]}: {bad[0][1].get('error')}" if bad else None,
           "timed_out": any(d.get("timed_out") for d in decs)}
    for key in ("cap_seconds", "cap_calibration", "cpu_model", "wall_seconds", "self_reported"):
        if key in worst:
            out[key] = worst[key]
    for key in ("redecode", "shot_times"):  # one shard's job does each
        out.update({key: d[key] for d in decs if key in d})
    out["peak_memory_bytes"] = max((d.get("peak_memory_bytes") or 0 for d in decs), default=0) or None
    out["bases"] = {}
    if not bad:
        tids = sorted({t for d in decs for t in d.get("bases", {})})
        out["bases"] = {t: {k: sum(d["bases"][t][k] for d in decs) for k in ("failures", "shots")} for t in tids}
        f, n = (sum(d["pooled"][k] for d in decs) for k in ("failures", "shots"))
        out["pooled"] = {"failures": f, "shots": n, "lfr": f / n, "wilson95": stats.wilson(f, n),
                         "cp_upper95": stats.clopper_pearson_upper(f, n) if f == 0 else None}
    out["shards"] = decs
    return out


def pool_shards(rs):
    """A task's result from the results of its shards, in shard order. Each shard's seeds, hashes, cap and
    runner stay under ``shards``; the decoders' counts and the paired counts are summed."""
    first = rs[0]
    keep = ("shots_per_basis", "cap_seconds", "arrays", "all_zeros_failures", "sealed", "environment")
    out = {k: v for k, v in first.items() if k not in ("arrays", "sealed", "paired", "paired_is", "decoders",
                                                       "dropped", "protocol_reruns")}
    out["shards"] = [dict({k: r[k] for k in keep if k in r}, shard=i) for i, r in enumerate(rs)]
    for key in ("shots_per_basis", "all_zeros_failures"):
        out[key] = sum(r[key] for r in rs)
    out["cap_seconds"] = max(r["cap_seconds"] for r in rs)
    for key in ("rerun_of_dnf", "leader_rerun_of_dnf"):
        out[key] = any(r.get(key) for r in rs)
    dropped = [dict(d, shard=i) for i, r in enumerate(rs) for d in r.get("dropped", [])]
    if dropped:
        out["dropped"] = dropped
    reruns = [dict(x, shard=i) for i, r in enumerate(rs) for x in r.get("protocol_reruns", [])]
    if reruns:
        out["protocol_reruns"] = reruns
    out["decoders"] = {}
    for role in ("claimant", "leader", "leader_is"):
        decs = [r["decoders"].get(role) for r in rs]
        if all(decs):
            out["decoders"][role] = _pool_decoder(decs)
        elif role == "leader" and any(decs) and not any(d["role"] == role for d in dropped) \
                and not any(r["decoders"]["claimant"]["dnf"] for r in rs):
            missing = [i for i, d in enumerate(decs) if not d]
            raise SystemExit(f"{first['task']}: the reigning record's decode is missing on shards {missing}: rerun "
                             "the failed jobs. A task is never scored without all its shards.")
    for key, role in (("paired", "leader"), ("paired_is", "leader_is")):
        dnf = any(out["decoders"].get(x, {}).get("dnf", True) for x in ("claimant", role))
        if not dnf and all(r.get(key) for r in rs):
            out[key] = {k: sum(r[key][k] for r in rs) for k in ("wins", "losses")}
    return out


def _protocol_rerun(stage, role, first, again):
    """One DNF confirmation: the first try's decode (DNF, so it has no masks) and whether the rerun on
    the same inputs on a fresh runner finished."""
    keep = ("id", "dnf", "error", "timed_out", "cap_seconds", "cpu_model", "wall_seconds")
    return {"kind": "dnf_confirmation", "stage": stage, "role": role,
            "first_try": {k: first[k] for k in keep if k in first}, "finished": not again["dnf"]}


def _paired(claimant_dir, leader_dir, rec, role):
    """(wins, losses) of the claimant against `role` from the archived masks; None if either is DNF."""
    cl, ld = rec["decoders"]["claimant"], rec["decoders"].get(role)
    if cl["dnf"] or not ld or ld["dnf"]:
        return None
    n, tids = rec["shots_per_basis"], sorted(rec["arrays"])
    ca = np.concatenate([_mask(claimant_dir, tid, "claimant", n) for tid in tids])
    la = np.concatenate([_mask(leader_dir, tid, role, n) for tid in tids])
    return {"wins": int((la & ~ca).sum()), "losses": int((ca & ~la).sum())}


def _mask(d, tid, role, shots):
    packed = np.load(pathlib.Path(d) / "arrays" / f"{tid}.fail-{role}.npy")
    return np.unpackbits(packed, bitorder="little")[:shots].astype(bool)


def against(r, leader):
    """The result `r` seen against one of its leaders: "leader" (the claim's own regime) or
    "instance_specific" (for a general claim; the shared leader when both regimes have one)."""
    if r is None or leader == "leader":
        return r
    if r.get("regime") != "general":
        return None
    if "leader_is" not in r["decoders"]:
        if r.get("leader_is") in (None, r.get("leader")):
            return r
        if any(d.get("role") == "leader_is" for d in r.get("dropped", [])):
            # The instance_specific leader's decode was dropped (it was of another entry): a view
            # with no leader, which scores p = 1 and carries the reason, never the general leader.
            v = dict(r, decoders={k: d for k, d in r["decoders"].items() if k not in ("leader", "leader_is")})
            v.pop("paired", None)
            v.pop("paired_is", None)
            return v
        return None
    v = dict(r, decoders=dict(r["decoders"], leader=r["decoders"]["leader_is"]))
    v.pop("paired", None)
    if "paired_is" in r:
        v["paired"] = r["paired_is"]
    return v


def leader_is_missing(r):
    """True when `r` (a merged result, load_results) needed a decode of a separate instance_specific
    leader and has none: a general claim, an instance_specific leader that is a different entry, and a
    claimant that finished (after its rerun, if any). official.py leader-is schedules exactly these
    decodes, so a missing one is a failed or lost job, never a loss of the claimant. A decode that
    arrived but was dropped (``dropped``, role ``leader_is``: it was of another entry than recorded) is
    not missing: that outcome is recorded with its reason."""
    return (r is not None and r.get("regime") == "general" and r.get("leader_is") not in (None, r.get("leader"))
            and "leader_is" not in r["decoders"] and not r["decoders"]["claimant"]["dnf"]
            and not any(d.get("role") == "leader_is" for d in r.get("dropped", [])))


def leader_missing(r):
    """True when `r`, the result of a claimed task, has no decode of the reigning record and nothing says why."""
    return ("leader" not in r["decoders"] and not r["decoders"]["claimant"]["dnf"]
            and not any(d.get("role") == "leader" for d in r.get("dropped", [])))


LEADER_IS_MISSING = "the instance_specific leader's own decode (the -is job) is missing"


def stage_a(claim, results, rule, leader="leader", family=None, stops=None):
    """Holm over the fixed family of ranked tasks, one per time category, and the seed-A bar where `rule`
    (record_rule.of) has one. `stops`: the claims that
    stopped early (early_stop.stopped). They enter with p = 1, as an unclaimed task does."""
    family = family or ranked_tasks()
    pvals, rows = {}, {}
    for task in family:
        r = against(results.get(task), leader)
        # Only the tasks the submission claims enter Holm with a real p-value: the plan's
        # "tasks" are every task the entry is evaluated on, its "claims" the ones it claims.
        row = {"claimed": task in claim.get("claims", [])}
        if row["claimed"] and task in (stops or {}):
            pvals[task] = row["p"] = 1.0
            row.update(claimant_dnf=False, stopped_early=stops[task])
            rows[task] = row
            continue
        if row["claimed"] and leader == "instance_specific" and leader_is_missing(results.get(task)):
            # Not a loss: cmd_adjudicate refuses to go on until the job is rerun.
            pvals[task] = row["p"] = 1.0
            row.update(leader_missing=True, reason=LEADER_IS_MISSING)
            rows[task] = row
            continue
        if not row["claimed"] or r is None:
            pvals[task] = row["p"] = 1.0
            rows[task] = row
            continue
        cl, ld = r["decoders"]["claimant"], r["decoders"].get("leader")
        row.update(claimant_dnf=cl["dnf"], leader_dnf=bool(ld and ld["dnf"]))
        # An entry over its category's time limit is not in that category: like a DNF, it scores p = 1.
        late = None if cl["dnf"] else categories.time_check(task, cl)
        if late:
            row["time"] = late
        role = "leader" if leader == "leader" else "leader_is"
        gone = [d for d in r.get("dropped", []) if d.get("role") == role]
        if gone and not ld:
            row["dropped"] = gone
        if cl["dnf"] or not ld or ld["dnf"] or "paired" not in r or (late and not late["met"]):
            pvals[task] = 1.0
        else:
            w, l_ = r["paired"]["wins"], r["paired"]["losses"]
            pvals[task] = stats.mcnemar_one_sided(w, l_)
            red = stats.relative_reduction(cl["pooled"]["failures"], ld["pooled"]["failures"])
            row.update(wins=w, losses=l_, reduction=red, valid_better_than_zeros=cl["pooled"]["failures"] < r["all_zeros_failures"])
        row["p"] = pvals[task]
        rows[task] = row
    rejected = {}
    for names in categories.families(family).values():
        rejected.update(stats.holm({n: pvals[n] for n in names}, rule.family_alpha))
    for task, row in rows.items():
        row["holm_rejects"] = rejected[task]
        row["to_seed_b"] = bool(rejected[task] and (not rule.bar_on_seed_a or (row.get("reduction") or 0) >= rule.bar)
                                and row.get("valid_better_than_zeros"))
    return rows


def _basis_failures(*decs):
    """{basis: failures} of one decoder, summed over its records on each seed."""
    out = {}
    for d in decs:
        for tid, b in d["bases"].items():
            basis = tid.split("-")[-2].upper()
            out[basis] = out.get(basis, 0) + b["failures"]
    return out


def seed_b(ra, rb, rule, fresh_pair=True):
    """The replication test and the pooled bar, for a task that passed seed A against the leader in `ra`.
    `fresh_pair`: a DNF leader owes the claim a fresh seed pair (the reigning record; not the
    instance_specific leader, which can only fail to be replaced). `rule`: that of the suite version the run is
    judged under (record_rule.of). Where it has no per-basis condition, the verdict has no `per_basis`."""
    if ra is None or rb is None:
        # cmd_adjudicate refuses to go on before this: a missing seed is a lost job, never a verdict.
        raise ValueError("the replication test needs a result on both seeds")
    cl, ld = rb["decoders"].get("claimant"), rb["decoders"].get("leader")
    if not cl or cl["dnf"]:
        return {"significant_record": False, "reason": "the claimant was DNF on seed B"}
    if ld and ld["dnf"]:
        if not fresh_pair:
            return {"significant_record": False, "reason": "the leader was DNF on seed B"}
        # DNF after its rerun on the same inputs: the claim is rerun on a fresh seed pair (RULES.md).
        return {"significant_record": False, "reason": FRESH_PAIR_REASON % "B", "rerun_fresh_seed_pair": True}
    if not ld:
        out = {"significant_record": False, "reason": "the reigning record was missing on seed B"}
        if rb.get("dropped"):
            out["dropped"] = rb["dropped"]
            if not ld:
                out["reason"] = ("the leader's seed-B decode was dropped, or never made, because it was not "
                                 "of the entry stage A recorded: see dropped")
        return out
    if "paired" not in rb:
        return {"significant_record": False, "reason": "seed B has no paired counts"}
    pb = stats.mcnemar_one_sided(rb["paired"]["wins"], rb["paired"]["losses"])
    fa, la = ra["decoders"]["claimant"]["pooled"]["failures"], ra["decoders"]["leader"]["pooled"]["failures"]
    fb, lb = rb["decoders"]["claimant"]["pooled"]["failures"], rb["decoders"]["leader"]["pooled"]["failures"]
    pooled_red = stats.relative_reduction(fa + fb, la + lb)
    out = {"p_seed_b": pb, "reduction_pooled": pooled_red,
           "significant_record": bool(pb <= rule.replication_alpha and pooled_red is not None and pooled_red >= rule.bar)}
    margin = rule.basis_margin
    if margin is not None:
        out["per_basis"] = per_basis = stats.basis_condition(
            *(_basis_failures(ra["decoders"][role], rb["decoders"][role]) for role in ("claimant", "leader")), margin)
        if out["significant_record"] and not per_basis["met"]:
            worse = " and ".join(b for b, x in per_basis["bases"].items() if not x["holds"])
            out.update(significant_record=False, reason=f"on seeds A and B pooled, it fails over {margin:.0%} more "
                                                        f"often than the leader in the {worse} basis")
    return out


def time_over_both_seeds(name, ra, rb):
    """The claimant's time check over seeds A and B together, or None where its category has none or it is DNF."""
    decs = [r["decoders"]["claimant"] for r in (ra, rb)]
    return None if any(d["dnf"] for d in decs) else categories.time_check(name, *decs)


FRESH_PAIR_REASON = ("the reigning record was DNF on seed %s, and again on its rerun on the same inputs: "
                     "the claim on this task is rerun on a fresh seed pair, under the same attempt")
FRESH_PAIR_SPENT = ("the reigning record was DNF on seed %s, and again on its rerun on the same inputs, in the "
                    "fresh seed pair this attempt was owed: an attempt gets one fresh seed pair, so the claim on "
                    "this task fails")


def protocol_reruns(a, b, verdicts):
    """Every rerun the protocol required in this run, for the envelope and the attempt ledger: each DNF
    confirmation (load_results), and a fresh seed pair for each claimed task whose reigning record
    stayed DNF. A run that is itself the fresh-pair rerun of an earlier one names it in its plan
    (``protocol_rerun``, official.py prepare), which the envelope carries as ``claim``."""
    out = []
    for res in (a, b):
        for task in sorted(res):
            for x in res[task].get("protocol_reruns", []):
                out.append(dict(x, task=task))
    for task in sorted(verdicts):
        if verdicts[task].get("rerun_fresh_seed_pair"):
            out.append({"kind": "fresh_seed_pair", "task": task, "reason": verdicts[task]["reason"]})
    return out


EVIDENCE_LEVELS = ("structurally_valid", "correctness_checked", "statistically_validated", "reproduced")


def evidence_level(env, task):
    """The evidence level of the claimant's result on `task`, read from the envelope's own fields
    (RULES.md, Evidence levels). Each level requires the one before it:

    - structurally_valid: the claimant is not DNF on seed A, so it returned output that passed the
      output contract for every shot within the cap (the preflight passed before the run started);
    - correctness_checked: also, the validity checks passed (``checks.passed``);
    - statistically_validated: also, it is a valid entry on the task (``valid_tasks``) and its pooled
      result scored the full declared shot set, ``shots_per_basis`` in each basis;
    - reproduced: also, it is a significant record, so it replicated on seed B.

    None when the result is below structurally_valid: DNF, a contract failure, or no stage-A result."""
    e = (env.get("tasks") or {}).get(task)
    cl = (e or {}).get("claimant") or {}
    if not e or cl.get("dnf", True) or not cl.get("pooled"):
        return None
    level = "structurally_valid"
    if not (env.get("checks") or {}).get("passed"):
        return level
    level = "correctness_checked"
    if not ((env.get("valid_tasks") or {}).get(task)
            and cl["pooled"].get("shots") == len(cl.get("bases") or "XZ") * (e.get("stage_a") or {}).get("shots_per_basis", -1)):
        return level
    level = "statistically_validated"
    if not ((env.get("verdicts") or {}).get(task) or {}).get("significant_record"):
        return level
    return "reproduced"


def stopped_early(claim, results):
    """The claims that stopped early, from the first decodes in `results` (load_results), as official.py leader
    decided it before the reigning record's jobs. A task with a DNF rerun had no such decision."""
    first = {t: r["decoders"]["claimant"] for t, r in results.items() if not r.get("rerun_of_dnf")}
    return early_stop.stopped(claim, {t: cl.get("shards") or [cl] for t, cl in first.items()})


def redecode_check(results):
    """The determinism check on official shots, from each task's second decode, or None where there was none."""
    tasks = {t: r["decoders"]["claimant"]["redecode"] for t, r in results.items()
             if "redecode" in r["decoders"]["claimant"]}
    if not tasks:
        return None
    why = "; ".join(f"{t}: {x['reason']}" for t, x in tasks.items() if not x["passed"])
    return {"passed": not why, "tasks": tasks, **({"reason": why} if why else {})}


def cmd_adjudicate(args):
    claim = json.loads(pathlib.Path(args.claim).read_text())
    shards = claim.get("shards") or {}
    a = load_results(args.results, "A", shards=shards)
    a.update({t: own_record(a[t]) for t in claim.get("own_records", []) if t in a})
    if args.stage != "A":
        bare = [t for t, r in a.items() if r.get("shared_inputs")
                and not all(x["sealed"]["seeds"] for x in r.get("shards", [r]))]
        if bare:
            raise SystemExit(f"results/seeds.json does not give the seeds of the shared shots of {', '.join(bare)}")
    s = suite()
    # A rescored result keeps the family it was published with: a later suite version ranks more tasks, and a
    # larger family would test an old claim at a stricter level.
    family = getattr(args, "family", None) or ranked_tasks()
    stops = stopped_early(claim, a)
    # Draft unless the suite is frozen: with no stage-A results (failed checks), `a` is empty.
    draft = not s["frozen"] or any(r["label"] == "draft" for r in a.values())
    # The rules a result is judged under are those of its suite version: rescoring one published under an
    # earlier version passes that version, so a later rule never changes an old verdict.
    rules = getattr(args, "rules_version", None) or s["version"]
    rule = record_rule.of(rules)
    rows = stage_a(claim, a, rule, family=family, stops=stops)
    second = redecode_check(a) if categories.in_force(rules) else None
    if categories.in_force(rules):
        # From 0.2 an unclaimed task has no such decode by design, so a claimed one is checked for it here.
        missing = [t for t in claim.get("claims", []) if t in a and t not in stops and leader_missing(a[t])]
        if missing:
            raise SystemExit(f"the reigning record's decode is missing for {', '.join(missing)}: rerun the failed "
                             "leader-a job, then this one. A missing decode is never read as a loss.")
    out = {"label": "draft" if draft else "official", "task_version": s["version"],
           "task_versions": {name: task_version(name, s) for name in family},
           "claim": claim, "family": family, "family_alpha": rule.family_alpha, "bar": rule.bar, "stage_a": rows}
    if rule.since >= (0, 3):  # an older envelope leaves these two out, and its bytes never change
        out.update(bar_on_seed_a=rule.bar_on_seed_a, replication_alpha=rule.replication_alpha)
    if rule.basis_margin is not None:
        out["basis_margin"] = rule.basis_margin
    if len(categories.families(family)) > 1:
        # family_alpha holds within each of these, not over all of them together.
        out["families"] = categories.families(family)
    general = claim.get("training_regime") == "general"
    rows_is = stage_a(claim, a, rule, leader="instance_specific", family=family, stops=stops) if general else {}
    if second and not second["passed"]:  # not a valid entry, so it needs no seed B
        for row in (*rows.values(), *rows_is.values()):
            row["to_seed_b"] = False
    # Stage B is loaded once, for the missing-decode check and the verdicts alike.
    b = load_results(args.results, "B", expect=a, shards=shards) if args.stage != "A" else {}
    if general:
        out["stage_a_instance_specific"] = rows_is
        missing = [f"{t} on seed A" for t, r in rows_is.items() if r.get("leader_missing")]
        if args.stage != "A":
            # Seed B needs the leader's decode on every task stage-a.json lists for it (seed_b_leader_is_tasks).
            missing += [f"{t} on seed B" for t, r in rows.items() if r["to_seed_b"] and rows_is[t]["to_seed_b"]
                        and leader_is_missing(b.get(t))]
        if missing:
            raise SystemExit(f"{LEADER_IS_MISSING} for {', '.join(missing)}: rerun the failed is-a or is-b job, "
                             "then this one. A missing decode is never read as a loss.")
    if args.stage != "A":
        lost = [t for t, r in rows.items() if r["to_seed_b"] and t not in b]
        if lost:
            raise SystemExit(f"seed B is missing for {', '.join(lost)}, which passed seed A: run the stage-b jobs, "
                             "then this one. A missing seed B is never read as a loss.")
    if args.stage == "A":
        out["seed_b_tasks"] = [t for t, r in rows.items() if r["to_seed_b"]]
        # Seed-B tasks on which the instance_specific leader, a different entry, needs its own decode.
        out["seed_b_leader_is_tasks"] = [t for t in out["seed_b_tasks"] if rows_is.get(t, {}).get("to_seed_b")
                                         and t in a and a[t].get("leader_is") not in (None, a[t].get("leader"))]
        write(args.out, "stage-a.json", out)
        print(json.dumps({"seed_b_tasks": out["seed_b_tasks"]}))
        return 0
    verdicts = {}
    for task, row in rows.items():
        v = {"significant_record": False}
        if task in stops:
            v.update(stopped_early=True, reason=early_stop.reason(stops[task]))
        if row["claimed"] and row.get("leader_dnf") and not row.get("claimant_dnf"):
            v.update(reason=FRESH_PAIR_REASON % "A", rerun_fresh_seed_pair=True)
        if row["to_seed_b"]:
            v.update(seed_b(a[task], b.get(task), rule))
            late = time_over_both_seeds(task, a[task], b[task])
            if late:
                # The time limit holds on seed A and on both seeds together.
                v["time_pooled"] = late
                if not late["met"]:
                    v.pop("rerun_fresh_seed_pair", None)
                    v.update(significant_record=False, reason="on seeds A and B pooled, " + categories.over_limit(late))
        if general and row["claimed"]:
            # A general record also replaces the instance_specific leader if it passes the
            # same rule against that leader, on the same seed-A and seed-B shots.
            ri = rows_is[task]
            vi = {"significant_record": False}
            if ri.get("leader_dnf"):
                vi["note"] = "the instance_specific leader was DNF on seed A"
            if v["significant_record"] and ri["to_seed_b"]:
                vi = seed_b(against(a[task], "instance_specific"), against(b.get(task), "instance_specific"),
                            rule, fresh_pair=False)
            v["replaces_instance_specific"] = vi["significant_record"]
            v["against_instance_specific"] = vi
        verdicts[task] = v
    out["verdicts"] = verdicts
    tasks = {}
    for task, r in a.items():
        cl = r["decoders"]["claimant"]
        # A sharded task has its seeds and array hashes under "shards", one record each.
        entry = {"stage_a": {k: r[k] for k in ("shots_per_basis", "cap_seconds", "arrays", "all_zeros_failures", "sealed",
                                               "environment", "evaluator", "label", "shards", "shared_inputs") if k in r},
                 "claimant": cl, "leader": r["decoders"].get("leader")}
        if categories.in_force(rules) and "leader" not in r["decoders"] and (
                task in stops or not rows.get(task, {}).get("claimed")):
            entry["leader_not_decoded"] = r["leader"]  # the reigning record, which no verdict reads here
        if r["decoders"].get("leader_is"):
            entry["leader_is"] = r["decoders"]["leader_is"]
        if r.get("dropped"):
            entry["dropped"] = r["dropped"]
        late = None if cl["dnf"] else categories.time_check(task, cl)
        if late:
            entry["time"] = late
        # Both derived figures are a memory's: a rate per round, and how many rounds it lasts. A gate has neither.
        if cl.get("pooled") and not task.startswith("logical-gates."):
            t = task_pair(task)[0]
            man = json.loads((TASKS / "MANIFEST.json").read_text())["tasks"][t["id"]]
            k = man["observables"]
            rounds = int(t["code"].split("-")[2])
            entry["derived"] = stats.derived(cl["pooled"]["failures"], cl["pooled"]["shots"], k, rounds)
        if task in b:
            entry["stage_b"] = {k: b[task][k] for k in ("arrays", "sealed", "environment", "shards") if k in b[task]}
            if "cap_seconds" in b[task]:
                entry["stage_b"]["cap_seconds"] = b[task]["cap_seconds"]
            entry["stage_b"]["claimant"] = b[task]["decoders"].get("claimant")
            entry["stage_b"]["leader"] = b[task]["decoders"].get("leader")
            if b[task]["decoders"].get("leader_is"):
                entry["stage_b"]["leader_is"] = b[task]["decoders"]["leader_is"]
            if b[task].get("dropped"):
                entry["stage_b"]["dropped"] = b[task]["dropped"]
        tasks[task] = entry
    out["tasks"] = tasks
    # Validity gates every record: an entry that fails the checks (or has none on record), is DNF,
    # or is no better than all-zeros on a task can never become a significant record there.
    cp = pathlib.Path(args.checks) if args.checks else None
    checks = json.loads(cp.read_text()) if cp and cp.exists() else {"passed": False, "reason": "no checks on record"}
    decoded_more = checks.get("passed")  # whether held-out codes and reported-only tasks ran, before `second`
    if second:
        checks = {**checks, "passed": bool(checks.get("passed") and second["passed"]),
                  "checks": {**checks.get("checks", {}), "redecode": second}}
    out["checks"] = checks
    out["valid_tasks"] = {t: bool(checks.get("passed") and not e["claimant"]["dnf"]
                                  and e.get("time", {"met": True})["met"]
                                  and e["claimant"]["pooled"]["failures"] < e["stage_a"]["all_zeros_failures"])
                          for t, e in tasks.items()}
    out["valid"] = any(out["valid_tasks"].values())
    planned = {k: claim[k] for k in ("held_out", "reported") if claim.get(k)}
    if planned and decoded_more:
        # Reported only: nothing below reads it. An entry that failed the checks was given no fresh shots.
        if claim.get("extras_apart"):
            out["extras"] = planned  # the names alone: official.py extras publishes the results after this one
        else:
            out.update(reported.load_extras(args.results, planned))  # a run from before that, scored again
    for task, v in verdicts.items():
        if v["significant_record"] and not out["valid_tasks"].get(task):
            v["significant_record"] = False
            v["reason"] = "not a valid entry on this task" if checks.get("passed") else "the validity checks failed"
        if v.get("replaces_instance_specific") and not out["valid_tasks"].get(task):
            v["replaces_instance_specific"] = False
            v["against_instance_specific"]["significant_record"] = False
            v["against_instance_specific"]["reason"] = v["reason"]
    for task, v in verdicts.items():
        if v.get("rerun_fresh_seed_pair") and not out["valid_tasks"].get(task):
            # No fresh seed pair for an entry that could not become a record on this task anyway. This
            # comes first, so an invalid entry is told why, not that the reigning record was DNF.
            del v["rerun_fresh_seed_pair"]
            v["reason"] = "not a valid entry on this task" if checks.get("passed") else "the validity checks failed"
    for task, e in tasks.items():
        if checks.get("passed") and not e.get("time", {"met": True})["met"]:
            verdicts[task]["reason"] = categories.over_limit(e["time"])  # claimed or not: why it is not valid here
    if decoded_more and second and not second["passed"]:
        for task in tasks:
            verdicts[task]["reason"] = f"the determinism check failed on official shots ({second['reason']})"
    if claim.get("protocol_rerun"):
        # This run is the attempt's one fresh seed pair: a reigning record DNF again owes nothing more.
        for v in verdicts.values():
            if v.pop("rerun_fresh_seed_pair", None):
                v["reason"] = FRESH_PAIR_SPENT % ("A" if v["reason"] == FRESH_PAIR_REASON % "A" else "B")
    # A fresh-pair rerun runs and claims only the owed tasks: its envelope covers those alone, and the
    # attempt's settled tasks stay in the first run's envelope (official.py publish appends this one).
    out["protocol_reruns"] = protocol_reruns(a, b, verdicts)
    if stops:
        out["stopped_early_tasks"] = list(stops)  # for the ledger (official.py publish)
    out["fresh_seed_pair_tasks"] = [t for t, v in verdicts.items() if v.get("rerun_fresh_seed_pair")]

    # Set after the validity gate above, and before the hash, so the level is bound with the result.
    for task in tasks:
        tasks[task]["evidence_level"] = evidence_level(out, task)
    body = json.dumps(out, sort_keys=True, separators=(",", ":")).encode()
    out["envelope_sha256"] = sha256_bytes(body)
    write(args.out, "envelope.json", out)
    print(json.dumps({t: v["significant_record"] for t, v in verdicts.items()}))
    return 0


# Envelope fields read from suite/suite.json at adjudication time, not from the run. Rescoring an
# archive after the suite changes legitimately changes them, so a difference there is a note. A rescore takes the
# family from the envelope, so that one differs only for an envelope that has none.
SUITE_FIELDS = ("task_version", "task_versions", "family")


def cmd_rescore(args):
    """Recompute an official result from its archived arrays, without sampling or decoding again.

    The archive file must match the SHA-256 a board record gives for it, and every array the SHA-256 its
    result.json records. Each decoder's failures are recounted from its per-shot failure mask, pooled
    and per basis, and the all-zeros failures from the observables; paired counts are recounted from
    the masks, and every job of a task must have decoded the same inputs. Then the adjudication reruns
    on the archive, under the rules of the suite version the envelope names, and the rescored envelope is compared field by field with the published one, whose
    own hash is checked too. Any difference exits 1, except in the fields read from suite.json
    (SUITE_FIELDS), which are reported as notes.

    A board record may hold more than one run of the attempt: ``--run 0`` (the default) is its first
    run, ``--run N`` the Nth of its ``fresh_seed_pair_runs``, each checked against its own archive.
    A board/extras/<id>.json record is checked against its archive too (rescore_extras)."""
    src = pathlib.Path(args.archive)
    record = json.loads(pathlib.Path(args.envelope).read_text())
    if "extras_sha256" in record:
        return rescore_extras(src, record)
    n = getattr(args, "run", 0) or 0
    if n:
        runs = record.get("fresh_seed_pair_runs") or []
        if not 1 <= n <= len(runs):
            raise SystemExit(f"--run {n}: {pathlib.Path(args.envelope).name} holds {len(runs)} fresh-seed-pair "
                             "run(s) after its first run")
        record = runs[n - 1]
    env = record.get("envelope", record)  # a board/results/<id>.json record, or the envelope itself
    problems, notes = [], []
    want = (record.get("arrays_archive") or {}).get("sha256")
    if src.is_file() and want:
        if file_sha256(src) != want:
            problems.append(f"{src.name} does not match the archive SHA-256 in {pathlib.Path(args.envelope).name}")
    body = {k: v for k, v in env.items() if k != "envelope_sha256"}
    if sha256_bytes(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()) != env.get("envelope_sha256"):
        problems.append("the published envelope does not match its own envelope_sha256")
    with tempfile.TemporaryDirectory() as tmp:
        if src.is_file():
            results = pathlib.Path(tmp) / "results"
            with tarfile.open(src) as tar:
                tar.extractall(results, filter="data")
        else:
            results = src
        problems += _check_archive(results)
        if problems and any("is missing" in x for x in problems):
            again = None
        else:
            out = pathlib.Path(tmp) / "_rescored"
            claim = pathlib.Path(tmp) / "_claim.json"
            claim.write_text(json.dumps(env["claim"]))
            with contextlib.redirect_stdout(io.StringIO()):
                cmd_adjudicate(argparse.Namespace(claim=str(claim), results=str(results), stage="final",
                                                  checks=str(results / "checks.json"), out=str(out),
                                                  rules_version=env.get("task_version"), family=env.get("family")))
            again = json.loads((out / "envelope.json").read_text())
    if again is None:
        report = {"problems": problems, "notes": notes, "verdicts": None}
        print(json.dumps(report, indent=1))
        return 1
    published = env.get("tasks") or {}
    if published and not any("evidence_level" in t for t in published.values() if isinstance(t, dict)):
        # An envelope published before evidence levels existed has none: compare the rest, and say so.
        again = dict(again, tasks={t: {k: v for k, v in e.items() if k != "evidence_level"}
                                   for t, e in again["tasks"].items()})
        body = {k: v for k, v in again.items() if k != "envelope_sha256"}
        again["envelope_sha256"] = sha256_bytes(json.dumps(body, sort_keys=True, separators=(",", ":")).encode())
        notes.append("the published envelope predates evidence levels: they are left out of the comparison")
    absent = [k for k in ("protocol_reruns", "fresh_seed_pair_tasks") if k not in env and k in again]
    if absent:
        # An envelope published before protocol reruns were recorded has neither field.
        again = {k: v for k, v in again.items() if k not in absent}
        body = {k: v for k, v in again.items() if k != "envelope_sha256"}
        again["envelope_sha256"] = sha256_bytes(json.dumps(body, sort_keys=True, separators=(",", ":")).encode())
        notes.append("the published envelope predates the record of protocol reruns: "
                     f"{' and '.join(absent)} are left out of the comparison")
    for key in sorted(set(again) | set(env)):
        if key == "envelope_sha256" or again.get(key) == env.get(key):
            continue
        if key in SUITE_FIELDS:
            notes.append(f"{key} differs: suite/suite.json has changed since the result was published")
        else:
            problems.append(f"the rescored {key} differs from the published envelope")
    report = {"problems": problems, "notes": notes,
              "verdicts": {t: v["significant_record"] for t, v in again["verdicts"].items()},
              "envelope_sha256": again["envelope_sha256"],
              "envelope_sha256_matches": again["envelope_sha256"] == env.get("envelope_sha256")}
    print(json.dumps(report, indent=1))
    return 1 if problems else 0


def rescore_extras(src, record):
    """cmd_rescore for a board/extras/<id>.json record: its own hash, its archive's, every array and count in that
    archive, and the results it was published with."""
    problems = []
    body = {k: v for k, v in record.items() if k != "extras_sha256"}
    if sha256_bytes(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()) != record["extras_sha256"]:
        problems.append("the published record does not match its own extras_sha256")
    with tempfile.TemporaryDirectory() as tmp:
        results = src
        if src.is_file():
            if file_sha256(src) != record["arrays_archive"]["sha256"]:
                problems.append(f"{src.name} does not match the archive SHA-256 in the record")
            results = pathlib.Path(tmp) / "results"
            with tarfile.open(src) as tar:
                tar.extractall(results, filter="data")
        problems += _check_archive(results)
        published = {k: record[k] for k in ("held_out", "reported") if k in record}
        again = reported.load_extras(results, {k: list(v) for k, v in published.items()})
    problems += [f"the archived {k} results differ from the published ones" for k in published if again[k] != published[k]]
    print(json.dumps({"problems": problems, "notes": [], "verdicts": None}, indent=1))
    return 1 if problems else 0


def _check_models(results):
    """Every problem with the error models under ``results``. An archive made before they were kept has neither
    models/ nor MODELS.json (official.py index_models), and passes."""
    index, held = results / "MODELS.json", {f"models/{f.name}" for f in (results / "models").glob("*")}
    listed = json.loads(index.read_text()) if index.exists() else {}
    problems = [f"{name}: in only one of models/ and MODELS.json" for name in sorted(held ^ set(listed))]
    if not listed:
        return problems
    pinned = {t: e["dem_sha256"] for m in (json.loads((TASKS / "MANIFEST.json").read_text())["tasks"],
                                           held_out_manifest(), reported.manifest()) for t, e in m.items()}
    for name in sorted(held & set(listed)):
        e = listed[name]
        if not sha256_bytes((results / name).read_bytes()) == e["dem_sha256"] == pinned.get(e["model"]):
            problems.append(f"{name} is not the pinned error model of {e['model']}")
    return problems


def _check_archive(results):
    """Every problem with the arrays, counts and error models under ``results`` (see cmd_rescore)."""
    problems, base_inputs = _check_models(results), {}
    dirs = sorted(results.glob("*/result.json"))
    for p in dirs:
        r = json.loads(p.read_text())
        if r.get("held_out") or r.get("reported"):
            continue
        if p.parent.name == unit_name(r["task"], r["stage"], r.get("shard", 0)):
            base_inputs[(r["task"], r["stage"], r.get("shard", 0))] = r["arrays"]

    def load(d, name):
        f = d / name
        if not f.exists():
            problems.append(f"{f.relative_to(results)} is missing")
            return None
        return np.load(f)

    for p in dirs:
        r = json.loads(p.read_text())
        job, d, n = p.parent.name, p.parent / "arrays", r["shots_per_basis"]
        # One job per held-out code or reported-only task, which holds both decodes.
        alone = held_out.unit(r["code"]) if r.get("held_out") else reported.unit(r["name"]) if r.get("reported") else None
        pinned = held_out_manifest() if r.get("held_out") else reported.manifest() if r.get("reported") else {}
        if alone:
            unit, base = alone, r["arrays"]
            if job != unit:
                problems.append(f"{job}: holds a result of {unit}")
        else:
            unit = unit_name(r["task"], r["stage"], r.get("shard", 0))
            base = base_inputs.get((r["task"], r["stage"], r.get("shard", 0)))
        if base is None:
            problems.append(f"{job}: no {unit} job to compare its inputs with")
        elif base != r["arrays"]:
            problems.append(f"{job}: decoded other inputs than {unit}")
        if r.get("reported"):
            for tid, m in r["models"].items():
                src, dec = m["sampled_from"], m["decoded_with"]
                if (pinned.get(src["id"], {}).get("circuit_sha256") != src["circuit_sha256"]
                        or pinned.get(dec["id"], {}).get("dem_sha256") != dec["dem_sha256"]):
                    problems.append(f"{job}: the models of {tid} are not the ones suite/REPORTED_MANIFEST.json pins")
        arrays = {}
        for tid, h in r["arrays"].items():
            for kind in ("dets", "obs"):
                a = load(d, f"{tid}.{kind}.npy")
                if a is not None and sha_array(a) != h[f"{kind}_sha256"]:
                    problems.append(f"{job}: {tid}.{kind}.npy does not match its hash")
                arrays[(tid, kind)] = a
        if all(arrays.get((t, "obs")) is not None for t in r["arrays"]):
            # Such a job's model is built there only, so its manifest gives the count.
            nobs = {t: pinned[t]["observables"] if alone
                    else stim.DetectorErrorModel(model_text(t)).num_observables for t in r["arrays"]}
            zeros = sum(int(np.unpackbits(arrays[(t, "obs")], axis=1, bitorder="little")[:, :nobs[t]]
                            .any(axis=1).sum()) for t in r["arrays"])
            if zeros != r["all_zeros_failures"]:
                problems.append(f"{job}: all-zeros failures {zeros}, recorded {r['all_zeros_failures']}")
        intact = {}
        for role, dec in r["decoders"].items():
            if not dec:
                continue
            bases = dec.get("bases", {})
            if not dec["dnf"]:
                if set(bases) != set(r["arrays"]):
                    problems.append(f"{job}: {role} has masks for {sorted(bases)}, not for every basis")
                pooled = dec.get("pooled") or {}
                if (pooled.get("failures") != sum(b["failures"] for b in bases.values())
                        or pooled.get("shots") != n * len(bases)):
                    problems.append(f"{job}: {role}'s pooled counts differ from its per-basis counts")
            ok = True
            for tid, b in bases.items():
                m = load(d, f"{tid}.fail-{role}.npy")
                if m is None:
                    ok = False
                elif sha_array(m) != b["mask_sha256"]:
                    problems.append(f"{job}: {tid}.fail-{role}.npy does not match its hash")
                    ok = False
                elif int(_mask(p.parent, tid, role, n).sum()) != b["failures"] or b["shots"] != n:
                    problems.append(f"{job}: {role} failures on {tid} differ from the recorded count")
            intact[role] = ok and not dec["dnf"] and set(bases) == set(r["arrays"])
        # Paired counts a single job recorded for itself (separate jobs' are recomputed in load_results).
        for key, role in ((("paired", "reference"),) if alone
                          else (("paired", "leader"), ("paired_is", "leader_is"))):
            if r.get(key) is not None and intact.get("claimant") and intact.get(role):
                if _paired(p.parent, p.parent, r, role) != r[key]:
                    problems.append(f"{job}: its {key} counts differ from its masks")
    return problems


def write(out, name, rec):
    out = pathlib.Path(out)
    out.mkdir(parents=True, exist_ok=True)
    (out / name).write_text(json.dumps(rec, indent=1, default=float) + "\n")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--image", default=sandbox.IMAGE)
    common.add_argument("--out", required=True)
    p = sub.add_parser("checks", parents=[common])
    p.add_argument("--submission", required=True)
    p.add_argument("--decoder", required=True)
    p.add_argument("--regime", required=True, choices=["general", "instance_specific"])
    p.add_argument("--check-seed", type=int, default=20261219, help="the checks' shots are public")
    p.add_argument("--two-fault-seed", type=int, help="draw the two-fault shots of an earlier run again: its seed is in "
                   "checks.json (default: a fresh one)")
    p.add_argument("--tasks", nargs="+", metavar="TASK",
                   help="the tasks the entry declares, <track>.<code>: they pick the models it is checked on "
                        "(default: the task_ids of its submission.json)")
    p = sub.add_parser("task", parents=[common])
    p.add_argument("--submission", required=True)
    p.add_argument("--submission-id", default="claimant")
    p.add_argument("--decoder", required=True)
    p.add_argument("--regime", required=True, choices=["general", "instance_specific"])
    p.add_argument("--task", required=True, help="<track>.<code>, or <track>.<code>.1x in the 1x time category; "
                   "both bases run")
    p.add_argument("--stage", required=True, choices=["A", "B"])
    p.add_argument("--shard", type=int, default=0, help="which shard of the task, from 0 (suite.json shards)")
    p.add_argument("--shots", type=int, help="shots per basis; draft only, until the suite is frozen")
    p.add_argument("--cap-seconds", type=float, help="the task's cap; draft only, until the suite is frozen")
    p.add_argument("--draft-seed", type=int, help="a fixed seed instead of a fresh one; the result is draft")
    p.add_argument("--inputs-from", help="rerun on the archived inputs of an earlier result (DNF confirmation)")
    p.add_argument("--shared-inputs", help="the first decode of a baseline on shots `draw` made for several baselines")
    p.add_argument("--claimant-only", action="store_true",
                   help="skip the leader: it runs in a job of its own (--leader-only), or not at all (preflight)")
    p.add_argument("--leader-only", action="store_true",
                   help="decode only the reigning record, on the archived inputs of the claimant's job")
    p.add_argument("--leader-is-only", action="store_true",
                   help="decode only the instance_specific leader, on --inputs-from (a general claim's own job)")
    p.add_argument("--leader-rerun", action="store_true",
                   help="decode only the reigning record, once more on --inputs-from: the rerun of a leader DNF")
    p.add_argument("--shot-times", action="store_true",
                   help="also time the entry one shot at a time, as official runs do from suite version 0.2; "
                        "development only, with --draft-seed")
    p.add_argument("--redecode", action="store_true",
                   help="also decode a random tenth of the shots again and compare, as official runs do from suite "
                        "version 0.2; development only, with --draft-seed")
    p = sub.add_parser("draw", help="the shots of a run that decodes several baselines on one set")
    p.add_argument("--tasks", nargs="+", required=True, metavar="TASK")
    p.add_argument("--out", required=True)
    p.add_argument("--seeds", required=True, help="where the seeds go: never next to the shots")
    p.add_argument("--shots", type=int, help="shots per basis instead of the suite's, for development")
    p.add_argument("--draft-seed", type=int, help="a fixed seed instead of fresh ones; the results are draft")
    p = sub.add_parser("held-out", parents=[common])
    p.add_argument("--submission", required=True)
    p.add_argument("--submission-id", default="claimant")
    p.add_argument("--decoder", required=True)
    p.add_argument("--code", required=True, help="<track>.<code>, from suite/held_out.json; both bases run")
    p.add_argument("--shots", type=int, help="shots per basis instead of the pool's, for development")
    p.add_argument("--draft-seed", type=int, help="a fixed seed instead of a fresh one; the result is draft")
    p = sub.add_parser("reported", parents=[common])
    p.add_argument("--submission", required=True)
    p.add_argument("--submission-id", default="claimant")
    p.add_argument("--decoder", required=True)
    p.add_argument("--task", required=True, help="a name in suite/reported.json; every basis it has runs")
    p.add_argument("--shots", type=int, help="shots per basis instead of the task's, for development")
    p.add_argument("--draft-seed", type=int, help="a fixed seed instead of a fresh one; the result is draft")
    p = sub.add_parser("adjudicate")
    p.add_argument("--claim", required=True, help="JSON naming the claimed tasks, fixed before the run")
    p.add_argument("--results", required=True)
    p.add_argument("--stage", required=True, choices=["A", "final"])
    p.add_argument("--checks", help="the checks.json of the same run, recorded in the envelope")
    p.add_argument("--out", required=True)
    p = sub.add_parser("rescore", help="recompute a published result from its archived arrays")
    p.add_argument("--archive", required=True, help="the run's arrays archive (.tar.gz), or its extracted directory")
    p.add_argument("--envelope", required=True, help="the published envelope, or board/results/<id>.json")
    p.add_argument("--run", type=int, default=0,
                   help="which run of a board record: 0 its first run (default), N its Nth fresh_seed_pair_runs entry")
    args = ap.parse_args(argv)
    return {"checks": cmd_checks, "task": cmd_task, "draw": cmd_draw, "held-out": cmd_held_out,
            "reported": cmd_reported, "adjudicate": cmd_adjudicate, "rescore": cmd_rescore}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
