"""Where the value of an immediate, an entry register or a cell goes inside a routine:
a forward walk over the routine's blocks that keeps, per register and per
cell written on the way, the sources its value may come from and how it was scaled since.

A source is `("imm", site, value)`, `("in", register)` (the value at the routine's entry),
`("cell", address)` (what a cell held at the entry), `("now", address)` (read from a cell a
callee may have written since), `("elem", base)` (read from an indexed table) or `("fetch",
site)` (read through a pointer). A `Term` is a source times `scale`, plus `off`, optionally
masked; `plus` says something unknown was added (`lda #first / clc / adc which`). Two paths that
meet give the union of their terms; `None` in the union says a path brings something else, so a
loop counter never looks like the constant it starts from.

The walk emits events: an indexed access, a store, an indexed store, a compare with an
immediate and a call. What they mean is `index_sets`' business.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

from rc64.analyze.base import StoreView
from rc64.analyze.util import parse_hex
from rc64.cpu.opcodes import BRANCHES, MODIFIES, WRITES

INDEXED = {"abx": "x", "zpx": "x", "aby": "y", "zpy": "y"}
DIRECT = ("zp", "abs")
MAX_OFF = 3  # `iny` between the bytes of one entry; more is a walk along the table
MAX_TERMS = 8
MOVES = {"tax": ("a", "x"), "tay": ("a", "y"), "txa": ("x", "a"), "tya": ("y", "a")}
LOADS = {"lda": "a", "ldx": "x", "ldy": "y"}
STORES = {"sta": "a", "stx": "x", "sty": "y"}
COMPARES = {"cmp": "a", "cpx": "x", "cpy": "y"}
STEPS = {"inx": ("x", 1), "iny": ("y", 1), "dex": ("x", -1), "dey": ("y", -1)}
KEEP = frozenset(
    {"clc", "sec", "cld", "sed", "cli", "sei", "clv", "nop", "bit", "pha", "php", "plp", "txs",
     "jmp", "jsr", "rts", "rti", *BRANCHES}
)  # fmt: skip

# keys of the state beside registers and cells: a callee may have written any cell; carry clear
HAVOC, CLEAR = "havoc", "clear"
CARRY_KEPT = frozenset({"clc", "nop", "jmp", *LOADS, *STORES, *MOVES, *STEPS, *BRANCHES})

Source = tuple[Any, ...]


@dataclass(frozen=True)
class Term:
    src: Source
    scale: int = 1
    off: int = 0
    mask: int = 0xFF
    plus: bool = False


Terms = frozenset[Term | None]
UNKNOWN: Terms = frozenset({None})
State = dict[str | int, Terms]


@dataclass(frozen=True)
class Event:
    kind: str  # index | store | fill (an indexed store) | compare | call | cells
    site: int
    terms: Terms
    at: int = 0  # the table's base, the cell, the immediate or the callee's entry
    reg: str = ""  # the callee's register
    how: str = ""  # call | jump | branch | fallthrough
    # a call's cells: what the caller put in each on the way here, and whether every other cell
    # still holds what it held at the caller's entry
    cells: tuple[tuple[int, Terms], ...] = ()
    rest: bool = False


@dataclass
class Flow:
    view: StoreView
    ins: dict[int, dict[str, Any]] = field(default_factory=dict)
    blocks: dict[int, dict[str, Any]] = field(default_factory=dict)
    routines: dict[int, dict[str, Any]] = field(default_factory=dict)
    summary: dict[int, dict[str, Any]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.ins = {parse_hex(r.data["addr"]): r.data for r in self.view.of("ins")}
        self.blocks = {parse_hex(b.data["start"]): b.data for b in self.view.of("block")}
        self.routines = {parse_hex(r.data["entry"]): r.data for r in self.view.of("routine")}
        for s in self.view.of("summary"):
            self.summary[parse_hex(s.data["routine"][2:])] = s.data

    def events(self, entry: int) -> list[Event]:
        """The events of the routine at `entry`, in address order."""
        r = self.routines[entry]
        own = {parse_hex(b) for b in [*r["blocks"], *r.get("shared", [])]} & set(self.blocks)
        if entry not in own:
            return []
        start: State = {x: frozenset({Term(("in", x))}) for x in "axy"}
        into: dict[int, State] = {entry: start}
        work = [entry]
        while work:
            at = work.pop()
            st = dict(into[at])
            for _ in self._block(at, st):
                pass
            for to in self._next(at):
                if to not in own or (to in self.routines and to != entry):
                    continue
                old = into.get(to)
                new = dict(st) if old is None else _join(old, st)
                if new != old:
                    into[to] = new
                    if to not in work:
                        work.append(to)
        out: list[Event] = []
        for at in sorted(into):
            out += self._block(at, dict(into[at]))
        return sorted(set(out), key=lambda e: (e.site, e.kind, e.at, e.reg))

    def _next(self, at: int) -> list[int]:
        kinds = ("fallthrough", "branch", "jump")
        return [parse_hex(d) for d, k in self.blocks[at].get("succ", []) if k in kinds]

    def _block(self, at: int, st: State) -> Iterator[Event]:
        seq = [parse_hex(a) for a in self.blocks[at]["ins"]]
        for a in seq:
            d = self.ins.get(a)
            if d is None:
                continue
            yield from self._step(a, d, st)
        last = seq[-1] if seq else at
        mn = str(self.ins.get(last, {}).get("mn", ""))
        for to in self._next(at):
            if to in self.routines:
                how = "jump" if mn == "jmp" else "branch" if mn in BRANCHES else "fallthrough"
                yield from self._call(last, to, how, st)

    def _call(self, site: int, to: int, how: str, st: State) -> Iterator[Event]:
        for x in self.routines[to].get("inputs", []):
            if x in ("a", "x", "y"):
                yield Event("call", site, st.get(x, UNKNOWN), to, x, how)
        cells = tuple(sorted((c, t) for c, t in st.items() if isinstance(c, int)))
        yield Event("cells", site, UNKNOWN, to, "", how, cells, HAVOC not in st)

    def _step(self, a: int, d: dict[str, Any], st: State) -> Iterator[Event]:
        mn, mode = str(d["mn"]), str(d["mode"])
        op = int(d.get("op") or 0)
        if mode in INDEXED:
            yield Event("index", a, st.get(INDEXED[mode], UNKNOWN), op)
        if mn in LOADS:
            reg = LOADS[mn]
            if mode == "imm":
                st[reg] = frozenset({Term(("imm", a, op))})
            elif mode in DIRECT:
                now: Terms = frozenset({Term(("now", op))})
                own: Terms = frozenset({Term(("cell", op))})
                st[reg] = st.get(op, now if HAVOC in st else own)
                if None in st[reg]:
                    st[reg] = now
            elif mode in INDEXED:
                st[reg] = frozenset({Term(("elem", op))})
            else:
                st[reg] = frozenset({Term(("fetch", a))})
        elif mn in STORES:
            if mode in DIRECT:
                st[op] = st.get(STORES[mn], UNKNOWN)
                yield Event("store", a, st[op], op)
            elif mode in INDEXED or mode in ("izx", "izy"):
                if mode in INDEXED:
                    yield Event("fill", a, st.get(STORES[mn], UNKNOWN), op)
                self._forget(st, op if mode in INDEXED else None)
        elif mn in MOVES:
            src, dst = MOVES[mn]
            st[dst] = st.get(src, UNKNOWN)
        elif mn in STEPS:
            reg, by = STEPS[mn]
            st[reg] = _shift(st.get(reg, UNKNOWN), by)
        elif mn == "adc":
            st["a"] = self._add(a, mode, op, st)
        elif mn == "asl" and mode == "acc":
            st["a"] = _double(st.get("a", UNKNOWN))
        elif mn == "and" and mode == "imm":
            st["a"] = _mask(st.get("a", UNKNOWN), op)
        elif mn in COMPARES:
            if mode == "imm":
                yield Event("compare", a, st.get(COMPARES[mn], UNKNOWN), op)
        elif mn == "jsr":
            if op in self.routines:
                yield from self._call(a, op, "call", st)
            self._after(st, op)
        elif mn in MODIFIES or mn in WRITES:
            if mode in DIRECT:
                st[op] = UNKNOWN
            elif mode == "acc":
                st["a"] = UNKNOWN
            else:
                self._forget(st, op if mode in INDEXED else None)
        elif mn == "tsx":
            st["x"] = UNKNOWN
        elif mn not in KEEP:
            st["a"] = UNKNOWN
        if mn == "clc":
            st[CLEAR] = frozenset({Term(("clc", a))})
        elif mn not in CARRY_KEPT:
            st.pop(CLEAR, None)

    @staticmethod
    def _add(site: int, mode: str, op: int, st: State) -> Terms:
        """A constant plus something: the first entry of a run, when the carry is clear."""
        if CLEAR not in st:
            return UNKNOWN
        if mode == "imm":
            return frozenset({Term(("imm", site, op), plus=True)})
        was = st.get("a", UNKNOWN)
        (t, *more) = was
        if more or t is None or t.src[0] != "imm" or t != Term(t.src):
            return UNKNOWN
        return frozenset({Term(t.src, plus=True)})

    @staticmethod
    def _forget(st: State, base: int | None) -> None:
        """An indexed store may write any cell in the page above its base, a store through a
        pointer any cell."""
        for c in [c for c in st if isinstance(c, int)]:
            if base is None or base <= c < base + 0x100:
                st[c] = UNKNOWN

    def _after(self, st: State, callee: int) -> None:
        s = self.summary.get(callee)
        if s is None or s.get("havoc"):
            for k in list(st):
                st[k] = UNKNOWN
            st[HAVOC] = UNKNOWN
            return
        for x in "axy":
            if s["regs"].get(x.upper()) != "preserves":
                st[x] = UNKNOWN
        for c in s["cells"]:
            st[parse_hex(c)] = UNKNOWN


def _join(old: State, new: State) -> State:
    out: State = {}
    for k in {*old, *new}:
        if k == CLEAR:
            if k in old and k in new:
                out[k] = old[k]
            continue
        got = _held(old, k) | _held(new, k)
        # (unknown takes everything in, so a value only ever moves up and the walk ends)
        out[k] = got if None not in got and len(got) <= MAX_TERMS else UNKNOWN
    return out


def _held(st: State, k: str | int) -> Terms:
    """What a state says of a register or cell it does not list: a cell no path wrote holds
    what it held at the entry."""
    if k in st:
        return st[k]
    return UNKNOWN if isinstance(k, str) or HAVOC in st else frozenset({Term(("cell", k))})


def _shift(t: Terms, by: int) -> Terms:
    return frozenset(
        None if x is None or not 0 <= x.off + by <= MAX_OFF or x.mask != 0xFF
        else dataclasses.replace(x, off=x.off + by) for x in t
    )  # fmt: skip


def _double(t: Terms) -> Terms:
    return frozenset(
        None if x is None or x.scale > 4 or x.off or x.mask not in (0xFF, 0x7F)
        else dataclasses.replace(x, scale=x.scale * 2) for x in t
    )  # fmt: skip


def _mask(t: Terms, m: int) -> Terms:
    out: set[Term | None] = set()
    for x in t:
        if x is None or x.scale != 1 or x.off or x.plus:
            out.add(None)
        elif x.src[0] == "imm":
            out.add(x if not x.src[2] & ~m else None)
        else:
            out.add(dataclasses.replace(x, mask=x.mask & m))
    return frozenset(out)
