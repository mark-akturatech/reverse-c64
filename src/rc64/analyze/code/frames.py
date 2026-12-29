"""Where each `RTS` and `RTI` of a routine goes, from what it pulls.

A small symbolic run over a routine's own instructions, callees first. It follows the stack
relative to the routine's entry stack pointer: slot 1 and 2 hold the routine's return address
(low, high), slots 3 and up the caller's frame, slots 0 and down what the routine pushed. The
values are the slot a byte came from (`("s", k)`), a constant (`("c", v)`), something computed
from a slot (`("k", k)`: the return address plus inline arguments), the stack pointer after
`TSX` (`("sp", off)`), or None (not known). A, X, Y, the stack and the cells the routine stores
by absolute or zero-page address are tracked; a call clears the registers and cells.

Each exit (an `RTS`, an `RTI`, a `JMP` into the KERNAL's interrupt tail, which pulls Y, X and A
and returns with `RTI`, and a call to a routine that returns above its caller) is one of:
- `return`: the `RTS` pulls slots 1 and 2 (the return address as the `JSR` pushed it);
- `rti`: the `RTI` pulls the interrupt frame's own address;
- `above`: the `RTS` pulls the caller's frame (slots `3 + pops`, `4 + pops`): the routine
  returns to its caller's caller, the caller's `JSR` does not continue;
- `pushed`: the `RTS` or `RTI` pulls bytes the routine put there (pushed, or stored into its
  frame after `TSX`): a dispatch, to `target` when both bytes are constants;
- `computed`: the return address the routine pulled, changed (inline arguments stepped over);
- `unknown`: the stack depth or the bytes pulled are not known.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from rc64.analyze.util import hx, parse_hex

Val = tuple[Any, ...] | None
# the KERNAL's interrupt tails: each ends `PLA / TAY / PLA / TAX / PLA / RTI`
KERNAL_TAILS = frozenset({0xEA31, 0xEA81, 0xFEBC})
REGS = {"a", "x", "y"}
WRITES_A = {"adc", "sbc", "and", "ora", "eor", "asl", "lsr", "rol", "ror", "lax", "anc", "alr"}
WRITES_A |= {"arr", "slo", "rla", "sre", "rra", "isc", "las", "xaa"}
CALC = {"adc", "sbc", "and", "ora", "eor"}
MAX_VISITS = 6
MAX_DEPTHS = 4  # stack depths followed apart at one instruction
RESET = -0x1000  # the stack offset after `TXS` from a value not taken by `TSX`


@dataclass
class Frame:
    sp: int | None = 0
    stack: dict[int, Val] = field(default_factory=dict)
    regs: dict[str, Val] = field(default_factory=lambda: {"a": None, "x": None, "y": None})
    cells: dict[int, Val] = field(default_factory=dict)

    def copy(self) -> Frame:
        return Frame(self.sp, dict(self.stack), dict(self.regs), dict(self.cells))

    def join(self, o: Frame) -> Frame:
        if self.sp != o.sp:
            out = Frame(None, {}, {}, {})
        else:
            keys = self.stack.keys() | o.stack.keys()
            out = Frame(self.sp, {k: _same(self._slot(k), o._slot(k)) for k in keys}, {}, {})
        out.regs = {r: _same(self.regs[r], o.regs[r]) for r in REGS}
        out.cells = {c: v for c, v in self.cells.items() if c in o.cells and o.cells[c] == v and v}
        return out

    def _slot(self, k: int) -> Val:
        return self.stack.get(k, ("s", k) if k >= 1 else None)

    def push(self, v: Val) -> None:
        if self.sp is None:
            return
        self.stack[self.sp] = v
        self.sp -= 1

    def pull(self) -> tuple[int | None, Val]:
        if self.sp is None:
            return None, None
        self.sp += 1
        if self.sp < 1 and self.sp not in self.stack:
            return None, None  # (below the routine's frame and never pushed: not known)
        return self.sp, self._slot(self.sp)


def _same(a: Val, b: Val) -> Val:
    return a if a == b else None


@dataclass
class Exit:
    site: int
    kind: str
    pops: int = 0
    target: int | None = None
    via: str = ""
    drop: int | None = 0  # bytes of the caller's frame a return pulls (None: not known)

    def data(self) -> dict[str, Any]:
        out: dict[str, Any] = {"site": hx(self.site), "kind": self.kind}
        if self.pops:
            out["pops"] = self.pops
        if self.target is not None:
            out["target"] = hx(self.target)
        if self.via:
            out["via"] = self.via
        if self.drop != 0:
            out["drop"] = self.drop
        return out


@dataclass
class Frames:
    exits: list[Exit] = field(default_factory=list)
    frame_stores: set[int] = field(default_factory=set)  # stores into the frame of known slot
    resets: bool = False  # it sets a new stack pointer: its callers' frames are gone

    @property
    def kinds(self) -> set[str]:
        return {x.kind for x in self.exits}


def _rts(site: int, f: Frame, via: str = "") -> Exit:
    (k1, lo), (_k2, hi) = f.pull(), f.pull()
    x = _classify(site, k1, lo, hi, 1, via)
    if x.kind == "return" and f.sp != 2 and not (f.sp is not None and f.sp < RESET // 2):
        # (after a new stack the caller's frame is gone anyway: `resets`)
        # the caller's bytes it pulled too (stack parameters): None when not known
        x.drop = None if f.sp is None else f.sp - 2
    return x


def _rti(site: int, f: Frame, via: str = "") -> Exit:
    f.pull()  # the status byte
    (k1, lo), (_k2, hi) = f.pull(), f.pull()
    if lo and lo[0] == "s" and hi == ("s", lo[1] + 1):
        return Exit(site, "rti", via=via)  # the interrupted code's own address
    return _classify(site, k1, lo, hi, 0, via or "rti")


def _classify(site: int, k: int | None, lo: Val, hi: Val, add: int, via: str) -> Exit:
    if k is None:
        return Exit(site, "unknown", via=via)
    if lo and hi and lo[0] == "c" and hi[0] == "c":
        return Exit(site, "pushed", target=((hi[1] << 8 | lo[1]) + add) & 0xFFFF, via=via)
    if lo and hi and lo[0] == "s" and hi == ("s", lo[1] + 1):
        if lo[1] == 1:
            return Exit(site, "return", via=via)
        if lo[1] >= 3:
            return Exit(site, "above", pops=lo[1] - 3, via=via)
    if any(v and v[0] == "k" and v[1] in (1, 2) for v in (lo, hi)):
        return Exit(site, "computed", via=via)
    if k + 1 <= 0:
        return Exit(site, "pushed", via=via)  # bytes the routine pushed: a dispatch
    return Exit(site, "unknown", via=via)


def analyse(
    entry: int,
    order: list[int],
    ins: dict[int, dict[str, Any]],
    succ: Callable[[int], list[tuple[int, str, dict[str, Any]]]],
    callee: Callable[[int], Frames | None],
) -> Frames:
    """The exits of the routine at `entry`. `order`: its instructions; `succ(a)`: the edges out
    of `a` (target, kind, edge data); `callee(t)`: a called routine's exits (None: unknown)."""
    members = set(order)
    out = Frames()
    exits: dict[tuple[Any, ...], Exit] = {}
    # (one state per instruction and stack depth: paths that reach an `RTS` with different
    # depths are different exits, a return and a return above the caller)
    states: dict[tuple[int, int | None], Frame] = {}
    depths: dict[int, set[int | None]] = {}
    visits: dict[tuple[int, int | None], int] = {}
    work = [(entry, Frame())]
    while work:
        a, f = work.pop()
        if a not in members:
            continue
        seen = depths.setdefault(a, set())
        if f.sp not in seen and len(seen) >= MAX_DEPTHS:
            f = Frame(None, {})
        seen.add(f.sp)
        key = (a, f.sp)
        old = states.get(key)
        if old is not None:
            j = old.join(f)
            if j == old:
                continue
            visits[key] = visits.get(key, 0) + 1
            f = j if visits[key] < MAX_VISITS else Frame(None, {})
            if f.sp != key[1]:
                work.append((a, f))
                continue
        states[key] = f
        f = f.copy()
        i = ins[a]
        mn, mode, op = i["mn"], i["mode"], i.get("op")
        edges = succ(a)
        if mn == "rts":
            _add(exits, _rts(a, f))
            continue
        if mn == "rti":
            _add(exits, _rti(a, f))
            continue
        tail = mn == "jmp" and mode == "abs" and op in KERNAL_TAILS
        if tail and any(e.get("external") for _t, _k, e in edges):
            for _ in range(3):
                f.pull()
            _add(exits, _rti(a, f, "kernal"))
            continue
        if mn == "jsr":
            got = [callee(t) for t, k, _e in edges if k == "call"]
            f.regs = {"a": None, "x": None, "y": None}
            f.cells = {}
            back = not got or None in got
            for fr in got:
                if fr is None:
                    continue
                back = back or bool(fr.kinds - {"above"}) or not fr.exits
                for x in fr.exits:
                    if x.kind == "above":
                        g = f.copy()
                        for _ in range(x.pops):
                            g.pull()
                        _add(exits, _rts(a, g, "call"))
                drops = {x.drop for x in fr.exits if x.kind == "return"}
                if (
                    fr.resets
                    or len(drops) > 1
                    or None in drops
                    or (fr.kinds & {"unknown"} and not fr.kinds & {"return", "computed", "pushed"})
                ):
                    f.sp = None
                elif drops and f.sp is not None:
                    f.sp += drops.pop() or 0  # (stack parameters it took off this frame)
            if not back:
                continue  # every way out of the callee returns above this routine
        else:
            _step(f, mn, mode, op, a, out)
        for t, kind, e in edges:
            if kind in ("fallthrough", "branch", "jump") and not e.get("external"):
                work.append((t, f))
    out.exits = [exits[k] for k in sorted(exits, key=lambda k: (k[0], k[1], k[2], k[3] or -1))]
    return out


def _add(exits: dict[tuple[Any, ...], Exit], x: Exit) -> None:
    exits.setdefault((x.site, x.kind, x.pops, x.target, x.via), x)


def _step(f: Frame, mn: str, mode: str, op: int | None, site: int, out: Frames) -> None:
    r = f.regs
    if mn == "pha":
        f.push(r["a"])
    elif mn == "php":
        f.push(("p",))
    elif mn == "pla":
        r["a"] = f.pull()[1]
    elif mn == "plp":
        f.pull()
    elif mn == "tsx":
        r["x"] = ("sp", f.sp) if f.sp is not None else None
    elif mn == "txs":
        x = r["x"]
        if x and x[0] == "sp":
            f.sp = x[1]
        else:
            # a new stack (`LDX #$F8 / TXS`): what is pushed from here on is still followed,
            # nothing below it is the routine's frame, and the caller's frame is gone
            f.sp, f.stack = RESET, {}
            out.resets = True
    elif mn in ("tax", "tay", "txa", "tya"):
        r[mn[2]] = r[mn[1]]
    elif mn in ("lda", "ldx", "ldy"):
        r[mn[2]] = _load(f, mode, op)
    elif mn in ("sta", "stx", "sty"):
        _store(f, mn[2], mode, op, site, out)
    elif mn in ("inx", "iny", "dex", "dey"):
        reg = r[mn[2]]
        step = 1 if mn[0] == "i" else -1
        if reg and reg[0] == "sp":
            r[mn[2]] = ("sp", reg[1] + step)
        else:
            r[mn[2]] = ("k", reg[1]) if reg and reg[0] in ("s", "k") else None
    elif mn in CALC or (mn in WRITES_A and mode == "acc"):
        src = _load(f, mode, op) if mn in CALC else None
        from_slot = [v[1] for v in (r["a"], src) if v and v[0] in ("s", "k")]
        r["a"] = ("k", from_slot[0]) if from_slot else None
    else:
        _clobber(f, mn, mode, op)


def _load(f: Frame, mode: str, op: int | None) -> Val:
    if op is None:
        return None
    if mode == "imm":
        return ("c", op)
    if mode in ("abs", "zp"):
        return f.cells.get(op)
    if mode == "abx" and 0x100 <= op <= 0x1FF:
        x = f.regs["x"]
        if x and x[0] == "sp" and f.sp is not None:
            return f._slot(op - 0x100 + x[1])
    return None


def _store(f: Frame, reg: str, mode: str, op: int | None, site: int, out: Frames) -> None:
    v = f.regs[reg]
    if op is None:
        f.cells = {}
        return
    if mode in ("abs", "zp"):
        f.cells[op] = v
        return
    if mode in ("abx", "aby") and 0x100 <= op <= 0x1FF:
        ix = f.regs["x" if mode == "abx" else "y"]
        if ix and ix[0] == "sp" and f.sp is not None:
            f.stack[op - 0x100 + ix[1]] = v
            if v and v[0] == "c":
                out.frame_stores.add(site)
            return
        # an index not from `TSX`: the stack page as plain memory (the oracle's `stack_write`
        # question says it may move a return address); the frame is taken as it was
        return
    if mode in ("abx", "aby"):
        f.cells = {c: x for c, x in f.cells.items() if not op <= c < op + 0x100}
        return
    if mode in ("zpx", "zpy"):
        f.cells = {c: x for c, x in f.cells.items() if c >= 0x100}
        return
    f.cells = {}  # through a pointer: any cell


def _clobber(f: Frame, mn: str, mode: str, op: int | None) -> None:
    """Registers and cells an instruction the run does not follow may change."""
    if mn in ("ldx", "lax", "sbx", "las"):
        f.regs["x"] = None
    if mn in ("ldy",):
        f.regs["y"] = None
    if mn in WRITES_A or mn == "lax":
        f.regs["a"] = None
    if mn in ("inc", "dec", "asl", "lsr", "rol", "ror", "slo", "rla", "sre", "rra", "dcp", "isc"):
        if mode in ("abs", "zp") and op is not None:
            v = f.cells.get(op)
            f.cells[op] = ("k", v[1]) if v and v[0] in ("s", "k") else None
        elif mode != "acc":
            f.cells = {}
    if mn in ("sax", "sha", "shx", "shy", "tas"):
        f.cells = {}


def parse_exits(data: list[dict[str, Any]]) -> Frames:
    """A routine record's `exits` back as `Frames` (for callers in a later pass)."""
    return Frames(
        [
            Exit(
                parse_hex(x["site"]),
                x["kind"],
                int(x.get("pops", 0)),
                parse_hex(x["target"]) if x.get("target") else None,
                x.get("via", ""),
                x.get("drop", 0),
            )
            for x in data
        ]
    )
