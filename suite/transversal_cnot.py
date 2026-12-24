"""A transversal CNOT between two rotated surface codes, for suite/build.py (issue #182).

Two [[d^2, 1, d]] blocks, control and target, are prepared in the same basis and run `before` rounds of syndrome
extraction. One layer of d^2 CX, from each data qubit of the control to the same one of the target, is the logical
CNOT. Then come `after` rounds, and every data qubit is measured in the basis it was prepared in. This is the
setting of Sahay, Lin, Huang, Brown and Puri, "Error correction of transversal CNOT gates for scalable surface
code computation" (arXiv:2408.01393), who take d rounds on each side. The code here is our own.

The basis Z circuit starts in |00> and reads both logical Zs, so it fails when an X error is misjudged. The basis X
circuit starts in |++> and reads both logical Xs. Observable 0 is the control's and observable 1 the target's. The
gate copies X errors from control to target and Z errors from target to control. So in basis Z the control is a
memory that the target also depends on, and in basis X the target is.

The gate turns a Z check of the target into its product with the control's, and an X check of the control into its
product with the target's. The first detector of such a check after the gate therefore compares it with the last
outcomes of both blocks, as in Cain et al., "Correlated decoding of logical algorithms with transversal gates"
(arXiv:2403.03272). A measurement error in one of those last outcomes flips three detectors, over both blocks. It
is no combination of the model's edges, so stim cannot decompose the model. Among the matching baselines,
BeliefMatching and EBP + PyMatching refuse it, and PyMatching ignores every error with more than two detectors.

Each block's rounds are those of the suite's own surface code circuits, layer by layer, and so is the noise: after
each layer, a flip on every reset and measurement, DEPOLARIZE2 on every CX and DEPOLARIZE1 on every data qubit the
layer leaves idle, all at one rate. The gate is one more layer. Without it, each block has the error model of the
suite's memory circuit for as many rounds.

Every detector has the coordinates (x, y, round, c): the check's place, in units where data qubits are at whole
numbers, and c is 0 for an X check of the control, 1 for a Z check of the control, 2 and 3 for the target's.
"""

import stim

# The data qubits of a check, as (row, column) from its top left one, in the order its CX layers reach them.
ORDER = {"X": [(0, 0), (1, 0), (0, 1), (1, 1)], "Z": [(0, 0), (0, 1), (1, 0), (1, 1)]}


def layout(distance):
    """{"X": checks, "Z": checks}, each check the (row, column) of its top left corner, in reading order.

    The corner of a check on an edge can lie outside the patch: such a check has two data qubits. The X checks of
    weight two are on the left and right edges and the Z ones at the top and bottom, so the last row is a logical X
    and the last column a logical Z."""
    d, inner = distance, range(distance - 1)
    return {"X": [(r, c) for r in inner for c in range(-1, d) if (r + c) % 2 == 0],
            "Z": [(r, c) for r in range(-1, d) for c in inner if (r + c) % 2]}


def surface(basis, p, distance, before, after):
    """The circuit in `basis`, X or Z, with the uniform noise at rate p."""
    if distance < 3 or distance % 2 == 0 or before < 1 or after < 1:
        raise ValueError("a transversal CNOT needs an odd distance of 3 or more, and a round or more on each side")
    d, checks, blocks = distance, layout(distance), (0, 1)
    data = [(b, "D", (r, c)) for b in blocks for r in range(d) for c in range(d)]
    ancillas = {kind: [(b, kind, t) for b in blocks for t in checks[kind]] for kind in "XZ"}
    index = {q: i for i, q in enumerate(data + ancillas["X"] + ancillas["Z"])}
    c, records = stim.Circuit(), {}
    # Drawn side by side, the target to the right of the control.
    for (b, kind, (row, col)), i in index.items():
        half = 0 if kind == "D" else 0.5
        c.append("QUBIT_COORDS", [i], (col + half + b * (d + 1), row + half))

    def layer(gate, qubits, r=None):
        """One layer, its noise and that of the data qubits it leaves idle."""
        targets = [index[q] for q in qubits]
        if len(c) > len(index):
            c.append("TICK")
        if gate in ("M", "MX"):
            c.append(gate, targets, p)
            records.update({(q, r): len(records) + i for i, q in enumerate(qubits)})
        else:
            c.append(gate, targets)
            c.append({"R": "X_ERROR", "RX": "Z_ERROR", "CX": "DEPOLARIZE2"}[gate], targets, p)
        idle = sorted({index[q] for q in data} - set(targets))
        if idle:
            c.append("DEPOLARIZE1", idle, p)

    def support(q):
        b, kind, (row, col) = q
        places = [(row + i, col + j) for i, j in ORDER[kind]]
        return [(b, "D", (i, j)) if 0 <= i < d and 0 <= j < d else None for i, j in places]

    def annotate(name, keys, arg):
        c.append(name, [stim.target_rec(records[k] - len(records)) for k in keys], arg)

    def detector(q, r, now):
        """The outcomes `now` of check q against the check's last ones, or its two factors' if the gate is between."""
        b, kind, (row, col) = q
        last = []
        if r > 0:
            last = [(q, r - 1)]
            if r == before and b == (0 if kind == "X" else 1):
                last.append(((1 - b, kind, (row, col)), r - 1))
        annotate("DETECTOR", [*last, *now], (col + 0.5, row + 0.5, r, 2 * b + (kind == "Z")))

    start, end = ("R", "M") if basis == "Z" else ("RX", "MX")
    layer(start, data)
    for r in range(before + after):
        if r == before:
            layer("CX", [q for place in data[:d * d] for q in (place, (1, *place[1:]))])
        for kind, prepare, measure in (("X", "RX", "MX"), ("Z", "R", "M")):
            layer(prepare, ancillas[kind])
            for i in range(4):
                pairs = [(q, support(q)[i]) for q in ancillas[kind] if support(q)[i]]
                layer("CX", [x for a, q in pairs for x in ((a, q) if kind == "X" else (q, a))])
            layer(measure, ancillas[kind], r)
        for q in ancillas["X"] + ancillas["Z"]:
            if r or q[1] == basis:
                detector(q, r, [(q, r)])
    rounds = before + after
    layer(end, data, rounds)
    for q in ancillas[basis]:
        detector(q, rounds, [(x, rounds) for x in support(q) if x])
    for b in blocks:
        line = [(b, "D", (i, d - 1) if basis == "Z" else (d - 1, i)) for i in range(d)]
        annotate("OBSERVABLE_INCLUDE", [(q, rounds) for q in line], b)
    return c
