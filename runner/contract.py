"""The evaluator's checks on what a worker leaves in /out. Nothing there is trusted.

pred.npy must be a uint8 array of shape (shots, ceil(observables / 8)),
bit-packed little-endian along the last axis with every padding bit zero,
loaded with allow_pickle=False. meta.json must be a small JSON object of
finite numbers. /out may hold nothing else and must stay under a size cap.
"""

import json
import math
import pathlib

import numpy as np

OUT_CAP_BYTES = 16 * 1024 * 1024
ALLOWED = {"pred.npy", "meta.json"}


def check_output(out, shots, observables):
    """Return (predictions as a (shots, observables) bool array, None) or (None, reason)."""
    out = pathlib.Path(out)
    names = {p.name for p in out.iterdir()}
    if names - ALLOWED:
        return None, f"unexpected files in /out: {sorted(names - ALLOWED)}"
    total = sum(p.stat().st_size for p in out.iterdir() if p.is_file())
    if total > OUT_CAP_BYTES:
        return None, f"/out holds {total} bytes, over the {OUT_CAP_BYTES}-byte cap"
    if "pred.npy" not in names:
        return None, "no pred.npy"
    try:
        pred = np.load(out / "pred.npy", allow_pickle=False)
    except Exception as e:
        return None, f"pred.npy is not a plain array: {type(e).__name__}"
    width = (observables + 7) // 8
    if pred.dtype != np.uint8 or pred.shape != (shots, width):
        return None, f"pred.npy must be uint8 of shape {(shots, width)}, got {pred.dtype} {pred.shape}"
    bits = np.unpackbits(pred, axis=1, bitorder="little")
    if bits[:, observables:].any():
        return None, "padding bits beyond the last observable are set"
    if "meta.json" in names:
        try:
            meta = json.loads((out / "meta.json").read_text(), parse_constant=lambda c: float("nan"))
        except Exception:
            return None, "meta.json is not JSON"
        if not isinstance(meta, dict) or not all(isinstance(v, (int, float)) and not isinstance(v, bool)
                                                 and math.isfinite(v) for v in meta.values()):
            return None, "meta.json must be an object of finite numbers"
    return bits[:, :observables].astype(bool), None
