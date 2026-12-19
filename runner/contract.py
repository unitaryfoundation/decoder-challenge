"""The evaluator's checks on what a worker leaves in /out. Nothing there is trusted.

For each basis b the evaluator gave inputs for, {b}_pred.npy must be a uint8
array of shape (shots, ceil(observables / 8)), bit-packed little-endian along
the last axis with every padding bit zero, loaded with allow_pickle=False.
meta.json, if present, must be a small JSON object of finite numbers. /out
may hold nothing else and must stay under a size cap.
"""

import json
import math
import pathlib

import numpy as np

OUT_CAP_BYTES = 64 * 1024 * 1024


def _array(path, shots, observables):
    try:
        pred = np.load(path, allow_pickle=False)
    except Exception as e:
        return None, f"{path.name} is not a plain array: {type(e).__name__}"
    width = (observables + 7) // 8
    if pred.dtype != np.uint8 or pred.shape != (shots, width):
        return None, f"{path.name} must be uint8 of shape {(shots, width)}, got {pred.dtype} {pred.shape}"
    bits = np.unpackbits(pred, axis=1, bitorder="little")
    if bits[:, observables:].any():
        return None, f"{path.name}: padding bits beyond the last observable are set"
    return bits[:, :observables].astype(bool), None


def read_meta(out):
    """The worker's meta.json as a dict of finite numbers, or {} if it is missing or malformed."""
    path = pathlib.Path(out) / "meta.json"
    try:
        meta = json.loads(path.read_text(), parse_constant=lambda c: float("nan"))
    except Exception:
        return {}
    if not isinstance(meta, dict):
        return {}
    return {k: float(v) for k, v in meta.items()
            if isinstance(k, str) and isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)}


def check_outputs(out, expected):
    """expected: {basis: (shots, observables)}.

    Returns ({basis: (shots, observables) bool array}, None) or (None, reason).
    """
    out = pathlib.Path(out)
    names = {p.name for p in out.iterdir()}
    allowed = {f"{b}_pred.npy" for b in expected} | {"meta.json"}
    if names - allowed:
        return None, f"unexpected files in /out: {sorted(names - allowed)}"
    total = sum(p.stat().st_size for p in out.iterdir() if p.is_file())
    if total > OUT_CAP_BYTES:
        return None, f"/out holds {total} bytes, over the {OUT_CAP_BYTES}-byte cap"
    if "meta.json" in names:
        try:
            meta = json.loads((out / "meta.json").read_text(), parse_constant=lambda c: float("nan"))
        except Exception:
            return None, "meta.json is not JSON"
        if not isinstance(meta, dict) or not all(isinstance(v, (int, float)) and not isinstance(v, bool)
                                                 and math.isfinite(v) for v in meta.values()):
            return None, "meta.json must be an object of finite numbers"
    preds = {}
    for b, (shots, observables) in expected.items():
        if f"{b}_pred.npy" not in names:
            return None, f"no {b}_pred.npy"
        pred, reason = _array(out / f"{b}_pred.npy", shots, observables)
        if pred is None:
            return None, reason
        preds[b] = pred
    return preds, None
