"""draw.io desktop CLI -> verified PNG.

A PNG is usable only if it has the signature and its IEND trailer: draw.io has been seen to write PNGs that stop before
IEND (always with -e/--embed-diagram, sometimes otherwise), and reading one makes the image API reject the file and
ends the whole session. So every export is checked, retried, and never embedded. The project being diagrammed often
has its own scripts/render_png.sh; this one is the skill's and is run by absolute path.
"""
import os
import shutil
import struct
import subprocess
import sys
import time

from validate_drawio import ET

CANDIDATES = [
    r"C:\Program Files\draw.io\draw.io.exe", r"C:\Program Files (x86)\draw.io\draw.io.exe",
    os.path.join(os.environ.get("LOCALAPPDATA", ""), r"Programs\draw.io\draw.io.exe"),
    "/Applications/draw.io.app/Contents/MacOS/draw.io", os.path.expanduser("~/Applications/draw.io.app/Contents/MacOS/draw.io"),
    "/usr/bin/drawio", "/usr/local/bin/drawio", "/snap/bin/drawio", "/opt/drawio/drawio",
]
TOO_BIG = 7500      # the image API rejects sides over 8000 px
SHARP = 1500        # longest side up to which the text of a PNG stays legible when the image is shown fitted to a screen


def find_drawio():
    for c in CANDIDATES:
        if c and os.path.isfile(c):
            return c
    return shutil.which("drawio") or shutil.which("draw.io")


def png_dims(path):
    """(width, height) if the file is a complete PNG, else None."""
    try:
        with open(path, "rb") as f:
            data = f.read()
    except OSError:
        return None
    if len(data) < 33 or data[:8] != b"\x89PNG\r\n\x1a\n" or data[-12:] != b"\x00\x00\x00\x00IEND\xaeB`\x82":
        return None
    return struct.unpack(">II", data[16:24])


def choose_scale(width, height):
    """Scale that keeps small labels legible without an unreadably large image: 2x up to ~1500 px, then 1x, then less."""
    longest = max(width, height)
    return 2 if longest <= SHARP else 1 if longest <= 3200 else 0.75


NOT_FOUND = "draw.io desktop not found (install from https://github.com/jgraph/drawio-desktop/releases); the .drawio file is still complete"


def _export(drawio, out, args, done):
    """Run the draw.io CLI export (-x plus args) up to 3 times until done(out) is truthy. Returns (done's result or None, error)."""
    exe = find_drawio()
    if not exe:
        return None, NOT_FOUND
    prefix, flags = [], []
    if sys.platform.startswith("linux"):
        if not os.environ.get("DISPLAY") and shutil.which("xvfb-run"):
            prefix = ["xvfb-run", "-a"]
        if hasattr(os, "getuid") and os.getuid() == 0:
            flags = ["--no-sandbox"]
    err = ""
    for attempt in range(3):
        if os.path.exists(out):
            os.remove(out)
        try:
            r = subprocess.run(prefix + [exe, "-x"] + args + ["-o", out, drawio] + flags, capture_output=True, text=True, timeout=120)
            err = (r.stderr or "").strip()
        except subprocess.TimeoutExpired:
            err = "draw.io timed out"
        result = done(out)
        if result:
            return result, ""
        time.sleep(1)
    if os.path.exists(out):
        os.remove(out)
    return None, err[:200] or "nothing written"


def render(drawio, png, scale=2):
    """Export drawio to png. Returns (dims or None, message)."""
    dims, err = _export(drawio, png, ["-f", "png", "-b", "20", "-s", str(scale)], png_dims)
    if dims and scale > 1 and max(dims) > TOO_BIG:
        dims, err = _export(drawio, png, ["-f", "png", "-b", "20", "-s", "1"], png_dims)
    if dims or err == NOT_FOUND:
        return dims, err
    return None, f"draw.io export failed after 3 attempts ({err}); causes: malformed XML, file open in draw.io. No PNG exists: do not Read one"


def svg_ok(path):
    """True if the file is an SVG export that carries cell ids."""
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
        ET.fromstring(text)
    except (OSError, ValueError, ET.ParseError):
        return False
    return "data-cell-id" in text


def render_svg(drawio, svg):
    """Export drawio to svg (cell ids included). Returns (ok, message)."""
    ok, err = _export(drawio, svg, ["-f", "svg"], svg_ok)
    if ok or err == NOT_FOUND:
        return bool(ok), err
    return False, f"draw.io SVG export failed after 3 attempts ({err})"
