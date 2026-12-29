"""The `split_charset` pass: character sets as 8-byte glyphs, and tile tables.

A charset region is a run a sink says is character data: the VIC is pointed at it, or it is
copied to where the VIC is pointed. Its glyph grid starts at the character base, so a set that
code trims still numbers its glyphs by screen code, and a glyph that equals the character ROM's
at the same code says so. A 1K half is a piece only when something references that half on its
own. Tables read through an accessor of stride 4 or 16 into the screen are 2x2 or 4x4 tiles.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from rc64.analyze.base import RunContext, StoreView
from rc64.analyze.split.common import (
    Region,
    Row,
    Splitter,
    authority_of,
    hex_rows,
    record_stride,
    regions,
    row,
    span,
    splitter_types,
)
from rc64.analyze.util import hx, image, parse_hex
from rc64.store.records import Record

GLYPH = 8
HALF = 0x400
SET = 0x800
TILES = {4: "2x2", 16: "4x4"}


def tile_stride(view: StoreView, sink: Record) -> tuple[int, Record] | None:
    """The stride (4 or 16) and accessor when a screen sink's bytes are tiles: read through an
    offset-table accessor of that stride and stored to the screen."""
    if sink.data["kind"] != "screen_data" or "flow" not in sink.data["evidence"]:
        return None
    for i in sink.supports:
        a = view.get(i) if i.startswith("acc:") else None
        if a is not None and span(a) == span(sink) and record_stride(view, a) in TILES:
            return int(record_stride(view, a) or 0), a
    return None


def glyph_rows(
    data: bytes, first: int | None, mode: str, rom: bytes | None, lead: int = 0
) -> list[Row]:
    """`data` as glyph rows after `lead` bytes that are the tail of a cut glyph. `first` is
    the screen code of the first whole glyph when the character base is known: a glyph equal
    to the ROM's at that code (either ROM set) is `rom_identical`."""
    out = hex_rows(min(lead, len(data)))
    at = min(lead, len(data))
    n = (len(data) - at) // GLYPH
    for i in range(n):
        g = data[at + i * GLYPH : at + (i + 1) * GLYPH]
        same = None
        if rom is not None and first is not None:
            code = (first + i) & 0xFF
            if g in (rom[code * GLYPH :][:GLYPH], rom[SET + code * GLYPH :][:GLYPH]):
                same = "rom_identical"
        out.append(row(GLYPH, 1, "glyph", mode=mode, comment=same))
    return out + hex_rows(len(data) - at - n * GLYPH)


class SplitCharset(Splitter):
    name = "split_charset"
    family = "charset"
    needs = frozenset({"sink", "copy", "vic_layout_fact", "cand"})
    uses = frozenset({"accessor", "ins"})
    produces = splitter_types("charset")

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        self.view = view
        img = image(view)
        roms = view.artifacts.get("roms")
        rom = roms.images.get("chargen") if roms is not None else None
        self.layouts = [
            v
            for v in view.of("vic_layout_fact")
            if v.data.get("charset") and not v.data.get("charset_rom") and not v.data["bitmap_mode"]
        ]
        maps = [span(s) for s in view.of("sink") if s.data["kind"] == "bitmap"]
        for g, whole in self._sets(regions(view, ["charset"], ["charset"], merge=False)):
            if g.size > SET and any(s <= g.start and g.end <= e for s, e in maps):
                continue  # (more than a set, all of it copied to a bitmap the VIC shows)
            hard = any(s.type == "sink" for s in g.sources)
            origin = self._origin(g) if hard else None
            mode, shown = self._mode(origin)
            base = origin if origin is not None else g.start
            lead = (base - g.start) % GLYPH
            first = (g.start + lead - base) // GLYPH if origin is not None else None
            data = bytes(img.read(a) for a in range(g.start, g.end))
            cites = {*g.ids, *shown}
            auth = authority_of(view, cites, *([] if hard else ["inferred"]))
            pre: dict[str, Any] = {"generator": "charset", "mode": mode}
            if first:
                pre["first"] = first  # the screen code of the object's first glyph
            yield self.split(
                g.start,
                g.end,
                "charset",
                glyph_rows(data, first, mode, rom, lead),
                auth,
                cites,
                [],
                pre,
                base=None if origin is None else hx(origin),
                whole=True if whole and auth != "inferred" else None,
            )
            if origin is not None:
                yield from self._halves(g, origin, auth)
        yield from self._tiles()

    def _moves(self, g: Region) -> dict[int, list[tuple[int, int, Record]]]:
        """Distance -> the stretches of the region copies move by it, with the sinks citing them."""
        out: dict[int, list[tuple[int, int, Record]]] = {}
        for s in g.sources:
            for c in (self.view.get(i) for i in s.supports if i.startswith("copy:")):
                if c is not None and "copy" in s.data.get("evidence", []):
                    a, b = span(c)
                    out.setdefault(parse_hex(c.data["dst"]) - a, []).append((a, b, s))
        return out

    def _sets(self, found: list[Region]) -> Iterable[tuple[Region, bool]]:
        """The regions as sets: what copies move by one distance is one set even where two loops
        move it (`whole`), and a stretch moved elsewhere by a copy of its own begins another set
        though the copy before it runs on into it."""
        out: list[tuple[Region, int | None]] = []
        for g in found:
            starts = sorted((min(m)[0], d) for d, m in self._moves(g).items())
            cuts = [(a, d) for a, d in starts if g.start <= a < g.end]
            if not cuts or cuts[0][0] != g.start or len({a for a, _d in cuts}) != len(cuts):
                out.append((g, None))
                continue
            ends = [a for a, _d in cuts[1:]] + [g.end]
            for (a, d), b in zip(cuts, ends, strict=True):
                srcs = [s for s in g.sources if span(s)[0] < b and a < span(s)[1]]
                srcs = [s for s in srcs if a <= span(s)[0]] or srcs
                last = out[-1] if out else None
                if last is not None and last[1] == d and last[0].end == a:
                    last[0].end = b
                    last[0].sources += srcs
                else:
                    out.append((Region(a, b, g.kind, srcs), d))
        for g, by in out:
            moved = {x for a, b, _s in self._moves(g).get(by or 0, []) for x in range(a, b)}
            yield g, by is not None and all(x in moved for x in range(g.start, g.end))

    def _origin(self, g: Region) -> int | None:
        """The character base the region's glyphs are numbered from: the base of a layout
        that selects it, else where a copy puts it inside a selected set."""
        for v in self.layouts:
            b = parse_hex(v.data["charset"])
            if b <= g.start < b + SET:
                return b
        for s in g.sources:
            for c in (self.view.get(i) for i in s.supports if i.startswith("copy:")):
                if c is None:
                    continue
                dst = parse_hex(c.data["dst"])
                for v in self.layouts:
                    b = parse_hex(v.data["charset"])
                    if b <= dst < b + SET and (dst - b) % GLYPH == 0:
                        return parse_hex(c.data["src"]) - (dst - b)
        return None

    def _mode(self, origin: int | None) -> tuple[str, list[str]]:
        mine = [v for v in self.layouts if origin is not None and v.data["charset"] == hx(origin)]
        modes = {
            "ecm" if v.data.get("ecm") else "multicolour" if v.data.get("mcm") else "hires"
            for v in mine
        }
        return (modes.pop() if len(modes) == 1 else "unknown"), [v.id for v in mine]

    def _halves(self, g: Region, origin: int, auth: str) -> Iterable[Record]:
        """A piece per 1K half when a sink starts or ends at the middle of the set."""
        half = origin + HALF
        if not g.start < half < g.end:
            return
        edge = [s for s in g.sources if half in span(s)]
        if not edge:
            return
        vic = any(e.startswith("vic:") for s in edge for e in s.data["evidence"])
        basis = "vic_window" if vic else "accessor_base"
        ids = [s.id for s in edge]
        yield self.piece(g.start, half, "charset", basis, auth, ids)
        yield self.piece(half, g.end, "charset", basis, auth, ids)

    def _tiles(self) -> Iterable[Record]:
        bases = {v.data["charset"] for v in self.layouts}
        for s in sorted(self.view.of("sink"), key=lambda r: (span(r), r.id)):
            got = tile_stride(self.view, s)
            if got is None:
                continue
            stride, acc = got
            a, b = span(s)
            pre: dict[str, Any] = {"generator": "screen", "tiles": TILES[stride], "stride": stride}
            pre["width"] = 2 if stride == 4 else 4
            if len(bases) == 1:
                pre["charset"] = next(iter(bases))
            rows = [row(stride, (b - a) // stride, "tile", shape=TILES[stride])]
            rows += hex_rows((b - a) % stride)
            yield self.split(
                a,
                b,
                "screen_data",
                rows,
                authority_of(self.view, [s.id, acc.id]),
                [s.id, acc.id],
                [],
                pre,
                stride=stride,
            )
