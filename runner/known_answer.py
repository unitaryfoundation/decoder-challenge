"""The split single-fault known-answer gate.

Every error mechanism of the detector error model, alone, gives one shot with
a known answer: its detectors fire and its observables flip. A correct decoder
predicts the observables of nearly all of them. The shots are split into two
groups, faults that flip no observable and faults that flip one or more, and
each group must reach the bar on its own, so neither the all-zeros decoder nor
a constant one can pass by doing well on one group.

On a model with many mechanisms a slow decoder cannot decode every one in
time, so sample_faults picks a fixed number per group. The seed is public:
the same faults are drawn every time, and a deterministic decoder always gets
the same rates.

A group of 50 allows one miss at the bar, so a decoder that is right on 99% of
single faults fails some group of the many that an entry on several tasks
faces. From suite version 0.2 the evaluator therefore holds sampled groups to
SAMPLE_FLOOR each, and to the bar together (evaluate.py). A decoder that
answers one group well and the other badly still fails the floor.

A table of every single fault passes all of the above without decoding anything.
From suite version 0.3 an entry therefore also decodes shots with two faults at
once (two_fault_shots), which such a table cannot answer. Their seed is drawn
after the submission is fixed, so the shots cannot be listed in advance either.
"""

import numpy as np
import stim

BAR = 0.98
SAMPLE_FLOOR = 0.90  # each sampled group, where the bar holds for the groups together


def single_fault_shots(dem: stim.DetectorErrorModel):
    dets, obs = [], []
    nd, no = dem.num_detectors, dem.num_observables  # each reads the whole model, so read them once
    for inst in dem.flattened():
        if inst.type != "error":
            continue
        d, o = set(), set()
        for t in inst.targets_copy():
            if t.is_relative_detector_id():
                d ^= {t.val}
            elif t.is_logical_observable_id():
                o ^= {t.val}
        row = np.zeros(nd, dtype=bool)
        row[list(d)] = True
        orow = np.zeros(no, dtype=bool)
        orow[list(o)] = True
        dets.append(row)
        obs.append(orow)
    dets, obs = np.array(dets), np.array(obs)
    return np.packbits(dets, axis=1, bitorder="little"), obs


def two_fault_shots(dem: stim.DetectorErrorModel, shots, seed):
    """(packed detection events, observables) of `shots` shots with two different faults each, drawn by their
    probability: likely faults come up often, as in real shots, so few pairs look like a likelier one."""
    dets, obs = single_fault_shots(dem)
    p = np.array([inst.args_copy()[0] for inst in dem.flattened() if inst.type == "error"])
    rng = np.random.default_rng(seed)
    pairs = np.array([rng.choice(len(p), 2, replace=False, p=p / p.sum()) for _ in range(shots)])
    return dets[pairs[:, 0]] ^ dets[pairs[:, 1]], obs[pairs[:, 0]] ^ obs[pairs[:, 1]]


def sample_faults(obs, per_group, seed):
    """Indices, in order, of `per_group` faults of each group, or of the whole group when it is smaller."""
    rng, flips = np.random.default_rng(seed), obs.any(axis=1)
    return np.sort(np.concatenate([rng.permutation(np.flatnonzero(mask))[:per_group] for mask in (~flips, flips)]))


def gate(pred, obs, bar=BAR):
    """(passed, {group: fraction correct}) for predictions against the known observables: `bar` in each group."""
    correct = np.all(pred == obs, axis=1)
    flips = obs.any(axis=1)
    rates = {}
    for name, mask in (("no_flip", ~flips), ("flip", flips)):
        rates[name] = float(correct[mask].mean()) if mask.any() else 1.0
    return all(r >= bar for r in rates.values()), rates
