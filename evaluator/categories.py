"""The time categories: which records a task has, and how long a decoder may take in each (RULES.md, "Time categories").

Until suite version 0.2 a task has one record, for decoders within ten times serial BP+LSD-0's time. From 0.2 it
can have a second one, for decoders within that time itself. A task in the 10x category keeps its plain name,
`<track>.<code>`, and in the 1x category it is named `<track>.<code>.1x`. That name is used wherever a task's
name is: `task_ids` and `claims` of a submission, the plan, the job matrix, the result directories, the envelope,
the attempt ledger and board/leaders.json. So each category has its own record and its own attempts with no field
of its own, and every name written under v0.1 still means what it did.

A task has an X and a Z model, and its rate pools the two. A task that one basis says nothing about, such as strongly
Z-biased noise, where the Z memory hardly fails, can have a single model, with `"only_basis": true`.

A task's name is its model id without the basis and the rate, so `<track>.<code>-x-p0.004` belongs to `<track>.<code>`.
A second task on a code that has one, such as another rate or noise model, needs a name of its own. Its id says what is
different after the code: `<track>.<code>-<variant>-x-p0.02`, such as `surface-memory.49-1-7-erasure-x-p0.02`.
`ranked` refuses two tasks with one name. Read the code, basis and rate from the task's own fields, never from its name.

suite/suite.json sets the budgets, per task and category:

    shots_per_basis, cap_seconds   {task: ...} of the 10x category, as in v0.1
    time_categories                {"1x": {"shots_per_basis": {task: ...}, "cap_seconds": {task: ...}}}

A task is ranked in both categories, or in those its own `time_categories` lists, such as ["1x"].

`multiplier` of a category sets the cap of one job: it times that job's serial BP+LSD-0 wall-clock. In the 10x
category that cap is the whole rule. In the 1x category it only stops a job that runs far over: what decides is
the entry's time over all its shards, as a multiple of serial BP+LSD-0's in the same jobs, which must be at most
`mean_limit`. One decoder's multiple differs between CPU models, by up to about twice, so a limit on every single
job would refuse decoders well under it.

`baseline_shards` is how many of the suite's shards decode a baseline that neither claims the task nor holds its
reigning record, or None for all of them. No verdict rests on such a baseline's rate.

Standard library only: evaluator/official.py and the checks under verify/ run without the pinned environment.
"""

import math
import re

SINCE = (0, 2)
DEFAULT = "10x"
CATEGORIES = {"10x": {"multiplier": 10, "mean_limit": None, "baseline_shards": 4},
              "1x": {"multiplier": 1.5, "mean_limit": 1.05, "baseline_shards": 4}}


def in_force(suite_version):
    """Whether this suite version ranks a task in more than one time category: from 0.2 on."""
    m = re.match(r"(\d+)\.(\d+)\.", str(suite_version))
    return bool(m) and (int(m[1]), int(m[2])) >= SINCE


def split(name):
    """(task, category) of a ranked name: `qldpc-memory.72-12-6.1x` is that task in the 1x category."""
    task, dot, last = name.rpartition(".")
    return (task, last) if dot and last in CATEGORIES and last != DEFAULT else (name, DEFAULT)


def task_of(name):
    return split(name)[0]


def category_of(name):
    return split(name)[1]


def name_in(task, category):
    return task if category == DEFAULT else f"{task}.{category}"


def tasks_of(names):
    """The tasks behind ranked names, each once, in order."""
    return list(dict.fromkeys(task_of(n) for n in names))


def check_names(tasks):
    """Refuse a model whose id is not `<track>.<code>[-<variant>]-<basis>-p<rate>`, or two that share a name and a basis.

    Two such tasks would share one record, one budget and one attempt count. Reported-only tasks are not checked: they
    are never ranked, and evaluator/reported.py has a rule of its own for their names."""
    seen = {}
    for t in tasks:
        if t.get("role") == "reported":
            continue
        name = t["id"].rsplit("-", 2)[0]
        plain, end = f"{t['track']}.{t['code']}", f"-{t['basis'].lower()}-p{t['p']}"
        if t["id"] != name + end or not re.fullmatch(re.escape(plain) + "(-[a-z0-9]+)*", name):
            raise SystemExit(f"{t['id']}: a task's id must be {plain}{end}, or {plain}-<variant>{end} with a variant of "
                             "lowercase letters, digits and hyphens")
        other = seen.get((name, t["basis"]))
        if other:
            raise SystemExit(f"{t['id']} and {other} would both be named {name}: add a variant to the id of the new one, "
                             f"such as {name}-<variant>{end}")
        seen[name, t["basis"]] = t["id"]


def ranked(suite):
    """Every ranked name of the suite: its tasks in the 10x category, then in the 1x one, in suite order."""
    check_names(suite["tasks"])
    listed, models = {}, {}
    for t in suite["tasks"]:
        if t["role"] in ("scored", "reference"):
            task, own = t["id"].rsplit("-", 2)[0], t.get("time_categories", list(CATEGORIES))
            if listed.setdefault(task, own) != own or not own or set(own) - set(CATEGORIES):
                raise SystemExit(f"{task}: time_categories must be the same in both bases, and name some of "
                                 f"{list(CATEGORIES)}")
            models.setdefault(task, []).append(t)
    for own in models.values():
        check_bases(own)
    if not in_force(suite["version"]):
        return list(listed)
    return [name_in(task, c) for c in CATEGORIES for task, own in listed.items() if c in own]


def check_bases(tasks):
    """Refuse a task whose models are not one X and one Z, or the one of a task that says it has `only_basis`.

    So a forgotten model is an error, and never a task ranked on half its shots. `tasks` are the models of one task."""
    found, only = sorted(t["basis"] for t in tasks), {t.get("only_basis", False) for t in tasks}
    if not (only == {False} and found == ["X", "Z"] or only == {True} and found in (["X"], ["Z"])):
        raise SystemExit(f"{[t['id'] for t in tasks]}: a task needs an X and a Z model, or one model with \"only_basis\": true")


def task_version(suite, name):
    """A ranked task's version: its own `version` in suite.json when set, otherwise the suite's.

    Attempts and the early stop's known rates are counted per task version (RULES.md). A task that a new suite version
    leaves as it is keeps the version it had, so its attempts and its official results still count."""
    task = task_of(name)
    own = {t.get("version") for t in suite["tasks"] if t["id"].rsplit("-", 2)[0] == task}
    if len(own) > 1:
        raise SystemExit(f"{task}: its two bases carry different versions in suite.json")
    return (own.pop() if own else None) or suite["version"]


def families(names):
    """{category: its ranked names}. Each category is a Holm-Bonferroni family of its own."""
    out = {}
    for n in names:
        out.setdefault(category_of(n), []).append(n)
    return out


def budget(suite, name):
    """(shots per basis and shard, nominal cap in seconds) of a ranked name, each None when unset."""
    task, category = split(name)
    source = suite if category == DEFAULT else (suite.get("time_categories") or {}).get(category) or {}
    values = (source.get("shots_per_basis"), source.get("cap_seconds"))
    return tuple(v.get(task) if isinstance(v, dict) else v for v in values)


def multiplier(name):
    """What one job's cap is, as a multiple of serial BP+LSD-0's wall-clock in that job."""
    return CATEGORIES[category_of(name)]["multiplier"]


def baseline_shards(suite, name):
    """How many shards decode a baseline that neither claims `name` nor holds its reigning record."""
    if not in_force(suite["version"]):
        return suite["shards"]
    few = CATEGORIES[category_of(name)]["baseline_shards"]
    return min(few or suite["shards"], suite["shards"])


def time_multiple(*decodes):
    """The wall-clock of one decoder's pooled records over what serial BP+LSD-0 needs for the same shots,
    predicted in the same jobs. Both are summed over every shard. None unless every shard has both."""
    jobs = [j for d in decodes for j in (d.get("shards") or [d])]
    wall = [j.get("wall_seconds") for j in jobs]
    serial = [(j.get("cap_calibration") or {}).get("predicted_serial_seconds") for j in jobs]
    if not jobs or not all(isinstance(t, (int, float)) and math.isfinite(t) and t > 0 for t in wall + serial):
        return None
    return sum(wall) / sum(serial)


def time_check(name, *decodes):
    """Whether a decoder's records on `name` keep to its category's limit: {limit, multiple, met}, or None where
    the job's cap is the whole rule. A time that was not measured against serial BP+LSD-0 does not meet it."""
    limit = CATEGORIES[category_of(name)]["mean_limit"]
    if limit is None:
        return None
    multiple = time_multiple(*decodes)
    return {"limit": limit, "multiple": multiple, "met": multiple is not None and multiple <= limit}


def over_limit(check):
    """Why a time check failed, in words."""
    if check["multiple"] is None:
        return "its time was not measured against serial BP+LSD-0's"
    return (f"it took {check['multiple']:.3f} times serial BP+LSD-0's time over all its shards, and the limit is "
            f"{check['limit']:g}")
