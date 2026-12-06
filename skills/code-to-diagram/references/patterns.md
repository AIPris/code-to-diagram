# Layout patterns

Starting points, not rules. Pick the one closest to what the diagram has to show, then place every shape yourself. `references/example.py` is a complete build script for the first one.

## Check chain (validation, request handling, every outcome of a call)

When: a sequence of checks where each one can end the run.

```
 (start)
    |
 [step] ----------------------------- 
    |                                 
 <check 1> --no--> [outcome 1]        one row per check: the outcome
    | yes                             sits beside the check that sends it
 <check 2> --no--> [outcome 2]
    | yes
 [last step] --fails--> [500]
    |
 (success)
```

- All checks and steps on one vertical spine with the same centre x; the spine runs straight down.
- Every way out of a check in a second column, its centre y equal to the check's, so each exit is one short horizontal arrow (`exit=(1, 0.5), entry=(0, 0.5)`).
- Stages (middleware, handler, transaction) as containers that span both columns, stacked top to bottom. A container's title is centred, so in a container that spans both columns the spine passes left of the title text; in a narrow one it runs straight through it.

## State machine

When: named states and the events that move between them.

```
          (●)
           |
        [IDLE] <-----------------+
           |                     |
      [CONNECTING]               | close()
           |                     |
        [OPEN] <---------+       |
           |             | ok    |
           |------> [RETRYING]   |
           |                     |
      [CLOSING] -----------------+
        |      |
   [CLOSED]  [FAILED]          terminal or end states share one row
```

- The main path down the middle, in the order a user meets the states.
- Side states (retrying, error) to the right of the state they leave from, on its row.
- Returns run up a lane at the far left or right, outside every shape. Give them `points` so they do not cut through the spine.
- States that belong together (end states, sub-states) go in a container. An edge to the container means "from any state in it".

## Sequence (who calls whom, in order)

When: messages between a few participants over time, or one request followed from component to component ("what happens from X to Y"), with where it can fail.

```
 [Client]     [API]       [DB]
    |           |           |
    |--POST---->|           |
    |           |--query--->|
    |           |<--rows----|
    |<--201-----|           |
  +-alt [error]-------------+
  | |<--500-----|           |
  +-------------------------+
```

- Participants left to right in the order of the first call: most arrows then point right. One `d.lifeline` each, all with the same `y` and `height`, centres 200 to 260 px apart (more where a label is long).
- One `d.message` per row, rows 40 to 50 px apart, the first about 40 px below the headers; a self call takes an extra 20 px.
- Fragments (`d.frame`: `alt`, `opt`, `loop`) frame exactly the rows they cover, 20 px above the first and below the last, and span only the participants involved. An else line goes halfway between the last row of one branch and the first of the next.
- Failures: an `alt` frame with the error reply in its else branch, one branch per distinct way out.
- Ten or more participants, or 30 or more messages: split the diagram by phase.

## Layered architecture and import graph

When: modules or services and what depends on what. For imports, take the edges from `c2d.py deps`, never from memory.

```
 +-- entry ---------------------+
 |  [main.js]                   |
 +------------------------------+
        |           |
 +-- features ------+-----------+
 | [api.js]   [ui.js]     ...   |
 +------------------------------+
        |           |
 +-- core ----------------------+
 | [store.js]  [util.js] (hub)  |
 +------------------------------+
```

- Layers by dependency depth: what imports sits above what it imports, so arrows point down.
- One container per directory or subsystem; inside it, shapes in one row (or a grid of rows).
- A hub (imported by many) sits centred under its importers to keep its edges short. When nearly everything imports it, say so in a note instead of drawing every edge.
- An entry file that imports almost everything gets one arrow to the container it imports, not one arrow per file.

## Class and ER

When: types or tables with fields and the relations between them.

```
 [Order]------*[OrderLine]*------1[Product]
    |*
    |1
 [Customer]
```

- A grid: the central type in the middle and related ones next to it, so every relation is a short straight line.
- Inheritance vertical (parent above child); associations and foreign keys horizontal where possible.
- `class_box` computes the height from its rows. Leave 60 px or more between boxes for multiplicity labels.

## Sizing

- Text at font 12: about 7 px per character and 17 px per line. Size each box to its label (`text_width` in `drawio_lib`), with 16 px or more to spare.
- At least 40 px between shapes, 60 px or more where an edge with a label runs between them.
- Linked shapes share a centre line, so their edge is straight; on an edge with `exit` and `entry` the helper lines up ends up to 10 px apart (on a diamond or an ellipse only at the centre of a side), more than that puts a step in the edge.
- Side branches: set `exit` and `entry` on the edge. Give a return edge that must clear other shapes `points`.
- Inside a container, children use coordinates relative to the container; edges stay absolute.
- Leave no large empty areas. Put the legend in a corner the layout leaves free.
