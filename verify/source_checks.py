"""Read a submission's Python modules without running them: does each parse, and does it turn data into code?

RULES.md asks for a decoder in pure Python that people can read, with no pickles and no native code. For each
module, ``check(path, names)`` reports:

* a syntax error, or source nested too deeply or too large to parse within the limits below;
* a declared source encoding other than UTF-8;
* a call to ``exec`` or ``eval``;
* an import of ``pickle`` or ``marshal``, or a call with ``allow_pickle`` set to anything but ``False``;
* a compiled library loaded by hand: LIBRARY_LOADERS, from ``ctypes`` or ``numpy.ctypeslib``.

This catches mistakes and the plain forms of what the rules refuse. It is not a guarantee: a module that passes
is not shown to be readable or harmless. The worker container is what isolates a decoder, and the person who
reviews the pull request still reads the code.

The modules are untrusted, so a child process parses them, with a time and a memory limit: source that crashes or
stalls the parser ends the child, not the check. Nothing is imported or executed. Standard library only.
"""

import ast
import io
import json
import os
import subprocess
import sys
import tokenize

TIMEOUT_SECONDS = 60  # for all of a submission's modules, at most 2 MB together
MAX_MEMORY_BYTES = 2 * 1024**3
PICKLE_MODULES = ("pickle", "marshal")
LIBRARY_LOADERS = ("CDLL", "PyDLL", "LoadLibrary", "load_library")


def bound_names(tree):
    """The names a module binds by name at its top level. A star import names nothing, so it adds none."""
    names = set()
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
            for target in node.targets if isinstance(node, ast.Assign) else [node.target]:
                names.update(n.id for n in ast.walk(target) if isinstance(n, ast.Name))
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            names.update(a.asname or a.name.split(".")[0] for a in node.names if a.name != "*")
    return names


def refusal(node):
    """Why ``node`` is refused, or None."""
    if isinstance(node, (ast.Import, ast.ImportFrom)):
        modules = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""]
        for m in modules:
            if m in PICKLE_MODULES and not getattr(node, "level", 0):
                return f"imports {m}: pickled or marshalled data is not allowed"
    if isinstance(node, ast.Call):
        func = node.func
        if isinstance(func, ast.Name) and func.id in ("exec", "eval"):
            return f"calls {func.id}(): write the code out as Python (if this is a function of your own, rename it)"
        name = func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else None
        if name in LIBRARY_LOADERS:
            return f"calls {name}(): a decoder may not load a compiled library itself"
        for k in node.keywords:
            if k.arg == "allow_pickle" and not (isinstance(k.value, ast.Constant) and k.value.value is False):
                return "sets allow_pickle: pickled data is not allowed"
    return None


def read_module(data):
    """(problems, names bound at the top level) of one module's bytes; the names are None if it does not parse."""
    try:
        encoding, _ = tokenize.detect_encoding(io.BytesIO(data).readline)
        if encoding not in ("utf-8", "utf-8-sig"):
            return [f"declares the source encoding {encoding}; a module is UTF-8"], None
        tree = ast.parse(data)
    except (RecursionError, MemoryError):
        return ["does not parse: it is nested too deeply or too large"], None
    except (SyntaxError, ValueError) as e:
        where = f" (line {e.lineno})" if getattr(e, "lineno", None) else ""
        return [f"does not parse: {getattr(e, 'msg', None) or e}{where}"], None
    found = {}  # each reason once, at the first line it applies to
    for node in ast.walk(tree):
        why = refusal(node)
        if why:
            found[why] = min(node.lineno, found.get(why, node.lineno))
    return [f"line {line} {why}" for why, line in sorted(found.items(), key=lambda x: x[1])], sorted(bound_names(tree))


def check(path, names, timeout=TIMEOUT_SECONDS):
    """({module: its problems}, {module: the names it binds at its top level}) for the modules ``names`` in ``path``.

    A module that does not parse has no entry in the second. The caller has checked their sizes."""
    problems, bound = {}, {}
    if not names:
        return problems, bound
    try:
        p = subprocess.run([sys.executable, "-I", "-S", "-W", "ignore", os.path.abspath(__file__)],
                           input=json.dumps([os.path.abspath(path), list(names)]).encode(),
                           stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=timeout)
        text, why = p.stdout, "nested too deeply or too large"
    except subprocess.TimeoutExpired as e:
        text, why = e.stdout or b"", f"parsing took over {timeout:g} s"
    # The child prints one line per module, in order, so the first one without a full line is the one that ended it.
    lines = text.split(b"\n")[:-1]
    for name, line in zip(names, lines):
        problems[name], top = json.loads(line)
        if top is not None:
            bound[name] = set(top)
    if len(lines) < len(names):
        problems[names[len(lines)]] = [f"could not be read: {why}"]
    return problems, bound


def main():
    try:
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (MAX_MEMORY_BYTES, MAX_MEMORY_BYTES))
    except (ImportError, ValueError, OSError):
        pass  # not every system has this limit; the time limit still holds
    path, names = json.load(sys.stdin)
    for name in names:
        with open(os.path.join(path, name), "rb") as f:
            print(json.dumps(read_module(f.read())), flush=True)


if __name__ == "__main__":
    main()
