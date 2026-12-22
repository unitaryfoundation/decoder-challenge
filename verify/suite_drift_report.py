"""Write the weekly suite and schema drift report.

    python3 verify/suite_drift_report.py [--root .] [--built built-MANIFEST.json]
        [--build-result success] [--run-url URL] [--out report.md]

Run by suite.yml on its weekly schedule, after the suite has been rebuilt from
the pinned qLDPC Code Challenge commit. It lists:

- every field of the built manifest that differs from suite/tasks/MANIFEST.json,
  or a build that failed or left no manifest to compare (each task's
  emlint_provisional is compared only when both manifests name the same emlint
  version, as in suite/build.py);
- every vendored schema whose SHA-256 differs from schemas/PINS.json, every
  pinned schema that is missing, and every schema without a pin.

suite.yml opens or updates one issue with the report; nothing here changes a
pin or opens a pull request. Exit 0 if nothing drifted, 1 if something did,
2 if the report could not be written (for example, suite/tasks/MANIFEST.json is
missing or is not a JSON object). Standard library only.
"""

import argparse
import hashlib
import json
import pathlib
import sys

def _short(v):
    s = json.dumps(v, sort_keys=True)
    return s if len(s) <= 120 else s[:117] + "..."


def suite_drift(built, pinned):
    """Every difference between the built and the pinned manifest, one line each."""
    if not isinstance(built, dict):
        return [f"- the built manifest is not a JSON object: `{_short(built)}`"]
    if not isinstance(pinned, dict):
        raise ValueError("suite/tasks/MANIFEST.json is not a JSON object")
    out = []
    for key in sorted((set(built) | set(pinned)) - {"tasks"}):
        if built.get(key) != pinned.get(key):
            out.append(f"- `{key}`: built `{_short(built.get(key))}`, pinned `{_short(pinned.get(key))}`")
    skip = {"emlint_provisional"} if built.get("emlint") != pinned.get("emlint") else set()
    bt, pt = built.get("tasks") or {}, pinned.get("tasks") or {}
    if not isinstance(pt, dict) or not all(isinstance(v, dict) for v in pt.values()):
        raise ValueError("`tasks` in suite/tasks/MANIFEST.json is not an object of objects")
    if not isinstance(bt, dict):
        return out + [f"- `tasks`: built `{_short(bt)}` is not a JSON object"]
    for tid in sorted(set(bt) | set(pt)):
        if tid not in bt:
            out.append(f"- `{tid}`: pinned but not built")
            continue
        if tid not in pt:
            out.append(f"- `{tid}`: built but not pinned")
            continue
        if not isinstance(bt[tid], dict):
            out.append(f"- `{tid}`: built `{_short(bt[tid])}` is not a JSON object")
            continue
        for k in sorted((set(bt[tid]) | set(pt[tid])) - skip):
            if bt[tid].get(k) != pt[tid].get(k):
                out.append(f"- `{tid}` `{k}`: built `{_short(bt[tid].get(k))}`, "
                           f"pinned `{_short(pt[tid].get(k))}`")
    return out


def schema_drift(schemas):
    """Every vendored schema that does not match schemas/PINS.json, one line each."""
    pins_path = schemas / "PINS.json"
    try:
        pins = json.loads(pins_path.read_text())
    except (OSError, ValueError) as e:
        return [f"- `schemas/PINS.json` could not be read: {e}"]
    if not isinstance(pins, dict):
        return [f"- `schemas/PINS.json` is not a JSON object: `{_short(pins)}`"]
    out = []
    for name, want in sorted(pins.items()):
        p = schemas / name
        if not p.is_file():
            out.append(f"- `schemas/{name}`: pinned but missing")
        elif hashlib.sha256(p.read_bytes()).hexdigest() != want:
            out.append(f"- `schemas/{name}`: SHA-256 `{hashlib.sha256(p.read_bytes()).hexdigest()[:12]}` "
                       f"does not match its pin `{str(want)[:12]}`")
    for p in sorted(schemas.glob("*.json")):
        if p.name != "PINS.json" and p.name not in pins:
            out.append(f"- `schemas/{p.name}`: not pinned in `schemas/PINS.json`")
    return out


def report(root, built_path, build_result, run_url=None):
    """The report's text, or None if nothing drifted."""
    suite = []
    loaded = False
    if built_path is not None and built_path.is_file():
        try:
            built, loaded = json.loads(built_path.read_text()), True
        except ValueError as e:
            suite.append(f"- the built manifest could not be read: {e}")
    if loaded:
        pinned_path = root / "suite" / "tasks" / "MANIFEST.json"
        try:
            pinned = json.loads(pinned_path.read_text())
        except (OSError, ValueError) as e:
            raise ValueError(f"suite/tasks/MANIFEST.json could not be read: {e}") from e
        suite += suite_drift(built, pinned)
    elif not suite:
        suite.append("- the build left no manifest to compare")
    if build_result != "success" and not suite:
        suite.append(f"- the build finished with result `{build_result}` but its manifest matches; "
                     "read the run log")
    elif build_result != "success":
        suite.insert(0, f"- the build finished with result `{build_result}`")
    schemas = schema_drift(root / "schemas")
    if not suite and not schemas:
        return None
    parts = []
    if suite:
        parts.append(f"## Suite\n\nThe suite rebuilt from the pinned commit differs from "
                     f"`suite/tasks/MANIFEST.json`:\n\n" + "\n".join(suite))
    if schemas:
        parts.append("## Schemas\n\nThe vendored schemas differ from `schemas/PINS.json`:\n\n" + "\n".join(schemas))
    tail = ("Each entry needs a decision: find what changed (upstream, the runner, a dependency or the "
            "tree) and fix it, or re-pin in a pull request whose manifest diff a maintainer reads before merging it.")
    if run_url:
        tail += f"\n\nRun: {run_url}"
    return "\n\n".join(parts) + "\n\n" + tail + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", default=".")
    ap.add_argument("--built", help="the manifest suite/build.py wrote with --write-built")
    ap.add_argument("--build-result", default="success", help="the build job's result")
    ap.add_argument("--run-url")
    ap.add_argument("--out")
    args = ap.parse_args(argv)
    try:
        text = report(pathlib.Path(args.root), pathlib.Path(args.built) if args.built else None,
                      args.build_result, args.run_url)
        if text and args.out:
            pathlib.Path(args.out).write_text(text)
    except Exception as e:  # any error is exit 2, never 1: suite.yml reads 1 as drift
        print(f"::error::the drift report could not be written ({type(e).__name__}: {e})")
        return 2
    print(text or "no suite or schema drift")
    return 1 if text else 0


if __name__ == "__main__":
    sys.exit(main())
