"""Decode one task's shots, in both memory bases. This is the only code that imports a submission.

It runs inside the hardened container, once per task. For each basis b that
has inputs, it reads /inputs/{b}.dem and /inputs/{b}_dets.npy, calls
compile_decoder_for_dem once and decode_shots_bit_packed once, and writes
/out/{b}_pred.npy. It never sees the logical observables. It also writes
/out/meta.json with its own compile and decode timings; those are
self-reported and never trusted: the evaluator checks every output itself
and measures wall-clock from outside the container.
"""

import argparse
import importlib
import json
import pathlib
import sys
import time

import numpy as np
import sinter
import stim

BASES = ("x", "z")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--decoder", required=True, help="module:attribute of a sinter.Decoder in the submission")
    ap.add_argument("--submission", default="/submission")
    ap.add_argument("--inputs", default="/inputs")
    ap.add_argument("--out", default="/out")
    args = ap.parse_args()

    sys.path.insert(0, args.submission)
    module, _, attr = args.decoder.partition(":")
    decoder = getattr(importlib.import_module(module), attr)
    if not isinstance(decoder, sinter.Decoder):
        raise TypeError(f"{args.decoder} is not a sinter.Decoder")
    inputs, out = pathlib.Path(args.inputs), pathlib.Path(args.out)
    meta = {}
    for b in BASES:
        if not (inputs / f"{b}.dem").exists():
            continue
        dem = stim.DetectorErrorModel.from_file(str(inputs / f"{b}.dem"))
        dets = np.load(inputs / f"{b}_dets.npy", allow_pickle=False)
        t0 = time.perf_counter()
        compiled = decoder.compile_decoder_for_dem(dem=dem)
        t1 = time.perf_counter()
        pred = compiled.decode_shots_bit_packed(bit_packed_detection_event_data=dets)
        t2 = time.perf_counter()
        np.save(out / f"{b}_pred.npy", pred, allow_pickle=False)
        meta[f"{b}_compile_seconds"] = t1 - t0
        meta[f"{b}_decode_seconds"] = t2 - t1
    (out / "meta.json").write_text(json.dumps(meta))


if __name__ == "__main__":
    main()
