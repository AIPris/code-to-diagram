# src: skills/code-to-diagram/scripts
# What `c2d.py build <slug>.py` does, as a sequence diagram (the sequence pattern, drawn with the lifeline helpers).
from drawio_lib import Diagram

d = Diagram()
PITCH, TOP, ROW = 180, 60, 42          # lifeline centres, top of the headers, one message per row
parts = [("agent", "Agent"), ("c2d", "c2d.py"), ("script", "<slug>.py\n(the build script)"), ("valid", "validate_drawio.py"),
         ("facts", "facts.py"), ("render", "render.py\n(draw.io)"), ("svg", "layout_svg.py")]
first = TOP + 90                        # the first message, 40 px below the headers
ys = [first + ROW * k for k in range(3)]                          # build, run, d
err = ys[-1] + 70                                                 # the error branch: frame top 22 px above it
ok = [err + 70 + ROW * k for k in range(12)]                      # the success branch, after the else line
height = ok[-1] + 40 - TOP

d.title("What c2d.py build does with a build script", 40, 16)
for i, (pid, label) in enumerate(parts):
    d.lifeline(pid, label, 40 + PITCH * i, TOP, height, w=150, actor=pid == "agent")

d.message("agent", "c2d", ys[0], "build <slug>.py")
d.message("c2d", "script", ys[1], "run it (runpy)")
d.message("script", "c2d", ys[2], "d = Diagram()", kind="return")
d.message("c2d", "agent", err, "BUILD ERROR (line N)", kind="return")
d.message("c2d", "c2d", ok[0], "save <slug>.drawio")
d.message("c2d", "valid", ok[1] + 6, "validate(drawio)")
d.message("valid", "c2d", ok[2] + 6, "structure: errors, warnings", kind="return")
d.message("c2d", "facts", ok[3] + 6, "check(), check_edges()")
d.message("facts", "c2d", ok[4] + 6, "names:, imports:", kind="return")
d.message("c2d", "render", ok[5] + 6, "render_svg()")
d.message("render", "c2d", ok[6] + 6, "SVG with cell ids", kind="return")
d.message("c2d", "svg", ok[7] + 6, "measure(drawio, svg)")
d.message("svg", "c2d", ok[8] + 6, "layout: defects by cell", kind="return")
d.message("c2d", "render", ok[9] + 6, "render(): PNG")
d.message("c2d", "agent", ok[10] + 6, "report and paths", kind="return")
d.frame("alt", "alt", 20, err - 40, PITCH * 6 + 190, ok[10] + 30 - (err - 40), condition="script raised, or an edge names a missing id",
        elses=[((err + ok[0]) / 2 - 10, "d built: nothing is written before this")])
