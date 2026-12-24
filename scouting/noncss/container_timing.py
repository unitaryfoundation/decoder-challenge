"""Time decoders on a candidate in the worker container, as freeze/timing.py does. Needs Docker and the worker image.

python container_timing.py MODEL_DIR OUT.jsonl IMAGE NAME P DECODER SHOTS [CHUNK]

NAME is a task without its basis and rate, such as noncss-memory.108-12-6. One container with one CPU decodes SHOTS shots
in each basis, as in an official run. Appends one JSON line: wall-clock, the worker's own compile and decode times, and
failures. CPU time is read from the container's cgroup, so it holds on a busy machine too. CHUNK picks other shots, in the v02_scout seed range. The load average is recorded."""
import glob
import json
import os
import pathlib
import subprocess
import sys
import threading

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "freeze"))
import timing  # noqa: E402  (puts runner/ on the path)
import common  # noqa: E402
import sandbox  # noqa: E402



def watch(name, seen, stop):
    """Keep the CPU seconds the container has used, from its cgroup, until it is gone."""
    path = None
    while not stop.wait(0.25):
        if path is None:
            cid = subprocess.run(["docker", "inspect", "-f", "{{.Id}}", name], capture_output=True, text=True).stdout.strip()
            path = next(iter(glob.glob(f"/sys/fs/cgroup/system.slice/docker-{cid}.scope/cpu.stat") if cid else []), None)
            continue
        try:
            seen.append(int(pathlib.Path(path).read_text().split()[1]) / 1e6)
        except (OSError, IndexError):
            return


if __name__ == "__main__":
    folder, out, image, name, p, decoder, shots = sys.argv[1:8]
    chunk = int(sys.argv[8]) if len(sys.argv) > 8 else 0
    common.TASKS = pathlib.Path(folder).resolve()
    seeds = common.seed_for
    common.seed_for = lambda phase, task, c: seeds("v02_scout", task, chunk)
    tasks = [{"id": f"{name}-{b.lower()}-p{p}", "basis": b} for b in "XZ"]
    before = os.getloadavg()[0]
    cpu, stop = [], threading.Event()
    threading.Thread(target=watch, args=(f"timing-noncss-{chunk}-{os.getpid()}", cpu, stop), daemon=True).start()
    with sandbox.work_dir(image) as wd:
        rec = timing.run_once(tasks, decoder, int(shots), image, wd, f"noncss-{chunk}", 1500)
    stop.set()
    rec = {"task": name, "p": float(p), "decoder": decoder, "chunk": chunk, "load": [before, os.getloadavg()[0]],
           "cpu": common.cpu_model(), "image": image, "cpu_seconds": max(cpu, default=None), **rec}
    with open(out, "a") as f:
        f.write(json.dumps(rec) + "\n")
    print(json.dumps({k: rec.get(k) for k in ("task", "p", "decoder", "shots_per_basis", "status", "wall_seconds", "cpu_seconds", "failures", "load", "self_reported", "stderr_tail")}))
