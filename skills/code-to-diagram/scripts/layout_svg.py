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
from drawio_lib import rect_perimeter, style_value
from validate_drawio import ET, parse_cells

STRIP = 2.5     # a canvas whose long side is more than this many times its short side is a strip: fitted to a screen its text shrinks
SHRINK = 3      # shapes shrink by this much before a test, so a line along a border or ending on it is not "through" it
LABEL_SHRINK = 2
OVERFLOW = 2    # a label more than this far outside its own shape spills out of it
CLIPPED = 6     # a clipped label (overflow=hidden) whose text reaches this close to its box's right edge is cut off there
SHARED = 10     # collinear runs of two edges overlapping by more than this look like one line
COLLINEAR = 1
STEP_MID = 24   # a piece of an edge between two bends shorter than this is a small step
STEP_END = 16   # a first or last piece shorter than this, with a bend after it, is a hook at that end
SLANT = 0.5     # a straight piece more than this off both axes is a kink: its ends do not line up
OVERLAP = 12    # two boxes facing each other with at least this much in common can be joined by a straight edge
ARROW_GAP = 24  # an edge's line may stop this far short of its box (the arrowhead or a start marker fills the gap)
INK = 40        # alpha above which a pixel of a rendered label is text (or its background)
SHOW = 8
CROSS_PAIRS = 3   # crossing pairs named on the crossings line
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


def _route_points(d):
    """An edge's route as (points, straight): a curve or arc (a line jump, a rounded corner) keeps only its end point, so a
    hop reads as the straight piece it bridges; straight[i] tells whether segment i was drawn as a line (M, L, H, V) and not
    as such a chord. Consecutive repeated points are dropped."""
    pts, straight, cur = [], [], None
    for cmd, args in re.findall(r"([MLQCTSAHVZmlqctsahvz])([^MLQCTSAHVZmlqctsahvz]*)", d):
        nums = [float(n) for n in NUM.findall(args)]
        cmd = cmd.upper()                                   # draw.io writes absolute commands; read any as absolute, as _points does
        size = {"M": 2, "L": 2, "Q": 4, "C": 6, "T": 2, "S": 4, "A": 7, "H": 1, "V": 1}.get(cmd)
        if not size:
            continue
        for i in range(0, len(nums) - size + 1, size):
            group = nums[i:i + size]
            if cmd == "H":
                p = (group[0], cur[1] if cur else 0.0)
            elif cmd == "V":
                p = (cur[0] if cur else 0.0, group[0])
            else:
                p = (group[-2], group[-1])
            if pts and p == pts[-1]:
                continue
            if pts:
                straight.append(cmd in "MLHV")
            pts.append(p)
            cur = p
    return pts, straight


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
        cells.setdefault(cid, {"shape": None, "label": None, "route": [], "straight": []})
    if cid is not None:
        cell = cells[cid]
        if kind == "image" and in_switch and cell["label"] is None:
            cell["label"] = _label_box(image=el)
        elif kind in ("rect", "ellipse", "path") and not in_switch:
            box = _box_of(el)
            if box:
                cell["shape"] = _union(cell["shape"], box)
            if kind == "path" and el.get("fill") == "none" and not cell["route"]:
                cell["route"], cell["straight"] = _route_points(el.get("d", ""))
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


def _length(a, b):
    return ((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) ** 0.5


def _merged(route):
    """The route without repeated points and without points in the middle of a straight run: its corners only. A point
    less than SLANT off the line before it is on that line (a kink that small cannot be seen; a bigger one is a step)."""
    out = []
    for p in route:
        if out and p == out[-1]:
            continue
        if len(out) >= 2:
            (ax, ay), (bx, by) = out[-2], out[-1]
            if abs((bx - ax) * (p[1] - ay) - (by - ay) * (p[0] - ax)) <= SLANT * _length(out[-2], out[-1]):
                out[-1] = p
                continue
        out.append(p)
    return out


def _to_borders(route, a, b):
    """The route with its first and last point moved along their piece onto the border of box a and box b, when the line
    stops at most ARROW_GAP short of it: the gap an arrowhead or a start marker fills is part of the end piece."""
    def reach(prev, end, box):
        x, y, w, h = box
        dx, dy = end[0] - prev[0], end[1] - prev[1]
        if dx and dy:
            return end
        gap = (y - end[1] if dy > 0 else end[1] - (y + h) if dy < 0 else x - end[0] if dx > 0 else end[0] - (x + w))
        if not 0 < gap <= ARROW_GAP:
            return end
        return (end[0] + (gap if dx > 0 else -gap if dx < 0 else 0), end[1] + (gap if dy > 0 else -gap if dy < 0 else 0))
    if len(route) < 2:
        return route
    return [reach(route[1], route[0], a)] + route[1:-1] + [reach(route[-2], route[-1], b)]


def _step(route, straight):
    """'source', 'target' or None: the end near which the route makes a small step (a short piece between two bends, a hook
    at an end, or a straight piece a pixel or so off both axes)."""
    m = _merged(route)
    pieces = [_length(m[i], m[i + 1]) for i in range(len(m) - 1)]
    if len(m) >= 3 and pieces[0] < STEP_END:
        return "source"
    if len(m) >= 3 and pieces[-1] < STEP_END:
        return "target"
    done, half = 0.0, sum(pieces) / 2
    for i, piece in enumerate(pieces):
        if 0 < i < len(pieces) - 1 and piece < STEP_MID:
            return "source" if done + piece / 2 <= half else "target"
        done += piece
    raw = [_length(route[i], route[i + 1]) for i in range(len(route) - 1)]
    done, half = 0.0, sum(raw) / 2
    for i, piece in enumerate(raw):
        (x1, y1), (x2, y2) = route[i], route[i + 1]
        if straight[i] and abs(x2 - x1) > SLANT and abs(y2 - y1) > SLANT:
            return "source" if done + piece / 2 <= half else "target"
        done += piece
    return None


def _candidates(a, b, a_exact=True, b_exact=True):
    """Routes with no or one bend from box a to box b, as (route, exit, entry) with exit and entry as fractions of the boxes:
    a straight one where the boxes face each other with OVERLAP in common, else the two one-bend routes between their side
    centres (across first, then down first). An end that is not exact (a diamond, an ellipse: draw.io moves an anchor off
    the centre onto the outline) takes a straight route only through its centre. Boxes that overlap, nest or are flat have
    none."""
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    if min(aw, ah, bw, bh) <= 0:
        return []
    below, above, right, left = by >= ay + ah, by + bh <= ay, bx >= ax + aw, bx + bw <= ax
    x_lo, x_hi, y_lo, y_hi = max(ax, bx), min(ax + aw, bx + bw), max(ay, by), min(ay + ah, by + bh)

    def through(lo, hi, centres):
        """Where a straight route runs in the overlap lo..hi: its middle, or the one centre every inexact end needs."""
        need = {round(c, 1) for c in centres}
        if not need:
            return (lo + hi) / 2
        c = need.pop()
        return c if not need and lo <= c <= hi else None
    routes = []
    if (below or above) and x_hi - x_lo >= OVERLAP:
        x = through(x_lo, x_hi, [ax + aw / 2] * (not a_exact) + [bx + bw / 2] * (not b_exact))
        if x is not None:
            routes.append([(x, ay + ah if below else ay), (x, by if below else by + bh)])
    elif (right or left) and y_hi - y_lo >= OVERLAP:
        y = through(y_lo, y_hi, [ay + ah / 2] * (not a_exact) + [by + bh / 2] * (not b_exact))
        if y is not None:
            routes.append([(ax + aw if right else ax, y), (bx if right else bx + bw, y)])
    elif (below or above) and (right or left):
        acx, acy, bcx, bcy = ax + aw / 2, ay + ah / 2, bx + bw / 2, by + bh / 2
        routes.append([(ax + aw if right else ax, acy), (bcx, acy), (bcx, by if below else by + bh)])
        routes.append([(acx, ay + ah if below else ay), (acx, bcy), (bx if right else bx + bw, bcy)])

    def frac(box, p):
        return (round((p[0] - box[0]) / box[2], 3), round((p[1] - box[1]) / box[3], 3))
    return [(r, frac(a, r[0]), frac(b, r[-1])) for r in routes]


# -- measuring -------------------------------------------------------------------------------------------------------
def _related(ends, up, down):
    """The ends of an edge with their containers and their contents: shapes the edge may touch or cross."""
    related = set(ends)
    for end in ends:
        related |= up.get(end, set()) | down.get(end, set())
    return related


def _own(eid, ends, down, through=()):
    """Labels an edge may cross: its own, its ends', and those of the shapes it already runs through (reported once)."""
    own = set(ends) | down.get(eid, set()) | {eid} | set(through)
    return own | {k for v in set(ends) | set(through) for k in down.get(v, set())}


def _routed(cell, model, svg):
    """Is the edge one whose route the step and route checks judge: orthogonal with square corners, between two different
    shapes that were drawn? Sequence messages, self loops and rounded or curved edges are not."""
    style, ends = cell["style"], (cell["source"], cell["target"])
    return (style_value(style, "edgeStyle") == "orthogonalEdgeStyle" and style_value(style, "rounded") != "1"
            and style_value(style, "curved") != "1" and ends[0] != ends[1]
            and all(e in model and model[e]["vertex"] and (svg.get(e) or {}).get("shape") for e in ends))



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


def _better(e, edges, segs, svg, shapes, labels, up, down, suggested, exact):
    """(edge id, fewer bends, fewer crossings, exit, entry, pieces) of the first free route with no or one bend that has
    fewer bends or fewer crossings than the drawn one and no more of either, or None. Free: it makes no small step and runs
    through no other shape and no text, and along no other edge (one between the same two boxes too). Other edges count as
    they will run: an edge with a suggestion already made (`suggested`, its pieces) by that route. `exact`: the shapes an
    anchor off the centre sits exactly on."""
    eid, ends = e["id"], {e["source"], e["target"]}
    bends = len(_merged(svg[eid]["route"])) - 2
    if bends < 1:
        return None
    related, own = _related(ends, up, down), _own(eid, ends, down)
    others = [suggested.get(o["id"], segs[o["id"]]) for o in edges if o["id"] != eid]

    def crossings(pieces):
        return sum(_cross(s, t) for other in others for s in pieces for t in other)
    now = crossings(segs[eid])
    for route, exit_, entry in _candidates(svg[e["source"]]["shape"], svg[e["target"]]["shape"],
                                           e["source"] in exact, e["target"] in exact):
        pieces = _segments(route)
        if (_step(route, [True] * (len(route) - 1))
                or any(_hits(s, box) for v, box in shapes.items() if v not in related for s in pieces)
                or any(_hits(s, box) for c, box in labels.items() if c not in own for s in pieces)
                or any(_shared(s, t) for s in pieces for other in others for t in other)):
            continue
        fewer_bends, fewer_crossings = bends - (len(route) - 2), now - crossings(pieces)
        if fewer_bends >= 0 and fewer_crossings >= 0 and fewer_bends + fewer_crossings > 0:
            return (eid, fewer_bends, fewer_crossings, exit_, entry, pieces)
    return None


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
    out = {k: [] for k in ("through", "on_label", "label_on_shape", "label_overlap", "overflow", "shared", "steps", "better")}

    for e in edges:
        eid, ends = e["id"], {e["source"], e["target"]} - {None}
        related = _related(ends, up, down)
        hit = [v for v, box in shapes.items() if v not in related and any(_hits(s, box) for s in segs[eid])]
        out["through"] += [(eid, v) for v in hit]
        own = _own(eid, ends, down, hit)                     # the rows of a box it ends at or already runs through
        out["on_label"] += [(eid, c) for c, box in labels.items() if c not in own and any(_hits(s, box) for s in segs[eid])]

    for e in edges:                                          # small steps, hooks and kinks, named by the end they are near
        if _routed(e, model, svg):                           # (end pieces measured to the border, arrowhead gap included)
            route = _to_borders(svg[e["id"]]["route"], svg[e["source"]]["shape"], svg[e["target"]]["shape"])
            end = _step(route, svg[e["id"]]["straight"])
            if end:
                out["steps"].append((e["id"], e[end]))
    stepped, suggested = {eid for eid, _ in out["steps"]}, {}
    exact = {cid for cid, c in model.items() if c["vertex"] and rect_perimeter(c["style"])}
    for e in edges:                                          # a free route with fewer bends or crossings, with its exit and entry
        b = (e["id"] not in stepped and _routed(e, model, svg)
             and _better(e, edges, segs, svg, shapes, labels, up, down, suggested, exact))
        if b:
            out["better"].append(b[:5])
            suggested[e["id"]] = b[5]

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

    crossings, out["crossing_pairs"] = 0, []
    for i, a in enumerate(edges):
        for b in edges[i + 1:]:
            pairs = [(s, t) for s in segs[a["id"]] for t in segs[b["id"]]]
            meets = sum(_cross(s, t) for s, t in pairs)
            crossings += meets
            if meets:
                out["crossing_pairs"].append((a["id"], b["id"]))
            if not ({a["source"], a["target"]} & {b["source"], b["target"]} - {None}) and any(_shared(s, t) for s, t in pairs):
                out["shared"].append((a["id"], b["id"]))

    size = _size(svg_text)
    area = sum(svg[v]["shape"][2] * svg[v]["shape"][3] for v in shapes)
    out.update(crossings=crossings, size=size, fill=area / max(size[0] * size[1], 1),
               labels=bool(labels) or not any(plain(c["value"]) for c in cells))   # False: draw.io wrote no label images
    return out


# -- reporting -------------------------------------------------------------------------------------------------------
def _fewer(n, word):
    return f"{n} fewer {word}{'s' * (n > 1)}" if n else ""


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
             + [f"{name(a)} and {name(b)} run on top of each other: move one of them apart" for a, b in result["shared"]]
             + [f"{name(e)} makes a small step near {name(v)}: line its ends up (same x or y) or give it room"
                for e, v in result.get("steps", [])]
             + [f"{name(e)} could run with {' and '.join(p for p in (_fewer(nb, 'bend'), _fewer(nc, 'crossing')) if p)}: "
                f"exit=({ex[0]:g}, {ex[1]:g}), entry=({en[0]:g}, {en[1]:g})" for e, nb, nc, ex, en in result.get("better", [])])
    summary = f"{result['crossings']} crossings, shapes cover {result['fill']:.0%}"
    head = f"layout: clean ({summary})" if not lines else f"layout: {len(lines)} problem{'s' * (len(lines) > 1)} ({summary})"
    if not result.get("labels", True):
        head = head.replace("layout: clean", "layout: no problems with shapes and edges") + "; labels NOT MEASURED: draw.io wrote no label images"
    shown = lines if len(lines) <= SHOW else lines[:SHOW - 1] + [f"... +{len(lines) - SHOW + 1} more"]
    pairs = result.get("crossing_pairs", [])
    if pairs:                                                # which edges cross: not a problem by itself, so not counted
        more = f" (+{len(pairs) - CROSS_PAIRS} more)" if len(pairs) > CROSS_PAIRS else ""
        shown.append("crossings: " + "; ".join(f"{name(a)} with {name(b)}" for a, b in pairs[:CROSS_PAIRS]) + more)
    return [head] + [f"  {line}" for line in shown]
