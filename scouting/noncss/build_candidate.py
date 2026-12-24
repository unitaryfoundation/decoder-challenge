"""Build a non-CSS candidate with suite/build.py, outside the suite.

python build_candidate.py OUT chamon|subsystem [p]

The generator of Chamon's code is suite/chamon.py; the fallback's is registered with the builder at run time. Writes the circuits, models and emlint reports to OUT,
and prints the manifest entries. The builder refuses anything emlint reports as an error or warning."""
import json
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parents[1] / "suite")]
import build  # noqa: E402
import memory  # noqa: E402

# name: (code, distance, redundancy, generator). The redundancy is the number of independent relations between the checks
# that hold in the memory basis: each makes one detector a combination of the others.
CANDIDATES = {"chamon": ("108-12-6", 6, 12, "chamon:memory"), "subsystem": ("75-2-5", 5, 1, "noncss:subsystem")}
for _b in "XZ":
    build.GENERATORS[f"noncss:subsystem_{_b.lower()}"] = (
        _b, lambda distance, rounds, b=_b: memory.memory(distance, rounds, b, build.P_REF))


def tasks(name, p):
    code, d, redundancy, generator = CANDIDATES[name]
    return [{"id": f"noncss-memory.{code}-{b.lower()}-p{p}", "track": "qldpc-memory", "code": code, "basis": b, "p": p,
             "redundancy": redundancy, "source": {"generator": f"{generator}_{b.lower()}", "distance": d, "rounds": d}} for b in "XZ"]


def run(out, name, p=0.003, lint=True):
    out = pathlib.Path(out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    before, build.TASKS = build.TASKS, out
    try:
        return build.build(None, check_lint=lint, tasks=tasks(name, p))
    finally:
        build.TASKS = before


if __name__ == "__main__":
    print(json.dumps(run(sys.argv[1], sys.argv[2], float(sys.argv[3]) if len(sys.argv) > 3 else 0.003), indent=1))
