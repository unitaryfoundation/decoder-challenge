"""Write a model for faults.cpp. python exact_distance.py OUT chamon A,B,C BASIS ROUNDS [ORDER] | OUT subsystem L BASIS ROUNDS

ORDER is the order of the six gate layers, such as +y,+x,+z,-z,-x,-y; the default is chamon_memory.ORDER.

For Chamon's code this uses the translation-symmetric detector set (fixed_sets(..., every=True), which detects exactly
the same errors) to mark one mechanism of each translation orbit with "*". The symmetry is checked on that model: every
translation must map its set of mechanisms, with their probabilities, onto itself. The circuit's own detectors are written."""
import sys


def mechanisms(dem):
    for e in dem.flattened():
        if e.type == "error":
            det, obs = set(), 0
            for t in e.targets_copy():
                if t.is_relative_detector_id():
                    det ^= {t.val}
                elif t.is_logical_observable_id():
                    obs ^= 1 << t.val
            yield frozenset(det), obs, e.args_copy()[0]


def translations(abc, basis, rounds):
    """The detector permutation of each generator of the even translations, for memory(..., every=True)."""
    from chamon_memory import fixed_sets, sites
    D = tuple(2 * x for x in abc)
    odd = sites(D)[1]
    ix = {s: i for i, s in enumerate(odd)}
    sets = fixed_sets(abc, basis, True)
    at = {frozenset(s): i for i, s in enumerate(sets)}
    m, a = len(odd), len(sets)
    for g in ((1, 1, 0), (0, 1, 1), (2, 0, 0)):
        f = [ix[tuple((x + y) % z for x, y, z in zip(s, g, D))] for s in odd]
        h = [at[frozenset(f[i] for i in s)] for s in sets]
        yield h + [a + r * m + f[i] for r in range(rounds - 1) for i in range(m)] + [a + (rounds - 1) * m + x for x in h]


def orbits(mech, perms):
    """One detector set of each orbit. Raises if a permutation does not preserve the model."""
    prob = {d: p for d, _, p in mech}
    assert len(prob) == len(mech), "two mechanisms with the same detectors"
    left, reps = set(prob), []
    for d in prob:
        if d not in left:
            continue
        reps.append(d)
        todo = [d]
        left.discard(d)
        while todo:
            x = todo.pop()
            for g in perms:
                y = frozenset(g[i] for i in x)
                assert y in prob and abs(prob[y] - prob[x]) < 1e-12, "not a symmetry of the model"
                if y in left:
                    left.discard(y)
                    todo.append(y)
    return set(reps)


if __name__ == "__main__":
    out, kind, size, basis, rounds = sys.argv[1:6]
    reps = set()
    if kind == "chamon":
        from chamon_memory import ORDER, fixed_sets, memory, sites
        order = tuple(sys.argv[6].split(",")) if len(sys.argv) > 6 else ORDER
        chamon_checks = lambda abc: len(sites(tuple(2 * x for x in abc))[1])
        abc = tuple(map(int, size.split(",")))
        mech = list(mechanisms(memory(abc, int(rounds), basis, 1e-3, order, every=True).detector_error_model()))
        reps = orbits(mech, list(translations(abc, basis, int(rounds))))
        print(len(mech), "mechanisms,", len(reps), "orbits")
        # back to the circuit's own detectors, a subset of the symmetric ones with the same span: a smaller search table
        full, own = fixed_sets(abc, basis, True), fixed_sets(abc, basis)
        a, bulk = len(full), (int(rounds) - 1) * chamon_checks(abc)
        keep = [full.index(s) for s in own]
        keep = keep + list(range(a, a + bulk)) + [a + bulk + i for i in keep]
        new = {d: i for i, d in enumerate(keep)}
        cut = lambda d: frozenset(new[x] for x in d if x in new)
        assert len({cut(d) for d, _, _ in mech}) == len(mech)
        mech, reps = [(cut(d), o, p) for d, o, p in mech], {cut(d) for d in reps}
        plain = memory(abc, int(rounds), basis, 1e-3, order).detector_error_model()
        assert {(d, o) for d, o, _ in mech} == {(d, o) for d, o, _ in mechanisms(plain)}
    else:
        from memory import memory
        mech = list(mechanisms(memory(int(size), int(rounds), basis, 1e-3).detector_error_model()))
    with open(out, "w") as f:
        for d, o, _ in mech:
            f.write(("*" if d in reps else "") + " ".join(map(str, [o, *sorted(d)])) + "\n")
