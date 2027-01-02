"""The reported-only tasks: what they are, and which an official run decodes (RULES.md, "Reported-only tasks").

suite/reported.json defines them, apart from suite.json's `tasks`, so nothing that reads the ranked tasks can
pick one up. From suite version 0.2, an official run also decodes them, next to a reference decoder on the
same shots. The results are shown and never ranked: they change no verdict, claim, attempt or validity check.

A task of the file:

    name             <family>.<label>, lowercase; no task of suite.json has it
    about            one line for the board
    track            whose entries run it, and the form of its model (suite/build.py: decomposed or not)
    code, p          as in suite.json
    shots_per_basis  the shots each basis is decoded on
    bases            {"X": {...}, "Z": {...}}, or one of them. Each holds that basis's own keys, such as source
                     or redundancy
    more_tracks      optional: {another track: the first suite version, such as "0.3", from which its entries run
                     the task too}. The model stays as it is, so a decoder of that track may be unable to read it.
                     It is then DNF there, which changes nothing else.
    noise, source, redundancy, dem_options, emlint   optional, for every basis, as suite/build.py reads them
    reference_cap_seconds   optional: the reference's time limit on this task, instead of the file's own
    budgets          optional: {"0.3": {"shots_per_basis": ..., "reference_cap_seconds": ...}}, what replaces the
                     task's own from that suite version on. Either may be left out
    starts_from      optional: the suite version, such as "0.3", from which official runs decode the task. Until then
                     it is only defined and pinned
    retired_from     optional: the suite version, such as "0.3", from which official runs no longer decode the task,
                     because it has become a ranked one. It stays here and in the manifest: old results are
                     re-scored against its models
    sampling         optional: {"p": ..., "noise": ..., "dem_options": ...}. The shots then come from the same
                     circuit under this noise, and the decoder still gets the model of the task's own. Only p is
                     required. noise and dem_options are not taken from the task: left out, they are the defaults.

Standard library only: evaluator/official.py runs before the pinned environment exists.
"""

import json
import pathlib
import re

import held_out

ROOT = pathlib.Path(__file__).resolve().parent.parent
TASKS = ROOT / "suite" / "reported.json"
MANIFEST = ROOT / "suite" / "REPORTED_MANIFEST.json"
SUITE = ROOT / "suite" / "suite.json"
SUITE_MANIFEST = ROOT / "suite" / "tasks" / "MANIFEST.json"
# Lowercase, so a result directory never looks like a stage's (<task>.A, <task>.B).
NAME = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*\.[a-z0-9]+(-[a-z0-9]+)*")
REQUIRED = {"name", "about", "track", "code", "p", "shots_per_basis", "bases"}
BUILD_KEYS = {"noise", "source", "redundancy", "dem_options", "emlint"}
SAMPLING_KEYS = {"p", "noise", "dem_options"}
BUDGET_KEYS = {"shots_per_basis", "reference_cap_seconds"}
OPTIONAL = BUILD_KEYS | {"sampling", "more_tracks", "reference_cap_seconds", "budgets", "starts_from", "retired_from"}
VERSION = re.compile(r"(\d+)\.(\d+)")


def check(entry, ranked=()):
    """Refuse an entry with a missing or unknown key, or a name that is taken or malformed."""
    name = entry.get("name")
    if not isinstance(name, str) or not NAME.fullmatch(name):
        raise SystemExit(f"suite/reported.json: bad task name {name!r}")
    if name in ranked:
        raise SystemExit(f"suite/reported.json: {name} is a task of suite.json")
    keys, bases, sampling = set(entry), entry.get("bases"), entry.get("sampling")
    if REQUIRED - keys or keys - REQUIRED - OPTIONAL:
        raise SystemExit(f"{name}: missing keys {sorted(REQUIRED - keys)}, "
                         f"unknown keys {sorted(keys - REQUIRED - OPTIONAL)}")
    if not bases or set(bases) - {"X", "Z"} or any(set(own) - BUILD_KEYS for own in bases.values()):
        raise SystemExit(f"{name}: bases must hold X, Z or both, each with keys of {sorted(BUILD_KEYS)} only")
    if sampling is not None and ("p" not in sampling or set(sampling) - SAMPLING_KEYS):
        raise SystemExit(f"{name}: sampling needs p, and may add only {sorted(SAMPLING_KEYS - {'p'})}")
    for version, own in entry.get("budgets", {}).items():
        if not VERSION.fullmatch(version) or not own or set(own) - BUDGET_KEYS:
            raise SystemExit(f"{name}: budgets maps a version such as \"0.3\" to some of {sorted(BUDGET_KEYS)}")
    for key in ("starts_from", "retired_from"):
        if key in entry and not (isinstance(entry[key], str) and VERSION.fullmatch(entry[key])):
            raise SystemExit(f"{name}: {key} must be a suite version such as \"0.3\"")
    more = entry.get("more_tracks", {})
    if entry["track"] in more or not all(isinstance(v, str) and VERSION.fullmatch(v) for v in more.values()):
        raise SystemExit(f"{name}: more_tracks must give other tracks than its own, each with a version such as \"0.3\"")


def load():
    """suite/reported.json, checked."""
    doc = json.loads(TASKS.read_text())
    ranked = {t["id"].rsplit("-", 2)[0] for t in json.loads(SUITE.read_text())["tasks"]}
    for entry in doc["tasks"]:
        check(entry, ranked)
    names = [e["name"] for e in doc["tasks"]]
    if len(set(names)) != len(names):
        raise SystemExit("suite/reported.json names a task twice")
    return doc


def manifest():
    """{model id: its pinned record}, from suite/REPORTED_MANIFEST.json."""
    return json.loads(MANIFEST.read_text())["tasks"]


def entry_of(name, doc=None):
    for e in (doc or load())["tasks"]:
        if e["name"] == name:
            return e
    raise SystemExit(f"{name} is not a reported-only task of suite/reported.json")


def models(entry):
    """[(the model the decoder is given, the model shots are sampled from)], one pair per basis.

    Each is a task as suite/build.py reads one. The two are the same task unless the entry has `sampling`."""
    out = []
    for basis in sorted(entry["bases"]):
        def task(name, noise):
            return {"id": f"{name}-{basis.lower()}-p{noise['p']}", "track": entry["track"], "code": entry["code"],
                    "basis": basis, "p": noise["p"], "role": "reported",
                    **{k: v for k, v in {**entry, **entry["bases"][basis]}.items() if k in BUILD_KEYS - SAMPLING_KEYS},
                    **{k: noise[k] for k in ("noise", "dem_options") if k in noise}}
        nominal = task(entry["name"], {**entry, **entry["bases"][basis]})
        sampled = task(f"{entry['name']}.sampled", entry["sampling"]) if "sampling" in entry else nominal
        out.append((nominal, sampled))
    return out


def tasks(entry):
    """Every model of the entry that suite/build.py builds, each once."""
    return list({t["id"]: t for pair in models(entry) for t in pair}.values())


def check_pair(name, nominal, sampled):
    """Refuse a sampling circuit whose shots the decoder's model cannot describe. Takes two manifest records."""
    for key in ("detectors", "observables"):
        if nominal[key] != sampled[key]:
            raise SystemExit(f"{name}: shots with {sampled[key]} {key} cannot be decoded with a model of {nominal[key]}")


def _reached(since, suite_version):
    """Whether the suite version is at least ``since``, a version such as "0.3"."""
    return tuple(map(int, VERSION.match(suite_version).groups())) >= tuple(map(int, since.split(".")))


def tracks_of(entry, suite_version):
    """The tracks whose entries decode the task under this suite version: none before it starts or once it is retired."""
    if "starts_from" in entry and not _reached(entry["starts_from"], suite_version):
        return set()
    if "retired_from" in entry and _reached(entry["retired_from"], suite_version):
        return set()
    return {entry["track"]} | {t for t, since in entry.get("more_tracks", {}).items() if _reached(since, suite_version)}


def for_run(tracks, regime, declared, suite_version, doc=None):
    """The names of the tasks an official run of an entry decodes.

    A `general` entry gets every one on its tracks. An `instance_specific` entry is never asked to decode a
    model it was not made for (RULES.md, "Valid entries"), so it gets only those whose decoder model is, byte
    for byte, the model of a task it declares: the ones that change what the shots are sampled from."""
    doc = doc or load()
    on_track = [e for e in doc["tasks"] if tracks_of(e, suite_version) & set(tracks)]
    if regime == "general" or not on_track:
        return [e["name"] for e in on_track]
    pinned = manifest()
    own = {r["dem_sha256"] for tid, r in json.loads(SUITE_MANIFEST.read_text())["tasks"].items()
           if tid.rsplit("-", 2)[0] in declared}
    return [e["name"] for e in on_track if all(pinned[n["id"]]["dem_sha256"] in own for n, _ in models(e))]


def budget(entry, suite_version, doc=None):
    """(shots per basis, the reference's time limit in seconds) of a task under this suite version."""
    own = {"reference_cap_seconds": (doc or load())["reference_cap_seconds"], **entry,
           **(held_out.latest(entry.get("budgets", {}), suite_version) or {})}
    return own["shots_per_basis"], own["reference_cap_seconds"]


def unit(name):
    """The result directory of a reported-only task."""
    return f"reported.{name}"


def load_extras(results, planned):
    """The results of a run's held-out codes and reported-only tasks, from {"held_out": [...], "reported": [...]}."""
    of = {"held_out": (held_out.unit, "code"), "reported": (unit, "name")}
    return {kind: held_out.load_results(results, names, *of[kind]) for kind, names in planned.items()}
