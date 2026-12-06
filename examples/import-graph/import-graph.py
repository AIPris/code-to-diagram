# src: skills/code-to-diagram/scripts
# What c2d.py imports, from `c2d.py deps skills/code-to-diagram/scripts --exclude selftest` (the layered pattern).
from drawio_lib import PALETTE, Diagram

d = Diagram()
W, H, PITCH = 150, 40, 190            # module boxes and the distance between their centres

d.title("What c2d.py imports (selftest.py left out)", 40, 16)
d.box("c2d", "c2d.py", 40 + 970 / 2 - W / 2, 80, W, 44, "rounded", "purple")

# c2d.py imports all eight modules: one arrow to the container instead of eight.
# Upper row: imported only by c2d.py. Lower row: also imported by a module above it, which it sits under, so arrows run down.
mods = d.container("mods", "imported by c2d.py", 40, 200, 970, 240)
for col, (nid, label) in ((0, ("facts", "facts.py")), (2, ("svg", "layout_svg.py")), (3, ("model", "drawio_model.py")),
                          (4, ("render", "render.py"))):
    d.box(nid, label, 30 + PITCH * col, 50, W, H, "rect", "blue", parent=mods)
for col, (nid, label) in ((0, ("deps", "deps.py")), (1, ("digest", "digest_drawio.py")), (2, ("lib", "drawio_lib.py")),
                          (3, ("valid", "validate_drawio.py"))):
    d.box(nid, label, 30 + PITCH * col, 170, W, H, "rect", "gray", parent=mods)

d.edge("c2d", mods, "imports all 8", exit=(0.5, 1), entry=(0.5, 0))
DOWN = dict(exit=(0.5, 1), entry=(0.5, 0))
d.edge("facts", "deps", **DOWN)
d.edge("svg", "lib", **DOWN)
d.edge("model", "valid", **DOWN)
d.edge("svg", "digest", exit=(0, 0.5), entry=(0.5, 0))     # one bend each where a straight line cannot reach
d.edge("svg", "valid", exit=(0.8, 1), entry=(0.2, 0))
d.edge("render", "valid", exit=(0.5, 1), entry=(1, 0.5))

d.legend(770, 40, [("entry: the command", *PALETTE["purple"]), ("imports other modules", *PALETTE["blue"]),
                   ("imports none of them", *PALETTE["gray"]), ("imports", None, None, "endArrow=classic;")], w=240)
