"""Write each pinned baseline as an ordinary submission, so it goes through the full path.

    python freeze/make_baselines.py --revision COMMIT [--authors @a @b]

Each baseline in suite.json becomes submissions/baseline-<name>/ with a
self-contained decoder.py (baselines/baselines.py with its settings as pinned
in suite.json, and no sweep variants) and a submission.json marked
`"baseline": true`. It then goes through the same pull request, preflight,
official run and board as any other entry. Run once, at freeze, after
max_iter is pinned; submissions are immutable afterwards.
"""

import argparse
import hashlib
import json
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parent.parent


def decoder_source(attr, max_iter):
    src = (ROOT / "baselines" / "baselines.py").read_text()
    src = src.split("\n# Variants for the freeze measurements")[0].rstrip() + "\n"
    src, n = re.subn(r"max_iter=\d+, schedule=\"serial\"\)", f"max_iter={max_iter}, schedule=\"serial\")", src)
    if n != 1:
        raise SystemExit("could not pin max_iter in baselines.py")
    return src + f"\n# The entry point named in submission.json.\ndecoder = {attr}\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--revision", required=True, help="the commit whose baselines.py this copies")
    ap.add_argument("--authors", nargs="+", default=["@MathysRennela", "@vprusso"])
    ap.add_argument("--only", nargs="+", help="write only these baseline names from suite.json")
    args = ap.parse_args(argv)
    suite = json.loads((ROOT / "suite" / "suite.json").read_text())
    max_iter = suite["max_iter"]
    if not isinstance(max_iter, int):
        raise SystemExit("suite.json has no pinned max_iter yet")
    version = suite["version"].split("-")[0]
    selected = suite["baselines"]
    if args.only:
        unknown = sorted(set(args.only) - set(selected))
        if unknown:
            raise SystemExit(f"unknown baseline(s): {unknown}")
        selected = {k: selected[k] for k in args.only}
    for name, b in selected.items():
        attr = b["module"].split(":", 1)[1]
        tasks = []
        for t in suite["tasks"]:
            task = t["id"].rsplit("-", 2)[0]
            if t["role"] in ("scored", "reference") and t["track"] in b["tracks"] and f"{task}@{version}" not in tasks:
                tasks.append(f"{task}@{version}")
        d = ROOT / "submissions" / f"baseline-{name}"
        d.mkdir(parents=True, exist_ok=True)
        src = decoder_source(attr, max_iter)
        (d / "decoder.py").write_text(src)
        sub = {
            "schema_version": "0.1",
            "challenge_id": "qec.decoder",
            "challenge_version": version,
            "track_id": b["tracks"][0] if len(b["tracks"]) == 1 else "all",
            "task_ids": tasks,
            "submission_id": f"baseline-{name}",
            "authors": args.authors,
            "baseline": True,
            "decoder": "decoder:decoder",
            "training_regime": "general",
            "description": f"Pinned baseline: {b['settings']}" + ("" if "pymatching" in name or "belief" in name
                                                                  else f", max_iter {max_iter}") + ".",
            "artifact": {"kind": "python-module", "path": "decoder.py",
                         "sha256": hashlib.sha256(src.encode()).hexdigest()},
            "provenance": {"source_repository": "https://github.com/unitaryfoundation/decoder-challenge",
                           "source_revision": args.revision},
        }
        (d / "submission.json").write_text(json.dumps(sub, indent=1) + "\n")
        print(d.relative_to(ROOT), len(tasks), "tasks")


if __name__ == "__main__":
    main()
