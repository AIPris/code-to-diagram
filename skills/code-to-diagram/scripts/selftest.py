#!/usr/bin/env python3
"""Regression check for the skill's own scripts: python selftest.py [part of a check's name]  (no draw.io needed).

Each check builds what it needs in a temporary directory: build scripts and their reports, the .drawio the helper
writes, the layout measured on SVG exports written the way draw.io writes them, names and import arrows checked
against small source trees, and the import scanner's text.
"""
import base64
import contextlib
import io
import os
import re
import sys
import struct
import tempfile
import xml.etree.ElementTree as ET
import zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import c2d  # noqa: E402
import deps  # noqa: E402
import drawio_lib  # noqa: E402
import facts  # noqa: E402
from validate_drawio import validate  # noqa: E402

def tree(root, files):
    """Create {relative path: text} under root; -> the created paths, in order."""
    out = []
    for rel, text in files.items():
        path = os.path.join(root, *rel.split("/"))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        out.append(path)
    return out


def build_output(mmd, flags=("--no-png",)):
    """What `c2d.py build` prints for a build script (by default with --no-png), and its exit code (None if it did not exit normally)."""
    out, code = io.StringIO(), None
    with contextlib.redirect_stdout(out):
        try:
            c2d.cmd_build([mmd, *flags])
        except SystemExit as e:
            code = e.code
    return out.getvalue(), code


def hand_edits(tmp):
    """`check` accepts what is common in a hand-edited file, a legend with sample edges and swatches, and sequence loops inside
    frames and along their own lifeline, and still reports the same defects anywhere else."""
    def codes(*cells):
        body = "".join(f'<mxCell id="{i}" {a}><mxGeometry {g} as="geometry">{p}</mxGeometry></mxCell>' for i, a, g, p in cells)
        path = os.path.join(tmp, "hand.drawio")
        open(path, "w", encoding="utf-8").write('<mxfile><diagram id="d"><mxGraphModel><root><mxCell id="0"/><mxCell id="1" parent="0"/>'
                                                f"{body}</root></mxGraphModel></diagram></mxfile>")
        errors, warnings, _, _ = validate(path)
        return sorted({m.split(":")[0] for m in errors + warnings})

    def at(x, y, w, h):
        return f'x="{x}" y="{y}" width="{w}" height="{h}"'
    pt = lambda role, x, y: f'<mxPoint x="{x}" y="{y}" as="{role}"/>'
    legend = lambda title: ("lg", f'value="{title}" style="swimlane;fillColor=#ffffff;" vertex="1" parent="1"', at(400, 40, 200, 120), "")
    swatch = lambda parent: ("sw", f'value="" style="rounded=0;fillColor=#dae8fc;strokeColor=#6c8ebf;" vertex="1" parent="{parent}"', at(10, 40, 30, 20), "")
    sample = lambda parent, target="": ("se", f'value="" style="endArrow=block;dashed=1;" edge="1" parent="{parent}"' + (f' target="{target}"' if target else ""),
                                       'relative="1"', pt("sourcePoint", 10, 90) + pt("targetPoint", 40, 90))
    problems = []
    for what, cells, want in (
            ("legend samples inside a container titled Legend", (legend("Legend"), swatch("lg"), sample("lg")), []),
            ("the same cells in a container of another title", (legend("Key"), swatch("lg"), sample("lg")), ["E6", "W2"]),
            ("the same cells outside any container", (swatch("1"), sample("1")), ["E6", "W2"]),
            ("a legend sample edge that names a shape which is not there", (legend("Legend"), sample("lg", "nowhere")), ["E6"])):
        got = codes(*cells)
        if got != want:
            problems.append(f"{what}: {got}, expected {want}")
    loop = lambda parent, source, target: ("loop", f'value="" style="edgeStyle=none;" edge="1" parent="{parent}" source="{source}" target="{target}"',
                                         'relative="1"', "<Array as=\"points\">" + '<mxPoint x="190" y="100"/><mxPoint x="190" y="120"/></Array>')
    bar = lambda i, x, y: (i, 'value="" style="html=1;points=[];" vertex="1" parent="1"', at(x, y, 10, 20), "")
    life = lambda i, x: (i, 'value="Client" style="shape=umlLifeline;perimeter=lifelinePerimeter;" vertex="1" parent="1"', at(x, 40, 100, 300), "")
    frame = lambda fill: ("fr", f'value="alt" style="shape=umlFrame;{fill}" vertex="1" parent="1"', at(60, 80, 300, 160), "")
    rect = ("box", 'value="Other" style="rounded=1;fillColor=#fff2cc;" vertex="1" parent="1"', at(170, 90, 60, 50), "")
    for what, cells, want in (
            ("a self call loop along its own lifeline", (life("l1", 100), bar("b1", 145, 90), bar("b2", 145, 120), loop("1", "b1", "b2")), []),
            ("the same loop across another lifeline", (life("l1", 100), life("l2", 180), bar("b1", 145, 90), bar("b2", 145, 120), loop("1", "b1", "b2")), ["E7"]),
            ("a self call loop inside a filled umlFrame", (frame("fillColor=#ffffff;"), bar("b1", 145, 90), bar("b2", 145, 120), loop("1", "b1", "b2")), []),
            ("the same loop through an unrelated shape", (bar("b1", 145, 90), bar("b2", 145, 120), rect, loop("1", "b1", "b2")), ["E7"])):
        got = codes(*cells)
        if got != want:
            problems.append(f"{what}: {got}, expected {want}")
    return problems


def python_import_statements(tmp):
    """However an import statement is written, it links the same modules; text that only looks like one does not."""
    variants = {"single line": "from . import b, c\n",
                "parenthesized": "from . import (\n    b,\n    c,\n)\n",
                "aliases, comments, trailing comma": "from . import (\n    b as bb,  # first\n    c,  # second\n)\n",
                "backslash continuation": "from . import b, \\\n    c\n",
                "inside a function": "def f():\n    from . import (\n        b,\n        c,\n    )\n",
                "not Python 3 syntax": 'print "hi"\nfrom . import b, c\n'}
    problems, edges = [], {}
    for name, text in {**variants, "named in a docstring and a comment": '"""from . import b"""\n# from . import c\n'}.items():
        key = re.sub(r"\W", "_", name)
        tree(tmp, {f"{key}/pkg/__init__.py": "", f"{key}/pkg/b.py": "", f"{key}/pkg/c.py": "", f"{key}/pkg/a.py": text})
        graph = deps.scan(deps.collect([os.path.join(tmp, key, "pkg")], []))
        a = os.path.join(tmp, key, "pkg", "a.py")
        edges[name] = sorted(os.path.relpath(t, os.path.join(tmp, key)).replace(os.sep, "/") for t in graph[a])
        if name == "parenthesized":
            kept = deps.reach(graph, a, 1)
            if not {os.path.join(os.path.dirname(a), m) for m in ("b.py", "c.py")} <= set(kept):
                problems.append(f"--reach 1 dropped a module imported by the parenthesized form: {sorted(kept)}")
    for name in variants:
        if edges[name] != edges["single line"]:
            problems.append(f"{name}: {edges[name]}, the single-line form gives {edges['single line']}")
    if not {"pkg/b.py", "pkg/c.py"} <= set(edges["single line"]):
        problems.append(f"single line: {edges['single line']} lacks b.py or c.py")
    if edges["named in a docstring and a comment"]:
        problems.append(f"text that is not an import linked {edges['named in a docstring and a comment']}")
    return problems


def python_import_roots(tmp):
    """In-project absolute imports link the same files whether the scan paths are written relative or absolute."""
    tree(tmp, {"pkg/__init__.py": "", "pkg/b.py": "", "pkg/utils.py": "", "pkg/sub/__init__.py": "", "pkg/sub/c.py": "", "pkg/sub/d.py": "", "utils.py": "",
               "pkg/a.py": "from pkg import b\nimport pkg.sub.c\nfrom pkg.sub import d\nimport os, requests\n",
               "pkg/n.py": "import utils\n", "scripts/run.py": "import helper\n", "scripts/helper.py": ""})
    rel = lambda p: (os.path.relpath(p, tmp) if os.path.isabs(p) else p).replace(os.sep, "/")
    scan = lambda *paths: deps.scan(deps.collect(list(paths), []))
    named = lambda g: {rel(f): sorted(rel(t) for t in ts) for f, ts in g.items()}
    want = {"pkg/a.py": ["pkg/__init__.py", "pkg/b.py", "pkg/sub/__init__.py", "pkg/sub/c.py", "pkg/sub/d.py"],     # os and requests are not project files
            "pkg/n.py": ["pkg/utils.py"],                                                                         # the nearest utils.py, not the one at the top
            "scripts/run.py": ["scripts/helper.py"]}                                                              # a script imports its neighbour
    problems, here = [], os.getcwd()
    os.chdir(tmp)
    try:
        relative = {"whole project": named(scan(".")), "package": named(scan("pkg"))}
    finally:
        os.chdir(here)
    absolute = {"whole project": named(scan(tmp)), "package": named(scan(os.path.join(tmp, "pkg")))}
    for spelling, graphs in (("relative", relative), ("absolute", absolute)):
        for what, got in graphs.items():
            for f, targets in want.items():
                if f in got and got[f] != targets:
                    problems.append(f"{spelling} paths, {what}: {f} -> {got[f]}, expected {targets}")
    for what in relative:
        if relative[what] != absolute[what]:
            problems.append(f"{what}: relative and absolute paths give different graphs")
    g = scan(os.path.join(tmp, "pkg"))
    a = os.path.join(tmp, "pkg", "a.py")
    if os.path.join(tmp, "pkg", "b.py") not in deps.reach(g, a, 1):
        problems.append("--reach 1 from a module dropped a package-qualified import")
    return problems


SCRIPT = """# src: "{src}"
from drawio_lib import Diagram, Html
d = Diagram()
d.title("Orders", 40, 20)
a = d.box("api", "Check List<Order>", 40, 80, 180, 60)
b = d.box("db", "orders_db", 300, 80, 140, 60, shape="cylinder", color="yellow")
d.edge(a, b, "reads")
"""


def write_script(tmp, rel, body):
    """Write a build script under tmp; -> its path."""
    return tree(tmp, {rel: body})[0]


def script_build(tmp):
    """A build script becomes <slug>.drawio next to it; escaping survives; paths may contain spaces."""
    src = tree(tmp, {"my src/orders.py": "orders_db = 1\n"})[0]
    script = write_script(tmp, "diagrams/my orders/orders.py", SCRIPT.format(src=src.replace("\\", "/")))
    text, code = build_output(script)
    drawio = script[:-3] + ".drawio"
    if not os.path.exists(drawio):
        return [f"no .drawio next to the script; exit {code}; output: {text[-300:]}"]
    body = open(drawio, encoding="utf-8").read()
    problems = []
    for what, ok in (("exit code 0", code == 0), ("a built line", "built " in text), ("structure ok", "structure: ok" in text),
                     ("< double-escaped", "List&amp;lt;Order&amp;gt;" in body), ("edge glued", 'source="api"' in body and 'target="db"' in body),
                     ("layout not measured", "layout: NOT MEASURED (--no-png)" in text)):
        if not ok:
            problems.append(f"{what} missing; output: {text[-200:]}")
    return problems


def script_errors(tmp):
    """A broken script: exit 1, one BUILD ERROR line naming the script (and its line where known), no traceback, the old .drawio untouched.
    Covers what the helper cannot write: an id that is not a string, a label with a control character (a backslash in a path)."""
    problems = []
    cases = (("raise ValueError('boom')", "ValueError: boom", 3), ("d = )", "SyntaxError", 3), ("x = 1", "named d", None),
             ("d = Diagram()\nd.edge('a', 'b')", "is not a shape id", None), ("d = Diagram()\nd.box(1, 'x', 0, 0)", "must be a string", 4),
             ("d = Diagram()\nd.edge(None, None)", "must be a string", 4), ("import sys\nsys.exit()", "SystemExit", 4),
             ("d = Diagram()\nd.box('a', 'server\\files.js', 40, 40)", "control character", 4))
    for i, (body, fragment, line) in enumerate(cases):
        script = write_script(tmp, f"diagrams/o{i}/o.py", "# src: x\nfrom drawio_lib import Diagram\n" + body + "\n")
        old = script[:-3] + ".drawio"
        open(old, "w", encoding="utf-8").write("OLD")
        text, code = build_output(script)
        checks = (("exit 1", code == 1), ("BUILD ERROR", "BUILD ERROR" in text), ("script named", "o.py" in text), (fragment, fragment in text),
                  ("no traceback", "Traceback" not in text), ("old .drawio kept", open(old, encoding="utf-8").read() == "OLD"),
                  (f"line {line}", not line or f"(line {line})" in text))
        problems += [f"{body.splitlines()[-1]!r}: {what} failed; output: {text.strip()[-160:]}" for what, ok in checks if not ok]
    return problems


def src_line(tmp):
    """`# src:` gives paths, quoted ones keep their spaces; none gives []."""
    problems = []
    for text, want in (('# src: a/ "my repo/b.js" c.py\nx = 1\n', ["a/", "my repo/b.js", "c.py"]), ("#src:a\n", ["a"]), ("x = 1\n", [])):
        got = c2d.parse_src(text)
        if got != want:
            problems.append(f"{text.splitlines()[0]!r}: {got}, expected {want}")
    return problems


def script_archive(tmp):
    """A .drawio changed since the last build is kept in history/ before a rebuild replaces it."""
    script = write_script(tmp, "diagrams/o/o.py", SCRIPT.format(src="nowhere"))
    build_output(script)
    with open(script[:-3] + ".drawio", "a", encoding="utf-8") as f:
        f.write("<!-- hand edit -->\n")
    build_output(script)
    hist = os.path.join(os.path.dirname(script), "history")
    kept = [f for f in os.listdir(hist) if f.endswith(".drawio")] if os.path.isdir(hist) else []
    return [] if len(kept) == 1 else [f"history/ holds {kept}, expected one .drawio"]



def skill_docs(tmp):
    """The worked example builds cleanly with a real container, a decision and a legend; SKILL.md names only real commands."""
    here = os.path.dirname(os.path.abspath(__file__))
    skill = os.path.dirname(here)
    example = os.path.join(skill, "references", "example.py")
    if not os.path.exists(example):
        return ["references/example.py is missing"]
    script = write_script(tmp, "diagrams/example/example.py", open(example, encoding="utf-8").read())
    text, code = build_output(script)
    problems = [] if code == 0 and "structure: ok" in text else [f"example build: exit {code}; {text.strip()[-200:]}"]
    root = ET.parse(script[:-3] + ".drawio").getroot()
    cells = root.findall(".//mxCell")
    parents = [c.get("parent") for c in cells]
    lanes = [c.get("id") for c in cells if "swimlane" in (c.get("style") or "") and "stackLayout" not in (c.get("style") or "")
             and c.get("id") != "legend" and parents.count(c.get("id")) >= 2]
    if not lanes:
        problems.append("no container holding two or more shapes")
    if not any("rhombus" in (c.get("style") or "") for c in cells):
        problems.append("no decision")
    if not any(c.get("id") == "legend" for c in cells):
        problems.append("no legend")
    docs = {name: open(os.path.join(skill, *name.split("/")), encoding="utf-8").read() for name in ("SKILL.md", "references/patterns.md")
            if os.path.exists(os.path.join(skill, *name.split("/")))}
    if len(docs) != 2:
        problems.append("references/patterns.md is missing")
    problems += [f"{name} mentions Mermaid" for name, doc in docs.items() if "mermaid" in doc.lower()]
    unknown = sorted(set(re.findall(r"c2d\.py\"?\s+(\w+)", docs.get("SKILL.md", ""))) - {"build", "deps", "check", "digest", "png"})
    if unknown:
        problems.append(f"SKILL.md names unknown c2d.py commands: {unknown}")
    return problems


SVG_HEAD = ('<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" width="{w}px" height="{h}px" '
            'viewBox="0 0 {w} {h}"><g><g data-cell-id="0"><g data-cell-id="1">')
SVG_TAIL = "</g></g></g></svg>"


def label_svg(box, text="x", href="data:,"):
    """A label as draw.io exports it: the HTML in a foreignObject, then a fallback image with the rendered label's box."""
    x, y, w, h = box
    return (f'<g><g><switch><foreignObject width="100%" height="100%"><div xmlns="http://www.w3.org/1999/xhtml"><div>{text}</div></div>'
            f'</foreignObject><image x="{x}" y="{y}" width="{w}" height="{h}" xlink:href="{href}"/></switch></g></g>')


def vertex_svg(cid, x, y, w, h, label_box=None, text="x", href="data:,"):
    return (f'<g data-cell-id="{cid}"><g transform="translate(0.5,0.5)"><rect x="{x}" y="{y}" width="{w}" height="{h}" fill="#dae8fc" '
            f'stroke="#6c8ebf"/></g>' + (label_svg(label_box, text, href) if label_box else "") + "</g>")


def container_svg(cid, x, y, w, h, title_box, inner):
    """A swimlane: header and body drawn as paths (the body unfilled), the title, then its children nested inside."""
    return (f'<g data-cell-id="{cid}"><g transform="translate(0.5,0.5)"><path d="M {x} {y + 30} L {x} {y} L {x + w} {y} L {x + w} {y + 30}" '
            f'fill="#f5f5f5"/><path d="M {x} {y + 30} L {x} {y + h} L {x + w} {y + h} L {x + w} {y + 30}" fill="none"/></g>'
            + label_svg(title_box) + inner + "</g>")


def edge_svg(cid, points, label_box=None, d=None):
    """An edge: its route as an unfilled path (`d` when given, else straight through `points`), the arrowhead as a filled
    one at the last point whose points lie off the route."""
    x, y = points[-1]
    d = d or "M " + " L ".join(f"{px} {py}" for px, py in points)
    return (f'<g data-cell-id="{cid}"><g transform="translate(0.5,0.5)"><path d="{d}" '
            f'fill="none" stroke="#333333"/><path d="M {x} {y} L {x - 3.5} {y - 7} L {x + 3.5} {y - 7} Z" fill="#333333"/></g>'
            + (label_svg(label_box) if label_box else "") + "</g>")


def png_bytes(w, h, ink):
    """An RGBA PNG with its rows stored as Chromium writes them (Up filter): opaque in the columns of `ink`, clear elsewhere."""
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    first = b"\x02" + b"".join(b"\0\0\0\xff" if x in ink else b"\0\0\0\0" for x in range(w))
    rows = first + (b"\x02" + b"\0" * 4 * w) * (h - 1)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(rows))
            + chunk(b"IEND", b""))


def rounded(value):
    return [rounded(v) for v in value] if isinstance(value, list) else tuple(round(v, 2) for v in value) if isinstance(value, tuple) else value


def svg_cells(tmp):
    """read_svg: a shape's box, a label's box from its fallback image (narrowed to the rendered text), an edge's route without its arrowhead."""
    import layout_svg
    png = "data:image/png;base64," + base64.b64encode(png_bytes(400, 8, range(160, 240))).decode()
    svg = (SVG_HEAD.format(w=400, h=300) + vertex_svg("v", 40, 60, 120, 40, (41, 72, 118, 17), text="„Zurück“")
           + vertex_svg("t", 100, 150, 100, 20, (100, 150, 100, 20), href=png) + edge_svg("e", [(40, 40), (200, 40)]) + SVG_TAIL)
    cells = layout_svg.read_svg(svg)
    want = {("v", "shape"): (40, 60, 120, 40), ("v", "label"): (41, 72, 118, 17), ("t", "label"): (140, 150, 20, 20),
            ("e", "route"): [(40, 40), (200, 40)], ("e", "label"): None}
    return [f"{cid} {key}: {rounded(cells.get(cid, {}).get(key))}, expected {value}" for (cid, key), value in want.items()
            if rounded(cells.get(cid, {}).get(key)) != value]


def hops_fixture(tmp):
    """Two edges crossing at (260, 225), each drawn with a line jump there as draw.io exports it (a cubic curve): -> (drawio, svg)."""
    d = drawio_lib.Diagram()
    boxes = (("f", 200, 40), ("g", 200, 400), ("k", 0, 200), ("m", 400, 200))
    for cid, x, y in boxes:
        d.box(cid, cid.upper(), x, y, 120, 50)
    d.edge("f", "g", id="v")
    d.edge("k", "m", id="h")
    drawio = d.save(os.path.join(tmp, "hops.drawio"))
    svg = (SVG_HEAD.format(w=560, h=480) + "".join(vertex_svg(c, x, y, 120, 50, (x + 1, y + 16, 118, 17)) for c, x, y in boxes)
           + edge_svg("v", [(260, 90), (260, 393)], d="M 260 90 L 260 221 C 254.8 221 254.8 229 260 229 L 260 393")
           + edge_svg("h", [(120, 225), (393, 225)], d="M 120 225 L 256 225 C 256 219.8 264 219.8 264 225 L 264 225 L 393 225")
           + SVG_TAIL)
    return drawio, svg


def svg_hops(tmp):
    """A line jump is read as a straight piece: the route keeps the hop's ends only, and the crossing under it counts once."""
    import layout_svg
    drawio, svg = hops_fixture(tmp)
    cells = layout_svg.read_svg(svg)
    want = {"h": ([(120, 225), (256, 225), (264, 225), (393, 225)], [True, False, True]),
            "v": ([(260, 90), (260, 221), (260, 229), (260, 393)], [True, False, True])}
    problems = [f"{cid}: {rounded(cells[cid]['route'])} {cells[cid].get('straight')}, expected {w}" for cid, w in want.items()
                if (rounded(cells[cid]["route"]), cells[cid].get("straight")) != w]
    got = layout_svg.measure(drawio, svg)
    if got["crossings"] != 1:
        problems.append(f"crossings {got['crossings']}, expected 1")
    return problems


def helper_ends(tmp):
    """Every edge carries line jumps; anchors a few px out of line are lined up (entry first, exit when the entry would reach a
    corner), through containers; far ones, edges with points and self loops are left alone."""
    problems = [] if "jumpStyle=arc;jumpSize=6;" in drawio_lib.EDGE_BASE else ["EDGE_BASE has no line jumps"]
    d = drawio_lib.Diagram()
    d.box("a", "A", 0, 0, 100, 40)
    d.box("b", "B", 3, 100, 100, 40)
    d.edge("a", "b", exit=(0.5, 1), entry=(0.5, 0), id="near")                  # 50 vs 53: entry -> 0.47
    d.box("c", "C", 200, 0, 100, 40)
    d.box("e", "E", 230, 100, 100, 40)
    d.edge("c", "e", exit=(0.5, 1), entry=(0.5, 0), id="far")                   # 30 px apart: left alone
    d.container("k", "K", 400, 100, 200, 160)
    d.box("g", "G", 20, 60, 100, 40, parent="k")
    d.box("h", "H", 426, 0, 100, 40)
    d.edge("h", "g", exit=(0.5, 1), entry=(0.5, 0), id="child")                 # 476 vs 470 (g at 420 absolute): entry -> 0.56
    d.box("n", "N", 700, 0, 100, 40)
    d.box("o", "O", 742, 100, 10, 40)
    d.edge("n", "o", exit=(0.5, 1), entry=(0.5, 0), id="corner")                # entry would sit 2 px from a corner: exit -> 0.47
    d.box("p", "P", 0, 300, 100, 40)
    d.box("q", "Q", 200, 305, 100, 40)
    d.edge("p", "q", exit=(1, 0.5), entry=(0, 0.5), id="side")                  # 320 vs 325: entryY -> 0.375
    d.edge("a", "b", exit=(0.4, 1), entry=(0.45, 0), points=[(40, 70)], id="pts")      # has points: left alone
    d.edge("a", "a", exit=(1, 0.25), entry=(1, 0.75), id="loop")                # self loop: left alone
    root = ET.fromstring(d.xml())
    want = {"near": (0.5, 1, 0.47, 0), "far": (0.5, 1, 0.5, 0), "child": (0.5, 1, 0.56, 0), "corner": (0.47, 1, 0.5, 0),
            "side": (1, 0.5, 0, 0.375), "pts": (0.4, 1, 0.45, 0), "loop": (1, 0.25, 1, 0.75)}
    for eid, w in want.items():
        style = root.find(f".//mxCell[@id='{eid}']").get("style")
        got = tuple(float(re.search(rf"{k}=([-\d.]+)", style).group(1)) for k in ("exitX", "exitY", "entryX", "entryY"))
        if any(abs(g - v) > 1e-6 for g, v in zip(got, w)):
            problems.append(f"{eid}: {got}, expected {w}")
    return problems


def svg_twin_routes(tmp):
    """Two bent edges between the same two boxes (A -> B and B -> A) are never both sent onto the same straight line: the
    second suggestion is checked against the first."""
    import layout_svg
    d = drawio_lib.Diagram()
    d.box("a", "A box", 40, 40, 100, 40)
    d.box("b", "B box", 40, 200, 100, 40)
    d.edge("a", "b", id="t1")
    d.edge("b", "a", id="t2")
    drawio = d.save(os.path.join(tmp, "twins.drawio"))
    svg = (SVG_HEAD.format(w=200, h=280) + vertex_svg("a", 40, 40, 100, 40, (41, 52, 98, 17)) + vertex_svg("b", 40, 200, 100, 40, (41, 212, 98, 17))
           + edge_svg("t1", [(60, 80), (60, 140), (120, 140), (120, 200)]) + edge_svg("t2", [(70, 200), (70, 175), (110, 175), (110, 80)])
           + SVG_TAIL)
    got = layout_svg.measure(drawio, svg)
    want = [("t1", 2, 0, (0.5, 1), (0.5, 0))]
    return [] if got.get("better") == want else [f"better {got.get('better')}, expected {want}"]


def boxes_svg(boxes):
    """Vertices with a label box inside each, from {id: (x, y, w, h)}."""
    return "".join(vertex_svg(c, x, y, w, h, (x + 1, y + h / 2 - 8, w - 2, 16)) for c, (x, y, w, h) in boxes.items())


def boxes_drawio(tmp, name, boxes, edges, shapes=None):
    """A .drawio with the given boxes (shape kinds from `shapes`) and edges {id: (source, target)}."""
    d = drawio_lib.Diagram()
    for c, (x, y, w, h) in boxes.items():
        d.box(c, c.upper(), x, y, w, h, shape=(shapes or {}).get(c, "rect"))
    for eid, (s, t) in edges.items():
        d.edge(s, t, id=eid)
    return d.save(os.path.join(tmp, name + ".drawio"))


def svg_joint_suggestions(tmp):
    """A suggestion is checked against the routes suggested before it: two bent edges whose drawn routes cross nothing are
    not both sent onto one-bend routes that cross each other twice."""
    import layout_svg
    boxes = {"a": (0, 100, 80, 40), "b": (270, 400, 60, 40), "c": (100, 0, 40, 40), "d": (500, 230, 60, 40), "e": (300, 0, 40, 40)}
    drawio = boxes_drawio(tmp, "joint", boxes, {"p": ("a", "b"), "q": ("c", "d")})
    svg = (SVG_HEAD.format(w=600, h=500) + boxes_svg(boxes) + edge_svg("p", [(40, 140), (40, 460), (300, 460), (300, 440)])
           + edge_svg("q", [(120, 40), (120, 60), (420, 60), (420, 250), (500, 250)]) + SVG_TAIL)
    got = layout_svg.measure(drawio, svg)["better"]
    want = [("p", 1, 0, (1, 0.5), (0.5, 0))]
    return [] if got == want else [f"better {got}, expected {want}"]


def svg_candidate_steps(tmp):
    """A route that would itself make a small step once applied is never suggested."""
    import layout_svg
    boxes = {"a": (0, 0, 60, 20), "b": (100, 21, 60, 20)}
    drawio = boxes_drawio(tmp, "candstep", boxes, {"s": ("a", "b")})
    svg = SVG_HEAD.format(w=300, h=200) + boxes_svg(boxes) + edge_svg("s", [(60, 10), (200, 10), (200, 80), (130, 80), (130, 41)]) + SVG_TAIL
    got = layout_svg.measure(drawio, svg)
    return [] if got["better"] == [] and got["steps"] == [] else [f"better {got['better']}, steps {got['steps']}, expected none"]


def svg_arrowhead_gap(tmp):
    """The end piece is measured to the shape's border: the gap a big arrowhead leaves between the line and the box is no
    hook, a real hook still is."""
    import layout_svg
    boxes = {"a": (0, 0, 100, 40), "b": (200, 200, 100, 40), "c": (400, 0, 100, 40), "d": (600, 200, 100, 40)}
    drawio = boxes_drawio(tmp, "gap", boxes, {"z": ("a", "b"), "h": ("c", "d")})
    svg = (SVG_HEAD.format(w=800, h=300) + boxes_svg(boxes) + edge_svg("z", [(50, 40), (50, 170), (250, 170), (250, 184)])
           + edge_svg("h", [(450, 40), (450, 190), (650, 190), (650, 200)]) + SVG_TAIL)
    got = layout_svg.measure(drawio, svg)["steps"]
    return [] if got == [("h", "d")] else [f"steps {got}, expected [('h', 'd')]"]


def svg_round_ends(tmp):
    """A straight route to a diamond, an ellipse or a cloud is suggested only through its centre (draw.io moves an anchor
    off the centre onto the outline); a flat box gives no route and no crash."""
    import layout_svg
    problems = []
    got = layout_svg._candidates((0, 0, 200, 40), (120, 200, 100, 60), True, False)
    want = [([(170, 40), (170, 200)], (0.85, 1), (0.5, 0))]
    if got != want:
        problems.append(f"diamond in line: {got}, expected {want}")
    got = layout_svg._candidates((0, 0, 200, 40), (180, 200, 100, 60), True, False)
    if got != []:
        problems.append(f"diamond centre outside the overlap: {got}, expected []")
    try:
        got = layout_svg._candidates((0, 0, 100, 0), (200, 100, 100, 40))
        if got != []:
            problems.append(f"flat box: {got}, expected []")
    except Exception as e:
        problems.append(f"flat box: {type(e).__name__} {e}")
    return problems


def helper_round_ends(tmp):
    """The helper lines up only anchors it can place exactly: an end on a diamond stays, and is lined up to only when its
    anchor is the centre of the side."""
    d = drawio_lib.Diagram()
    d.box("a", "A", 0, 0, 100, 40)
    d.box("m", "M", 5, 100, 100, 60, shape="diamond")
    d.edge("a", "m", exit=(0.5, 1), entry=(0.5, 0), id="centre")              # 50 vs 55, diamond at its centre: exit -> 0.55
    d.box("b", "B", 200, 0, 100, 40)
    d.box("n", "N", 205, 100, 100, 60, shape="diamond")
    d.edge("b", "n", exit=(0.5, 1), entry=(0.4, 0), id="off")                  # 250 vs 245, diamond off its centre: left alone
    root = ET.fromstring(d.xml())
    problems = []
    for eid, w in {"centre": (0.55, 1, 0.5, 0), "off": (0.5, 1, 0.4, 0)}.items():
        style = root.find(f".//mxCell[@id='{eid}']").get("style")
        got = tuple(float(re.search(rf"{k}=([-\d.]+)", style).group(1)) for k in ("exitX", "exitY", "entryX", "entryY"))
        if any(abs(g - v) > 1e-6 for g, v in zip(got, w)):
            problems.append(f"{eid}: {got}, expected {w}")
    return problems


def helper_unknown_end(tmp):
    """An edge to an id that is no shape is named, also when it has an exit and an entry."""
    d = drawio_lib.Diagram()
    d.box("a", "A", 0, 0, 100, 40)
    d.edge("a", "nope", exit=(0.5, 1), entry=(0.5, 0), id="e1")
    try:
        d.xml()
    except ValueError as e:
        return [] if "'nope' is not a shape id" in str(e) else [f"message: {e}"]
    except Exception as e:
        return [f"{type(e).__name__}: {e}"]
    return ["no error"]


def svg_crossing_pairs(tmp):
    """Crossing edges are named in pairs on one line that is not a problem: a layout whose only defect is a crossing is clean."""
    import layout_svg
    drawio, svg = hops_fixture(tmp)
    got = layout_svg.measure(drawio, svg)
    lines = layout_svg.report(drawio, got)
    problems = [] if got.get("crossing_pairs") == [("v", "h")] else [f"pairs {got.get('crossing_pairs')}"]
    if not lines[0].startswith("layout: clean (1 crossings") or '  crossings: "F" -> "G" with "K" -> "M"' not in lines:
        problems.append(f"report: {lines}")
    return problems


def svg_steps(tmp):
    """A jog, a hook at the arrowhead and a kink a pixel off straight are named with the end they are near; a straight edge, a
    self loop and a rounded edge are not."""
    import layout_svg
    d = drawio_lib.Diagram()
    boxes = {"a": (40, 40), "b": (40, 200), "c": (240, 40), "e": (240, 200), "f": (440, 40), "g": (520, 200),
             "h": (640, 40), "i": (640, 200), "j": (0, 300), "k": (60, 420)}
    for cid, (x, y) in boxes.items():
        d.box(cid, f"{cid.upper()} box", x, y, 100, 40)
    d.edge("a", "b", id="s1")                                        # a 10 px jog near a
    d.edge("c", "e", id="s2")                                        # 0.8 px off vertical near e
    d.edge("f", "g", id="s3")                                        # a 10 px hook before the arrowhead
    d.edge("h", "i", id="s4")                                        # straight
    d.edge("h", "h", exit=(1, 0.25), entry=(1, 0.75), points=[(760, 50), (760, 70)], id="s5")   # self loop
    d.edge("j", "k", extra="rounded=1;", id="s6")                    # rounded corner
    drawio = d.save(os.path.join(tmp, "steps.drawio"))
    svg = SVG_HEAD.format(w=800, h=480) + "".join(vertex_svg(c, x, y, 100, 40, (x + 1, y + 12, 98, 17)) for c, (x, y) in boxes.items())
    svg += edge_svg("s1", [(90, 80), (90, 120), (100, 120), (100, 200)]) + edge_svg("s2", [(290, 80), (290, 150), (290.8, 200)])
    svg += edge_svg("s3", [(490, 80), (490, 190), (570, 190), (570, 200)]) + edge_svg("s4", [(690, 80), (690, 200)])
    svg += edge_svg("s5", [(740, 50), (760, 50), (760, 70), (740, 70)])
    svg += edge_svg("s6", [(40, 320), (90, 420)], d="M 40 320 L 80 320 Q 90 320 90 330 L 90 420") + SVG_TAIL
    got = layout_svg.measure(drawio, svg)
    want = [("s1", "a"), ("s2", "e"), ("s3", "g")]
    problems = [] if got.get("steps") == want else [f"steps {got.get('steps')}, expected {want}"]
    lines = layout_svg.report(drawio, got)
    if not any('makes a small step near "G box"' in x for x in lines):
        problems.append(f"report: {lines}")
    return problems


def svg_better_routes(tmp):
    """A free straight or one-bend route is suggested with the exit and entry that give it; one blocked by a shape, by text or
    by an extra crossing is not, nor one between a container and its own child."""
    import layout_svg
    d = drawio_lib.Diagram()
    boxes = {"a": (40, 40), "b": (100, 200), "c": (240, 40), "e": (260, 200), "f": (440, 40), "g": (460, 200),
             "h": (640, 40), "i": (660, 200), "j": (40, 300), "k": (300, 420)}
    for cid, (x, y) in boxes.items():
        d.box(cid, f"{cid.upper()} box", x, y, 100, 40)
    d.box("x", "X", 280, 110, 40, 30)                                # on c -> e's straight line
    d.box("t", "note", 480, 120, 40, 20, "text")                     # text on f -> g's straight line
    d.box("p", "P", 600, 120, 20, 20)
    d.box("q", "Q", 780, 120, 20, 20)
    d.container("n", "N group", 40, 560, 300, 120)
    d.box("o", "O box", 20, 60, 100, 40, parent="n")
    for eid, s, t in (("r1", "a", "b"), ("r2", "c", "e"), ("r3", "f", "g"), ("r4", "h", "i"), ("z", "p", "q"), ("r5", "j", "k"),
                      ("r6", "n", "o")):
        d.edge(s, t, id=eid)
    drawio = d.save(os.path.join(tmp, "routes.drawio"))
    svg = SVG_HEAD.format(w=840, h=700) + "".join(vertex_svg(c, x, y, 100, 40, (x + 1, y + 12, 98, 17)) for c, (x, y) in boxes.items())
    svg += vertex_svg("x", 280, 110, 40, 30, (281, 118, 38, 14)) + vertex_svg("t", 480, 120, 40, 20, (480, 120, 40, 20))
    svg += vertex_svg("p", 600, 120, 20, 20, (601, 122, 18, 14)) + vertex_svg("q", 780, 120, 20, 20, (781, 122, 18, 14))
    svg += container_svg("n", 40, 560, 300, 120, (41, 566, 298, 17), vertex_svg("o", 60, 620, 100, 40, (61, 632, 98, 17)))
    for eid, route in (("r1", [(70, 80), (70, 140), (150, 140), (150, 200)]), ("r2", [(250, 80), (250, 170), (330, 170), (330, 200)]),
                       ("r3", [(450, 80), (450, 170), (530, 170), (530, 200)]),
                       ("r4", [(650, 80), (650, 100), (800, 100), (800, 170), (700, 170), (700, 200)]), ("z", [(620, 130), (780, 130)]),
                       ("r5", [(90, 340), (90, 380), (200, 380), (200, 440), (300, 440)]), ("r6", [(40, 600), (20, 600), (20, 640), (60, 640)])):
        svg += edge_svg(eid, route)
    got = layout_svg.measure(drawio, svg + SVG_TAIL)
    want = [("r1", 2, 0, (0.8, 1), (0.2, 0)), ("r5", 2, 0, (1, 0.5), (0.5, 0))]
    problems = [] if got.get("better") == want else [f"better {got.get('better')}, expected {want}"]
    lines = layout_svg.report(drawio, got)
    if not any('"A box" -> "B box" could run with 2 fewer bends: exit=(0.8, 1), entry=(0.2, 0)' in x for x in lines):
        problems.append(f"report: {lines}")
    return problems


def defects_drawio(tmp):
    """Shapes a b c d f, a frame fr drawn as a plain box around a b c, a lifeline lf, container k holding g, edges e1-e4, a legend."""
    d = drawio_lib.Diagram()
    d.box("fr", "Frame", 20, 20, 400, 160, "rect", "white", style="dashed=1;")
    for cid, x, y in (("a", 40, 40), ("b", 280, 40), ("c", 160, 120), ("d", 40, 220), ("f", 440, 80)):
        d.box(cid, f"{cid.upper()} box", x, y, 80, 40)
    d.box("lf", "", 400, 20, 10, 280, "rect", style="c2d=lifeline;")
    d.container("k", "Stage two", 40, 300, 300, 120)
    d.box("g", "G box", 40, 40, 80, 40, parent="k")
    d.edge("a", "b", id="e1")
    d.edge("d", "a", "up", id="e2")
    d.edge("d", "f", "to f", id="e3")
    d.edge("f", "g", "into", id="e4")
    d.legend(440, 300, [("calls", None, None, "dashed=1;")], w=160)
    return d.save(os.path.join(tmp, "defects.drawio"))


def defects_svg(clean):
    """The SVG draw.io would export for defects_drawio, with every defect or none (clean)."""
    s = SVG_HEAD.format(w=640, h=460) + vertex_svg("fr", 20, 20, 400, 160, (22, 22, 40, 14))
    s += vertex_svg("a", 40, 40, 80, 40, (41, 52, 78, 17)) + vertex_svg("b", 280, 40, 80, 40, (281, 52, 78, 17))
    s += vertex_svg("c", 160, 120, 80, 40, (161, 132, 78, 17))
    s += vertex_svg("d", 40, 220, 80, 40, (41, 232, 78, 17) if clean else (30, 232, 120, 17))         # text spilling out of d
    s += vertex_svg("f", 440, 80, 80, 40, (441, 92, 78, 17)) + vertex_svg("lf", 400, 20, 10, 280)
    s += container_svg("k", 40, 300, 300, 120, (41, 306, 298, 17), vertex_svg("g", 80, 340, 80, 40, (81, 352, 78, 17)))
    if clean:
        s += edge_svg("e1", [(120, 60), (280, 60)]) + edge_svg("e2", [(80, 220), (80, 80)], (90, 140, 30, 14))
        s += edge_svg("e3", [(120, 240), (480, 240), (480, 120)], (360, 222, 40, 14))
        s += edge_svg("e4", [(520, 100), (620, 100), (620, 360), (160, 360)], (440, 352, 40, 16))      # round the legend
    else:
        s += edge_svg("e1", [(80, 80), (80, 140), (320, 140), (320, 80)])                   # through c; along e3 at x=80
        s += edge_svg("e2", [(60, 220), (60, 80)], (170, 122, 60, 12))                       # its label on c
        s += edge_svg("e3", [(80, 220), (80, 100), (440, 100)], (430, 95, 30, 12))           # crosses e1 and the lifeline; label on its own end f
        s += edge_svg("e4", [(480, 120), (480, 280), (120, 280), (120, 340)], (100, 308, 40, 14))  # through k's title, its label on it
    s += ('<g data-cell-id="legend"><g><path d="M 440 328 L 440 300 L 600 300 L 600 328" fill="#ffffff"/></g>' + label_svg((441, 306, 158, 17))
          + vertex_svg("legend-r0", 440, 328, 160, 26, (480, 333, 60, 16)) + edge_svg("legend-s0", [(448, 341), (500, 341)]) + "</g>")
    return s + SVG_TAIL


def svg_defects(tmp):
    """measure names each defect by its cells; lifelines, frames and the legend's rows are never reported; a clean layout reports clean."""
    import layout_svg
    drawio = defects_drawio(tmp)
    got = layout_svg.measure(drawio, defects_svg(clean=False))
    want = {"through": [("e1", "c")], "on_label": [("e4", "k")], "label_on_shape": [("e2", "c"), ("e3", "f")],
            "label_overlap": [("e4", "k")], "overflow": ["d"], "shared": [("e1", "e3")], "crossings": 1, "size": (640, 460)}
    problems = [f"{key}: {got.get(key)}, expected {value}" for key, value in want.items() if got.get(key) != value]
    lines = layout_svg.report(drawio, got)
    if (not lines[0].startswith("layout: ") or lines[0].startswith("layout: clean") or len(lines) > layout_svg.SHOW + 2
            or not any("C box" in x for x in lines)):
        problems.append(f"defect report: {lines}")
    clean = layout_svg.measure(drawio, defects_svg(clean=True))
    problems += [f"clean {key}: {clean.get(key)}" for key in want if key not in ("crossings", "size") and clean.get(key)]
    lines = layout_svg.report(drawio, clean)
    if not lines[0].startswith("layout: clean (0 crossings") or not 0 < clean.get("fill", 0) < 1:
        problems.append(f"clean report: {lines}, fill {clean.get('fill')}")
    return problems


def class_drawio(tmp):
    """Class boxes c1 c2 c3 in a row (c1 with a row too long for it), a box z, edges u (c1 -> c3) and v (c1 -> z), a legend."""
    d = drawio_lib.Diagram()
    d.class_box("c1", "Order", ["customer_identifier: string (indexed, not null)"], 40, 40, w=140)
    d.class_box("c2", "Item", ["id: int"], 240, 40, w=140)
    d.class_box("c3", "Store", ["id: int"], 440, 40, w=140)
    d.box("z", "Z box", 440, 200, 80, 40)
    d.edge("c1", "c3", "uses", id="u")
    d.edge("c1", "z", id="v")
    d.legend(200, 180, [("table", *drawio_lib.PALETTE["blue"])], w=160)
    return d.save(os.path.join(tmp, "classes.drawio"))


def class_svg():
    """The SVG of class_drawio: u runs through c2 and the text of its row, v through the legend, c1's row is cut off at its right edge."""
    def table(cid, x, title_x, row_ink):
        row = vertex_svg(f"{cid}-f0", x, 66, 140, 24, (x + 8, 71, row_ink, 17))
        return container_svg(cid, x, 40, 140, 50, (title_x, 47, 40, 17), row)
    s = SVG_HEAD.format(w=640, h=300) + table("c1", 40, 90, 128) + table("c2", 240, 290, 28) + table("c3", 440, 490, 28)
    s += vertex_svg("z", 440, 200, 80, 40, (441, 212, 78, 17))
    s += edge_svg("u", [(180, 78), (440, 78)], (300, 20, 30, 14)) + edge_svg("v", [(110, 90), (110, 220), (440, 220)])
    s += container_svg("legend", 200, 180, 160, 54, (241, 186, 78, 17), vertex_svg("legend-r0", 200, 208, 160, 26, (240, 213, 40, 16)))
    return s + SVG_TAIL


def svg_classes(tmp):
    """Class and table boxes and the legend are obstacles like any shape; a row cut off at its box's right edge does not fit."""
    import layout_svg
    got = layout_svg.measure(class_drawio(tmp), class_svg())
    want = {"through": [("u", "c2"), ("v", "legend")], "on_label": [], "label_on_shape": [], "label_overlap": [], "overflow": ["c1-f0"],
            "shared": []}
    return [f"{key}: {got.get(key)}, expected {value}" for key, value in want.items() if got.get(key) != value]


def svg_unmeasured(tmp):
    """An SVG the check cannot read, one that holds none of the diagram's cells, or one without label images is never 'clean'."""
    import render
    drawio = defects_drawio(tmp)
    no_labels = SVG_HEAD.format(w=640, h=460) + vertex_svg("a", 40, 40, 80, 40) + vertex_svg("b", 280, 40, 80, 40) + SVG_TAIL
    cases = ((SVG_HEAD.format(w="auto", h=460) + vertex_svg("a", 40, 40, 80, 40) + SVG_TAIL, "layout: NOT MEASURED"),
             (SVG_HEAD.format(w=640, h=460) + vertex_svg("other", 40, 40, 80, 40) + SVG_TAIL, "layout: NOT MEASURED"),
             (no_labels, "labels NOT MEASURED"))
    problems, saved = [], render.render_svg
    try:
        for svg_text, want in cases:
            def fake(path, svg, text=svg_text):
                with open(svg, "w", encoding="utf-8") as f:
                    f.write(text)
                return True, ""
            render.render_svg = fake
            try:
                lines = c2d.layout_lines(drawio)
            except Exception as e:                          # a crash is what the check must not do
                lines = [f"{type(e).__name__}: {e}"]
            if want not in lines[0] or lines[0].startswith("layout: clean"):
                problems.append(f"expected {want!r}, got {lines}")
    finally:
        render.render_svg = saved
    return problems


def no_drawio(tmp):
    """Without draw.io the .drawio is still built: exit 0, png NOT CREATED, layout NOT MEASURED, and no .png."""
    import render
    src = tree(tmp, {"src/orders.py": "orders_db = 1\n"})[0]
    script = write_script(tmp, "diagrams/orders/orders.py", SCRIPT.format(src=src.replace("\\", "/")))
    saved, render.find_drawio = render.find_drawio, lambda: None
    try:
        text, code = build_output(script, ())
    finally:
        render.find_drawio = saved
    checks = (("exit 0", code == 0), ("png: NOT CREATED", "png: NOT CREATED" in text), ("layout: NOT MEASURED", "layout: NOT MEASURED" in text),
              ("no .png", not os.path.exists(script[:-3] + ".png")))
    return [f"{what} failed; output: {text.strip()[-200:]}" for what, ok in checks if not ok]


def sequence_helpers(tmp):
    """lifeline, message and frame: horizontal messages, a self call beside its lifeline, a umlFrame, unknown lifelines refused."""
    d = drawio_lib.Diagram()
    d.lifeline("p1", "Client", 40, 60, 400)
    d.lifeline("p2", "API", 260, 60, 400, actor=True)
    d.message("p1", "p2", 160, "POST /orders", id="m1")
    d.message("p2", "p1", 210, "201", kind="return", id="m2")
    d.message("p1", "p1", 260, "validate()", id="m3")
    d.frame("f1", "alt", 20, 140, 440, 220, condition="valid", elses=[(300, "invalid")])
    d.lifeline("p3", "DB", 480, 60, 400)
    d.message("p1", "p3", 400, "INSERT", id="m4")              # past p2: the label sits in the first gap, off p2's lifeline
    path = d.save(os.path.join(tmp, "seq.drawio"))
    errors = validate(path)[0]
    problems = [f"structure: {errors[:2]}"] if errors else []
    cells = {c.get("id"): c for c in ET.parse(path).getroot().iter("mxCell")}
    for mid in ("m1", "m2"):
        style = dict(part.split("=", 1) for part in (cells[mid].get("style") or "").split(";") if "=" in part)
        if style.get("exitY") is None or style.get("exitY") != style.get("entryY"):
            problems.append(f"{mid} is not horizontal: exitY {style.get('exitY')}, entryY {style.get('entryY')}")
    points = [(float(p.get("x")), float(p.get("y"))) for p in cells["m3"].iter("mxPoint") if p.get("as") is None]
    if len(points) != 2 or any(abs(x - (40 + 70 + 40)) > 0.01 for x, _ in points):
        problems.append(f"self call waypoints {points}, expected two at x = 150")
    if "p1-hd" not in cells or "c2d=lifeline" not in (cells.get("p1").get("style") if "p1" in cells else ""):
        problems.append("no header p1-hd, or lifeline p1 without c2d=lifeline")
    geom = cells["m4"].find("mxGeometry")
    if abs(float(geom.get("x", 0)) - (-0.5)) > 0.01:
        problems.append(f"label of a message past a lifeline at x {geom.get('x')}, expected -0.5 (the middle of the first gap)")
    if "labelBackgroundColor=#ffffff" not in (cells.get("f1-else0-tag").get("style") if "f1-else0-tag" in cells else ""):
        problems.append("the else text has no white background to hide the lifelines behind it")
    if "umlFrame" not in (cells["f1"].get("style") if "f1" in cells else ""):
        problems.append("frame f1 is not a umlFrame")
    try:
        d.message("p1", "nope", 100)
        problems.append("a message to an unknown lifeline was accepted")
    except ValueError:
        pass
    return problems


def saved(tmp, d, name="d"):
    """Save a Diagram under tmp and load it back as drawio_model reads it."""
    import drawio_model
    return drawio_model.load(d.save(os.path.join(tmp, f"{name}.drawio")))


def drawio_names_missing(tmp, label, *paths):
    """The names in one box label that `facts.check` cannot find under paths."""
    d = drawio_lib.Diagram()
    d.box("A", label, 40, 40)
    res = facts.check(saved(tmp, d), list(paths))
    return [tok for tok, _ in res[1]]


def drawio_names(tmp):
    """On a .drawio, a name counts as found only as a whole identifier or file name; text files of any extension are read."""
    tree(tmp, {"a/source.py": "def load_users():\n    my_user_id = 1\n    ids = user_ids\n", "a/main.js": "", "b/domain.js": ""})
    a, b = os.path.join(tmp, "a"), os.path.join(tmp, "b")
    problems = []
    for label, where, want in (("load_users", a, []), ("load_user", a, ["load_user"]), ("my_user_id", a, []), ("user_id", a, ["user_id"]),
                               ("user_ids", a, []), ("load_users_all", a, ["load_users_all"]), ("main.js", a, []), ("main.js", b, ["main.js"])):
        got = drawio_names_missing(tmp, label, where)
        if got != want:
            problems.append(f"{label} in {os.path.basename(where)}/: missing {got}, expected {want}")
    other = os.path.join(tmp, "other")
    tree(other, {"mod.psm1": "function Get-UserThing { param($UserName) }\n", "app.vb": "Sub RunJob_Now()\n"})
    with open(os.path.join(other, "blob.bin"), "wb") as fh:
        fh.write(bytes([0, 1, 2]))
    d = drawio_lib.Diagram()
    d.box("A", "UserThing", 40, 40)
    d.box("B", "RunJob_Now", 240, 40)
    res = facts.check(saved(tmp, d, "ext"), [other])
    if res[1] or res[4] != ["blob.bin"]:
        problems.append(f"psm1/vb/binary: missing {res[1]}, skipped {res[4]}, expected [] and ['blob.bin']")
    return problems


def drawio_import_arrows(tmp):
    """On a .drawio, a solid arrow between two files is judged by their own imports; a container stands for its members;
    a bare name is read inside a container titled like a directory; dashed arrows are not judged."""
    tree(tmp, {"src/one/a.js": "", "src/b.js": "", "src/c.js": "", "src/d.js": "", "src/two/a.js": "import '../b.js';\nimport '../c.js';\nimport '../d.js';\n"})
    src = os.path.join(tmp, "src")

    def check(name, nodes, edges, groups=()):
        d = drawio_lib.Diagram()
        for i, (gid, title) in enumerate(groups):
            d.container(gid, title, 40, 300 + 200 * i, 600, 160)
        for i, (nid, label, parent) in enumerate(nodes):
            d.box(nid, label, 40 + 180 * i if parent == "1" else 20 + 180 * i, 40, 160, 60, parent=parent)
        for a, b, extra in edges:
            d.edge(a, b, extra=extra)
        return facts.check_edges(saved(tmp, d, name), [src])

    one, two = ("A", "src/one/a.js", "1"), ("A", "src/two/a.js", "1")
    b, c, dd = ("B", "src/b.js", "1"), ("C", "src/c.js", "1"), ("D", "src/d.js", "1")
    problems = []
    for name, got, want in (
            ("explicit path, no import behind it; a dashed arrow is not judged",
             check("e1", [one, b, c, dd], [("A", "B", ""), ("A", "C", ""), ("A", "D", "dashed=1;")]), (2, [("A", "B"), ("A", "C")], 0)),
            ("a single arrow is judged too", check("e2", [one, b], [("A", "B", "")]), (1, [("A", "B")], 0)),
            ("explicit path, real imports", check("e3", [two, b, c], [("A", "B", ""), ("A", "C", "")]), (2, [], 0)),
            ("bare file name that fits two files",
             check("e4", [("A", "a.js", "1"), ("B", "b.js", "1"), ("C", "c.js", "1")], [("A", "B", ""), ("A", "C", "")]), (0, [], 2)),
            ("container stands for its members",
             check("e5", [two, dd, ("B", "src/b.js", "G"), ("C", "src/c.js", "G")], [("A", "G", ""), ("A", "D", "")], [("G", "core")]), (2, [], 0)),
            ("bare name inside a container titled like a directory",
             check("e6", [("A", "a.js", "T"), b], [("A", "B", "")], [("T", "src/two/")]), (1, [], 0))):
        if got != want:
            problems.append(f"{name}: {got}, expected {want}")
    return problems


def drawio_model_shapes(tmp):
    """drawio_model.load: class rows as members, the legend left out, labels as plain text, edge kind and line from the style."""
    d = drawio_lib.Diagram()
    d.class_box("C", "Order", ["id: int", "total_cents"], 40, 40, methods=["pay()"])
    d.box("H", drawio_lib.Html("<b>Foo</b><br>bar_baz"), 300, 40)
    d.box("T", "a < b & „c“", 300, 140)
    d.container("G", "core", 40, 300, 400, 160)
    d.box("I", "inside", 20, 40, parent="G")
    d.edge("H", "C", kind="inherit")
    d.edge("T", "H", "uses", extra="dashed=1;")
    d.legend(500, 40, [("step", "#dae8fc", "#6c8ebf"), ("calls", None, None, "dashed=1;")])
    m = saved(tmp, d)
    problems = []
    checks = (("class rows", m.nodes.get("C") and m.nodes["C"].members == ["id: int", "total_cents"] and m.nodes["C"].methods == ["pay()"]),
              ("rows are not nodes", not any(k.startswith("C-") for k in m.nodes)),
              ("legend left out", not any(k.startswith("legend") for k in list(m.nodes) + list(m.groups)) and len(m.edges) == 2),
              ("html label", m.nodes.get("H") and m.nodes["H"].label == "Foo\nbar_baz"),
              ("escaped label", m.nodes.get("T") and m.nodes["T"].label == "a < b & „c“"),
              ("container is a group", "G" in m.groups and m.groups["G"].label == "core" and m.nodes.get("I") and m.nodes["I"].parent == "G"),
              ("inherit is not flow", [e.kind for e in m.edges if e.src == "H"] != ["flow"]),
              ("dashed is dotted", [e.line for e in m.edges if e.src == "T"] == ["dotted"] and [e.label for e in m.edges if e.src == "T"] == ["uses"]),
              ("kind and srcs", m.kind == "drawio" and m.srcs == [] and m.participants == [] and m.items == []))
    return [f"{what} failed" for what, ok in checks if not ok]


def script_names(tmp):
    """A relative `# src:` is found from the script's folder whatever the working directory; a misspelled name is reported."""
    tree(tmp, {"src/a.py": "def load_users():\n    pass\n"})
    script = write_script(tmp, "diagrams/x/x.py", '# src: src\nfrom drawio_lib import Diagram\nd = Diagram()\nd.box("a", "load_userz", 40, 40)\n')
    here = os.getcwd()
    with tempfile.TemporaryDirectory() as elsewhere:
        os.chdir(elsewhere)
        try:
            text, code = build_output(script)
        finally:
            os.chdir(here)
    return [] if "names: 1 of" in text and "load_userz" in text else [f"output: {text.strip()[-300:]}"]


def script_many_missing(tmp):
    """Any number of names missing from the source is a warning: the build prints ten, a summary, and carries on."""
    problems = []
    for n in (0, 1, 10, 11, 25):
        boxes = "".join(f'd.box("n{i}", "missing_name_{i}", 40, {40 + 80 * i})\n' for i in range(n))
        src = tree(tmp, {f"m{n}/source.py": ""})[0].replace("\\", "/")
        script = write_script(tmp, f"m{n}/diagrams/s/s.py", f'# src: "{src}"\nfrom drawio_lib import Diagram\nd = Diagram()\nd.box("k", "ok", 400, 40)\n{boxes}')
        text, code = build_output(script)
        shown = len(re.findall(r"^  missing_name_\d+ ", text, re.M))
        if code != 0 or shown != min(n, 10) or (f"... +{n - 10} more" in text) != (n > 10):
            problems.append(f"{n} missing: exit {code}, {shown} listed; {text.strip()[-160:]}")
    return problems


def deps_text(tmp):
    """deps prints one line per scanned file with what it imports, a header with counts, hubs and leaves; --reach trims it."""
    tree(tmp, {"src/a.js": "import './b.js';\nimport './c.js';\n", "src/b.js": "import './c.js';\n", "src/c.js": "", "src/d.js": "",
               "src/foo-bar.js": "", "src/foo_bar.js": ""})
    here, out = os.getcwd(), io.StringIO()
    os.chdir(tmp)
    try:
        full = deps.scan(deps.collect(["src"], []))
        text = deps.text(full, full)
        with contextlib.redirect_stdout(out):
            deps.main(["src", "--entry", "a.js", "--reach", "1"])
    finally:
        os.chdir(here)
    lines = text.splitlines()
    problems = [] if "src/a.js -> src/b.js, src/c.js" in lines else [f"no line for a.js's imports: {lines}"]
    for f in ("src/a.js", "src/b.js", "src/c.js", "src/d.js", "src/foo-bar.js", "src/foo_bar.js"):
        n = sum(1 for line in lines if line == f or line.startswith(f + " "))
        if n != 1:
            problems.append(f"{f} starts {n} lines")
    if any(line.startswith("# hubs") for line in lines):
        problems.append("a hubs line without hubs")
    leaves = [line for line in lines if line.startswith("# leaves")]
    if not leaves or "src/c.js" not in leaves[0] or "src/d.js" not in leaves[0] or "src/a.js" in leaves[0]:
        problems.append(f"leaves line: {leaves}")
    if "src/d.js" in out.getvalue() or "src/a.js -> src/b.js, src/c.js" not in out.getvalue():
        problems.append(f"--entry a.js --reach 1: {out.getvalue()!r}")
    return problems


def mmd_refused(tmp):
    """A 1.x spec (.mmd) is not built: exit 1 and a BUILD ERROR line that says how to move on."""
    mmd = tree(tmp, {"diagrams/old/old.mmd": "flowchart TB\n  A --> B\n"})[0]
    text, code = build_output(mmd)
    want = "BUILD ERROR: 1.x specs (.mmd) are not built by 2.0; run c2d.py digest <name>.drawio and write a build script (SKILL.md, Updating)"
    return [] if code == 1 and want in text else [f"exit {code}; output: {text.strip()[-200:]}"]


def ids_renamed(tmp):
    """Ids that clash with JavaScript members (draw.io cannot export them) are renamed, and the edges still glue."""
    d = drawio_lib.Diagram()
    for i, cid in enumerate(("map", "filter", "join")):
        d.box(cid, cid, 40 + 200 * i, 40)
    d.edge("map", "filter")
    d.edge("filter", "join")
    path = d.save(os.path.join(tmp, "ids.drawio"))
    errors = validate(path)[0]
    bad = sorted(set(re.findall(r'<mxCell id="([^"]+)"', open(path, encoding="utf-8").read())) & drawio_lib.JS_MEMBERS)
    return [f"ids kept: {bad}"] if bad else [f"structure: {errors[:2]}"] if errors else []


def script_bom(tmp):
    """A build script saved with a UTF-8 BOM (Windows PowerShell) still yields its # src: paths."""
    src = tree(tmp, {"src/a.py": "def load_users():\n    pass\n"})[0].replace("\\", "/")
    script = os.path.join(tmp, "diagrams", "b", "b.py")
    os.makedirs(os.path.dirname(script))
    with open(script, "wb") as f:
        f.write(b"\xef\xbb\xbf" + f'# src: "{src}"\nfrom drawio_lib import Diagram\nd = Diagram()\nd.box("a", "load_users", 40, 40)\n'.encode("utf-8"))
    text, code = build_output(script)
    return [] if code == 0 and "names: all 1 code names found" in text else [f"exit {code}; output: {text.strip()[-200:]}"]


REGRESSIONS = [
    ("check: legend samples, frames and loops of a hand edit accepted, real defects still reported", hand_edits),
    ("deps: Python import statements in any layout", python_import_statements),
    ("deps: Python imports resolve for relative and absolute scan paths", python_import_roots),
    ("build: a script becomes a .drawio next to it", script_build),
    ("build: a broken script gives one BUILD ERROR line and keeps the old file", script_errors),
    ("build: the # src: line of a script", src_line),
    ("build: a hand-edited .drawio is archived before a rebuild", script_archive),
    ("skill: the worked example builds; SKILL.md names real commands only", skill_docs),
    ("layout svg: shapes, labels and routes read from draw.io's SVG export", svg_cells),
    ("layout svg: defects named by their cells, lifelines, frames and the legend's rows left out", svg_defects),
    ("layout svg: a line jump is read as a straight piece, its crossing counted once", svg_hops),
    ("layout svg: small steps, hooks and kinks named by the end they are near", svg_steps),
    ("layout svg: a free straight or one-bend route is suggested with its exit and entry, a blocked one is not", svg_better_routes),
    ("layout svg: crossing edges named in pairs, not counted as a problem", svg_crossing_pairs),
    ("layout svg: two edges between the same boxes are never both sent onto one line", svg_twin_routes),
    ("layout svg: a suggestion never crosses one suggested before it", svg_joint_suggestions),
    ("layout svg: a route that would make a small step is never suggested", svg_candidate_steps),
    ("layout svg: the gap before a big arrowhead is no hook, a real hook is", svg_arrowhead_gap),
    ("layout svg: straight routes to diamonds only through the centre; a flat box does not crash", svg_round_ends),
    ("helper: line jumps on every edge, anchors a few px out of line lined up", helper_ends),
    ("helper: an anchor on a diamond is never moved, and lined up to only at its centre", helper_round_ends),
    ("helper: an edge to an unknown id is named, also with exit and entry", helper_unknown_end),
    ("layout svg: class boxes and the legend are obstacles, a cut-off row does not fit", svg_classes),
    ("layout: an SVG that cannot be measured is never reported clean", svg_unmeasured),
    ("build: without draw.io the .drawio is built and the layout is not measured", no_drawio),
    ("helper: lifelines, horizontal messages, self calls and frames for sequence diagrams", sequence_helpers),
    ("names on a .drawio: whole identifiers and file names, any text file", drawio_names),
    ("imports on a .drawio: arrows checked against the files they name", drawio_import_arrows),
    ("drawio_model: class rows, legend, plain labels, edge kinds", drawio_model_shapes),
    ("build: names of a script checked against its # src: files", script_names),
    ("build: more than ten names of a script missing from the source", script_many_missing),
    ("deps: the scanned imports as text, one line per file", deps_text),
    ("build: a 1.x .mmd spec is refused with a way forward", mmd_refused),
    ("ids that clash with JavaScript members are renamed", ids_renamed),
    ("build: a script saved with a BOM keeps its # src: line", script_bom),
]


def main():
    only = sys.argv[1] if len(sys.argv) > 1 else ""         # run only the regressions whose description or function name contains it
    failed = 0
    for name, test in REGRESSIONS:
        if only and only not in name and only not in test.__name__:
            continue
        with tempfile.TemporaryDirectory() as tmp:
            try:
                problems = test(tmp)
            except Exception as e:                                  # a crash is a failure of that check, not of the run
                problems = [f"{type(e).__name__}: {e}"]
        print(f"{'FAIL' if problems else 'ok  '} {name}" + (f"  {problems[:3]}" if problems else ""))
        failed += bool(problems)
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
