"""Proof that a code is not CSS in any choice of single-qubit bases. python noncss_proof.py NAME

If local Cliffords make it CSS, each qubit has a frame of two Paulis A_q, B_q, and the A part and the B part of every
stabilizer are stabilizers. Call a stabilizer minimal if no other one is supported inside its support: it is then all A
or all B. Three minimal stabilizers with three different Paulis on one qubit cannot all be, so they are a proof."""
import sys

from codes import CODES
from screen import kernel


def minimal(code, e):
    """Whether e is the only non-identity stabilizer supported inside e's support."""
    out = [q for q in range(code.n) if not (e[0] | e[1]) >> q & 1]
    rows = [sum((x >> q & 1) << 2 * i | (z >> q & 1) << 2 * i + 1 for i, q in enumerate(out)) for x, z in code.checks]
    inside = set()
    for comb in kernel(rows):
        x = z = 0
        for c, (a, b) in enumerate(code.checks):
            if comb >> c & 1:
                x, z = x ^ a, z ^ b
        inside.add((x, z))
    return inside - {(0, 0)} == {e}


def witness(code):
    good = [c for c in dict.fromkeys(code.checks) if minimal(code, c)]
    for q in range(code.n):
        seen = {}
        for x, z in good:
            seen.setdefault((x >> q & 1, z >> q & 1), (x, z))
        seen.pop((0, 0), None)
        if len(seen) == 3:
            return q, [str(code.pauli(e)) for e in seen.values()]
    return None


if __name__ == "__main__":
    print(sys.argv[1], witness(CODES[sys.argv[1]]()) or "no witness among the given checks")
