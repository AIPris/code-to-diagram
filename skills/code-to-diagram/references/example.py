# src: scripts/c2d.py
# Worked example: the "check chain" pattern (references/patterns.md). Build it with
#   python "$SKILL_DIR/scripts/c2d.py" build diagrams/<slug>/<slug>.py
from drawio_lib import Diagram

d = Diagram()

# Layout decisions: one spine of steps and checks (centre x = 200), every way out of a check in a second
# column to its right, at the same height as the check (centre y equal), so each "no" arrow is one straight line.
SPINE, W = 100, 200          # spine boxes: x and width; their centre is x = 200
OUT = 340                     # outcome column, x inside the container (absolute 400)

d.title("What c2d.py build does with a build script", 40, 16)
start = d.box("start", "c2d.py build <slug>.py", SPINE, 60, W, 40, "stadium", "white")

# The container is a real one: children use coordinates relative to it, so they move with it in draw.io.
c = d.container("build", "build_script() in c2d.py", 60, 140, 580, 620)
run = d.box("run", "run_script(): run the script", 40, 50, W, 60, parent=c)
ran = d.box("ran", "script ran and set d?", 40, 140, W, 100, "diamond", "yellow", parent=c)
err1 = d.box("err1", "BUILD ERROR, exit 1\n(old files untouched)", OUT, 165, 220, 50, "rect", "red", parent=c)
glued = d.box("glued", "d.xml(): every edge glued?", 40, 280, W, 100, "diamond", "yellow", parent=c)
err2 = d.box("err2", "BUILD ERROR, exit 1\n(edge to a missing id)", OUT, 305, 220, 50, "rect", "red", parent=c)
keep = d.box("keep", "archive(): keep a hand-edited\n.drawio in history/", 40, 420, W, 60, parent=c)
save = d.box("save", "save <slug>.drawio,\nvalidate() its structure", 40, 520, W, 60, parent=c)

png = d.box("png", "render.render():\nverified PNG", SPINE, 800, W, 60)
end = d.box("end", "report: built, structure,\npng lines", SPINE, 900, W, 50, "stadium", "white")

DOWN, RIGHT = dict(exit=(0.5, 1), entry=(0.5, 0)), dict(exit=(1, 0.5), entry=(0, 0.5))
d.edge(start, run, **DOWN)
d.edge(run, ran, **DOWN)
d.edge(ran, glued, "yes", **DOWN)
d.edge(ran, err1, "no", **RIGHT)
d.edge(glued, keep, "yes", **DOWN)
d.edge(glued, err2, "no", **RIGHT)
d.edge(keep, save, **DOWN)
d.edge(save, png, **DOWN)
d.edge(png, end, **DOWN)

# Three fills, each meaning one thing; the legend sits in the empty corner beside the last steps.
d.legend(420, 800, [("step", "#dae8fc", "#6c8ebf"), ("check", "#fff2cc", "#d6b656"), ("ends the build", "#f8cecc", "#b85450")], w=220)
