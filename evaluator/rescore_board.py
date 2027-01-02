"""Re-score every result on the board from its archived arrays, and report what no longer matches.

    python evaluator/rescore_board.py --json rescore.json --report rescore.md [--root .] [--run-url URL]

Run weekly by .github/workflows/rescore.yml. For every run in board/results/*.json (a record's first
run, and any fresh-seed-pair run after it), and for its board/extras/<id>.json, it downloads the archive
the record links, checks its SHA-256 before opening it, and runs `evaluate.py rescore`, which
recounts every failure from the archived arrays and compares the envelope field by field. No decoder runs and nothing is sampled.

It needs the built suite, as `evaluate.py rescore` does. It never changes the board: --json holds the
outcome of every result, which the site build shows, and --report the text of the issue the workflow
opens, written only if a result failed. A result with no archive counts as failed, since nobody can
re-score it.

Exit 0 if every result re-scored to its published envelope, 1 if any did not, 2 on any other error.
"""

import argparse
import concurrent.futures
import datetime
import hashlib
import json
import pathlib
import subprocess
import sys
import tempfile
import time
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
# Every archive is an asset of a release of this repository (official.yml, publish).
RELEASES = "https://github.com/unitaryfoundation/decoder-challenge/releases/download/"
MAX_BYTES = 500 * 2**20
TRIES = 3


def runs_of(record):
    """The runs a board record holds, in the order `evaluate.py rescore --run N` numbers them."""
    return [record, *(record.get("fresh_seed_pair_runs") or [])]


def download(url, dest, wait=10):
    """Save ``url`` to ``dest`` and return its SHA-256. A failed read is tried again, TRIES times in all."""
    for attempt in range(TRIES):
        try:
            h, size = hashlib.sha256(), 0
            with urllib.request.urlopen(url, timeout=60) as r, open(dest, "wb") as fh:
                while block := r.read(1 << 20):
                    size += len(block)
                    if size > MAX_BYTES:
                        raise ValueError(f"the archive is larger than {MAX_BYTES} bytes")
                    h.update(block)
                    fh.write(block)
            return h.hexdigest()
        except OSError:
            if attempt == TRIES - 1:
                raise
            time.sleep(wait * (attempt + 1))


def rescore(archive, record_path, n):
    """The problems `evaluate.py rescore` finds, in a process of its own so that a crash is one more problem."""
    p = subprocess.run([sys.executable, str(ROOT / "evaluator" / "evaluate.py"), "rescore", "--archive", str(archive),
                        "--envelope", str(record_path), "--run", str(n)], capture_output=True, text=True)
    try:
        problems = json.loads(p.stdout)["problems"]
    except (ValueError, KeyError, TypeError):
        last = (p.stderr.strip().splitlines() or ["no output"])[-1]
        return [f"the re-score stopped with exit code {p.returncode}: {last}"]
    return problems or ([] if p.returncode == 0 else [f"the re-score exited {p.returncode} and named no problem"])


def check_run(record_path, run, n):
    """Every problem with one run of a board record."""
    link = run.get("arrays_archive") or {}
    url, want = link.get("url"), link.get("sha256")
    if not url or not want:
        return ["the result links no archive, so it cannot be re-scored"]
    if not url.startswith(RELEASES):
        return ["the archive is not a release asset of this repository"]
    with tempfile.TemporaryDirectory() as tmp:
        archive = pathlib.Path(tmp) / "arrays.tar.gz"
        try:
            got = download(url, archive)
        except (OSError, ValueError) as e:
            return [f"the archive could not be downloaded: {e}"]
        if got != want:  # never opened: these are not the bytes the official run published
            return [f"the archive's SHA-256 is {got}, and the result records {want}"]
        return rescore(archive, record_path, n)


def check_record(path):
    """One result's outcome. The envelope hashes tie it to the runs it was computed for."""
    runs = runs_of(json.loads(path.read_text()))
    problems = []
    for n, run in enumerate(runs):
        where = f"fresh-seed-pair run {n}: " if n else ""
        problems += [where + p for p in check_run(path, run, n)]
    extras = path.parent.parent / "extras" / path.name  # published after the result, with an archive of its own
    if extras.exists():
        problems += ["held-out codes and reported-only tasks: " + p
                     for p in check_run(extras, json.loads(extras.read_text()), 0)]
    return {"passed": not problems, "problems": problems,
            "envelopes": [(r.get("envelope") or {}).get("envelope_sha256") for r in runs]}


def report(results, run_url=None):
    """The issue's text, or None if every result passed. The last line lists the failed results, so the
    workflow can tell a new failure from one the open issue already names."""
    failed = {sid: r["problems"] for sid, r in results.items() if not r["passed"]}
    if not failed:
        return None
    lines = [f"{len(failed)} of the {len(results)} results on the board could not be re-scored from their archived "
             "arrays to the envelope they were published with (RULES.md, \"Seeds\").", ""]
    for sid, problems in failed.items():
        lines.append(f"- `{sid}`")
        lines += ["  - `" + " ".join(p.replace("`", "'").split())[:500] + "`" for p in problems]
    lines += ["", "Find out whether the archive, the record in `board/results/` or the evaluator changed. An evaluator or "
              "suite change that alters how an old result is judged shows up here too. Nothing was changed on the board."]
    if run_url:
        lines += ["", f"Run: {run_url}"]
    return "\n".join([*lines, "", f"<!-- rescore: {','.join(failed)} -->"]) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", default=str(ROOT), help="the tree whose board/results/ is re-scored")
    ap.add_argument("--json", required=True)
    ap.add_argument("--report", required=True)
    ap.add_argument("--run-url")
    args = ap.parse_args(argv)
    try:
        paths = sorted((pathlib.Path(args.root) / "board" / "results").glob("*.json"))
        if not paths:
            raise ValueError("board/results/ holds no result")
        with concurrent.futures.ThreadPoolExecutor(4) as pool:
            results = dict(zip([p.stem for p in paths], pool.map(check_record, paths)))
        now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")
        pathlib.Path(args.json).write_text(
            json.dumps({"date": now, "run_url": args.run_url, "results": results}, indent=1) + "\n")
        text = report(results, args.run_url)
        if text:
            pathlib.Path(args.report).write_text(text)
    except Exception as e:  # any error is exit 2, never 1: rescore.yml reads 1 as a failed result
        print(f"::error::the board could not be re-scored ({type(e).__name__}: {e})")
        return 2
    print(text or f"all {len(results)} results re-score to their published envelopes")
    return 1 if text else 0


if __name__ == "__main__":
    sys.exit(main())
