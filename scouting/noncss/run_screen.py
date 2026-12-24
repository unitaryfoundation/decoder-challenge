"""python run_screen.py NAME T [seconds]: is there a basis with d_ends >= T, and a second one for the other logicals?"""
import sys
import time

from codes import CODES
from screen import d_ends, search

name, t, budget = sys.argv[1], int(sys.argv[2]), float(sys.argv[3]) if len(sys.argv) > 3 else 50
code, t0 = CODES[name](), time.time()
seeds = code.light_logicals(t, 3000, budget / 4) if "seed" in sys.argv else ()
P, why = search(code, t, budget, seeds=seeds)
if P is None:
    print(f"{name}: d_ends >= {t}: {why}; {len(seeds)} seeds", flush=True)
else:
    fixed = len(code.fixed(["XZY".index(c) for c in P])[1])
    print(f"{name}: d_ends >= {t}: {P} (d_ends {d_ends(code, P)}, fixes {fixed} checks), {time.time() - t0:.0f} s", flush=True)
    Q, why = search(code, t, budget, avoid=["XZY".index(c) for c in P], seeds=seeds)
    print(f"   second basis: {Q or why}" + (f" (d_ends {d_ends(code, Q)}, fixes {len(code.fixed(['XZY'.index(c) for c in Q])[1])} checks)" if Q else ""), flush=True)
