"""What a decoder loses if it splits the problem by Pauli type. python split.py MODEL_DIR SHOTS chamon|bb BASIS P [SHARE [OUT]]

A decoder made for CSS codes takes the checks of one type and drops the others. Two decodes of the same shots, both with
the pinned serial BP+LSD-0:

  full    every detector
  split   chamon: in every round, the products of checks that are of the memory basis's type alone (the only such
          information there is); bb, [[72,12,6]], for comparison: the detectors of the memory basis's own checks

MODEL_DIR holds <task>.stim and <task>.dem (build_candidate.py, or suite/tasks for [[72,12,6]]). Each SHARE has its own
shots. OUT gets the split model, for faults.cpp. Prints the failures of each, and the shots on which only one fails."""
import pathlib
import sys

import numpy as np
import scipy.sparse as sp
import stim

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1] / "baselines"), str(HERE.parents[1] / "suite")]
import baselines as B  # noqa: E402
import chamon  # noqa: E402
from ldpc import BpLsdDecoder  # noqa: E402


def chamon_split(basis, rounds=6, d=6):
    """Rows over the circuit's detectors: in layer 0 and the last one the detectors themselves, in between the products."""
    products = chamon.fixed_checks(basis, d)
    checks = {s: i for i, s in enumerate(chamon.layout(d)[1])}
    a, m = len(products), len(checks)
    rows = [[i] for i in range(a)]
    rows += [[a + r * m + checks[s] for s in product] for r in range(rounds - 1) for product in products]
    return rows + [[a + (rounds - 1) * m + i] for i in range(a)]


def bb_split(basis, circuit):
    """The detectors of the memory basis's checks: those that only errors of the other type light, so the ones that stay
    silent under the basis's own Pauli on every data qubit."""
    probe = stim.Circuit()
    data = next(i for i in circuit.flattened() if i.name in ("R", "RX")).targets_copy()
    for inst in circuit.without_noise().flattened():
        if inst.name == "TICK":
            for q in data:  # one independent flip on each data qubit in each layer
                probe.append("Z_ERROR" if basis == "Z" else "X_ERROR", [q], 0.01)
        probe.append(inst)
    lit = {t.val for e in probe.detector_error_model().flattened() if e.type == "error"
           for t in e.targets_copy() if t.is_relative_detector_id()}
    return [[i] for i in range(circuit.num_detectors) if i not in lit]


def merge(T, H, L, prob):
    """The model seen through the rows of T: {(detectors, observables): probability}, equal mechanisms made one."""
    small, obs = (T @ H.astype(int)).tocsc(), L.tocsc()
    small.data %= 2
    small.eliminate_zeros()
    merged = {}
    for j in range(H.shape[1]):
        key = tuple(tuple(sorted(m.indices[m.indptr[j]:m.indptr[j + 1]].tolist())) for m in (small, obs))
        if key[0]:
            q = merged.get(key, 0.0)
            merged[key] = q + prob[j] - 2 * q * prob[j]
        else:
            assert not key[1], "an undetected logical error of one mechanism"
    return merged


def main(folder, shots, kind, basis, p, share=0, write=None):
    name = (f"noncss-memory.108-12-6-{basis.lower()}-p{p}" if kind == "chamon" else f"qldpc-memory.72-12-6-{basis.lower()}-p{p}")
    circuit = stim.Circuit.from_file(f"{folder}/{name}.stim")
    H, L, prob = B.dem_matrices(stim.DetectorErrorModel.from_file(f"{folder}/{name}.dem"))
    rows = chamon_split(basis) if kind == "chamon" else bb_split(basis, circuit)
    matrix = lambda lists, n: sp.csc_matrix((np.ones(sum(map(len, lists)), np.uint8), (
        [i for c in lists for i in c], [j for j, c in enumerate(lists) for _ in c])), (n, len(lists)))
    T = matrix(rows, H.shape[0]).T.astype(int).tocsr()
    merged = merge(T, H, L, prob)
    if write:  # for faults.cpp, which finds the circuit distance that is left
        pathlib.Path(write).write_text("".join(f"{sum(1 << i for i in o)} {' '.join(map(str, d))}\n" for d, o in merged))
    Hs, Ls = (matrix([k[part] for k in merged], n).tocsr() for part, n in ((0, len(rows)), (1, L.shape[0])))
    make = lambda H, q: BpLsdDecoder(H, error_channel=list(q), **B.BP, lsd_method="lsd_0", lsd_order=0)
    full, split = make(H, prob), make(Hs, list(merged.values()))
    det, true = circuit.compile_detector_sampler(seed=7_600_198_000 + share).sample(shots, separate_observables=True)
    det = det.astype(np.uint8)
    a = np.array([((L @ full.decode(s)) % 2 != t).any() for s, t in zip(det, true)], bool)
    b = np.array([((Ls @ split.decode((T @ s.astype(int) % 2).astype(np.uint8))) % 2 != t).any() for s, t in zip(det, true)], bool)
    print(f"{name} share {share}: {shots} shots, {H.shape[0]} detectors against {len(rows)}; failures full {a.sum()}, split {b.sum()}, "
          f"only full {(a & ~b).sum()}, only split {(b & ~a).sum()}", flush=True)


if __name__ == "__main__":
    main(sys.argv[1], int(sys.argv[2]), *sys.argv[3:6], *map(int, sys.argv[6:7]), *sys.argv[7:])
