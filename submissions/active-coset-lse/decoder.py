"""Active coset ensemble for independent binary detector mechanisms.

The physical model is folded by exact XOR parity. Ordered elimination gives a
particular correction and independent cycles. Damped extrinsic likelihoods and
relay decoding only guide the search. Marginalization uses original prior odds
and counts each admitted correction once. Truncation makes this approximate.
"""

import math
import os

for _var in (
    "OPENBLAS_NUM_THREADS",
    "OMP_NUM_THREADS",
    "RAYON_NUM_THREADS",
    "TOKIO_WORKER_THREADS",
):
    os.environ.setdefault(_var, "1")

import numpy as np
import sinter
from numba import njit
from relay_bp import RelayDecoderF64
from scipy.sparse import csc_matrix, csr_matrix


def indices(mask):
    while mask:
        lo = mask & -mask
        yield lo.bit_length() - 1
        mask ^= lo


def pack(values, bits):
    size = ((bits + 63) // 64) * 8
    return (
        np.frombuffer(b"".join(v.to_bytes(size, "little") for v in values), dtype="<u8")
        .reshape(len(values), size // 8)
        .copy()
    )


class Model:
    def __init__(self, dem):
        self.nd, self.no = dem.num_detectors, dem.num_observables
        nd = self.nd
        merged = {}
        graph = True
        for inst in dem.flattened():
            if inst.type != "error":
                continue
            h = o = piece = 0
            for t in inst.targets_copy():
                if t.is_relative_detector_id():
                    piece ^= 1 << t.val
                elif t.is_logical_observable_id():
                    o ^= 1 << t.val
                else:
                    graph &= piece.bit_count() <= 2
                    h ^= piece
                    piece = 0
            graph &= piece.bit_count() <= 2
            h ^= piece
            p = inst.args_copy()[0]
            key = h, o
            q = merged.get(key, 0.0)
            merged[key] = q * (1.0 - p) + (1.0 - q) * p
        self.graph = graph
        self.hs, self.obs, probs = [], [], []
        self.single = {}
        best = {}
        rows, ptr = [], [0]
        for (h, o), p in merged.items():
            if not h:
                continue
            self.hs.append(h)
            self.obs.append(o)
            rows.extend(indices(h))
            ptr.append(len(rows))
            probs.append(p)
            if p > best.get(h, -1):
                best[h] = p
                self.single[h.to_bytes((nd + 7) // 8, "little")] = o
        self.n = n = len(probs)
        self.single[bytes((nd + 7) // 8)] = 0
        self.p = np.clip(np.array(probs, np.float64), 1e-14, 1.0 - 1e-14)
        self.w = np.log1p(-self.p) - np.log(self.p)
        self.H = csc_matrix(
            (np.ones(len(rows), np.uint8), np.array(rows, np.int32), np.array(ptr, np.int32)),
            shape=(nd, n),
        ).tocsr()
        self.cols = pack(self.hs, nd)
        self.l = np.asarray([o & ((1 << 64) - 1) for o in self.obs], np.uint64)
        self.bp = (self.H.indptr, self.H.indices, self.w)
        self.repr = (self.cols, self.l, self.w, nd)


def triangles(model):
    # For a triple i < j,k, one other column contains the selected detector.
    # This visits the triple exactly once even when the choice is tied.
    lookup = {h ^ (o << model.nd): i for i, (h, o) in enumerate(zip(model.hs, model.obs))}
    keys = list(lookup)
    touching = [[] for h in range(model.nd)]
    checks = []
    for i, h in enumerate(model.hs):
        row = list(indices(h))
        checks.append(row)
        for t in row:
            touching[t].append(i)
    adj = [[] for h in keys]
    for i, key in enumerate(keys):
        for j in min((touching[c] for c in checks[i]), key=len):
            if j > i:
                k = lookup.get(key ^ keys[j], -1)
                if k > i:
                    adj[i].append((j, k))
                    adj[j].append((i, k))
                    adj[k].append((i, j))
    return adj


def pieces(dem):
    pieces = {}
    for ins in dem.flattened():
        if ins.type != "error":
            continue
        row = set()
        x = y = h = o = 0
        for t in ins.targets_copy():
            if t.is_relative_detector_id():
                x ^= 1 << t.val
            elif t.is_logical_observable_id():
                y ^= 1 << t.val
            else:
                if x or y:
                    row.symmetric_difference_update([(x, y)])
                h ^= x
                o ^= y
                x = y = 0
        if x or y:
            row.symmetric_difference_update([(x, y)])
        key = (h ^ x, o ^ y)
        if key not in pieces or len(row) < len(pieces[key]):
            pieces[key] = tuple(sorted(row))
    return pieces


def expand(model, dem, adj, price=0.65):
    if model.graph:
        groups = pieces(dem)
        return [groups[h, o] for h, o in zip(model.hs, model.obs)]
    n = model.n
    cost = [price * h.bit_count() + float(w) for h, w in zip(model.hs, model.w)]
    order = sorted(range(n), key=lambda j: cost[j])
    parts = [None] * n
    for v in order:
        best = 1e10
        split = None
        for i, j in adj[v]:
            if parts[i] is None or parts[j] is None:
                continue
            if len(parts[i]) + len(parts[j]) > 4:
                continue
            z = cost[i] + cost[j] + 2.0 * (len(parts[i]) + len(parts[j]))
            if z < best:
                best = z
                split = (i, j)
        if split is None:
            parts[v] = ((model.hs[v], model.obs[v]),)
        else:
            i, j = split
            parts[v] = tuple(sorted(set(parts[i]) ^ set(parts[j])))
    return parts


def lift(model, parts):
    edge = {}
    for row in parts:
        for x in row:
            if x not in edge:
                edge[x] = len(edge)
    ne = len(edge)
    # First the map constraints x + C e = 0, then the original syndrome checks on x.
    checks = [[model.n + j] for j in range(ne)] + [[] for j in range(model.nd)]
    for j, row in enumerate(parts):
        for x in row:
            checks[edge[x]].append(j)
    for (h, o), e in edge.items():
        for i in indices(h):
            checks[ne + i].append(model.n + e)
    ptr = [0]
    var = []
    for row in checks:
        var.extend(row)
        ptr.append(len(var))
    return (
        np.asarray(ptr, np.int32),
        np.asarray(var, np.int32),
        np.r_[model.w, np.zeros(ne)],
    ), tuple(edge)


# Lookup table for the involution -log(tanh(x/2)).
_X = np.arange(24578) / 1024.0
_PHI = -np.log(np.tanh(0.5 * np.maximum(_X, 1e-12)))


@njit(inline="always")
def phi(x):
    if x < 0.015625:
        return math.log(2.0 / max(1e-11, x)) + x * x / 12.0
    return _PHI[min(24576, int(1024.0 * x + 0.5))]


@njit
def post(s, graph, iters, damp, temp, scale, rev):
    chk, var, prior = graph
    n = len(prior)
    q = prior * temp
    r = np.zeros(len(var))
    buf = np.empty(n)
    sm = np.zeros(n)
    freq = 0.0
    nc = len(s)
    for it in range(iters):
        for a in range(nc):
            c = nc - a - 1 if (it + rev) % 2 else a
            par = s[c]
            total = 0.0
            start, end = chk[c], chk[c + 1]
            for j in range(start, end):
                v = var[j]
                u = q[v] - r[j]
                par ^= int(u < 0)
                val = phi(abs(u))
                total += val
                buf[j - start] = val
            for j in range(start, end):
                v = var[j]
                u = q[v] - r[j]
                msg = scale * phi(total - buf[j - start])
                if par ^ int(u < 0):
                    msg = -msg
                val = r[j] * damp + (1.0 - damp) * msg
                q[v] = u + val
                r[j] = val
        if it > 0:
            f = 1.0 / (it + 2) ** 0.4
            freq += f
            for j in range(n):
                sm[j] += f * min(q[j], 40.0)
    return sm / max(freq, 1e-9), q


@njit
def ranking(metrics):
    # Stable bucket order. Preserve DEM order on ties.
    count = np.zeros(8192, np.int32)
    bins = np.empty(len(metrics), np.int32)
    order = np.empty(len(metrics), np.int32)
    for j in range(len(metrics)):
        k = min(8191, max(0, 2048 + int(metrics[j] * 128.0)))
        count[k] += 1
        bins[j] = k
    for j in range(1, len(count)):
        count[j] += count[j - 1]
    for j in range(len(metrics) - 1, -1, -1):
        k = bins[j]
        count[k] -= 1
        order[count[k]] = j
    return order


_U = np.uint64
_ONE = np.uint64(1)


@njit(inline="always")
def lowindex(x):
    low = x & (_U(0) - x)
    return math.frexp(float(low))[1] - 1


@njit(inline="always")
def get(x, i):
    return (x[i >> 6] >> _U(i & 63)) & _ONE


@njit(inline="always")
def bit(i):
    return _ONE << _U(i & 63)


@njit
def reduce_col(a, b, echelon, reps, taken, begin, used):
    for k in range(begin, len(a)):
        while a[k]:
            i = k * 64 + lowindex(a[k])
            if not taken[i]:
                return i
            for t in range(k, len(a)):
                a[t] ^= echelon[i, t]
            for t in range(used):
                b[t] ^= reps[i, t]
    return -1


@njit
def system(s, data, order, maximum):
    cols, labels, weights, d = data
    nw = cols.shape[1]
    ech = np.empty((d, nw), np.uint64)
    reps = np.empty((d, nw), np.uint64)
    taken = np.zeros(d, np.uint8)
    piv = np.empty(d, np.int32)
    a = np.empty(nw, np.uint64)
    b = np.empty(nw, np.uint64)
    residual = np.zeros(nw, np.uint64)
    answer = np.zeros(nw, np.uint64)
    for i in range(d):
        if s[i]:
            residual[i >> 6] ^= bit(i)
    lead = reduce_col(residual, answer, ech, reps, taken, 0, 0)
    rank = 0
    m = 0
    free = np.empty(maximum, np.int32)
    masks = np.empty((maximum, nw), np.uint64)
    heads = np.full(d, -1, np.int32)
    links = np.empty(maximum, np.int32)
    used = 0
    steps = 0
    for at, v in enumerate(order):
        if lead < 0 and at >= maximum:
            break
        steps += 1
        a[:] = cols[v, :]
        b[:] = 0
        h = reduce_col(a, b, ech, reps, taken, 0, used)
        if h >= 0:
            b[rank >> 6] ^= bit(rank)
            piv[rank] = v
            rank += 1
            used = (rank + 63) >> 6
            ech[h, :] = a
            reps[h, :] = b
            taken[h] = 1
            if h == lead:
                lead = reduce_col(residual, answer, ech, reps, taken, h >> 6, used)
        elif m < maximum:
            last = used - 1
            while last >= 0 and b[last] == 0:
                last -= 1
            if last >= 0:
                high = b[last] >> _U(32)
                if high:
                    i = last * 64 + 32 + math.frexp(float(high))[1] - 1
                else:
                    i = last * 64 + math.frexp(float(b[last]))[1] - 1
                links[m], heads[i] = heads[i], m
                masks[m, :] = b
                free[m] = v
                m += 1
    pl = labels[piv[:rank]]
    pw = weights[piv[:rank]]
    logical = _U(0)
    cost = 0.0
    for j in range(rank):
        if get(answer, j):
            logical ^= pl[j]
            cost += pw[j]
    return (
        lead,
        steps,
        logical,
        cost,
        answer,
        piv[:rank],
        pw,
        pl,
        heads[:rank],
        links[:m],
        masks[:m, :],
        free[:m],
    )


@njit(inline="always")
def addmass(a, b):
    return min(a, b) - math.log1p(math.exp(-abs(a - b)))


@njit
def select(cost, ids, n, k):
    left = 0
    right = n - 1
    while left < right:
        i, j = left, right
        pivot = cost[ids[(i + j) // 2]]
        while i <= j:
            while cost[ids[i]] < pivot:
                i += 1
            while cost[ids[j]] > pivot:
                j -= 1
            if i <= j:
                ids[i], ids[j] = ids[j], ids[i]
                i += 1
                j -= 1
        if k <= j:
            right = j
        elif k >= i:
            left = i
        else:
            break


@njit
def cosets(info, data, width, factor, marks, all_paths, window):
    """Sweep cycle decisions once. A survivor represents disjoint prefixes of free bits.

    Score is the negative log mass of the zero-extended prefixes. The unsettled
    pivot discount is only for pruning. The mask forces all supplied proposals
    to survive, even when several share a prefix or merge to one state.
    """
    _, _, base, ecost, start, piv, pw, pl, heads, links, masks, free = info
    _, labels, weights, d = data
    nw = len(start)
    tabsize = 8
    while tabsize < width * 8:
        tabsize *= 2
    table = np.full(tabsize, -1, np.int32)
    slots = np.empty(2 * width, np.int32)
    ids = np.empty(2 * width, np.int32)
    states = np.zeros((width, nw), np.uint64)
    state2 = np.empty((2 * width, nw), np.uint64)
    labs = np.empty(width, np.uint64)
    lab2 = np.empty(2 * width, np.uint64)
    paths = np.empty(width, np.uint64)
    path2 = np.empty(2 * width, np.uint64)
    val = np.empty(width)
    val2 = np.empty(2 * width)
    unpaid = np.empty(width)
    unpaid2 = np.empty(2 * width)
    rank = np.empty(2 * width)
    count = 1
    val[0] = ecost
    unpaid[0] = ecost * (1.0 - factor)
    labs[0] = base
    states[0] = start
    paths[0] = all_paths
    touched = np.zeros(len(piv), np.uint8)
    nodes = np.empty(len(piv), np.int32)
    outputs = {_U(base): 1.0e100}
    end_best = ecost
    work = 0
    for i in range(len(piv) - 1, -1, -1):
        m = heads[i]
        if m < 0 and not touched[i]:
            if get(start, i):
                for a in range(count):
                    unpaid[a] -= (1.0 - factor) * pw[i]
                    states[a, i >> 6] ^= bit(i)
            continue
        while True:
            cap = 1 + (i >> 6)
            flip = _U(0)
            degree = 0
            c = 0.0
            chosen = _U(0)
            last = m < 0
            if m >= 0:
                u = free[m]
                chosen = marks[u]
                flip = labels[u]
                c = weights[u]
                for word in range(cap):
                    left = masks[m, word]
                    while left:
                        h = word * 64 + lowindex(left)
                        flip ^= pl[h]
                        nodes[degree] = h
                        degree += 1
                        touched[h] = 1
                        left &= left - _U(1)
                last = links[m] < 0
            n = 0
            for b in range(1 + int(m >= 0)):
                for a in range(count):
                    score = val[a]
                    pending = unpaid[a]
                    lab = labs[a]
                    if b:
                        keep = paths[a] & chosen
                        change = 0.0
                        lab ^= flip
                        for z in range(degree):
                            j = nodes[z]
                            change += -pw[j] if get(states[a], j) else pw[j]
                        score += c + change
                        pending += change * (1.0 - factor)
                        for j in range(cap):
                            state2[n, j] = states[a, j] ^ masks[m, j]
                    else:
                        keep = paths[a] & (~chosen)
                        for j in range(cap):
                            state2[n, j] = states[a, j]
                    if last and get(state2[n], i):
                        pending -= (1.0 - factor) * pw[i]
                        state2[n, i >> 6] ^= bit(i)
                    key = lab
                    for j in range(cap):
                        key = (key ^ state2[n, j]) * _U(0x9E3779B97F4A7C15)
                    key = (key ^ (key >> _U(29))) * _U(0xBF58476D1CE4E5B9)
                    z = int(np.int64((key ^ (key >> _U(32))) & _U(tabsize - 1)))
                    while table[z] >= 0:
                        old = table[z]
                        if lab == lab2[old]:
                            same = True
                            for q in range(cap):
                                if state2[old, q] != state2[n, q]:
                                    same = False
                                    break
                            if same:
                                break
                        z = (z + 1) & (tabsize - 1)
                    if table[z] >= 0:
                        old = table[z]
                        val2[old] = addmass(val2[old], score)
                        path2[old] |= keep
                    else:
                        val2[n] = score
                        unpaid2[n] = pending
                        path2[n] = keep
                        lab2[n] = lab
                        table[z] = n
                        slots[n] = z
                        ids[n] = n
                        n += 1
            floor = 1.0e100
            for j in range(n):
                table[slots[j]] = -1
                priority = val2[j] - unpaid2[j]
                floor = min(floor, priority)
                end_best = min(end_best, val2[j])
                rank[j] = -1.0e100 if path2[j] else priority
            if n > width:
                select(rank, ids, n, width - 1)
            count = 0
            for a in range(n):
                x = ids[a]
                if a < width and rank[x] <= floor + window:
                    val[count] = val2[x]
                    unpaid[count] = unpaid2[x]
                    paths[count] = path2[x]
                    labs[count] = lab2[x]
                    for j in range(cap):
                        states[count, j] = state2[x, j]
                    count += 1
                elif val2[x] <= end_best + 24.0:
                    # Abandon further branching, but retain the zero extension.
                    k = lab2[x]
                    outputs[k] = addmass(outputs.get(k, 1.0e100), val2[x])
            work += n
            if last:
                break
            m = links[m]
    complete = _U(0)
    for a in range(count):
        complete |= paths[a]
        k = labs[a]
        outputs[k] = addmass(outputs.get(k, 1.0e100), val[a])
    assert complete == all_paths
    lab = base
    best = second = 1.0e100
    for k in outputs:
        f = outputs[k]
        if f < best or (f == best and k < lab):
            second = best
            best = f
            lab = k
        elif f < second:
            second = f
    return lab, best, min(second - best, 1e6), work, len(outputs)


@njit
def contract(s, data, order, maximum, width, factor, marks, all_paths, window):
    info = system(s, data, order, maximum)
    lab, cost, gap, work, count = cosets(info, data, width, factor, marks, all_paths, window)
    return lab, cost, gap, work, count, info[2], info[3], info[0], info[1], len(info[9])


@njit
def core(s, idx, ptr, check):
    d = len(s)
    n = len(idx)
    degree = np.zeros(d, np.int32)
    col = np.zeros(d, np.int32)
    status = np.full(n, -1, np.int32)
    rhs = s.copy()
    for i, v in enumerate(idx):
        for j in range(ptr[v], ptr[v + 1]):
            h = check[j]
            col[h] ^= i
            degree[h] += 1
    stack = np.empty(d, np.int32)
    top = 0
    for h in range(d):
        if degree[h] == 1:
            stack[top] = h
            top += 1
    while top:
        top -= 1
        h = stack[top]
        if degree[h] == 0:
            continue
        i = col[h]
        v = idx[i]
        chosen = rhs[h]
        status[i] = chosen
        for j in range(ptr[v], ptr[v + 1]):
            z = check[j]
            col[z] ^= i
            rhs[z] ^= chosen
            degree[z] -= 1
            if degree[z] == 1:
                stack[top] = z
                top += 1
    # Construct CSR in ascending local-column order.
    size = 0
    edges = 0
    for h in range(d):
        if degree[h]:
            size += 1
            edges += degree[h]
    dest = np.empty(d, np.int32)
    chk = np.empty(size + 1, np.int32)
    bits = np.empty(size, np.uint8)
    chk[0] = 0
    k = 0
    for h in range(d):
        if degree[h]:
            dest[h] = chk[k]
            chk[k + 1] = chk[k] + degree[h]
            bits[k] = rhs[h]
            k += 1
    var = np.empty(edges, np.int32)
    active = np.flatnonzero(status < 0)
    for i, a in enumerate(active):
        v = idx[a]
        for j in range(ptr[v], ptr[v + 1]):
            h = check[j]
            var[dest[h]] = i
            dest[h] += 1
    return chk, var, bits, active, status


def reduced(model, s, idx, temp, gamma, iters, seed, nconv):

    chk, var, bits, active, status = core(s, idx, model.csc.indptr, model.csc.indices)
    z = np.where(status == 1, -32.0, 32.0)
    if not len(active):
        return idx[status == 1], z, 0, True
    sub = csr_matrix((np.ones(len(var), np.uint8), var, chk), shape=(len(bits), len(active)))
    indices = idx[active]
    pull = 1.0 + (temp - 1.0) * 0.5 * (model.degree[indices] - 1.0)
    scaled = model.w[indices] * temp * np.clip(pull, 0.85, 1.15)
    p = 1.0 / (1.0 + np.exp(scaled))
    bounds = (-0.20, 0.46) if gamma < 0.3 else (-0.21, 0.715)
    relay = RelayDecoderF64(
        sub,
        p,
        alpha=1.0,
        gamma0=gamma,
        pre_iter=24,
        num_sets=iters,
        set_max_iter=30,
        gamma_dist_interval=bounds,
        stop_nconv=nconv,
        seed=seed,
    )
    r = relay.decode_detailed(bits)
    status[active] = np.asarray(r.decoding, dtype=np.uint8)
    z[active] = np.clip(np.asarray(r.posterior_ratios), -32.0, 32.0)
    return idx[status == 1], z, r.iterations, r.success


@njit
def osd(s, data, order):
    result = system(s, data, order, 0)
    piv = result[5]
    ids = np.empty(len(piv), np.int32)
    count = 0
    for j in range(len(piv)):
        if get(result[4], j):
            ids[count] = piv[j]
            count += 1
    return result[0], result[1], ids[:count], result[2], result[3]


def support(m, adj, mark, order, best, limit, enrich):
    # Include every proposed mechanism, even one deep in the prior order.
    use = np.zeros(m.n, np.uint8)
    use[order[:limit]] = 1
    seed = np.flatnonzero(mark)
    use[seed] = 1
    if enrich:
        for i in seed:
            for j, k in adj[i][:enrich]:
                use[j] = use[k] = 1
    use[best] = 0
    return np.concatenate((best, order[use[order] != 0])).astype(np.int32, copy=False)


@njit
def near_pairs(info, data, limit, cutoff):
    """Report low-cost pairs sharing a positive-cost pivot, sorted by odds.

    A pair cancels every common pivot twice. Subtract its signed cost twice
    from the sum of the two single-cycle changes. All tests are on columns
    of the full physical detector matrix.
    """
    _, _, base, ecost, start, piv, pw, pl, heads, links, masks, free = info
    _, labels, weights, d = data
    size = min(len(free), limit)
    signed = np.empty(len(piv))
    counts = np.zeros(len(piv) + 1, np.int32)
    singles = np.empty(size)
    flip = np.empty(size, np.uint64)
    for i in range(len(piv)):
        signed[i] = (-1.0 if get(start, i) else 1.0) * pw[i]
    for j in range(size):
        u = free[j]
        c = weights[u]
        lab = labels[u]
        for word in range((len(piv) + 63) // 64):
            mask = masks[j, word]
            while mask:
                i = (word << 6) + lowindex(mask)
                counts[i + 1] += 1
                c += signed[i]
                lab ^= pl[i]
                mask &= mask - np.uint64(1)
        singles[j] = c
        flip[j] = lab
    offset = np.zeros(len(counts), np.int32)
    for j in range(1, len(counts)):
        offset[j] = offset[j - 1] + counts[j]
    end = offset.copy()
    prev = np.empty(offset[-1], np.int32)
    shared = np.zeros(size)
    seen = np.full(size, -1, np.int32)
    queue = np.empty(size, np.int32)
    # Keep one best switch per free bit, with a preference for a new label.
    left = np.empty(size, np.int32)
    right = np.empty(size, np.int32)
    costs = np.empty(size)
    change = np.empty(size, np.uint64)
    length = 0
    for j in range(size):
        top = 0
        for word in range((len(piv) + 63) // 64):
            mask = masks[j, word]
            while mask:
                i = (word << 6) + lowindex(mask)
                for a in range(offset[i], end[i]):
                    k = prev[a]
                    if seen[k] != j:
                        seen[k] = j
                        shared[k] = 0.0
                        queue[top] = k
                        top += 1
                    shared[k] += 2.0 * signed[i]
                prev[end[i]] = j
                end[i] += 1
                mask &= mask - np.uint64(1)
        best = cutoff
        arg = -1
        for a in range(top):
            k = queue[a]
            if shared[k] <= 0.0:
                continue
            delta = singles[j] + singles[k] - shared[k]
            if flip[j] == flip[k] and delta >= -1.0e-7:
                continue
            if delta < best:
                best = delta
                arg = k
        if arg >= 0:
            left[length] = arg
            right[length] = j
            costs[length] = best
            change[length] = flip[arg] ^ flip[j]
            length += 1
    return left[:length], right[:length], costs[:length], change[:length]


@njit
def protect_pairs(info, data, marks, npaths, trials, cutoff, pair_limit):
    left, right, cost, labels = near_pairs(info, data, trials, cutoff)
    free = info[11]
    order = np.argsort(cost, kind="mergesort")
    old = npaths
    for i in order:
        if npaths == min(63, old + pair_limit):
            break
        b = bit(npaths)
        marks[free[left[i]]] |= b
        marks[free[right[i]]] |= b
        npaths += 1
    return (np.uint64(1) << np.uint64(npaths)) - np.uint64(1), len(order)


@njit
def joint(s, data, order, maximum, width, factor, marks, npaths, window, trials):
    info = system(s, data, order, maximum)
    flags, pairs = protect_pairs(info, data, marks, npaths, trials, 10.0, min(24, width - npaths))
    lab, cost, gap, work, count = cosets(info, data, width, factor, marks, flags, window)
    return lab, cost, gap, work, count, info[2], info[3], info[0], info[1], len(info[9]), pairs


def probe(m, s, pool, order, metric, size, how_many):
    if not pool:
        return
    seed = min(pool, key=lambda idx: m.w[idx].sum())
    fixed = np.zeros(m.n, np.uint8)
    fixed[seed] = 1
    idx = order[:size]
    chk, var, bits, live, status = core(s, idx, m.csc.indptr, m.csc.indices)
    if not len(live):
        return
    active = idx[live]
    keep = idx[status == 1]
    # Probe disagreements with strong messages first, then uncertain bits.
    slack = np.where(fixed[active], -1.0, 1.0) * metric[active]
    trial_order = ranking(slack)
    prior = m.w[active].copy()
    count = 0
    for v in trial_order:
        if count == how_many:
            break
        j = active[v]
        # Alternate removing a proposed event and forcing a competitor.
        if (count % 2) == 0 and not fixed[j] and slack[v] > 0.0:
            continue
        take = not fixed[j]
        rhs = s.copy()
        if take:
            ptr = m.csc.indptr
            rhs[m.csc.indices[ptr[j] : ptr[j + 1]]] ^= 1
        prior[v] = -32.0 if take else 32.0
        q, r = post(bits, (chk, var, prior), 8, 0.35, 1.0, 1.0, count & 1)
        prior[v] = m.w[j]
        q[v] = 100.0
        byscore = ranking(q)
        use = active[byscore[byscore != v]]
        trial = np.concatenate((keep, use))
        lead, step, selected, label, cost = osd(rhs, m.repr, trial)
        if lead < 0:
            if take:
                selected = np.append(selected, j)
            pool.append(selected)
        count += 1


class Proposals:
    def __init__(self, m, dem):
        self.m = m
        m.csc = m.H.tocsc()
        degree = np.diff(m.csc.indptr)
        m.degree = degree / max(1.0, degree.mean())
        self.adj = triangles(m)
        for group in self.adj:
            group.sort(key=lambda pair: m.w[pair[0]] + m.w[pair[1]])
        self.g, self.atoms = lift(m, expand(m, dem, self.adj))

    def lifted(self, s):
        rhs = np.zeros(self.m.nd + len(self.atoms), np.uint8)
        rhs[len(self.atoms) :] = s
        a, b = post(rhs, self.g, 10, 0.35, 1.0, 1.0, 0)
        return a[: self.m.n], b[: self.m.n]

    def by_order(self, s, order, pool):
        lead, step, idx, lab, cost = osd(s, self.m.repr, order)
        if lead < 0:
            pool.append(idx)
        return step

    def relay(self, s, order, pool, size, temp, gamma, iters, seed, nconv):
        m = self.m
        idx = order[:size]
        ids, z, steps, ok = reduced(m, s, idx, temp, gamma, iters, seed, nconv)
        if ok:
            e = np.zeros(m.n, np.uint8)
            e[ids] = 1
            if np.array_equal((m.H @ e) % 2, s):
                pool.append(ids)
        if np.all(np.isfinite(z)):
            self.by_order(s, idx[ranking(z)], pool)
        return ok, steps

    def combine(self, s, pool, order, size, width, factor, enrich, window):
        m = self.m
        mark = np.zeros(m.n, np.uint64)
        best = None
        lo = float("inf")
        for k, idx in enumerate(pool):
            mark[idx] |= np.uint64(1 << k)
            cost = m.w[idx].sum()
            if cost < lo:
                lo = cost
                best = idx
        ids = support(m, self.adj, mark, order, best, size, enrich)
        flags = np.uint64((1 << len(pool)) - 1)
        return contract(s, m.repr, ids, len(ids), width, factor, mark, flags, window)

    def with_pairs(self, s, pool, order, size, width, factor, enrich, window, trials):
        m = self.m
        mark = np.zeros(m.n, np.uint64)
        best = None
        lo = float("inf")
        for k, idx in enumerate(pool):
            mark[idx] |= np.uint64(1 << k)
            cost = m.w[idx].sum()
            if cost < lo:
                lo = cost
                best = idx
        ids = support(m, self.adj, mark, order, best, size, enrich)
        return joint(s, m.repr, ids, len(ids), width, factor, mark, len(pool), window, trials)

    def predict(self, s):
        m = self.m
        a, q = post(s, m.bp, 6, 0.35, 1.0, 1.0, 0)
        direct = ranking(a)
        pool = []
        step = self.by_order(s, direct, pool)
        if not pool:
            return 0
        if m.no > 64:
            # One valid physical correction gives a coherent multiword label.
            out = 0
            for v in pool[0]:
                out ^= m.obs[v]
            return out
        self.by_order(s, ranking(q), pool)
        b, z = self.lifted(s)
        self.by_order(s, ranking(b), pool)
        metric = 0.6 * a + 0.4 * b
        order = ranking(metric)
        pace = self.by_order(s, order, pool)
        budget = 400 + 10 * int(s.sum())
        size = max(pace, budget)
        # Relay acts only on a closed set of columns spanning this syndrome.
        # All final scores use the original merged model's prior, independent of proposal temperature.
        if not m.graph:
            self.relay(s, order, pool, size, 1.0, 0.35, 6, 0, 1)
        return self.refine(s, pool, direct, step, order, size, metric)

    def refine(self, s, pool, direct, step, order, size, metric):
        # The second schedule has a cooler or warmer proposal distribution.
        # It never changes the mass used for the final comparison.
        if not self.m.graph:
            self.relay(s, direct, pool, max(step, size + size // 2), 0.9, 0.55, 9, 13, 2)
        first = self.combine(s, pool, order, size, 80, 0.65, 3, 11.0)
        # The gap is a search heuristic. Check disagreement as well, since
        # an undiscovered logical class can make an apparent gap misleading.
        best = first[0]
        if first[2] >= 6.0 and first[6] - first[1] < 4.0:
            agree = True
            for ids in pool:
                if int(np.bitwise_xor.reduce(self.m.l[ids])) != int(best):
                    agree = False
                    break
            if agree:
                return best
        if self.m.graph:
            self.relay(s, direct, pool, max(step, size + size // 2), 0.9, 0.55, 9, 13, 2)
        self.relay(s, order, pool, 2 * size, 1.15, 0.1, 12, 29, 2)
        # Intervene on individual fault decisions to discover corrections
        # that require more than one low-priority column to change.
        probe(self.m, s, pool, order, metric, size, 8)
        return self.with_pairs(s, pool, order, size * 2, 256, 0.65, 7, 13.0, 900)[0]


class Compiled(sinter.CompiledDecoder):
    def __init__(self, dem):
        m = self.model = Model(dem)
        if m.n:
            self.search = Proposals(m, dem)
            # Compile both parity-basis and relay-core kernels before the timed batch.
            dummy = np.zeros(m.nd, np.uint8)
            self.search.predict(dummy)
            small = np.arange(min(m.n, 8), dtype=np.int32)
            self.search.with_pairs(dummy, [small[:0]], small, 8, 8, 0.65, 0, 10.0, 8)
            core(dummy, np.arange(min(2, m.n), dtype=np.int32), m.csc.indptr, m.csc.indices)

    def decode_shots_bit_packed(self, *, bit_packed_detection_event_data):
        data = bit_packed_detection_event_data
        m = self.model
        nbytes = (m.no + 7) // 8
        out = np.zeros((len(data), nbytes), np.uint8)
        for i, row in enumerate(data):
            value = m.single.get(row.tobytes())
            if value is None and m.n:
                syndrome = np.unpackbits(row, bitorder="little")[: m.nd]
                value = self.search.predict(syndrome)
            if value:
                out[i] = np.frombuffer(int(value).to_bytes(nbytes, "little"), np.uint8)
        return out


class ActiveCosetDecoder(sinter.Decoder):
    def compile_decoder_for_dem(self, *, dem):
        return Compiled(dem)


decoder = ActiveCosetDecoder()
