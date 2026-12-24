"""Time a submission on single shots: each shot goes to the decoder in a call of its own.

It runs inside the hardened container, in a run of its own that starts only after the task's result is
recorded (evaluator/shot_times.py). The evaluator mounts this file read-only from its own checkout, so it is
no part of the worker image. For each basis b that has inputs, it reads /inputs/{b}.dem and
/inputs/{b}_dets.npy, compiles the decoder once, decodes the first --warmup shots untimed and then times the
rest one by one. It writes /out/{b}_times.npy: one float64 per timed shot, in seconds, in the shots' order.

--budget covers the submission's import and compilation too. The first of n bases may use 1/n of it,
the second 2/n, and so on: no new shot starts after that, so a slow decoder is timed on fewer shots. The
predictions are thrown away.

The submission runs in this same process, so it could change the clock or the file: the times are
self-reported, and the evaluator treats them as it does every other output of a submission.
"""

import argparse
import importlib
import pathlib
import sys
import time

import numpy as np
import sinter
import stim

BASES = ("x", "z")


def main():
    start = time.perf_counter()
    ap = argparse.ArgumentParser()
    ap.add_argument("--decoder", required=True, help="module:attribute of a sinter.Decoder in the submission")
    ap.add_argument("--submission", default="/submission")
    ap.add_argument("--inputs", default="/inputs")
    ap.add_argument("--out", default="/out")
    ap.add_argument("--warmup", type=int, required=True, help="untimed shots at the start of each basis")
    ap.add_argument("--budget", type=float, required=True, help="seconds after which no new shot starts")
    args = ap.parse_args()

    sys.path.insert(0, args.submission)
    module, _, attr = args.decoder.partition(":")
    decoder = getattr(importlib.import_module(module), attr)
    if not isinstance(decoder, sinter.Decoder):
        raise TypeError(f"{args.decoder} is not a sinter.Decoder")
    inputs, out = pathlib.Path(args.inputs), pathlib.Path(args.out)
    bases = [b for b in BASES if (inputs / f"{b}.dem").exists()]
    for i, b in enumerate(bases, 1):
        deadline = start + args.budget * i / len(bases)
        dem = stim.DetectorErrorModel.from_file(str(inputs / f"{b}.dem"))
        dets = np.load(inputs / f"{b}_dets.npy", allow_pickle=False)
        compiled = decoder.compile_decoder_for_dem(dem=dem)
        times = []
        for k in range(len(dets)):
            shot = dets[k:k + 1].copy()
            t0 = time.perf_counter()
            if t0 >= deadline:
                break
            compiled.decode_shots_bit_packed(bit_packed_detection_event_data=shot)
            t1 = time.perf_counter()
            if k >= args.warmup:
                times.append(t1 - t0)
        np.save(out / f"{b}_times.npy", np.array(times, dtype=np.float64), allow_pickle=False)


if __name__ == "__main__":
    main()
