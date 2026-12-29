"""The `placement` pass: what must keep its address and why, and which bytes nobody uses.

`pin` ({start, end, reason, why}); reasons:

- `stub`: BASIC starts the program there;
- `low`, `io`, `vector`, `cartridge`: memory whose place the machine gives;
- `vic`: a screen, character set, bitmap or sprite the VIC reads where it lies, from the static
  layouts and from what the runs showed;
- `page`: data whose pointer the program treats by pages; any page boundary would do.

`free_space` ({start, end}): at least `FREE_MIN` zero bytes of padding, unexplained data or
memory no object covers, that no run, no static access and no address reaches. It rests on the runs
of `rc64 relocate find`: without them a buffer filled through a pointer would look free, so there
is none. In a snapshot, whose memory is full, `spare` marks bytes nothing explains and nothing
touched, whatever they hold: the source keeps them, a moved program may go over them.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from rc64.analyze.base import Pass, RunContext, StoreView
from rc64.analyze.util import hx, image, parse_hex
from rc64.relocate import evidence
from rc64.store.records import Record

FREE_MIN = 16
SPARE_MIN = 64
LOW = 0x0400  # below: zero page, stack, system area
SCREEN, CHARSET, BITMAP = 0x0400, 0x0800, 0x2000
SPRITE = 64
GRAPHICS = ("sprites", "charset", "bitmap")


def _hex(s: Any) -> int:
    return parse_hex(str(s))


def _end(s: Any) -> int:
    return parse_hex(str(s)) or 0x10000


class Placement(Pass):
    name = "placement"
    stage = "finish"
    needs = frozenset({"object", "ins"})
    uses = frozenset({"address_byte", "imm_link", "xref", "vic_layout_fact", "vic_sprite",
                      "display_use"})  # fmt: skip
    produces = frozenset({"pin", "free_space"})

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        img = image(view)
        got = evidence.of(ctx)
        self.objects = sorted((_hex(o.data["start"]), _end(o.data["end"]), o)
                              for o in view.of("object"))  # fmt: skip
        kept: list[tuple[int, int]] = []
        out: dict[tuple[str, int, int], tuple[str, set[str]]] = {}
        for s, e, reason, why, ids in [
            *self._machine(img),
            *self._vic(view, got),
            *self._pages(got),
        ]:
            kept.append((s, e))
            for a, b in _loaded(img, s, e):
                out.setdefault((reason, a, b), (why, set()))[1].update(ids)
        for (reason, a, b), (why, sup) in sorted(out.items()):
            data = {"start": hx(a), "end": hx(b), "reason": reason, "why": why}
            yield self.rec("pin", f"pin:{reason}:{hx(a)}-{hx(b)}", "derived", data, sup)
        if got is not None:
            yield from self._free(view, img, got, kept)

    # ---- pins ---------------------------------------------------------------------------------

    def _machine(self, img: Any) -> Iterable[tuple[int, int, str, str, list[str]]]:
        if img.cart is not None:
            yield 0x8000, 0x10000, "cartridge", "cartridge memory", []
        yield 0, LOW, "low", "zero page, stack and system area", []
        yield 0xD000, 0xE000, "io", "RAM under the chip registers", []
        yield 0xFFFA, 0x10000, "vector", "the processor's vectors", []
        for s, e, o in self.objects:
            if o.data.get("kind") in ("basic_stub", "basic_program"):
                yield s, e, "stub", "BASIC starts the program here", [o.id]

    def _vic(
        self, view: StoreView, got: dict[str, Any] | None
    ) -> Iterable[tuple[int, int, str, str, list[str]]]:
        out: dict[tuple[int, int], tuple[str, list[str]]] = {}
        banks: set[int] = set()

        def add(s: int, n: int, what: str, rid: str) -> None:
            out.setdefault((s, s + n), (what, []))[1].append(rid)

        for r in view.of("vic_layout_fact"):
            d = r.data
            if d.get("weak"):
                continue
            if not d.get("seed") and d["bank"]:  # (None: the bank could not be told)
                banks.add(_hex(d["bank"]))
            for key, n, what in (("screen", SCREEN, "a screen"), ("charset", CHARSET, "characters"),
                                 ("bitmap", BITMAP, "a bitmap")):  # fmt: skip
                if d.get(key) and not (key == "charset" and d.get("charset_rom")):
                    add(_hex(d[key]), n, what, r.id)
        for r in view.of("vic_sprite"):
            for a in r.data.get("shapes") or []:
                add(_hex(a), SPRITE, "sprites", r.id)
        for r in view.of("display_use"):
            if r.data["what"] == "sprites" and _hex(r.data["start"]) & 0xC000 in banks:
                add(_hex(r.data["start"]) & ~63, SPRITE, "sprites", r.id)
        code = bytearray(0x10000)
        for s, e, o in self.objects:
            if o.data["class"] == "code":
                code[s:e] = b"\x01" * (e - s)
        # (a layout on code: of its characters only those a run showed are graphics)
        wrong = {(s, e) for s, e in out if sum(code[s:e]) * 2 > e - s}
        # graphics that lie in a bank the program shows, seen on the screen or not
        read = {b for x in view.of("xref") if x.data["mode"] == "abs"
                for lo, hi in x.data["ranges"] for b in range(_hex(lo), _end(hi))}  # fmt: skip
        for s, e, o in self.objects:
            if any(a <= s < b for a, b in wrong):
                continue
            if o.data.get("kind") in GRAPHICS and s & 0xC000 in banks and s not in read:
                add(s, e - s, "graphics", o.id)
        for lo, hi, what in got.get("shown", []) if got else []:
            wrong.discard((_hex(lo), _end(hi)))
            out.setdefault((_hex(lo), _end(hi)), (what, []))
        for (s, e), (what, ids) in sorted(out.items()):
            if (s, e) in wrong:
                continue
            yield s, min(e, 0x10000), "vic", f"the VIC reads {what} here", ids

    def _pages(self, got: dict[str, Any] | None) -> Iterable[tuple[int, int, str, str, list[str]]]:
        if got is None:
            return
        for p in got["pairs"]:
            if p["lo"] is None:
                yield (
                    _hex(p["target"]),
                    _hex(p["last"]) + 1,
                    "page",
                    "its address is used by page",
                    [],
                )
        for d in got["ends"]:
            t = _hex(d["target"])
            yield t, t + int(d["plus"]), "page", "its end is compared by page", []

    # ---- bytes nobody uses --------------------------------------------------------------------

    def _free(
        self, view: StoreView, img: Any, got: dict[str, Any], kept: list[tuple[int, int]]
    ) -> Iterable[Record]:
        seen = evidence.cells(got["ran"]) | evidence.cells(got["touched"])
        named = {_hex(r.data["target"]) for t in ("address_byte", "imm_link") for r in view.of(t)}
        named |= {int(r.data["op"]) for r in view.of("ins") if r.data.get("op") is not None}
        used = seen | named
        for x in view.of("xref"):
            if x.data["mode"] in ("abs", "zp"):
                for lo, hi in x.data["ranges"]:
                    used |= set(range(_hex(lo), _end(hi)))
        taken = bytearray(0x10000)
        for s, e, o in self.objects:
            if o.data["class"] == "code" or o.data.get("kind") not in ("padding", None):
                taken[s:e] = b"\x01" * (e - s)
        for s, e in kept:  # (a buffer walked by page is used, also where no run came by)
            taken[s:e] = b"\x01" * (e - s)
        for p in got["pairs"]:  # (what one pointer walked over is one thing, gaps included)
            t, last = _hex(p["target"]), _hex(p["last"])
            taken[t : last + 1] = b"\x01" * max(0, last + 1 - t)
        for t in named - seen:  # (something no run read begins here: how long is it?)
            a = t + 1
            while a < 0x10000 and a not in used and not taken[a]:
                taken[a] = 1
                a += 1
        a = LOW
        while a < 0x10000:
            if taken[a] or a in used or not img.loaded(a):
                a += 1
                continue
            b = a
            while b < 0x10000 and not taken[b] and b not in used and img.loaded(b):
                b += 1
            # (zeros only: a run of another value may be the end of a table, `$06` for every colour)
            runs = [r for r in _equal(img, a, b) if r[1] - r[0] >= FREE_MIN and not img.read(r[0])]
            for s, e in runs:
                data: dict[str, Any] = {"start": hx(s), "end": hx(e)}
                yield self.rec("free_space", f"free_space:{hx(s)}", "inferred", data)
            edges = [a, *(x for r in runs for x in r), b]
            for s, e in zip(edges[::2], edges[1::2], strict=True):
                if img.whole_memory and e - s >= SPARE_MIN:
                    data = {"start": hx(s), "end": hx(e), "spare": True}
                    yield self.rec("free_space", f"free_space:{hx(s)}", "inferred", data)
            a = b


def _equal(img: Any, s: int, e: int) -> Iterable[tuple[int, int]]:
    """[s, e) as runs of one value."""
    a = s
    while a < e:
        b = a
        while b < e and img.read(b) == img.read(a):
            b += 1
        yield a, b
        a = b


def _loaded(img: Any, s: int, e: int) -> Iterable[tuple[int, int]]:
    a = s
    while a < e:
        if not img.loaded(a):
            a += 1
            continue
        b = a
        while b < e and img.loaded(b):
            b += 1
        yield a, b
        a = b
