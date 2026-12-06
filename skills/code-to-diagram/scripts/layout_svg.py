"""The layout as draw.io drew it: defects measured on its SVG export, so the model knows what to move.

draw.io's SVG export wraps every cell in <g data-cell-id="...">: shapes as rect/ellipse/path, each edge's route as an
unfilled path (its arrowhead is a filled one), and each label as HTML in a foreignObject followed by a fallback image
whose box is the label's box. A wrapped label's image spans the whole width it may wrap in, so the image itself is read
to find the columns its text is drawn in. Nothing here is estimated: routes, shapes and labels are where draw.io put them.
"""
import base64
import re
import struct
import zlib

from digest_drawio import plain
from validate_drawio import ET, parse_cells

STRIP = 2.5     # a canvas whose long side is more than this many times its short side is a strip: fitted to a screen its text shrinks
SHRINK = 3      # shapes shrink by this much before a test, so a line along a border or ending on it is not "through" it
LABEL_SHRINK = 2
OVERFLOW = 2    # a label more than this far outside its own shape spills out of it
CLIPPED = 6     # a clipped label (overflow=hidden) whose text reaches this close to its box's right edge is cut off there
SHARED = 10     # collinear runs of two edges overlapping by more than this look like one line
COLLINEAR = 1
INK = 40        # alpha above which a pixel of a rendered label is text (or its background)
SHOW = 6
NUM = re.compile(r"-?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")


def ratio(w, h):
    """Long side over short side of a canvas, to one decimal: 1.0 for a square, 3.4 for 3381x1001, wide or tall alike."""
    return round(max(w, h) / max(min(w, h), 1), 1)


def aspect_text(w, h):
    """The proportions of a canvas as W:H, with the short side as 1: '3.4:1' for a wide one, '1:2.8' for a tall one."""
    r = ratio(w, h)
    return f"{r}:1" if w >= h else f"1:{r}"


# -- reading the SVG -------------------------------------------------------------------------------------------------
def _tag(el):
    return el.tag.rsplit("}", 1)[-1]


def _num(el, name):
    return float(el.get(name, 0) or 0)


def _points(d):
    """The points of a path's d: every coordinate pair of M, L, Q, C; the end point of each arc."""
    out = []
    for cmd, args in re.findall(r"([MLQCTSAHVZmlqctsahvz])([^MLQCTSAHVZmlqctsahvz]*)", d):
        nums = [float(n) for n in NUM.findall(args)]
        if cmd in "Aa":
            out += [(nums[i + 5], nums[i + 6]) for i in range(0, len(nums) - 6, 7)]
        elif cmd not in "HVZhvz":
            out += list(zip(nums[0::2], nums[1::2]))
    return out


def _union(a, b):
    if a is None:
        return b
    x, y = min(a[0], b[0]), min(a[1], b[1])
    return (x, y, max(a[0] + a[2], b[0] + b[2]) - x, max(a[1] + a[3], b[1] + b[3]) - y)


def _box_of(el):
    kind = _tag(el)
    if kind == "rect":
        return (_num(el, "x"), _num(el, "y"), _num(el, "width"), _num(el, "height"))
    if kind == "ellipse":
        rx, ry = _num(el, "rx"), _num(el, "ry")
        return (_num(el, "cx") - rx, _num(el, "cy") - ry, 2 * rx, 2 * ry)
    pts = _points(el.get("d", ""))
    if not pts:
        return None
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return (min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys))


def _ink(href):
    """(first, end, width) of the pixel columns holding text in a label's fallback PNG, or None when it cannot be read.
    PNG filters work per byte with the pixel size as offset, so the alpha channel is unfiltered on its own."""
    if not href.startswith("data:image/png;base64,"):
        return None
    try:
        raw = base64.b64decode(href.split(",", 1)[1])
        w, h, depth, ctype = struct.unpack(">IIBB", raw[16:26])
        if raw[:8] != b"\x89PNG\r\n\x1a\n" or depth != 8 or ctype != 6:
            return None
        data, i = bytearray(), 8
        while i + 8 <= len(raw):
            n, kind = struct.unpack(">I4s", raw[i:i + 8])
            if kind == b"IDAT":
                data += raw[i + 8:i + 8 + n]
            i += 12 + n
        flat, stride = zlib.decompress(bytes(data)), w * 4 + 1
    except (ValueError, struct.error, zlib.error):
        return None
    prev, seen = [0] * w, bytearray(w)
    for r in range(h):
        f, row = flat[r * stride], flat[r * stride + 4:(r + 1) * stride:4]
        if f == 0:
            cur = list(row)
        elif f == 2:
            cur = [(v + b) & 255 for v, b in zip(row, prev)]
        else:
            cur = []
            for x, v in enumerate(row):
                a, b, c = (cur[x - 1] if x else 0), prev[x], (prev[x - 1] if x else 0)
                if f == 1:
                    p = a
                elif f == 3:
                    p = (a + b) // 2
                else:
                    q = a + b - c
                    p = a if abs(q - a) <= abs(q - b) and abs(q - a) <= abs(q - c) else b if abs(q - b) <= abs(q - c) else c
                cur.append((v + p) & 255)
        for x, alpha in enumerate(cur):
            if alpha > INK:
                seen[x] = 1
        prev = cur
    first = seen.find(1)
    return None if first < 0 else (first, w - seen[::-1].find(1), w)


def _label_box(image):
    """The label's box: the fallback image's, narrowed to the columns its rendered text covers."""
    box = (_num(image, "x"), _num(image, "y"), _num(image, "width"), _num(image, "height"))
    href = image.get("{http://www.w3.org/1999/xlink}href") or image.get("href") or ""
    ink = _ink(href)
    if not ink or box[2] <= 0:
        return box
    first, end, w = ink
    scale = w / box[2]
    return (box[0] + first / scale, box[1], (end - first) / scale, box[3])


def _walk(el, cid, in_switch, cells):
    kind = _tag(el)
    if kind == "g" and el.get("data-cell-id"):
        cid = el.get("data-cell-id")
        cells.setdefault(cid, {"shape": None, "label": None, "route": []})
    if cid is not None:
        cell = cells[cid]
        if kind == "image" and in_switch and cell["label"] is None:
            cell["label"] = _label_box(image=el)
        elif kind in ("rect", "ellipse", "path") and not in_switch:
            box = _box_of(el)
            if box:
                cell["shape"] = _union(cell["shape"], box)
            if kind == "path" and el.get("fill") == "none" and not cell["route"]:
                cell["route"] = _points(el.get("d", ""))
    for child in el:
        if _tag(child) == "g" and child.get("data-cell-id"):
            _walk(child, None, False, cells)                 # a child cell starts its own record
        else:
            _walk(child, cid, in_switch or kind == "switch", cells)


def read_svg(svg_text):
    """{cell id: {"shape": (x, y, w, h) | None, "label": (x, y, w, h) | None, "route": [(x, y), ...]}} of a draw.io SVG export."""
    cells = {}
    _walk(ET.fromstring(svg_text), None, False, cells)
    return cells


def _size(svg_text):
    root = ET.fromstring(svg_text)
    return tuple(int(float(NUM.findall(root.get(k, "0"))[0])) for k in ("width", "height"))


# -- geometry --------------------------------------------------------------------------------------------------------
def _shrink(box, by):
    x, y, w, h = box
    return (x + by, y + by, w - 2 * by, h - 2 * by)


def _hits(seg, box):
    """Does segment seg run through the inside of box (x, y, w, h)? Liang-Barsky clipping, strict inside."""
    (x1, y1), (x2, y2) = seg
    x, y, w, h = box
    if w <= 0 or h <= 0:
        return False
    t0, t1, dx, dy = 0.0, 1.0, x2 - x1, y2 - y1
    for p, q in ((-dx, x1 - x), (dx, x + w - x1), (-dy, y1 - y), (dy, y + h - y1)):
        if p == 0:
            if q <= 0:
                return False
        else:
            t = q / p
            if p < 0:
                t0 = max(t0, t)
            else:
                t1 = min(t1, t)
    return t0 < t1


def _overlap(a, b):
    return a[0] < b[0] + b[2] and b[0] < a[0] + a[2] and a[1] < b[1] + b[3] and b[1] < a[1] + a[3]


def _inside(a, b):
    """Is box a entirely inside box b? A plain shape around others is a frame drawn without a container."""
    return b[0] <= a[0] and b[1] <= a[1] and a[0] + a[2] <= b[0] + b[2] and a[1] + a[3] <= b[1] + b[3]


def _segments(route):
    return [(route[i], route[i + 1]) for i in range(len(route) - 1) if route[i] != route[i + 1]]


def _cross(s, t):
    """Do two segments meet at a point inside both (not at an end of either)?"""
    (x1, y1), (x2, y2) = s
    (x3, y3), (x4, y4) = t
    den = (x2 - x1) * (y4 - y3) - (y2 - y1) * (x4 - x3)
    if abs(den) < 1e-9:
        return False
    u = ((x3 - x1) * (y4 - y3) - (y3 - y1) * (x4 - x3)) / den
    v = ((x3 - x1) * (y2 - y1) - (y3 - y1) * (x2 - x1)) / den
    eps = 1e-6
    return eps < u < 1 - eps and eps < v < 1 - eps


def _shared(s, t):
    """Do two axis-parallel segments lie on one line (within COLLINEAR px) and overlap by more than SHARED px?"""
    for axis in (0, 1):                                      # axis 1: horizontal segments (same y); axis 0: vertical (same x)
        if all(abs(seg[0][axis] - seg[1][axis]) <= COLLINEAR for seg in (s, t)) and abs(s[0][axis] - t[0][axis]) <= COLLINEAR:
            o = 1 - axis
            lo = max(min(s[0][o], s[1][o]), min(t[0][o], t[1][o]))
            hi = min(max(s[0][o], s[1][o]), max(t[0][o], t[1][o]))
            if hi - lo > SHARED:
                return True
    return False


# -- measuring -------------------------------------------------------------------------------------------------------
def _is_container(style):
    return "swimlane" in style or "container=1" in style or style.startswith("group")


def _never_obstacle(style):
    """Groups are not obstacles; a class or table box (a stack of rows, also the legend) is one, like any shape."""
    group = _is_container(style) and "childLayout=stackLayout" not in style
    return group or "umlFrame" in style or "c2d=lifeline" in style or style.startswith(("line;", "text;", "edgeLabel"))


def _model(drawio_path):
    return parse_cells(ET.parse(drawio_path).getroot().find(".//mxGraphModel"))


def _family(cells):
    """(ancestors, descendants) of every cell: sets of ids, without the cell itself and without the roots 0 and 1."""
    up = {}
    for cid in cells:
        chain, p = set(), cells[cid]["parent"]
        while p in cells and p not in chain:
            chain.add(p)
            p = cells[p]["parent"]
        up[cid] = chain
    down = {cid: set() for cid in cells}
    for cid, chain in up.items():
        for a in chain:
            down[a].add(cid)
    return up, down


def measure(drawio_path, svg_text):
    """Layout defects of a diagram, measured on draw.io's SVG export of it (see the module doc). Cells are named by id."""
    model, svg = _model(drawio_path), read_svg(svg_text)
    up, down = _family(model)
    if not set(svg) & (set(model) - {"0", "1"}):
        raise ValueError("the SVG holds none of the diagram's cells")
    legend = down.get("legend", set())                       # the legend's rows and samples; its box is a shape like any other
    cells = [c for c in model.values() if c["id"] in svg and c["id"] not in legend and c["id"] not in ("0", "1")]
    shapes = {c["id"]: _shrink(svg[c["id"]]["shape"], SHRINK) for c in cells
              if c["vertex"] and svg[c["id"]]["shape"] and not _never_obstacle(c["style"])}
    shapes = {v: box for v, box in shapes.items() if not any(w != v and _inside(other, box) for w, other in shapes.items())}  # frames
    labels = {c["id"]: _shrink(svg[c["id"]]["label"], LABEL_SHRINK) for c in cells if svg[c["id"]]["label"]}
    edges = [c for c in cells if c["edge"] and len(svg[c["id"]]["route"]) > 1]
    segs = {e["id"]: _segments(svg[e["id"]]["route"]) for e in edges}
    out = {k: [] for k in ("through", "on_label", "label_on_shape", "label_overlap", "overflow", "shared")}

    for e in edges:
        eid, ends = e["id"], {e["source"], e["target"]} - {None}
        related = set(ends)
        for end in ends:
            related |= up.get(end, set()) | down.get(end, set())
        hit = [v for v, box in shapes.items() if v not in related and any(_hits(s, box) for s in segs[eid])]
        out["through"] += [(eid, v) for v in hit]
        own = ends | down.get(eid, set()) | {eid} | set(hit)
        own |= {k for v in ends | set(hit) for k in down.get(v, set())}        # the rows of a box it ends at or already runs through
        out["on_label"] += [(eid, c) for c, box in labels.items() if c not in own and any(_hits(s, box) for s in segs[eid])]

    for c in cells:                                          # a label on a shape: an edge's label counts on its own ends too
        cid = c["id"]
        if cid in labels:
            near = up.get(cid, set()) | down.get(cid, set()) | {cid}
            out["label_on_shape"] += [(cid, v) for v, box in shapes.items() if v not in near and _overlap(labels[cid], box)]

    order = {c["id"]: i for i, c in enumerate(cells)}
    movable = sorted(labels, key=lambda cid: (model[cid]["vertex"] and not model[cid]["style"].startswith("edgeLabel"), order[cid]))
    on_shape = set(out["label_on_shape"])                    # a label on a shape is reported once, not again for the shape's text
    for i, a in enumerate(movable):                          # an edge's label first: it is the one to move
        out["label_overlap"] += [(a, b) for b in movable[i + 1:]
                                 if (a, b) not in on_shape and (b, a) not in on_shape and _overlap(labels[a], labels[b])]

    for c in cells:
        cid, style, box = c["id"], c["style"], svg[c["id"]]["shape"]
        lab = svg[cid]["label"]
        if c["vertex"] and box and lab and "overflow=hidden" in style and not style.startswith("edgeLabel"):
            if lab[0] + lab[2] > box[0] + box[2] - CLIPPED:                  # draw.io cuts the text off at the box's right edge
                out["overflow"].append(cid)
        elif c["vertex"] and box and lab and not style.startswith(("text;", "edgeLabel")):
            if (lab[0] < box[0] - OVERFLOW or lab[1] < box[1] - OVERFLOW or lab[0] + lab[2] > box[0] + box[2] + OVERFLOW
                    or lab[1] + lab[3] > box[1] + box[3] + OVERFLOW):
                out["overflow"].append(cid)

    crossings = 0
    for i, a in enumerate(edges):
        for b in edges[i + 1:]:
            pairs = [(s, t) for s in segs[a["id"]] for t in segs[b["id"]]]
            crossings += sum(_cross(s, t) for s, t in pairs)
            if not ({a["source"], a["target"]} & {b["source"], b["target"]} - {None}) and any(_shared(s, t) for s, t in pairs):
                out["shared"].append((a["id"], b["id"]))

    size = _size(svg_text)
    area = sum(svg[v]["shape"][2] * svg[v]["shape"][3] for v in shapes)
    out.update(crossings=crossings, size=size, fill=area / max(size[0] * size[1], 1),
               labels=bool(labels) or not any(plain(c["value"]) for c in cells))   # False: draw.io wrote no label images
    return out


# -- reporting -------------------------------------------------------------------------------------------------------
def report(drawio_path, result):
    """The `layout:` lines of the build report: a summary, then at most SHOW lines naming the cells to move."""
    model = _model(drawio_path)

    def name(cid):
        c = model.get(cid, {})
        text = plain(c.get("value", ""))
        if not text and c.get("edge"):
            return f"{name(c['source'])} -> {name(c['target'])}"
        return f'"{text[:30]}"' if text else cid

    lines = ([f"{name(e)} runs through {name(v)}: move one of them or route the edge round it (points=)" for e, v in result["through"]]
             + [f"{name(e)} runs through the text of {name(c)}" for e, c in result["on_label"]]
             + [f"label of {name(c)} lies on {name(v)}" for c, v in result["label_on_shape"]]
             + [f"label of {name(a)} lies on the label of {name(b)}" for a, b in result["label_overlap"]]
             + [f"text of {name(v)} does not fit its box: make the box bigger or the text shorter" for v in result["overflow"]]
             + [f"{name(a)} and {name(b)} run on top of each other: move one of them apart" for a, b in result["shared"]])
    summary = f"{result['crossings']} crossings, shapes cover {result['fill']:.0%}"
    head = f"layout: clean ({summary})" if not lines else f"layout: {len(lines)} problem{'s' * (len(lines) > 1)} ({summary})"
    if not result.get("labels", True):
        head = head.replace("layout: clean", "layout: no problems with shapes and edges") + "; labels NOT MEASURED: draw.io wrote no label images"
    shown = lines if len(lines) <= SHOW else lines[:SHOW - 1] + [f"... +{len(lines) - SHOW + 1} more"]
    return [head] + [f"  {line}" for line in shown]
