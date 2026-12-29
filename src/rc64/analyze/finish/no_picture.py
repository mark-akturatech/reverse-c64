"""Why an object of a graphics kind gets no picture: bytes that hold none, and
guesses no run, layout or editor's marker bears out. The reason is kept on the object's layout."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from rc64.analyze.util import parse_hex
from rc64.store.records import Record

if TYPE_CHECKING:
    from rc64.analyze.finish.previews import Previews

CPU_PAGES = 0x0200  # the zero page and the stack hold no graphics
SYSTEM_PAGES = 0x0340  # BASIC's and the KERNAL's work area, up to the first free sprite block
GUESS_FRAMES = 4  # blocks that look like shapes before bytes nothing uses are drawn as some
SCRAP = 64  # bytes a never shown charset area needs to be more than what was left between others


def why_not(pv: Previews, o: Record, s: int, e: int, used: list[Record]) -> str | None:
    """The reason, None when the object is a picture."""
    gen = pv.generator(o)
    by = {str(b) for x in (o.data.get("bounds") or {}).values() for b in x.get("by", [])}
    seen = any(a < e and s < b for w in ("sprites", "glyphs") for a, b, _r in pv.uses[w])
    if s < CPU_PAGES:
        return "the CPU's own pages"
    if o.id not in pv.moves and len(set(pv.bytes_at(s, e))) <= 1:
        return "one value throughout: the program fills it at run time"
    if gen == "sprites" and pv.frames(s, e, used) == 0:
        return "less than one sprite frame"
    if gen in ("charset", "screen") and not seen and _crossed(pv, gen, s, e):
        return "the registers' other bank is the one a run showed"
    if gen == "charset":
        return _no_charset(pv, by, s, e, seen)
    here = [u for u in used if (u.data.get("preview") or {}).get("generator") == gen]
    if gen == "screen" and not here and o.data["kind"] != "colours":
        return None if pv.over("screen", s, e) else "stored to a screen, not shown as one"
    guess = bool(by) and all(b.startswith("cand:") for b in by)
    if gen == "sprites" and guess and not seen:
        return _unseen(pv, by, s, e)
    return None


def _crossed(pv: Previews, gen: str, s: int, e: int) -> bool:
    """The area exists only where the VIC's bank is crossed with a $D018 meant for another bank: the
    run showed that other bank's charset, and nothing at all in this one."""
    facts = [r.data for r in pv.view.of("vic_layout_fact") if r.data["bank"] is not None]
    mine = [
        d
        for d in facts
        if (a := d["charset" if gen == "charset" else "screen"]) is not None
        and s <= parse_hex(a) < e
        and not (gen == "charset" and d["charset_rom"])
    ]
    if not mine or pv.over("screen", s, e):
        return False
    shown = [(a, b) for w in pv.uses.values() for a, b, _r in w]

    def in_use(lo: int, hi: int) -> bool:
        return any(a < hi and lo < b for a, b in shown)

    def twin(d: dict[str, Any]) -> bool:
        return any(
            o["bank"] != d["bank"]
            and (o["vm"], o["cb"]) == (d["vm"], d["cb"])
            and not o["charset_rom"]
            and o["charset"] is not None
            and any(
                parse_hex(o["charset"]) <= a < parse_hex(o["charset"]) + 0x800
                for a, _b, _r in pv.uses["glyphs"]
            )
            for o in facts
        )

    banks = {parse_hex(d["bank"]) for d in mine}
    return not any(in_use(b, b + 0x4000) for b in banks) and any(twin(d) for d in mine)


def _no_charset(pv: Previews, by: set[str], s: int, e: int, seen: bool) -> str | None:
    size = e - s
    if size < 8:
        return "less than one glyph"
    if seen:
        return None
    if size < SCRAP and not any(b.startswith("piece.charset") for b in by):
        return "a scrap of a charset area whose rest is something else, never shown"
    window = [r for r in pv.view.of("sink") if r.id in by and r.authority == "inferred"]
    vic = all(str(x).startswith("vic:") for r in window for x in r.data["evidence"])
    if window and vic and pv.uses["glyphs"]:
        return "a guess: an area the VIC may be set to, and no run showed it"
    guess = bool(by) and all(b.startswith("cand:") for b in by)
    if guess and pv.banks and (s & 0xC000) not in pv.banks:
        return "a guess, in a bank the program never shows"
    return None


def _unseen(pv: Previews, by: set[str], s: int, e: int) -> str | None:
    """A detector's sprites no run showed."""
    if s < SYSTEM_PAGES:
        return "a guess, in the system's work area"
    stored = any(
        "stored" in (r.data.get("params") or {}) for r in map(pv.view.get, by) if r is not None
    )
    if stored:
        return None
    if pv.banks and (s & 0xC000) not in pv.banks:
        return "a guess, in a bank the program never shows"
    pads = {pv.img.read(a) for a in range(s + 63, e, 64)}
    if e - s < GUESS_FRAMES * 64 or len(pads) > 1:
        return "a guess from a few blocks' byte pattern alone"
    return None
