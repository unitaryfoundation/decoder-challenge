"""Write each pinned baseline as an ordinary submission, so it goes through the full path.

    python freeze/make_baselines.py --revision COMMIT [--authors @a @b]
    python freeze/make_baselines.py --revision COMMIT --relay SETTING --tasks TASK [TASK ...]

Each baseline in suite.json becomes submissions/baseline-<name>/ with a
self-contained decoder.py (baselines/baselines.py with its settings as pinned
in suite.json, and no sweep variants) and a submission.json marked
`"baseline": true`. It then goes through the same pull request, preflight,
official run and board as any other entry. Run once, at freeze, after
max_iter is pinned; submissions are immutable afterwards.

The second form writes one Relay-BP setting that suite.json does not pin, for the
ranked tasks it names, as submissions/baseline-<setting>/ (issue #241). SETTING is a
Relay-BP decoder of baselines.py, such as relay_nconv5, or a name of the tuning grid,
such as relay_n1_g035_sf (sweep.tune_name). It chooses nothing: which setting holds
which record is decided from the measurements.

Standard library only, baselines.py read as text: evaluator/official.py's prepare job
calls decoder_source without the pinned environment.
"""

import argparse
import hashlib
import json
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "evaluator"))
import categories  # noqa: E402

RELAY_NAME = re.compile(r"relay_n([1-9]\d*)_g(\d{3})_(bb|sf)(?:_l([1-9]\d*))?(?:_i([1-9]\d*))?")


def relay_call(attr):
    """The relay(...) call that builds the Relay-BP setting `attr`: its line in baselines.py, or what its
    tuning name says (sweep.tune_name)."""
    line = re.search(rf"^{re.escape(attr)} = (relay\(.*\))$", (ROOT / "baselines" / "baselines.py").read_text(), re.M)
    if line:
        return line[1]
    m = RELAY_NAME.fullmatch(attr)
    if not m:
        raise SystemExit(f"{attr}: neither a Relay-BP decoder of baselines/baselines.py nor a tuning name such as "
                         "relay_n1_g035_sf")
    nconv, gamma0, interval, legs, iters = m.groups()
    source = {"bb": "RELAY", "sf": "RELAY_SURFACE"}[interval]  # as baselines.RELAY_INTERVALS
    return (f"relay(stop_nconv={nconv}, gamma0={int(gamma0) / 100}, "
            f"gamma_dist_interval={source}[\"gamma_dist_interval\"]"
            + (f", num_sets={legs}" if legs else "") + (f", set_max_iter={iters}" if iters else "") + ")")


def decoder_source(attr, max_iter):
    src = (ROOT / "baselines" / "baselines.py").read_text()
    src = src.split("\n# Variants for the freeze measurements")[0].rstrip() + "\n"
    src, n = re.subn(r"max_iter=\d+, schedule=\"serial\"\)", f"max_iter={max_iter}, schedule=\"serial\")", src)
    if n != 1:
        raise SystemExit("could not pin max_iter in baselines.py")
    if not re.search(rf"^{re.escape(attr)} = ", src, re.M):  # a Relay-BP setting defined after the cut, or nowhere
        src += f"\n\n{attr} = {relay_call(attr)}\n"
    return src + f"\n# The entry point named in submission.json.\ndecoder = {attr}\n"


def write_entry(name, attr, tasks, track, description, suite, args):
    version = suite["version"].split("-")[0]
    d = ROOT / "submissions" / f"baseline-{name}"
    d.mkdir(parents=True, exist_ok=True)
    src = decoder_source(attr, suite["max_iter"])
    (d / "decoder.py").write_text(src)
    sub = {
        "schema_version": "0.1",
        "challenge_id": "qec.decoder",
        "challenge_version": version,
        "track_id": track,
        "task_ids": [f"{t}@{version}" for t in tasks],
        "submission_id": f"baseline-{name}",
        "authors": args.authors,
        "baseline": True,
        "decoder": "decoder:decoder",
        "training_regime": "general",
        "description": f"Pinned baseline: {description}.",
        "artifact": {"kind": "python-module", "path": "decoder.py",
                     "sha256": hashlib.sha256(src.encode()).hexdigest()},
        "provenance": {"source_repository": "https://github.com/unitaryfoundation/decoder-challenge",
                       "source_revision": args.revision},
    }
    (d / "submission.json").write_text(json.dumps(sub, indent=1) + "\n")
    print(d.relative_to(ROOT), len(tasks), "tasks")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--revision", required=True, help="the commit whose baselines.py this copies")
    ap.add_argument("--authors", nargs="+", default=["@MathysRennela", "@vprusso"])
    which = ap.add_mutually_exclusive_group()
    which.add_argument("--only", nargs="+", help="write only these baseline names from suite.json")
    which.add_argument("--relay", metavar="SETTING", help="write this Relay-BP setting instead, for --tasks")
    ap.add_argument("--tasks", nargs="+", help="with --relay: the ranked names it enters, <track>.<code>[.1x]")
    args = ap.parse_args(argv)
    if bool(args.relay) != bool(args.tasks):
        ap.error("--relay and --tasks go together")
    suite = json.loads((ROOT / "suite" / "suite.json").read_text())
    max_iter = suite["max_iter"]
    if not isinstance(max_iter, int):
        raise SystemExit("suite.json has no pinned max_iter yet")
    if args.relay:
        unknown = sorted(set(args.tasks) - set(categories.ranked(suite)))
        if unknown:
            raise SystemExit(f"not ranked in suite {suite['version']}: {unknown}")
        name, tasks = args.relay.replace("_", "-"), list(dict.fromkeys(args.tasks))
        if (ROOT / "submissions" / f"baseline-{name}").exists():
            raise SystemExit(f"submissions/baseline-{name}/ exists already, and a merged entry never changes")
        tracks = {t.split(".", 1)[0] for t in tasks}
        write_entry(name, args.relay, tasks, tracks.pop() if len(tracks) == 1 else "all",
                    f"Relay-BP, {args.relay} = {relay_call(args.relay)}", suite, args)
        return
    selected = suite["baselines"]
    if args.only:
        unknown = sorted(set(args.only) - set(selected))
        if unknown:
            raise SystemExit(f"unknown baseline(s): {unknown}")
        selected = {k: selected[k] for k in args.only}
    for name, b in selected.items():
        tasks = []
        for t in suite["tasks"]:
            task = t["id"].rsplit("-", 2)[0]
            if t["role"] in ("scored", "reference") and t["track"] in b["tracks"] and task not in tasks:
                tasks.append(task)
        settings = b["settings"] + ("" if "matching" in name or name == "relaybp" else f", max_iter {max_iter}")
        write_entry(name, b["module"].split(":", 1)[1], tasks, b["tracks"][0] if len(b["tracks"]) == 1 else "all",
                    settings, suite, args)


if __name__ == "__main__":
    main()
