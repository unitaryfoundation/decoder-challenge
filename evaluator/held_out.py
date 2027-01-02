"""The held-out codes: which are in the public pool, and which an official run scores (RULES.md, "Held-out codes").

A `general` entry works from the detector error model alone, so it should also work on codes nobody named
to it. suite/held_out.json lists a public pool of codes that are in no task. From suite version 0.2, each
official run of a `general` entry draws a few of them at random once the submission is fixed, and decodes
fresh shots of each. The results are reported and never ranked, and they change no verdict.

Standard library only: evaluator/official.py runs before the pinned environment exists.
"""

import json
import pathlib
import re
import secrets

ROOT = pathlib.Path(__file__).resolve().parent.parent
POOL = ROOT / "suite" / "held_out.json"
MANIFEST = ROOT / "suite" / "HELD_OUT_MANIFEST.json"
SUITE = ROOT / "suite" / "suite.json"
SINCE = (0, 2)


def load():
    return json.loads(POOL.read_text())


def in_force(suite_version, since=SINCE):
    """Whether official runs under this suite version score held-out codes: from 0.2 on."""
    m = re.match(r"(\d+)\.(\d+)\.", str(suite_version))
    return bool(m) and (int(m[1]), int(m[2])) >= since


def latest(by_version, suite_version):
    """The value in {"0.3": ..., ...} of the last version that this suite version has reached, or None."""
    reached = [v for v in (tuple(map(int, k.split("."))) for k in by_version) if in_force(suite_version, v)]
    return by_version["{}.{}".format(*max(reached))] if reached else None


def shots_per_basis(entry, suite_version, pool=None):
    """The shots of each basis of a code: its own under `budgets`, from the version named there, or its track's."""
    pool = pool or load()
    own = latest(pool.get("budgets", {}), suite_version) or {}
    return own.get(name(entry), pool["shots_per_basis"][entry["track"]])


def name(entry):
    """`<track>.<code>`, as a task is named."""
    return f"{entry['track']}.{entry['code']}"


def started(entry, suite_version):
    """Whether runs under this suite version can draw the code: from its `starts_from` on, such as "0.3", or from 0.2."""
    return in_force(suite_version, tuple(map(int, entry.get("starts_from", "0.2").split("."))))


def entry_of(code_name, pool=None):
    for e in (pool or load())["codes"]:
        if name(e) == code_name:
            return e
    raise SystemExit(f"{code_name} is not in the held-out pool, suite/held_out.json")


def tasks(entry):
    """The X and Z tasks of a pool entry, in the form of suite.json's tasks."""
    return [{"id": f"{name(entry)}-{b.lower()}-p{entry['p']}", "track": entry["track"], "code": entry["code"],
             "basis": b, "p": entry["p"], "role": "held_out", "redundancy": entry["redundancy"][b]}
            for b in ("X", "Z")]


def draw(tracks, suite_version, pool=None, rng=None):
    """The codes one run scores: `draw[track]` distinct ones for each track the entry is on, from the
    operating system's randomness, so nobody can know them before the submission is fixed.
    A code of the pool that has become a task since is never drawn, and one with `starts_from` only from that
    suite version on."""
    pool, rng = pool or load(), rng or secrets.SystemRandom()
    named = {t["code"] for t in json.loads(SUITE.read_text())["tasks"]}
    out = []
    for track in sorted(tracks):
        codes = sorted(name(e) for e in pool["codes"] if e["track"] == track and e["code"] not in named
                       and started(e, suite_version))
        out += sorted(rng.sample(codes, pool["draw"][track])) if track in pool["draw"] else []
    return out


def load_results(results, names, unit, key):
    """{name: result} of the jobs that decoded ``names``, each under ``unit(name)`` and naming itself in ``key``.
    A lost job leaves {"missing": why} in its place: these results change no verdict, so a gap holds none up."""
    out = {}
    for n in names:
        p = pathlib.Path(results) / unit(n) / "result.json"
        r = json.loads(p.read_text()) if p.exists() else {}
        out[n] = r if r.get(key) == n else {"missing": "its job left no result"}
    return out


def unit(code_name):
    """The result directory of a held-out code. No stage in it, so no task's results can match it."""
    return f"held-out.{code_name}"
