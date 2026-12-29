"""The routine view the algorithm rules read.

Built once per routine from its own blocks: the instructions in address order with their
blocks, the block graph, the routine's loops (innermost first, with their induction counts),
carry-guarded arms (`BCC`/`BCS` after the instruction that set the carry, and the
straight-line code each arm runs), decimal-mode spans (`SED` to `CLD`), and a register flow per
block that follows A, X and Y through loads, transfers, the stack and arithmetic: which cells
and constants the value in A came from at each instruction. Rules see operands only through
these: an operand is a cell (its base address), a pointer cell, a constant or a register.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import cached_property
from typing import Any

from rc64.analyze.finish.algorithms.shape import CLASS
from rc64.analyze.util import hx, parse_hex

SHIFTS = {"asl", "lsr", "rol", "ror"}
RIGHT = {"lsr", "ror"}
LEFT = {"asl", "rol"}
BRANCHES = {"bcc", "bcs", "beq", "bne", "bmi", "bpl", "bvc", "bvs"}
CARRY_SETTERS = SHIFTS | {"adc", "sbc", "cmp", "cpx", "cpy", "clc", "sec", "plp", "rti"}
ACCUM = {"adc", "sbc", "eor", "and", "ora"}
A_WRITERS = ACCUM | {"lda", "txa", "tya", "pla", "lax"}
ARM_MAX = 24  # instructions followed into one arm of a carry branch
CELL_CLASSES = {"m", "m,x", "m,y"}


@dataclass(frozen=True)
class Ins:
    """One instruction."""

    a: int
    mn: str
    mode: str
    op: int | None
    ln: int
    block: int

    @property
    def cls(self) -> str:
        return CLASS[self.mode]

    @property
    def site(self) -> str:
        return hx(self.a)

    @property
    def cell(self) -> int | None:
        """The base address of a memory operand (for `(m),y`/`(m,x)`: the pointer cell)."""
        if self.op is None or self.cls in ("imp", "acc", "imm", "rel") or self.mn in ("jmp",):
            return None
        return int(self.op)

    @property
    def plain(self) -> int | None:
        """The cell of a non-indexed memory operand."""
        return self.cell if self.cls == "m" and self.mn != "jsr" else None

    def imm(self, *values: int) -> bool:
        return self.cls == "imm" and (not values or self.op in values)

    @property
    def target(self) -> int | None:
        if self.op is None:
            return None
        if self.mode == "rel":
            return (self.a + 2 + (self.op - 0x100 if self.op >= 0x80 else self.op)) & 0xFFFF
        if self.mn in ("jmp", "jsr") and self.mode == "abs":
            return int(self.op)
        return None

    @property
    def shifts_a(self) -> bool:
        return self.mn in SHIFTS and self.cls == "acc"


@dataclass
class Flow:
    """What A, X and Y came from before an instruction: tags `int` (a cell), `#xx` (a
    constant), `*p` (read through pointer cell p, `str`), `in:a` (the value at the block's
    start), `?` (unknown)."""

    a: frozenset[Any]
    x: frozenset[Any]
    y: frozenset[Any]


def _tag(i: Ins) -> Any:
    if i.cls == "imm":
        return f"#{int(i.op or 0):02x}"
    if i.cls in ("(m),y", "(m,x)"):
        return f"*{i.cell}"
    return i.cell


@dataclass
class Region:
    """A loop of the routine, or the whole routine (`loop` None)."""

    view: RoutineView
    blocks: frozenset[int]
    loop: dict[str, Any] | None = None

    @cached_property
    def ins(self) -> list[Ins]:
        return [i for i in self.view.ins if i.block in self.blocks]

    @property
    def at(self) -> int:
        return parse_hex(self.loop["header"]) if self.loop else self.view.entry

    @property
    def count(self) -> int | None:
        """The passes of a counted loop (its induction's header values), else None."""
        for ind in (self.loop or {}).get("induction") or []:
            hv = ind.get("header_values")
            if hv:
                return sum(int(hi) - int(lo) + 1 for lo, hi in hv)
        return None

    def has(self, i: Ins) -> bool:
        return i.block in self.blocks


@dataclass
class RoutineView:
    rid: str
    entry: int
    ins: list[Ins]
    blocks: dict[int, list[Ins]]
    succ: dict[int, list[tuple[int, str]]]
    loops: list[dict[str, Any]]
    record: dict[str, Any]
    preds: dict[int, list[int]] = field(default_factory=dict)
    _memo: dict[tuple[int, str, int], frozenset[Any]] = field(default_factory=dict)

    @classmethod
    def build(
        cls,
        rid: str,
        routine: dict[str, Any],
        blocks: dict[str, dict[str, Any]],
        ins: dict[str, dict[str, Any]],
        loops: list[dict[str, Any]],
    ) -> RoutineView:
        out: list[Ins] = []
        bl: dict[int, list[Ins]] = {}
        succ: dict[int, list[tuple[int, str]]] = {}
        for b in sorted(routine["blocks"], key=parse_hex):
            blk = blocks.get(b)
            if blk is None:
                continue
            ba = parse_hex(b)
            seq = []
            for a in blk["ins"]:
                d = ins.get(a)
                if d is None:
                    continue
                seq.append(Ins(parse_hex(a), d["mn"], d["mode"], d.get("op"), int(d["len"]), ba))
            bl[ba] = seq
            out += seq
            succ[ba] = [(parse_hex(s), k) for s, k in blk.get("succ", []) if k != "call"]
        preds: dict[int, list[int]] = {}
        for b, ss in succ.items():
            for s, _k in ss:
                preds.setdefault(s, []).append(b)
        loops = sorted(loops, key=lambda lp: (len(lp["blocks"]), parse_hex(lp["header"])))
        return cls(rid, parse_hex(routine["entry"]), out, bl, succ, loops, routine, preds)

    # ---- regions ---------------------------------------------------------------------------

    def regions(self) -> list[Region]:
        """The routine's reducible loops, innermost first, then the whole routine."""
        own = set(self.blocks)
        out = []
        for lp in self.loops:
            if lp.get("irreducible"):
                continue
            bs = frozenset(parse_hex(b) for b in lp["blocks"]) & own
            if bs:
                out.append(Region(self, bs, lp))
        out.append(Region(self, frozenset(own)))
        return out

    # ---- order and flow --------------------------------------------------------------------

    @cached_property
    def pos(self) -> dict[int, int]:
        return {i.a: n for n, i in enumerate(self.ins)}

    def next_ins(self, i: Ins) -> Ins | None:
        n = self.pos[i.a] + 1
        return self.ins[n] if n < len(self.ins) else None

    def before(self, i: Ins) -> list[Ins]:
        """The instructions before `i` in its block, nearest last."""
        blk = self.blocks[i.block]
        return blk[: next(k for k, j in enumerate(blk) if j.a == i.a)]

    def after(self, i: Ins) -> list[Ins]:
        """The instructions after `i` in its block."""
        blk = self.blocks[i.block]
        return blk[next(k for k, j in enumerate(blk) if j.a == i.a) + 1 :]

    @cached_property
    def flow(self) -> dict[int, Flow]:
        """A, X and Y before each instruction, followed through each block from its start."""
        return self._flows[0]

    @cached_property
    def _flows(self) -> tuple[dict[int, Flow], dict[int, Flow]]:
        """(A, X and Y before each instruction, and at each block's end)."""
        out: dict[int, Flow] = {}
        ends: dict[int, Flow] = {}
        for b, seq in self.blocks.items():
            a: frozenset[Any] = frozenset({"in:a"})
            x: frozenset[Any] = frozenset({"in:x"})
            y: frozenset[Any] = frozenset({"in:y"})
            stack: list[frozenset[Any]] = []
            for i in seq:
                out[i.a] = Flow(a, x, y)
                mn = i.mn
                if mn == "lda":
                    a = frozenset({_tag(i)})
                elif mn == "ldx":
                    x = frozenset({_tag(i)})
                elif mn == "ldy":
                    y = frozenset({_tag(i)})
                elif mn in ACCUM:
                    a = a | {_tag(i)}
                elif mn == "tax":
                    x = a
                elif mn == "tay":
                    y = a
                elif mn == "txa":
                    a = x
                elif mn == "tya":
                    a = y
                elif mn == "pha":
                    stack.append(a)
                elif mn == "pla":
                    a = stack.pop() if stack else frozenset({"?"})
                elif mn == "lax":
                    a = x = frozenset({_tag(i)})
                elif mn == "jsr":
                    a = x = y = frozenset({"?"})
            ends[b] = Flow(a, x, y)
        return out, ends

    def a_from(self, i: Ins) -> frozenset[Any]:
        return self.flow[i.a].a

    def origin(self, i: Ins, reg: str, depth: int = 3) -> frozenset[Any]:
        """What register `reg` (`a`, `x`, `y`) held before `i`, a block's start value (`in:r`)
        followed back through its predecessors' ends, up to `depth` blocks."""
        return self._back(getattr(self.flow[i.a], reg), i.block, depth)

    def _back(self, tags: frozenset[Any], block: int, depth: int) -> frozenset[Any]:
        """`tags` with each block-start value (`in:a`, `in:x`, `in:y`: a transfer may have
        moved one register's start value into another) replaced by that register's value at
        the end of each predecessor (a loop is bounded by `depth`)."""
        starts = [t for t in tags if isinstance(t, str) and t.startswith("in:")]
        if not starts or depth <= 0 or not self.preds.get(block):
            return tags
        out = set(tags) - set(starts)
        for s in starts:
            out |= self._start(block, s[3:], depth)
        return frozenset(out)

    def _start(self, block: int, reg: str, depth: int) -> frozenset[Any]:
        """Register `reg`'s value at the start of `block`, from its predecessors (memoised)."""
        key = (block, reg, depth)
        got = self._memo.get(key)
        if got is None:
            out: set[Any] = {f"in:{reg}"} if block == self.entry else set()
            for p in self.preds.get(block, []):
                end = getattr(self._flows[1][p], reg)
                out |= self._back(end, p, depth - 1)
            got = self._memo[key] = frozenset(out)
        return got

    def stored_after(self, i: Ins, into: set[int], limit: int = 8) -> Ins | None:
        """The store into `into` that the value A holds after `i` reaches, in address order
        (on through a join or a branch not taken), A changed on the way only by constants."""
        for j in self.ins[self.pos[i.a] + 1 : self.pos[i.a] + 1 + limit]:
            if j.mn == "sta":
                if j.plain in into:
                    return j
                continue
            if j.mn in ACCUM and j.cls == "imm" or j.mn in ("clc", "sec") or j.shifts_a:
                continue
            if j.mn in BRANCHES or j.mn in ("stx", "sty", "inx", "iny", "dex", "dey"):
                continue
            return None
        return None

    # ---- carry -----------------------------------------------------------------------------

    def carry_setter(self, b: Ins) -> Ins | None:
        """The instruction that set the carry a `BCC`/`BCS` tests, in its block."""
        for j in reversed(self.before(b)):
            if j.mn in CARRY_SETTERS:
                return j
        return None

    def arm(self, b: Ins, taken: bool) -> list[Ins]:
        """The straight-line code one arm of branch `b` runs: from the arm's first block on
        through blocks that only it reaches, up to a control transfer."""
        start = b.target if taken else (b.a + 2)
        out: list[Ins] = []
        blk = start
        first = True
        while blk in self.blocks and len(out) < ARM_MAX:
            if not first and len(self.preds.get(blk, [])) != 1:
                break
            if not first and blk == start:
                break
            first = False
            out += self.blocks[blk]
            last = self.blocks[blk][-1] if self.blocks[blk] else None
            nxt = [s for s, k in self.succ.get(blk, []) if k == "fallthrough"]
            if last is None or last.mn in BRANCHES or last.mn in ("jmp", "rts", "rti") or not nxt:
                break
            blk = nxt[0]
        return out[:ARM_MAX]

    def carry_set_arm(self, b: Ins) -> list[Ins]:
        return self.arm(b, taken=b.mn == "bcs")

    def carry_branches(self, region: Region) -> list[tuple[Ins, Ins]]:
        """(branch, setter) for each `BCC`/`BCS` of the region whose setter is in its block."""
        out = []
        for i in region.ins:
            if i.mn in ("bcc", "bcs"):
                s = self.carry_setter(i)
                if s is not None:
                    out.append((i, s))
        return out

    # ---- decimal mode ----------------------------------------------------------------------

    @cached_property
    def decimal(self) -> list[list[Ins]]:
        """The `SED`..`CLD` spans, in address order (the `SED` and `CLD` left out)."""
        spans: list[list[Ins]] = []
        cur: list[Ins] | None = None
        for i in self.ins:
            if i.mn == "sed":
                cur = []
                spans.append(cur)
            elif i.mn == "cld":
                cur = None
            elif cur is not None:
                cur.append(i)
        return [s for s in spans if s]
