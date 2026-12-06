#!/usr/bin/env python3
"""Import scanner: list the real imports of a codebase as text, so nobody transcribes them by hand.

    python deps.py <dir-or-file>... [--entry FILE] [--reach N] [--exclude SUBSTR]...

Reads JS/TS (import / export ... from / require / import()) and Python (import / from ... import) files, resolves
relative and in-project imports to files, ignores packages. Prints a header (counts, the entry, hubs imported by 4 or
more files, leaves that import nothing scanned), then one line per file: `path -> imported, imported`, or the path alone.
"""
import argparse
import ast
import os
import re
import sys

JS_EXT = (".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx")
HUB = 4                 # a file imported by this many scanned files is a hub
SKIP_DIRS = {"node_modules", ".git", "dist", "build", "__pycache__", ".venv", "venv", "coverage"}
JS_IMPORT = re.compile(r"""(?:\bimport\s+(?:[^'";]*?\s+from\s+)?|\bexport\s+[^'";]*?\s+from\s+|\brequire\s*\(\s*|\bimport\s*\(\s*)['"]([^'"]+)['"]""")
PY_FROM = re.compile(r"^\s*from\s+(\.*)([\w.]*)\s+import\s+(.+)$", re.M)
PY_IMPORT = re.compile(r"^\s*import\s+([\w.]+(?:\s*,\s*[\w.]+)*)", re.M)


def collect(paths, exclude):
    files = []
    for p in paths:
        if os.path.isfile(p):
            files.append(os.path.normpath(p))
            continue
        for root, dirs, names in os.walk(p):
            dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
            for n in sorted(names):
                f = os.path.normpath(os.path.join(root, n))
                if n.endswith(JS_EXT + (".py",)) and not n.endswith(".d.ts") and not any(x in f.replace("\\", "/") for x in exclude):
                    files.append(f)
    return files


def resolve_js(frm, spec, known):
    if not spec.startswith("."):
        return None
    base = os.path.normpath(os.path.join(os.path.dirname(frm), spec))
    for cand in [base] + [base + e for e in JS_EXT] + [os.path.join(base, "index" + e) for e in JS_EXT]:
        if cand in known:
            return cand
    return None


def ancestors(path):
    """The directories above a file, nearest first, starting with the one it is in."""
    d = os.path.dirname(path)
    while True:
        yield d
        parent = os.path.dirname(d)
        if parent == d:
            return
        d = parent


def resolve_py(frm, dots, mod, names, known):
    base = os.path.dirname(frm)
    if dots:
        for _ in range(len(dots) - 1):
            base = os.path.dirname(base)
        roots = [base]
    else:
        roots = ancestors(frm)                                # absolute import: the package root or script folder it is run from, as with sys.path
    parts = mod.split(".") if mod else []
    for root in roots:
        stem = os.path.normpath(os.path.join(root, *parts)) if parts else os.path.normpath(root)
        out = []
        for cand in (stem + ".py", os.path.join(stem, "__init__.py")):
            if cand in known:
                out.append(cand)
                break
        for n in names:                                       # from pkg import submodule
            cand = os.path.normpath(os.path.join(stem, n + ".py"))
            if cand in known:
                out.append(cand)
        if out:                                               # the nearest directory that has the module wins
            return out
    return []


def py_imports(text):
    """[(dots, module, names)] for each Python import statement: `from` imports first, then plain ones, each in source order.
    Source that does not parse (Python 2, newer syntax, template placeholders) is read line by line instead, which
    cannot see an import that continues over several lines."""
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):                         # ValueError: null bytes, before Python 3.12
        return ([(dots, mod, [n.strip().split(" as ")[0] for n in rest.replace("(", "").replace(")", "").split(",") if n.strip()])
                 for dots, mod, rest in PY_FROM.findall(text)]
                + [("", mod, []) for group in PY_IMPORT.findall(text) for mod in re.split(r"\s*,\s*", group)])
    nodes = sorted((n for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom))), key=lambda n: n.lineno)
    return ([("." * n.level, n.module or "", [a.name for a in n.names]) for n in nodes if isinstance(n, ast.ImportFrom)]
            + [("", a.name, []) for n in nodes if isinstance(n, ast.Import) for a in n.names])


def scan(files):
    known = set(files)
    edges = {f: [] for f in files}
    for f in files:
        try:
            text = open(f, encoding="utf-8", errors="replace").read()
        except OSError:
            continue
        found = []
        if f.endswith(".py"):
            for dots, mod, names in py_imports(text):
                found += resolve_py(f, dots, mod, names, known)
        else:
            text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
            text = re.sub(r"(?m)^\s*//.*$", "", text)
            for spec in JS_IMPORT.findall(text):
                t = resolve_js(f, spec, known)
                if t:
                    found.append(t)
        edges[f] = [t for t in dict.fromkeys(found) if t != f]
    return edges


def find_entry(name, files):
    """The scanned file --entry names: the exact path, else the one file whose path ends with it ("c2d.py", "scripts/c2d.py")."""
    want = os.path.normpath(name)
    if want in files:
        return want
    hits = [f for f in files if f == want or f.endswith(os.sep + want)]
    if len(hits) != 1:
        sys.exit(f"--entry {name}: " + (f"matches {len(hits)} scanned files ({', '.join(hits[:4])}); give more of the path" if hits else "matches no scanned file"))
    return hits[0]


def reach(edges, entry, hops):
    """Entry plus everything within `hops` imports of it, with the imports among those files."""
    seen, frontier = {entry}, [entry]
    for _ in range(hops):
        frontier = [t for f in frontier for t in edges.get(f, []) if t not in seen]
        seen |= set(frontier)
    return {f: [t for t in ts if t in seen] for f, ts in edges.items() if f in seen}


def text(edges, full, entry=None):
    """The imports as text: a # header, then one line per file. A leaf imports nothing in the whole scan (full)."""
    show = lambda f: (os.path.relpath(f) if not os.path.relpath(f).startswith("..") else os.path.abspath(f)).replace(os.sep, "/")
    count = {}
    for ts in edges.values():
        for t in ts:
            count[t] = count.get(t, 0) + 1
    hubs = sorted((f for f, n in count.items() if n >= HUB), key=lambda f: (-count[f], show(f)))
    out = [f"# {len(edges)} files, {sum(len(ts) for ts in edges.values())} imports"]
    if entry:
        out.append(f"# entry: {show(entry)}")
    if hubs:
        out.append(f"# hubs (imported by {HUB}+): " + ", ".join(f"{show(f)} ({count[f]})" for f in hubs))
    out.append("# leaves (import nothing scanned): " + ", ".join(show(f) for f in edges if not full.get(f)))
    out += [show(f) + (" -> " + ", ".join(show(t) for t in ts) if ts else "") for f, ts in edges.items()]
    return "\n".join(out) + "\n"


def main(argv):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("paths", nargs="+")
    ap.add_argument("--entry", help="entry file: named in the header, and the root for --reach")
    ap.add_argument("--exclude", action="append", default=[], help="skip files whose path contains this text (repeatable)")
    ap.add_argument("--reach", type=int, metavar="N", help="keep only --entry and files within N import hops of it (1 = what it imports directly)")
    a = ap.parse_args(argv)
    files = collect(a.paths, a.exclude)
    if not files:
        sys.exit("no .js/.ts/.py files found")
    full = scan(files)
    entry = find_entry(a.entry, full) if a.entry else None
    edges = reach(full, entry, a.reach) if a.reach and entry else full
    sys.stdout.write(text(edges, full, entry))

if __name__ == "__main__":
    main(sys.argv[1:])
