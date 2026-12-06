---
name: code-to-diagram
description: Turn code into a diagram - an editable draw.io file (.drawio) plus a PNG. Use whenever the user wants to visualize code or a system - class, ER, state, sequence diagrams, flowcharts, call graphs, import/dependency graphs, architecture overviews - or says "diagram this", "draw a flowchart of...", "show me how X works visually", or mentions draw.io/drawio, even without saying draw.io. Also use to update, redo or extend an existing diagram of a codebase.
---

# Code to Diagram

You lay the diagram out yourself, in a short Python build script. One command turns it into an editable `.drawio` (plain XML, edges glued to their shapes, real containers), checks it and renders a verified PNG. Deciding where everything goes is your job: the main path down the middle, outcomes beside the checks that send them, groups where they belong. That is what makes a diagram read well. Never write the XML by hand; the helper escapes labels and glues edges.

`SKILL_DIR` = the "Base directory for this skill" shown when this skill loaded. Run the scripts by that absolute path (`python` or `python3`, 3.9+); the project may have its own, different `scripts/`.

## Workflow

1. **Scope.** Take the diagram type and the code from the request; ask only if either is truly unclear (unattended: pick the likeliest reading and state it at the end). No type named? Pick it by the question: one request or call followed across components or files ("what happens from X to Y") is a **sequence** diagram, its failures in `alt` frames; every outcome of one function or endpoint is a **check chain**; named states are a **state machine**; what imports or calls what is a **layered graph**; types or tables are **class/ER**. Draw the smallest slice that answers the question. What the request names (error paths, all inputs, every outcome) is part of the question and is never cut for size.
   **Checklist:** before gathering facts, list what the request asks the diagram to show, each with the `file:line` where the code does it. An item with no `file:line` is not drawn. Past about 25 shapes, group, drop leaves or split the diagram.
2. **Gather facts cheaply.** Grep and read only what the diagram will claim (signatures, branches, schema, call order). Imports are scanned, not read: `python "$SKILL_DIR/scripts/c2d.py" deps <dir-or-file>... [--entry main.js --reach 1] [--exclude test]` prints every JS/TS/Python file with the files it really imports (`path -> imported, imported`), after a header naming the hubs (imported by 4 or more) and the leaves. Draw them with the import-graph pattern in `references/patterns.md`; never retype imports from memory.
3. **Plan the layout in a few lines** before writing code: the reading direction, the main path and where it runs, the groups, where outcomes, returns and side branches go. Start from the closest pattern in `references/patterns.md`.
4. **Write the build script** `diagrams/<slug>/<slug>.py` (kebab-case slug, under the working directory); see below and `references/example.py`.
5. **Build:** `python "$SKILL_DIR/scripts/c2d.py" build diagrams/<slug>/<slug>.py`, then fix what the report lists.
6. **Look.** Read the PNG named on the `png:` line (only when it says verified complete). Judge what a script cannot: does the layout tell the story, is the main path obvious, is anything cramped, overlapping or far apart? Fix it in the script and rebuild. **At most 3 builds in total**; then report what is still open.
7. **Tick off the checklist:** each item is drawn or deliberately left out; name the left-out ones and why.
8. **Report** briefly: the `.drawio`, `.png` and `.py` paths, what the diagram shows, what you left out, assumptions, open layout issues.

## The build script

```python
# src: cli/export.py cli/storage.py
from drawio_lib import Diagram, Html

d = Diagram()
d.title("export <file>: every outcome", 40, 16)
check = d.box("check", "file exists?", 100, 60, 200, 90, "diamond", "yellow")
missing = d.box("missing", "exit 2: file not found", 360, 80, 200, 50, "rect", "red")
d.edge(check, missing, "no", exit=(1, 0.5), entry=(0, 0.5))
```

- The first line, `# src:`, names the files or directories the labels come from (quote paths with spaces). A relative path is looked up from the working directory, then from the script's folder and its parents, so a rebuild started elsewhere still finds the repo's files.
- Assign the diagram to `d` and do not call `d.save()`: the build writes `<slug>.drawio` and `<slug>.png` next to the script.
- Coordinates are yours: absolute pixels, y grows downward. Children of a container take `parent=<container id>` and coordinates relative to it, so they move with it in draw.io. Edges stay absolute.
- Labels are plain text: `\n` breaks a line, `<` shows as it is. For markup use `Html("<b>x</b><br>y")`.
- Ids: short and unique (letters, digits, `-`, `_`).

## Helper reference (`drawio_lib`)

- `d.box(id, label, x, y, w=160, h=60, shape="rounded", color="blue", parent="1", font=12, style="")`. Shapes: `rounded rect stadium ellipse diamond cylinder cloud note para text start end fork`. Colours: `blue green red yellow purple gray white`.
- `d.container(id, title, x, y, w, h, color="gray", parent="1", header=30)`: a titled group (swimlane).
- `d.group(id, x, y, w, h, parent="1")`: an invisible group.
- `d.class_box(id, title, members, x, y, w=200, methods=(), stereotype="", color="blue", parent="1")`: a class, interface or table. Its height follows from its rows.
- `d.legend(x, y, entries, w=240)`: entries are `(label, fill, stroke)`, or `(label, None, None, edge_style)` for an arrow style. Returns its height.
- `d.title(text, x, y)`: the heading.
- Sequence diagrams: `d.lifeline(id, label, x, y, height, w=140, actor=False)` draws a participant: its header box (`<id>-hd`) and its dashed lifeline (`id`, centred under the header from y + 50 down), grouped so they move together. `d.message(src, tgt, y, label="", kind="call", id=None)` draws a horizontal message at the absolute height `y` between two lifelines; kinds `call return cross`; `src == tgt` draws a self call. A message that passes other lifelines has its label in the first gap after the sender. `d.frame(id, kind, x, y, w, h, condition="", elses=())` draws an `alt`/`opt`/`loop` fragment with `[condition]` beside its tab; `elses` holds `(y, text)` per else branch.
- `d.edge(src, tgt, label="", kind="flow", extra="", exit=None, entry=None, points=None, src_label="", tgt_label="", er=(), label_x=None, label_dx=0)`. Kinds: `flow plain inherit realize compose aggregate assoc depend er`. `extra="dashed=1;"` draws it dashed. `exit` and `entry` are `(fx, fy)` fractions of the shape's box, and `points` are absolute waypoints. `label_x` places the label along the edge (-1 at the source, 1 at the target) and `label_dx` shifts it sideways in px. `src_label` and `tgt_label` hold multiplicities.
- `text_width(text)`: the pixels a label needs at font 12. `PALETTE[colour]` gives `(fill, stroke)` for legend entries.

## Reading the build report

- `BUILD ERROR in <script>: ... (line N)`: the script raised, did not parse, set no `d`, or an edge names a missing id. Nothing was written; fix it and rebuild.
- `built ... [N shapes, M edges; WxH px, ratio]`.
- `structure: ok` or `FAIL`, followed by messages. `E` codes are errors to fix. `W5`: a shape lies inside a container that is not its parent, so give it `parent=`. `W3`: shapes closer than 20 px.
- `shape:` the picture is a long strip; fitted to a screen its text becomes too small. Follow its advice.
- `names:` code-like names in the labels (every word of a class or table box) that do not occur in the `# src:` files: misspelled or invented. Fix the label, or add the file that defines it to `# src:`. `NOT CHECKED`: no `# src:` path exists.
- `imports:` solid arrows between shapes that name source files, checked against the files' real imports (either direction). Fix the arrow, or draw a relation that is not an import dashed.
- `layout:` defects measured on the picture draw.io drew, each naming the shapes, edges and labels involved (an edge without a label as `"A" -> "B"`). `clean` means none.
  - `X runs through Y`: an edge crosses a shape it does not connect. Move the shape, or give the edge `points` round it.
  - `X runs through the text of Y`: an edge crosses a label or a container title. Move the edge, or the label (`label_x`, `label_dx`); keep a spine clear of the container titles it passes.
  - `label of X lies on Y`: move that label along or beside its edge, or make room.
  - `text of X does not fit its box`: it spills out, or a class row is cut off at the right edge. Make the box bigger (`w=`) or the text shorter.
  - `X and Y run on top of each other`: two edges share a line; move one apart.
  - `X makes a small step near Y`: a jog, a hook just before the arrowhead, or a line a pixel off straight. Line the edge's ends up (same x for a vertical edge, same y for a horizontal one) or give it room.
  - `X could run with N fewer bends (crossings): exit=(..), entry=(..)`: a free straight or one-bend route exists. Use those values and drop the edge's `points`.
  - `crossings: X with Y; ...`: the edges that cross; draw.io draws a jump at each. Not a problem by itself: remove the ones a move or a reroute avoids.
  - `NOT MEASURED`: draw.io is missing or failed, or its SVG could not be read; judge the layout from the PNG alone. `labels NOT MEASURED`: shapes and edges were measured, labels were not; check the labels in the PNG.
- `png: <path> (WxH, verified complete)`: read this file, never an older one. `png: NOT CREATED - ...`: no PNG exists, so do not read one. The `.drawio` is complete; say so in the report.

## Choices that make it read well

- A title that says what the diagram answers.
- At most 3 fill colours, each meaning one thing, explained in a legend. Start and end shapes can stay white.
- Labels of about 30 characters at most, names exactly as in the code; detail goes into class rows or a note, not into long labels.
- A solid arrow between two file shapes means "imports". Draw calls, data flow and other relations dashed.
- Flowcharts: one terminator per distinct outcome; label every decision edge (`yes`/`no`, or the condition).
- Size each box to its label (about 7 px per character and 17 px per line at font 12), keep 40 px or more between shapes, and put linked shapes on one centre line so their edges run straight; where they cannot, one bend (`exit` on one side, `entry` on the side facing it). On an edge with `exit` and `entry`, ends up to 10 px out of line are lined up for you (on a diamond or an ellipse only at the centre of a side), and every crossing gets a line jump.
- Aim for roughly the proportions of a screen. A long chain reads better turned, or split by phase into containers.

## Updating

- The folder has a `<slug>.py`: read it first (a build script is Python and runs when it is built, so treat one you did not write like any other code), then edit it and rebuild. The previous `.drawio` and `.png` are copied to `history/` when the user changed them in draw.io, when they are from an earlier session, or with `--archive`.
- Only a `.drawio` exists (hand-made, or from 1.x of this skill, whose `.mmd` specs are no longer built): `python "$SKILL_DIR/scripts/c2d.py" digest <file.drawio>` lists what it shows. Write a build script from that and the code, and rebuild. Tell the user that their manual layout does not carry over (the old file stays in `history/`).
- The user hand-edited the `.drawio` and wants only a small change: edit the XML in place (`references/xml.md`), check it with `c2d.py check <file>` and re-render with `c2d.py png <file>`.
