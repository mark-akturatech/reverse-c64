"""Which cells a routine's loops walk: found from its flow alone (`plan`).

A walk is a cell with one stepping store in its innermost loop and a counter of that loop. The
run then watches what the flow cannot show (`walks.Walker`).
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, replace

from rc64.cpu.decode import Instruction

Loc = str | int  # a counter: the register `x` or `y`, or a memory cell

REG_STEPS = {"x": ("inx", "dex"), "y": ("iny", "dey")}
REG_WRITERS = {
    "x": frozenset({"ldx", "tax", "tsx", "inx", "dex", "lax", "sbx", "lxa", "las"}),
    "y": frozenset({"ldy", "tay", "iny", "dey"}),
}


@dataclass(frozen=True, slots=True)
class Walk:
    head: int  # the loop's head
    body: frozenset[int]  # the loop's instructions
    cell: int  # the walked cell
    site: int  # the instruction that stores the stepped value
    step: int  # what one pass adds (negative: takes away)
    # (counter, the instruction that steps it, by, the loop's exits where it has stepped as
    # often as the cell)
    counters: tuple[tuple[Loc, int, int, frozenset[int]], ...]
    # cells stepped when the step's add carries: (cell, its store, what a pass may add)
    highs: tuple[tuple[int, int, tuple[int, ...]], ...] = ()
    copies: tuple[tuple[int, int], ...] = ()  # (cell, its `STA`): given the stepped value too
    adds: bool = False  # the step is an `ADC` or `SBC` (binary only while D is clear)
    late: frozenset[int] = frozenset()  # the loop's instructions the step can come before
    # 16-bit counters that count to zero (`Wide`)
    wide: tuple[Wide, ...] = ()

    def cells(self) -> tuple[int, ...]:
        return (self.cell, *(h[0] for h in self.highs), *(c[0] for c in self.copies))

    def counter_locs(self) -> tuple[Loc, ...]:
        return (*(c[0] for c in self.counters), *(x for c in self.wide for x in (c.lo, c.hi)))


@dataclass(frozen=True, slots=True)
class Wide:
    """A 16-bit counter of a loop: a cell pair stepped by one with the carry or borrow
    (`LDA lo / BNE + / DEC hi / + DEC lo`, or `INC lo / BNE + / INC hi`), whose zero test
    (`LDA lo / ORA hi`, then `BNE` or `BEQ`) every pass meets after the step, and whose zero
    arm leaves the loop. From an entry value c it allows at most c passes counting down, or
    $10000 - c counting up."""

    lo: int
    hi: int
    by: int  # -1 or +1
    sites: tuple[int, int]  # the steps of lo and hi
    form: tuple[int, ...]  # every instruction of the step and the test
    test: int  # the branch of the zero test
    out: int  # its zero arm


def _stepped(
    a: int, ins: Instruction, ins_at: Callable[[int], Instruction], setter: Mapping[int, int]
) -> tuple[int, int] | None:
    """(cell, step) when the instruction at `a` stores a cell's own value plus a constant:
    `INC`/`DEC cell`, or the `STA` of `LDA cell / CLC / ADC #k / STA cell` (`SEC / SBC #k`)."""
    if ins.mode not in ("abs", "zp") or ins.operand is None:
        return None
    if ins.mnemonic in ("inc", "dec"):
        return ins.operand, 1 if ins.mnemonic == "inc" else -1
    if ins.mnemonic != "sta":
        return None
    chain = []
    at = a
    for _ in range(3):
        prev = setter.get(at)
        if prev is None:
            return None
        chain.append(ins_at(prev))
        at = prev
    add, flag, load = chain
    if flag.mnemonic == "lda":
        flag, load = load, flag  # (`CLC / LDA cell / ADC #k` too)
    if add.mode != "imm" or (add.mnemonic, flag.mnemonic) not in (("adc", "clc"), ("sbc", "sec")):
        return None
    if load.mnemonic != "lda" or load.mode not in ("abs", "zp") or load.operand != ins.operand:
        return None
    k = int(add.operand or 0)
    return (ins.operand, k if add.mnemonic == "adc" else -k) if k else None


def _loops(order: Sequence[int], succ: Mapping[int, Sequence[int]]) -> dict[int, set[int]]:
    """The natural loops of a routine, per head: the instructions of every back edge to it
    (an edge to an instruction that is on every path from the entry to the edge's source)."""
    idx = {a: i for i, a in enumerate(order)}
    preds: dict[int, list[int]] = {a: [] for a in order}
    for a in order:
        for t in succ.get(a, ()):
            if t in idx:
                preds[t].append(a)
    idom = {order[0]: order[0]}
    changed = True
    while changed:
        changed = False
        for a in order[1:]:
            new: int | None = None
            for p in preds[a]:
                if p not in idom:
                    continue
                if new is None:
                    new = p
                    continue
                x, y = p, new
                while x != y:
                    while idx[x] > idx[y]:
                        x = idom[x]
                    while idx[y] > idx[x]:
                        y = idom[y]
                new = x
            if new is not None and idom.get(a) != new:
                idom[a] = new
                changed = True
    loops: dict[int, set[int]] = {}
    for a in order:
        for h in succ.get(a, ()):
            if h not in idx or idx[h] > idx[a]:
                continue
            x = a
            while idx.get(x, -1) > idx[h]:
                x = idom[x]
            if x != h:
                continue  # (not a back edge: `h` is not on every path to `a`)
            body = loops.setdefault(h, {h})
            work = [a]
            while work:
                n = work.pop()
                if n not in body:
                    body.add(n)
                    work.extend(preds[n])
    return loops


def _cycle(body: set[int], succ: Mapping[int, Sequence[int]], start: int, avoid: int) -> bool:
    """`start` can come round to itself inside `body` without passing `avoid`."""
    seen: set[int] = set()
    work = [t for t in succ.get(start, ()) if t in body and t != avoid]
    while work:
        n = work.pop()
        if n == start:
            return True
        if n not in seen:
            seen.add(n)
            work.extend(t for t in succ.get(n, ()) if t in body and t != avoid)
    return False


def _reach(
    body: AbstractSet[int], succ: Mapping[int, Sequence[int]], starts: Iterable[int], avoid: int
) -> set[int]:
    """The instructions of `body` that `starts` reach inside it without passing `avoid`."""
    seen: set[int] = set()
    work = [t for t in starts if t in body and t != avoid]
    while work:
        n = work.pop()
        if n not in seen:
            seen.add(n)
            work.extend(t for t in succ.get(n, ()) if t in body and t != avoid)
    return seen


def _carried(
    a: int, step: int, ins: Mapping[int, Instruction], preds: Mapping[int, Sequence[int]]
) -> tuple[list[tuple[int, int, tuple[int, ...]]], list[tuple[int, int]]]:
    """What follows the stepping `STA` at `a` in a straight line: the cells given the same
    value (`STA c`), then the cells stepped when the add carried: `BCC +` over one to three
    `INC c` (`BCS` and `DEC` after `SBC`), or `LDA c / ADC #0 / STA c`. (highs, copies); no
    highs when the code is not of that form or something else jumps into it."""
    one = 1 if step > 0 else -1
    copies: list[tuple[int, int]] = []
    highs: list[tuple[int, int, tuple[int, ...]]] = []
    was, at = a, ins[a].next

    def straight() -> Instruction | None:
        i = ins.get(at)
        return i if i is not None and list(preds.get(at, ())) == [was] else None

    while (i := straight()) is not None and i.mnemonic == "sta" and i.mode in ("abs", "zp"):
        copies.append((int(i.operand or 0), at))
        was, at = at, i.next
    if i is None or len(copies) > 2:
        return [], []
    if i.mnemonic == ("bcc" if step > 0 else "bcs"):
        end = i.branch_target
        was, at = at, i.next
        while at != end and len(highs) < 3:
            i = straight()
            if i is None or i.mnemonic != ("inc" if step > 0 else "dec"):
                return [], []
            if i.mode not in ("abs", "zp"):
                return [], []
            highs.append((int(i.operand or 0), at, (one,)))
            was, at = at, i.next
        return (highs, copies) if at == end else ([], [])
    if i.mnemonic == "lda" and i.mode in ("abs", "zp"):
        cell = i.operand
        was, at = at, i.next
        add = straight()
        if add is None or add.mnemonic != ("adc" if step > 0 else "sbc") or add.mode != "imm":
            return [], []
        was, at = at, add.next
        sto = straight()
        if add.operand or sto is None or sto.mnemonic != "sta" or sto.mode not in ("abs", "zp"):
            return [], []
        if cell is not None and sto.operand == cell:
            return [(cell, at, (0, one))], copies
    return [], []


def plan(
    order: Sequence[int],
    succ: Mapping[int, Sequence[int]],
    ins_at: Callable[[int], Instruction],
    setter: Mapping[int, int],
) -> tuple[Walk, ...]:
    """The walks of a routine whose instructions, in visiting order, are `order`. A walk is a
    cell with one stepping store in its innermost loop and no other store to that cell by name
    there, and a counter of that loop: a register or cell with one `INX`/`DEX`/`INC`/`DEC`
    there and nothing else that sets it, where neither step comes round to itself without
    passing the other (so the two take turns)."""
    if not order:
        return ()
    ins = {a: ins_at(a) for a in order}
    steps = {a: s for a in order if (s := _stepped(a, ins[a], ins_at, setter)) is not None}
    if not steps:
        return ()
    loops = _loops(order, succ)
    if not loops:
        return ()
    idx = set(order)
    preds: dict[int, list[int]] = {}
    for b in order:
        for t in succ.get(b, ()):
            if t in idx:
                preds.setdefault(t, []).append(b)
    out: list[Walk] = []
    for a, (cell, step) in sorted(steps.items()):
        inside = [(len(b), h) for h, b in loops.items() if a in b]
        if not inside:
            continue
        head = min(inside)[1]
        body = loops[head]
        named: dict[int, list[int]] = {}  # cell -> the instructions in the loop that store it
        regs: dict[str, list[int]] = {"x": [], "y": []}
        for b in body:
            i = ins[b]
            if i.info.access in ("write", "modify") and i.mode in ("abs", "zp"):
                named.setdefault(int(i.operand or 0), []).append(b)
            for r, writers in REG_WRITERS.items():
                if i.mnemonic in writers:
                    regs[r].append(b)
        if named.get(cell) != [a]:
            continue
        highs, copies = _carried(a, step, ins, preds) if ins[a].mnemonic == "sta" else ([], [])
        mine = [cell, *(h[0] for h in highs), *(c[0] for c in copies)]
        if len(set(mine)) != len(mine) or not all(
            s in body and named.get(c) == [s] for c, s in (*((h[0], h[1]) for h in highs), *copies)
        ):
            highs, copies = [], []  # (the low byte still has its own walk)
        found: list[tuple[Loc, int, int]] = [
            (r, sites[0], 1 if ins[sites[0]].mnemonic == REG_STEPS[r][0] else -1)
            for r, sites in regs.items()
            if len(sites) == 1 and ins[sites[0]].mnemonic in REG_STEPS[r]
        ]
        found += [
            (c, sites[0], 1 if ins[sites[0]].mnemonic == "inc" else -1)
            for c, sites in sorted(named.items())
            if c not in mine and len(sites) == 1 and ins[sites[0]].mnemonic in ("inc", "dec")
        ]
        leave = [b for b in body if any(t not in body for t in succ.get(b, ()))]
        counters = tuple(
            (loc, c, by, _even(body, succ, head, a, c, leave))
            for loc, c, by in found
            if not _cycle(body, succ, a, c) and not _cycle(body, succ, c, a)
        )
        # (its zero arm gives the count after the loop where the two steps are level there)
        wide = tuple(
            c if c.test in _even(body, succ, head, a, c.sites[0], leave) else replace(c, out=-1)
            for c in _wide(body, succ, ins, preds, named, head)
            if c.lo not in mine and c.hi not in mine
            if not _cycle(body, succ, a, c.sites[0]) and not _cycle(body, succ, c.sites[0], a)
        )
        if counters or wide:
            late = frozenset(_reach(body, succ, succ.get(a, ()), head))
            got = Walk(head, frozenset(body), cell, a, step, counters)
            adds = ins[a].mnemonic == "sta"
            got = replace(got, highs=tuple(highs), copies=tuple(copies), late=late, adds=adds)
            out.append(replace(got, wide=wide))
    # (a cell stepped on another's carry has that walk, not one of its own)
    carried = {(w.head, c) for w in out for c in w.cells()[1:]}
    return tuple(w for w in out if (w.head, w.cell) not in carried)


def _wide(
    body: AbstractSet[int],
    succ: Mapping[int, Sequence[int]],
    ins: Mapping[int, Instruction],
    preds: Mapping[int, Sequence[int]],
    named: Mapping[int, list[int]],
    head: int,
) -> list[Wide]:
    """The loop's 16-bit counters that count to zero (`Wide`): each cell of the pair stored
    only by its own step in the loop, the step and the test straight code nothing jumps into
    but at its start, the test met after the step on every way round to the head and never
    before it in a pass."""

    def only(at: int, pred: int) -> bool:
        return list(preds.get(at, ())) == [pred]

    def is_(at: int, mn: str, cell: int | None = None) -> bool:
        i = ins.get(at)
        if i is None or i.mnemonic != mn:
            return False
        return cell is None or (i.mode in ("abs", "zp") and i.operand == cell)

    out: list[Wide] = []
    for lo, sites in sorted(named.items()):
        hi = (lo + 1) & (0xFF if lo < 0x100 else 0xFFFF)
        if len(sites) != 1 or len(named.get(hi, ())) != 1:
            continue
        s, t = sites[0], named[hi][0]
        if is_(s, "dec", lo) and is_(t, "dec", hi):
            # LDA lo / BNE s / DEC hi / s: DEC lo
            bne = next((p for p in preds.get(t, ()) if is_(p, "bne")), None)
            if bne is None or not only(t, bne) or ins[bne].branch_target != s:
                continue
            load = next(iter(preds.get(bne, ())), -1)
            if not is_(load, "lda", lo) or not only(bne, load) or ins[t].next != s:
                continue
            if set(preds.get(s, ())) != {bne, t}:
                continue
            first, end, by, form = load, ins[s].next, -1, [load, bne, t, s]
        elif is_(s, "inc", lo) and is_(t, "inc", hi):
            # INC lo / BNE end / INC hi / end:
            bne = ins[s].next
            if not is_(bne, "bne") or not only(bne, s) or ins[bne].next != t or not only(t, bne):
                continue
            end = ins[t].next
            if ins[bne].branch_target != end:
                continue
            first, by, form = s, 1, [s, bne, t]
        else:
            continue
        for load in sorted(body):
            if not (is_(load, "lda", lo) or is_(load, "lda", hi)):
                continue
            ora = ins[load].next
            other = hi if ins[load].operand == lo else lo
            if not is_(ora, "ora", other) or not only(ora, load):
                continue
            br = ins[ora].next
            if not (is_(br, "bne") or is_(br, "beq")) or not only(br, ora):
                continue
            zero = ins[br].next if ins[br].mnemonic == "bne" else ins[br].branch_target
            if zero is None or zero in body:
                continue
            if head in _reach(body, succ, [end], br) or br in _reach(body, succ, [head], first):
                continue
            if not all(a in body for a in (*form, load, ora, br)):
                continue
            out.append(Wide(lo, hi, by, (s, t), (*form, load, ora, br), br, zero))
            break
    return out


def _even(
    body: AbstractSet[int],
    succ: Mapping[int, Sequence[int]],
    head: int,
    a: int,
    c: int,
    leave: Sequence[int],
) -> frozenset[int]:
    """The exits of the loop (the instructions that leave it) where the cell's step `a` and
    the counter's step `c` have run equally often. The two take turns; they are level where
    the first of them in the loop is always the same one and the other always follows it
    before the exit."""
    for x, y in ((a, c), (c, a)):
        if y not in _reach(body, succ, [head], x):  # (no `y` before the first `x`)
            after = _reach(body, succ, succ.get(x, ()), y)
            return frozenset(s for s in leave if s != x and s not in after)
    return frozenset()
