"""One hardware sprite as the VIC has it at a moment: its registers, its pointer, its shape, and a
picture of the shape beside the part of the screen it stands on."""

from __future__ import annotations

from typing import Any

from rc64.probe import picture
from rc64.render import png

COLORS = ("black", "white", "red", "cyan", "purple", "green", "blue", "yellow", "orange", "brown",
          "light red", "dark gray", "gray", "light green", "light blue", "light gray")  # fmt: skip
SHAPE, AROUND = 8, 4  # how much larger the shape and the screen beside it are drawn
WIDE, HIGH = 72, 63  # pixels of the screen round the sprite


def table(m: Any) -> list[dict[str, Any]]:
    """The eight sprites of a machine at a stop."""
    vic = m.vic
    bank = picture.bank(m)
    screen = bank + (vic[0x18] >> 4) * 0x400
    out = []
    for n in range(8):
        ptr = m.ram[screen + 0x3F8 + n]
        at = bank + ptr * 64
        out.append({
            "n": n, "on": bool(vic[0x15] >> n & 1), "pointer": ptr, "shape": at,
            "x": vic[2 * n] | (vic[0x10] >> n & 1) << 8, "y": vic[2 * n + 1],
            "color": vic[0x27 + n] & 15, "multicolor": bool(vic[0x1C] >> n & 1),
            "shared": [vic[0x25] & 15, vic[0x26] & 15], "background": vic[0x21] & 15,
            "wide": bool(vic[0x1D] >> n & 1), "high": bool(vic[0x17] >> n & 1),
            "behind": bool(vic[0x1B] >> n & 1),
            "bytes": bytes(m.ram[(at + i) & 0xFFFF] for i in range(63)).hex(),
        })  # fmt: skip
    return out


def in_view(s: dict[str, Any]) -> bool:
    """On, and some of it inside the screen's border."""
    return bool(s["on"]) and 50 - (42 if s["high"] else 21) < s["y"] < 250 and 0 < s["x"] < 344


def line(s: dict[str, Any]) -> str:
    more = [w for w, k in (("double width", "wide"), ("double height", "high"),
                           ("behind the picture", "behind")) if s[k]]  # fmt: skip
    if s["multicolor"]:
        more.insert(0, "multicolor with " + " and ".join(COLORS[c] for c in s["shared"]))
    blank = "" if int(s["bytes"], 16) else "; the shape is blank"
    return (f"sprite {s['n']}: {'on' if s['on'] else 'off'}, x {s['x']}, y {s['y']}, pointer "
            f"${s['pointer']:02X} (shape at ${s['shape']:04X}), {COLORS[s['color']]}"
            + (", " + ", ".join(more) if more else "") + blank)  # fmt: skip


def shape(s: dict[str, Any]) -> png.Pixels:
    """The sprite's own pixels on the background color."""
    pix = png.canvas(24, 21, s["background"])
    data = bytes.fromhex(s["bytes"])
    for i, v in enumerate(data):
        y, x = i // 3, i % 3 * 8
        for b in range(8):
            if s["multicolor"]:
                c = (None, s["shared"][0], s["color"], s["shared"][1])[v >> (6 - b // 2 * 2) & 3]
            else:
                c = s["color"] if v >> (7 - b) & 1 else None
            if c is not None:
                pix[y][x + b] = c
    if s["wide"]:
        pix = [bytearray(v for v in row for _ in (0, 1)) for row in pix]
    if s["high"]:
        pix = [bytearray(row) for row in pix for _ in (0, 1)]
    return pix


def around(s: dict[str, Any], shot: bytes) -> png.Pixels:
    """The part of the screen the sprite stands on, black where the picture ends."""
    w, h, rows = png.read(shot)
    big_w, big_h = 48 if s["wide"] else 24, 42 if s["high"] else 21
    left = s["x"] + picture.SPRITE_DX + big_w // 2 - WIDE // 2
    top = s["y"] + picture.SPRITE_DY + big_h // 2 - HIGH // 2
    return [
        bytearray(rows[y][x] if 0 <= y < h and 0 <= x < w else 0 for x in range(left, left + WIDE))
        for y in range(top, top + HIGH)
    ]


def beside(s: dict[str, Any], shot: bytes) -> bytes:
    """The shape on its own, and to its right the screen round it."""
    a, b = png.scale(shape(s), SHAPE), png.scale(around(s, shot), AROUND)
    gap, high = 8, max(len(a), len(b))
    out = png.canvas(len(a[0]) + gap + len(b[0]), high, 11)
    for y, row in enumerate(a):
        out[y][: len(row)] = row
    for y, row in enumerate(b):
        out[y][len(a[0]) + gap :] = row
    return png.encode(out)


def larger(shot: bytes, n: int) -> bytes:
    return png.encode(png.scale(png.read(shot)[2], n))
