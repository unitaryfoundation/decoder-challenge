# Provenance: copied from unitaryfoundation/synthesis-challenge
#   path: verify/check_submissions_format.py
#   commit: 07896f457333dfe81903334aed01090c5ecc182a
#   adapted: checks a whole decoder submission directory: the envelope's schema, form and decoder rules, its modules and its weights; circuit.txt rule dropped; track_id "all" for an entry on both tracks
"""Check each submission a pull request adds: its envelope, its modules and its weights.

For every submissions/<id>/ the change adds or modifies (or every directory
given with --files), this checks:

* submission.json is the canonical form ``json.dumps(doc, indent=1,
  ensure_ascii=False)`` plus one newline, has no duplicate key, and validates
  against the vendored common envelope schema (schemas/submission.schema.json,
  refused outright if it drifted from schemas/PINS.json);
* the decoder rules on top of the schema: challenge_id, challenge_version,
  training_regime, track_id, task_ids, claims, the decoder entry point and the
  artifact, which names the decoder module and pins its SHA-256;
* the files: at least one .py module, each valid UTF-8 without NUL bytes and
  at most MAX_MODULE_BYTES, with at most MAX_MODULES_BYTES of modules in
  total, and weights (.npz, .safetensors) of at most
  MAX_WEIGHTS_BYTES in total, each structurally valid (weights_format.py: no
  pickled or object arrays, no zip bombs, exact byte lengths). The decoder
  module must parse with ``ast`` and bind the named attribute at its top level.

Submission code is never imported or executed here: ``ast.parse`` only reads
it. The layout (one flat directory, no other file type, regular files only) is
the scope check's, and authors and the baseline flag are the authorship
check's. ``--fix`` rewrites an envelope in canonical form.

    python3 verify/check_submissions_format.py                          # added vs origin/main
    python3 verify/check_submissions_format.py --files submissions/<id>
    python3 verify/check_submissions_format.py --fix --files submissions/<id>

Exit 0 when every submission passes (or was rewritten), 1 otherwise,
including when the diff could not be computed (fail closed). Standard library
only.
"""

import argparse
import ast
import hashlib
import json
import os
import re
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "evaluator"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import categories  # noqa: E402  the trusted checkout's own, as the rest of these checks
import envelope_schema  # noqa: E402
import weights_format  # noqa: E402

ENVELOPE_FILE = "submission.json"
CHALLENGE_ID = "qec.decoder"
VERSION_PREFIX = "0.1."
REGIMES = ("general", "instance_specific")
TRACKS = ("qldpc-memory", "surface-memory")
ALL_TRACKS = "all"
MAX_ENVELOPE_BYTES = 256 * 1024
MAX_MODULE_BYTES = 1_000_000
# All of a submission's modules together, so many modules under the per-file cap cannot add up.
MAX_MODULES_BYTES = 2_000_000
MAX_WEIGHTS_BYTES = 10_000_000
WEIGHTS_SUFFIXES = (".npz", ".safetensors")
DECODER_RE = re.compile(r"([A-Za-z_][A-Za-z0-9_]*):([A-Za-z_][A-Za-z0-9_]*)")
_SUBMISSION_PATH = re.compile(r"submissions/([^/]+)/[^/]+")


def canonical(doc):
    """Return the canonical envelope form: indent 1, UTF-8 kept as is, one trailing newline."""
    return json.dumps(doc, indent=1, ensure_ascii=False) + "\n"


def ranked_tasks(root=ROOT):
    """The ranked names of suite/suite.json: ``<track>.<code>`` and, from suite version 0.2, ``<track>.<code>.1x``
    for the same task in the 1x time category (evaluator/categories.py)."""
    with open(os.path.join(root, "suite", "suite.json"), encoding="utf-8") as f:
        return categories.ranked(json.load(f))


def changed_submissions(base, root):
    """submissions/<id> directories with a file added, modified or renamed since ``base``; None if git failed."""
    try:
        out = subprocess.check_output(
            ["git", "diff", "-z", "--name-only", "--no-renames", "--diff-filter=AMR", f"{base}...HEAD",
             "--", "submissions"],
            cwd=root,
            text=True,
        )
    except Exception as e:
        print(f"could not diff vs {base}: {e}; failing closed")
        return None
    ids = {m.group(1) for f in out.split("\0") if (m := _SUBMISSION_PATH.fullmatch(f))}
    return [f"submissions/{i}" for i in sorted(ids)]


def form_problem(text):
    """None when ``text`` is the canonical envelope form, else a short reason."""
    try:
        doc = json.loads(text)
    except json.JSONDecodeError as e:
        return f"not valid JSON ({e})"
    if text == canonical(doc):
        return None
    if "\r" in text:
        return "CRLF line endings"
    if text == canonical(doc)[:-1]:
        return "no trailing newline"
    body = text.rstrip("\n")
    if "\n" not in body.strip():
        return "written on one line"
    m = re.match(r"[\[{]\n( +)", body)
    if m and len(m.group(1)) != 1:
        return f"indent {len(m.group(1))}"
    if text == json.dumps(doc, indent=1) + "\n":
        return "non-ASCII characters escaped; write them as UTF-8"
    return "whitespace differs from canonical json.dumps(doc, indent=1, ensure_ascii=False)"


def _no_duplicate_keys(pairs):
    seen = set()
    for k, _ in pairs:
        if k in seen:
            raise ValueError(f"duplicate key {k!r}")
        seen.add(k)
    return dict(pairs)


def top_level_names(tree):
    """Names a module binds at its top level, or None when a star import makes them unknowable."""
    names = set()
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
            for target in node.targets if isinstance(node, ast.Assign) else [node.target]:
                names.update(n.id for n in ast.walk(target) if isinstance(n, ast.Name))
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                if alias.name == "*":
                    return None
                names.add(alias.asname or alias.name.split(".")[0])
    return names


def module_problem(name, data):
    """None when ``data`` is a plain-text Python source within the cap, else a short reason."""
    if len(data) > MAX_MODULE_BYTES:
        return f"{name} is {len(data):,} bytes, over the {MAX_MODULE_BYTES:,}-byte cap for a module"
    if b"\0" in data:
        return f"{name} contains NUL bytes; a module is plain-text Python source"
    try:
        data.decode("utf-8")
    except UnicodeDecodeError as e:
        return f"{name} is not valid UTF-8 (byte {e.start})"
    return None


def envelope_problems(env, sub_id, files, tasks):
    """Every decoder rule ``env`` breaks, given the directory's {name: bytes} and the ranked task names."""
    out = [f"submission.json: {m}" for m in envelope_schema.errors(env, envelope_schema.load())]
    if out:
        return out
    if env["submission_id"] != sub_id:
        out.append(f"submission_id {env['submission_id']!r} must equal the directory name {sub_id!r}")
    if env["challenge_id"] != CHALLENGE_ID:
        out.append(f"challenge_id must be {CHALLENGE_ID!r}")
    version = env["challenge_version"]
    if not version.startswith(VERSION_PREFIX):
        out.append(f"challenge_version {version!r} must start with {VERSION_PREFIX!r}")
    if env.get("training_regime") not in REGIMES:
        out.append(f"training_regime must be one of {list(REGIMES)}")
    # One track, or "all" for an entry (a general decoder, or a baseline) that enters both.
    track = env["track_id"]
    if track not in TRACKS + (ALL_TRACKS,):
        out.append(f"track_id must be one of {list(TRACKS + (ALL_TRACKS,))}")
    named = []
    for tid in env["task_ids"]:
        task, _, at = tid.rpartition("@")
        if at != version:
            out.append(f"task_ids: {tid!r} must end with @{version}, the envelope's challenge_version")
        elif task not in tasks:
            out.append(f"task_ids: {task!r} is not a ranked task; the ranked tasks are {tasks}")
        elif track != ALL_TRACKS and not task.startswith(track + "."):
            out.append(f"task_ids: {task!r} is not on track {track!r}")
        elif task in named:
            out.append(f"task_ids: {task!r} is listed twice")
        else:
            named.append(task)
    if "claims" in env:
        claims = env["claims"]
        if not isinstance(claims, list) or not claims or not all(isinstance(c, str) for c in claims):
            out.append("claims must be a non-empty list of task names")
        else:
            for c in claims:
                if c not in named:
                    out.append(f"claims: {c!r} is not one of the tasks in task_ids")
            if len(set(claims)) != len(claims):
                out.append("claims: a task is listed twice")
    decoder = env.get("decoder")
    m = DECODER_RE.fullmatch(decoder) if isinstance(decoder, str) else None
    if not m:
        out.append(f"decoder {decoder!r} must be \"module:attribute\", two Python identifiers")
        return out
    module, attr = m.group(1) + ".py", m.group(2)
    if module not in files:
        out.append(f"decoder names {module}, which is not in submissions/{sub_id}/")
        return out
    if env["artifact"]["path"] != module:
        out.append(f"artifact.path must be {module!r}, the decoder module")
    elif env["artifact"]["sha256"].lower() != hashlib.sha256(files[module]).hexdigest():
        out.append(f"artifact.sha256 is not the SHA-256 of {module}")
    if module_problem(module, files[module]) is None:
        try:
            tree = ast.parse(files[module].decode("utf-8"), filename=module)
        except (SyntaxError, ValueError) as e:
            out.append(f"{module} does not parse: {e}")
        else:
            names = top_level_names(tree)
            if names is not None and attr not in names:
                out.append(f"{module} binds no top-level {attr!r}")
    return out


def check_dir(path, tasks):
    """Every problem with the submission directory at ``path``."""
    sub_id = os.path.basename(os.path.normpath(path))
    files = {}
    for name in sorted(os.listdir(path)):
        full = os.path.join(path, name)
        if os.path.isfile(full) and not os.path.islink(full):
            with open(full, "rb") as f:
                files[name] = f.read()
    out = []
    modules = [n for n in files if n.endswith(".py")]
    if not modules:
        out.append("no .py module; a submission is a decoder in pure Python")
    for name in modules:
        why = module_problem(name, files[name])
        if why:
            out.append(why)
    code = sum(len(files[n]) for n in modules)
    if code > MAX_MODULES_BYTES:
        out.append(f"modules total {code:,} bytes, over the {MAX_MODULES_BYTES:,}-byte cap for a submission's code")
    weights = sum(len(b) for n, b in files.items() if n.endswith(WEIGHTS_SUFFIXES))
    if weights > MAX_WEIGHTS_BYTES:
        out.append(f"weights total {weights:,} bytes, over the {MAX_WEIGHTS_BYTES:,}-byte cap")
    else:  # parse only weights within the cap
        for name in sorted(n for n in files if n.endswith(WEIGHTS_SUFFIXES)):
            why = weights_format.problem(name, files[name])
            if why:
                out.append(why)
    raw = files.get(ENVELOPE_FILE)
    if raw is None:
        return out + [f"no {ENVELOPE_FILE}"]
    if len(raw) > MAX_ENVELOPE_BYTES:
        return out + [f"{ENVELOPE_FILE} is over the {MAX_ENVELOPE_BYTES:,}-byte cap"]
    try:
        text = raw.decode("utf-8")
        env = json.loads(text, object_pairs_hook=_no_duplicate_keys)
    except (UnicodeDecodeError, ValueError) as e:
        return out + [f"{ENVELOPE_FILE} is not valid UTF-8 JSON ({e})"]
    why = form_problem(text)
    if why:
        out.append(f"{ENVELOPE_FILE} is not in canonical form: {why}")
    return out + envelope_problems(env, sub_id, files, tasks)


def fix_dir(path):
    envelope = os.path.join(path, ENVELOPE_FILE)
    with open(envelope, encoding="utf-8") as f:
        doc = json.load(f)
    with open(envelope, "w", encoding="utf-8", newline="\n") as f:
        f.write(canonical(doc))


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=ROOT)
    ap.add_argument("--base", default="origin/main")
    ap.add_argument("--files", nargs="*", help="submission directories (or files in them) to check instead of the diff")
    ap.add_argument("--fix", action="store_true", help="rewrite the envelopes in canonical form")
    args = ap.parse_args(argv)
    root = os.path.abspath(args.root)

    if args.files is None:
        dirs = changed_submissions(args.base, root)
        if dirs is None:
            return 1
    else:
        dirs = sorted({rel if os.path.isdir(os.path.join(root, rel)) else os.path.dirname(rel) for rel in args.files})
    try:
        tasks = ranked_tasks()
        envelope_schema.load()
    except (OSError, KeyError, ValueError, envelope_schema.SchemaError) as e:
        print(f"could not load the trusted suite or schema: {e}; failing closed")
        return 1

    bad = []
    for rel in dirs:
        path = rel if os.path.isabs(rel) else os.path.join(root, rel)
        if not os.path.isdir(path):
            continue  # a deleted submission is the scope check's to refuse
        if args.fix and os.path.isfile(os.path.join(path, ENVELOPE_FILE)):
            try:
                fix_dir(path)
                print(f"rewrote {rel}/{ENVELOPE_FILE}")
            except (ValueError, UnicodeDecodeError) as e:
                print(f"could not rewrite {rel}/{ENVELOPE_FILE}: {e}")
        bad += [(rel, why) for why in check_dir(path, tasks)]

    if not bad:
        print(f"submissions format ok ({len(dirs)} submission(s) checked)")
        return 0
    print("Submission check failed:\n")
    for rel, why in bad:
        print(f"  {rel}: {why}")
    if any("canonical form" in why for _, why in bad):
        print("\nRewrite the envelope in canonical form with\n\n  python3 verify/check_submissions_format.py --fix --files "
              + " ".join(sorted({rel for rel, why in bad if "canonical form" in why})))
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
