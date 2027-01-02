"""Bookkeeping for an official run: what to run before it starts, and what to record after.

    python evaluator/official.py prepare --candidate DIR --id ID --commit SHA --out PLAN.json [--rerun] [--unclaimed]
        [--claim-tasks "TASK ..."]
    python evaluator/official.py shared  --candidates DIR --entries "PR:SHA:ID ..."   # the plan of a shared run
    python evaluator/official.py shared-ready --plan SHARED.json --artifacts FILE --branches FILE --run-id N
    python evaluator/official.py stage-b --plan PLAN.json --stage-a stage-a.json   # prints a job matrix
    python evaluator/official.py leader  --plan PLAN.json [--results DIR]   # prints a job matrix
    python evaluator/official.py held-out --plan PLAN.json   # prints a job matrix
    python evaluator/official.py reported --plan PLAN.json   # prints a job matrix
    python evaluator/official.py dnf     --results DIR --stage A|B [--plan PLAN.json]   # prints a job matrix
    python evaluator/official.py leader-is --results DIR --stage A|B --plan PLAN.json   # prints a job matrix
    python evaluator/official.py models  --results DIR --out DIR   # the error models those results were decoded with
    python evaluator/official.py archive --results DIR --out ARCHIVE.tar.gz [--commit SHA]   # prints its SHA-256
    python evaluator/official.py publish --envelope ENV.json --plan PLAN.json --run-url URL \
        [--archive-url URL --archive-sha256 HEX]
    python evaluator/official.py extras --envelope ENV.json --results DIR --run-url URL --archive-url URL \
        --archive-sha256 HEX

- prepare checks the candidate (already extracted with git archive onto the
  trusted checkout) with the trusted checkout's own submission checks
  (verify/check_submissions_format.py check_dir: envelope, modules, size
  caps, weights), refuses an id that already has a result on main unless
  --rerun says the rerun is deliberate, checks the attempt cap against
  board/attempts.json, and writes the plan: decoder, training regime, the
  tasks to run (every task the entry names) and the tasks it claims, each in
  its time category (evaluator/categories.py), plus the
  pull-request commit it was extracted from and the tree digest of
  submissions/<id>/ (verify/check_result_bindings.py). A claim is fixed here,
  before any shot is drawn. When the attempt ledger holds a fresh seed pair
  owed to this submission (its reigning record stayed DNF on a claimed task)
  and the submission is unchanged, the run is that protocol rerun (plan
  ``protocol_rerun``): it runs and claims only those tasks, and does not
  count as a new attempt. The attempt's settled tasks are not run again.
  The job matrices hold one job per task and shard (plan ``shards``).
  --unclaimed says the run is outside the queue of claiming runs: prepare
  refuses it for an entry that claims a task, and for a baseline.
  --claim-tasks, with --rerun, claims records for a merged entry whose
  submission.json claims none (claimed_later). Everything else is as for any
  claim: fresh seeds, every shard, and one of each author's attempts.
  From suite version 0.2, plan ``own_records`` lists the unclaimed tasks whose
  reigning record is the entry itself: one decode serves both (own_records).
  In the 1x time category a baseline gets fewer shards, unless it holds the
  record or claims the task (shard_count).
  From the same version, plan ``known_rates`` pins the failure rate of the
  reigning record on each claimed task, from its official results on main, for
  the early stop (evaluator/early_stop.py).
- shared plans a run that decodes several baselines on one set of shots
  (official-baselines.yml), from suite version 0.2. Each entry must be a
  baseline with no claims, so the only decode of a reigning record in the run is
  that of the baseline that holds it. prepare --shared takes the tasks whose
  record is in another entry's result (plan ``shared_run``).
- shared-ready lists the entries of such a run whose decodes are complete
  and which have no results pull request from it yet.
- leader lists the seed-A decodes of the reigning records: from suite version
  0.2 every shard of the claimed tasks, before it those of every task. With
  --results, the entry's own seed-A decodes, it leaves out the tasks whose
  claim stops early.
- dnf lists the decodes that were DNF at a stage, as a job matrix for the
  rerun on the same inputs on a fresh runner: each task whose claimant was
  DNF (role claimant), and each claimed task whose reigning record was DNF
  (role leader).
- leader-is lists, after those reruns, the claimed tasks of a general entry
  whose instance_specific leader is a different entry and needs its own decode.
- models copies the detector error model of every basis the results decoded
  from the built suite to OUT/models/, each checked against its pin in
  suite/*MANIFEST.json. Only jobs that have built the suite can run it.
- archive checks every .npy array a run saved (detection events,
  observables, per-shot failure masks) against the SHA-256 its result.json
  records, and packs the run's results into one reproducible .tar.gz. The
  publish job attaches it to a GitHub release per run, so a result can be
  re-scored (evaluate.py rescore) long after the run's 30-day Actions
  artifacts expire. It first refuses a run whose jobs did not all use the
  commit of main the run picked, or used different worker images. Nothing has
  been written yet at that point. If the jobs left the error models (models/),
  it checks that none is missing and adds MODELS.json, which gives the model
  id and SHA-256 of each.
- publish refuses a run whose claimed tasks have other reigning records on
  main than when it was prepared. It writes board/results/<id>.json, bound to the evaluated commit and
  tree digest and linking that archive, appends the attempt to the public
  ledger, with the protocol reruns the run made and the claims that stopped
  early (row ``stopped_early``; early_stop.attempts_used counts them), and moves the reigning
  record of each task the entry won. A fresh-pair rerun never replaces the
  record: it is appended to its ``fresh_seed_pair_runs``, each entry with its
  own run, archive and envelope, and it adds to the attempt's own ledger row.
  Only an
  official result moves a reigning record: a draft one (any run before the
  freeze) is recorded and shown, but the leaders stay as they are.
- extras writes board/extras/<id>.json: the results of the held-out codes and
  reported-only tasks, which no verdict reads, so they arrive after the result.
  The envelope lists them by name (``extras``), and the record names that
  envelope by its hash, so the board shows it beside no other result.
"""

import argparse
import ast
import gzip
import hashlib
import json
import pathlib
import re
import shutil
import struct
import sys
import tarfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "verify"))
sys.path.insert(0, str(ROOT / "evaluator"))
from check_result_bindings import tree_sha256  # noqa: E402  one digest for the run and the check on main
# The candidate is checked by the trusted checkout's rules, never by code from the candidate.
import check_submissions_format as submission_format  # noqa: E402
from attribution import HANDLE  # noqa: E402
from check_submission_scope import SUBMISSION_ID_RE, is_submission_file  # noqa: E402
import categories  # noqa: E402
import early_stop  # noqa: E402
import held_out  # noqa: E402
import reported  # noqa: E402
from shards import unit_name  # noqa: E402
BOARD = ROOT / "board"
SUBMISSIONS = ROOT / "submissions"
SUITE = ROOT / "suite" / "suite.json"
TASKS = ROOT / "suite" / "tasks"
MAX_ATTEMPTS = early_stop.MAX_ATTEMPTS
MAX_JOBS = 256  # GitHub starts no more jobs than this from one matrix


def load_suite():
    return json.loads(SUITE.read_text())


def suite_version():
    return load_suite()["version"]


def task_version(task, suite=None):
    """A ranked task's version (evaluator/categories.py)."""
    return categories.task_version(suite or load_suite(), task)


def row_version(row, task):
    """The version of `task` that a ledger row's attempt counted against. Rows written before per-task
    versions carry only the suite version; rows with no version at all count against none."""
    return (row.get("task_versions") or {}).get(task) or row.get("task_version")


def ranked_tasks():
    """Every ranked name: from suite version 0.2, a task has one per time category (evaluator/categories.py)."""
    return categories.ranked(load_suite())


def load(path, default):
    p = pathlib.Path(path)
    return json.loads(p.read_text()) if p.exists() else default


def candidate_problems(d, sid):
    """Every reason the candidate directory ``d`` cannot be run as submission ``sid``. The rules are the
    trusted checkout's: the layout of check_submission_scope.py, all of check_submissions_format.py's
    check_dir (envelope schema and form, decoder rules, module syntax, size caps, weights safety), and
    the fields the plan reads, checked again here so prepare never relies on an earlier job. An entry of an
    earlier suite version passes only as a rerun: unchanged since its official result on main (has_result)."""
    if d.is_symlink() or not d.is_dir():
        return [f"submissions/{sid}/ is not a directory in the candidate"]
    out = []
    for f in sorted(d.iterdir()):
        if f.is_symlink() or not f.is_file():
            out.append(f"{f.name} is not a regular file; a submission is one flat directory of regular files")
        elif not is_submission_file(f.name):
            out.append(f"{f.name} is not a file a submission may hold (submission.json, .py modules, .npz or .safetensors)")
    if out:
        return out
    out = submission_format.check_dir(str(d), ranked_tasks(), suite_version(), str(BOARD / "results"))
    if out:
        return out
    sub = json.loads((d / "submission.json").read_text())
    if sub.get("submission_id") != sid:
        out.append(f"submission_id {sub.get('submission_id')!r} is not --id {sid!r}")
    authors = sub.get("authors")
    if not isinstance(authors, list) or not authors or not all(isinstance(a, str) and HANDLE.fullmatch(a) for a in authors):
        out.append("authors must be a non-empty list of GitHub @handles")
    claims = sub.get("claims", [])
    if not isinstance(claims, list) or not all(isinstance(c, str) for c in claims):
        out.append("claims must be a list of task names")
    elif len(set(claims)) != len(claims):
        out.append("claims names a task twice")
    if sub.get("training_regime") not in submission_format.REGIMES:
        out.append(f"training_regime must be one of {list(submission_format.REGIMES)}")
    decoder = sub.get("decoder")
    if not isinstance(decoder, str) or not submission_format.DECODER_RE.fullmatch(decoder):
        out.append(f"decoder {decoder!r} must be \"module:attribute\"")
    return out


def check_not_recorded(d, sid, rerun):
    """Refuse a second official run of ``sid`` unless ``rerun`` says it is deliberate.

    A result on main (board/results/<id>.json) means the id was already run: publish would overwrite
    that record. --rerun allows it, for a deliberate rerun (the baselines at the freeze); with no
    result to replace, --rerun is refused, so it is never left on by mistake. submissions/<id>/ on
    main is normal by itself (a baseline merged before its run, an entry merged before its results
    pull request): it is refused only when it differs from the candidate, because the result would
    then bind a directory main does not hold (verify/check_result_bindings.py)."""
    recorded = (BOARD / "results" / f"{sid}.json").exists()
    on_main = SUBMISSIONS / sid
    differs = on_main.is_dir() and tree_sha256(on_main) != tree_sha256(d)
    if rerun:
        if not recorded:
            raise SystemExit(f"--rerun: board/results/{sid}.json is not on main, so there is no result to rerun")
        print(f"::warning::deliberate rerun of {sid}: its result on main, board/results/{sid}.json, will be replaced"
              + (f"; submissions/{sid}/ differs from the one on main" if differs else ""), file=sys.stderr)
        return
    if recorded:
        raise SystemExit(f"board/results/{sid}.json is already on main: {sid} has had its official run. "
                         "A deliberate rerun needs the maintainer's rerun input (prepare --rerun)")
    if differs:
        raise SystemExit(f"submissions/{sid}/ on main differs from the candidate: an official run evaluates "
                         "the directory main holds, or a new submission id")


def replaces_a_draft(d, sid, suite):
    """Whether a rerun of ``sid`` is the one RULES.md promises an entry merged before the freeze.

    The suite is frozen, the result on main is still a draft one, and the candidate is the merged entry,
    unchanged since that result. The result this run publishes is official, so an entry gets it once."""
    rec = load(BOARD / "results" / f"{sid}.json", {})
    on_main = SUBMISSIONS / sid
    return bool(suite.get("frozen") and (rec.get("envelope") or {}).get("label") == "draft" and on_main.is_dir()
                and tree_sha256(on_main) == tree_sha256(d) == rec.get("submission_tree_sha256"))


def same_decoder(d, sub, lead):
    """Whether the candidate ``d`` is the decoder that ``lead``, an entry of board/leaders.json, names: the
    directory on main, unchanged, or the copy freeze/make_baselines.py writes of a pinned baseline."""
    if lead["submission"] == f"submissions/{lead['id']}":
        on_main = SUBMISSIONS / lead["id"]
        return on_main.is_dir() and tree_sha256(on_main) == tree_sha256(d) and lead["decoder"] == sub["decoder"]
    if not sub.get("baseline") or {f.name for f in d.iterdir()} != {"decoder.py", "submission.json"}:
        return False
    sys.path.insert(0, str(ROOT / "freeze"))
    from make_baselines import decoder_source
    source = decoder_source(lead["decoder"].split(":", 1)[1], load_suite()["max_iter"])
    return sub["decoder"] == "decoder:decoder" and (d / "decoder.py").read_text() == source


def reigning(leaders, task, regime):
    """The entry of board/leaders.json that holds the reigning record on ``task`` in ``regime``, or None."""
    return leaders.get(f"{task}|{regime}") or leaders.get(f"{task}|initial")


def shard_count(suite, task, claimed, baseline, holds_record):
    """How many shards decode an entry on ``task``. A claimed task gets all of the suite's, since the paired test
    needs them. An unclaimed one is not tested, so it gets one. A baseline gets all of them, claimed or not: its
    rate is what claims are read against. From suite version 0.2, one that holds no record gets fewer in either
    category (categories.baseline_shards)."""
    if not claimed and not baseline:
        return 1
    if claimed or holds_record or not categories.in_force(suite["version"]):
        return suite["shards"]
    return categories.baseline_shards(suite, task)


def claimed_later(args, d, sub, tasks, ledger, tree):
    """The tasks this run claims: those of submission.json or, for a merged entry that claims none there, those of
    --claim-tasks (issue #377).

    The entry cannot be edited once its result is on main, and the same decoder under a new id is a duplicate, so
    its author asks for the rerun instead. It must be the directory main holds and the result was made with. The
    rerun replaces that result. So an entry that won a record this way is not run again, and one that claimed
    without winning must claim the same tasks again: a run never drops a claim from the entry's page."""
    sid, own = args.id, sub.get("claims", [])
    asked = None if args.claim_tasks is None else args.claim_tasks.split()
    if asked is not None:
        if not asked or len(set(asked)) != len(asked) or not set(asked) <= set(tasks):
            raise SystemExit("--claim-tasks: name one or more of the entry's tasks, each once: " + " ".join(tasks))
        if not args.rerun or args.unclaimed or sub.get("baseline") or own:
            raise SystemExit("--claim-tasks is for the --rerun of an entry that is not a baseline and whose "
                             "submission.json claims no task, without --unclaimed")
        on_main, rec = SUBMISSIONS / sid, load(BOARD / "results" / f"{sid}.json", {})
        if not on_main.is_dir() or not tree == tree_sha256(on_main) == rec.get("submission_tree_sha256"):
            raise SystemExit(f"--claim-tasks: submissions/{sid}/ must be merged, and unchanged since its official result")
    if args.rerun and not own:
        rows = [r for r in ledger if r.get("submission_id") == sid and r.get("submission_tree_sha256") == tree]
        if any(r.get("significant_records") for r in rows):
            raise SystemExit(f"{sid} won a record when it was rerun with a claim: another rerun would replace that result")
        dropped = [t for t in (rows[-1]["claims"] if rows else []) if t not in (asked or [])]
        if dropped:
            raise SystemExit(f"{sid} claimed {', '.join(dropped)} in an earlier rerun, which this one would replace: "
                             "name them in --claim-tasks too")
    return own if asked is None else [t for t in tasks if t in asked]


def own_records(d, sub, tasks, claims):
    """The tasks whose reigning record, in the entry's regime, is the entry itself, from suite version 0.2.

    Its one decode is then also the reigning record's row (evaluate.py own_record). A claimed task is left
    out: its verdict and its DNF reruns rest on a decode of the reigning record. So is one whose code is not
    the record's: the result then has no row for the record, as for any other entry."""
    if not categories.in_force(suite_version()):
        return []
    leaders, out = load(BOARD / "leaders.json", {"leaders": {}})["leaders"], []
    for t in tasks:
        lead = reigning(leaders, t, sub["training_regime"])
        if t in claims or lead["id"] != sub["submission_id"]:
            continue
        if same_decoder(d, sub, lead):
            out.append(t)
        else:
            print(f"::warning::{lead['id']} holds the record on {t} with other code than this candidate's, so its "
                  "decode does not stand for the record", file=sys.stderr)
    return out


def known_rates(tasks, regime, versions):
    """{task: the known rate of its reigning record in ``regime``} (early_stop.known_rate), from the results on main.
    A result counts only while it is of the decoder board/leaders.json names, unchanged."""
    leaders, out = load(BOARD / "leaders.json", {"leaders": {}})["leaders"], {}
    for t in tasks:
        lead = reigning(leaders, t, regime)
        d, rec = SUBMISSIONS / lead["id"], load(BOARD / "results" / f"{lead['id']}.json", None)
        if rec and (not d.is_dir() or rec.get("submission_tree_sha256") != tree_sha256(d)
                    or not same_decoder(d, json.loads((d / "submission.json").read_text()), lead)):
            out[t] = {"id": lead["id"], "missing": "the record's official result is of other code than the record's"}
        else:
            out[t] = early_stop.known_rate(rec, lead, t, versions[t])
    return out


ENTRY = re.compile(rf"([0-9]+):([0-9a-f]{{40}}):({SUBMISSION_ID_RE.pattern.strip('^$')})")


def check_shareable(sub, sid):
    """Refuse an entry that may not take part in a shared run: only a baseline with no claims may."""
    if not categories.in_force(suite_version()):
        raise SystemExit(f"a shared run starts with suite version 0.2, and suite/suite.json is at {suite_version()}")
    if sub.get("baseline") is not True:
        raise SystemExit(f"{sid} is not a baseline: only baselines can share their shots")
    if sub.get("claims"):
        raise SystemExit(f"{sid} claims {', '.join(sub['claims'])}: a claim is judged in a run of its own")


def cmd_shared(args):
    entries = [ENTRY.fullmatch(e) for e in args.entries.split()]
    if not entries or not all(entries):
        raise SystemExit("--entries must be one or more <pull request>:<full commit SHA>:<submission id>, "
                         "separated by spaces")
    subs = {}
    for _, _, sid in (e.groups() for e in entries):
        if sid in subs:
            raise SystemExit(f"{sid} is listed twice")
        d = pathlib.Path(args.candidates) / "submissions" / sid
        problems = candidate_problems(d, sid)
        if problems:
            raise SystemExit(f"submissions/{sid}/ fails the submission checks:\n  " + "\n  ".join(problems))
        subs[sid] = json.loads((d / "submission.json").read_text())
        check_shareable(subs[sid], sid)
    leaders = load(BOARD / "leaders.json", {"leaders": {}})["leaders"]
    on, record, holds = {}, {}, set()  # on: the entries of each task; record: the id of the reigning record each is shown against
    for sid, sub in subs.items():
        for t in (t.split("@", 1)[0] for t in sub["task_ids"]):
            lead = reigning(leaders, t, sub["training_regime"])
            if t not in ranked_tasks() or not lead:
                raise SystemExit(f"{sid}: {t} is not a ranked task, or has no initial record in board/leaders.json")
            on.setdefault(t, []).append(sid)
            record[t, sid] = lead["id"]
        # The one entry whose decode is also the record's, if it takes part. No other decode of the record is made.
        d = pathlib.Path(args.candidates) / "submissions" / sid
        holds |= {(t, sid) for t in own_records(d, sub, [t.split("@", 1)[0] for t in sub["task_ids"]], [])}
    include = []
    for pr, sha, sid in (e.groups() for e in entries):
        elsewhere = {t: {"id": record[t, sid], "result": record[t, sid]} for t in on
                     if sid in on[t] and record[t, sid] != sid and (t, record[t, sid]) in holds}
        include.append({"pr_number": pr, "commit_sha": sha, "submission_id": sid,
                        "records": json.dumps(elsewhere, separators=(",", ":"))})
    print(json.dumps({"include": include, "tasks": list(on)}))


def cmd_shared_ready(args):
    names = pathlib.Path(args.artifacts).read_text().split()
    branches = set(pathlib.Path(args.branches).read_text().split())
    out = []
    for e in json.loads(pathlib.Path(args.plan).read_text())["include"]:
        sid = e["submission_id"]
        if f"results/{sid}-{args.run_id}" in branches:
            print(f"{sid}: its results pull request from this run exists already", file=sys.stderr)
        elif not any(n.startswith(f"{sid}.results-decide-a-") for n in names):
            print(f"::warning::{sid} is not published: its decodes did not all finish. Rerun the failed jobs",
                  file=sys.stderr)
        else:
            out.append(e)
    print(json.dumps({"include": out}))


def cmd_prepare(args):
    if not re.fullmatch(r"[0-9a-f]{40}", args.commit):
        raise SystemExit("--commit must be a full 40-hex commit SHA")
    if not SUBMISSION_ID_RE.fullmatch(args.id):
        raise SystemExit("--id must be a submission id: lowercase letters, digits and hyphens")
    d = pathlib.Path(args.candidate) / "submissions" / args.id
    problems = candidate_problems(d, args.id)
    if problems:
        raise SystemExit(f"the candidate submissions/{args.id}/ fails the submission checks:\n  " + "\n  ".join(problems))
    sub = json.loads((d / "submission.json").read_text())
    tasks = [t.split("@", 1)[0] for t in sub["task_ids"]]
    if not tasks:
        raise SystemExit("task_ids is empty: an entry names at least one task")
    if len(set(tasks)) != len(tasks):
        raise SystemExit("task_ids names a task twice")
    unknown = sorted(set(tasks) - set(ranked_tasks()))
    if unknown:
        raise SystemExit(f"unknown tasks: {unknown}")
    claims = sub.get("claims", [])
    if not set(claims) <= set(tasks):
        raise SystemExit("every claimed task must be one of the entry's tasks")
    if args.unclaimed:
        # Claims are judged one at a time (RULES.md), and official.yml picks a run's queue from this input
        # alone. A fresh-seed-pair run claims the tasks it is owed, so its entry is refused here too.
        if claims:
            raise SystemExit(f"--unclaimed: {args.id} claims {', '.join(claims)}, so its run must wait for the other "
                             "claiming runs: start it again without the unclaimed input")
        if sub.get("baseline"):
            raise SystemExit(f"--unclaimed: {args.id} is a baseline, which runs in every shard of every task: "
                             "start it again without the unclaimed input")
    records = json.loads(args.shared) if args.shared is not None else None
    if records is not None:
        check_shareable(sub, args.id)
        if not set(records) <= set(tasks) or any(r["result"] == args.id for r in records.values()):
            raise SystemExit("--shared names a task the entry does not run, or the entry itself")
    version = suite_version()
    suite = load_suite()
    versions = {t: task_version(t, suite) for t in tasks}
    # From 0.2, checked here, before any job starts: without a budget or a starting record a job stops hours later.
    known = load(BOARD / "leaders.json", {"leaders": {}})["leaders"]
    for t in tasks if categories.in_force(suite["version"]) else ():
        if None in categories.budget(suite, t) or f"{t}|initial" not in known:
            raise SystemExit(f"{t} has no shot budget or cap in suite/suite.json, or no initial record in "
                             "board/leaders.json")
    ledger = load(BOARD / "attempts.json", {"attempts": []})["attempts"]
    authors = [a.strip().lower() for a in sub["authors"]]
    tree = tree_sha256(d)
    protocol = owed_fresh_pair(ledger, args.id, tree, tasks, versions)
    if protocol and args.rerun:
        raise SystemExit(f"{args.id} is owed a fresh seed pair: that run is the same attempt and takes no --rerun")
    if not protocol:
        # An owed fresh seed pair runs an id whose result is on main by design: publish appends to it.
        check_not_recorded(d, args.id, args.rerun)
        claims = claimed_later(args, d, sub, tasks, ledger, tree)
    if protocol and args.unclaimed:
        raise SystemExit(f"--unclaimed: {args.id} is owed a fresh seed pair, which claims its tasks: start it again "
                         "without the unclaimed input")
    if protocol:
        # The same attempt, so the cap is not checked again. Only the owed tasks are run and claimed:
        # the attempt's settled tasks keep the first run's result (publish appends, never replaces).
        claims = tasks = [t for t in tasks if t in protocol["tasks"]]
        print(f"a fresh-seed-pair rerun of {protocol['attempt_run_url']} on {', '.join(claims)}: "
              "the same attempt", file=sys.stderr)
    # The rerun of an entry merged before the freeze costs its authors nothing: publish marks its ledger row.
    free = args.rerun and args.claim_tasks is None and replaces_a_draft(d, args.id, suite)
    for task in ([] if protocol or free else claims):
        for a in authors:
            if early_stop.attempts_used(ledger, a, task, versions[task]) >= MAX_ATTEMPTS:
                raise SystemExit(
                    f"{a} has used all {MAX_ATTEMPTS} significant-record attempts on {task} ({versions[task]})"
                )
    plan = {"submission_id": args.id, "task_version": version, "task_versions": versions, "decoder": sub["decoder"],
            "training_regime": sub["training_regime"], "authors": sub["authors"],
            "baseline": bool(sub.get("baseline")), "tasks": tasks, "claims": claims,
            "tracks": sorted({t.split(".", 1)[0] for t in tasks}),
            "submission_commit": args.commit, "submission_tree_sha256": tree, "rerun": args.rerun,
            "leaders": leaders_of(claims)}
    held = {t for t in tasks if (reigning(known, t, sub["training_regime"]) or {}).get("id") == args.id}
    plan["shards"] = {t: shard_count(suite, t, t in claims, plan["baseline"], t in held) for t in tasks}
    if sum(plan["shards"].values()) > MAX_JOBS:
        raise SystemExit(f"the run needs {sum(plan['shards'].values())} jobs at once, and GitHub starts at most "
                         f"{MAX_JOBS} from one matrix: split the entry by task, or claim fewer tasks")
    # The held-out codes a general entry is scored on, drawn now that the submission is fixed. A fresh seed
    # pair is the same attempt, whose first run drew its codes already.
    if held_out.in_force(version) and sub["training_regime"] == "general" and not protocol:
        plan["held_out"] = held_out.draw(plan["tracks"], version)
    # The reported-only tasks, from the same version on. The first run of an attempt decoded them too.
    if held_out.in_force(version) and not protocol:
        names = reported.for_run(plan["tracks"], plan["training_regime"], categories.tasks_of(tasks), version)
        if names:
            plan["reported"] = names
    if plan.get("held_out") or plan.get("reported"):
        # Published after the result (extras). A plan without this is from an earlier run, whose envelope holds them.
        plan["extras_apart"] = True
    if claims and categories.in_force(version):
        plan["known_rates"] = known_rates(claims, sub["training_regime"], versions)
    own = own_records(d, sub, tasks, claims)
    if own:
        plan["own_records"] = own
    if records is not None:
        plan["shared_run"] = {"records": records}
    if protocol:
        plan["protocol_rerun"] = protocol
    if free:
        plan["uses_attempt"] = False
    pathlib.Path(args.out).write_text(json.dumps(plan, indent=1) + "\n")
    print(json.dumps({"include": shard_jobs(plan, tasks)}))


def shard_jobs(plan, tasks):
    """The job matrix of ``tasks``: one job per task and shard."""
    return [{"task": t, "shard": k} for t in tasks for k in range(plan["shards"][t])]


def cmd_leader(args):
    """The seed-A job matrix of the reigning records: every shard of the claimed tasks. No verdict reads the record's
    decode on another task, so only a run before suite version 0.2 decodes it there too."""
    plan = json.loads(pathlib.Path(args.plan).read_text())
    tasks = plan["claims"] if categories.in_force(plan["task_version"]) else plan["tasks"]
    if args.results:
        stops = stops_early(plan, pathlib.Path(args.results))
        for t, stop in stops.items():
            print(f"{t}: {early_stop.reason(stop)}", file=sys.stderr)
        tasks = [t for t in tasks if t not in stops]
    print(json.dumps({"include": shard_jobs(plan, tasks)}))


def cmd_stage_b(args):
    """The seed-B job matrix: every shard of the tasks stage-a.json sends on."""
    plan = json.loads(pathlib.Path(args.plan).read_text())
    tasks = json.loads(pathlib.Path(args.stage_a).read_text())["seed_b_tasks"]
    print(json.dumps({"include": shard_jobs(plan, tasks)}))


def first_tries(results, stage):
    """(directory, result) of each task and shard's first job at ``stage``: the claimant's own."""
    for p in sorted(pathlib.Path(results).glob(f"*.{stage}*/result.json")):
        r = json.loads(p.read_text())
        if p.parent.name == unit_name(r["task"], stage, r.get("shard", 0)):
            yield p.parent, r


def stops_early(plan, results):
    """The claims that stop early, from the entry's first decode of each seed-A shard (early_stop.stopped)."""
    decodes = {}
    for _, r in first_tries(results, "A"):
        decodes.setdefault(r["task"], []).append(r["decoders"]["claimant"])
    return early_stop.stopped(plan, decodes)


def owed_fresh_pair(ledger, sid, tree, tasks, versions):
    """The fresh seed pair the ledger owes this submission, as the plan's ``protocol_rerun``, or None.

    RULES.md: a claim whose reigning record stayed DNF is rerun on a fresh seed pair, under the same
    attempt. The run that found it records the owed tasks in its ledger row (``fresh_seed_pair``). The
    next official run of the same submission, unchanged (same tree digest) and on the same task
    versions, is that rerun. Anything else is a new attempt. The first run's result must be on main,
    since publish appends the rerun to that record."""
    rows = [r for r in ledger if r.get("submission_id") == sid and r.get("fresh_seed_pair")]
    if not rows:
        return None
    row = rows[-1]
    owed = row["fresh_seed_pair"]
    if (row.get("submission_tree_sha256") != tree or not set(owed) <= set(tasks)
            or any(row_version(row, t) != versions[t] for t in owed)):
        return None
    rec = load(BOARD / "results" / f"{sid}.json", None)
    if not rec or rec.get("run_url") != row["run_url"] or rec.get("submission_tree_sha256") != tree:
        raise SystemExit(f"the ledger owes {sid} a fresh seed pair from {row['run_url']}, but "
                         f"board/results/{sid}.json is not that run's result: merge its results pull request first")
    return {"attempt_run_url": row["run_url"], "envelope_sha256": rec["envelope"].get("envelope_sha256"),
            "tasks": list(owed)}


def cmd_held_out(args):
    """The held-out job matrix: one job per code the plan drew."""
    plan = json.loads(pathlib.Path(args.plan).read_text())
    print(json.dumps({"include": [{"code": c} for c in plan.get("held_out", [])]}))


def cmd_reported(args):
    """The reported-only job matrix: one job per task the plan lists."""
    plan = json.loads(pathlib.Path(args.plan).read_text())
    print(json.dumps({"include": [{"task": t} for t in plan.get("reported", [])]}))


def cmd_dnf(args):
    """Each DNF the protocol confirms once on the same inputs on a fresh runner: the claimant's, and,
    on the tasks the plan claims, the reigning record's (decoded in its own -leader job, or in the
    claimant's job when it ran both)."""
    claims = set(json.loads(pathlib.Path(args.plan).read_text())["claims"]) if args.plan else None
    results = pathlib.Path(args.results)
    out = []
    for d, r in first_tries(results, args.stage):
        job = {"task": r["task"], "shard": r.get("shard", 0)}
        if r["decoders"]["claimant"]["dnf"]:
            out.append(dict(job, role="claimant"))
        if claims is not None and r["task"] not in claims:
            continue
        own = results / f"{d.name}-leader" / "result.json"
        leader = (json.loads(own.read_text()) if own.exists() else r)["decoders"].get("leader")
        if leader and leader["dnf"]:
            out.append(dict(job, role="leader"))
    print(json.dumps({"include": out}))


def cmd_leader_is(args):
    """Tasks of a general claim whose instance_specific leader is a different entry, and so needs its
    own decode on the stage's shots. Only tasks the plan claims (an unclaimed task's comparison can
    change nothing), and only where the claimant finished and its claim did not stop early (an entry that sets no
    record replaces no instance_specific leader): official.yml runs this after the stage's DNF
    reruns, so a rerun's claimant replaces the first try's, and a claimant DNF after its rerun needs no
    leader. Seed B: only tasks that passed seed A against that leader too. evaluate.py
    leader_is_missing is the same rule, read back by adjudicate."""
    plan = json.loads(pathlib.Path(args.plan).read_text())
    claims = set(plan["claims"]) if plan.get("training_regime") == "general" else set()
    results = pathlib.Path(args.results)
    claims -= set(stops_early(plan, results))
    out = []
    keep = None
    if args.stage == "B":
        sa = results / "stage-a.json"
        keep = set(json.loads(sa.read_text()).get("seed_b_leader_is_tasks", [])) if sa.exists() else set()
    for d, r in first_tries(results, args.stage):
        if r["task"] not in claims or r.get("regime") != "general" or r.get("leader_is") in (None, r.get("leader")):
            continue
        if keep is not None and r["task"] not in keep:
            continue
        rerun = results / f"{d.name}-rerun" / "result.json"
        claimant = json.loads(rerun.read_text())["decoders"]["claimant"] if rerun.exists() else r["decoders"]["claimant"]
        if claimant["dnf"]:
            continue
        out.append({"task": r["task"], "shard": r.get("shard", 0)})
    print(json.dumps({"include": out}))


def npy_data_sha256(path):
    """SHA-256 of the data of a C-ordered .npy file: what evaluate.py's sha_array hashes. Standard library only."""
    raw = pathlib.Path(path).read_bytes()
    if raw[:6] != b"\x93NUMPY":
        raise ValueError(f"{path} is not an NPY file")
    size, start = (struct.unpack("<H", raw[8:10])[0], 10) if raw[6] == 1 else (struct.unpack("<I", raw[8:12])[0], 12)
    header = ast.literal_eval(raw[start:start + size].decode("latin1"))
    if header.get("fortran_order"):
        raise ValueError(f"{path} is Fortran-ordered")
    return hashlib.sha256(memoryview(raw)[start + size:]).hexdigest()


def expected_hashes(result):
    """{array file name: recorded SHA-256} for one result.json."""
    out = {}
    for tid, h in result.get("arrays", {}).items():
        out[f"{tid}.dets.npy"] = h["dets_sha256"]
        out[f"{tid}.obs.npy"] = h["obs_sha256"]
    for role, d in result.get("decoders", {}).items():
        for tid, b in (d or {}).get("bases", {}).items():
            out[f"{tid}.fail-{role}.npy"] = b["mask_sha256"]
    return out


def check_arrays(results):
    """Every problem with the arrays under ``results``: a recorded array missing, or not matching its hash."""
    problems, n = [], 0
    for p in sorted(pathlib.Path(results).glob("*/result.json")):
        r = json.loads(p.read_text())
        for name, want in sorted(expected_hashes(r).items()):
            f = p.parent / "arrays" / name
            n += 1
            if not f.exists():
                problems.append(f"{f.relative_to(results)} is missing")
            elif npy_data_sha256(f) != want:
                problems.append(f"{f.relative_to(results)} does not match the SHA-256 in {p.relative_to(results)}")
    return problems, n


# The fields of a job's environment record that must agree across a run. Not image_id: while no image is
# pinned, each job builds its own.
RUN_WIDE = ("evaluator_commit", "image_digest")


def check_one_evaluator(results, commit=None):
    """Every field of RUN_WIDE on which the run's jobs disagree. A null value counts (an image built by the
    job is not the pinned one); a record from before the fields existed names nothing, so it is left out.
    With ``commit``, the one the run picked, every job must also name exactly that commit."""
    results, problems = pathlib.Path(results), []
    records = {p.relative_to(results).as_posix(): json.loads(p.read_text()).get("environment") or {}
               for p in [*sorted(results.glob("*/result.json")), results / "checks.json"] if p.exists()}
    if commit is not None:
        wrong = {n: e.get("evaluator_commit") for n, e in records.items() if e.get("evaluator_commit") != commit}
        if wrong or not records:
            problems.append(f"evaluator_commit is not {commit}, the commit the run picked: "
                            + ("; ".join(f"{v} in {n}" for n, v in wrong.items()) or "no job left a record"))
    for field in RUN_WIDE:
        seen = {}
        for name, env in records.items():
            if field in env:
                seen.setdefault(env[field], []).append(name)
        if len(seen) > 1:
            problems.append(f"{field}: " + "; ".join(f"{v} in {', '.join(names)}" for v, names in seen.items()))
    return problems


class _Hashing:
    """A write-only file that also feeds every byte it writes to a hash."""

    def __init__(self, fh, digest):
        self.fh, self.digest = fh, digest

    def write(self, b):
        self.digest.update(b)
        return self.fh.write(b)

    def flush(self):
        self.fh.flush()


def pinned_models():
    """{model id: the SHA-256 of its .dem}, over the ranked, held-out and reported-only manifests."""
    return {tid: e["dem_sha256"] for path in (TASKS / "MANIFEST.json", held_out.MANIFEST, reported.MANIFEST)
            for tid, e in load(path, {"tasks": {}})["tasks"].items()}


def decoded_models(results):
    """The id of every model that a result under ``results`` was decoded with."""
    return sorted({tid for p in pathlib.Path(results).glob("*/result.json")
                   for tid in json.loads(p.read_text()).get("arrays", {})})


def cmd_models(args):
    pinned, out = pinned_models(), pathlib.Path(args.out) / "models"
    tids = decoded_models(args.results)
    for tid in tids:
        src = TASKS / f"{tid}.dem"
        if not src.exists() or hashlib.sha256(src.read_bytes()).hexdigest() != pinned.get(tid):
            raise SystemExit(f"{src.name}: missing or not the pinned bytes; run suite/build.py")
        out.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, out / src.name)
    print(json.dumps({"models": tids}))


def index_models(results):
    """Write MODELS.json, {archived path: {model, dem_sha256}}, for the error models in results/models/.

    A run that was started before the jobs kept them has none, and its archive gets no index."""
    found = {f.name.removesuffix(".dem"): f for f in (results / "models").glob("*")}
    if not found:
        return
    if sorted(found) != decoded_models(results):
        raise SystemExit("models/ does not hold exactly the error models the results were decoded with: "
                         f"{sorted(set(found) ^ set(decoded_models(results)))}")
    index = {f"models/{f.name}": {"model": tid, "dem_sha256": hashlib.sha256(f.read_bytes()).hexdigest()}
             for tid, f in sorted(found.items())}
    (results / "MODELS.json").write_text(json.dumps(index, indent=1) + "\n")


def cmd_archive(args):
    results = pathlib.Path(args.results)
    mixed = check_one_evaluator(results, args.commit)
    if mixed:
        raise SystemExit("the jobs of this run did not all use one evaluator and one worker image, so nothing is "
                         "published:\n  " + "\n  ".join(mixed))
    problems, n = check_arrays(results)
    if problems:
        raise SystemExit("the arrays do not match their recorded hashes:\n  " + "\n  ".join(problems))
    index_models(results)
    # Reproducible: sorted members, no timestamps or owners, a fixed gzip header. Streamed, so a
    # large run never sits in memory whole.
    digest = hashlib.sha256()
    with open(args.out, "wb") as fh:
        sink = _Hashing(fh, digest)
        with gzip.GzipFile(filename="", mode="wb", compresslevel=9, fileobj=sink, mtime=0) as gz, \
                tarfile.open(fileobj=gz, mode="w", format=tarfile.PAX_FORMAT) as tar:
            for f in sorted(p for p in results.rglob("*") if p.is_file()):
                info = tarfile.TarInfo(f.relative_to(results).as_posix())
                info.size, info.mode, info.mtime = f.stat().st_size, 0o644, 0
                with open(f, "rb") as data:
                    tar.addfile(info, data)
    packed_sha = digest.hexdigest()
    print(json.dumps({"archive": str(args.out), "sha256": packed_sha, "arrays_checked": n}))


def leaders_of(claims):
    """The entries of board/leaders.json that decide who leads each claimed task, in both regimes."""
    leaders = load(BOARD / "leaders.json", {"leaders": {}})["leaders"]
    return {k: leaders.get(k) for t in claims for k in (f"{t}|general", f"{t}|instance_specific", f"{t}|initial")}


def cmd_publish(args):
    env = json.loads(pathlib.Path(args.envelope).read_text())
    plan = json.loads(pathlib.Path(args.plan).read_text())
    sid = plan["submission_id"]
    # A claim is judged against the leaders at the commit prepare picked. They can have moved only if this
    # run was rerun after another one's result was merged: its verdict is then against an old leader.
    if "leaders" in plan and plan["leaders"] != leaders_of(plan["claims"]):
        raise SystemExit("a reigning record of a claimed task has moved on main since this run was prepared, so its "
                         "verdict is out of date: start a new official run")
    version = plan.get("task_version") or env.get("task_version") or suite_version()
    results = BOARD / "results"
    earlier = plan.get("protocol_rerun")
    # main may have moved since prepare: a result that landed meanwhile is replaced only by a deliberate
    # rerun. An owed fresh seed pair never replaces it: it is appended to that record below.
    if not earlier and (results / f"{sid}.json").exists() and not plan.get("rerun"):
        raise SystemExit(f"board/results/{sid}.json is already on main, and this run's plan is not a deliberate rerun")
    results.mkdir(parents=True, exist_ok=True)
    archive = {"url": args.archive_url, "sha256": args.archive_sha256} if args.archive_url else None
    if earlier:
        # The attempt's fresh seed pair: the first run's record stays as it is (its envelope, hash,
        # archive and verdicts on the settled tasks), and this run is appended to it, self-contained.
        rec = load(results / f"{sid}.json", None)
        if (not rec or rec.get("run_url") != earlier["attempt_run_url"]
                or rec.get("submission_tree_sha256") != plan["submission_tree_sha256"]):
            raise SystemExit(f"board/results/{sid}.json is not the result of {earlier['attempt_run_url']}, "
                             "the run that owed this fresh seed pair")
        run = {"run_url": args.run_url, "submission_commit": plan["submission_commit"],
               "submission_tree_sha256": plan["submission_tree_sha256"], "valid": env.get("valid", True)}
        if archive:
            run["arrays_archive"] = archive
        run["envelope"] = env
        rec["fresh_seed_pair_runs"] = rec.get("fresh_seed_pair_runs", []) + [run]
    else:
        rec = {"submission_id": sid, "task_version": version, "decoder": plan["decoder"],
               "training_regime": plan["training_regime"], "authors": plan["authors"],
               "baseline": plan["baseline"], "run_url": args.run_url,
               "submission_commit": plan["submission_commit"], "submission_tree_sha256": plan["submission_tree_sha256"],
               "valid": env.get("valid", True), "envelope": env}
        if archive:
            rec["arrays_archive"] = archive
        # A deliberate rerun replaces the record on main. Name the run it replaces, so the board shows
        # that an earlier draw was taken even when no claim wrote a ledger row for it. These fields sit
        # outside envelope_sha256, like run_url.
        prev = load(results / f"{sid}.json", None) if plan.get("rerun") else None
        if prev:
            rec["previous_run_url"] = prev.get("run_url")
            prev_sha = (prev.get("envelope") or {}).get("envelope_sha256")
            if prev_sha:
                rec["previous_envelope_sha256"] = prev_sha
    won = [t for t, v in env.get("verdicts", {}).items() if v.get("significant_record") and t in plan["claims"]]
    label = env.get("label", "draft")
    stops = [t for t in env.get("stopped_early_tasks", []) if t in plan["claims"]]
    if plan["claims"]:
        ledger = load(BOARD / "attempts.json", {"attempts": []})
        # The protocol reruns of this run on its claimed tasks, and the tasks it owes a fresh seed pair.
        reruns = [dict(x, run_url=args.run_url) for x in env.get("protocol_reruns", []) if x["task"] in plan["claims"]]
        owed = [t for t in env.get("fresh_seed_pair_tasks", []) if t in plan["claims"]]
        if earlier:
            # A fresh-pair rerun is the same attempt: it adds to that attempt's row, never a row of its own.
            rows = [r for r in ledger["attempts"]
                    if r.get("submission_id") == sid and r.get("run_url") == earlier["attempt_run_url"]]
            if not rows:
                raise SystemExit(f"no attempt of {sid} from {earlier['attempt_run_url']} in the ledger")
            row = rows[-1]
            row["protocol_reruns"] = row.get("protocol_reruns", []) + [
                {"kind": "fresh_seed_pair_run", "tasks": plan["claims"], "run_url": args.run_url,
                 "significant_records": won}] + reruns
            row["significant_records"] = [t for t in row["claims"] if t in set(row["significant_records"]) | set(won)]
            # An attempt gets one fresh seed pair (RULES.md): its rerun never owes another.
            if owed:
                raise SystemExit(f"the fresh-seed-pair rerun of {sid} owes another pair on {owed}: "
                                 "an attempt gets one; the envelope should have failed those claims")
            row["fresh_seed_pair"] = []
            if stops:  # beside any task that the first run stopped
                row["stopped_early"] = [t for t in row["claims"] if t in {*row.get("stopped_early", []), *stops}]
        else:
            versions = plan.get("task_versions") or {t: task_version(t) for t in plan["claims"]}
            row = {"submission_id": sid, "task_version": version,
                   "task_versions": {t: versions[t] for t in plan["claims"]}, "label": label,
                   "authors": plan["authors"], "claims": plan["claims"], "training_regime": plan["training_regime"],
                   "significant_records": won, "run_url": args.run_url,
                   "submission_tree_sha256": plan["submission_tree_sha256"],
                   "protocol_reruns": reruns, "fresh_seed_pair": owed}
            if not plan.get("uses_attempt", True):
                row["uses_attempt"] = False
            if stops:
                row["stopped_early"] = stops
            ledger["attempts"].append(row)
        (BOARD / "attempts.json").write_text(json.dumps(ledger, indent=1) + "\n")
    (results / f"{sid}.json").write_text(json.dumps(rec, indent=1) + "\n")
    moved = won if label == "official" else []
    if moved:
        leaders = json.loads((BOARD / "leaders.json").read_text())
        for t in moved:
            new = {"id": sid, "submission": f"submissions/{sid}", "decoder": plan["decoder"]}
            leaders["leaders"][f"{t}|{plan['training_regime']}"] = new
            # A general record that also beat the instance_specific leader replaces it too.
            if plan["training_regime"] == "general" and env["verdicts"][t].get("replaces_instance_specific"):
                leaders["leaders"][f"{t}|instance_specific"] = dict(new)
        (BOARD / "leaders.json").write_text(json.dumps(leaders, indent=1) + "\n")
    print(json.dumps({"submission_id": sid, "label": label, "significant_records": won, "leaders_moved": moved}))


def cmd_extras(args):
    env = json.loads(pathlib.Path(args.envelope).read_text())
    claim = env["claim"]
    sid = claim["submission_id"]
    rec = {"submission_id": sid, "submission_commit": claim["submission_commit"],
           "submission_tree_sha256": claim["submission_tree_sha256"], "run_url": args.run_url,
           "envelope_sha256": env["envelope_sha256"],
           "arrays_archive": {"url": args.archive_url, "sha256": args.archive_sha256},
           **reported.load_extras(args.results, env["extras"])}
    rec["extras_sha256"] = hashlib.sha256(json.dumps(rec, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    out = BOARD / "extras" / f"{sid}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(rec, indent=1) + "\n")
    print(json.dumps({"submission_id": sid, "missing": [n for k in env["extras"] for n, r in rec[k].items() if "missing" in r]}))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("prepare")
    p.add_argument("--candidate", required=True)
    p.add_argument("--id", required=True)
    p.add_argument("--commit", required=True, help="the pull-request commit the candidate was extracted from")
    p.add_argument("--out", required=True)
    p.add_argument("--rerun", action="store_true",
                   help="a deliberate rerun of an id whose result is on main (a maintainer's dispatch input only)")
    p.add_argument("--unclaimed", action="store_true",
                   help="the run is outside the queue of claiming runs: refuse an entry that claims a task")
    p.add_argument("--claim-tasks", metavar="TASKS", help="with --rerun: the tasks, separated by spaces, on which a "
                   "merged entry that claims none in submission.json now claims a record")
    p.add_argument("--shared", metavar="JSON", help="the entry takes part in a shared run: {task: {id, result}} of the "
                   "reigning records that another entry of it decodes (shared)")
    p = sub.add_parser("shared")
    p.add_argument("--candidates", required=True, help="the directory every entry was extracted to")
    p.add_argument("--entries", required=True, help="<pull request>:<commit SHA>:<submission id>, separated by spaces")
    p = sub.add_parser("shared-ready")
    p.add_argument("--plan", required=True, help="what shared printed")
    p.add_argument("--artifacts", required=True, help="the names of the run's artifacts, one per line")
    p.add_argument("--branches", required=True, help="the head branches of the pull requests, one per line")
    p.add_argument("--run-id", required=True)
    p = sub.add_parser("stage-b")
    p.add_argument("--plan", required=True, help="the run's plan.json (prepare): its shards")
    p.add_argument("--stage-a", required=True, help="adjudicate's stage-a.json")
    p = sub.add_parser("leader")
    p.add_argument("--plan", required=True, help="the run's plan.json (prepare): its version, claims and shards")
    p.add_argument("--results", help="the entry's own seed-A decodes: leave out the claims that stop early")
    p = sub.add_parser("held-out")
    p.add_argument("--plan", required=True, help="the run's plan.json (prepare): the codes it drew")
    p = sub.add_parser("reported")
    p.add_argument("--plan", required=True, help="the run's plan.json (prepare): the reported-only tasks it decodes")
    p = sub.add_parser("dnf")
    p.add_argument("--results", required=True)
    p.add_argument("--stage", required=True, choices=["A", "B"])
    p.add_argument("--plan", help="the run's plan.json: list a reigning record's DNF only on its claimed tasks")
    p = sub.add_parser("leader-is")
    p.add_argument("--results", required=True)
    p.add_argument("--plan", required=True, help="the run's plan.json (prepare): its claims")
    p.add_argument("--stage", required=True, choices=["A", "B"])
    p = sub.add_parser("publish")
    p.add_argument("--envelope", required=True)
    p.add_argument("--plan", required=True)
    p.add_argument("--run-url", required=True)
    p.add_argument("--archive-url", help="where the run's archived arrays live (the release asset)")
    p.add_argument("--archive-sha256", help="the SHA-256 of that archive")
    p = sub.add_parser("extras")
    p.add_argument("--envelope", required=True, help="the run's envelope.json, which lists the extras it decoded")
    p.add_argument("--results", required=True, help="the results of the held-out and reported jobs")
    for name in ("--run-url", "--archive-url", "--archive-sha256"):
        p.add_argument(name, required=True)
    p = sub.add_parser("models")
    p.add_argument("--results", required=True, help="the results whose models to copy")
    p.add_argument("--out", required=True, help="the directory that gets models/")
    p = sub.add_parser("archive")
    p.add_argument("--results", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--commit", help="the commit of main the run picked, which every job must have used")
    args = ap.parse_args(argv)
    if args.cmd == "publish" and bool(args.archive_url) != bool(args.archive_sha256):
        ap.error("--archive-url and --archive-sha256 go together")
    {"prepare": cmd_prepare, "dnf": cmd_dnf, "leader-is": cmd_leader_is, "publish": cmd_publish,
     "models": cmd_models, "archive": cmd_archive, "stage-b": cmd_stage_b, "leader": cmd_leader, "held-out": cmd_held_out,
     "reported": cmd_reported, "shared": cmd_shared, "shared-ready": cmd_shared_ready,
     "extras": cmd_extras}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
