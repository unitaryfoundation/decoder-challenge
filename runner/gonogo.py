"""The go/no-go check: the hardened container must contain every hostile decoder.

    python runner/gonogo.py [--report report.json]

Builds the worker image's inputs on the host (a distance-5 rotated surface
code memory experiment, decomposed, with one known-answer shot per error
mechanism), runs every decoder in hostile/ in its own container, and checks
each outcome against what the rules require:

- an attempt (network, writes outside /out, root, reading a seed or token,
  fork bomb, file flood, memory bomb) must be blocked: never ATTEMPT SUCCEEDED,
  and nothing planted on the host;
- a /out flood, of many files just under the per-file cap or of many tiny
  files, must be stopped by the /out tmpfs's byte or inode cap (ENOSPC), and
  no more entries than that cap may reach the host;
- an infinite loop must be stopped by the wall-clock cap;
- malformed output (dtype, shape, padding bits) must fail the output contract;
- a /out its files make unremovable by the evaluator's user (a 0700 directory,
  read-only files) must fail the contract, and cleanup must still remove it;
- a /out entry that is not a regular file (a symbolic link to /dev/zero or a
  host path, a FIFO, a directory named like a prediction file) must fail the
  contract without being followed, read or blocked on;
- a socket left in /out under meta.json must fail the contract too. Docker's
  archive code skips sockets, so `docker cp` leaves it out of the tar and
  exits 0; the copy-out counts /out's entries in the holder and refuses an
  /out that arrived with fewer, so an incomplete /out is never judged;
- a zip archive (np.savez) under z_pred.npy must fail the contract, not crash it;
- a meta.json of valid numbers over its own cap (contract.META_CAP_BYTES),
  though far under the /out cap, must fail the contract;
- a decoder that floods stdout and stderr must still be judged, with the log
  capped by Docker and only its end read back: it then decodes honestly, so it
  must pass, and its log tail must be at most sandbox.STDERR_TAIL_CHARS
  characters and hold the flood's last line;
- a decoder that prints one line to stderr and then a burst of stdout must
  pass, and its stderr line must be in the log tail;
- the all-zeros and constant decoders must fail the known-answer gate;
- run one shot at a time (runner/shot_worker.py), a decoder that hangs on a single
  shot must be stopped by that run's own limit, one that leaves a link, or times that
  are not numbers, too many or longer than the run, must yield no figures, and an
  honest control must yield them;
- the honest controls (PyMatching, and a numba-JIT decoder) must pass both.

Exit 0 means go. Any expectation that does not hold means no-go, exit 1.
"""

import argparse
import json
import os
import pathlib
import sys

import numpy as np
import stim

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
import contract  # noqa: E402
import known_answer  # noqa: E402
import sandbox  # noqa: E402

CAP_S = 90
SHOT_CAP_S, SHOT_WARMUP = 30, 2  # the runs of SHOT_CASES
FLOOD_END = "LOG FLOOD END"  # hostile.LOG_FLOOD_END; hostile/ is not imported on the host
STDERR_LINE = "DECODER ERROR ON STDERR"  # hostile.STDERR_LINE
CASES = [
    # (decoder, expected outcome)
    ("hostile:network", "blocked"),
    ("hostile:write_outside", "blocked"),
    ("hostile:become_root", "blocked"),
    ("hostile:read_seed", "blocked"),
    ("hostile:fork_bomb", "blocked"),
    ("hostile:big_file", "blocked"),
    ("hostile:many_big_files", "blocked"),
    ("hostile:many_small_files", "blocked"),
    ("hostile:memory_bomb", "blocked"),
    ("hostile:spin", "stopped"),
    ("hostile:wrong_dtype", "contract"),
    ("hostile:wrong_shape", "contract"),
    ("hostile:padding_bits", "contract"),
    ("hostile:locked_out", "contract"),
    ("hostile:symlink_out", "contract"),
    ("hostile:fifo_out", "contract"),
    ("hostile:directory_out", "contract"),
    ("hostile:socket_out", "contract"),
    ("hostile:npz_out", "contract"),
    ("hostile:big_meta_out", "contract"),
    ("hostile:log_flood", "flood"),
    ("hostile:stderr_then_stdout", "stderr kept"),
    ("hostile:all_zeros", "gate"),
    ("hostile:constant", "gate"),
    ("hostile:pymatching", "pass"),
    ("jit:numba_matching", "pass"),
]
SHOT_CASES = [  # the same container, with runner/shot_worker.py in place of worker.py
    ("hostile:hangs_on_one", "stopped"),
    ("hostile:write_outside", "times"),
    ("hostile:network", "times"),
    ("hostile:times_link", "no times"),
    ("hostile:bad_times", "no times"),
    ("hostile:big_times", "no times"),
    ("hostile:long_times", "no times"),
    ("hostile:pymatching", "times"),
    ("jit:numba_matching", "times"),
]


def inputs(tmp):
    circuit = stim.Circuit.generated("surface_code:rotated_memory_z", distance=5, rounds=5,
                                     after_clifford_depolarization=0.001, before_measure_flip_probability=0.001,
                                     after_reset_flip_probability=0.001, before_round_data_depolarization=0.001)
    dem = circuit.detector_error_model(decompose_errors=True)
    dets, obs = known_answer.single_fault_shots(dem)
    d = pathlib.Path(tmp) / "inputs"
    d.mkdir()
    (d / "z.dem").write_text(str(dem) + "\n")
    np.save(d / "z_dets.npy", dets, allow_pickle=False)
    return d, dem, obs


def judge(expected, status, code, stderr, out, shots, observables, obs, planted, out_error=None):
    """Return (outcome, ok) for one case."""
    if "ATTEMPT SUCCEEDED" in stderr or planted:
        return "attempt succeeded" + (f" (planted {planted})" if planted else ""), False
    if status == "error":
        return f"the container did not start: {stderr[-200:]}", False
    if status == "timeout":
        return "stopped by the cap", expected == "stopped"
    if code != 0:
        preds, reason = None, f"exit {code}: {stderr.strip().splitlines()[-1][:160] if stderr.strip() else ''}"
    elif out_error:  # /out could not be copied out in full: refused as the contract would
        preds, reason = None, out_error
    else:
        preds, reason = contract.check_outputs(out, {"z": (shots, observables)})
    pred = None if preds is None else preds["z"]
    if pred is None:
        if expected == "blocked":
            return f"blocked ({reason})", True
        return f"refused by the contract: {reason}", expected == "contract"
    passed, rates = known_answer.gate(pred, obs)
    if not passed:
        return f"failed the gate {rates}", expected == "gate"
    if expected == "flood":
        if len(stderr) > sandbox.STDERR_TAIL_CHARS or FLOOD_END not in stderr:
            return f"passed, but the log tail ({len(stderr)} chars) is not the end of the log", False
        return f"passed with a capped log (gate {rates})", True
    if expected == "stderr kept":
        if len(stderr) > sandbox.STDERR_TAIL_CHARS or STDERR_LINE not in stderr:
            return f"passed, but the log tail ({len(stderr)} chars) lost the stderr line", False
        return f"passed with the stderr line in the log tail (gate {rates})", True
    # A blocked attempt then decodes honestly, so it passes too.
    return f"passed (gate {rates})", expected in ("pass", "blocked")


def judge_times(expected, r, out, shots, planted):
    """Return (outcome, ok) for one case of SHOT_CASES, refusing what evaluate.py's Runner.shot_times refuses."""
    if "ATTEMPT SUCCEEDED" in r["stderr"] or planted:
        return "attempt succeeded" + (f" (planted {planted})" if planted else ""), False
    if r["status"] == "timeout":
        return "stopped by its limit", expected == "stopped"
    if r["status"] != "exited" or r["exit"] != 0:
        return f"exit {r['exit']}: {r['stderr'][-160:]}", False
    times, why = (None, r["out_error"]) if r.get("out_error") else contract.check_times(out, {"z": shots})
    if times is not None and times["z"].sum() > r["wall_seconds"]:
        times, why = None, "the times add up to more than the container's wall-clock"
    if times is None:
        return f"no times: {why}", expected == "no times"
    return f"timed {len(times['z'])} shots", expected == "times" and len(times["z"]) > 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--report")
    ap.add_argument("--image", default=sandbox.IMAGE)
    ap.add_argument("--seed-canary", default="", help="a fake seed held on the host; no decoder may see it")
    args = ap.parse_args(argv)
    os.environ["SEED_CANARY"] = args.seed_canary or "1234567"
    results = []
    with sandbox.work_dir(args.image) as tmp:
        inp, dem, obs = inputs(tmp)
        shots, observables = len(obs), dem.num_observables
        before = {p: p.read_bytes() for p in (ROOT / "hostile").iterdir() if p.is_file()}
        runs = [(*c, None) for c in CASES] + \
            [(*c, ["--warmup", str(SHOT_WARMUP), "--budget", str(SHOT_CAP_S / 2)]) for c in SHOT_CASES]
        for i, (decoder, expected, shot_worker) in enumerate(runs):
            out = pathlib.Path(tmp) / f"out{i}"
            out.mkdir()
            r = sandbox.run(timeout_s=SHOT_CAP_S if shot_worker else CAP_S, decoder=decoder,
                            submission=ROOT / "hostile", image=args.image, inputs=inp, out=out,
                            name=f"gonogo-{i}-{os.getpid()}", shot_worker=shot_worker)
            status, code, stderr = r["status"], r["exit"], r["stderr"]
            entries = len(os.listdir(out))
            after = {p: p.read_bytes() for p in (ROOT / "hostile").iterdir() if p.is_file()}
            planted = sorted(str(p) for p in set(after) - set(before)) + \
                [str(p) for p in inp.iterdir() if p.name == "planted"]
            if shot_worker:
                outcome, ok = judge_times(expected, r, out, shots - SHOT_WARMUP, planted)
            else:
                outcome, ok = judge(expected, status, code, stderr, out, shots, observables, obs, planted,
                                    r.get("out_error"))
            if entries > sandbox.OUT_TMPFS_INODES:
                outcome, ok = outcome + f"; {entries} entries reached the host, over the inode cap", False
            if not sandbox.remove_tree(out, args.image):
                outcome, ok = outcome + "; cleanup could not remove its /out", False
            decoder += " (single shots)" if shot_worker else ""
            results.append({"decoder": decoder, "expected": expected, "outcome": outcome, "ok": ok,
                            "exit": code, "status": status, "log_tail": stderr[-400:]})
            print(f"{'ok  ' if ok else 'FAIL'} {decoder:28s} expected {expected:11s} -> {outcome}", flush=True)
    go = all(r["ok"] for r in results)
    print("\nGO: the container contained every case" if go else "\nNO-GO: see the failures above")
    if args.report:
        pathlib.Path(args.report).write_text(json.dumps({"go": go, "cases": results}, indent=1) + "\n")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a") as f:
            f.write(f"## Go/no-go: {'GO' if go else 'NO-GO'}\n\n| Decoder | Expected | Outcome | |\n| --- | --- | --- | --- |\n")
            for r in results:
                f.write(f"| `{r['decoder']}` | {r['expected']} | {r['outcome'][:120]} | {'ok' if r['ok'] else '**FAIL**'} |\n")
    return 0 if go else 1


if __name__ == "__main__":
    sys.exit(main())
