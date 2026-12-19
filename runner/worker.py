"""Decode one batch of shots. This is the only code that imports a submission.

It runs inside the sandbox. It is given the detector error model and the
bit-packed detection events, never the logical observables, and writes its
predictions to /out. Nothing it reports is trusted: the evaluator checks the
output's format itself and treats the timings in meta.json as self-reported.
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
    inputs = pathlib.Path(args.inputs)
    dem = stim.DetectorErrorModel.from_file(str(inputs / "task.dem"))
    dets = np.load(inputs / "dets.npy", allow_pickle=False)
    t0 = time.perf_counter()
    compiled = decoder.compile_decoder_for_dem(dem=dem)
    t1 = time.perf_counter()
    pred = compiled.decode_shots_bit_packed(bit_packed_detection_event_data=dets)
    t2 = time.perf_counter()
    out = pathlib.Path(args.out)
    np.save(out / "pred.npy", pred, allow_pickle=False)
    (out / "meta.json").write_text(json.dumps({"compile_seconds": t1 - t0, "decode_seconds": t2 - t1}))


if __name__ == "__main__":
    main()
