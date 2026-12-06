"""drawio_lib - write a .drawio file (uncompressed mxGraph XML) from Python calls.

The parts that go wrong in hand-written XML are done here once: labels are escaped for html=1 (a literal "<" must be
double-escaped), every edge is glued to real shapes (so it follows them when someone moves a box in draw.io),
class/table heights match their rows, containers are real containers (children move with them).

    d = Diagram()
    api = d.box("api", "API server", 40, 40, 160, 60)
    db = d.box("db", "SQLite", 320, 40, 120, 60, shape="cylinder", color="yellow")
    d.edge(api, db, "reads / writes")
    d.save("diagrams/orders/orders.drawio")

Labels are plain text ("\\n" = line break, "<List>" shows literally). For markup use Html("<b>x</b><br>y").
"""
import hashlib
import html
import os
import re
import xml.etree.ElementTree as ET

PALETTE = {  # role -> (fill, stroke); colour-blind friendly
    "blue": ("#dae8fc", "#6c8ebf"), "green": ("#d5e8d4", "#82b366"), "red": ("#f8cecc", "#b85450"),
    "yellow": ("#fff2cc", "#d6b656"), "purple": ("#e1d5e7", "#9673a6"), "gray": ("#f5f5f5", "#666666"),
    "white": ("#ffffff", "#666666"),
}
SHAPES = {
    "rounded": "rounded=1;whiteSpace=wrap;html=1;arcSize=12;",
    "rect": "rounded=0;whiteSpace=wrap;html=1;",
    "stadium": "rounded=1;arcSize=50;whiteSpace=wrap;html=1;",
    "ellipse": "ellipse;whiteSpace=wrap;html=1;",
    "diamond": "rhombus;whiteSpace=wrap;html=1;",
    "cylinder": "shape=cylinder3;whiteSpace=wrap;html=1;boundedLbl=1;backgroundOutline=1;size=15;",
    "cloud": "ellipse;shape=cloud;whiteSpace=wrap;html=1;",
    "note": "shape=note;whiteSpace=wrap;html=1;size=14;verticalAlign=top;align=left;spacingLeft=4;spacingTop=-4;",
    "para": "shape=parallelogram;perimeter=parallelogramPerimeter;whiteSpace=wrap;html=1;",
    "text": "text;html=1;whiteSpace=wrap;strokeColor=none;fillColor=none;align=left;verticalAlign=top;",
    "start": "ellipse;shape=startState;html=1;fillColor=#000000;strokeColor=#000000;",
    "end": "ellipse;shape=endState;html=1;fillColor=#000000;strokeColor=#000000;",
    "fork": "rounded=0;html=1;fillColor=#000000;strokeColor=#000000;",
    "line": "line;strokeWidth=1;dashed=1;html=1;fillColor=none;strokeColor=#666666;",
    "frame": "shape=umlFrame;whiteSpace=wrap;html=1;pointerEvents=0;fontStyle=1;fillColor=none;strokeColor=#666666;",   # UML fragment: its label sits in the tab (style width/height)
}
EDGE_BASE = ("edgeStyle=orthogonalEdgeStyle;rounded=0;html=1;strokeColor=#333333;fontSize=11;labelBackgroundColor=#ffffff;"
             "jumpStyle=arc;jumpSize=6;")                      # a hop where an edge crosses one drawn before it
SNAP = 10       # an exit and an entry facing each other this close to one line are put on it: the edge runs straight
CORNER = 4      # ... unless the moved anchor would come closer than this to a corner of its side
EDGES = {
    "flow": "endArrow=classic;",
    "plain": "endArrow=none;",
    "inherit": "endArrow=block;endFill=0;endSize=14;",                             # hollow triangle at the parent (target)
    "realize": "dashed=1;endArrow=block;endFill=0;endSize=14;",
    "compose": "startArrow=diamondThin;startFill=1;startSize=14;endArrow=none;",    # diamond at the owner (source)
    "aggregate": "startArrow=diamondThin;startFill=0;startSize=14;endArrow=none;",
    "assoc": "endArrow=open;endFill=0;",
    "depend": "dashed=1;endArrow=open;endFill=0;endSize=8;",
    "er": "endFill=0;startFill=0;",
}
MESSAGES = {"call": "endArrow=block;endFill=1;", "return": "endArrow=open;endFill=0;dashed=1;", "cross": "endArrow=cross;endFill=0;"}
SEQ_HEAD = 44          # height of a participant's header box
LEGEND_SAMPLE = 44     # room a legend row keeps left of its text for the sample line of an arrow style
ROW_STYLE = ("text;strokeColor=none;fillColor=none;align=left;verticalAlign=middle;spacingLeft=6;spacingRight=4;"
             "overflow=hidden;rotatable=0;points=[[0,0.5],[1,0.5]];portConstraint=eastwest;whiteSpace=nowrap;html=1;")
SEP_STYLE = ("line;strokeWidth=1;fillColor=none;align=left;verticalAlign=middle;spacingTop=-1;spacingLeft=3;"
             "spacingRight=3;rotatable=0;labelPosition=right;points=[];portConstraint=eastwest;html=1;")


CHAR_W, LINE_H = 7.0, 17      # px per character at 12 px (a little generous so nothing clips) / per text line


def text_width(text, per_char=CHAR_W):
    return max((len(l) for l in text.split("\n")), default=0) * per_char


STAMP = re.compile(r'<diagram id="c2d-([0-9a-f]{12})"')
NOT_XML = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f￾￿]")      # characters an XML file cannot hold


def xml_text(what, text):
    """text, or a ValueError when it is not a string or holds a character XML cannot carry (raised in the script's own line)."""
    if not isinstance(text, str):
        raise ValueError(f"{what} must be a string, not {type(text).__name__} {text!r}")
    bad = NOT_XML.search(text)
    if bad:
        raise ValueError(f"{what} holds the control character {bad.group()!r}: a backslash in a path? write \\\\ or use a raw string r'...'")
    return text


def content_hash(text):
    """Short hash of a generated file, computed with the stamp itself left out."""
    plain = STAMP.sub('<diagram id="diagram-1"', text, count=1)
    return hashlib.sha1(plain.encode("utf-8")).hexdigest()[:12]


def untouched(text):
    """True when `text` is exactly what build generated: its stamp matches its content. A file saved by draw.io
    (hand edits) loses or breaks the stamp."""
    m = STAMP.search(text)
    return bool(m) and m.group(1) == content_hash(text)


class Html(str):
    """Pre-formatted label markup (<b>, <br>, <i>, <font>); passed through unescaped."""


def label_text(label):
    """Visible text -> html=1 label source. The XML layer of escaping is done by ElementTree on save."""
    if isinstance(label, Html):
        return str(label)
    return html.escape(str(label), quote=False).replace("\n", "<br>")


def class_height(members, methods=(), stereotype="", row_h=24):
    head = 40 if stereotype else 26
    return head + row_h * (len(members) + len(methods)) + (8 if members and methods else 0)


def _num(v):
    return str(int(v)) if float(v) == int(v) else f"{float(v):.2f}"


def _colors(color, fill, stroke):
    f, s = PALETTE.get(color, PALETTE["blue"])
    return fill or f, stroke or s


def style_value(style, key):
    """The value of key in a draw.io style string, or None; the last one wins, as in draw.io."""
    value = None
    for part in style.split(";"):
        k, _, v = part.partition("=")
        if k == key:
            value = v
    return value


ROUND = ("ellipse", "rhombus", "triangle", "hexagon", "cloud", "doubleEllipse")


def rect_perimeter(style):
    """Does an anchor on this shape sit where its fraction says (a box, cylinder or parallelogram)? draw.io moves an anchor
    of an ellipse, diamond, cloud, triangle or hexagon onto its outline, so only the centre of a side is exact there."""
    names = {part for part in style.split(";") if part and "=" not in part}
    return not (names & set(ROUND) or style_value(style, "shape") in ROUND
                or (style_value(style, "perimeter") or "").startswith(ROUND))


def _anchor(kind, spec):
    if spec is None:
        return ""
    fx, fy = spec
    return f"{kind}X={fx:.4f};{kind}Y={fy:.4f};{kind}Dx=0;{kind}Dy=0;"


# draw.io fails the whole export when a cell id equals a member of a JavaScript Array or Object ("join", "map", "find",
# "constructor"): natural names in a code diagram. Such ids are written with the prefix n-.
JS_MEMBERS = frozenset("""at concat copyWithin entries every fill filter find findIndex findLast findLastIndex flat flatMap forEach
    includes indexOf join keys lastIndexOf length map pop push reduce reduceRight reverse shift slice some sort splice
    toLocaleString toReversed toSorted toSpliced toString unshift valueOf values with constructor hasOwnProperty
    isPrototypeOf propertyIsEnumerable __proto__ __defineGetter__ __defineSetter__ __lookupGetter__ __lookupSetter__""".split())


def safe_id(cid):
    return f"n-{cid}" if cid in JS_MEMBERS else cid


class Diagram:
    def __init__(self, width=1169, height=826, name="Page-1"):
        self.width, self.height, self.name = width, height, name
        self._cells, self._ids = [], set()
        self._lifelines = {}                                     # id -> (centre x, top y, height) of each lifeline, absolute

    # -- low level ---------------------------------------------------------------------------------------------
    def _cell(self, cid, value, style, kind, parent, geom=None, children=()):
        cid = safe_id(xml_text("id", cid))
        parent = safe_id(xml_text(f"parent of {cid!r}", parent))
        xml_text(f"label of {cid!r}", value)
        xml_text(f"style of {cid!r}", style)
        if cid in self._ids or cid in ("0", "1"):
            raise ValueError(f"duplicate id {cid!r}")
        self._ids.add(cid)
        el = ET.Element("mxCell", {"id": cid, "value": value, "style": style, kind: "1", "parent": parent})
        g = ET.SubElement(el, "mxGeometry", {k: _num(v) for k, v in (geom or {}).items()})
        g.set("as", "geometry")
        for c in children:
            g.append(c)
        self._cells.append(el)
        return el

    # -- shapes ------------------------------------------------------------------------------------------------
    def box(self, id, label, x, y, w=160, h=60, shape="rounded", color="blue", parent="1", fill=None, stroke=None, font=12, style=""):
        f, s = _colors(color, fill, stroke)
        look = "" if shape in ("text", "start", "end", "fork", "line", "frame") else f"fillColor={f};strokeColor={s};"
        self._cell(id, label_text(label), f"{SHAPES[shape]}{look}fontSize={font};{style}", "vertex", parent, dict(x=x, y=y, width=w, height=h))
        return id

    def group(self, id, x, y, w, h, parent="1"):
        """Invisible group: children (parent=<this id>, coordinates relative to it) move together in draw.io. Edges are glued to the children."""
        self._cell(id, "", "group", "vertex", parent, dict(x=x, y=y, width=w, height=h)).set("connectable", "0")
        return id

    def title(self, text, x, y):
        """Heading above the diagram."""
        return self.box("title", Html(f"<b>{html.escape(text)}</b>"), x, y, text_width(text, 9.5) + 20, 28, "text", font=16, style="align=left;")

    def container(self, id, title, x, y, w, h, color="gray", parent="1", header=30, fill=None, stroke=None):
        """Swimlane. Children pass parent=<this id> and coordinates RELATIVE to it. Edges stay on parent='1'."""
        f, s = _colors(color, fill, stroke)
        style = (f"swimlane;fontStyle=1;startSize={header};html=1;whiteSpace=wrap;container=1;collapsible=0;"
                 f"fillColor={f};strokeColor={s};swimlaneFillColor=none;")
        self._cell(id, label_text(title), style, "vertex", parent, dict(x=x, y=y, width=w, height=h))
        return id

    def class_box(self, id, title, members, x, y, w=200, methods=(), stereotype="", color="blue", parent="1", row_h=24, fill=None, stroke=None):
        """UML class / interface / ER table: title, one row per member, optional separator and methods.
        Height is computed (class_height), so rows never clip. Connect edges to the returned id."""
        head = 40 if stereotype else 26
        sep = 8 if members and methods else 0
        f, s = _colors(color, fill, stroke)
        title_html = Html(f"<i>«{html.escape(stereotype)}»</i><br><b>{html.escape(title)}</b>") if stereotype else Html(f"<b>{html.escape(title)}</b>")
        style = ("swimlane;fontStyle=0;align=center;verticalAlign=top;childLayout=stackLayout;horizontal=1;"
                 f"startSize={head};horizontalStack=0;resizeParent=1;resizeParentMax=0;resizeLast=0;collapsible=0;"
                 f"marginBottom=0;whiteSpace=wrap;html=1;fillColor={f};strokeColor={s};swimlaneFillColor=#ffffff;")
        self._cell(id, label_text(title_html), style, "vertex", parent, dict(x=x, y=y, width=w, height=class_height(members, methods, stereotype, row_h)))
        y_off = head
        for i, text in enumerate(members):
            self._cell(f"{id}-f{i}", label_text(text), ROW_STYLE, "vertex", id, dict(y=y_off, width=w, height=row_h))
            y_off += row_h
        if sep:
            self._cell(f"{id}-sep", "", SEP_STYLE, "vertex", id, dict(y=y_off, width=w, height=sep))
            y_off += sep
        for i, text in enumerate(methods):
            self._cell(f"{id}-m{i}", label_text(text), ROW_STYLE, "vertex", id, dict(y=y_off, width=w, height=row_h))
            y_off += row_h
        return id

    def legend(self, x, y, entries, w=240, row_h=26):
        """Legend box. entries: [(label, fill, stroke)], or (label, None, None, edge style) for an arrow style: a sample line
        stands left of the text. A stack-layout container: draw.io re-stacks rows when one is added."""
        head = 28
        style = ("swimlane;fontStyle=1;childLayout=stackLayout;horizontal=1;startSize=28;horizontalStack=0;resizeParent=1;"
                 "resizeParentMax=0;resizeLast=0;collapsible=0;marginBottom=0;whiteSpace=wrap;html=1;fillColor=#ffffff;strokeColor=#999999;")
        self._cell("legend", "Legend", style, "vertex", "1", dict(x=x, y=y, width=w, height=head + row_h * len(entries)))
        for i, (label, fill, stroke, *sample) in enumerate(entries):
            top = head + row_h * i
            colours = f"fillColor={fill};strokeColor={stroke};" if fill else "fillColor=none;strokeColor=none;"
            self._cell(f"legend-r{i}", label_text(label),
                       f"text;html=1;align=left;verticalAlign=middle;spacingLeft={LEGEND_SAMPLE if sample else 8};fontSize=11;whiteSpace=nowrap;"
                       f"overflow=hidden;{colours}rotatable=0;portConstraint=eastwest;", "vertex", "legend", dict(y=top, width=w, height=row_h))
            if sample:                                      # a free-standing edge: draw.io lays out vertices only, so the stack ignores it
                ends = [ET.Element("mxPoint", {"x": _num(px), "y": _num(top + row_h / 2), "as": role})
                        for px, role in ((8, "sourcePoint"), (LEGEND_SAMPLE - 8, "targetPoint"))]
                self._cell(f"legend-s{i}", "", EDGE_BASE + sample[0], "edge", "legend", None, ends).find("mxGeometry").set("relative", "1")
        return head + row_h * len(entries)

    # -- edges -------------------------------------------------------------------------------------------------
    def edge(self, src, tgt, label="", kind="flow", extra="", exit=None, entry=None, points=None, id=None,
             src_label="", tgt_label="", er=(), label_x=None, label_dx=0):
        """Glued edge between two existing ids. kind: flow plain inherit realize compose aggregate assoc depend er.
        extra: more style (e.g. 'dashed=1;'). exit/entry: (fx, fy) anchor fractions of the shape's box.
        points: absolute waypoints [(x, y)]. src_label/tgt_label: small texts near each end (cardinalities).
        er: (start arrow, end arrow) draw.io ER names for kind='er'. label_x: position of the label along the edge, -1..1; label_dx: shift it sideways by this many px."""
        style = EDGE_BASE + EDGES[kind] + (f"startArrow={er[0]};endArrow={er[1]};" if er else "") + extra
        style += _anchor("exit", exit) + _anchor("entry", entry)
        kids = []
        if points:
            arr = ET.Element("Array", {"as": "points"})
            for px, py in points:
                ET.SubElement(arr, "mxPoint", {"x": _num(px), "y": _num(py)})
            kids = [arr]
        if label_dx:
            kids.append(ET.Element("mxPoint", {"as": "offset", "x": _num(label_dx), "y": "0"}))
        eid = id or f"e{len(self._cells)}"
        src, tgt = xml_text(f"source of edge {eid!r}", src), xml_text(f"target of edge {eid!r}", tgt)
        el = self._cell(eid, label_text(label), style, "edge", "1", None, kids)
        el.set("source", safe_id(src))
        el.set("target", safe_id(tgt))
        el.find("mxGeometry").set("relative", "1")
        if label_x is not None and abs(label_x) > 0.01:
            el.find("mxGeometry").set("x", f"{label_x:.3f}")
        for side, text in ((-0.8, src_label), (0.8, tgt_label)):
            if text:
                lab = self._cell(f"{eid}-l{'s' if side < 0 else 't'}", label_text(text),
                                 "edgeLabel;html=1;align=center;verticalAlign=middle;resizable=0;points=[];fontSize=11;labelBackgroundColor=#ffffff;",
                                 "vertex", eid, dict(x=side, relative=1))
                lab.set("connectable", "0")
                ET.SubElement(lab.find("mxGeometry"), "mxPoint", {"as": "offset", "x": "0", "y": "-12"})
        return eid

    # -- sequence diagrams -------------------------------------------------------------------------------------
    def lifeline(self, id, label, x, y, height, w=140, actor=False):
        """A participant: a group <id>-g (w wide, height tall at x, y) holding the header box <id>-hd and the dashed lifeline <id>
        under it. They move together in draw.io. Messages glue to the lifeline; its style carries c2d=lifeline, so the layout
        check does not count messages crossing it."""
        g = self.group(f"{id}-g", x, y, w, height)
        self.box(f"{id}-hd", label, 0, 0, w, SEQ_HEAD, "rounded", "purple" if actor else "blue", parent=g)
        top = SEQ_HEAD + 6
        self.box(id, "", w / 2 - 5, top, 10, height - top, "rect", "gray", parent=g, style="dashed=1;c2d=lifeline;")
        self._lifelines[safe_id(id)] = (x + w / 2, y + top, height - top)
        return id

    def message(self, src, tgt, y, label="", kind="call", id=None):
        """A message at absolute height y between two lifelines: call (filled arrow), return (dashed, open arrow) or cross
        (the receiver is destroyed). Both ends sit at y, so the arrow is horizontal. src == tgt draws a self call loop.
        A message that passes other lifelines has its label in the first gap after the sender, clear of them."""
        for name in (src, tgt):
            if safe_id(name) not in self._lifelines:
                raise ValueError(f"{name!r} is not a lifeline")
        if kind not in MESSAGES:
            raise ValueError(f"message kind {kind!r}: use {', '.join(MESSAGES)}")
        style = "html=1;fontSize=11;labelBackgroundColor=#ffffff;" + MESSAGES[kind]
        (sx, stop, sh), (tx, ttop, th) = self._lifelines[safe_id(src)], self._lifelines[safe_id(tgt)]
        if safe_id(src) == safe_id(tgt):
            x = sx + 40
            return self.edge(src, src, label, "flow", style + "edgeStyle=orthogonalEdgeStyle;", exit=(1, (y - 10 - stop) / sh),
                             entry=(1, (y + 10 - stop) / sh), points=[(x, y - 10), (x, y + 10)], id=id,
                             label_dx=text_width(label, 5.2) / 2 + 10)      # the label is centred on the loop: move it clear of it
        right = tx > sx
        passed = sorted(cx for cx, _, _ in self._lifelines.values() if min(sx, tx) + 1 < cx < max(sx, tx) - 1)
        label_x = None
        if passed:                                                # centred, the label would sit on a lifeline it passes: use the first gap
            near = passed[0] if right else passed[-1]
            label_x = 2 * ((sx + near) / 2 - sx) / (tx - sx) - 1
        return self.edge(src, tgt, label, "plain", style + "verticalAlign=bottom;edgeStyle=none;",
                         exit=(1 if right else 0, (y - stop) / sh), entry=(0 if right else 1, (y - ttop) / th), id=id, label_x=label_x)

    def frame(self, id, kind, x, y, w, h, condition="", elses=()):
        """A UML fragment (alt, opt, loop, break, par) around messages: kind in the tab, [condition] beside it. elses: (absolute y,
        text) of each else branch, drawn as a dashed line with [text] under it."""
        tab = text_width(kind, 8) + 24
        self.box(id, kind, x, y, w, h, "frame", font=11, style=f"width={tab:.0f};height=22;")
        if condition:                                             # in line with the tab's text, and over any lifeline it crosses
            self.box(f"{id}-tag", Html(f"[{html.escape(condition)}]"), x + tab + 6, y - 2, min(300, w - tab - 12), 20, "text", font=11,
                     style="labelBackgroundColor=#ffffff;")
        for j, (ey, text) in enumerate(elses):
            self.box(f"{id}-else{j}", "", x, ey - 4, w, 8, "line")
            if text:
                self.box(f"{id}-else{j}-tag", Html(f"[{html.escape(text)}]"), x + 4, ey + 2, min(300, w - 8), 22, "text", font=11,
                         style="labelBackgroundColor=#ffffff;")
        return id

    # -- output ------------------------------------------------------------------------------------------------
    def _abs_box(self, cid):
        """(x, y, w, h) of a shape in absolute pixels: its coordinates plus those of every container around it."""
        cells = {el.get("id"): el for el in self._cells}
        x = y = 0.0
        el = cells[cid]
        g = el.find("mxGeometry")
        w, h = float(g.get("width", 0)), float(g.get("height", 0))
        while el is not None:
            g = el.find("mxGeometry")
            x, y = x + float(g.get("x", 0)), y + float(g.get("y", 0))
            el = cells.get(el.get("parent"))
        return x, y, w, h

    def _snap_ends(self):
        """Put the exit and entry of an edge on one line when they face each other (bottom to top, right to left and back)
        and are at most SNAP px apart, so the edge runs straight instead of making a kink or a small step before its
        arrowhead. The entry moves; the exit moves instead when the entry would come within CORNER px of a corner. Only an
        anchor on a box-like shape moves, and only to one that sits where its fraction says (on a diamond or an ellipse,
        the centre of a side). Edges with points, self loops and sequence messages are left as they are."""
        keys = ("exitX", "exitY", "entryX", "entryY")
        styles = {el.get("id"): el.get("style", "") for el in self._cells}
        for el in self._cells:
            style, src, tgt = el.get("style", ""), el.get("source"), el.get("target")
            if (el.get("edge") != "1" or src == tgt or style_value(style, "edgeStyle") == "none"
                    or el.find("mxGeometry/Array") is not None or any(style_value(style, k) is None for k in keys)):
                continue
            fx, fy, gx, gy = (float(style_value(style, k)) for k in keys)
            (sx, sy, sw, sh), (tx, ty, tw, th) = self._abs_box(src), self._abs_box(tgt)
            if (fy, gy) == (1, 0) and ty >= sy + sh or (fy, gy) == (0, 1) and ty + th <= sy:
                axis, (s_lo, s_len, t_lo, t_len) = 0, (sx, sw, tx, tw)          # a vertical edge: line up x
            elif (fx, gx) == (1, 0) and tx >= sx + sw or (fx, gx) == (0, 1) and tx + tw <= sx:
                axis, (s_lo, s_len, t_lo, t_len) = 1, (sy, sh, ty, th)          # a horizontal edge: line up y
            else:
                continue
            out_at, in_at = s_lo + (fx, fy)[axis] * s_len, t_lo + (gx, gy)[axis] * t_len
            if not 1e-6 < abs(out_at - in_at) <= SNAP:
                continue
            exact_s, exact_t = rect_perimeter(styles[src]), rect_perimeter(styles[tgt])     # where an anchor may move
            fixed_s, fixed_t = exact_s or (fx, fy)[axis] == 0.5, exact_t or (gx, gy)[axis] == 0.5  # where one may be lined up to
            if exact_t and fixed_s and CORNER <= out_at - t_lo <= t_len - CORNER:
                key, value = keys[2 + axis], (out_at - t_lo) / t_len
            elif exact_s and fixed_t and CORNER <= in_at - s_lo <= s_len - CORNER:
                key, value = keys[axis], (in_at - s_lo) / s_len
            else:
                continue
            el.set("style", re.sub(rf"(^|;){key}=[^;]*", lambda m: f"{m.group(1)}{key}={value:.6f}", style))

    def xml(self):
        for el in self._cells:                                   # glued edges: every end must exist
            for end in ("source", "target"):
                ref = el.get(end)
                if ref is not None and ref not in self._ids:
                    raise ValueError(f"edge {el.get('id')!r}: {end} {ref!r} is not a shape id")
        self._snap_ends()
        attrs = dict(dx="1200", dy="800", grid="1", gridSize="10", guides="1", tooltips="1", connect="1", arrows="1", fold="1",
                     page="1", pageScale="1", pageWidth=str(int(self.width)), pageHeight=str(int(self.height)), math="0", shadow="0")
        mxfile = ET.Element("mxfile", {"host": "app.diagrams.net", "agent": "code-to-diagram"})
        diagram = ET.SubElement(mxfile, "diagram", {"id": "diagram-1", "name": self.name})
        root = ET.SubElement(ET.SubElement(diagram, "mxGraphModel", attrs), "root")
        ET.SubElement(root, "mxCell", {"id": "0"})
        ET.SubElement(root, "mxCell", {"id": "1", "parent": "0"})
        for el in self._cells:
            root.append(el)
        ET.indent(mxfile)
        text = ET.tostring(mxfile, encoding="unicode")
        return text.replace('<diagram id="diagram-1"', f'<diagram id="c2d-{content_hash(text)}"', 1)

    def save(self, path):
        text = self.xml()
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        return path
