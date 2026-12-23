"""Compare two local draft decodes of the same shots: `cli/decoder.py bench` runs this in .venv.

    .venv/bin/python -P cli/paired.py --claimant <dir> --opponent <dir>

Each directory is one evaluator/evaluate.py task output: result.json, and under arrays/ the packed failure
mask of each basis. Prints one JSON document: each decoder's failures, rate and 95% Wilson interval, and the
paired wins, losses, exact test, relative reduction and discordance ratio, pooled and per basis. The
statistics are evaluator/stats.py's, except the interval of the relative reduction, which no rule uses.
"""

import argparse
import hashlib
import json
import math
import pathlib
import sys

import numpy as np

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "evaluator"))
import stats  # noqa: E402


def load(path):
    """(result.json, {task id: failure mask}) of a claimant-only draft run, each mask checked against its hash."""
    path = pathlib.Path(path)
    rec = json.loads((path / "result.json").read_text())
    masks = {}
    for tid, b in rec["decoders"]["claimant"]["bases"].items():
        packed = np.load(path / "arrays" / f"{tid}.fail-claimant.npy", allow_pickle=False)
        if hashlib.sha256(np.ascontiguousarray(packed).tobytes()).hexdigest() != b["mask_sha256"]:
            raise SystemExit(f"{path}: the failure mask of {tid} is not the one its result.json records")
        masks[tid] = np.unpackbits(packed, bitorder="little")[:b["shots"]].astype(bool)
    return rec, masks


def reduction_interval(wins, losses, claimant, opponent):
    """An approximate 95% interval of the relative reduction, from the log of the paired risk ratio, whose
    variance is (wins + losses) / (claimant failures x opponent failures). None when either
    never failed, or when no shot tells them apart, which would give an interval of no width."""
    if not claimant or not opponent or not wins + losses:
        return None
    ratio = claimant / opponent
    half = stats.Z95 * math.sqrt((wins + losses) / (claimant * opponent))
    return [1 - ratio * math.exp(half), 1 - ratio * math.exp(-half)]


def compare(c, o):
    """The paired figures of two failure masks over the same shots."""
    cf, of = int(c.sum()), int(o.sum())
    wins, losses = int((o & ~c).sum()), int((c & ~o).sum())

    def rate(f):
        return {"failures": f, "lfr": f / len(c), "wilson95": stats.wilson(f, len(c))}

    return {"shots": len(c), "claimant": rate(cf), "opponent": rate(of), "wins": wins, "losses": losses,
            "both_fail": int((c & o).sum()), "p_value": stats.mcnemar_one_sided(wins, losses),
            "reduction": stats.relative_reduction(cf, of), "reduction_ci95": reduction_interval(wins, losses, cf, of),
            "discordance_ratio": (wins + losses) / of if of else None}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--claimant", required=True)
    ap.add_argument("--opponent", required=True)
    args = ap.parse_args(argv)
    (crec, c), (orec, o) = load(args.claimant), load(args.opponent)
    if crec["arrays"] != orec["arrays"] or not c or set(c) != set(o):
        raise SystemExit("the two runs did not decode the same shots")
    tids = sorted(c)
    print(json.dumps({"pooled": compare(*(np.concatenate([m[t] for t in tids]) for m in (c, o))),
                      "bases": {t.split("-")[-2].upper(): compare(c[t], o[t]) for t in tids}}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
