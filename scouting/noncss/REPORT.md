# A non-CSS candidate for v0.2 (issue #198)

23 to 24 December 2026. v0.2 work: nothing here is part of the suite, and no trusted file changed.

## Result

**There is a candidate: Chamon's code `[[108,12,6]]`.** Its checks have weight 6 and mix X, Y and Z. A memory circuit with one bare ancilla per check and noisy preparation and readout has **circuit distance exactly 6 in both experiments, proven**. No flags are needed.

| | `[[108,12,6]]` Chamon | `[[75,2,5]]` Y-fixed subsystem (fallback) |
| --- | --- | --- |
| Code | published ([arXiv:1006.4871](https://arxiv.org/abs/1006.4871)), 6 x 6 x 6 torus | derived here from a published subsystem code ([arXiv:1207.1443](https://arxiv.org/abs/1207.1443)) |
| Not CSS in any local basis | proven | proven |
| Experiments | all-X and all-Z | all-X and all-Z |
| Readout flips needed, `d_ends` (X, Z) | 6, 6 (exact) | 5, 5 (exact) |
| Circuit distance (X, Z) | **6, 6 (proven)** | **5, 5 (proven)** |
| Two-qubit layers per round | 6 | 7 |
| Qubits, ancillas included | 216 | 150 |
| Rounds | 6 | 5 |
| Detectors, observables | 612, 12 | 350, 2 |
| Mechanisms (X, Z) | 23,760, 25,308 | 11,275, 11,350 |
| Redundant detectors | 12 | 1 |
| `emlint` 0.2.8, circuits and models | every check passes | every check passes |

Chamon's code is the better test. It has 12 logical qubits, and generalized decoders have been published for it ([arXiv:2411.03443](https://arxiv.org/abs/2411.03443), without a circuit). The fallback has only 2 logical qubits, and its pure checks alone form a matching problem.

## Stage 1: screening

Preparing and measuring qubit q in its own basis P_q fixes some checks and k logical operators. `d_ends(P)` is the smallest number of flips that no fixed check sees and that change a fixed logical operator. A candidate needs `d_ends = d` for two bases that between them test every logical operator.

`screen.py` decides whether any P reaches a target, by SAT with counterexamples. "No" is a proof over all 3^n bases. It agrees with trying every basis for a 5-qubit and a 7-qubit code.

| Code | `d_ends = d` possible? | How sure |
| --- | --- | --- |
| Mirror `[[36,6,6]]`, both versions in the paper | no | proven. For the Fig. 1 version, 5 is ruled out too and 3 is reached; 4 is undecided |
| Mirror `[[48,8,6]]` | no | proven |
| Mirror `[[36,3,7]]`, `[[60,4,10]]` | no | proven |
| Mirror `[[85,8,9]]` | undecided | search stopped after a minute |
| Twisted toric `[[5,1,3]]`, `[[13,1,5]]`, `[[25,1,7]]` | no | proven; 3 is ruled out for `[[13,1,5]]`, and 5 for `[[25,1,7]]` |
| XYZ^2 on a torus: `[[40,1,6]]` | no | proven: no pair of bases |
| XYZ^2 on a torus: `[[32,2,4]]` | all-X only | proven that all-X has no partner; pairs without all-X were not searched |
| XYZ^2 on a torus: `[[50,1,5]]` | yes, all-X and all-Z | `d_ends` exact. k = 1, and I did not prove it non-CSS |
| Chamon `[[32,8,4]]`, **`[[108,12,6]]`** | **yes, all-X and all-Z** | exact |
| Y-fixed subsystem `[[3L^2,2,L]]`, L = 3 to 6 | yes, all-X and all-Z | exact |

The mirror codes fail for a simple reason: their lightest logical operators, all of weight d, already rule out every basis.

**Why the two that pass do so.** If the two bases differ on every qubit, both reach d exactly when the pure checks belong to a CSS subsystem code of dressed distance d or more, whose gauge qubits are fixed by the mixed checks. The fallback was built from this rule.

## Stage 2: the circuit

Each check at site s applies one gate per direction, in the order +x, +y, +z, -z, -y, -x. 48 of the 720 uniform orders measure the checks correctly; I expect them to be equivalent by symmetry of the lattice, but did not check that they give the same distance.

Noise is the board's uniform recipe: every reset, gate, idle layer, measurement, preparation and readout, all at rate p.

**The proof** has two halves:

- **At least 6:** `faults.cpp` searches every set of up to 5 mechanisms and finds no undetected logical error, in either basis. The first mechanism is one per translation orbit, after `exact_distance.py` checks that symmetry on the model itself. The same program finds the known distance 3 of a test circuit, and distance 4 for `[[32,8,4]]`.
- **At most 6:** `distance.py` gives a logical operator of weight 6 that the full circuit does not detect.

For the fallback, the lower bound is a shortest path on the pure checks, where every mechanism flips at most two detectors.

This is proven for 6 rounds (5 for the fallback), the circuits built here.

## Stage 3: the experiments and the build

- **`x` and `z`:** all data qubits are prepared and measured in X, or all in Z. Both use the same circuit in between.
- **Logical operators:** the 12 that are products of X alone, or of Z alone. `chamon_memory.logicals` pins the choice. Together the two sets span all 24 logical classes, so no logical error escapes both.
- **First and last detectors:** no single check is fixed by the preparation. Products of 6 or 9 checks are, and those are the 36 detectors at each end. In between there is one detector per check and round.
- **Build:** `build_candidate.py` registers the generators with `suite/build.py` at run time and builds with `emlint`. It uses track `qldpc-memory` and `redundancy: 12` (the track's default of k/2 = 6 is wrong for this code).

### Timings

CPU seconds per shot, one process on a loaded laptop (load about 30 on 8 cores), 24 December 2026. **Very few shots: read them as rough.** Compare with the `[[72,12,6]]` row, timed in the same session, not with the official runners.

| Task | p | Serial BP+LSD-0 (shots) | Relay-BP baseline (shots) | Failures, serial / relay |
| --- | ---: | ---: | ---: | --- |
| `[[108,12,6]]` X | 0.003 | 2.0 (12) | 5.0 (5) | 0 / 0 |
| `[[108,12,6]]` Z | 0.003 | 2.2 (13) | 16 (2) | 0 / 0 |
| `[[75,2,5]]` Z | 0.003 | 0.76 (37) | 4.4 (8) | 1 / 0 |
| `[[72,12,6]]` Z, reference | 0.004 | 1.6 (20) | 11 (4) | 1 / 0 |

Serial BP+LSD-0 costs about 1.3 times as much on `[[108,12,6]]` as on `[[72,12,6]]`, at a lower p. Relay-BP's cost varies too much from shot to shot for so few shots to give a ratio.

## Not checked

- Logical error rates: too few shots here. Choosing p is left to the scouting run.
- Whether decoders that rely on the X/Z split do worse on it.
- Whether a Chamon circuit on a smaller or uneven torus gives a better trade-off. `(2,2,3)`, `[[48,4,4]]`, has distance 4 only.
- Other schedules, and rounds other than d.
- Two 2026 families from the literature search were not screened: perturbed bivariate bicycle codes (arXiv:2606.02418) and symplectic group-algebra codes (arXiv:2612.29199).
- A fault-tolerant encoder for `[[36,6,6]]`: not needed now.

## To adopt it

Move `chamon_memory.py` into the suite's generators (`GENERATORS` in `suite/build.py`), which is trusted code and needs a maintainer and a re-pinned manifest. It touches the file #181 is changing, so do it after that.

## Reproduce

From `scouting/noncss`, with stim 1.16.0, numpy, python-sat, emlint 0.2.8, pytest, and the baselines' packages for the timings:

```sh
python -m pytest -q test_noncss.py                       # 2.5 minutes on a loaded laptop
python run_screen.py "mirror [[48,8,6]]" 6 60 seed       # one line of the screening table
python build_candidate.py OUT chamon 0.003               # circuits, models, emlint reports
python distance.py chamon 3,3,3                          # the upper bound
g++ -O2 -march=native -o faults faults.cpp               # the lower bound, for X and then Z
python exact_distance.py model.txt chamon 3,3,3 X 6 && ./faults model.txt 5   # about 0.8 GB for Z
python timing.py OUT noncss-memory.108-12-6-z-p0.003 60 400 bplsd
```

`python noncss_proof.py "Chamon 3,3,3"` prints the proof that the code is not CSS: three checks that a local change of basis would have to make pure, with three different Paulis on one qubit.
