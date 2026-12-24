"""Bounds on the circuit distance, noisy ends included. python distance.py subsystem L | chamon A,B,C

upper: a lightest logical operator of the code, as data errors before the last round, that the full circuit does not detect
and that flips an observable. For the subsystem code the lower bound is memory.distance_bound, a proof by shortest path.
For Chamon's code it is the complete search of faults.cpp (see REPORT.md)."""
import sys


def upper(circuit, code, w):
    """(weight, operator) of an undetected logical error among the logical operators of weight at most w, or None."""
    c = circuit.without_noise().flattened()
    at = [i for i, x in enumerate(c) if x.name == "RX"][-1]  # the data are idle while the last round's ancillas reset
    at = [i for i, x in enumerate(c) if x.name == "TICK" and i < at][-1]
    for e in code.light_logicals(w, 4 * code.n, 30):
        d = c[:at]
        for q in range(code.n):
            pauli = "IXZY"[(e[0] >> q & 1) | (e[1] >> q & 1) << 1]
            if pauli != "I":
                d.append(pauli + "_ERROR", [q], 1)
        d += c[at:]
        det, obs = d.compile_detector_sampler().sample(1, separate_observables=True)
        if not det.any() and obs.any():
            return (e[0] | e[1]).bit_count(), " ".join(f"{'_XZY'[(e[0] >> q & 1) | (e[1] >> q & 1) << 1]}{q}" for q in range(code.n) if (e[0] | e[1]) >> q & 1)
    return None


if __name__ == "__main__":
    kind, size = sys.argv[1:]
    if kind == "subsystem":
        from codes import y_fixed_subsystem
        from memory import distance_bound, memory
        L = int(size)
        code, make, w = y_fixed_subsystem(L)[0], lambda b, **kw: memory(L, L, b, 1e-3, **kw), L
    else:
        from chamon_memory import memory
        from codes import chamon
        abc = tuple(map(int, size.split(",")))
        code, w = chamon(*abc), 2 * min(abc)
        make = lambda b: memory(abc, w, b, 1e-3)
    for b in "XZ":
        c = make(b)
        low = f"lower bound (value, exact) {distance_bound(make(b, pure_only=True))}; " if kind == "subsystem" else ""
        print(f"{kind} {size} basis {b}: {c.num_detectors} detectors; {low}upper bound {upper(c, code, w)}", flush=True)
