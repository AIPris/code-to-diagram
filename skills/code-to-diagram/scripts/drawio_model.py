"""What a .drawio shows, as the model facts.py checks: nodes with their labels, groups, and edges with kind and line.

The build script is the model's own code, so the names are read from the file it produced. Labels come back as plain
text, as they appear in the picture; the legend is not part of what the diagram claims.
"""
import html
import re
from dataclasses import dataclass, field

from validate_drawio import ET, parse_cells


@dataclass
class Node:
    id: str
    label: str
    parent: str = ""
    shape: str = "rect"
    members: list = field(default_factory=list)
    methods: list = field(default_factory=list)


@dataclass
class Group:
    id: str
    label: str
    parent: str = ""


@dataclass
class Edge:
    src: str
    tgt: str
    label: str = ""
    kind: str = "flow"
    line: str = "solid"


@dataclass
class Model:
    kind: str = "drawio"
    srcs: list = field(default_factory=list)
    nodes: dict = field(default_factory=dict)
    groups: dict = field(default_factory=dict)
    edges: list = field(default_factory=list)
    participants: list = field(default_factory=list)
    items: list = field(default_factory=list)


def text(value):
    """A label as plain text: tags stripped, <br> as a line break, entities unescaped."""
    value = re.sub(r"<\s*br\s*/?\s*>", "\n", value or "", flags=re.I)
    return html.unescape(re.sub(r"<[^>]+>", "", value)).strip()


def style_of(style):
    """A style string as a dict; a key given twice keeps its last value, as in draw.io."""
    return dict(p.split("=", 1) if "=" in p else (p, "") for p in (style or "").split(";") if p)


def _container(style):
    return "swimlane" in style or "container=1" in style or style.startswith("group")


def _edge_kind(st):
    plain_end = st.get("endArrow") == "none" or st.get("endFill") == "0"
    return "flow" if not plain_end and st.get("startArrow", "none") == "none" else "other"


def load(path):
    """The Model of a .drawio file (uncompressed, as build writes it)."""
    cells = parse_cells(ET.parse(path).getroot().find(".//mxGraphModel"))
    skip = {"0", "1"}
    frontier = {"legend"} & set(cells)
    while frontier:                                       # the legend and everything inside it
        skip |= frontier
        frontier = {c["id"] for c in cells.values() if c["parent"] in frontier} - skip
    parent = lambda c: "" if c["parent"] in ("0", "1", None) else c["parent"]
    stacks = {cid for cid, c in cells.items() if cid not in skip and c["vertex"] and "childLayout=stackLayout" in c["style"]}
    m = Model()
    for cid, c in cells.items():
        if cid in skip or not c["vertex"] or c["parent"] in stacks or c["style"].startswith("edgeLabel"):
            continue
        if _container(c["style"]) and cid not in stacks:
            m.groups[cid] = Group(cid, text(c["value"]), parent(c))
            continue
        node = Node(cid, text(c["value"]), parent(c), "note" if "shape=note" in c["style"] else "rect")
        rows = node.members
        for row in (r for r in cells.values() if cid in stacks and r["parent"] == cid):   # a class or table box: rows, methods after the separator
            if row["style"].startswith("line;"):
                rows = node.methods
            elif text(row["value"]):
                rows.append(text(row["value"]))
        m.nodes[cid] = node
    for cid, c in cells.items():
        if cid in skip or not c["edge"]:
            continue
        st = style_of(c["style"])
        extra = [text(k["value"]) for k in cells.values() if k["parent"] == cid and k["vertex"] and text(k["value"])]
        m.edges.append(Edge(c["source"] or "", c["target"] or "", "\n".join([text(c["value"])] + extra).strip(), _edge_kind(st),
                            "dotted" if st.get("dashed") == "1" else "solid"))
    return m
