"""Short single-process timings (CPU time). python timing.py DEM_DIR TASK SECONDS SHOTS_MAX decoder...

Besides the pinned baselines, `pure` is serial BP+LSD-0 given only the detectors of the memory basis's own checks: what a
decoder keeps if it drops every check that is not of one type."""
import pathlib
import sys
import time

import numpy as np
import stim

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1] / "baselines")]
import baselines as B  # noqa: E402


def pure_detectors(L, basis):
    """Detector numbers of the memory basis's own checks in memory(L, L, basis)."""
    F, k = L * L, {"X": 0, "Z": 1}[basis]
    return [*range(F), *(F + 3 * F * r + k * F + f for r in range(L - 1) for f in range(F)), *range(F + 3 * F * (L - 1), 2 * F + 3 * F * (L - 1))]


def main(folder, task, seconds, shots, names):
    folder = pathlib.Path(folder)
    dem = stim.DetectorErrorModel.from_file(folder / f"{task}.dem")
    det, obs = stim.Circuit.from_file(folder / f"{task}.stim").compile_detector_sampler(seed=1).sample(shots, separate_observables=True)
    H, O, pr = B.dem_matrices(dem)
    for name in names:
        if name == "pure":
            from ldpc import BpLsdDecoder
            L, basis = int(task.split("-")[3]), task.split("-")[4].upper()
            keep = pure_detectors(L, basis)
            dec = BpLsdDecoder(H[keep], error_channel=list(pr), lsd_method="lsd_0", lsd_order=0, **B.BP)
            f = lambda s: O @ dec.decode(s[keep].astype(np.uint8)) % 2
        else:
            c = {"bplsd": B.bplsd, "relaybp": B.relaybp}[name]
            c = (c() if isinstance(c, type) else c).compile_decoder_for_dem(dem=dem)
            f = lambda s: np.unpackbits(c.decode_shots_bit_packed(bit_packed_detection_event_data=np.packbits(s[None], axis=1, bitorder="little")),
                                        axis=1, bitorder="little")[0][:O.shape[0]]
        t0, w0, n, bad = time.process_time(), time.time(), 0, 0
        while n < shots and time.time() - w0 < seconds:
            bad += bool((f(det[n]) != obs[n]).any())
            n += 1
        print(f"{task} {name}: {n} shots, {bad} failures, {(time.process_time() - t0) / n:.4f} CPU s per shot", flush=True)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], float(sys.argv[3]), int(sys.argv[4]), sys.argv[5:])
