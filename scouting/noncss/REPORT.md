# A non-CSS candidate for v0.2 (issue #198)

23 to 24 December 2026. The code is now the reported-only task `noncss-memory.108-12-6`, at p = 0.003 with 200 shots per basis (`suite/reported.json`). `suite/chamon.py` generates its circuits.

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
| Symplectic group algebra ([arXiv:2612.29199](https://arxiv.org/abs/2612.29199)), 31 codes of the authors' data with weight 6 to 8, up to `[[72,12,8]]` | no | proven for each. Eleven more are undecided, among them `[[72,8,9]]` and `[[90,15,9]]` |
| Perturbed bivariate bicycle ([arXiv:2606.02418](https://arxiv.org/abs/2606.02418)): `[[36,4,6]]` of weight 7 | all-Z only | proven that all-Z has no partner; pairs without all-Z were not searched |
| Perturbed bivariate bicycle: `[[36,4,6]]` of weight 8, `[[72,12,6]]` | all-Z; partner undecided | `d_ends` = 6 in all-Z is exact; the search for a partner did not finish |
| Perturbed bivariate bicycle: `[[108,8,10]]`, `[[144,12,12]]` | undecided | search did not finish |
| XYZ^2 on a torus: `[[40,1,6]]` | no | proven: no pair of bases |
| XYZ^2 on a torus: `[[32,2,4]]` | all-X only | proven that all-X has no partner; pairs without all-X were not searched |
| XYZ^2 on a torus: `[[50,1,5]]` | yes, all-X and all-Z | `d_ends` exact. k = 1, and I did not prove it non-CSS |
| Chamon `[[32,8,4]]`, **`[[108,12,6]]`** | **yes, all-X and all-Z** | exact |
| Y-fixed subsystem `[[3L^2,2,L]]`, L = 3 to 6 | yes, all-X and all-Z | exact |

The mirror codes fail for a simple reason: their lightest logical operators, all of weight d, already rule out every basis.

**Why the two that pass do so.** If the two bases differ on every qubit, both reach d exactly when the pure checks belong to a CSS subsystem code of dressed distance d or more, whose gauge qubits are fixed by the mixed checks. The fallback was built from this rule.

## Stage 2: the circuit

Each check at site s applies one gate per direction, in the order +x, +y, +z, -z, -y, -x. 48 of the 720 uniform orders measure the checks correctly: those in which the last three directions are the first three, negated and reversed. Permuting and reflecting the axes, with a change of basis on each qubit, takes any of them to any other and keeps the noise. So only one thing can matter: whether the axis of the preparation's Pauli comes first, second or third. In the order above, X is first and Z third, and both reach 6. **Second place does not: the circuit distance drops to 3.** `faults.cpp` finds undetected logical errors of 3 mechanisms there, at 6 and at 7 rounds, and none of 2. So in this order an all-Y experiment would have circuit distance 3, and all-X with all-Z is the only pair of uniform bases that keeps 6.

Noise is the board's uniform recipe: every reset, gate, idle layer, measurement, preparation and readout, all at rate p.

**The proof** has two halves:

- **At least 6:** `faults.cpp` searches every set of up to 5 mechanisms and finds no undetected logical error, in either basis. The first mechanism is one per translation orbit, after `exact_distance.py` checks that symmetry on the model itself. The same program finds the known distance 3 of a test circuit, and distance 4 for `[[32,8,4]]`.
- **At most 6:** `distance.py` gives a logical operator of weight 6 that the full circuit does not detect.

For the fallback, the lower bound is a shortest path on the pure checks, where every mechanism flips at most two detectors.

For Chamon's code this holds for any number of rounds. The search finds no error of 5 or fewer mechanisms at 1 to 7 rounds, in either basis. The one at 7 settles every larger number: 5 linked mechanisms span at most 6 layers of detectors, and `rounds.py` checks that the models of 7, 8 and 9 rounds agree on every such window. The fallback is proven for 5 rounds, the circuit built here.

## Stage 3: the experiments and the build

- **`x` and `z`:** all data qubits are prepared and measured in X, or all in Z. Both use the same circuit in between.
- **Logical operators:** the 12 that are products of X alone, or of Z alone. `chamon_memory.logicals` pins the choice. Together the two sets span all 24 logical classes, so no logical error escapes both.
- **First and last detectors:** no single check is fixed by the preparation. Products of 6 or 9 checks are, and those are the 36 detectors at each end. In between there is one detector per check and round.
- **Build:** the generators `chamon:memory_x` and `chamon:memory_z` of `suite/build.py` make these circuits, byte for byte (`suite/chamon.py`, `tests/test_chamon.py`). A task needs track `qldpc-memory` and `redundancy: 12`: the track's default of k/2 = 6 is wrong for this code, and `emlint` refuses it.

### Timings in the worker container

Seconds per shot: the worker's own decode time, in the pinned worker image with one CPU. An AMD Ryzen Embedded R2544 laptop under heavy load (load average 24 to 46 on 8 cores), 24 December 2026. The container still got 96% of a CPU. The runs of the different rows alternated, so compare the rows with each other. Raw data: `container_timings.jsonl`.

| Task | p | Decoder | Shots per basis | X | Z | Mean | Failures, X / Z |
| --- | ---: | --- | ---: | ---: | ---: | ---: | ---: |
| `[[108,12,6]]` | 0.002 | serial BP+LSD-0 | 90 | 1.14 | 1.36 | 1.25 | 5 / 1 |
| | 0.002 | Relay-BP | 30 | 4.70 | 3.15 | 3.92 | 0 / 0 |
| | 0.003 | serial BP+LSD-0 | 90 | 1.63 | 2.46 | 2.04 | 4 / 3 |
| | 0.003 | serial BP+OSD-0 | 90 | 1.70 | 2.64 | 2.17 | 4 / 3 |
| | 0.003 | Relay-BP | 30 | 8.37 | 13.88 | 11.12 | 1 / 2 |
| | 0.004 | serial BP+LSD-0 | 90 | 2.49 | 3.24 | 2.86 | 13 / 11 |
| `[[72,12,6]]`, reference | 0.004 | serial BP+LSD-0 | 90 | 1.58 | 1.75 | 1.66 | 7 / 1 |
| | 0.004 | Relay-BP | 30 | 5.91 | 5.27 | 5.59 | 2 / 2 |

Start-up, imports and compiling both models add about 5 s (12 s for BP+OSD-0). The other pinned baselines are matching decoders and need a model decomposed into edges, which the qLDPC track does not make.

### Does it fit a reported-only task?

**Yes, at p = 0.003 with 200 shots per basis.** The reference decoder, serial BP+LSD-0, has 600 s for both bases. Official runners take 0.53 to 0.90 s per shot on `[[72,12,6]]` (`scouting/v02/REPORT.md`). Scaled by the ratios above:

| p | Cost against `[[72,12,6]]` | Runner s per shot, estimated | Shots per basis that take 600 s | Failures, serial BP+LSD-0 |
| ---: | ---: | ---: | ---: | ---: |
| 0.002 | 0.75 | 0.40 to 0.68 | 435 to 745 | 11 of 380 |
| 0.003 | 1.23 | 0.65 to 1.11 | 270 to 455 | 16 of 380 |
| 0.004 | 1.72 | 0.91 to 1.55 | 190 to 325 | 24 of 180 |

The failures pool these timings with the runs of `split.py` below, over both bases.

- At p = 0.003, 200 shots per basis take 270 to 450 s on a runner. That leaves a margin of a quarter on the slowest runner measured, so a budget of 270 would be too tight. On this laptop 200 would take about 820 s and not fit.
- 400 shots at a failure rate near 4% give it to about plus or minus 2 points. That shows a large difference between decoders, not a small one.
- Relay-BP should finish. It costs 5.5 times serial BP+LSD-0 per shot at p = 0.003 (11.12 s against 2.04 s), and an entry's cap is 10 times the reference's time. That ratio rests on 30 shots per basis, and Relay-BP's time varies a lot from shot to shot.

## Splitting by Pauli type

A decoder made for CSS codes takes the checks of one type and drops the rest. For Chamon's code the only such information is the products of 6 or 9 checks of the memory basis's type, 36 a round. `split.py` runs serial BP+LSD-0 on the same shots with every detector and with only that part. For `[[72,12,6]]`, the part is the memory basis's own checks.

| Task | p | Shots, both bases | Failures, every detector | Failures, one type only |
| --- | ---: | ---: | ---: | ---: |
| `[[108,12,6]]` | 0.002 | 200 | 5 | 42 |
| `[[108,12,6]]` | 0.003 | 200 | 9 | 112 |
| `[[72,12,6]]` | 0.004 | 200 | 3 | 17 |

So a decoder that splits does far worse on Chamon's code, while on `[[72,12,6]]` it loses much less. At p = 0.0005, in X, the split decoder failed on none of 25 shots, so it does work at low noise.

## Smaller tori

k is 4 gcd(a, b, c), so 6 x 6 x 6 is the smallest torus with k = 12. Uneven ones do not help either (`tori.py`, exact):

| Torus (a, b, c) | Code | `d_ends` in all-X, all-Y, all-Z |
| --- | --- | --- |
| (1, 2, 3) | `[[24,4,2]]` | 1, 2, 3 |
| (2, 2, 3) | `[[48,4,4]]` | 2, 2, 6 |
| (2, 3, 3) | `[[72,4,6]]` | 4, 3, 3 |
| (2, 2, 4) | `[[64,8,4]]` | 4, 4, 8 |

None keeps distance 6 in two of these experiments.

## Not checked

- Precise failure rates, and timings on the official runners: the runner figures above are scaled estimates.
- Schedules in which the checks do not all use the same order.
- The codes marked undecided in the screening table. Bases that reach less than the full distance were not searched for the two 2026 families.
- A fault-tolerant encoder for `[[36,6,6]]`: not needed now.

## Reproduce

From `scouting/noncss`, with stim 1.16.0, numpy, python-sat, emlint 0.2.8, pytest, and the baselines' packages for the timings:

```sh
python -m pytest -q test_noncss.py                       # 2.5 minutes on a loaded laptop
python run_screen.py "mirror [[48,8,6]]" 6 60 seed       # one line of the screening table
python build_candidate.py OUT chamon 0.003               # circuits, models, emlint reports
python distance.py chamon 3,3,3                          # the upper bound
g++ -O2 -march=native -o faults faults.cpp               # the lower bound, for X and then Z
python exact_distance.py model.txt chamon 3,3,3 X 6 && ./faults model.txt 5   # about 0.8 GB for Z
python rounds.py                                         # why 7 rounds cover every larger number
python container_timing.py OUT out.jsonl IMAGE noncss-memory.108-12-6 0.003 bplsd 15   # needs Docker
python split.py OUT 25 chamon X 0.003                    # full against split decoding
python tori.py 2 2 3
python pbb_sga.py pbb-72-12-6                            # or a file of the SGA authors' data
```

`python noncss_proof.py "Chamon 3,3,3"` prints the proof that the code is not CSS: three checks that a local change of basis would have to make pure, with three different Paulis on one qubit.
