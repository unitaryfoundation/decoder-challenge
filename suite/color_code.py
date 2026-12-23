"""The superdense syndrome circuit of the triangular 6.6.6 color code, for suite/build.py (issue #181).

A memory experiment on the [[(3d^2+1)/4, 1, d]] code. The circuit is the superdense one of Gidney and Jones,
"New circuits for an open source color code" (arXiv:2312.08813). It is written here from their generator,
`superdense_color_code_X` and `_Z` of github.com/quantumlib/chromobius (tools/gen_circuits at v1.1.1, commit
efae0325e4a8fc13be981434d38e499aa06b989f, Apache-2.0), which needs packages this repository does not pin. Under
one noise model, the two give the same error model, except that X memory reads its observable along the
triangle's base here, as Z memory does in both. The other differences are the noise, which is the suite's
recipe here, and the numbering. Theirs also measures one ancilla once more in X memory, just before its reset.

Each hexagon has two ancillas, side by side: the left one, in X, measures its X check and the right one its Z
check. A CX entangles them first, so both checks are read in one pass of 8 CX layers. The Z outcomes come out
mixed: a round leaves each Z check equal to the product of the outcomes above and below it. The detectors undo
that. The last round runs the CX layers backwards, which mixes the X outcomes of that round instead, and it
measures the data qubits in the same layer as the ancillas.

The noise is the qLDPC Code Challenge's uniform recipe, as in every other circuit of the suite: after each
layer, a flip on every reset and measurement, DEPOLARIZE2 on every CX and DEPOLARIZE1 on every data qubit the
layer leaves idle, all at one rate. Idle ancillas get none, as there.

Every detector has the coordinates (x, y, round, c), where c is 0, 1 or 2 for a red, green or blue X check and
3, 4 or 5 for a Z check: the convention chromobius reads.
"""

import stim

# The CX layers of a round, as (control, target) offsets from the X ancilla of a hexagon and from its Z ancilla.
LAYERS = [([(0, 0), (1, 0)], None),
          ([(0, 1), (0, 0)], [(0, 1), (0, 0)]),
          ([(-1, 0), (0, 0)], [(1, 0), (0, 0)]),
          ([(0, -1), (0, 0)], [(0, -1), (0, 0)]),
          ([(0, 0), (0, 1)], [(0, 0), (0, 1)]),
          ([(0, 0), (-1, 0)], [(0, 0), (1, 0)]),
          ([(0, 0), (0, -1)], [(0, 0), (0, -1)]),
          ([(0, 0), (1, 0)], None)]


def layout(distance):
    """{the X ancilla (x, y) of each check: its data qubits}. The Z ancilla is at (x + 1, y), and y % 3 the color."""
    width, tiles = 2 * distance - 1, {}
    for x in range(-1, width, 2):
        for y in range((x // 2) % 2, width, 2):
            around = [(x - 1, y), (x, y + 1), (x + 1, y + 1), (x + 2, y), (x + 1, y - 1), (x, y - 1)]
            data = [(a, b) for a, b in around if a >= 0 and b >= 0 and 2 * b <= 3 * min(a, width - a)]
            if len(data) >= 4:
                tiles[x, y] = data
    return tiles


def superdense(basis, p, distance, rounds):
    """The memory circuit in `basis`, X or Z, with the uniform noise at rate p."""
    if distance < 3 or distance % 2 == 0 or rounds < 2:
        raise ValueError("a superdense color code needs an odd distance of 3 or more, and 2 rounds or more")
    tiles = layout(distance)
    xs, zs = sorted(tiles), sorted((x + 1, y) for x, y in tiles)
    data = sorted({q for qs in tiles.values() for q in qs})
    index = {q: i for i, q in enumerate(data + xs + zs)}
    c, records = stim.Circuit(), {}
    for q, i in index.items():
        c.append("QUBIT_COORDS", [i], q)

    def on(qubits):
        return [index[q] for q in qubits]

    def reset(gate, qubits):
        c.append(gate, on(qubits))
        c.append("Z_ERROR" if gate == "RX" else "X_ERROR", on(qubits), p)

    def measure(gate, qubits, r):
        c.append(gate, on(qubits), p)
        for q in qubits:
            records[q, r] = len(records)

    def idle(busy=()):
        still = [q for q in data if q not in busy]
        if still:
            c.append("DEPOLARIZE1", on(still), p)

    def annotate(name, keys, arg):
        c.append(name, [stim.target_rec(records[k] - len(records)) for k in keys], arg)

    def mixed(q, r):
        """The outcomes of round r whose product is the check of ancilla q, in the basis that the round mixes."""
        x, y = q
        return [(a, r) for a in ((x, y - 2) if y else q, (x, y + 2)) if a in index]

    memory, last = "R" if basis == "Z" else "RX", rounds - 1
    for r in range(rounds):
        reset("RX", xs)
        reset("R", zs)
        if r == 0:
            reset(memory, data)
        else:
            idle()
        for from_x, from_z in LAYERS[::-1 if r == last else 1]:
            c.append("TICK")
            pairs = [((x + a, y + b), (x + e, y + f)) for ancillas, offsets in ((xs, from_x), (zs, from_z)) if offsets
                     for x, y in ancillas for (a, b), (e, f) in [offsets]]
            pairs = [q for pair in pairs if pair[0] in index and pair[1] in index for q in pair]
            c.append("CX", on(pairs))
            c.append("DEPOLARIZE2", on(pairs), p)
            idle(set(pairs))
        c.append("TICK")
        measure("MX", xs, r)
        measure("M", zs, r)
        if r == last:
            measure("M" if basis == "Z" else "MX", data, r)
        else:
            idle()
        for ancillas, own in ((xs, "X"), (zs, "Z")):
            for q in ancillas:
                color = q[1] % 3 + (3 if own == "Z" else 0)
                if r or own == basis:
                    before = [] if r == 0 else mixed(q, r - 1) if own == "Z" else [(q, r - 1)]
                    annotate("DETECTOR", [*before, (q, r)], (*q, r, color))
                if r == last and own == basis:
                    after = mixed(q, r) if own == "X" else [(q, r)]
                    check = tiles[q if own == "X" else (q[0] - 1, q[1])]
                    annotate("DETECTOR", [*after, *((d, r) for d in check)], (*q, rounds, color))
        # The observable is the data qubits along the base, y = 0, and the outcomes that each round mixes into it.
        if basis == "Z" and r != last or basis == "X" and r == last:
            annotate("OBSERVABLE_INCLUDE", [(q, r) for q in (zs if basis == "Z" else xs) if q[1] <= 1], 0)
        if r == last:
            annotate("OBSERVABLE_INCLUDE", [(q, r) for q in data if q[1] == 0], 0)
        else:
            c.append("TICK")
    return c
