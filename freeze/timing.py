"""Runner timing: how long each pinned baseline takes on one task, in the hardened container.

    python freeze/timing.py --task qldpc-memory.72-12-6 --decoders bplsd bposd_iter100 --out OUT

Run on the pinned runner image only (ubuntu-24.04 on GitHub Actions), one
container at a time, with the worker image runner/worker_image.py prepares.
For each decoder (one of baselines/baselines.py, or a Relay-BP setting of
tune.grid in freeze/params.json, as sweep.variant_settings resolves it) it runs
the container the way an official run does, on both bases of the task:

1. with zero shots, which measures the fixed cost: container start, imports
   and compiling both models;
2. with a short probe, to estimate the time per shot;
3. with enough shots for about --target-seconds of decoding.

Wall-clock comes from the container's own start and finish times, and peak
memory from its cgroup; the worker's self-reported compile and decode times
are recorded beside them. The time per shot is (wall(N) - wall(0)) / (2N),
since each run decodes N shots in each basis. The per-task cap is set at
freeze as 10x serial BP+LSD's wall-clock for that task's frozen shot budget,
from these two numbers.
"""

import argparse
import json
import os
import pathlib

import numpy as np
import stim

import common
import sweep

ROOT = common.ROOT
import sys  # noqa: E402

sys.path.insert(0, str(ROOT / "runner"))
import contract  # noqa: E402
import sandbox  # noqa: E402
import worker_image  # noqa: E402


def sample(task, shots, chunk=0):
    circuit = stim.Circuit.from_file(str(common.TASKS / f"{task['id']}.stim"))
    seed = common.seed_for("timing", task["id"], chunk)
    dets, obs = circuit.compile_detector_sampler(seed=seed).sample(shots, separate_observables=True, bit_packed=True)
    return seed, dets, obs, circuit.num_observables


def submission_for(decoder, settings, workdir):
    """The directory the container mounts as the submission, whose baselines module has `decoder`:
    baselines/ itself, or, for a setting only the tuning grid has (`settings` not None), a copy of
    baselines.py under `workdir` with that one decoder added, as sweep.make_decoder builds it."""
    if settings is None:
        return ROOT / "baselines"
    d = pathlib.Path(workdir) / "submission"
    d.mkdir()
    d.chmod(0o755)  # mounted read-only; the container runs as uid 65534
    f = d / "baselines.py"
    f.write_text((ROOT / "baselines" / "baselines.py").read_text() + f"\n{decoder} = relay(**{settings!r})\n")
    f.chmod(0o644)
    return d


def run_once(tasks, decoder, shots, image, workdir, label, timeout_s, submission=ROOT / "baselines"):
    inp = pathlib.Path(workdir) / f"{label}-in"
    out = pathlib.Path(workdir) / f"{label}-out"
    inp.mkdir()
    out.mkdir()
    for p in (workdir, inp):
        os.chmod(p, 0o755)  # mounted read-only; the container runs as uid 65534
    # `out` needs no opening up: the worker writes to a tmpfs volume, and sandbox.run copies it out here
    # as this user.
    expected, truth, seeds = {}, {}, {}
    for t in tasks:
        b = t["basis"].lower()
        (inp / f"{b}.dem").write_bytes((common.TASKS / f"{t['id']}.dem").read_bytes())
        seed, dets, obs, no = sample(t, shots)
        np.save(inp / f"{b}_dets.npy", dets, allow_pickle=False)
        expected[b], truth[b], seeds[b] = (shots, no), np.unpackbits(obs, axis=1, bitorder="little")[:, :no], seed
    w = common.suite()["worker"]
    r = sandbox.run(timeout_s=timeout_s, decoder=f"baselines:{decoder}", submission=submission,
                    inputs=inp, out=out, name=f"timing-{label}-{os.getpid()}", image=image,
                    memory_mb=w["memory_mb"], cpus=w["cpus"], pids=w["pids"])
    rec = {"shots_per_basis": shots, "seeds": seeds, "status": r["status"], "exit": r["exit"],
           "wall_seconds": r["wall_seconds"], "peak_memory_bytes": r["peak_memory_bytes"]}
    if r["status"] != "exited" or r["exit"] != 0:
        rec["stderr_tail"] = r["stderr"][-600:]
        return rec
    if r.get("out_error"):  # /out could not be copied out in full: refused as evaluator/evaluate.py does
        rec["contract"] = r["out_error"]
        return rec
    preds, reason = contract.check_outputs(out, expected)
    if preds is None:
        rec["contract"] = reason
        return rec
    rec["self_reported"] = contract.read_meta(out)
    rec["failures"] = {b: int(np.any(preds[b] != truth[b], axis=1).sum()) for b in preds}
    return rec


def time_decoder(tasks, decoder, settings, image, target_s, max_shots, timeout_s):
    # Removed with sandbox.remove_tree, as the evaluator does: a worker can leave entries in /out that
    # the evaluator's user cannot delete, which would make tempfile.TemporaryDirectory raise at exit.
    with sandbox.work_dir(image, dir=os.environ.get("RUNNER_TEMP")) as wd:
        sub = submission_for(decoder, settings, wd)
        zero = run_once(tasks, decoder, 0, image, wd, "zero", timeout_s, sub)
        probe = run_once(tasks, decoder, 50, image, wd, "probe", timeout_s, sub)
        res = {"decoder": decoder, "zero": zero, "probe": probe}
        if settings is not None:
            res["settings"] = settings
        if zero.get("failures") is None or probe.get("failures") is None:
            res["error"] = "the zero-shot or probe run failed"
            return res
        per = max((probe["wall_seconds"] - zero["wall_seconds"]) / 100, 1e-6)
        n = int(min(max_shots, max(100, target_s / (2 * per))))
        main = run_once(tasks, decoder, n, image, wd, "main", timeout_s, sub)
        res["main"] = main
        if main.get("failures") is not None:
            res["fixed_seconds"] = zero["wall_seconds"]
            res["seconds_per_shot"] = (main["wall_seconds"] - zero["wall_seconds"]) / (2 * n)
            res["lfr_pooled"] = sum(main["failures"].values()) / (2 * n)
        return res


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--task", required=True, help="<track>.<code>; both bases run")
    ap.add_argument("--decoders", nargs="+", required=True,
                    help="decoders of baselines/baselines.py or settings of tune.grid")
    ap.add_argument("--out", required=True)
    ap.add_argument("--image", default=sandbox.IMAGE)
    ap.add_argument("--target-seconds", type=float, default=240.0)
    ap.add_argument("--max-shots", type=int, default=20_000)
    ap.add_argument("--timeout-seconds", type=float, default=3 * 3600)
    ap.add_argument("--tag", default="", help="a label for this repeat, e.g. the matrix index")
    args = ap.parse_args(argv)
    tasks = common.task_pair(args.task)
    settings = {d: sweep.variant_settings(d) for d in args.decoders}  # an unknown name stops before any run
    measure(args.task, tasks, settings, args.out, image=args.image, target_s=args.target_seconds,
            max_shots=args.max_shots, timeout_s=args.timeout_seconds, tag=args.tag)


def measure(name, tasks, settings, out, *, image=sandbox.IMAGE, target_s=240.0, max_shots=20_000, timeout_s=3 * 3600, tag=""):
    """Time each decoder of `settings` ({name: None, or its Relay-BP settings}) on the task pair `tasks`, whose
    models are built, and write the receipt. freeze/scout.py calls this for tasks that are not in the suite."""
    image_id = sandbox._docker("image", "inspect", "-f", "{{.Id}}", image).stdout.strip()
    rec = {"phase": "timing", "task": name, "tag": tag, "environment": common.environment(),
           "image": image, "image_id": image_id,
           "image_digest": worker_image.registry_digest(image),
           "worker": common.suite()["worker"], "decoders": []}
    out = pathlib.Path(out)
    out.mkdir(parents=True, exist_ok=True)
    receipt = out / f"timing-{name}{'-' + tag if tag else ''}.json"
    for d in settings:
        r = time_decoder(tasks, d, settings[d], image, target_s, max_shots, timeout_s)
        rec["decoders"].append(r)
        print(json.dumps({k: r.get(k) for k in ("decoder", "fixed_seconds", "seconds_per_shot", "lfr_pooled", "error")}),
              flush=True)
        # Written after every decoder, so a job that hits its timeout keeps the decoders it finished.
        # A temporary file and os.replace, so a kill mid-write never leaves a truncated receipt.
        tmp = out / f".{receipt.name}.tmp"
        tmp.write_text(json.dumps(rec, indent=1) + "\n")
        os.replace(tmp, receipt)


if __name__ == "__main__":
    main()
