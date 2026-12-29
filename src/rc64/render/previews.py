"""Preview generators: pictures of graphics objects, drawn from `preview` parameters only.

Each generator takes the object's bytes as they are shown, the parameters the `layouts` pass
recorded (runs with their stride, mode and colours) and the bytes of the companions the
parameters name (a screen's charset and colour image, a bitmap's screen and colour memory), and
returns rows of palette indexes for `png.encode`. A generator never picks a mode or a colour the
parameters do not give: frames of an unknown mode are drawn twice, hires and then multicolour, a
colour marked `assumed` is the recorded default. Multicolour pixels are drawn two wide, so every
picture has the screen's proportions.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
from typing import Any

from rc64.render.png import Pixels, canvas

SHEET = 8  # sprite frames per sheet row
GLYPHS = 32  # glyphs per sheet row
GAP = 1  # pixels between sprite frames
FRAME = 11  # the gap colour (dark grey)


def _col(p: Mapping[str, Any], name: str, default: int) -> int:
    c = p.get("colours", {}).get(name)
    return int(c["value"]) & 15 if c else default


def _bits(pix: Pixels, x: int, y: int, byte: int, ink: int) -> None:
    for b in range(8):
        if byte & (0x80 >> b):
            pix[y][x + b] = ink


def _pairs(pix: Pixels, x: int, y: int, byte: int, inks: tuple[int | None, int, int, int]) -> None:
    for b in range(4):
        ink = inks[(byte >> (6 - 2 * b)) & 3]
        if ink is not None:
            pix[y][x + 2 * b] = pix[y][x + 2 * b + 1] = ink


def sprite_runs(p: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """The runs of a sprite or charset preview; a record without runs is one run."""
    runs = p.get("runs")
    if runs:
        return list(runs)
    stride = int(p.get("stride") or 64)
    return [{**p, "offset": 0, "stride": stride, "count": max(1, int(p.get("count") or 1))}]


def _blocks(p: Mapping[str, Any]) -> list[tuple[str | None, int, int, list[list[int]]]]:
    """The sheet as blocks of one frame size: (the mode to draw in, None for each frame's own,
    lines, bytes a line, frame numbers per row). Frames of an unknown mode make two blocks."""
    from rc64.render.settled import sheet_rows  # noqa: PLC0415

    spans: list[list[Any]] = []
    at = 0
    for r in sprite_runs(p):
        wide = int(r.get("width") or 3) if int(r.get("width") or 3) <= 3 else 3
        key = (r.get("mode", "unknown") == "unknown", min(21, int(r["stride"]) // wide), wide)
        if spans and spans[-1][0] == key:
            spans[-1][2] += int(r["count"])
        else:
            spans.append([key, at, int(r["count"])])
        at += int(r["count"])
    out: list[tuple[str | None, int, int, list[list[int]]]] = []
    for (unknown, lines, wide), first, n in spans:
        groups = p.get("groups") if len(spans) == 1 else None
        rows = [[first + i for i in row] for row in sheet_rows(n, SHEET, groups)]
        for mode in ("hires", "multicolour") if unknown else (None,):
            out.append((mode, lines, wide, rows))
    return out


def sprites(data: bytes, p: Mapping[str, Any]) -> Pixels:
    """A sheet of frames, `SHEET` across, each run's frames at its own size (3 bytes a line, up to
    21 lines; a narrower shape 2 or 1) with its own mode and colours. Frames of an unknown mode
    are drawn in hires, then again in multicolour. Frame groups the data pass settled (`groups`:
    label, first, count) each start a row of their own, the frames no group names after them."""
    frames: list[tuple[int, Mapping[str, Any]]] = []
    for r in sprite_runs(p):
        frames += [(int(r["offset"]) + i * int(r["stride"]), r) for i in range(int(r["count"]))]
    blocks = _blocks(p)
    width = max(len(row) * (8 * wide + GAP) - GAP for _m, _l, wide, rows in blocks for row in rows)
    height = sum(len(rows) * (lines + GAP) for _m, lines, _w, rows in blocks) - GAP
    pix = canvas(width, height, FRAME)
    y0 = 0
    for how, lines, wide, rows in blocks:
        for row in rows:
            for c, i in enumerate(row):
                off, r = frames[i]
                body = data[off : off + int(r["stride"])]
                _frame(pix, c * (8 * wide + GAP), y0, body, lines, wide, r, how or str(r["mode"]))
            y0 += lines + GAP
    return pix


def _frame(
    pix: Pixels, x0: int, y0: int, body: bytes, lines: int, wide: int, r: Mapping[str, Any],
    mode: str,
) -> None:  # fmt: skip
    bg = _col(r, "background", 0)
    inks = (None, _col(r, "multicolour0", 12), _col(r, "sprite", 1), _col(r, "multicolour1", 11))
    for y in range(lines):
        pix[y0 + y][x0 : x0 + 8 * wide] = bytes([bg]) * 8 * wide
        for b in range(wide):
            i = y * wide + b
            v = body[i] if i < len(body) else 0
            if mode == "multicolour":
                _pairs(pix, x0 + 8 * b, y0 + y, v, inks)
            else:
                _bits(pix, x0 + 8 * b, y0 + y, v, inks[2])


def _glyph(
    pix: Pixels, x: int, y: int, glyph: bytes, mode: str, bg: int, ink: int, mc: tuple[int, int]
) -> None:
    for r in range(8):
        pix[y + r][x : x + 8] = bytes([bg]) * 8
        v = glyph[r] if r < len(glyph) else 0
        if mode == "multicolour" and ink & 8:
            _pairs(pix, x, y + r, v, (None, mc[0], mc[1], ink & 7))
        else:
            _bits(pix, x, y + r, v, ink & (7 if mode == "multicolour" else 15))


def charset(data: bytes, p: Mapping[str, Any]) -> Pixels:
    """A sheet of 8x8 glyphs, `GLYPHS` across, each run with its own mode and ink. Glyphs of an
    unknown mode are drawn in hires, then the whole sheet again in multicolour."""
    runs = p.get("runs") or [{**p, "offset": 0, "stride": 8, "count": max(1, len(data) // 8)}]
    glyphs = [(int(r["offset"]) + 8 * i, r) for r in runs for i in range(int(r["count"]))]
    unknown = any(r.get("mode", "unknown") == "unknown" for r in runs)
    cols = min(GLYPHS, len(glyphs))
    rows = -(-len(glyphs) // cols)
    sheets = ("hires", "multicolour") if unknown else ("",)
    pix = canvas(cols * 8, len(sheets) * (rows * 8 + GAP) - GAP, FRAME)
    for n, reading in enumerate(sheets):
        y0 = n * (rows * 8 + GAP)
        for i, (off, r) in enumerate(glyphs):
            known = r.get("mode", "unknown")
            mode = reading if known == "unknown" else str(known)
            # (a run's ink is the glyph's own colour: in multicolour, bit 3 only chooses the mode)
            ink = _col(r, "foreground", 1) | (8 if mode == "multicolour" else 0)
            mc = (_col(r, "multicolour1", 12), _col(r, "multicolour2", 11))
            _glyph(pix, i % cols * 8, y0 + i // cols * 8, data[off : off + 8], mode,
                   _col(r, "background", 0), ink, mc)  # fmt: skip
    return pix


def screen(
    data: bytes,
    p: Mapping[str, Any],
    chars: bytes | None,
    colour: bytes | None,
    first: int = 0,
) -> Pixels:
    """Rows of `stride` cells. A colour image (`role: colour`) is drawn as blocks of its
    colours; a screen through its charset (`chars`, 8 bytes per code) with the colour image
    when there is one, else with the ink per cell a run showed (`inks`). `first` is the cell
    index of `data[0]` in its screen, so a part of a screen takes its colours from the right
    cells; a part that starts inside a row (`cell`) is drawn there."""
    width = int(p.get("stride") or 40)
    lead = int(p.get("cell") or 0) % width
    rows = -(-(lead + len(data)) // width)
    inks = str(p.get("inks") or "")
    seen = Counter(c for c in inks if c != ".")
    usual = max(sorted(seen), key=lambda c: seen[c]) if seen else ""
    bg = _col(p, "background", 0)
    pix = canvas(width * 8, rows * 8, bg)
    mode = str(p.get("mode", "unknown"))
    mc = (_col(p, "multicolour1", 12), _col(p, "multicolour2", 11))
    for i, code in enumerate(data):
        x, y = (lead + i) % width * 8, (lead + i) // width * 8
        if p.get("role") == "colour" or chars is None:
            block = code & 15 if p.get("role") == "colour" else _col(p, "foreground", 1)
            if p.get("role") == "colour" or code not in (0x20, 0x60):
                for r in range(8):
                    pix[y + r][x : x + 8] = bytes([block]) * 8
            continue
        ink = colour[first + i] & 15 if colour and first + i < len(colour) else None
        if ink is None and inks:
            c = inks[i] if i < len(inks) else "."
            c = usual if c == "." else c
            ink = int(c, 16) if c else None
        if ink is None:
            ink = _col(p, "foreground", 1) | (8 if mode == "multicolour" else 0)
        cell_bg = bg
        if mode == "ecm":
            cell_bg = (bg, mc[0], mc[1], _col(p, "background3", bg))[code >> 6]
            code &= 0x3F
        _glyph(pix, x, y, chars[code * 8 : code * 8 + 8], mode, cell_bg, ink, mc)
    return pix


def bitmap(data: bytes, p: Mapping[str, Any], cells: bytes | None, colour: bytes | None) -> Pixels:
    """A 320-wide bitmap, 8 bytes per cell, 40 cells per row. Hires takes each cell's two
    colours from the screen byte (`cells`), multicolour also from the colour image."""
    count = len(data) // 8
    rows = -(-count // 40)
    bg = _col(p, "background", 0)
    fg = _col(p, "foreground", 1)
    pix = canvas(320, max(1, rows) * 8, bg)
    multi = p.get("mode") == "multicolour"
    for i in range(count):
        x, y = (i % 40) * 8, (i // 40) * 8
        sc = cells[i] if cells and i < len(cells) else None
        cr = colour[i] & 15 if colour and i < len(colour) else fg
        for r in range(8):
            v = data[i * 8 + r]
            if multi:
                hi, lo = (sc >> 4, sc & 15) if sc is not None else (fg, fg)
                _pairs(pix, x, y + r, v, (None, hi, lo, cr))
            else:
                if sc is not None:
                    pix[y + r][x : x + 8] = bytes([sc & 15]) * 8
                _bits(pix, x, y + r, v, sc >> 4 if sc is not None else fg)
    return pix
