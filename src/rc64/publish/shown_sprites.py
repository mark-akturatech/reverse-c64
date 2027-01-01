"""The sprites a program shows, as one picture (publish design D7).

A program may unpack its sprites while it runs, or keep them in a form of its own, so that few of
them can be drawn from its file. Here every shape the VIC showed under the profile's input scripts
is kept as it looked, and with it the shapes of the program's sprite tables that lie ready in the
VIC's memory, and those in the sprite blocks beside the shown ones: a short run does not meet every
object. Those are drawn in the mode and colors of the nearest shape
that was shown. `draw` makes one table, in the order of the sprite blocks.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass

from rc64.publish import shown_chars
from rc64.render import png
from rc64.store.workspace import Workspace
from rc64.trace import display

SIZE = 63
WIDE, HIGH = 24, 21
COLUMNS = 8  # sprites in a row
FEWEST = 2  # shapes that make a picture
LEAST = 5  # bytes with something drawn in them that make a shape
BACKS = (11, 12, 6, 0, 15)  # what may stand for the transparent pixels: the first no shape has

CLEAR = 255  # a transparent pixel

Mode = tuple[str, tuple[int, ...]]  # its mode, the colors of its pixel values
Place = tuple[int, int]  # the VIC's bank, the block in it


@dataclass
class Sprite:
    place: Place
    shape: bytes
    mode: Mode
    seen: bool  # the VIC showed it; else it only lay beside one it showed


def drawn(shape: bytes) -> bool:
    return sum(1 for b in shape if b) >= LEAST and len(set(shape)) > 1


class Shown(display.Display):
    """The profile's samples, which also keep how each sprite looked."""

    def __init__(self) -> None:
        super().__init__()
        self.looks: dict[Place, Counter[tuple[bytes, Mode]]] = {}
        self.near: dict[Place, bytes] = {}
        self.homes: list[tuple[int, int]] = []  # the sprites of the file
        self.packed: set[bytes] = set()  # the shapes the file has in short
        self.others: list[tuple[int, int]] = []  # what is known to be something else

    def _sprites(self, ram: bytearray, io: bytearray, base: int, band: display.Band) -> None:
        super()._sprites(ram, io, base, band)
        pointers = base + (io[0x18] >> 4) * 0x400 + 0x3F8
        for n in range(8):
            y, block = io[2 * n + 1], ram[pointers + n]
            if not io[0x15] >> n & 1 or not display.TOP - 21 < y < display.BOTTOM:
                continue
            if not display.in_band(band, y) or self._rom(base, block * 64):
                continue
            at = base + block * 64
            shape, ink = bytes(ram[at : at + SIZE]), io[0x27 + n] & 15
            if not drawn(shape):
                continue
            pal = (CLEAR, io[0x25] & 15, ink, io[0x26] & 15)
            mode = ("multicolour", pal) if io[0x1C] >> n & 1 else ("hires", (CLEAR, ink))
            self.looks.setdefault((base, block), Counter())[shape, mode] += 1

    def finish(self, ram: bytearray) -> None:
        """The shapes that lie ready at the end of the run, outwards from the shown ones to the
        first block that holds none."""
        done = set(self.looks)
        for base in sorted({base for base, _block in self.looks}):
            for b in range(256):
                at = base + b * 64
                if (base, b) in done or self._rom(base, b * 64) or not self._ours(ram, at):
                    continue
                done.add((base, b))
                self.near[base, b] = bytes(ram[at : at + SIZE])
        for base, block in sorted(self.looks):
            for step in (-1, 1):
                b = block + step
                while 0 <= b < 256 and (base, b) not in done and not self._rom(base, b * 64):
                    at = base + b * 64
                    shape = bytes(ram[at : at + SIZE])
                    if not drawn(shape) or not self._stored(at):
                        break
                    done.add((base, b))
                    self.near[base, b] = shape
                    b += step

    def _ours(self, ram: bytearray, at: int) -> bool:
        """One of the file's sprites: one that lies where the VIC shows it, a copy of a whole one,
        or what a packed one gives."""
        shape = bytes(ram[at : at + SIZE])
        if shape in self.packed:
            return True
        if any(s <= at and at + SIZE <= e and (at - s) % 64 == 0 for s, e in self.homes):
            return drawn(shape)
        o = self.origin[at]
        return o != at and self.origin[at : at + SIZE] == list(range(o, o + SIZE)) and any(
            s <= o and o + SIZE <= e and (o - s) % 64 == 0 for s, e in self.homes)  # fmt: skip

    def _stored(self, at: int) -> bool:
        """The copy of a shape lies there, or one of the file's sprites (bytes of the file that
        nothing moved are no sprite for lying there)."""
        got = display.run_of(self.origin[at : at + SIZE], display.SPRITE_MIN)
        if got is None or got[0] >= display.ROM:
            return False
        first = self.origin[at + got[1]]
        if any(s <= first < e for s, e in self.others):
            return False
        return got[0] != at + got[1] or any(s <= at < e for s, e in self.homes)


def pick(runs: list[Shown]) -> list[Sprite]:
    """Every shape once, each as it was seen most often; then those that only lay beside them."""
    looks: dict[Place, Counter[tuple[bytes, Mode]]] = {}
    near: dict[Place, bytes] = {}
    for r in runs:
        for place, c in r.looks.items():
            looks.setdefault(place, Counter()).update(c)
        near |= r.near
    best: dict[bytes, tuple[int, Place, Mode]] = {}
    for place, c in sorted(looks.items()):
        for (shape, mode), n in sorted(c.items()):
            if n >= shown_chars.SEEN and (shape not in best or n > best[shape][0]):
                best[shape] = n, place, mode
    out = [Sprite(p, s, m, True) for s, (_n, p, m) in best.items()]
    known = set(best)
    for place, shape in sorted(near.items()):
        kin = [s for s in out if s.seen and s.place[0] == place[0]]
        if shape in known or not kin:
            continue
        known.add(shape)
        mode = min(kin, key=lambda s: (abs(s.place[1] - place[1]), s.place)).mode
        out.append(Sprite(place, shape, mode, False))
    return sorted(out, key=lambda s: (s.place, not s.seen, s.shape))


def pixels(s: Sprite) -> list[bytes]:
    mode, pal = s.mode
    rows = []
    for y in range(HIGH):
        line = s.shape[3 * y : 3 * y + 3]
        if mode == "multicolour":
            rows.append(bytes(pal[b >> 6 - x // 2 * 2 & 3] for b in line for x in range(8)))
        else:
            rows.append(bytes(pal[b >> 7 - x & 1] for b in line for x in range(8)))
    return rows


def draw(sprites: list[Sprite]) -> bytes:
    across = min(COLUMNS, len(sprites))
    down = (len(sprites) + across - 1) // across
    used = {c for s in sprites for row in pixels(s) for c in row}
    back = next((c for c in BACKS if c not in used), BACKS[0])
    px = png.canvas(across * (WIDE + 1) + 1, down * (HIGH + 1) + 1, 0 if back else BACKS[0])
    for n, s in enumerate(sprites):
        x, y = n % across * (WIDE + 1) + 1, n // across * (HIGH + 1) + 1
        for r, row in enumerate(pixels(s)):
            px[y + r][x : x + WIDE] = bytes(back if c == CLEAR else c for c in row)
    return png.encode(png.scale(px, 2))


def sprites(ws: Workspace, homes: list[tuple[int, int]],
            others: list[tuple[int, int]], short: set[bytes]) -> list[Sprite]:  # fmt: skip
    """The sprites the workspace's program shows, `homes` the places of those in its file,
    `others` of its data that is known to be something else, `short` the shapes it keeps packed;
    none when it cannot run here."""
    runs: list[Shown] = []
    for m in shown_chars.runs(ws, Shown):
        shown = m.display
        assert isinstance(shown, Shown)
        shown.homes, shown.others, shown.packed = homes, others, short
        shown.finish(m.ram)
        runs.append(shown)
    got = pick(runs)
    return got if len(got) >= FEWEST else []


CAPTION = ("The sprites as they lie in memory while the program runs, in the colors it gives them; "
           "one that did not appear in the runs has the colors of its neighbor.")  # fmt: skip
