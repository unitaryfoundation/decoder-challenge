"""The early stop of a claim that is very unlikely to win, from suite version 0.2 (RULES.md, "Early stop").

`official.py prepare` pins the known failure rate of the reigning record on each claimed task before any shot is
drawn (plan ``known_rates``). Once the entry's own seed-A shards are decoded, a task on which it failed more than 10%
above that rate is stopped: the record is not decoded, and the task enters the test with p = 1. The rule reads the
plan and the entry's first decodes alone, so `official.py leader`, which plans the record's jobs, `evaluate.py
adjudicate` and a later re-score all reach the same decision.

An author's first three stopped claims on a task and task version use no attempt, and each later one uses one.
attempts_used counts them for both `official.py prepare` and the board.

Standard library only: evaluator/official.py runs without the pinned environment.
"""

MARGIN = (11, 10)  # stopped above 11/10 of the known rate, compared in integers
MIN_FAILURES = 100  # below this, the known rate has a standard error over 10%, and no claim is stopped on it
MAX_ATTEMPTS = 3  # an author's attempts on a task and task version (RULES.md)
FREE_STOPS = 3  # an author's stopped claims on a task and task version that use no attempt


def known_rate(record, lead, task, version):
    """The pooled failures and shots of ``lead``, the reigning record on ``task``, over every seed on which its own
    official runs decoded it under this task version. ``record`` is its board/results/<id>.json, or None. The task
    version fixes the circuit, the noise and the shots' model. With no such rate, ``missing`` says why, and
    nothing is stopped."""
    out, failures, shots, sources = {"id": lead["id"]}, 0, 0, []
    for run in [record, *(record.get("fresh_seed_pair_runs") or [])] if record else []:
        env = run.get("envelope") or {}
        result = (env.get("tasks") or {}).get(task) or {}
        if (env.get("label") != "official" or (env.get("task_versions") or {}).get(task) != version
                or not (env.get("valid_tasks") or {}).get(task)):
            continue
        seeds = [d["pooled"] for d in (result.get("claimant"), (result.get("stage_b") or {}).get("claimant"))
                 if d and not d.get("dnf") and d.get("pooled")]
        if seeds:
            failures += sum(p["failures"] for p in seeds)
            shots += sum(p["shots"] for p in seeds)
            sources.append(env.get("envelope_sha256"))
    if not sources:
        return dict(out, missing=f"no official result of the record under task version {version}")
    if failures < MIN_FAILURES:
        return dict(out, missing=f"the record's official results hold {failures} failures, and it takes {MIN_FAILURES}")
    return dict(out, failures=failures, shots=shots, envelopes=sources)


def too_many(failures, shots, known):
    """Whether failures / shots is more than 10% above the known rate."""
    return MARGIN[1] * failures * known["shots"] > MARGIN[0] * known["failures"] * shots


def stopped(plan, decodes):
    """{task: {failures, shots, known}} of the claims that end here. ``decodes`` is {task: the entry's first decode of
    each seed-A shard}. A task with a DNF among them is not stopped: its rate is not known before the rerun."""
    out = {}
    for task, known in (plan.get("known_rates") or {}).items():
        shards = decodes.get(task)
        if not shards or "failures" not in known or any(d["dnf"] for d in shards):
            continue
        if len(shards) != plan["shards"][task]:
            raise SystemExit(f"{task}: the plan gives it {plan['shards'][task]} shards, and the results hold {len(shards)}")
        failures, shots = (sum(d["pooled"][k] for d in shards) for k in ("failures", "shots"))
        if too_many(failures, shots, known):
            out[task] = {"failures": failures, "shots": shots, "known": known}
    return out


def reason(stop):
    """Why a claim was stopped, in words."""
    known = stop["known"]
    return (f"stopped early: it failed on {stop['failures']:,} of {stop['shots']:,} shots "
            f"({stop['failures'] / stop['shots']:.3%}), more than 10% above the reigning record's known rate of "
            f"{known['failures'] / known['shots']:.3%}, so the record was not decoded")


def _claims(rows, author, task, version):
    """(claims that ran in full, claims that stopped early) of the lower-case handle ``author``; see attempts_used."""
    full = stops = 0
    for row in rows:
        if (task not in (row.get("claims") or []) or not row.get("uses_attempt", True)
                or row.get("label") == "draft"
                or ((row.get("task_versions") or {}).get(task) or row.get("task_version")) != version
                or author not in {str(a).strip().lower() for a in row.get("authors") or []}):
            continue
        if task in (row.get("stopped_early") or []):
            stops += 1
        else:
            full += 1
    return full, stops


def attempts_used(rows, author, task, version):
    """How many of its attempts on this version of ``task`` the lower-case handle ``author`` has used, from rows of
    board/attempts.json in any order: one for each claim that ran in full and for each stopped claim after the first
    three. With three attempts, an author can so make six claims at most. A row with ``uses_attempt`` false, the rerun
    of an entry merged before the freeze, counts for nothing, and neither does a draft attempt (RULES.md)."""
    full, stops = _claims(rows, author, task, version)
    return full + max(0, stops - FREE_STOPS)


def free_stops_left(rows, author, task, version):
    """How many more of its claims on this version of ``task`` can stop early without using an attempt."""
    return max(0, FREE_STOPS - _claims(rows, author, task, version)[1])
