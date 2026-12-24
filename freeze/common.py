"""Helpers shared by the freeze measurements (timing.py, d1.py, plan.py).

Nothing the freeze scripts produce is official. Every receipt is labelled
draft; it feeds the parameters frozen into suite.json, and the frozen values
are published with the receipts that produced them.

Seeds: each script has its own seed range, apart from every other script's
and from the official evaluator's, which draws fresh seeds inside its own job
and never uses a fixed range. Within a range, a task gets 10^7 consecutive
seeds, one per chunk, so no two tasks or bases share a shot set.
"""

import hashlib
import json
import os
import pathlib
import platform
import subprocess
import sys
from importlib.metadata import version

ROOT = pathlib.Path(__file__).resolve().parent.parent
TASKS = ROOT / "suite" / "tasks"
sys.path.insert(0, str(ROOT / "baselines"))
sys.path.insert(0, str(ROOT / "suite"))

# "tune2" is the extended Relay-BP tuning (measure/tune-2): fresh shots, apart from tune-1's "tune" range.
# "cluster" is for the measurements run on a cluster (issue #3), or on Actions in their place.
# "v02_scout" is for the candidate codes of v0.2 (freeze/scout.py), and "v02_tune" for tuning Relay-BP on the
# ranked ones among them, and confirming the picks (freeze/scout_ranked.json).
SEED_RANGES = {"timing": 8_100_000_000, "pilot": 7_100_000_000, "main": 7_200_000_000, "tune": 7_300_000_000,
               "tune2": 7_400_000_000, "cluster": 7_500_000_000, "v02_scout": 7_600_000_000,
               "v02_tune": 7_700_000_000}
PACKAGES = ("stim", "sinter", "ldpc", "pymatching", "beliefmatching", "numpy", "scipy", "relay-bp")


def suite():
    return json.loads((ROOT / "suite" / "suite.json").read_text())


def task_pair(name):
    """The X and Z tasks of `<track>.<code>`, e.g. qldpc-memory.72-12-6."""
    tasks = [t for t in suite()["tasks"] if t["id"].rsplit("-", 2)[0] == name]
    if sorted(t["basis"] for t in tasks) != ["X", "Z"]:
        raise SystemExit(f"{name}: expected an X and a Z task, found {[t['id'] for t in tasks]}")
    return sorted(tasks, key=lambda t: t["basis"])


def ranked_task_names():
    """Scored and reference tasks without their basis, in suite order."""
    seen = []
    for t in suite()["tasks"]:
        name = t["id"].rsplit("-", 2)[0]
        if t["role"] in ("scored", "reference") and name not in seen:
            seen.append(name)
    return seen


def baselines_for(track):
    return [k for k, b in suite()["baselines"].items() if track in b["tracks"]]


def seed_for(phase, task_id, chunk):
    h = int(hashlib.sha256(task_id.encode()).hexdigest()[:8], 16)
    return SEED_RANGES[phase] + h * 10_000_000 + chunk


def sha_array(a):
    import numpy as np
    return hashlib.sha256(np.ascontiguousarray(a).tobytes()).hexdigest()


def cpu_model():
    try:
        for line in pathlib.Path("/proc/cpuinfo").read_text().splitlines():
            if line.startswith("model name"):
                return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return platform.processor() or platform.machine()


def environment():
    def git(*a):
        r = subprocess.run(["git", "-C", str(ROOT), *a], capture_output=True, text=True)
        return r.stdout.strip() if r.returncode == 0 else None
    return {
        "label": "draft",
        "code_commit": git("rev-parse", "HEAD"),
        "code_dirty": bool(git("status", "--porcelain", "--untracked-files=no")),
        "python": platform.python_version(),
        "machine": platform.machine(),
        "cpu_model": cpu_model(),
        "cpus": os.cpu_count(),
        "runner_image": {k: os.environ.get(k) for k in ("ImageOS", "ImageVersion", "RUNNER_OS")},
        "packages": {p: version(p) for p in PACKAGES},
        "manifest_sha256": hashlib.sha256((TASKS / "MANIFEST.json").read_bytes()).hexdigest(),
    }
