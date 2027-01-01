"""What may go, with the reason, and what the code says about it.

A unit is a run of bytes that goes or stays as one. Its kind:

- `crack`: added by a stage that ran before the program: code only that stage's changed instructions
  lead to, and what an answer or the start screens show to be the crack's. The bytes between two
  such pieces, and blank or unexplained bytes at the edges of a message, belong to it;
- `unexplained`: bytes neither the facts nor an answer explain;
- `filler`: bytes of one value, and what an answer calls left over;
- `unreachable`: code no path leads to and no answer explains;
- `start value`: cells the program uses but always writes first: the place stays, the byte goes.

What the program's own authors left unused goes too, explained or not: the exact source keeps it,
and `docs/REMOVED.md` says what it was. Explained things no answer calls unused stay, with the
reason in that list: the code that reaches them may be one the analysis does not see.
A unit is refused here when the code that stays may reach it, whatever the runs say.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from rc64.ai.data_groups import INDEXED, direct_spans
from rc64.ai.data_groups import exact as knows
from rc64.analyze.util import hx, parse_hex
from rc64.clean.runs import VIDEO, Use
from rc64.clean.scrub import CRACK
from rc64.clean.view import end, spans
from rc64.cpu.decode import branch_target
from rc64.facts import Facts
from rc64.render import settled

# what an answer says of a thing nothing uses, in its name or its purpose
IDLE = re.compile(
    r"\bunused\b|\bleft ?over\b|\b(?:never|not) (?:used|read|called|run|reached)\b"
    r"|\bnothing (?:uses|reads|calls|runs|reaches)\b"
    r"|\bno (?:code|routine|path) (?:uses|reads|calls|runs|reaches|leads)\b",
    re.I,
)
JOIN = 160  # bytes between two pieces of a crack's text that belong to the text
FILL = 256  # so many bytes of one value end a message
LETTERS = 8  # a line of a start screen this long is found again in memory
LOW = 0x0400
SYSTEM = 0x0200  # below it: the zero page and the stack
MADE = ("padding", "buffer", "unused")  # no bytes of the program's own
WHOLE = 255  # cells an index reaches that no instruction limits
ROM = 0xA000  # from here on a ROM may lie over the program's RAM
OPENERS = ("intro", "trainer")  # stages whose screens are a crack's


@dataclass
class Unit:
    start: int
    end: int
    kind: str
    what: str
    why: list[str] = field(default_factory=list)  # the evidence
    names: list[str] = field(default_factory=list)
    refused: str = ""  # why it stays
    only: set[int] = field(default_factory=set)  # cells that need not lie together

    @property
    def cells(self) -> set[int]:
        return self.only or set(range(self.start, self.end))

    def row(self) -> dict[str, Any]:
        return {"start": hx(self.start), "end": hx(self.end), "kind": self.kind, "what": self.what,
                "why": self.why, "names": self.names,
                **({"refused": self.refused} if self.refused else {})}  # fmt: skip


def has_stage(ws_project: dict[str, Any], facts: Facts) -> bool:
    """Something ran before the program and left or changed something in it."""
    prov = ws_project.get("provenance") or {}
    said = [s.get("what") for k in ("stages", "screens") for s in prov.get(k) or []]
    return bool(any(w in OPENERS for w in said) or (prov.get("changes") or {}).get("pokes")
                or facts.of("added_code") or facts.of("earlier_change"))  # fmt: skip


class Finder:
    """`exact`: the facts of the exact program (they know what was added). `facts`: the healed
    one's, whose code is the program's own."""

    def __init__(self, facts: Facts, exact: Facts, project: dict[str, Any], use: Use) -> None:
        self.f, self.exact, self.project, self.use = facts, exact, project, use
        self.sem = facts.semantics
        self.objects = sorted(((parse_hex(o.data["start"]), end(o.data["end"]), o)
                               for o in facts.of("object")), key=lambda t: t[0])  # fmt: skip
        self.names = {parse_hex(r.data["addr"]): str(r.data["name"]) for r in facts.of("label")
                      if r.data["internal"] and r.data["tier"] != "kb"}  # fmt: skip
        self.ins = facts.ins()
        self.crack = has_stage(project, exact)
        self.added = {a for c in exact.of("added_code") for s, e in c.data["ranges"]
                      for a in range(parse_hex(s), end(e))} if self.crack else set()  # fmt: skip
        self.called = {parse_hex(r.data["entry"]) for r in facts.of("routine")}
        self.live = self._live()

    # ---- the code that stays --------------------------------------------------------------------

    def stored(self) -> set[int]:
        """Every byte of the instructions that stay, operands as well, where the program has it."""
        return {self._stored(a) + i for a in self.live for i in range(int(self.ins[a]["len"]))}

    def _live(self) -> set[int]:
        """Instructions a run ran or a path leads to from one that did."""
        to: dict[int, set[int]] = {}
        for r in self.f.of("edge"):
            if r.data.get("dst") and r.data.get("src"):
                to.setdefault(parse_hex(r.data["src"]), set()).add(parse_hex(r.data["dst"]))
        for a, i in self.ins.items():  # (an arm the analysis proves is never taken has no edge)
            if i["mode"] == "rel":
                to.setdefault(a, set()).add(branch_target(a, int(i["op"])))
            elif i["mn"] in ("jmp", "jsr") and i["mode"] == "abs":
                to.setdefault(a, set()).add(int(i["op"]))
            if i["mn"] == "jsr":
                to[a].add(a + 3)
        todo = [a for a in self.ins if a in self.use.ran or self._stored(a) in self.use.ran]
        todo += [parse_hex(r.data["addr"]) for r in self.f.of("entry") if r.data.get("proven")]
        todo += [parse_hex(r.data["target"]) for r in self.f.of("imm_link")]
        todo += [parse_hex(r.data["target"]) for r in self.f.of("address_byte")
                 if r.data.get("target")]  # fmt: skip
        for r in self.f.of("handler_root"):
            todo += [parse_hex(v) for v in (r.data.get("addr"), r.data.get("entry")) if v]
        seen: set[int] = set()
        while todo:
            a = todo.pop()
            if a in seen or a not in self.ins or a in self.added:
                continue
            seen.add(a)
            todo += to.get(a, ())
        return seen

    def _stored(self, a: int) -> int:
        d = self.ins[a]
        return parse_hex(d["stored_at"]) if d.get("stored_at") else a

    def standing(self) -> set[int]:
        """What stays of the memory below the program's usual place: the code there, and the tables
        an answer named that code reads and nothing writes. A run reads the entries of the levels
        it gets to; the others are as much the program's."""
        out = self.stored()
        reads, _writes, maybe = self.reach()
        for s, e, o in self.objects:
            cells = set(range(s, e))
            rec = self.sem.get(o.id) or {}
            if SYSTEM <= s < LOW and o.data["class"] == "data" and rec.get("label") \
                    and settled.kind(self.sem, o.id, o.data.get("kind")) not in MADE \
                    and not self._idle(o.id) and cells & (reads | maybe) \
                    and not cells & self.use.written:  # fmt: skip
                out |= cells
        return out

    def reach(self) -> tuple[set[int], set[int], set[int]]:
        """(cells the live code reads or points at, cells it writes, cells an access with an index
        nobody knows may reach)."""
        reads: set[int] = set()
        writes: set[int] = set()
        maybe: set[int] = set()
        for x in self.f.of("xref"):
            d = x.data
            if parse_hex(d["site"]) not in self.live or d["mode"] in ("imm", "rel"):
                continue
            if d.get("io") == "yes" or d["mn"] in ("jsr", "jmp") and d["mode"] != "ind":
                continue
            hit = {a for lo, hi in direct_spans(self.f, x) for a in range(lo, min(hi, 0x10000))}
            if len(hit) >= WHOLE:  # (an index that can be anything)
                (writes if d["kind"] == "write" else maybe).update(hit)
                continue
            (writes if d["kind"] == "write" else reads).update(hit)
            if d["kind"] != "write" and not knows(self.f, x) and d["mode"] in INDEXED:
                maybe |= {a for lo, hi in d.get("ranges") or []
                          for a in range(parse_hex(lo), end(hi))}  # fmt: skip
        for r in self.f.of("imm_link"):
            if parse_hex(r.data["site"]) in self.live and not r.data.get("io"):
                reads.add(parse_hex(r.data["target"]))
        reads |= {parse_hex(r.data["target"]) for r in self.f.of("address_byte")
                  if r.data.get("target")}  # fmt: skip
        chips = set(range(0xD000, 0xE000))  # (the RAM below them: what the runs say)
        return reads - chips, writes - chips, maybe - chips

    # ---- the crack ------------------------------------------------------------------------------

    def _said(self, oid: str) -> str:
        rec = self.sem.get(oid) or {}
        head = str(rec.get("header") or "").split("\nNotes:")[0]
        return " ".join(str(rec.get(k) or "") for k in ("label", "purpose")).replace("_", " ") \
            + " " + head  # fmt: skip

    def _screens(self) -> list[tuple[int, int]]:
        """Where memory still holds a line of a screen shown before the program."""
        mem = bytes(self.f.image.read(a) & 0x7F for a in range(0x10000))
        plain = "".join(chr(b + 64) if 1 <= b <= 26 else chr(b) if 32 <= b < 91 else "\0"
                        for b in mem)  # fmt: skip
        out = []
        prov = self.project.get("provenance") or {}
        for s in prov.get("screens") or []:
            if not s.get("before_start") or s.get("what") not in OPENERS:
                continue
            for ln in s.get("text") or []:
                want = re.sub(r"\s+", " ", ln).strip()
                if sum(c.isalpha() for c in want) >= LETTERS:
                    at = plain.find(want)
                    if at >= 0:
                        out.append((at, at + len(want)))
        return out

    def crack_units(self) -> list[Unit]:
        if not self.crack:
            return []
        shown = self._screens()
        mine: dict[int, tuple[int, int, str]] = {}
        for s, e, o in self.objects:
            if o.data["class"] == "code" and self.live & set(range(s, e)):
                continue
            said = CRACK.search(self._said(o.id)) is not None and not self._used(s, e)
            on = any(a < e and s < b for a, b in shown) and not self._used(s, e)
            if said:
                mine[s] = (s, e, "an answer says it is the crack's and nothing uses it")
            elif on:
                mine[s] = (s, e, "it holds a line of a screen shown before the program")
        for s, e in spans(self.added):
            mine.setdefault(s, (s, e, "only the instructions the crack changed lead to it"))
        took = {a for s, e, _w in mine.values() for a in range(s, e)}
        took |= self._message(took)
        took |= self._beside()
        took |= self._only_from(took)
        out = []
        for s, e in spans(took):
            why = [w for a, _b, w in sorted(mine.values()) if s <= a < e]
            out.append(Unit(s, e, "crack", self._what(s, e), list(dict.fromkeys(why)),
                            self._names(s, e)))  # fmt: skip
        return out

    def _used(self, s: int, e: int) -> bool:
        return any(a in self.use.used for a in range(s, e))

    def _loose(self, s: int, e: int, o: Any) -> bool:
        """Nobody explained the object and nothing touches it."""
        kind = settled.kind(self.sem, o.id, None)
        known = kind not in (None, "unused") or (self.sem.get(o.id) or {}).get("header") \
            and kind != "unused"  # fmt: skip
        return not (known or o.data["class"] == "code" or self._used(s, e)
                    or any(a in self.use.written for a in range(s, e)))  # fmt: skip

    def _message(self, took: set[int]) -> set[int]:
        """The loose bytes between the pieces of a message and at its two ends."""
        more: set[int] = set()
        text = {a for s, e, o in self.objects if s in took and o.data["class"] != "code"
                for a in range(s, e)}  # fmt: skip
        i, n = 0, len(self.objects)
        while i < n:
            j = i
            while j < n and (j == i or self.objects[j - 1][1] == self.objects[j][0]) \
                    and (self.objects[j][0] in text or self._short(*self.objects[j])):  # fmt: skip
                j += 1
            run = self.objects[i:j]
            pieces = [k for k, (s, _e, _o) in enumerate(run) if s in text]
            if len(pieces) > 1:
                for s, e, _o in run:
                    more |= set(range(s, e))
            i = max(j, i + 1)
        return more

    def _short(self, s: int, e: int, o: Any) -> bool:
        blank = len({self.f.image.read(a) for a in range(s, e)}) == 1
        return self._loose(s, e, o) and e - s < (FILL if blank else JOIN)

    def _beside(self) -> set[int]:
        """Unexplained things behind the crack's code, up to the first the program has a use for:
        the code of the cheats nobody asked for."""
        out: set[int] = set()
        for _s, last in spans(self.added):
            for s, e, o in self.objects:
                if s < last < e and not self._used(s, e) and self._dead(s, e) >= set(range(s, e)):
                    out |= set(range(s, e))  # (one thing with the crack's code in it)
                    last = e
                    continue
                if s != last:
                    continue
                told = any((self.sem.get(f"{k}:{hx(s)}") or {}).get("purpose") for k in "rcul")
                dead = o.data["class"] == "code" and self._dead(s, e) == set(range(s, e))
                if told or not (dead or self._short(s, e, o)):
                    break
                out |= set(range(s, e))
                last = e
        return out

    def _only_from(self, took: set[int]) -> set[int]:
        """Data beside the crack's code that nothing but that code reads or writes."""
        reads, writes, _maybe = self.reach()
        sites = [x for x in self.exact.of("xref") if parse_hex(x.data["site"]) in took]
        hit = {
            a
            for x in sites
            if x.data["mode"] not in ("imm", "rel") and not x.data.get("io")
            for lo, hi in direct_spans(self.exact, x)
            for a in range(lo, min(hi, 0x10000))
        }
        out: set[int] = set()
        for s, e, o in self.objects:
            cells = set(range(s, e))
            if s < LOW or o.data["class"] == "code" or cells <= took or not cells & hit:
                continue
            if not cells & (reads | writes | self.use.used | self.use.written):
                out |= cells
        return out

    # ---- the rest -------------------------------------------------------------------------------

    def by(self, site: int) -> str:
        """The routine an instruction stands in, by name."""
        block = next((b.data["start"] for b in self.f.of("block") if hx(site) in b.data["ins"]), "")
        for r in self.f.of("routine"):
            if block in r.data["blocks"]:
                return self.names.get(parse_hex(r.data["entry"]), "the program")
        return "the program"

    def reader(self, s: int, e: int) -> str:
        """The first routine with an access that may reach the range."""
        for x in self.f.of("xref"):
            d = x.data
            if d["kind"] == "write" or d["mode"] in ("imm", "rel") or d["mn"] == "jsr" \
                    or parse_hex(d["site"]) not in self.live:  # fmt: skip
                continue
            hit = [(parse_hex(lo), end(hi)) for lo, hi in d.get("ranges") or []]
            if any(lo < e and s < hi for lo, hi in [*hit, *direct_spans(self.f, x)]):
                return self.by(parse_hex(d["site"]))
        return "the program"

    def _readers(self, still: set[int]) -> Iterable[Unit]:
        """What nobody explained and the program uses: it stays, with who uses it."""
        told = {a for a in still if (self.sem.get(f"v:{hx(a)}") or {}).get("purpose")}
        for a, b in spans(still - told):
            who = [self.use.by[c] for c in range(a, b) if c in self.use.by]
            says = f"May be read by {self.reader(a, b)}."
            if who:
                names = ["the video chip" if w == VIDEO else self.by(w) for w in dict.fromkeys(who)]
                says = f"Used by {' and '.join(list(dict.fromkeys(names))[:2])}."
            yield Unit(a, b, "unexplained", f"{b - a} bytes", refused=says)

    def used_by(self, u: Unit, sites: list[int]) -> str:
        """The line for a unit whose bytes the test showed to be used."""
        who = list(dict.fromkeys(self.by(a) for a in sites)) or ["the program"]
        return f"Used by {' and '.join(who[:2])}."

    def _names(self, s: int, e: int) -> list[str]:
        return [n for a, n in sorted(self.names.items()) if s <= a < e]

    def _what(self, s: int, e: int) -> str:
        """What the range held, by its named things, for the list of what went."""
        said = []
        for a, _b, o in self.objects:
            if s <= a < e:
                text = str((self.sem.get(o.id) or {}).get("purpose") or "")
                r = self.sem.get(f"r:{hx(a)}") or {}
                text = text or str(r.get("purpose") or "")
                if text and text not in said:
                    said.append(text)
        return " ".join(said) or f"{e - s} bytes"

    def _blank(self, s: int, e: int) -> bool:
        return len({self.f.image.read(a) for a in range(s, e)}) == 1

    def rest(self, took: set[int]) -> Iterable[Unit]:
        """Every other unit, `start value`s among them."""
        reads, writes, maybe = self.reach()
        reads = reads - took
        aims = {parse_hex(r.data["target"]) for t in ("imm_link", "address_byte")
                for r in self.f.of(t) if r.data.get("target")}  # fmt: skip
        banks = {a >> 14 for a in self.use.shown}
        seen = {
            a
            for r in self.f.of("pin")
            if r.data["reason"] == "vic"
            for a in range(parse_hex(r.data["start"]), end(r.data["end"]))
            if a >> 14 in banks
        }
        # (between a screen's 1000 characters and the sprite pointers behind it the VIC reads none)
        seen -= {a for a in seen if a & 0x3FF in range(1000, 1016) and a not in self.use.shown
                 and {a & ~0x3FF, a | 0x3FF} <= seen}  # fmt: skip
        low: set[int] = set()
        stays = self.standing()
        # the object in front: a table read through a pointer may go on behind it
        before: tuple[int, int, Any] | None = None
        for s, e, o in self.objects:
            cells = set(range(s, e)) - took
            aimed = before is not None and before[1] == s and before[2].data["class"] == "data" \
                and any(before[0] <= a < s for a in aims)  # fmt: skip
            before_, before = before, (s, e, o)
            if not cells:
                continue
            if s < LOW:
                low |= {a for a in cells - stays if a not in self.use.used
                        and (a in self.use.written or a not in reads)}  # fmt: skip
                continue
            if o.data["class"] == "code":
                yield from self._code(s, e, o, cells)
                continue
            rec = self.sem.get(o.id) or {}
            kind = settled.kind(self.sem, o.id, None)
            idle = kind == "unused" or self._idle(o.id) \
                and not cells & (self.use.used | self.use.written | reads | maybe)  # fmt: skip
            if not idle and s >= 0xD000 and e <= 0xE000 and rec.get("label") \
                    and not cells & (self.use.used | self.use.written):  # fmt: skip
                yield self._unset(cells, "its name is the chips' place, not the memory's beneath")
                continue
            loose = idle or (kind is None and not rec.get("header"))
            blank = self._blank(s, e)
            wrote = (cells & (self.use.written | writes)) - self.use.used
            still = cells & (self.use.used | (reads - self.use.written))
            wrote -= still
            if still and not blank or not loose:
                left = cells - wrote
                if kind == "sprites":  # (the VIC reads 63 of a sprite's 64 bytes)
                    left = {a for a in left if (a - s) % 64 != 63}
                if not still and not left:
                    yield self._unset(cells, "a buffer the program fills before it reads it")
                elif loose:
                    yield from self._readers(left)
                continue
            if wrote:
                yield self._unset(wrote, "written before anything reads it")
            yield from self._readers(still)
            tail = self.names.get(before_[0], "the data") if aimed and before_ else ""
            # (what an answer calls unused is shown only where a run showed it: the tests say)
            lit = seen & self.use.shown if idle else seen
            for a, b in spans(cells - still - wrote):
                span = set(range(a, b))
                doubt = span & maybe
                if blank and not self.f.image.read(a):
                    doubt -= {c for x, y in spans(doubt) if self._alone(x, y, took | span)
                              for c in range(x, y)}  # fmt: skip
                for x, y in [
                    *spans(span - doubt - lit),
                    *spans(doubt - lit),
                    *spans(span & lit),
                ]:
                    u = Unit(x, y, "filler" if blank else "unused" if idle else "unexplained",
                             self._text(x, y, o, blank), ["no run and no instruction touches it"],
                             self._names(x, y))  # fmt: skip
                    if x in lit:
                        u.refused = "Part of the memory the video chip shows graphics from."
                    elif x in doubt and not idle:  # (an answer calls it unused: the tests say)
                        u.refused = (f"May be read by {self.reader(x, y)}, as the end of a table "
                                     "in front of it.")  # fmt: skip
                    elif tail and not idle and x == s and y - x < FILL:
                        u.refused = f"The end of {tail}, which is read through a pointer."
                    elif blank and span & maybe:
                        u.why = ["no run touches it; a pointer may lead there, to zeros that "
                                 "stand alone"]  # fmt: skip
                    yield u
        yield from self._bare(took, maybe | seen)
        if low:
            yield self._unset(low, "no run uses the value it starts with, or code no run ran "
                                   "reads a cell the program writes")  # fmt: skip

    def _alone(self, a: int, b: int, took: set[int]) -> bool:
        """Nothing that stays touches the range: what is there then is free memory."""
        img = self.f.image
        return all(not img.loaded(c) or c in took for c in (a - 1, b) if 0 <= c < 0x10000)

    def _bare(self, took: set[int], doubt: set[int]) -> Iterable[Unit]:
        """Memory a snapshot holds and nothing refers to: no object covers it."""
        img = self.f.image
        held = {a for a in range(LOW, 0x10000) if img.loaded(a)} - took
        for s, e, _o in self.objects:
            held.difference_update(range(s, e))
        for a, b in spans(held - self.use.used - self.use.written - doubt):
            blank = self._blank(a, b)
            many = f"{b - a} bytes"
            yield Unit(a, b, "filler" if blank else "unexplained",
                       f"{many} of ${img.read(a):02X}" if blank else f"{many} nothing explains",
                       ["nothing refers to it and no run touches it"])  # fmt: skip

    def _text(self, a: int, b: int, o: Any, blank: bool) -> str:
        said = str((self.sem.get(o.id) or {}).get("purpose") or "")
        if said:
            return said
        n = b - a
        many = f"{n} byte{'s' if n > 1 else ''}"
        return f"{many} of ${self.f.image.read(a):02X}" if blank else f"{many} nothing explains"

    def _unset(self, cells: set[int], why: str) -> Unit:
        """Cells of one use as one unit (they need not lie together: `spans` of the state)."""
        return Unit(min(cells), max(cells) + 1, "start value", f"{len(cells)} cells", [why],
                    only=cells)  # fmt: skip

    def _dead(self, s: int, e: int) -> set[int]:
        """The bytes of a code object no path leads to and no run used."""
        live = {self._stored(a) + i for a in self.live if s <= self._stored(a) < e
                for i in range(int(self.ins[a]["len"]))}  # fmt: skip
        return set(range(s, e)) - live - self.use.used - self.use.written

    def _code(self, s: int, e: int, o: Any, cells: set[int]) -> Iterable[Unit]:
        if s >= ROM and s in self.called and self._blank(s, e) and not cells & self.use.used:
            yield self._unset(cells, "the KERNAL's or BASIC's ROM lies over it when it is called")
            return
        for a, b in spans(self._dead(s, e) & cells):
            keys = [f"{k}:{hx(x)}" for x in range(a, b) for k in "rcul"]
            told = [k for k in keys for r in [self.sem.get(k) or {}]
                    if r.get("purpose") or r.get("header")]  # fmt: skip
            rec = self.sem.get(told[0]) or {} if told else {}
            what = str(rec.get("purpose") or str(rec.get("header") or "").split("\n")[0]
                       or f"{b - a} bytes of code no path leads to")  # fmt: skip
            u = Unit(a, b, "unreachable", what,
                     ["no run ran it; no jump, call, table or pointer names it"],
                     self._names(a, b))  # fmt: skip
            if told and not any(IDLE.search(self._said(k)) for k in told):
                u.refused = "An answer says what it is for; no path to it was found."
            yield u

    def _idle(self, key: str) -> bool:
        """An answer calls the thing unused."""
        rec = self.sem.get(key) or {}
        said = " ".join(str(rec.get(k) or "") for k in ("label", "purpose")).replace("_", " ")
        return IDLE.search(said) is not None
