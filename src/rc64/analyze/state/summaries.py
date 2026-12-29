"""The summary record: what a call to a routine does to the tracked cells and registers.

Per cell the exit value is a constant set, a tnum, unknown, or a symbol `(loc, and, or, add)`
read as "the entry value of loc, masked, or-ed and offset" (`preserves`, `copies`,
`transforms`). `resolve_sym` applies such a symbol to the caller's state.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from rc64.analyze.util import parse_hex
from rc64.cpu import domain_abstract as d
from rc64.cpu import kept
from rc64.cpu.domain_abstract import AV
from rc64.cpu.spans import EVERY, Reach, holds
from rc64.cpu.state import AState, Env
from rc64.cpu.weak import merge_weak


@dataclass
class Summary:
    cells: dict[int, AV] = field(default_factory=dict)  # exit value; Sym(cell) means preserves
    regs: dict[str, AV] = field(default_factory=dict)
    havoc: bool = False
    returns: bool = True
    weak: tuple[tuple[AV, AV], ...] = ()  # bounded stores the routine makes (see AState.weak)
    unwinds: bool = False  # it sets the stack pointer (`TXS`): it may return past its caller
    flags: dict[str, AV] = field(default_factory=dict)  # D and I at the exits (`flags_after`)
    # where `havoc` comes from (`havoc.summary_havoc`): ("unlisted", site), ("call", routine),
    # ("weak_overflow", site or -1), ("unknown_code", -1); and the cells it can reach (a
    # caller's tracked cells outside it keep their values)
    havoc_from: tuple[tuple[str, int], ...] = ()
    havoc_reach: Reach = EVERY

    @staticmethod
    def exit_flags(exits: list[AState]) -> dict[str, AV]:
        """D and I joined over a summary run's exits (`cpu.kept`)."""
        out = {f: exits[0].flags[f] for f in kept.ENTRY}
        for x in exits[1:]:
            out = {f: kept.join(v, x.flags[f]) for f, v in out.items()}
        return out

    @staticmethod
    def flags_after(s: Summary | None, st: AState) -> dict[str, AV]:
        """The flags after a call: unknown, but D and I. A callee keeps those two unless it
        sets them (`SEI`, `CLI`, `PLP`): then each is what the callee's exits leave of it (a
        constant, the caller's value or a constant, unknown). No summary yet: kept."""
        out = {f: d.top(1) for f in st.flags}
        for f, entry in kept.ENTRY.items():
            out[f] = kept.after(s.flags.get(f, entry) if s is not None else entry, st.flags[f])
        return out


def from_record(data: dict[str, Any] | None) -> Summary:
    """A `summary` record of another program read back (a part's call into the program that
    loads it): each cell and register as `describe_cell` printed it (`copies X` keeps a
    register-to-cell store). D and I are unknown after it (the record does not hold them); a
    record marked `weak` (the importer found bounded stores it cannot list) or `havoc` writes
    every cell it does not name. None: no summary, the unknown a call to unknown code gives."""
    unknown = {"d": d.top(1), "i": d.top(1)}
    if data is None:
        return Summary(havoc=True, flags=unknown, havoc_from=(("unknown_code", -1),))
    given = {k: {str(c): str(t) for c, t in (data.get(k) or {}).items()} for k in ("cells", "regs")}
    cells = {parse_hex(c): _cell_value(t, c) for c, t in given["cells"].items()}
    regs = {r.lower(): _cell_value(t, r) for r, t in given["regs"].items()}
    havoc = bool(data.get("havoc")) or bool(data.get("weak"))
    return Summary(
        cells=cells,
        regs=regs,
        havoc=havoc,
        returns=bool(data.get("returns", True)),
        flags=unknown,
        havoc_from=(("unknown_code", -1),) if havoc else (),
    )


def _cell_value(text: str, cell: str) -> AV:
    """`describe_cell`'s text as a value (unknown where it cannot be read back)."""
    words = text.split()
    unk = 0
    if "bits" in words:  # "... bits $UU unknown"
        unk = int(words[words.index("bits") + 1].lstrip("$"), 16)
    if text == "preserves":
        return AV(8, "sym", sym=(cell, 0xFF, 0, 0, 0))
    if words[0] in ("copies", "transforms"):
        loc = words[1] if words[0] == "copies" else cell
        and_, or_, add = 0xFF & ~unk if words[0] == "copies" else 0xFF, 0, 0
        for i, w in enumerate(words):
            if w == "and":
                and_ = int(words[i + 1].lstrip("$"), 16)
            elif w == "or":
                or_ = int(words[i + 1].lstrip("$"), 16)
            elif w[0] in "+-" and w[1:].isdigit():
                add = int(w) & 0xFF
        return AV(8, "sym", sym=(loc, and_, or_, add, unk))
    if words[0] == "sets" and len(words) == 2:
        v = words[1]
        if v.startswith("$"):
            return d.const(int(v[1:], 16))
        if v.startswith("{"):
            return d.of({int(x.lstrip("$"), 16) for x in v.strip("{}").split(",")})
        if v.startswith("%") and len(v) == 9:
            tv = sum(1 << (7 - i) for i, ch in enumerate(v[1:]) if ch == "1")
            tm = sum(1 << (7 - i) for i, ch in enumerate(v[1:]) if ch == "x")
            return d.tnum(tv, tm)
    return d.top()


def apply_sym(v: AV, base: AV) -> AV:
    assert v.sym is not None
    _loc, and_, or_, add, unk = v.sym
    if (and_, or_, add, unk) == (0xFF, 0, 0, 0):
        return base
    if add == 0:
        bits = d.sym_bits(base)
        if bits is not None:  # the caller's own entry symbol: the masks compose
            loc, fa, oa, ua = bits
            return d.partial(loc, fa & and_, (oa & and_) | or_, (ua & and_) | unk)
        if base.kind != "sym" and base.members(d.MAX_SET) is None:
            bv, bm = d.as_tnum(base)
            return d.tnum(((bv & and_) | or_) & ~unk & 0xFF, ((bm & and_) | unk) & 0xFF)

    def f(x: int) -> tuple[int]:
        return ((((x & and_) | or_) + add) & 0xFF,)

    (out,) = d.ABSTRACT.lift(f, (base,), (8,))
    if unk:
        tv, tm = d.as_tnum(out)
        return d.tnum(tv, tm | unk)
    return out


def describe_cell(v: AV, cell: str) -> str:
    if v.kind == "sym" and v.sym is not None:
        loc, and_, or_, add, unk = v.sym
        if loc == cell and (and_, or_, add, unk) == (0xFF, 0, 0, 0):
            return "preserves"
        parts = []
        # (another location's value names its mask only where it is not the known bits alone,
        # so that the text reads back exactly: `from_record`)
        if and_ != (0xFF if loc == cell else 0xFF & ~unk):
            parts.append(f"and ${and_:02X}")
        if or_:
            parts.append(f"or ${or_:02X}")
        if add:
            parts.append(f"+{add}" if add < 128 else f"-{256 - add}")
        if unk:
            parts.append(f"bits ${unk:02X} unknown")
        if loc != cell:
            return " ".join([f"copies {loc}", *parts])
        return "transforms " + " ".join(parts)
    if v.is_top:
        return "clobbers"
    return f"sets {v}"


def resolve_sym(v: AV, st: AState, env: Env) -> AV:
    """A summary value in the caller's state: symbols of registers or cells applied to the
    caller's value of that register or cell."""
    if v.kind != "sym" or v.sym is None:
        return v
    loc = v.sym[0]
    if loc in ("A", "X", "Y"):
        return apply_sym(v, getattr(st, loc.lower()))
    return apply_sym(v, st.cell(parse_hex(loc), env))


def after_call(st: AState, s: Summary | None, env: Env, pulls_below: bool) -> AState | None:
    """The state after a call to a routine with summary `s` returns (None when it never does).
    `pulls_below`: the callee pulls below its own frame (stack parameters, inline arguments),
    so what is left of the caller's pushes is unknown. No summary yet (not visited in this SCC
    iteration): no effect on memory, the registers unknown. Shared by the oracle and the
    finish stage's per-context walks (`analyze/finish/call_walk.py`)."""
    out = st.copy()
    out.flags = Summary.flags_after(s, st)
    if pulls_below:
        out.stack = None
    if s is None:
        out.a = out.x = out.y = d.top()
        return out
    if not s.returns:
        return None
    # (one update: a summary that rewrites most cells starts the state's notes afresh)
    out.mem.update({c: resolve_sym(v, st, env) for c, v in s.cells.items()})
    if s.havoc:
        gone = env.unguarded(out.mem.keys()) - s.cells.keys()
        r = s.havoc_reach
        if r != EVERY:  # (a bounded havoc: the caller's cells outside its reach keep their values)
            gone = {c for c in gone if holds(r, c)}
        out.mem.update(dict.fromkeys(gone, d.top()))
        out.havoc = True
    elif s.weak:
        entries = tuple((aa, resolve_sym(v, st, env)) for aa, v in s.weak)
        om, done = out.mem, s.cells
        for aa, v in entries:
            # (a cell a 16-bit address set holds lies within its bounds)
            lo, hi = aa.bounds() if aa.width == 16 else (0, 0xFFFF)
            for k in [k for k in om if lo <= k <= hi and k not in done]:
                # (a sweep spares the port and walked instructions, as in `write`)
                if aa.contains(k) and not (k < 2 or env.walked(k)):
                    om[k] = d.join(om[k], v)
        merged = merge_weak(out.weak, entries)
        if merged is None:
            out.havoc, out.weak = True, ()
        else:
            out.weak = merged
    out.a, out.x, out.y = (resolve_sym(s.regs.get(r, d.top()), st, env) for r in ("a", "x", "y"))
    return out


@dataclass
class RunOut:
    pre: dict[int, AState] = field(default_factory=dict)
    exits: list[AState] = field(default_factory=list)
    calls: dict[int, AState] = field(default_factory=dict)  # call site -> state before the JSR
    stores: dict[int, list[tuple[AV, AV, AState]]] = field(default_factory=dict)
    # the stores of a crossed pair (`contexts.crossed_pairs`) once per calling context
    ctx_stores: dict[int, list[tuple[AV, AV, AState]]] = field(default_factory=dict)
    arms: dict[int, set[bool]] = field(default_factory=dict)
    rts: dict[int, AV] = field(default_factory=dict)
    indirect: dict[int, AV] = field(default_factory=dict)
    # (address, the cap met, the routine being run, what was given up: `helpers.Lost` rows)
    widened: list[tuple[int, str, int, tuple[tuple[str, str, str, str], ...]]] = field(
        default_factory=list
    )
    unwinds: bool = False
    # per instruction in a walked loop: its walked pointer pairs' 16-bit values (`Walker.pairs`)
    pairs: dict[int, dict[tuple[int, int], frozenset[int]]] = field(default_factory=dict)
    # per store to an unknown address, where the routine ran once per calling context: each
    # context's state at the store (None: not met there) and its walked pairs (`StoreReach`)
    ctx_reach: dict[
        int, list[tuple[tuple[int, ...], AState | None, dict[tuple[int, int], frozenset[int]]]]
    ] = field(default_factory=dict)
