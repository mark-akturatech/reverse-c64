"""How the program is written, counted from the facts: evidence for INTERESTING.md's section
on the developer.

Every programmer has habits that the finished bytes still show: which way loops count, how a
routine ends, what is kept in the zero page, whether code changes itself. Each line says what was
counted, out of how many, and where the first ones are, so that a statement about the author's
style rests on the whole program and not on the one routine a reader happened to look at. Nothing
here is judged, and nothing is called rare or clever: that is the writer's part. No model.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable
from typing import Any

from rc64.analyze.util import hx, parse_hex
from rc64.cpu.opcodes import info
from rc64.facts import Facts

SHOWN = 8  # places named per habit, spread over the program
ROM = 0xE000
MEMORY = {"zp", "zpx", "zpy", "abs", "absx", "absy", "abx", "aby"}
SAVES = ("pha", "pla")


class Code:
    """The program's instructions in order, with what is asked of them more than once."""

    def __init__(self, facts: Facts) -> None:
        self.facts = facts
        self.at = facts.ins()
        self.order = sorted(self.at)
        self.index = {a: i for i, a in enumerate(self.order)}
        self.byte = facts.image.byte

    def mn(self, a: int | None) -> str:
        return str(self.at[a]["mn"]) if a in self.at else ""

    def next(self, a: int) -> int | None:
        n = a + int(self.at[a]["len"])
        return n if n in self.at else None

    def operand(self, a: int) -> int:
        n = int(self.at[a]["len"])
        return self.byte(a + 1) | (self.byte(a + 2) << 8 if n == 3 else 0) if n > 1 else 0

    def target(self, a: int) -> int:
        """Where a branch goes."""
        d = self.byte(a + 1)
        return (a + 2 + d - (256 if d > 127 else 0)) & 0xFFFF


def _places(addrs: Iterable[int]) -> str:
    got = sorted(set(addrs))
    step = max(1, len(got) // SHOWN)
    return ", ".join(f"ins:{hx(a)}" for a in got[::step][:SHOWN])


def _row(what: str, got: Iterable[int], of: int | None = None, whole: str = "") -> str | None:
    got = sorted(set(got))
    if not got:
        return None
    share = f" of {of:,} {whole}" if of is not None else ""
    return f"{what}: {len(got):,}{share} [{_places(got)}]"


def _shape(c: Code) -> list[str | None]:
    sizes = {r.id: sum(len(b) for b in _blocks(c.facts, r)) for r in c.facts.of("routine")}
    if not sizes:
        return []
    ranked = sorted(sizes, key=lambda r: (-sizes[r], r))
    mid = sorted(sizes.values())[len(sizes) // 2]
    edges = [e for g in c.facts.of("call_graph") for e in g.data.get("edges") or []]
    down = sum(1 for a, b in edges if parse_hex(b[2:]) < parse_hex(a[2:]))
    asked = Counter(b for _a, b in edges)
    often = ", ".join(f"{r} ({n} callers)" for r, n in asked.most_common(4) if n > 1)
    return [
        f"instructions: {len(c.order):,} in {len(sizes)} routines; the middle one has {mid}",
        "longest routines: " + ", ".join(f"{r} ({sizes[r]})" for r in ranked[:5]),
        f"routines called from the most places: {often}" if often else None,
        f"calls to a routine that lies lower in memory than its caller: {down} of {len(edges)} "
        "(a source is often laid out in the order it was written)" if edges else None,
    ]  # fmt: skip


def _blocks(facts: Facts, r: Any) -> list[list[str]]:
    by = facts.by_id()
    got = [by.get(f"block:{b}") for b in r.data.get("blocks") or []]
    return [b.data.get("ins") or [] for b in got if b is not None]


def _loops(c: Code) -> list[str | None]:
    down: list[int] = []
    up: list[int] = []
    signed: list[int] = []
    for r in c.facts.of("loop"):
        for i in r.data.get("induction") or []:
            if i.get("reg") not in ("x", "y") or not i.get("step"):
                continue
            (down if i["step"] < 0 else up).append(parse_hex(r.data["header"]))
            test = i.get("test")
            at = parse_hex(test) if isinstance(test, str) and test.startswith("$") else None
            if i["step"] < 0 and "bpl" in (c.mn(at), c.mn(c.next(at)) if at in c.at else ""):
                signed.append(parse_hex(r.data["header"]))
            break
    n = len(set(down)) + len(set(up))
    return [
        _row("loops that count X or Y down", down, n, "counted loops"),
        _row("loops that count X or Y up", up, n, "counted loops"),
        _row("of those that count down, ended by BPL (so that 0 is done too)", signed),
    ]


def _flow(c: Code) -> list[str | None]:
    jsrs = [a for a in c.order if c.mn(a) == "jsr"]
    ends = [a for a in c.order if c.mn(a) in ("rts", "rti")]
    tails = [parse_hex(t.data["src"]) for t in c.facts.of("tail_call")
             if t.data.get("via") == "jmp"]  # fmt: skip
    falls = [parse_hex(t.data["src"]) for t in c.facts.of("tail_call")
             if t.data.get("via") == "fallthrough"]  # fmt: skip
    kept = [a for a in jsrs if c.mn(c.next(a)) == "rts"]
    always = [parse_hex(r.data["site"]) for r in c.facts.of("infeasible")
              if r.data.get("arm") == "fallthrough"]  # fmt: skip
    hidden = [a for a in c.order if c.mn(a) in ("bit", "cmp", "nop", "lda")
              and int(c.at[a]["len"]) > 1 and a + 1 in c.at]  # fmt: skip
    pushed = [a for a in c.order if c.mn(a) == "rts" and _before(c, a, "pha", "pha")]
    return [
        _row("subroutine calls", jsrs),
        _row("returns", ends),
        _row("routines that end by jumping into another one in place of JSR and RTS", tails),
        _row("JSR followed by RTS (that saving left out)", kept),
        _row("routines that run on into the next one", falls),
        _row("branches that are always taken (a shorter JMP, or a test that decides "
             "nothing)", always),
        _row("JMP to a fixed address", [a for a in c.order if c.mn(a) == "jmp"
                                        and c.at[a]["mode"] == "abs"]),
        _row("jumps through a pointer", [a for a in c.order if c.mn(a) == "jmp"
                                         and c.at[a]["mode"] == "ind"]),
        _row("addresses pushed and entered with RTS", pushed),
        _row("instructions hidden in the operand of another one", hidden),
        _row("calls into the ROM", [a for a in jsrs if c.operand(a) >= ROM], len(jsrs), "calls"),
    ]  # fmt: skip


def _before(c: Code, a: int, *want: str) -> bool:
    """The mnemonics `want` among the few instructions in front of `a`."""
    i = c.index[a]
    got = [c.mn(x) for x in c.order[max(0, i - 6) : i]]
    return all(got.count(w) >= want.count(w) for w in want)


def _data(c: Code) -> list[str | None]:
    mem = [a for a in c.order if str(c.at[a]["mode"]) in MEMORY]
    low = [a for a in mem if str(c.at[a]["mode"]).startswith("zp")]
    # (most instructions have no zero-page form with Y: those had no choice)
    wide = [a for a in mem if c.at[a]["mode"] in ("abs", "absx", "abx") and c.operand(a) < 0x100
            and c.mn(a) not in ("jmp", "jsr")]  # fmt: skip
    own = [parse_hex(x.data["site"]) for x in c.facts.of("xref") if _into_code(c, x)]
    split: list[str] = []
    pairs: list[str] = []
    for t in c.facts.of("table_cand"):
        (split if t.data.get("form") == "split" else pairs).append(t.id)
    copies = defaultdict(list)
    for r in c.facts.of("copy"):
        copies[str(r.data.get("form"))].append(parse_hex(r.data["sites"][0]))
    return [
        _row("memory accesses in the zero page", low, len(mem), "accesses"),
        _row("zero-page cells reached with a three-byte instruction", wide),
        _row("accesses through a zero-page pointer", [a for a in c.order
             if str(c.at[a]["mode"]) in ("izy", "izx", "indy", "indx")]),
        _row("stores into the program's own instructions", own),
        f"address tables split into low and high bytes: {len(split)}; kept as pairs: {len(pairs)}"
        if split or pairs else None,
        *(_row(f"copies of memory, {k.replace('_', ' ')}", v) for k, v in sorted(copies.items())),
    ]  # fmt: skip


def _into_code(c: Code, x: Any) -> bool:
    if x.data.get("kind") == "read" or x.data.get("index"):
        return False
    base = x.data.get("base")
    if not isinstance(base, str) or not base.startswith("$"):
        return False
    a = parse_hex(base)
    return a in c.at or any(a - k in c.at and int(c.at[a - k]["len"]) > k for k in (1, 2))


def _hand(c: Code) -> list[str | None]:
    mns = Counter(c.mn(a) for a in c.order)
    odd = [a for a in c.order if not info(c.byte(a)).documented]
    zero = [a for a in c.order if c.mn(a) in ("cmp", "cpx", "cpy")
            and c.at[a]["mode"] == "imm" and c.operand(a) == 0]  # fmt: skip
    adds = [a for a in c.order if c.mn(a) == "adc"]
    free = [a for a in adds if not _before(c, a, "clc")]
    same = defaultdict(list)
    for r in c.facts.of("routine_shape"):
        if int(r.data.get("length") or 0) > 5:
            same[r.data["hash"]].append(r.data["routine"])
    twins = [" and ".join(v) for v in same.values() if len(v) > 1]
    return [
        "most used instructions: " + ", ".join(f"{m} {n}" for m, n in mns.most_common(12)),
        _row("undocumented instructions", odd),
        _row("comparisons with 0 (most loads set the flag already)", zero),
        _row("additions with no CLC shortly before (the carry is known or used)", free,
             len(adds), "additions"),
        _row("decimal mode", [a for a in c.order if c.mn(a) == "sed"]),
        _row("registers put on the stack and taken back",
             [a for a in c.order if c.mn(a) in SAVES]),
        _row("NOP", [a for a in c.order if c.mn(a) == "nop"]),
        _row("interrupts switched off", [a for a in c.order if c.mn(a) == "sei"]),
        f"routines of the same shape as another: {'; '.join(twins)}" if twins else None,
    ]  # fmt: skip


def lines(facts: Facts) -> list[str]:
    """The section of the packet: one line per habit, with the places to look at."""
    c = Code(facts)
    out = ["## habits (counted over the whole program; the places are examples to cite and read)"]
    if not c.order:
        return [*out, "none"]
    for head, rows in (("shape", _shape(c)), ("loops", _loops(c)), ("flow", _flow(c)),
                       ("data", _data(c)), ("hand", _hand(c))):  # fmt: skip
        got = [r for r in rows if r]
        if got:
            out += [f"{head}:", *(f"- {r}" for r in got)]
    return out
