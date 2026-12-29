"""The `text_values` pass: the decoded strings of text objects.

One `text_value` per data object of kind `text` or `screen_text`, and per other data object
whose layout has `text` rows. Strings are cut at the object start, at every `piece.text` start
and after each terminator: a layout row the splitter marked `terminator`, else the `split.text`
terminator, else an accessor's (`bit7`: a byte with bit 7 set ends the string), else a final
`$00`. A string's encoding is its first `text` row's, else the `split.text` encoding, else the
detector's guess (`split.text.guess`). A byte that is no character of the encoding is written
`{$XX}`. For the AI stage only: no load or analysis pass reads these records.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from rc64 import encodings
from rc64.analyze.base import Pass, RunContext, StoreView
from rc64.analyze.split.text import guess
from rc64.analyze.util import hx, image, parse_hex
from rc64.load.image import Image
from rc64.store.records import Record, weakest

TEXT_KINDS = ("text", "screen_text")
HIGH_BIT = "high_bit"


def decode_text(data: bytes, encoding: str) -> str:
    """`data` as text under `encoding`; a byte with no character that maps back is `{$XX}`."""
    out = []
    for b in data:
        ch = encodings.char(b, encoding)
        out.append(ch if ch is not None else f"{{${b:02X}}}")
    return "".join(out)


def _rows(layout: dict[str, Any]) -> list[tuple[int, int, dict[str, Any]]]:
    """A layout's rows as (start, end, row), one per repeat."""
    out = []
    at = parse_hex(layout["start"])
    for r in layout["rows"]:
        size = int(r["bytes"])
        for _ in range(int(r["repeat"])):
            out.append((at, at + size, r))
            at += size
    return out


class TextValues(Pass):
    name = "text_values"
    stage = "finish"
    needs = frozenset({"object", "layout"})
    uses = frozenset({"split.text", "piece.text", "accessor", "cand"})
    produces = frozenset({"text_value"})

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        img = image(view)
        layouts = {r.data["object"]: r for r in view.of("layout")}
        splits = [
            (parse_hex(r.data["start"]), parse_hex(r.data["end"]), r) for r in view.of("split.text")
        ]
        pieces = sorted(parse_hex(r.data["start"]) for r in view.of("piece.text"))
        bit7 = {
            parse_hex(a.data["start"]): a.data["terminator"]
            for a in view.of("accessor")
            if a.data.get("size_evidence") == "terminator" and a.data.get("terminator")
        }
        cands = [
            (parse_hex(c.data["start"]), parse_hex(c.data["end"]), c.data["kind"])
            for c in view.of("cand")
            if c.data["kind"] in TEXT_KINDS
        ]
        for o in view.of("object"):
            lay = layouts.get(o.id)
            if o.data.get("class") != "data" or lay is None:
                continue
            rows = _rows(lay.data)
            texty = any(r.get("format") == "text" for _s, _e, r in rows)
            if o.data.get("kind") not in TEXT_KINDS and not texty:
                continue
            s, e = parse_hex(o.data["start"]), parse_hex(o.data["end"])
            over = [r for a, b, r in splits if a < e and s < b]
            enc = self._encoding(img, o, s, e, over, cands)
            term = self._terminator(over, {k: v for k, v in bit7.items() if s <= k < e})
            strings = self._strings(img, s, e, rows, term, [p for p in pieces if s < p < e], enc)
            if not strings:
                continue
            yield self.rec(
                "text_value",
                f"text_value:{o.id}",
                weakest(o.authority, lay.authority),
                {"object": o.id, "strings": strings},
                [o.id, lay.id],
            )

    @staticmethod
    def _encoding(
        img: Image,
        o: Record,
        s: int,
        e: int,
        over: list[Record],
        cands: list[tuple[int, int, str]],
    ) -> str:
        for r in over:
            if r.data.get("encoding"):
                return str(r.data["encoding"])
        kind = next((k for a, b, k in cands if a < e and s < b), None)
        if kind is None:
            kind = "screen_text" if o.data.get("kind") == "screen_text" else "text"
        return guess(kind, bytes(img.read(a) for a in range(s, e)))

    @staticmethod
    def _terminator(over: list[Record], named: dict[int, str]) -> int | str | None:
        """The byte that ends a string (an int), `high_bit`, or None when nothing says."""
        for r in over:
            t = r.data.get("terminator")
            if t:
                return parse_hex(str(t))
        kinds = set(named.values())
        if kinds == {"bit7"}:
            return HIGH_BIT
        if len(kinds) == 1:
            t = next(iter(kinds))
            if t.startswith("$"):
                return parse_hex(t)
        return None

    @staticmethod
    def _strings(
        img: Image,
        s: int,
        e: int,
        rows: list[tuple[int, int, dict[str, Any]]],
        term: int | str | None,
        pieces: list[int],
        enc: str,
    ) -> list[dict[str, Any]]:
        marked = {a for a, _b, r in rows if r.get("comment") == "terminator"}
        if not marked and term is None and img.read(e - 1) == 0:
            term = 0
        cuts = {s, *pieces}
        out = []
        a = s
        while a < e:
            b, ended = a, False
            while b < e and not ended:
                v = img.read(b)
                ended = (
                    b in marked
                    if marked
                    else (term == HIGH_BIT and v >= 0x80) or (isinstance(term, int) and v == term)
                )
                b += 1
                if b in cuts:
                    break
            body_end = b - 1 if ended else b
            text_rows = [r for x, y, r in rows if x < b and a < y and r.get("format") == "text"]
            enc_s = str(text_rows[0].get("encoding") or enc) if text_rows else enc
            item: dict[str, Any] = {
                "start": hx(a),
                "end": hx(b),
                "terminator": "none"
                if not ended
                else (HIGH_BIT if term == HIGH_BIT else f"${img.read(b - 1):02X}"),
                "encoding": enc_s,
                "text": decode_text(bytes(img.read(x) for x in range(a, body_end)), enc_s),
                "rendered": "text" if text_rows else "bytes",
            }
            out.append(item)
            a = b
        return out
