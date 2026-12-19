"""The hardened container that runs one submission on one batch of shots.

Every limit issue-free decoders never need, and hostile ones would use:

- --network=none: no network at all;
- --read-only root, with a small tmpfs at /tmp; /submission and /inputs are
  mounted read-only, /out is the only writable mount;
- --user 65534:65534: the unprivileged "nobody" user, never root;
- --cap-drop=ALL and no-new-privileges: no capabilities, no setuid escalation;
- --cpus, --memory (no swap), --pids-limit: CPU, memory and process limits;
- --ulimit fsize: no file larger than the cap, so /out cannot be flooded;
- a separate PID namespace (Docker's default), so the evaluator's processes,
  their command lines and environments are invisible inside.

Nothing secret is ever passed in: no seed, no observables, no token.
"""

import pathlib
import subprocess

IMAGE = "decoder-challenge-worker:gonogo"


def docker_command(*, decoder, submission, inputs, out, name, memory_mb=2048, cpus=1, pids=64,
                   fsize_bytes=64 * 1024 * 1024, image=IMAGE):
    submission, inputs, out = (pathlib.Path(p).resolve() for p in (submission, inputs, out))
    return ["docker", "run", "--rm", "--name", name,
            "--network=none", "--read-only", "--tmpfs", "/tmp:rw,size=64m,mode=1777",
            "--user", "65534:65534", "--cap-drop=ALL", "--security-opt=no-new-privileges",
            f"--cpus={cpus}", f"--memory={memory_mb}m", f"--memory-swap={memory_mb}m", f"--pids-limit={pids}",
            "--ulimit", f"fsize={fsize_bytes}:{fsize_bytes}",
            "-v", f"{submission}:/submission:ro", "-v", f"{inputs}:/inputs:ro", "-v", f"{out}:/out:rw",
            image, "python", "/runner/worker.py", "--decoder", decoder]


def run(*, timeout_s, **kw):
    """Run the container under a hard wall-clock cap. Returns (status, exit code, stderr)."""
    cmd = docker_command(**kw)
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout_s)
        return ("exited", p.returncode, p.stderr)
    except subprocess.TimeoutExpired as e:
        subprocess.run(["docker", "kill", kw["name"]], capture_output=True)
        return ("timeout", None, (e.stderr or b"").decode(errors="replace") if isinstance(e.stderr, bytes)
                else (e.stderr or ""))
