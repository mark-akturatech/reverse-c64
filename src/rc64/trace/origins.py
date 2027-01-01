"""Where the addresses a program uses come from.

`Tracer` runs the program on the timed machine and follows every byte back to the bytes of the
image it was made from: a value loaded from the image carries the address it was loaded from, a
copy carries it on, arithmetic joins the origins of what it joins. Where the program uses a value
as an address, the origins of its low and its high byte are noted with the address used:

- a pointer in zero page (`lda (ptr),y`, `jmp (vector)`, an interrupt vector);
- an operand the program wrote before it ran the instruction (`lda $FFFF,x` patched);
- a return address the program pushed itself (`rts` as a jump);
- a comparison of a value whose origin is such a byte with another one.

An operand that is still the image's own bytes needs no note: the source writes it as a label.
Addresses the machine makes itself (a `jsr`'s return address) have no origin: they move with the
code. The run covers what it executes and nothing else.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from rc64.trace.shown import Span, Watching

Tag = frozenset[int]
NONE: Tag = frozenset()
MOST = 12  # origins a value may carry: past it, it is a sum over many bytes and no address
SUM: Tag = frozenset((-1,))  # such a sum: what is added to it next is no address either
_LOAD = {"lda": "a", "ldx": "x", "ldy": "y", "lax": "ax"}
_STORE = {"sta": "a", "stx": "x", "sty": "y"}
_JOIN = ("adc", "sbc", "ora", "and", "eor")
_COPY = {"tax": ("a", "x"), "tay": ("a", "y"), "txa": ("x", "a"), "tya": ("y", "a")}
_COMPARE = {"cmp": "a", "cpx": "x", "cpy": "y"}


def join(a: Tag, b: Tag) -> Tag:
    """The origins of a value made from two."""
    t = a | b
    return SUM if len(t) > MOST or t >= SUM else t


@dataclass
class Use:
    """One way an instruction used an address: from which bytes, over which addresses."""

    kind: str  # pointer | vector | operand | return
    site: int
    lo: Tag
    hi: Tag
    bases: set[int] = field(default_factory=set)  # the address itself, before the index
    first: int = 0xFFFF
    last: int = 0
    count: int = 0


@dataclass
class Compare:
    site: int
    left: Tag  # the register's origins
    right: Tag  # the operand's
    pairs: set[tuple[int, int]] = field(default_factory=set)  # (register, operand) values seen


class Tracer(Watching):
    def __init__(self, *args: Any, **kw: Any) -> None:
        super().__init__(*args, **kw)
        self.tag: dict[int, Tag] = {}  # RAM cell -> origins; absent: the image's own byte
        self.reg: dict[str, Tag] = {"a": NONE, "x": NONE, "y": NONE}
        self.uses: dict[tuple[str, int, Tag, Tag], Use] = {}
        self.compares: dict[tuple[int, Tag, Tag], Compare] = {}
        self.again: set[int] = set()  # bytes added again to what holds them: a distance, no half
        self.shown: Counter[Span] = Counter()  # what the VIC read for its pictures: looks

    def showed(self, now: list[Span]) -> None:
        self.shown.update(now)

    # ---- tags -----------------------------------------------------------------------------------

    def origin(self, a: int) -> Tag:
        a &= 0xFFFF
        got = self.tag.get(a)
        if got is not None:
            return got
        if self.pages[a >> 12] not in ("ram", "roml", "romh"):
            return NONE  # a chip register or the system's ROM
        return frozenset((a,)) if self.loaded[a] else NONE

    def _put(self, a: int, t: Tag) -> None:
        a &= 0xFFFF
        if not (0xD000 <= a < 0xE000 and self.pages[0xD] == "io"):
            self.tag[a] = t

    def _use(self, kind: str, site: int, lo: Tag, hi: Tag, base: int, at: int) -> None:
        lo, hi = NONE if lo == SUM else lo, NONE if hi == SUM else hi
        if not lo and not hi:
            return
        if self.pages[base >> 12 & 15] not in ("ram", "roml", "romh"):
            return  # (into a ROM or a chip: not the program's RAM under it)
        u = self.uses.get((kind, site, lo, hi))
        if u is None:
            u = self.uses[kind, site, lo, hi] = Use(kind, site, lo, hi)
        u.count += 1
        if len(u.bases) < 64:
            u.bases.add(base)
        u.first, u.last = min(u.first, at), max(u.last, at)

    def _patched(self, pc: int, op: int, ea: int) -> None:
        """The operand of the instruction at `pc` as an address, when the program wrote it."""
        if (pc + 1 in self.tag or pc + 2 in self.tag) and self.pages[pc >> 12] == "ram":
            self._use("operand", pc, self.origin(pc + 1), self.origin(pc + 2), op, ea)

    # ---- one instruction ------------------------------------------------------------------------

    def irq(self) -> str | None:
        ends = (self.origin(0xFFFE), self.origin(0xFFFF))
        src = super().irq()
        if src is not None:
            for i in (1, 2, 3):  # (what the CPU pushed)
                self.tag[0x100 + (self.sp + i & 0xFF)] = NONE
            self._use("vector", 0xFFFE, *ends, self.pc, self.pc)
        return src

    def step(self) -> Any:
        pc, sp = self.pc, self.sp
        ins = self.fetch()
        mn, mode, op = ins.info.mnemonic, ins.info.mode, ins.operand or 0
        reg = self.reg
        src = NONE  # the origins of what the instruction reads
        ea: int | None = None
        if mode == "imm":
            src = NONE if mn == "and" else self.origin(pc + 1)  # (a mask is never half of one)
        elif mode in ("zp", "zpx", "zpy"):
            ea = op if mode == "zp" else op + (self.x if mode == "zpx" else self.y) & 0xFF
        elif mode in ("abs", "abx", "aby"):
            ea = op + {"abs": 0, "abx": self.x, "aby": self.y}[mode] & 0xFFFF
            self._patched(pc, op, ea)
        elif mode in ("izy", "izx", "ind"):
            if mode == "ind":
                p, q = op, op & 0xFF00 | op + 1 & 0xFF
                self._patched(pc, op, op)
            else:
                p = op + (self.x if mode == "izx" else 0) & 0xFF
                q = p + 1 & 0xFF
            base = self.mem[p] | self.mem[q] << 8  # (no read: the run's own notes stay)
            ea = base + (self.y if mode == "izy" else 0) & 0xFFFF
            kind = "vector" if mode == "ind" else "pointer"
            self._use(kind, pc, self.origin(p), self.origin(q), base, ea)
        if (mn in _LOAD or mn in _JOIN or mn in _COMPARE) and ea is not None:
            src = self.origin(ea)
        if mn in _COMPARE:
            left = reg[_COMPARE[mn]]
            if left and src and left != src and SUM not in (left, src):
                c = self.compares.get((pc, left, src))
                if c is None:
                    c = self.compares[pc, left, src] = Compare(pc, left, src)
                if len(c.pairs) < 64:
                    c.pairs.add((getattr(self, _COMPARE[mn]), op if mode == "imm" else -1))
        lo = hi = NONE
        if mn == "rts" and sp < 0xFE:
            lo, hi = self.origin(0x101 + sp), self.origin(0x102 + sp)
        done = super().step()
        if mn in _LOAD:
            for r in _LOAD[mn]:
                reg[r] = src
        elif mn in _STORE:
            assert ea is not None
            self._put(ea, reg[_STORE[mn]])
        elif mn in _JOIN:
            if mn in ("adc", "sbc") and src != SUM and src <= reg["a"]:
                self.again |= src
            reg["a"] = join(reg["a"], src)
        elif mn in _COPY:
            a, b = _COPY[mn]
            reg[b] = reg[a]
        elif mn == "tsx":
            reg["x"] = NONE
        elif mn == "pha":
            self.tag[0x100 + sp] = reg["a"]
        elif mn == "php":
            self.tag[0x100 + sp] = NONE
        elif mn == "pla":
            reg["a"] = self.origin(0x101 + sp if sp < 0xFF else 0x100)
        elif mn == "jsr":
            self.tag[0x100 + sp] = self.tag[0x100 + (sp - 1 & 0xFF)] = NONE
        elif mn == "rts" and sp < 0xFE:
            self._use("return", pc, lo, hi, self.pc - 1 & 0xFFFF, self.pc)
        elif mn == "sax" and ea is not None:
            self._put(ea, join(reg["a"], reg["x"]))
        return done
