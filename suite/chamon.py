"""Memory circuits of Chamon's code, which is not CSS, for suite/build.py (issue #198).

The reported-only task noncss-memory.108-12-6 uses them.

The code is that of Bravyi, Leemhuis and Terhal, "Topological order in an exactly solvable 3D spin model"
(arXiv:1006.4871), on a cubic torus of side `distance`: [[distance^3 / 2, 2 * distance, distance]], so distance 6
gives [[108, 12, 6]]. Sites are (x, y, z). Those with an even sum hold the data qubits. Each of the others holds a
check: X on its two neighbours along x, Y on the two along y and Z on the two along z. Every check mixes the three
Paulis, and no choice of a basis for each qubit makes the code CSS (scouting/noncss/noncss_proof.py).

Data qubits are all prepared, and at the end all measured, in X or all in Z. Each check has one ancilla. A round
prepares the ancillas in |+>, applies six layers of controlled Paulis, one per direction and the same for every
check, and measures the ancillas in X. ORDER is an order in which neighbouring checks do not disturb each other.

The preparation fixes no single check, only products of checks: those in which the two other Paulis cancel on every
qubit. In basis Z, Z itself may be left over, and the final measurement then gives the product's value once more.
Such products lie within one plane across the basis's axis. The first and last detectors are a basis of them, the
lightest there is; in between, each check has a detector per round. Some of the products multiply to the identity,
so some first detectors are combinations of others: 2 * distance of them. A task must name that count as its
"redundancy", because the qLDPC track's default is for CSS codes.

At distance 6 and 6 rounds the circuit distance is 6 in both bases. scouting/noncss/REPORT.md has the proof, by a
complete search for smaller logical errors in these circuits. Distance 4, [[32, 8, 4]], is for tests.

Noise is the suite's uniform recipe at one rate: a flip on every reset and measurement, DEPOLARIZE2 on every
two-qubit gate, and DEPOLARIZE1 on the data qubits while the ancillas are prepared and measured. No layer of gates
leaves a qubit idle.
"""

import itertools

import stim

AXES = "XYZ"  # the Pauli a check applies along each axis
ORDER = [(0, 1), (1, 1), (2, 1), (2, -1), (1, -1), (0, -1)]  # (axis, sign) of the six layers


def layout(distance):
    """(the sites of the data qubits, the sites of the checks), each in reading order."""
    sites = list(itertools.product(range(distance), repeat=3))
    return [s for s in sites if sum(s) % 2 == 0], [s for s in sites if sum(s) % 2]


def neighbour(site, axis, sign, distance):
    return tuple((x + sign * (i == axis)) % distance for i, x in enumerate(site))


def _echelon(rows):
    """{lowest bit: row}, an echelon basis of the span of integer bit masks."""
    basis = {}
    for x in rows:
        while x and x & -x in basis:
            x ^= basis[x & -x]
        if x:
            basis[x & -x] = x
    return basis


def _kernel(rows, size):
    """A basis of the bit masks of `size` bits that overlap each row evenly.

    Each vector has one bit of its own, and otherwise bits that the rows determine: the earliest possible ones."""
    basis, out = _echelon(rows), []
    for free in (1 << i for i in range(size) if 1 << i not in basis):
        v = free
        for low in sorted(basis, reverse=True):
            if (basis[low] & v).bit_count() % 2:
                v ^= low
        out.append(v)
    return out


def _span(vectors):
    out = [0]
    for v in vectors:
        out += [x ^ v for x in out]
    return out


def _lightest(vectors, fixed=()):
    """A basis of the span of `vectors` modulo that of `fixed`, greedily from the lightest vectors."""
    basis, out = _echelon(fixed), []
    for v in sorted(vectors, key=lambda v: (v.bit_count(), v)):
        x = v
        while x and x & -x in basis:
            x ^= basis[x & -x]
        if x:
            basis[x & -x] = x
            out.append(v)
    return out


def _plane_products(basis, distance, of, across):
    """For each plane across the basis's axis: its sites in `of`, and a basis of the sets of them that meet each
    site of `across` evenly along the plane's two axes, taken together. The sets are bit masks over those sites."""
    axis = AXES.index(basis)
    steps = [(a, s) for a in range(3) if a != axis for s in (1, -1)]
    for h in range(distance):
        sites = [s for s in of if s[axis] == h]
        index = {s: i for i, s in enumerate(sites)}
        rows = [sum(1 << index[neighbour(q, a, s, distance)] for a, s in steps) for q in across if q[axis] == h]
        yield sites, _kernel(rows, len(sites))


def fixed_checks(basis, distance):
    """[sites of checks]: the products of checks that the preparation fixes, a basis of them, plane by plane."""
    data, checks = layout(distance)
    return [[s for i, s in enumerate(sites) if v >> i & 1]
            for sites, vectors in _plane_products(basis, distance, checks, data) for v in _lightest(_span(vectors))]


def support(product, basis, distance):
    """The sites of the data qubits on which a product of fixed checks acts, with the basis's Pauli."""
    axis, own, other = AXES.index(basis), set(), set()
    for site in product:
        for s in (1, -1):
            own ^= {neighbour(site, axis, s, distance)}
            # Where the two other Paulis do not cancel, both are left, and multiply to the basis's own.
            other ^= {neighbour(site, (axis + 1) % 3, s, distance)}
    return sorted(own ^ other)


def logicals(basis, distance):
    """[sites of data qubits]: 2 * distance independent logical operators made of the basis's Pauli alone.

    Each lies in one plane across the axis, as a set that every check of the plane meets evenly. They are the
    lightest of the sets _plane_products returns that are independent modulo the products the preparation fixes.
    Which representatives are read out changes neither the distance nor the shots a decoder gets wrong."""
    data, checks = layout(distance)
    index = {s: i for i, s in enumerate(data)}

    def mask(sites):
        return sum(1 << index[s] for s in sites)

    planes = [mask(s for i, s in enumerate(sites) if v >> i & 1)
              for sites, vectors in _plane_products(basis, distance, data, checks) for v in vectors]
    stabilizers = [mask(support(product, basis, distance)) for product in fixed_checks(basis, distance)]
    return [[s for s in data if v >> index[s] & 1] for v in _lightest(planes, stabilizers)]


def memory(basis, p, distance, rounds):
    """The circuit in `basis`, X or Z, with the uniform noise at rate p."""
    if distance < 4 or distance % 2 or rounds < 1:
        raise ValueError("Chamon's code needs an even distance of 4 or more, and a round or more")
    data, checks = layout(distance)
    index = {s: i for i, s in enumerate(data + checks)}
    qubits, ancillas = range(len(data)), range(len(data), len(index))
    products, c, m = fixed_checks(basis, distance), stim.Circuit(), len(checks)
    start, flip, end = ("R", "X_ERROR", "M") if basis == "Z" else ("RX", "Z_ERROR", "MX")

    def last(site, ago=0):
        """The check's outcome in the latest round, or `ago` rounds before it. No data qubit is measured yet."""
        return index[site] - len(index) - ago * m

    c.append(start, qubits)
    c.append(flip, qubits, p)
    for r in range(rounds):
        c.append("TICK")
        c.append("RX", ancillas)
        c.append("Z_ERROR", ancillas, p)
        c.append("DEPOLARIZE1", qubits, p)
        for axis, sign in ORDER:
            pairs = [i for s in checks for i in (index[s], index[neighbour(s, axis, sign, distance)])]
            c.append("TICK")
            c.append(f"C{AXES[axis]}", pairs)
            c.append("DEPOLARIZE2", pairs, p)
        c.append("TICK")
        c.append("MX", ancillas, p)
        c.append("DEPOLARIZE1", qubits, p)
        for records in ([[last(s)] + [last(s, 1)] for s in checks] if r else
                        [[last(s) for s in product] for product in products]):
            c.append("DETECTOR", [stim.target_rec(i) for i in records])
    c.append("TICK")
    c.append(end, qubits, p)
    measured = {s: index[s] - len(data) for s in data}
    for product in products:
        records = [measured[s] for s in support(product, basis, distance)] + [last(s) - len(data) for s in product]
        c.append("DETECTOR", [stim.target_rec(i) for i in records])
    for i, sites in enumerate(logicals(basis, distance)):
        c.append("OBSERVABLE_INCLUDE", [stim.target_rec(measured[s]) for s in sites], i)
    return c
