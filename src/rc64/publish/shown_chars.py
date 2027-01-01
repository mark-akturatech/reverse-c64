"""The character sets a program shows, as pictures.

A program may build its characters while it runs: mirrored, shifted or copied together from pieces,
so that the bytes in its file are not what a player sees. Here the program runs on rc64's own
machine under the profile's input scripts, and every character the VIC put on the screen is kept as
it looked: its bytes, its mode and its most frequent colors. `draw` makes one table per
character set, every character at the place of its code. A character of the program's own
tables that was never on the screen has the colors of its neighbor; any other place stays empty.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass

from rc64.render import png
from rc64.store.workspace import Workspace
from rc64.trace import display, inputs, profile, profile_store, recorder

COLUMNS = 32  # characters in a row
FRAMES = 500  # per script, as in a profile
SEEN = 5  # samples from which on a character is meant, not a leftover of a screen being drawn
FEWEST = 8  # characters that make a set worth a picture
FRAME = 11  # the color around the characters and of empty places: dark grey, which is on no edge

Look = tuple[bytes, str, tuple[int, ...]]  # its 8 bytes, its mode, the colors of its pixel values


@dataclass
class Set:
    base: int  # where the VIC read it
    chars: dict[int, bytes]  # code -> 8 rows of 8 colors, one after the other
    shapes: dict[int, bytes]  # code -> its 8 bytes


Homes = list[tuple[int, int]]  # where the program's character tables lie


class Shown(display.Display):
    """The profile's samples, which also keep how each character looked."""

    def __init__(self) -> None:
        super().__init__()
        self.looks: dict[int, dict[int, Counter[Look]]] = {}

    def _chars(self, ram: bytearray, io: bytearray, colour: bytearray, base: int,
               band: display.Band) -> None:  # fmt: skip
        ecm, mcm = bool(io[0x11] & 0x40), bool(io[0x16] & 0x10)
        off = (io[0x18] >> 1 & 7) * 0x800
        if ecm and mcm or self._rom(base, off):
            return  # (nothing is shown; the character ROM is not the program's)
        screen, at = base + (io[0x18] >> 4) * 0x400, base + off
        back = [io[0x21 + i] & 15 for i in range(4)]
        cells: Counter[tuple[int, int]] = Counter()
        for row in range(25):
            if display.in_band(band, display.TOP + 8 * row + 4):
                for i in range(row * 40, row * 40 + 40):
                    cells[ram[screen + i], colour[i] & 15] += 1
        got = self.looks.setdefault(at, {})
        pal: tuple[int, ...]
        for code, ink in cells:
            glyph = code & 63 if ecm else code
            if mcm and ink & 8:
                mode, pal = "multicolour", (back[0], back[1], back[2], ink & 7)
            else:
                mode, pal = "hires", (back[code >> 6] if ecm else back[0], ink)
            shape = bytes(ram[at + 8 * glyph : at + 8 * glyph + 8])
            got.setdefault(glyph, Counter())[shape, mode, pal] += 1


def pixels(look: Look) -> bytes:
    shape, mode, pal = look
    if mode == "multicolour":
        return bytes(pal[b >> 6 - x // 2 * 2 & 3] for b in shape for x in range(8))
    return bytes(pal[b >> 7 - x & 1] for b in shape for x in range(8))


def settled(looks: dict[int, dict[int, Counter[Look]]], font: bytes = b"") -> list[Set]:
    """Per set the commonest look of each character; sets with nothing to see but the machine's own
    `font` are left out."""
    known = {font[i : i + 8] for i in range(0, len(font), 8)}
    out = []
    for base, codes in sorted(looks.items()):
        chars, shapes = {}, {}
        for code, seen in sorted(codes.items()):
            if sum(seen.values()) >= SEEN:
                best = max(seen.items(), key=lambda t: (t[1], t[0]))[0]
                chars[code], shapes[code] = pixels(best), best[0]
        if len(own(shapes) - known) >= FEWEST:
            out.append(Set(base, chars, shapes))
    return out


def beside(s: Set, ram: bytes, homes: Homes, codes: dict[int, Counter[Look]]) -> None:
    """Add the characters of the tables at `homes` that lie in the set and were not shown, each
    with the mode and colors of the nearest one that was (`codes`: how those looked)."""
    shown = sorted(s.chars)
    for code in range(256):
        at = s.base + 8 * code
        shape = bytes(ram[at : at + 8])
        if code in s.chars or not any(shape) or not any(a <= at and at + 8 <= e for a, e in homes):
            continue
        near = codes[min(shown, key=lambda c: (abs(c - code), c))]
        _shape, mode, pal = max(near.items(), key=lambda t: (t[1], t[0]))[0]
        s.chars[code], s.shapes[code] = pixels((shape, mode, pal)), shape


def own(shapes: dict[int, bytes]) -> set[bytes]:
    """The shapes with something drawn in them."""
    return {s for s in shapes.values() if len(set(s)) > 1}


def stored(s: Set, data: list[bytes]) -> bool:
    """At least half of the set's shapes are characters of `data`: a table of that shows them."""
    have = {d[i : i + 8] for d in data for i in range(0, len(d), 8)}
    shapes = own(s.shapes)
    return 2 * len(shapes & have) >= len(shapes)


def draw(s: Set) -> bytes:
    """The set as a table, from the row of its first character to the row of its last."""
    first, last = min(s.chars) // COLUMNS, max(s.chars) // COLUMNS
    px = png.canvas(COLUMNS * 9 + 1, (last - first + 1) * 9 + 1, FRAME)
    for code, body in s.chars.items():
        x, y = code % COLUMNS * 9 + 1, (code // COLUMNS - first) * 9 + 1
        for r in range(8):
            px[y + r][x : x + 8] = body[8 * r : 8 * r + 8]
    return png.encode(png.scale(px, 2))


def watch(data: bytes, fmt: str, rom: dict[str, bytes], entry: int | None,
          sampler: Callable[[], display.Display], frames: int = FRAMES
          ) -> Iterator[profile.Profiler]:  # fmt: skip
    """The program at the end of a run under each of the profile's scripts, its display sampled."""
    for name in profile.SCRIPTS:
        m = recorder.start(profile.Profiler, data, fmt, rom, profile.script(name, frames), entry)
        m.display = sampler()
        m.base = m.allowed = frames
        if name == "keys":  # (as `profile.run`: it may go on while new code runs)
            m.keys_at, m.reach = inputs.KEYS_EVERY, frames * profile.REACH
        m.run_frames(max(frames, m.reach))
        yield m


def runs(ws: Workspace, sampler: Callable[[], display.Display]) -> list[profile.Profiler]:
    """`watch` of the workspace's program; none when it cannot run here."""
    from rc64.load import roms  # noqa: PLC0415

    if ws.program_format == "sid":
        return []
    entries = ws.directives().get("entries") or []
    entry = int(entries[0].lstrip("$"), 16) if entries else None
    try:
        return list(watch(ws.program_path.read_bytes(), ws.program_format, roms.locate().images,
                          entry, sampler))  # fmt: skip
    except ValueError:  # (`RecordError` among them)
        return []


def builds(ws: Workspace) -> bool:
    """The workspace's profile saw characters that do not come from the character ROM."""
    try:
        prof = profile_store.load(ws.dir / "profile") or {}
    except profile_store.ProfileError:
        return False
    return any(seg[2] != "rom" for r in prof.get("runs") or []
               for cs in (r.get("display") or {}).get("charsets") or [] for seg in cs)  # fmt: skip


def sets(ws: Workspace, data: list[bytes], homes: Homes | None = None) -> list[Set]:
    """The sets the workspace's program shows, when `data` (the character tables the release would
    draw from the file) does not hold them already; none when it cannot run here."""
    from rc64.load import roms  # noqa: PLC0415

    if not builds(ws):
        return []
    looks: dict[int, dict[int, Counter[Look]]] = {}
    ram = b""
    for m in runs(ws, Shown):
        shown, ram = m.display, bytes(m.ram)
        assert isinstance(shown, Shown)
        for base, codes in shown.looks.items():
            for code, seen in codes.items():
                looks.setdefault(base, {}).setdefault(code, Counter()).update(seen)
    got = settled(looks, roms.locate().images.get("chargen", b""))
    if all(stored(s, data) for s in got):
        return []
    for s in got:
        beside(s, ram, homes or [], looks[s.base])
    return got


def caption(n: int) -> str:
    what = "The character set" if n == 1 else "The character sets"
    return (f"{what} as the program shows {'it' if n == 1 else 'them'} on the screen, every "
            "character at the place of its code; one that did not appear in the runs has the "
            "colors of its neighbor, and a grey place holds none.")  # fmt: skip
