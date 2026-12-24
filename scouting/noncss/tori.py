"""Chamon's code on small and uneven tori. python tori.py A B C: [[n, k, d]] and d_ends in the three uniform bases.

k = 4 gcd(A, B, C) (arXiv:1006.4871), so (3, 3, 3) is the smallest torus with k = 12."""
import math
import sys

from codes import chamon
from screen import d_ends

abc = tuple(map(int, sys.argv[1:4]))
code = chamon(*abc)
assert code.k == 4 * math.gcd(*abc)
print(abc, f"[[{code.n},{code.k},{code.distance(7)}]]", {b: d_ends(code, b * code.n, 7 if code.n < 80 else 6) for b in "XYZ"}, flush=True)
