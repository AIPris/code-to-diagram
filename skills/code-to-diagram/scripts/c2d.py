#!/usr/bin/env python3
"""code-to-diagram: a build script the model writes -> editable .drawio + verified PNG, measured and checked, in one command.

    python c2d.py build diagrams/<slug>/<slug>.py [--no-png] [--archive] [--scale N]
    python c2d.py deps  <dir-or-file>... [--entry F] [--reach N] [--exclude S] ...   (prints the imports, one line per file)
    python c2d.py check <file.drawio>        validate a hand-edited .drawio
    python c2d.py digest <file.drawio>       list what an existing diagram shows (to write its build script)
    python c2d.py png   <file.drawio> [out.png]

`build` runs the script (it sets `d = Diagram()` from drawio_lib), writes <slug>.drawio and <slug>.png next to it and
prints a short report: a BUILD ERROR when the script fails (nothing is written); otherwise size, structure, names not
found in the `# src:` files, import arrows with no import behind them, layout defects measured on draw.io's SVG export,
and the verified PNG path. Re-running it after editing the script is the update loop. The previous version of a diagram
is copied to history/ before it is replaced when it differs from the new one and either was changed since build wrote
it (a hash stamp inside the file no longer matches: the user edited it in draw.io), is more than 30 minutes old (an
earlier session), or --archive was given.
"""
import os
import re
import runpy
import shutil
import sys
import tempfile
import time
import traceback

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import drawio_model  # noqa: E402
import facts  # noqa: E402
import layout_svg  # noqa: E402
import render  # noqa: E402
from drawio_lib import Diagram, untouched  # noqa: E402
from validate_drawio import ET, abs_bbox, parse_cells, validate  # noqa: E402

STALE_SECONDS = 30 * 60
SHOW = 6


def archive(base, new_xml, force):
    """Keep the previous version of a diagram so it can be compared later and hand edits are never lost."""
    old = base + ".drawio"
    if not os.path.exists(old):
        return ""
    current = open(old, encoding="utf-8").read()
    if current == new_xml:
        return ""
    # kept when someone changed the file since build wrote it (a stamp inside it no longer matches), when it is from an
    # earlier session, or when asked; a file straight from the previous build is simply replaced
    if not (force or not untouched(current) or time.time() - os.path.getmtime(old) >= STALE_SECONDS):
        return ""
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(os.path.getmtime(old)))
    hist = os.path.join(os.path.dirname(base), "history")
    os.makedirs(hist, exist_ok=True)
    name = os.path.basename(base)
    target, n = os.path.join(hist, f"{name}-{stamp}"), 1
    while os.path.exists(target + ".drawio"):         # never overwrite an earlier archive
        n += 1
        target = os.path.join(hist, f"{name}-{stamp}-{n}")
    for ext in (".drawio", ".png"):                   # the build script is already the new version by now
        if os.path.exists(base + ext):
            shutil.copy2(base + ext, target + ext)
    return target


def resolve_src(path, anchor):
    """A `# src:` path as given, else relative to the build script's folder or one of its parents (a diagram usually lives in
    <repo>/diagrams/<slug>/, so a later session started elsewhere still finds the repo's files)."""
    if os.path.exists(path):
        return path
    d = os.path.abspath(anchor)
    for _ in range(6):
        if os.path.exists(os.path.join(d, path)):
            return os.path.join(d, path)
        d = os.path.dirname(d)
    return path


def facts_lines(model, srcs):
    """The `names:` and `imports:` lines: names in the diagram looked up in the source files, solid arrows between files
    checked against their imports."""
    mark = "`# src:`"
    out = []
    res = facts.check(model, srcs)
    if res is None:
        out.append("names: NOT CHECKED - " + (f"none of the {mark} paths exist from {os.getcwd()}: {' '.join(srcs[:4])} (run build from the source repo's root, or use absolute paths)"
                                              if srcs else f"add a {mark[:-1]} path ...` line to check labels against the source"))
    else:
        checked, missing, n_files, absent, skipped = res
        if absent:
            out.append(f"names: note - {mark} paths not found, skipped: {' '.join(absent[:4])}")
        if skipped:
            out.append(f"names: note - {len(skipped)} files not read (binary or over the size limit): {' '.join(skipped[:4])}" + (" ..." if len(skipped) > 4 else ""))
        if missing:
            out.append(f"names: {len(missing)} of {checked} code names NOT FOUND in {n_files} source files (misspelled or invented?)")
            out += cap([f"  {tok}   (in {where})" for tok, where in missing], 10)
        else:
            out.append(f"names: all {checked} code names found in {n_files} source files")
    er = facts.check_edges(model, srcs)
    if er:
        checked, bad, unclear = er
        if bad:
            out.append(f"imports: {len(bad)} of {checked} solid arrows between source files have NO import behind them (either direction): "
                       + ", ".join(f"{a} -> {b}" for a, b in bad[:5]) + "; fix them, or draw other relations dashed")
        elif checked:
            out.append(f"imports: all {checked} solid arrows between source files match a real import")
        if unclear:
            out.append(f"imports: {unclear} solid arrows NOT CHECKED - a file name in them fits several source files; write its directory in the label (src/one/a.js)")
    return out


def cap(lines, n=SHOW):
    return lines[:n] + ([f"  ... +{len(lines) - n} more"] if len(lines) > n else [])


USAGE = "usage: c2d.py build <path/to/name.py> [--no-png] [--archive] [--scale N]"
SRC_LINE = re.compile(r"^\s*#\s*src\s*:(.*)$")


def build_args(argv):
    """(the one path argument, --scale value or 0) of a build command line."""
    args = [a for a in argv if not a.startswith("--")]
    scale = float(argv[argv.index("--scale") + 1]) if "--scale" in argv else 0
    if scale:
        args = [a for a in args if a != argv[argv.index("--scale") + 1]]
    if len(args) != 1:
        sys.exit(USAGE)
    return args[0], scale


def cmd_build(argv):
    path, _ = build_args(argv)
    if path.endswith(".py"):
        build_script(argv)
    elif path.endswith(".mmd"):
        print("BUILD ERROR: 1.x specs (.mmd) are not built by 2.0; run c2d.py digest <name>.drawio and write a build script (SKILL.md, Updating)")
        sys.exit(1)
    else:
        sys.exit(USAGE)


def parse_src(text):
    """The paths named by the `# src:` line among the first 10 lines of a build script; quoted paths keep their spaces."""
    for line in text.splitlines()[:10]:
        m = SRC_LINE.match(line)
        if m:
            return [p.strip('"') for p in re.findall(r'"[^"]+"|\S+', m.group(1))]
    return []


def diagram_size(drawio_path):
    """(width, height) of the union of every vertex box, in absolute coordinates."""
    cells = parse_cells(ET.parse(drawio_path).getroot().find(".//mxGraphModel"))
    boxes = [b for b in (abs_bbox(c, cells) for c in cells.values() if c["vertex"]) if b]
    if not boxes:
        return 0.0, 0.0
    return (max(x + w for x, _, w, _ in boxes) - min(x for x, _, _, _ in boxes),
            max(y + h for _, y, _, h in boxes) - min(y for _, y, _, _ in boxes))


def run_script(script):
    """Run a build script. -> (its Diagram `d`, None), or (None, a BUILD ERROR line naming the script and, where known, its line)."""
    path = os.path.abspath(script)
    try:
        ns = runpy.run_path(path, run_name="__c2d_build__")
    except SyntaxError as e:
        return None, f"BUILD ERROR in {script}: SyntaxError: {e.msg} (line {e.lineno})"
    except (Exception, SystemExit) as e:                    # whatever the script raises is reported, never a traceback
        frames = [f for f in traceback.extract_tb(e.__traceback__) if os.path.abspath(f.filename) == path]
        return None, f"BUILD ERROR in {script}: {type(e).__name__}: {e}" + (f" (line {frames[-1].lineno})" if frames else "")
    d = ns.get("d")
    if not isinstance(d, Diagram):
        return None, f"BUILD ERROR in {script}: assign the diagram to a variable named d (d = Diagram())"
    return d, None


def shape_hint(w, h):
    """What to change when the picture is a strip long enough to be scaled down to fit a screen; '' otherwise."""
    if layout_svg.ratio(w, h) <= layout_svg.STRIP or max(w, h) <= render.SHARP:
        return ""
    return (f"{layout_svg.aspect_text(w, h)} is a {'wide' if w >= h else 'tall'} strip, its text shrinks when fitted to a screen; "
            "turn the reading direction, stack groups across the short side, drop leaves, or split the diagram")


def png_line(base, dims, why):
    return f"png: {base}.png ({dims[0]}x{dims[1]}, verified complete)" if dims else f"png: NOT CREATED - {why}"


def build_script(argv):
    """Run a build script and write <slug>.drawio and <slug>.png next to it, then print the report."""
    script, scale = build_args(argv)
    base = script[:-3]
    d, err = run_script(script)
    if d is not None:
        try:
            xml = d.xml()                                   # before anything is written: a broken diagram leaves the old files alone
        except Exception as e:
            err = f"BUILD ERROR in {script}: {e}"
    if err:
        print(err)
        sys.exit(1)
    kept = archive(base, xml, "--archive" in argv)
    d.save(base + ".drawio")
    errors, warnings, nv, ne = validate(base + ".drawio")
    w, h = diagram_size(base + ".drawio")
    print(f"built {base}.drawio  [{nv} shapes, {ne} edges; {int(w)}x{int(h)} px, {layout_svg.aspect_text(w, h)}]")
    if kept:
        print(f"previous version kept as {kept}.*")
    print(f"structure: {'FAIL' if errors else 'ok'} ({len(errors)} errors, {len(warnings)} warnings)")
    for line in cap([f"  {m}" for m in errors + warnings]):
        print(line)
    hint = shape_hint(w, h)
    if hint:
        print(f"shape: {hint}")
    with open(script, encoding="utf-8-sig") as f:
        srcs = [resolve_src(os.path.normpath(p), os.path.dirname(os.path.abspath(script))) for p in parse_src(f.read())]
    for line in facts_lines(drawio_model.load(base + ".drawio"), srcs):
        print(line)
    if "--no-png" in argv:
        print("layout: NOT MEASURED (--no-png)")
    else:
        for line in layout_lines(base + ".drawio"):
            print(line)
        dims, why = render.render(base + ".drawio", base + ".png", scale or render.choose_scale(w, h))
        print(png_line(base, dims, why))
    sys.exit(1 if errors else 0)


def layout_lines(drawio):
    """The `layout:` lines: defects measured on draw.io's SVG export, which lives in a temporary folder only."""
    with tempfile.TemporaryDirectory() as tmp:
        svg = os.path.join(tmp, "layout.svg")
        ok, why = render.render_svg(drawio, svg)
        if not ok:
            return [f"layout: NOT MEASURED - {why}"]
        with open(svg, encoding="utf-8") as f:
            text = f.read()
    try:
        return layout_svg.report(drawio, layout_svg.measure(drawio, text))
    except Exception as e:                                  # an SVG the check cannot read must not cost the PNG
        return [f"layout: NOT MEASURED - the SVG could not be measured ({type(e).__name__}: {e})"]


def main():
    if len(sys.argv) < 2 or sys.argv[1] not in ("build", "deps", "check", "png", "digest"):
        sys.exit(__doc__)
    cmd, rest = sys.argv[1], sys.argv[2:]
    if cmd == "build":
        cmd_build(rest)
    elif cmd == "deps":
        import deps
        deps.main(rest)
    elif cmd == "check":
        from validate_drawio import main as check_main
        sys.exit(check_main(rest[0]))
    elif cmd == "digest":
        import digest_drawio
        digest_drawio.main(rest[0])
    else:
        out = rest[1] if len(rest) > 1 else rest[0][:-len(".drawio")] + ".png" if rest[0].endswith(".drawio") else rest[0] + ".png"
        dims, why = render.render(rest[0], out, 2)
        print(f"{out} ({dims[0]}x{dims[1]}, verified complete)" if dims else f"NOT CREATED - {why}")
        sys.exit(0 if dims else 1)


if __name__ == "__main__":
    main()
