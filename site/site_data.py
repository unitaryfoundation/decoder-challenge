"""Board data: the official results, the reigning records and the attempt ledger, read from board/.

Every figure shown as measured comes from an official result envelope, which
the trusted evaluator wrote; a submission's own submission.json supplies only
who submitted it and the declared method and provenance, which the pages
label as such. Entries are listed in the order their results reached main.
"""

import datetime
import json
import math
import os
import pathlib
import re
import stat
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "evaluator"))
import categories  # noqa: E402
import early_stop  # noqa: E402
import record_rule  # noqa: E402

REGIMES = ("general", "instance_specific")
TRACKS = {
    "qldpc-memory": "Curated qLDPC codes under circuit-level noise. The flagship ranked track.",
    "surface-memory": "The rotated surface code, a ranked reference. Its initial reigning record is "
                      "EBP+PyMatching, which failed 23.0% less often than BeliefMatching on 1,320,000 held-out shots.",
    "color-memory": "The triangular 2D color code. Its model is not decomposed, and its detectors carry coordinates "
                    "and colors, for decoders that use them.",
    "logical-gates": "A logical gate between two codes, with rounds of error correction before and after it. Errors spread "
                     "from one code to the other, so the two are decoded together.",
}
# The tracks' names on the pages; the ids stay in the exports and the submissions.
TRACK_TITLES = {"qldpc-memory": "qLDPC memory", "surface-memory": "Surface-code memory",
                "color-memory": "Color-code memory", "logical-gates": "Logical gates"}


CODE_TEXT = {
    "72-12-6": "Bivariate bicycle code, unflagged syndrome circuit.",
    "56-6-7": "Two-block group-algebra (coset) code, unflagged syndrome circuit.",
    "48-4-7": "Generalized bicycle code, one-flag syndrome circuit.",
    "49-1-7": "Rotated surface code, decomposed model so matching decoders apply.",
    "102-8-6": "Planar code with open boundaries.",
    "130-14-6": "Lifted-product code.",
    "90-4-9": "Code with weight-5 checks.",
    "104-30-8": "Pair-partition code with weight-8 checks.",
    "37-1-7": "Triangular 2D color code, superdense syndrome circuit.",
    "50-2-5": "Transversal CNOT between two distance-5 rotated surface codes.",
    "30-4-6": "Bivariate bicycle code on a twisted torus.",
    "108-12-6": "Chamon's code, which is not CSS: every check mixes X, Y and Z.",
    "150-30-8": "Pair-partition code with weight-6 checks.",
}

# What a task's noise recipe (suite/build.py, noisy()) is called in its title, and what sets it apart. A recipe not
# named here stops the build: no page may call it uniform noise.
NOISE_NAMES = {"si1000": "SI1000 noise", "biased": "biased noise", "heralded_erasure": "erasure noise"}
NOISE_TEXT = {
    "si1000": "SI1000 noise, a model of superconducting hardware.",
    "biased": "Biased noise: on gates and idle qubits, Z errors are together {bias:g} times as likely as all others.",
    "heralded_erasure": "Erasure noise: {erasure_fraction:.0%} of a gate's error rate erases its qubits, each on its own, and the "
                        "rest depolarizes them. An erasure sets a flag, which the decoder sees as a detector.",
}
RATE_NAMES = {"gate2": "two-qubit gates", "gate1": "one-qubit gates", "reset": "resets", "measure": "measurements",
              "idle": "idle qubits"}
# A generator that changes the form of the code its task is named after.
FORMS = {"xzzx": ("XZZX", "In its XZZX form, where every inner check measures X on two qubits and Z on two.")}


def form_of(t):
    """The form's name and description if the task's generator gives its code another form, else two empty strings."""
    return FORMS.get(str((t.get("source") or {}).get("generator", "")).split(":")[0], ("", ""))


def task_title(t):
    """The task in a heading: '[[72,12,6]] at p = 0.004', or '[[30,4,6]] with SI1000 noise at p = 0.0025'."""
    n, k, d = t["code"].split("-")
    form, noise = form_of(t)[0], t.get("noise")
    return (f"{form} " if form else "") + f"[[{n},{k},{d}]]" + (f" with {NOISE_NAMES[noise['model']]}" if noise else "") + f" at p = {t['p']}"


def variant_text(t):
    """What sets the task apart from one on the same code with the ranked noise, or ''."""
    noise = t.get("noise")
    return " ".join(x for x in (form_of(t)[1], NOISE_TEXT[noise["model"]].format(**noise) if noise else "") if x)


def noise_text(t):
    """The task's noise in words, from the recipe its circuits are built with."""
    noise, p = t.get("noise"), t["p"]
    if not noise:
        return f"uniform circuit-level noise: depolarizing errors and bit, phase and measurement flips, all at p = {p}"
    rates = noise["rates"]
    times = lambda x: "p" if x == 1 else f"{x:g}p"  # noqa: E731
    some = [f"{what} {times(rates[k])}" for k, what in RATE_NAMES.items() if rates[k]]
    if rates["idle_readout"]:
        some.append(f"qubits that wait while others are measured or reset {times(rates['idle_readout'])}"
                    + (" more" if rates["idle"] else ""))
    none = [what for k, what in RATE_NAMES.items() if not rates[k]]
    return (f"{NOISE_TEXT[noise['model']].format(**noise)} Error rates, with p = {p}: {', '.join(some)}."
            + (f" None on {' or '.join(none)}." if none else ""))


def same_code(tasks, name):
    """The ranked names of the other tasks on this one's code and track, in its time category where they have one."""
    own, found = categories.task_of(name), {}
    for n, t in tasks.items():
        if (t["track"], t["code"]) == (tasks[name]["track"], tasks[name]["code"]) and categories.task_of(n) != own:
            if categories.task_of(n) not in found or categories.category_of(n) == categories.category_of(name):
                found[categories.task_of(n)] = n
    return list(found.values())


# The display name of each pinned baseline, keyed as in suite.json's "baselines".
# A baseline's submission id is "baseline-" followed by its key.
BASELINE_METHODS = {
    "bplsd0": "BP+LSD-0",
    "bposd0": "BP+OSD-0",
    "pymatching": "PyMatching",
    "beliefmatching": "BeliefMatching",
    "ebpmatching": "EBP+PyMatching",
    "relaybp": "Relay-BP",
}


def method_name(key):
    """A pinned baseline's method name from its suite key or its submission id, or None."""
    key = str(key or "")
    if not key.startswith("baseline-"):
        return BASELINE_METHODS.get(key)
    name = key[len("baseline-"):]
    if re.fullmatch(r"relay-n[a-z0-9-]*", name):  # a Relay-BP setting of its own (freeze/make_baselines.py --relay)
        return "Relay-BP " + name[len("relay-"):].replace("-", "_")
    if re.fullmatch(r"vibelsd-l\d+-m\d+", name):
        return "VibeLSD " + name[len("vibelsd-"):].replace("-", "_")
    return BASELINE_METHODS.get(re.sub(r"-v\d+$", "", name))  # baseline-<name>-v02 is that baseline from suite version 0.2


def leader_name(lead):
    """How the board names a reigning record: a baseline by its method, anything else by its submission id."""
    if not lead:
        return None
    method = method_name(lead.get("id"))
    return f"{method} (baseline)" if method else str(lead.get("id", "-"))


def _results_order(root):
    """Result ids in the order their files first appeared on main's first-parent history."""
    if not (root / ".git").exists():
        return []
    out = subprocess.run(
        ["git", "-C", str(root), "log", "--first-parent", "--diff-merges=first-parent", "--no-renames", "--reverse",
         "--diff-filter=A", "--name-only", "--format=", "--", "board/results/*.json"],
        check=True, capture_output=True, text=True).stdout
    order = []
    for line in out.splitlines():
        name = pathlib.Path(line.strip()).stem
        if line.startswith("board/results/") and name not in order:
            order.append(name)
    return order


def _result_dates(root):
    """{result id: the UTC day its file last changed on main's first-parent history, YYYY-MM-DD}."""
    if not (root / ".git").exists():
        return {}
    out = subprocess.run(
        ["git", "-C", str(root), "log", "--first-parent", "--diff-merges=first-parent", "--no-renames",
         "--name-only", "--format=@%ct", "--", "board/results/*.json"],
        check=True, capture_output=True, text=True).stdout
    dates, day = {}, None
    for line in out.splitlines():
        if line.startswith("@"):
            day = datetime.datetime.fromtimestamp(int(line[1:]), datetime.timezone.utc).date().isoformat()
        elif line.startswith("board/results/"):
            dates.setdefault(pathlib.Path(line.strip()).stem, day)  # newest commit first
    return dates


def _json(path, default):
    """Parse a JSON file; a missing file gives ``default``, a malformed or unreadable one ``{}``."""
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text())
    except (ValueError, RecursionError, OSError):
        return {}


MAX_NOTE_BYTES = 32 * 1024


def read_note(root, sid):
    """The text of notes/<sid>.md, or None when it is absent, not a regular file, over MAX_NOTE_BYTES or not UTF-8.

    The note is contributor text: the entry page renders it with md_to_html, which escapes it. What is
    guaranteed: the file read is the regular file at <real root>/notes/<sid>.md, where <real root> is the
    repository root with its own symlinks resolved. Neither notes/ nor the note may be a symlink, and
    <sid> may not lead elsewhere ("..", "/"): the note's resolved path must equal that path exactly, or no
    note is shown. The final open refuses a symlink (O_NOFOLLOW) and checks it opened the same file it
    resolved, so a note cannot pull another file of the checkout onto the board.
    """
    real_root = os.path.realpath(root)
    path = os.path.join(real_root, "notes", f"{sid}.md")
    if os.path.realpath(path) != path:
        return None
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size > MAX_NOTE_BYTES:
            return None
        if os.path.realpath(path) != path or not os.path.samestat(st, os.stat(path, follow_symlinks=False)):
            return None
        with os.fdopen(fd, "rb", closefd=False) as f:
            raw = f.read(MAX_NOTE_BYTES + 1)
    except OSError:
        return None
    finally:
        os.close(fd)
    if len(raw) > MAX_NOTE_BYTES:
        return None
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _handles(authors):
    return {str(a).strip().lower() for a in authors or []}


def attempts_used(attempts, sid, authors, task, version=None):
    """Official attempts on ``(task, version)`` by ``authors``, up to and including ``sid``'s last ledger row.

    RULES.md: each author has at most three attempts per task and task
    version, shared across both regimes. Handles compare case-insensitively.
    A row with ``uses_attempt`` false is the rerun of an entry merged before
    the freeze, which counts as no attempt. Neither do an author's first three
    claims that stopped early (``stopped_early``, from suite version 0.2).
    official.py prepare counts with the same function.
    For a multi-author entry, returns the highest attempt count among its
    authors (the count checked by the cap).
    """
    mine = _handles(authors)
    if not mine:
        return 0
    rows = [a for a in attempts
            if ((a.get("task_versions") or {}).get(task) or a.get("task_version")) == version]
    last = max((i for i, a in enumerate(rows) if a.get("submission_id") == sid), default=len(rows) - 1)
    upto = rows[:last + 1]
    return max(early_stop.attempts_used(upto, h, task, version) for h in mine)


# The per-task fields of an envelope that a fresh-seed-pair run of the attempt gives anew.
PER_TASK = ("tasks", "valid_tasks", "verdicts", "stage_a", "stage_a_instance_specific")


def effective_envelope(record):
    """The envelope the board reads for a result record: its first run's, with each fresh-seed-pair run
    of the same attempt (``fresh_seed_pair_runs``, in order) laid over it on the tasks that run claimed.

    A fresh-seed-pair run runs and claims only the tasks the first run owed it (RULES.md, Attempts), so
    its envelope gives those tasks' result, validity, verdict and stage-A rows; the first run's stand on
    every other task. A task such a run settles leaves ``fresh_seed_pair_tasks``, and ``task_runs``
    maps it to that run's URL. The record itself is never changed: each envelope keeps its own hash."""
    env = dict(record.get("envelope") or {})
    runs = record.get("fresh_seed_pair_runs") or []
    env["task_runs"] = {}
    if not runs:
        return env
    for key in PER_TASK:
        if isinstance(env.get(key), dict):
            env[key] = dict(env[key])
    owed = list(env.get("fresh_seed_pair_tasks") or [])
    for run in runs:
        renv = run.get("envelope") or {}
        for task in ((renv.get("claim") or {}).get("claims") or []):
            for key in PER_TASK:
                src = renv.get(key) if isinstance(renv.get(key), dict) else {}
                if task in src:
                    env.setdefault(key, {})[task] = src[task]
                elif isinstance(env.get(key), dict):
                    env[key].pop(task, None)  # e.g. no decode at all when that run's checks failed
            owed = [t for t in owed if t != task] + [t for t in renv.get("fresh_seed_pair_tasks") or [] if t == task]
            env["task_runs"][task] = run.get("run_url")
    env["fresh_seed_pair_tasks"] = owed
    env["valid"] = any((env.get("valid_tasks") or {}).values())
    return env


def add_extras(root, record):
    """Put the held-out codes and reported-only tasks of board/extras/<id>.json into the envelope the board reads,
    and return that record, or None while there is none for this very result: each then shows as not published."""
    env = record["envelope"]
    doc = _json(root / "board" / "extras" / f"{record['submission_id']}.json", {})
    if not env.get("extras") or doc.get("envelope_sha256") != env.get("envelope_sha256"):
        doc = {}
    for kind, names in (env.get("extras") or {}).items():
        env[kind] = doc.get(kind) or {n: {"missing": "not published yet"} for n in names}
    return doc or None


def last_rescore(rescore, record):
    """The weekly re-score's outcome for a board record: {date, run_url, passed}, or None.

    None too when it was computed for other envelopes than the record holds now, such as before a rerun
    replaced the result or a fresh seed pair was added to it."""
    results = rescore.get("results") if isinstance(rescore, dict) else None
    r = results.get(record["submission_id"]) if isinstance(results, dict) else None
    if not isinstance(r, dict) or not isinstance(r.get("passed"), bool):
        return None
    runs = [record, *(record.get("fresh_seed_pair_runs") or [])]
    now = [(x.get("envelope") or {}).get("envelope_sha256") for x in runs]
    if None in now or r.get("envelopes") != now:
        return None
    return {"date": rescore.get("date"), "run_url": rescore.get("run_url"), "passed": r["passed"]}


def _load_pending(root, pending, entries):
    """Load pending entries from ``pending`` (or ``board/pending.json``), hiding any that already have a result."""
    path = pathlib.Path(pending) if pending else root / "board" / "pending.json"
    raw = _json(path, {})
    items = raw.get("entries", []) if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
    out = []
    for item in items:
        if not isinstance(item, dict):
            continue
        sid = item.get("submission_id")
        if not isinstance(sid, str) or not sid or sid in entries:
            continue
        out.append(item)
    return out


def load_board(root=ROOT, rescore=None, pending=None):
    root = pathlib.Path(root)
    rescore = _json(pathlib.Path(rescore), {}) if rescore else {}
    suite = json.loads((root / "suite" / "suite.json").read_text())
    manifest = _json(root / "suite" / "tasks" / "MANIFEST.json", {}).get("tasks", {})
    leaders = json.loads((root / "board" / "leaders.json").read_text())["leaders"]
    attempts = _json(root / "board" / "attempts.json", {}).get("attempts", [])
    ledger_ver = {a.get("submission_id"): a.get("task_version") for a in attempts if a.get("submission_id")}
    # One entry per ranked name: from suite version 0.2 a task has one in each time category it is ranked in.
    tasks = {}
    for name in categories.ranked(suite):
        for t in suite["tasks"]:
            if t["id"].rsplit("-", 2)[0] != categories.task_of(name):
                continue
            entry = tasks.setdefault(name, {"name": name, "track": t["track"], "code": t["code"], "p": t["p"],
                                            "role": t["role"], "bases": {}, "category": categories.category_of(name),
                                            "version": categories.task_version(suite, name),
                                            "noise": t.get("noise"), "source": t.get("source"),
                                            # A generated circuit has no page on the QEC Challenge.
                                            "on_qec_challenge": "source" not in t,
                                            # A gate has rounds on each side of it, as its generator's source says.
                                            "gate_rounds": [t["source"]["before"], t["source"]["after"]]
                                            if t["track"] == "logical-gates" else None})
            entry["bases"][t["basis"]] = {"id": t["id"], **manifest.get(t["id"], {})}
    entries = {}
    for p in sorted((root / "board" / "results").glob("*.json")) if (root / "board" / "results").exists() else []:
        r = json.loads(p.read_text())
        sub = _json(root / "submissions" / r["submission_id"] / "submission.json", {})
        r["declared"] = sub if isinstance(sub, dict) else {}
        r["note_md"] = read_note(root, r["submission_id"])
        r["rescore"] = last_rescore(rescore, r)
        # Pages, exports and evidence levels all read the attempt as it stands, fresh seed pair included.
        r["recorded_envelope"], r["envelope"] = r.get("envelope") or {}, effective_envelope(r)
        r["extras"] = add_extras(root, r)
        ver = r.get("task_version") or (r.get("envelope") or {}).get("task_version") or ledger_ver.get(r["submission_id"])
        r["task_version"] = ver
        per = (r.get("envelope") or {}).get("task_versions") or {}
        r["attempts"] = {t: attempts_used(attempts, r["submission_id"], r.get("authors"), t, per.get(t) or ver)
                         for t in (r["envelope"].get("tasks") or {})}
        entries[r["submission_id"]] = r
    dates = _result_dates(root)
    for sid, e in entries.items():
        e["result_date"] = dates.get(sid)
    updated = max((e["result_date"] for e in entries.values() if e["result_date"]), default=None)
    order = [s for s in _results_order(root) if s in entries]
    order += [s for s in sorted(entries) if s not in order]
    # Draft figures from the main freeze run: each task's best baseline and its pooled LFR.
    main_run = _json(root / "freeze" / "main_run.json", {})
    main_run = main_run if isinstance(main_run, dict) else {}
    freeze_params = _json(root / "freeze" / "params.json", {})
    pending_entries = _load_pending(root, pending, entries)
    return {"suite": suite, "tasks": tasks, "entries": entries, "order": order, "leaders": leaders,
            "updated": updated, "attempts": attempts, "main_run": main_run, "freeze_params": freeze_params,
            "pending": pending_entries, "status": "frozen" if suite.get("frozen") else "draft"}


def shard_shots(env, task):
    """The hashes of the seed-A shots an official run decoded on a task, one item per shard; None where a result has none."""
    a = (((env.get("tasks") or {}).get(task) or {}).get("stage_a")) or {}
    return [s.get("arrays") for s in a.get("shards") or [a]]


def shared_record(board, env, task):
    """(entry id, its row) of the reigning record on an entry's own shots, where that row is in the result of another
    baseline of the same run (official.py shared). (id, None) while that result is not on the board, or if it
    was replaced by one on other shots; None for any other result.

    From v0.2 the record has more shards than the other baselines (official.py shard_count). The row
    is then the sum over the shards that both decoded."""
    where = (((env.get("claim") or {}).get("shared_run") or {}).get("records") or {}).get(task)
    if not where:
        return None
    other = (board["entries"].get(where["result"]) or {}).get("envelope") or {}
    result = (other.get("tasks") or {}).get(task) or {}
    row, mine, theirs = result.get("leader") or {}, shard_shots(env, task), shard_shots(other, task)
    if not all(mine) or mine != theirs[:len(mine)] or row.get("id") != where["id"]:
        return where["result"], None
    if len(mine) < len(theirs):
        if row.get("same_decode_as") != "claimant":
            return where["result"], None
        # Its shards are kept once, with the claimant's row (evaluate.py own_record).
        decs = [d.get("pooled") for d in (result["claimant"].get("shards") or [])[:len(mine)]]
        if len(decs) < len(mine) or not all(decs):
            return where["result"], None
        f, n = (sum(d[k] for d in decs) for k in ("failures", "shots"))
        row = {"id": row["id"], "pooled": {"failures": f, "shots": n, "lfr": f / n}}
    return where["result"], row


def first_shards(result, n):
    """(failures, shots) of a result over its first ``n`` shards, or None when it does not give them."""
    cl = result["claimant"]
    shards = cl.get("shards") or [cl]
    pools = [d.get("pooled") for d in shards[:n]]
    if len(pools) < n or not all(pools):
        return None
    return sum(p["failures"] for p in pools), sum(p["shots"] for p in pools)


def same_shots(board, task, entries):
    """The published comparisons of two decoders on the same seed-A shots of a task, for ``entries`` in their order.

    Each is {"entry", "other": submission ids, "shots", "failures": (entry's, other's), "paired": (shots only the
    entry got right, shots only the other did) or None}. There are two sources. An entry's own run can also decode
    the reigning record of that day, and publishes paired counts when the entry claimed a record. And two entries can
    have decoded the same shots, which the hashes of the shots show; if one has more shards, the shards both decoded
    count. Each set of shots compares its decoders with one of them, so the list grows with the entries, not with
    their pairs."""
    rows, first = [], {}
    for e in entries:
        sid, env, r = e["submission_id"], e["envelope"], task_result(e, task)
        hashes = shard_shots(env, task)
        if all(hashes):
            ref = first.setdefault(json.dumps(hashes[0], sort_keys=True), e)
            if ref is not e:
                theirs = shard_shots(ref["envelope"], task)
                n = min(len(hashes), len(theirs))
                mine, other = first_shards(r, n), first_shards(task_result(ref, task), n)
                if hashes[:n] == theirs[:n] and mine and other and mine[1] == other[1]:
                    rows.append({"entry": sid, "other": ref["submission_id"], "shots": mine[1],
                                 "failures": (mine[0], other[0]), "paired": None})
        ld, own = r.get("leader") or {}, r["claimant"]["pooled"]
        po = ld.get("pooled") or {}
        if ld.get("id") in (None, sid) or po.get("shots") != own["shots"]:
            continue
        a = (env.get("stage_a") or {}).get(task) or {}
        rows.append({"entry": sid, "other": ld["id"], "shots": own["shots"], "failures": (own["failures"], po["failures"]),
                     "paired": (a["wins"], a["losses"]) if "wins" in a else None})
    return rows


Z95 = 1.959963984540054  # evaluator/stats.py, which needs scipy


def basis_rates(result):
    """{"X": pooled-like counts of one basis} of a result, with the intervals the evaluator gives only for the pooled
    rate: evaluator/stats.py's Wilson 95% interval, and its one-sided 95% bound when there was no failure."""
    out = {}
    for tid, b in sorted((result["claimant"].get("bases") or {}).items()):
        f, n = b["failures"], b["shots"]
        p, den = f / n, 1 + Z95 * Z95 / n
        mid = (p + Z95 * Z95 / (2 * n)) / den
        half = Z95 * math.sqrt(p * (1 - p) / n + Z95 * Z95 / (4 * n * n)) / den
        out[tid.split("-")[-2].upper()] = {
            "failures": f, "shots": n, "lfr": p, "wilson95": [max(0.0, mid - half) if f else 0.0, min(1.0, mid + half) if f < n else 1.0],
            "cp_upper95": None if f else 1 - 0.05 ** (1 / n)}
    return out


def compared_entries(board, task):
    """The entries a task's comparison shows: every valid one of either regime, in the order the results reached main."""
    return [board["entries"][s] for s in board["order"] if is_valid(board["entries"][s], task)]


def stopped_early(env, task):
    """What a claim that stopped early was stopped on (evaluator/early_stop.py), or None."""
    return ((env.get("stage_a") or {}).get(task) or {}).get("stopped_early")


def record_apart(board, entry, task):
    """(id, pooled counts) of the reigning record of a task the entry did not claim, from the record's own official
    run, when the entry's run did not decode it (from suite version 0.2). For a claim that stopped early they are the
    known rate it was stopped against, as the envelope pins it. The counts are None while the board has no
    valid official result of it. None when the run decoded the record."""
    rid = (task_result(entry, task) or {}).get("leader_not_decoded")
    if not rid:
        return None
    stop = stopped_early(entry["envelope"], task)
    if stop:
        known = stop["known"]
        return rid, dict(known, lfr=known["failures"] / known["shots"])
    other = board["entries"].get(rid)
    if not other or other is entry or is_draft(other, task) or not is_valid(other, task):
        return rid, None
    return rid, task_result(other, task)["claimant"]["pooled"]


def has_categories(board):
    """Whether the board ranks tasks in more than one time category."""
    return len(categories.families(board["tasks"])) > 1


def family_size(board, task):
    """How many ranked names share the task's Holm-Bonferroni family: those of its time category."""
    return len(categories.families(board["tasks"])[categories.category_of(task)])


def siblings(board, task):
    """The ranked names of the same task, one per time category, `task` itself included."""
    return [n for n in board["tasks"] if categories.task_of(n) == categories.task_of(task)]


def task_budget(board, task):
    """The task's shots per basis and nominal time cap from suite.json, each None when unset."""
    shots, cap = categories.budget(board["suite"], task)
    return (shots if isinstance(shots, int) and shots > 0 else None,
            cap if isinstance(cap, (int, float)) and cap > 0 else None)


def draft_baseline(board, task):
    """(method name, pooled LFR) of the task's best baseline in the freeze runs, or None."""
    best = (board.get("main_run") or {}).get("best_baseline")
    rec = best.get(task) if isinstance(best, dict) else None
    if not isinstance(rec, dict) or not isinstance(rec.get("lfr"), (int, float)):
        return None
    return method_name(rec.get("baseline")) or str(rec.get("baseline", "-")), rec["lfr"]


# Shots in one chunk of the freeze runs (freeze/d1.py, CHUNK).
FREEZE_CHUNK = 2_000


def freeze_shots(board, task):
    """The shots, over both bases, behind the task's rate in freeze/main_run.json, or None when unknown.

    The file records rates only, so the count comes from the run sizes in freeze/params.json: every chunk
    of the main run or, for a baseline the confirm stage pinned (its record names a run of its own), the
    held-out chunks that stage decoded, "start:count" per basis."""
    rec = ((board.get("main_run") or {}).get("best_baseline") or {}).get(task) or {}
    try:
        params = board["freeze_params"]
        chunks = int(params["confirm"]["chunks"][task].split(":")[1]) if "run" in rec else params["main"]["chunks"][task]
        return 2 * FREEZE_CHUNK * chunks
    except (AttributeError, IndexError, KeyError, TypeError, ValueError):
        return None


def task_result(entry, task):
    """The entry's official result on one task, or None."""
    return (entry["envelope"].get("tasks") or {}).get(task)


def time_multiple(result):
    """The decoder's wall-clock as a multiple of serial BP+LSD-0's on the same shots, or None.

    Both come from the job that decoded the entry: every official job first times serial BP+LSD-0 on
    part of the shots, on its own CPU, and predicts its time for all of them (the time cap is ten times
    that). Seconds from two jobs cannot be compared, since runners differ in speed; the multiples can.
    A sharded task sums both over its shards: the wall-clock at its top level is that of the one shard
    closest to its cap, while its failure rate is pooled over all of them."""
    cl = (result or {}).get("claimant") or {}
    older = (result.get("stage_a") or {}).get("cap_calibration") if result else None
    wall, serial = [], []
    for job in cl.get("shards") or [cl]:
        cal = job.get("cap_calibration") or older
        wall.append(job.get("wall_seconds"))
        serial.append(cal.get("predicted_serial_seconds") if isinstance(cal, dict) else None)
    if not all(isinstance(t, (int, float)) and not isinstance(t, bool) and math.isfinite(t) and t > 0
               for t in wall + serial):
        return None
    return sum(wall) / sum(serial)


def result_label(entry, task=None):
    """'draft' or 'official' from the result envelope (or stage A of ``task``), or None if unset."""
    if task is not None:
        lbl = ((task_result(entry, task) or {}).get("stage_a") or {}).get("label")
        if lbl:
            return lbl
    return (entry.get("envelope") or {}).get("label")


def is_draft(entry, task=None):
    return result_label(entry, task) == "draft"


def known_answer_gate(entry):
    """The single-fault gate record from the entry's validity checks, or None."""
    checks = ((entry.get("envelope") or {}).get("checks") or {}).get("checks") or {}
    gate = checks.get("known_answer")
    return gate if isinstance(gate, dict) else None


def is_valid(entry, task):
    return bool((entry["envelope"].get("valid_tasks") or {}).get(task))


def is_record(entry, task):
    return bool(((entry["envelope"].get("verdicts") or {}).get(task) or {}).get("significant_record"))


def claimed_no_record(entry, task):
    """True when the entry's official run says it did not claim a record on ``task``, so the paired test
    against the reigning record was never run (RULES.md, Significant records). False when it did claim
    one, and when the result does not say."""
    row = (entry["envelope"].get("stage_a") or {}).get(task)
    return isinstance(row, dict) and row.get("claimed") is False


EVIDENCE_LEVELS = ("structurally_valid", "correctness_checked", "statistically_validated", "reproduced")


def evidence_level(entry, task):
    """The result's evidence level on ``task`` (RULES.md, Evidence levels), or None to show none.

    An envelope written since evidence levels exist records it in ``tasks[task].evidence_level``
    (None below structurally_valid). An older one is read with the same rule as
    evaluator/evaluate.py's ``evidence_level``, from the fields it already has; when it lacks one
    of them, nothing is shown. Result files are never rewritten: their hashes are bound."""
    env = entry.get("envelope") or {}
    r = task_result(entry, task)
    if not isinstance(r, dict):
        return None
    if "evidence_level" in r:
        lvl = r["evidence_level"]
        return lvl if lvl in EVIDENCE_LEVELS else None
    cl = r.get("claimant") or {}
    shots = (r.get("stage_a") or {}).get("shots_per_basis")
    if not isinstance(shots, int) or not all(isinstance(env.get(k), dict)
                                             for k in ("checks", "valid_tasks", "verdicts")):
        return None
    if cl.get("dnf", True) or not isinstance(cl.get("pooled"), dict):
        return None
    if not env["checks"].get("passed"):
        return "structurally_valid"
    if not (env["valid_tasks"].get(task) and cl["pooled"].get("shots") == len(cl.get("bases") or "XZ") * shots):
        return "correctness_checked"
    if not (env["verdicts"].get(task) or {}).get("significant_record"):
        return "statistically_validated"
    return "reproduced"


def replaces_instance_specific(entry, task):
    """A general significant record that also replaced the instance_specific leader (RULES.md).
    A draft record never replaces a reigning record, so a draft entry never counts here."""
    v = (entry["envelope"].get("verdicts") or {}).get(task) or {}
    return bool(entry["training_regime"] == "general" and not is_draft(entry) and v.get("significant_record")
                and v.get("replaces_instance_specific"))


def in_regime(entry, task, regime):
    """An entry is listed under its own regime, and a general record that replaced the
    instance_specific leader is listed under instance_specific too."""
    return entry["training_regime"] == regime or (regime == "instance_specific"
                                                  and replaces_instance_specific(entry, task))


def valid_rows(board, task, regime):
    """(entry, result) for valid entries on a task and regime, by pooled LFR."""
    rows = [(e, task_result(e, task)) for s, e in ((s, board["entries"][s]) for s in board["order"])
            if in_regime(e, task, regime) and is_valid(e, task)]
    return sorted(rows, key=lambda er: er[1]["claimant"]["pooled"]["lfr"])


def table_rows(board, task, regime):
    """The task table's rows in two groups, each a list of (entry, result): (records, unranked).

    The records are the reigning one, then the earlier ones, newest first: each replaced the one below it
    in a paired test. Every other valid entry is unranked, by pooled LFR. That includes a draft
    significant record, which replaces no leader (RULES.md). A reigning record with no valid result in
    this regime, such as a baseline not run yet, has no row."""
    lead_id = (leader(board, task, regime)[0] or {}).get("id")
    rows = valid_rows(board, task, regime)
    newest = {sid: -i for i, sid in enumerate(board["order"])}
    records = [er for er in rows if er[0]["submission_id"] == lead_id
               or (is_record(er[0], task) and not is_draft(er[0], task))]
    records.sort(key=lambda er: (er[0]["submission_id"] != lead_id, newest[er[0]["submission_id"]]))
    return records, [er for er in rows if er not in records]


def leader(board, task, regime):
    """(leader entry dict from leaders.json, is_initial)."""
    own = board["leaders"].get(f"{task}|{regime}")
    return (own, False) if own else (board["leaders"].get(f"{task}|initial"), True)
