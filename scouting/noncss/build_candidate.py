"""Build a non-CSS candidate through suite/build.py, without changing the suite.

python build_candidate.py OUT chamon|subsystem [p]

Registers the candidates' generators with the builder at run time, writes the circuits, models and emlint reports to OUT,
and prints the manifest entries. The builder refuses anything emlint reports as an error or warning."""
import json
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1] / "suite")]
import build  # noqa: E402
import chamon_memory  # noqa: E402
import memory  # noqa: E402

# name: (code, distance, redundancy, circuit(distance, rounds, basis)). The redundancy is the number of independent
# relations between the checks that hold in the memory basis: each makes one detector a combination of the others.
CANDIDATES = {
    "chamon": ("108-12-6", 6, 12, lambda d, r, b: chamon_memory.memory((d // 2,) * 3, r, b, build.P_REF)),
    "subsystem": ("75-2-5", 5, 1, lambda d, r, b: memory.memory(d, r, b, build.P_REF)),
}


def tasks(name, p):
    code, d, redundancy, _ = CANDIDATES[name]
    return [{"id": f"noncss-memory.{code}-{b.lower()}-p{p}", "track": "qldpc-memory", "code": code, "basis": b, "p": p,
             "redundancy": redundancy, "source": {"generator": f"noncss:{name}_{b.lower()}", "distance": d, "rounds": d}} for b in "XZ"]


def run(out, name, p=0.003, lint=True):
    out = pathlib.Path(out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    make = CANDIDATES[name][3]
    for b in "XZ":
        build.GENERATORS[f"noncss:{name}_{b.lower()}"] = (b, lambda distance, rounds, b=b: make(distance, rounds, b))
    before, build.TASKS = build.TASKS, out
    try:
        return build.build(None, check_lint=lint, tasks=tasks(name, p))
    finally:
        build.TASKS = before


if __name__ == "__main__":
    print(json.dumps(run(sys.argv[1], sys.argv[2], float(sys.argv[3]) if len(sys.argv) > 3 else 0.003), indent=1))
