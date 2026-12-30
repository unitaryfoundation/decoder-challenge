"""Relay list decoding with local likelihood refinement.

All model information is derived from the supplied detector error model.
Relay-BP produces diverse syndrome-consistent fault configurations; short
syndrome-preserving substitutions expand the list. Distinct configurations
are combined by logical class using their original DEM log odds.
"""
from collections import defaultdict
from itertools import combinations
import math

import numpy as np
import scipy.sparse as sp
import sinter
import relay_bp
from ldpc import BpLsdDecoder


def model_matrices(dem):
    det_masks, obs_masks, probs = [], [], []
    rows, cols = [], []
    for inst in dem.flattened():
        if inst.type != "error":
            continue
        d, l = 0, 0
        for t in inst.targets_copy():
            if t.is_relative_detector_id():
                d ^= 1 << t.val
            elif t.is_logical_observable_id():
                l ^= 1 << t.val
        j = len(probs)
        bits = d
        while bits:
            b = bits & -bits
            rows.append(b.bit_length() - 1)
            cols.append(j)
            bits ^= b
        det_masks.append(d)
        obs_masks.append(l)
        probs.append(inst.args_copy()[0])
    H = sp.csr_matrix((np.ones(len(rows), np.uint8), (rows, cols)),
                      shape=(dem.num_detectors, len(probs)))
    return H, tuple(det_masks), tuple(obs_masks), np.asarray(probs, dtype=np.float64)


class Compiled(sinter.CompiledDecoder):
    def __init__(self, dem):
        self.nd = dem.num_detectors
        self.no = dem.num_observables
        self.H, self.d, self.l, p = model_matrices(dem)
        self.n = len(p)
        self.p = np.clip(p, 1e-15, 1 - 1e-15)
        self.w = np.log1p(-self.p) - np.log(self.p)
        self.by_mask = defaultdict(list)
        self.inc = [[] for _ in range(self.nd)]
        for j, d in enumerate(self.d):
            self.by_mask[d].append(j)
            b = d
            while b:
                bit = b & -b
                self.inc[bit.bit_length() - 1].append(j)
                b ^= bit
        self.one = {}
        for d, js in self.by_mask.items():
            if not d:
                continue
            scores = defaultdict(float)
            for j in js:
                scores[self.l[j]] += float(self.p[j] / (1-self.p[j]))
            self.one[d] = max(scores, key=lambda l: (scores[l], -l))
        opts = dict(alpha=1.0, gamma0=0.1, pre_iter=80, num_sets=300,
                    set_max_iter=60, gamma_dist_interval=(-0.19860841075767474,
                    0.45604777171321076), stop_nconv=30)
        self.relays = [
            relay_bp.RelayDecoderF64(self.H, self.p.copy(), seed=0, **opts),
            relay_bp.RelayDecoderF64(self.H, self.p.copy(), seed=19,
                **{**opts, "gamma0": 0.35, "stop_nconv": 20}),
        ]
        self.fallback = BpLsdDecoder(self.H, error_channel=list(self.p),
                    bp_method="minimum_sum", ms_scaling_factor=0.625,
                    max_iter=30, schedule="serial", lsd_order=0)

    def logical(self, fs):
        l = 0
        for j in fs:
            l ^= self.l[j]
        return l

    def syndrome(self, fs):
        d = 0
        for j in fs:
            d ^= self.d[j]
        return d

    def cost(self, fs):
        return math.fsum(float(self.w[j]) for j in fs)

    def replacement(self, target):
        if not target:
            return
        for j in self.by_mask.get(target, ()):
            yield (j,)
        # A two-mechanism representation must have one mechanism adjacent
        # to at least one detector of target. Use the lowest-degree pivot.
        b = target
        pivot = None
        while b:
            bit = b & -b
            i = bit.bit_length() - 1
            if pivot is None or len(self.inc[i]) < len(self.inc[pivot]):
                pivot = i
            b ^= bit
        for j in self.inc[pivot]:
            other = target ^ self.d[j]
            if not other:
                continue
            for k in self.by_mask.get(other, ()):
                if j != k:
                    yield (j, k)

    def neighbors(self, center):
        active = tuple(sorted(center))
        # Connected pairs and all singleton substitutions. Disconnected
        # changes are handled by independent substitutions, not by
        # enumerating a combinatorial number of far-apart fault pairs.
        groups = [(j,) for j in active]
        groups.extend((j,k) for j,k in combinations(active, 2)
                      if self.d[j] & self.d[k])
        for rem in groups:
            target = self.syndrome(rem)
            if not target:
                continue
            rest = center.difference(rem)
            removed_cost = self.cost(rem)
            for add in self.replacement(target):
                if any(j in rest for j in add):
                    continue
                # Relative likelihood cutoff; preserves significant
                # near-minimum configurations while limiting the list.
                delta = self.cost(add) - removed_cost
                if delta <= 6.0:
                    yield rest.union(add), delta

    def refine(self, fs):
        # Greedy descent on exact DEM negative log likelihood, followed
        # by a final local list. Each move preserves H e = syndrome.
        for _ in range(3):
            best, best_delta = fs, -1e-10
            for candidate, delta in self.neighbors(fs):
                if delta < best_delta:
                    best, best_delta = candidate, delta
            if best == fs:
                break
            fs = best
        return fs

    def solve(self, s, smask):
        if smask == 0:
            return 0
        if smask in self.one:
            return self.one[smask]
        centers = []
        for r in self.relays:
            result = r.decode_detailed(s)
            fs = frozenset(np.flatnonzero(result.decoding).tolist())
            if self.syndrome(fs) == smask and fs not in centers:
                centers.append(fs)
        if not centers:
            fs = frozenset(np.flatnonzero(self.fallback.decode(s)).tolist())
            centers.append(fs)
        refined = {self.refine(c) for c in centers}
        refined.update(centers)
        # Combine unique configurations; an identical fault vector found
        # by different Relay legs is counted only once.
        scores = {}
        for c in sorted(refined, key=lambda x: tuple(sorted(x))):
            cost = self.cost(c)
            scores[c] = cost
            for v, delta in self.neighbors(c):
                if v not in scores:
                    scores[v] = cost + delta
        best = min(scores.values())
        mass = defaultdict(float)
        # Sort for deterministic floating point accumulation.
        for c, cost in sorted(scores.items(), key=lambda item: tuple(sorted(item[0]))):
            mass[self.logical(c)] += math.exp(min(0.0, best - cost))
        return max(mass, key=lambda l: (mass[l], -l))

    def decode_shots_bit_packed(self, *, bit_packed_detection_event_data):
        packed = bit_packed_detection_event_data
        dets = np.unpackbits(packed, axis=1, bitorder="little")[:, :self.nd]
        out = np.zeros((len(packed), (self.no + 7)//8), dtype=np.uint8)
        for i, s in enumerate(dets):
            smask = int.from_bytes(packed[i].tobytes(), "little") & ((1 << self.nd)-1)
            l = self.solve(np.ascontiguousarray(s, dtype=np.uint8), smask)
            out[i] = np.frombuffer(l.to_bytes((self.no+7)//8, "little"), dtype=np.uint8)
        return out


class RelayList(sinter.Decoder):
    def compile_decoder_for_dem(self, *, dem):
        return Compiled(dem)


decoder = RelayList()
