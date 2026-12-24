"""Why the search at 7 rounds covers every larger number of rounds. python rounds.py  (about half a minute)

Put the detectors in layers 0 to R, by the round they are taken in. This checks on the models that

1. every mechanism lights detectors of at most two consecutive layers, and at least one detector;
2. the mechanisms of layers 0 to 5 are the same for 7, 8 and 9 rounds, so are those of the last 6 layers, counted from
   the end, and those of any 6 layers that touch neither end are the same after a shift in time.

Take a smallest undetected logical error of at most 5 mechanisms, in R > 7 rounds. It cannot be split into two parts that
share no detector, or one part would be a smaller one. So its mechanisms are linked by shared detectors, and by 1 they
lie within 6 consecutive layers. There are R + 1 > 8, so they touch at most one end. By 2 the same error exists in 7 rounds,
where the search finds none."""
from chamon_memory import fixed_sets, memory, sites
from exact_distance import mechanisms

ABC, M = (3, 3, 3), len(sites((6, 6, 6))[1])


def layered(basis, rounds):
    """{((layer, place), ...): observables}, with place counted within a layer."""
    a = len(fixed_sets(ABC, basis))
    where = [(0, i) for i in range(a)] + [(r, i) for r in range(1, rounds) for i in range(M)] + [(rounds, i) for i in range(a)]
    out = {}
    for d, o, _ in mechanisms(memory(ABC, rounds, basis, 1e-3).detector_error_model()):
        key = frozenset(where[i] for i in d)
        assert d and key not in out
        out[key] = o
    return out


def window(model, first, last):
    """The mechanisms that lie within these layers, with layers counted from `first`."""
    return {(frozenset((r - first, i) for r, i in d), o) for d, o in model.items() if all(first <= r <= last for r, _ in d)}


if __name__ == "__main__":
    for basis in "XZ":
        models = {r: layered(basis, r) for r in (7, 8, 9)}
        for r, model in models.items():
            assert all(max(l for l, _ in d) - min(l for l, _ in d) <= 1 for d in model)
            assert window(model, 0, 5) == window(models[7], 0, 5)
            assert window(model, r - 5, r) == window(models[7], 2, 7)
            assert all(window(model, f, f + 5) == window(models[7], 1, 6) for f in range(1, r - 5))
        print(f"{basis}: the models of 7, 8 and 9 rounds agree on every 6 layers")
