"""The `split_bitmap` pass: bitmaps, their tails and their companions.

A bitmap region is the 8,000 bytes a layout in bitmap mode points the VIC at. The 192 bytes
that fill its 8K are a piece of their own. The layout that shows it also says where its
colours come from: the screen (two colours per cell) and, in multicolour, colour RAM.

A picture saved by a paint program keeps those parts in one block at fixed offsets
(`picture_formats`). When the bitmap sits at a format's bitmap offset and the format's screen
or colour part is itself copied to the screen or colour RAM, the block is split at the
format's offsets (`template`): `derived` when every such part has evidence of its own, else a
guess. FLI formats need per-line `$D018` writes to be considered at all.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from rc64 import kbdata
from rc64.analyze.base import RunContext, StoreView
from rc64.analyze.data.vic import VicConfig, configs
from rc64.analyze.split.common import (
    Region,
    Splitter,
    authority_of,
    code_bytes,
    hex_rows,
    regions,
    row,
    span,
    splitter_types,
)
from rc64.analyze.util import hx, program_mask
from rc64.store.records import Record

BITMAP = 8000
WINDOW = 0x2000
CELL = 8
KIND = {
    "bitmap": "bitmap",
    "screen": "screen_data",
    "colour": "colours",
    "background": "background_colour",
    "border": "border_colour",
    "line_backgrounds": "colours",
    "d018_table": "table",
    "unused": "padding",
}
EVIDENT = ("bitmap", "screen", "colour")  # parts something must be seen to use


class SplitBitmap(Splitter):
    name = "split_bitmap"
    family = "bitmap"
    needs = frozenset({"sink", "copy", "vic_layout_fact"})
    uses = frozenset({"irq_cells", "ins", "irq_handler"})
    produces = splitter_types("bitmap")

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        self.view = view
        self.mask = program_mask(view)
        self.code = code_bytes(view)
        cfgs = [c for c in configs(view, firm=True) if c.has_chars and c.bitmap_mode]
        try:
            formats = kbdata.table("picture_formats")["formats"]
        except kbdata.KBMissing:
            formats = []
        if not self._per_line_d018():
            formats = [f for f in formats if not f.get("fli")]
        self.by_start: dict[tuple[str, int], list[Record]] = {}
        for s in view.of("sink"):
            if s.authority != "inferred":
                self.by_start.setdefault((s.data["kind"], span(s)[0]), []).append(s)
        for g in regions(view, ["bitmap"], merge=False):
            if g.authority == "inferred":
                continue
            shown = [c for c in cfgs if c.cpu_ranges(c.bitmap, 1)[0][0] == g.start]
            lay = self._layout(shown[0]) if shown else None
            mode = "unknown"
            if lay is not None:
                mode = "multicolour" if lay.data.get("mcm") else "hires"
            cites = [*g.ids, *([lay.id] if lay else [])]
            got = self._template(g, formats, mode)
            pre: dict[str, Any] = {"generator": "bitmap", "mode": mode, "bitmap": hx(g.start)}
            if got is not None:
                fmt, base, auth = got
                yield from self._parts(g, fmt, base, auth, cites, pre, mode)
                continue
            if shown and self._free(shown[0].screen, shown[0].screen + 1000):
                pre["screen"] = hx(shown[0].screen)
            colour = [s for (k, _a), ss in self.by_start.items() if k == "colours" for s in ss]
            if (
                mode == "multicolour"
                and len(colour) == 1
                and span(colour[0])[1] - span(colour[0])[0] == 1000
            ):  # noqa: E501
                pre["colour"] = colour[0].data["start"]
            auth = authority_of(view, cites)
            yield from self._plain(g, auth, cites, pre, mode)

    # evidence --------------------------------------------------------------------------------

    def _per_line_d018(self) -> bool:
        model = self.view.artifact("irq_cells") or {}
        return any(0xD018 in cells for cells in model.values())

    def _layout(self, cfg: VicConfig) -> Record | None:
        for v in sorted(self.view.of("vic_layout_fact"), key=lambda r: r.id):
            if (
                v.authority != "inferred"
                and v.data.get("bitmap_mode")
                and v.data.get("bitmap") == hx(cfg.bitmap)
                and v.data.get("screen") == hx(cfg.screen)
            ):
                return v
        return None

    def _free(self, a: int, b: int) -> bool:
        return all(0 <= x <= 0xFFFF and self.mask[x] and x not in self.code for x in range(a, b))

    def _template(
        self, g: Region, formats: list[dict[str, Any]], mode: str
    ) -> tuple[dict[str, Any], int, str] | None:
        """The picture format whose parts lie around the bitmap, its base address, and whether
        every part that is used was seen being used."""
        best: tuple[int, dict[str, Any], int, str] | None = None
        for f in formats:
            if mode != "unknown" and f["mode"] != mode:
                continue
            at = next((p["offset"] for p in f["parts"] if p["role"] == "bitmap"), None)
            if at is None:
                continue
            base = g.start - at
            size = sum(p["size"] for p in f["parts"])
            if base < 0 or not self._free(base, base + size):
                continue
            seen = [
                p["role"]
                for p in f["parts"]
                if p["role"] in EVIDENT and (KIND[p["role"]], base + p["offset"]) in self.by_start
            ]
            need = [p["role"] for p in f["parts"] if p["role"] in EVIDENT]
            if len(seen) < 2:
                continue  # the bitmap alone fits every format
            auth = "derived" if sorted(seen) == sorted(need) else "inferred"
            score = len(seen) * 2 + (1 if auth == "derived" else 0)
            if best is None or score > best[0]:
                best = (score, f, base, auth)
        return (best[1], best[2], best[3]) if best else None

    # records ---------------------------------------------------------------------------------

    def _plain(
        self, g: Region, auth: str, cites: list[str], pre: dict[str, Any], mode: str
    ) -> Iterable[Record]:
        end = min(g.end, g.start + BITMAP)
        n = end - g.start
        rows = [row(CELL, n // CELL, "glyph", mode=mode)] if n >= CELL else []
        yield self.split(g.start, end, "bitmap", rows + hex_rows(n % CELL), auth, cites, [], pre)
        tail = (g.start + BITMAP, g.start + WINDOW)
        if n == BITMAP and self._free(*tail):
            yield self.piece(g.start, end, "bitmap", "vic_window", auth, cites)
            yield self.piece(*tail, "bitmap_tail", "vic_window", auth, cites)
            note = "the rest of the bitmap's 8K: never shown"
            rows = [{**r, "comment": note} for r in hex_rows(WINDOW - BITMAP)]
            yield self.split(*tail, "bitmap_tail", rows, auth, cites)

    def _parts(
        self,
        g: Region,
        fmt: dict[str, Any],
        base: int,
        auth: str,
        cites: list[str],
        pre: dict[str, Any],
        mode: str,
    ) -> Iterable[Record]:
        where = {p["role"]: base + p["offset"] for p in fmt["parts"]}
        for role in ("screen", "colour"):
            if role in where:
                pre[role] = hx(where[role])
        if "background" in where:
            pre["background"] = hx(where["background"])
        for p in fmt["parts"]:
            a, b = base + p["offset"], base + p["offset"] + p["size"]
            kind = KIND[p["role"]]
            own = [s.id for s in self.by_start.get((kind, a), [])]
            common = {"format": fmt["name"], "part": p["role"]}
            yield self.piece(a, b, kind, "template", auth, [*cites, *own], **common)
            if p["role"] == "bitmap":
                rows = [row(CELL, p["size"] // CELL, "glyph", mode=mode)]
                yield self.split(a, b, kind, rows, auth, cites, [], pre, **common)
            elif p["role"] not in ("screen", "colour"):  # (those are `split_screen`'s)
                rows = [{**r, "comment": p["role"].replace("_", " ")} for r in hex_rows(p["size"])]
                yield self.split(a, b, kind, rows, auth, cites, **common)
