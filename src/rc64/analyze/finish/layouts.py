"""The `layouts` pass: the inside of every data object as rows, and preview parameters.

Splitters describe evidence regions (`split.*`); the partition is `resolve`'s. This pass lays
the split rows over each final data object: units that fit keep their format, a unit the object
boundary cuts becomes a `hex` row of what is left, and every byte no split covers is filled
with `hex` rows of up to 16, so a layout sums to its object's extent by construction. Where two
splits cover the same bytes the one on stronger evidence wins (derived before inferred, then
registry order) and the other is listed under `beat`. Text rows must map back through the
`kick_encodings` table or they become `hex`.

Graphics objects (sprites, charsets, screens, 1,000-byte colour images, bitmaps) also get a
`preview` record (`rc64.analyze.finish.previews`): the parameters a generator needs to draw the
object, never bytes; one that is no picture says why in its layout (`no_preview`).
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from rc64 import encodings
from rc64.analyze.base import Pass, RunContext, StoreView
from rc64.analyze.finish.previews import GENERATOR, Previews, guessed
from rc64.analyze.split.common import FAMILIES, SPLIT_TYPES, Row, fold, hex_rows, row
from rc64.analyze.util import hx, image, parse_hex
from rc64.store.records import Record, weakest

Unit = tuple[int, int, Row, str]  # start, end, row attributes (bytes = the unit), split id


def is_graphic(o: Record) -> bool:
    kind = o.data.get("kind")
    if o.data.get("class") != "data" or kind not in GENERATOR:
        return False
    size = parse_hex(o.data["end"]) - parse_hex(o.data["start"])
    return kind != "colours" or size == 1000


class Layouts(Pass):
    name = "layouts"
    stage = "finish"
    needs = frozenset({"object", "label"})
    uses = SPLIT_TYPES | {"display_use", "copy", "vic_layout_fact", "cand"}
    produces = frozenset({"layout", "preview"})

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        self.view = view
        self.img = image(view)
        splits: list[tuple[tuple[int, int, int], int, int, Record]] = []
        for n, fam in enumerate(FAMILIES):
            for r in view.of(f"split.{fam}"):
                s, e = parse_hex(r.data["start"]), parse_hex(r.data["end"])
                splits.append(((0 if r.authority != "inferred" else 1, n, s), s, e, r))
        splits.sort(key=lambda t: t[0])
        objects = [o for o in view.of("object") if o.data.get("class") == "data"]
        previews = Previews(view, self.img, objects)
        for o in objects:
            s, e = parse_hex(o.data["start"]), parse_hex(o.data["end"])
            over = [r for _k, rs, re_, r in splits if rs < e and s < re_]
            units, used, beat = self._units(s, e, over)
            rows = self._rows(s, e, units)
            cite = [r.id for r in over if r.id in used]
            data: dict[str, Any] = {
                "object": o.id,
                "start": hx(s),
                "end": hx(e),
                "rows": rows,
                "source": cite[0] if cite else "none",
            }
            if len(cite) > 1:
                data["sources"] = cite
            if beat:
                data["beat"] = beat
            auth = weakest("derived", *(r.authority for r in over if r.id in used))
            mine = [r for r in over if r.id in used]
            why = previews.no_picture(o, s, e, mine) if is_graphic(o) else None
            if why is not None:
                data["no_preview"] = why
            yield self.rec("layout", f"layout:{o.id}", auth, data, [o.id, *cite])
            if is_graphic(o) and why is None:
                pre, src = previews.record(o, s, e, mine)
                pa = src.authority if src is not None and not guessed(pre) else "inferred"
                cites = [o.id, *([src.id] if src is not None else [])]
                yield self.rec("preview", f"preview:{o.id}", pa, pre, cites)

    # rows ------------------------------------------------------------------------------------

    def _units(
        self, s: int, e: int, over: list[Record]
    ) -> tuple[list[Unit], set[str], list[dict[str, str]]]:
        """The split units laid over `s`..`e`, best split first."""
        painted: dict[int, str] = {}
        units: list[Unit] = []
        used: set[str] = set()
        beat: list[dict[str, str]] = []
        for r in over:
            at = parse_hex(r.data["start"])
            lost: str | None = None
            for rw in r.data["rows"]:
                size, n = int(rw["bytes"]), int(rw["repeat"])
                attrs = {k: v for k, v in rw.items() if k not in ("bytes", "repeat")}
                first = max(0, (s - at) // size)
                last = min(n, -(-(e - at) // size))
                for k in range(first, last):
                    us, ue = at + k * size, at + (k + 1) * size
                    cs, ce = max(us, s), min(ue, e)
                    if ce <= cs:
                        continue
                    hit = next((painted[a] for a in range(cs, ce) if a in painted), None)
                    if hit is not None:
                        lost = lost or hit
                        continue
                    whole = (cs, ce) == (us, ue)
                    a = dict(attrs) if whole else {"format": "hex", "comment": self._cut(attrs)}
                    units.append((cs, ce, a, r.id))
                    for x in range(cs, ce):
                        painted[x] = r.id
                    used.add(r.id)
                at += size * n
            if lost is not None and r.id not in used:
                w = self.view.get(lost)
                why = (
                    "inferred, below a derived split"
                    if w is not None and w.authority != r.authority
                    else "registry order"
                )
                beat.append({"by": r.id, "kind": r.data["kind"], "lost_to": lost, "reason": why})
        return sorted(units, key=lambda u: u[0]), used, beat

    @staticmethod
    def _cut(attrs: Row) -> str:
        return f"{attrs.get('format', 'hex')} row cut by the object boundary"

    def _rows(self, s: int, e: int, units: list[Unit]) -> list[Row]:
        out: list[Row] = []
        at = s
        for us, ue, attrs, _sid in units:
            out += hex_rows(us - at)
            out += self._checked(us, ue, attrs)
            at = ue
        out += hex_rows(e - at)
        return fold(out)

    def _checked(self, us: int, ue: int, attrs: Row) -> list[Row]:
        """One unit as a row; a text row that does not map back through its encoding is hex."""
        n = ue - us
        fmt = attrs.get("format", "hex")
        extra = {k: v for k, v in attrs.items() if k != "format"}
        if fmt == "text":
            data = bytes(self.img.read(a) for a in range(us, ue))
            if not encodings.roundtrip(data, str(attrs.get("encoding"))):
                return hex_rows(n, comment="text that does not round-trip")
        return [row(n, 1, fmt, **extra)]
