"""The `split_screen` pass: screens and colour images as rows of characters.

- the screen the VIC shows, when it lies in the image: the 1,000-byte matrix, the 16 bytes
  after it that nothing displays, and the 8 sprite pointers, each a piece (`vic_window`);
- a 1,000-byte image copied to a screen or to colour RAM: 25 rows of 40;
- a smaller block read in records of `w` bytes into the screen (a window drawn row by row):
  rows of `w`.

Strings (`split_text`) and tile tables (`split_charset`) are screen data too; they are left to
those passes. The preview names the charset the displaying layout selects.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from rc64.analyze.base import RunContext, StoreView
from rc64.analyze.data.vic import VicConfig, configs
from rc64.analyze.split.charset import tile_stride
from rc64.analyze.split.common import (
    Region,
    Row,
    Splitter,
    authority_of,
    code_bytes,
    hex_rows,
    record_stride,
    regions,
    row,
    span,
    splitter_types,
)
from rc64.analyze.split.text import is_text_screen
from rc64.analyze.util import hx, parse_hex, program_mask
from rc64.store.records import Record

COLS, ROWS = 40, 25
MATRIX = COLS * ROWS
WINDOW = 0x400
POINTERS = 0x3F8
KINDS = ("screen_data", "colours")


def matrix_rows(n: int, width: int = COLS) -> list[Row]:
    out = [row(width, n // width, "hex", width=width)] if n >= width else []
    return out + hex_rows(n % width)


class SplitScreen(Splitter):
    name = "split_screen"
    family = "screen"
    needs = frozenset({"sink", "copy", "vic_layout_fact"})
    uses = frozenset({"accessor", "loop", "ins", "pointer", "xref", "cand", "split.packed"})
    produces = splitter_types("screen")

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        self.view = view
        self.mask = program_mask(view)
        self.code = code_bytes(view)
        self.cfgs = configs(view, firm=True)
        self.layouts = {
            (parse_hex(v.data["bank"]), parse_hex(v.data["screen"])): v
            for v in sorted(view.of("vic_layout_fact"), key=lambda r: r.id)
            if v.data.get("screen") and v.authority != "inferred"
        }
        packed = [span(p) for p in view.of("split.packed")]
        done: list[tuple[int, int]] = []
        for cfg in sorted(self.cfgs, key=lambda c: (c.screen, c.d018)):
            if not cfg.has_screen or any(s == cfg.screen for s, _e in done):
                continue
            got = list(self._window(cfg))
            if got:
                done.append((cfg.screen, cfg.screen + WINDOW))
                yield from got
        for rec in self._images(done + packed):
            done.append(span(rec))
            yield rec
            yield self.piece(
                *span(rec), rec.data["kind"], "vic_window", rec.authority, rec.supports
            )
        for g in regions(view, KINDS):
            a, b = g.start, g.end
            if any(x < b and a < y for x, y in done + packed):
                continue
            if any(is_text_screen(view, s) or tile_stride(view, s) for s in g.sources):
                continue
            width = self._width(g)
            if width is None:
                continue
            shown = {self._shown_by(s) for s in g.sources} - {None}
            pre = self._preview(shown.pop() if len(shown) == 1 else None, g.kind, a)
            if width != COLS:
                pre["width"] = pre["stride"] = width
            yield self.split(
                a,
                b,
                g.kind,
                matrix_rows(b - a, width),
                g.authority,
                g.ids,
                [],
                pre,
                whole=True if g.size == MATRIX and self._one_target(g) else None,
            )

    # the screen the VIC shows -----------------------------------------------------------------

    def _in_image(self, a: int, b: int) -> bool:
        return all(self.mask[x] and x not in self.code for x in range(a, b))

    def _window(self, cfg: VicConfig) -> Iterable[Record]:
        (base, _end), *_ = cfg.cpu_ranges(cfg.screen, WINDOW)
        if not self._in_image(base, base + WINDOW):
            return
        # (the window's own sinks: where the image holds data that is moved away before the
        # screen is shown, `sinks` leaves the window out, and so does this)
        own = sorted(
            (span(s), s.id)
            for s in self.view.of("sink")
            if s.data["kind"] == "screen_data"
            and s.authority != "inferred"
            and base <= span(s)[0] < span(s)[1] <= base + MATRIX
            and any(e.startswith("vic:") for e in s.data["evidence"])
        )
        lay = self.layouts.get((cfg.bank, cfg.screen))
        if not own or lay is None:
            return
        cites = [*(i for _sp, i in own), lay.id]
        auth = authority_of(self.view, cites)
        parts: list[tuple[int, int, str, list[Row], str | None]] = []
        for (a, b), _i in own:
            lead = min(-(a - base) % COLS, b - a)  # up to the next screen row
            rows = hex_rows(lead) + matrix_rows(b - a - lead)
            parts.append((a, b, "screen_data", rows, None))
        parts += [
            (base + MATRIX, base + POINTERS, "screen_unused", hex_rows(POINTERS - MATRIX), None),
            (base + POINTERS, base + WINDOW, "sprite_pointers", [row(1, 8)], "sprite pointers"),
        ]
        for a, b, kind, rows, note in parts:
            if note:
                rows = [{**r, "comment": note} for r in rows]
            pre = self._preview(cfg, kind, a) if kind == "screen_data" else None
            yield self.piece(a, b, kind, "vic_window", auth, cites)
            yield self.split(a, b, kind, rows, auth, cites, [], pre)

    def _images(self, taken: list[tuple[int, int]]) -> Iterable[Record]:
        """A copy of whole pages onto a screen or colour RAM brings more than the 1,000 cells:
        the image ends with them, what the last page brings along is something else."""
        bases = {c.screen: c for c in self.cfgs if c.has_screen}
        for c in sorted(self.view.of("copy"), key=lambda r: (span(r), r.id)):
            a, b = span(c)
            dst, n = parse_hex(c.data["dst"]), int(c.data["len"])
            colours = dst == 0xD800
            if c.authority == "inferred" or not MATRIX < n <= WINDOW or a + MATRIX > b:
                continue
            if not (colours or dst in bases) or not self._in_image(a, a + MATRIX):
                continue
            if any(x < a + MATRIX and a < y for x, y in taken):
                continue
            taken = [*taken, (a, a + MATRIX)]
            kind = "colours" if colours else "screen_data"
            lay = None if colours else self.layouts.get((bases[dst].bank, dst))
            ids = [c.id, *([lay.id] if lay is not None else [])]
            pre = self._preview(bases.get(dst), kind, a)
            yield self.split(
                a, a + MATRIX, kind, matrix_rows(MATRIX), "derived", ids, [], pre, whole=True
            )

    # copied images and windows ----------------------------------------------------------------

    def _width(self, g: Region) -> int | None:
        """40 for a whole screen image (however many copies move it), the record size for a
        window read row by row, None when the run is neither."""
        if not all({"copy", "flow"} & set(s.data["evidence"]) for s in g.sources):
            return None
        if g.size == MATRIX:
            return COLS
        for s in g.sources:
            for i in s.supports:
                acc = self.view.get(i) if i.startswith("acc:") else None
                if acc is None or span(acc) != (g.start, g.end):
                    continue
                w = record_stride(self.view, acc)
                if w is not None and 2 <= w <= COLS and g.size % w == 0 and g.size // w >= 2:
                    return w
        return None

    def _one_target(self, g: Region) -> bool:
        """The copies that move the run move it by one distance and leave no byte of it out: one
        image, however many copies it takes and wherever they overlap."""
        ids = {i for s in g.sources for i in s.supports if i.startswith("copy:")}
        copies = [c for c in map(self.view.get, sorted(ids)) if c is not None]
        moves = {parse_hex(c.data["dst"]) - parse_hex(c.data["src"]) for c in copies}
        moved = {a for c in copies for a in range(*span(c))}
        return len(moves) == 1 and all(a in moved for a in range(g.start, g.end))

    def _shown_by(self, sink: Record) -> VicConfig | None:
        """The one layout whose screen a copy of this sink lands on."""
        found: set[VicConfig] = set()
        for i in sink.supports:
            c = self.view.get(i) if i.startswith("copy:") else None
            if c is None:
                continue
            dst = parse_hex(c.data["dst"])
            found |= {
                cfg
                for cfg in self.cfgs
                if cfg.has_screen and cfg.screen <= dst < cfg.screen + WINDOW
            }
        screens = {c.screen for c in found}
        return sorted(found, key=lambda c: c.d018)[0] if len(screens) == 1 else None

    def _preview(self, cfg: VicConfig | None, kind: str, start: int) -> dict[str, Any]:
        pre: dict[str, Any] = {"generator": "screen", "mode": "unknown"}
        pre["colour" if kind == "colours" else "screen"] = hx(start)
        if cfg is None or not cfg.has_chars or cfg.bitmap_mode:
            return pre
        if cfg.charset_is_rom():
            pre["charset_rom"] = "lower" if cfg.charset & 0x0FFF >= 0x800 else "upper"
        else:
            pre["charset"] = hx(cfg.charset)
        lay = self.layouts.get((cfg.bank, cfg.screen))
        if lay is not None:
            ecm, mcm = lay.data.get("ecm"), lay.data.get("mcm")
            pre["mode"] = "ecm" if ecm else "multicolour" if mcm else "hires"
        return pre
