"""The abstract machine state and the machine wrapper the shared semantics run against.

Memory holds only cells the analysis has a value for. A cell it has never written is read
through the environment (`Env.default`): a loaded byte no instruction ever writes reads as its
image value; anything else is unknown. A store through an unknown address havocs every tracked
cell in its reach except the protected ones (I/O registers and the hardware and KERNAL vectors);
that exemption is a stated limit of the analysis, switched off in the differential test. A CPU
port cell in the reach keeps its value or takes the stored one.

The stack is virtual: values pushed since routine entry, or None once the depth is unknown
(after TXS, or when paths with different depths join).
"""

from __future__ import annotations

import functools
from collections.abc import Iterable
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, field
from itertools import compress, filterfalse
from operator import is_not

from rc64 import kbdata
from rc64.cpu import domain_abstract as d
from rc64.cpu import kept
from rc64.cpu.cells import Cells
from rc64.cpu.domain_abstract import ABSTRACT, AV, AbstractDomain
from rc64.cpu.spans import EVERY, Reach, holds
from rc64.cpu.weak import BOUNDED_WRITE, hits, merge_weak

FLAGS = ("n", "v", "d", "i", "z", "c")


@functools.cache
def _readback(addr: int) -> kbdata.Readback | None:
    """The KB's read model of a chip or CPU-port register (kb/tables/registers.json): which bits
    read back the last write, which are fixed, which are port lines under a DDR. A mirror or an
    I/O address the sheet does not list has none, and reads unknown."""
    return kbdata.readback(addr)


PROTECTED_VECTORS = set(range(0x0314, 0x0334)) | set(range(0xFFFA, 0x10000))
_GUARDED: dict[type, frozenset[int]] = {}


class Env:
    """What the analysis knows about memory outside the state (overridden by the passes)."""

    havoc_protects: bool = True
    # a store that sweeps a range (an indexed store whose index is not known) is taken never
    # to land on the CPU port at $00/$01, as a store to an unknown address is: programs set
    # the port with a store to that one cell
    sweep_spares_port: bool = True
    # Nor does a sweep land on a walked instruction (`walked`: every byte of one, whether some
    # store could reach it by its operand alone or not). A program patches its code with
    # stores to known cells (up to 16, written cell by cell); a sweep over a page of code would
    # make the routine's own operands unknown, its jump back to the loop head among them.
    # A store whose address is a few cells only by its range (its mask of address bits lists
    # more than a store joins cell by cell) stays a bounded store: (address set, value). In a
    # summary that tells the caller "the old value or this one"; joined into each cell it could
    # only say "anything", and knowing the range would cost the caller a value.
    weak_sets: bool = False

    def default(self, addr: int) -> AV:
        return d.top()

    def patched(self, addr: int) -> bool:
        return False

    def walked(self, addr: int) -> bool:
        """A byte of a walked instruction: bounded stores and sweeps spare it (`patched` ones
        and the rest alike), as a store to an unknown address does."""
        return False

    def volatile(self, addr: int) -> tuple[str, AV] | None:
        """What interrupt code may have left in the cell: the kind of interrupt that writes it
        (`irq` or `nmi`) and the join of the values written (unknown when one is not known).
        None when no interrupt code writes it."""
        return None

    def volatile_kind(self, addr: int) -> str | None:
        v = self.volatile(addr)
        return None if v is None else v[0]

    def is_io(self, addr: int) -> bool:
        return 0xD000 <= addr <= 0xDFFF

    def protected(self, addr: int) -> bool:
        return addr < 2 or self.is_io(addr) or addr in PROTECTED_VECTORS

    def guarded(self) -> frozenset[int]:
        """Every protected address (one set per kind of environment: `protected` depends on
        nothing else), for the loops that ask of hundreds of cells at a time."""
        got = _GUARDED.get(type(self))
        if got is None:
            base = Env.protected  # (a subclass may add cells of its own to these, per instance)
            got = _GUARDED[type(self)] = frozenset(a for a in range(0x10000) if base(self, a))
        return got

    def unguarded(self, cells: AbstractSet[int]) -> AbstractSet[int]:
        """The cells of `cells` that a store to an unknown address may change."""
        return cells - self.guarded()

    def reach(self, site: int | None, addr: AV) -> Reach | None:
        """Where the store at `site` can land when its address `addr` is one no run could
        list or bound: every cell here; None when nothing says yet (it reaches nothing)."""
        return EVERY

    def decimal(self) -> AV:
        """Every value the D flag can hold anywhere in the program (taken where a state's D is
        not a constant); unknown when nothing says."""
        return d.top(1)

    def port_ddr(self, addr: int) -> AV:
        """Every value the DDR at `addr` can hold anywhere in the program (read for a port bit
        when the state's DDR is a routine's entry symbol); unknown when nothing says."""
        return d.top()


@dataclass
class AState:
    a: AV = field(default_factory=d.top)
    x: AV = field(default_factory=d.top)
    y: AV = field(default_factory=d.top)
    sp: AV = field(default_factory=d.top)
    flags: dict[str, AV] = field(default_factory=lambda: {f: d.top(1) for f in FLAGS})
    mem: dict[int, AV] = field(default_factory=dict)
    stack: tuple[AV, ...] | None = ()
    havoc: bool = False
    # bounded stores whose cells are not tracked one by one: (address set, value) pairs; an
    # untracked cell an entry covers reads as its default joined with the entry's value
    weak: tuple[tuple[AV, AV], ...] = ()

    def copy(self) -> AState:
        return AState(
            self.a,
            self.x,
            self.y,
            self.sp,
            dict(self.flags),
            self.mem.copy(),
            self.stack,
            self.havoc,
            self.weak,
        )

    def fork(self) -> AState:
        """A copy that shares this state's memory, for a holder that copies it before the
        first write (`AMachine`), or never writes it (the arms of a branch)."""
        return AState(
            self.a, self.x, self.y, self.sp, dict(self.flags), self.mem, self.stack,
            self.havoc, self.weak,
        )  # fmt: skip

    def tracked(self) -> AState:
        """A copy whose memory notes the cells written from here on (`Cells`): the states
        that come from it are joined and compared in those cells alone."""
        out = self.fork()
        out.mem = Cells(self.mem)
        return out

    def cell(self, addr: int, env: Env) -> AV:
        if addr in self.mem:
            return self.mem[addr]
        if self.havoc and not env.protected(addr):
            return d.top()
        v = env.default(addr)
        if not self.weak:
            return v
        vals = hits(self.weak, addr)
        if not vals or (addr in (0, 1) and env.sweep_spares_port) or env.walked(addr):
            return v  # (a sweep spares the port and the bytes of walked instructions)
        for wv in vals:
            v = d.join(v, wv)
        return v

    def join(self, other: AState, env: Env) -> AState:
        sm, om = self.mem, other.mem
        mem = sm.copy()
        put: dict[int, AV] = {}  # (the cells that change: written at once)
        if sm is not om:
            # A state holds hundreds of cells and two states that meet differ in a few: the
            # cells whose values are not one object are found without a Python-level loop
            # (a cell `other` lacks reads as None there, so it is found too). Where both note
            # their writes since one ancestor (`Cells`), only the noted cells are looked at.
            get = om.get
            near = sm.near(om) if type(sm) is Cells else None
            more: list[int] | None = None
            if near is None:
                differ: Iterable[int] = compress(sm, map(is_not, sm.values(), map(get, sm)))
            else:
                differ = [k for k in near if k in sm and sm[k] is not get(k)]
                more = [k for k in near if k not in sm and k in om]
            top, join = d.top(), d.join
            # (with no bounded store to cover it, a cell a state lacks reads as its default)
            oplain, splain, default = not other.weak, not self.weak, env.default
            absent: list[int] = []
            for k in differ:
                b = get(k)
                if b is None:
                    absent.append(k)
                else:
                    put[k] = join(sm[k], b)
            if absent:
                # (`other.cell` says unknown of a cell a havoc took; asked of them all at once)
                gone = env.unguarded(set(absent)) if other.havoc else ()
                for k in absent:
                    v = sm[k]
                    if k in gone:
                        put[k] = top if v.width <= 8 else join(v, top)
                    else:
                        put[k] = join(v, default(k) if oplain else other.cell(k, env))
            if more is None and len(om) != len(sm) - len(absent):
                more = list(filterfalse(sm.__contains__, om))
            if more:  # `other` holds cells this state lacks
                gone = env.unguarded(set(more)) if self.havoc else ()
                for k in more:
                    v = om[k]
                    if k in gone:
                        put[k] = top if v.width <= 8 else join(top, v)
                    else:
                        put[k] = join(default(k) if splain else self.cell(k, env), v)
        if put:
            mem.put(put) if type(mem) is Cells else mem.update(put)
        weak = merge_weak(self.weak, other.weak)
        ss, os_ = self.stack, other.stack
        if ss is not None and os_ is not None and len(ss) == len(os_):
            stack: tuple[AV, ...] | None = (
                ss if ss is os_ else tuple(d.join(a, b) for a, b in zip(ss, os_, strict=True))
            )
        else:
            stack = None
        sf, of = self.flags, other.flags
        join = d.join
        a, x, y, sp = self.a, self.x, self.y, self.sp
        return AState(
            a if a is other.a else join(a, other.a),
            x if x is other.x else join(x, other.x),
            y if y is other.y else join(y, other.y),
            sp if sp is other.sp else join(sp, other.sp),
            dict(sf) if sf is of else kept.join_flags(sf, of),
            mem,
            stack,
            self.havoc or other.havoc or weak is None,
            weak or (),
        )

    def leq(self, other: AState, env: Env) -> bool:
        """Every concrete state this one allows, `other` allows too."""
        leq = d.leq
        if not (
            (self.a is other.a or leq(self.a, other.a))
            and (self.x is other.x or leq(self.x, other.x))
            and (self.y is other.y or leq(self.y, other.y))
            and (self.sp is other.sp or leq(self.sp, other.sp))
        ):
            return False
        sf, of = self.flags, other.flags
        if sf is not of:
            for f in FLAGS:
                if sf[f] is not of[f] and not kept.leq(sf[f], of[f]):
                    return False
        if self.havoc != other.havoc:
            # a store through an unknown address may have changed any cell neither state
            # tracks: such a state is never covered by one without the store (and the reverse
            # is not taken as covered either: the visit is cheap, the comparison is not)
            return False
        if self.weak and self.weak is not other.weak and self.weak != other.weak:
            theirs = dict(other.weak)
            for aa, v in self.weak:
                w = theirs.get(aa)
                if w is None or not leq(v, w):
                    return False
        sm, om = self.mem, other.mem
        if sm is not om:
            get = om.get
            absent = 0
            near = sm.near(om) if type(sm) is Cells else None
            more: Iterable[int] | None = None
            if near is None:
                differ: Iterable[int] = compress(sm, map(is_not, sm.values(), map(get, sm)))
            else:
                differ = [k for k in near if k in sm and sm[k] is not get(k)]
                more = [k for k in near if k not in sm and k in om]
            for k in differ:
                b = get(k)
                if b is None:
                    absent += 1
                    b = other.cell(k, env)
                if not leq(sm[k], b):
                    return False
            if more is None and len(om) != len(sm) - absent:
                more = filterfalse(sm.__contains__, om)
            for k in more or ():
                if not leq(self.cell(k, env), om[k]):
                    return False
        if other.stack is None:
            return True
        if self.stack is None or len(self.stack) != len(other.stack):
            return False
        return all(leq(a, b) for a, b in zip(self.stack, other.stack, strict=True))

    def describe(self) -> dict[str, str]:
        """Known values only, as text (for records and banners)."""
        out: dict[str, str] = {}
        for r in ("a", "x", "y"):
            v = getattr(self, r)
            if not v.is_top:
                out[r.upper()] = str(v)
        for f in FLAGS:
            if not (self.flags[f].is_top or self.flags[f].kind == "sym"):
                out[f.upper()] = str(self.flags[f])
        text = _TEXT
        for k, v in sorted([kv for kv in self.mem.items() if kv[1].kind != "top"]):
            t = text.get(v)  # (the same few hundred values, state after state)
            if t is None:
                if len(text) >= 100_000:
                    text.clear()
                t = text[v] = str(v)
            out[f"${k:04X}"] = t
        if self.stack is None:
            out["stack"] = "?"
        elif self.stack:
            out["stack"] = str(len(self.stack))
        return out


_TEXT: dict[AV, str] = {}  # what `describe` printed for a value


class AMachine:
    """Runs the shared semantics over an AState (mutating it)."""

    dom: AbstractDomain
    site: int | None = None  # the instruction being run (asked of `Env.reach`)

    def __init__(self, state: AState, env: Env, shared: bool = False) -> None:
        self.dom = ABSTRACT
        self.s = state
        self.env = env
        self.writes: list[tuple[AV, AV]] = []
        # the state's memory is another state's too (`AState.fork`): copied at the first write
        self.shared = shared

    # registers and flags delegate to the state
    @property
    def a(self) -> AV:
        return self.s.a

    @a.setter
    def a(self, v: AV) -> None:
        self.s.a = v

    @property
    def x(self) -> AV:
        return self.s.x

    @x.setter
    def x(self, v: AV) -> None:
        self.s.x = v

    @property
    def y(self) -> AV:
        return self.s.y

    @y.setter
    def y(self, v: AV) -> None:
        self.s.y = v

    @property
    def sp(self) -> AV:
        return self.s.sp

    @sp.setter
    def sp(self, v: AV) -> None:
        self.s.sp = v

    @property
    def flags(self) -> dict[str, AV]:
        return self.s.flags

    def decimal(self) -> AV:
        v = self.s.flags["d"]
        if v.is_const:
            return v
        u = self.env.decimal()  # (a D no path knows is still one the program gave it)
        return u if u.is_const else v

    def _io_read(self, addr: int, rb: kbdata.Readback, v: AV) -> AV:
        """A register read of the last write `v`: its bits where the KB says they read back (a
        port bit only while its DDR bit is known to be an output), the fixed bits, the rest
        unknown."""
        st, env = self.s, self.env
        keep = rb.written
        for mask, ddr in rb.ports:
            dc = st.cell(ddr, env)
            dv, dm = d.as_tnum(env.port_ddr(ddr) if dc.kind == "sym" else dc)
            keep |= mask & dv & ~dm
        fixed = rb.fixed1 | rb.fixed0
        unknown = 0xFF & ~(keep | fixed)
        if keep == 0xFF:
            return v
        if unknown == 0xFF:
            return d.top()
        if v.kind == "sym":  # per bit: the entry value's where it reads back, fixed, unknown
            bits = d.sym_bits(v)
            if bits is None:
                return d.tnum(rb.fixed1, unknown | keep)
            loc, fa, oa, ua = bits
            return d.partial(loc, fa & keep, (oa & keep) | rb.fixed1, (ua & keep) | unknown)
        m = v.members(8)
        if unknown == 0 and m is not None:
            return d.of({(x & keep) | rb.fixed1 for x in m})
        vv, vm = d.as_tnum(v)
        tm = unknown | (vm & keep)
        return d.tnum(((vv & keep) | rb.fixed1) & ~tm, tm)

    def _read1(self, addr: int) -> AV:
        env, st = self.env, self.s
        # the CPU port ($00/$01) and the chips read by their KB read model
        rb = _readback(addr) if env.is_io(addr) or addr < 2 else None
        if rb is None and env.is_io(addr):
            return d.top()
        vol = env.volatile(addr)
        base = None
        # an interrupt handler may have written it since: an IRQ only while I is not known set,
        # an NMI whatever I is
        if vol is not None and (
            vol[0] == "nmi" or not (st.flags["i"].is_const and st.flags["i"].const == 1)
        ):
            if vol[1].is_top:
                return d.top()
            base = vol[1]
        v = st.cell(addr, env)
        if base is not None:
            v = d.join(v, base)
        # (what a handler wrote reads back through the register's read model too)
        return v if rb is None else self._io_read(addr, rb, v)

    def read(self, addr: AV) -> AV:
        m = addr.members(16)
        if m is None:
            return d.top()
        out: AV | None = None
        for a in m:
            v = self._read1(a & 0xFFFF)
            out = v if out is None else d.join(out, v)
        assert out is not None
        return out

    def write(self, addr: AV, value: AV) -> None:
        self.writes.append((addr, value))
        m = addr.members(16)
        st = self.s
        if self.shared:
            st.mem, self.shared = st.mem.copy(), False
        if m is not None and addr.hi >= 0 and self.env.weak_sets and addr.tm.bit_count() > 4:
            m = None  # (its mask alone lists too many cells: a bounded store, as without the range)
        if m is None and addr.kind in ("set", "tnum"):
            lo, hi = addr.bounds()
            if hi - lo < BOUNDED_WRITE:
                # A bounded indexed store (`STA $0400,Y` with Y unknown): a weak update. Tracked
                # cells in range join the value; the rest are covered by a weak entry, so
                # neither the image default nor a summary's "preserves" survives it. Cells
                # outside the range keep their values.
                spare, code = self.env.sweep_spares_port, self.env.walked
                for k in [k for k in st.mem if lo <= k <= hi and addr.contains(k)]:
                    if not (spare and k in (0, 1)) and not code(k):
                        st.mem[k] = d.join(st.mem[k], value)
                got = merge_weak(st.weak, ((addr, value),))
                if got is None:
                    # too many to keep: the cells the state does not track are unknown. The
                    # ones it tracks keep their values: each bounded store was joined into
                    # those in its range when it ran, and reached no other
                    st.havoc, st.weak = True, ()
                else:
                    st.weak = got
                return
        if m is None:
            # An unknown address spares the CPU port only where its reach cannot hold it: a
            # port cell in reach keeps its value or takes the stored one.
            r = self.env.reach(self.site, addr)
            port = {c: st.cell(c, self.env) for c in (0, 1) if holds(r, c)}
            self._havoc(r)
            for c, old in port.items():
                st.mem[c] = d.join(old, value)
            return
        if len(m) == 1:
            st.mem[next(iter(m)) & 0xFFFF] = value
            return
        for a in m:
            a &= 0xFFFF
            if not (self.env.sweep_spares_port and a in (0, 1)):
                st.mem[a] = d.join(st.cell(a, self.env), value)

    def _havoc(self, reach: Reach | None = EVERY) -> None:
        """A store to an unknown address: every cell the state tracks in `reach` is unknown
        (a tracked cell outside it keeps its value), and so is every cell it does not track."""
        st = self.s
        if self.shared:
            st.mem, self.shared = st.mem.copy(), False
        gone: Iterable[int] = (
            self.env.unguarded(st.mem.keys()) if self.env.havoc_protects else st.mem
        )
        if reach is None:
            gone = ()
        elif reach is not EVERY and reach != EVERY:
            if len(reach) == 1:
                ((lo, hi),) = reach
                gone = [c for c in gone if lo <= c <= hi]
            else:
                gone = [c for c in gone if holds(reach, c)]
        st.mem.update(dict.fromkeys(gone, d.top()))
        st.havoc = True
        st.weak = ()

    def push(self, value: AV) -> None:
        st = self.s
        if st.stack is not None:
            st.stack = (*st.stack, value)
        (st.sp,) = self.dom.lift(_sp_dec, (st.sp,), (8,))

    def pull(self) -> AV:
        st = self.s
        (st.sp,) = self.dom.lift(_sp_inc, (st.sp,), (8,))
        if st.stack:
            v = st.stack[-1]
            st.stack = st.stack[:-1]
            return d.top() if kept.held(v) else v  # (a pushed status byte is no value: `kept`)
        st.stack = None if st.stack is None else st.stack
        return d.top()

    def operand(self, addr: int, length: int, raw: int) -> AV:
        if length == 0:
            return d.const(0)
        cells = [(addr + i) & 0xFFFF for i in range(length)]
        if not any(self.env.patched(c) for c in cells):
            return d.const(raw, 8 * length)
        lo = self._read1(cells[0])
        if length == 1:
            return lo
        (w,) = self.dom.lift(_word, (lo, self._read1(cells[1])), (16,))
        return w


def sp_below(sp: AV, n: int) -> AV:
    """The stack pointer after `n` bytes are pushed (a `JSR`: 2; an interrupt: 3)."""
    c = sp.const
    if c is not None:
        return d.const((c - n) & 0xFF)
    if sp.is_top:
        return sp
    (v,) = ABSTRACT.lift(lambda x: ((x - n) & 0xFF,), (sp,), (8,))
    return v


def _sp_dec(sp: int) -> tuple[int]:
    return ((sp - 1) & 0xFF,)


def _sp_inc(sp: int) -> tuple[int]:
    return ((sp + 1) & 0xFF,)


def _word(lo: int, hi: int) -> tuple[int]:
    return (lo | hi << 8,)
