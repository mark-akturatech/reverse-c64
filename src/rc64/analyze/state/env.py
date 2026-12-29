"""Memory outside the abstract state: what a cell no path has written reads as.

`ProgramEnv` is the whole-program view (seed values, image bytes, the join of stored values
for written cells); `SymbolicEnv` is the summary view (every cell reads as its own entry symbol,
except image constants nothing writes).
"""

from __future__ import annotations

from collections.abc import Set as AbstractSet
from typing import Any

from rc64.analyze.util import hx
from rc64.cpu import domain_abstract as d
from rc64.cpu.domain_abstract import AV
from rc64.cpu.spans import EVERY, Reach, holds
from rc64.cpu.state import AMachine, AState, Env
from rc64.load.image import Image

SPARED = ("spared",)  # trace key: the cells unknown stores took in a run
# per interrupt kind, each handler store no run could list: (reach, unbounded, handler roots)
# and the join of the values they store
Wild = dict[str, tuple[tuple[Reach, bool, tuple[str, ...], AV], ...]]


class ProgramEnv(Env):
    """Memory outside the state. A cell no walked instruction writes reads as its seed value or
    image byte. A written cell that is loaded reads as the join of its image byte and every value
    the program stores to it (`stored`, iterated to a fixpoint from below by the pass); a written
    cell that is not loaded is unknown."""

    def __init__(
        self, img: Image, seed_cells: dict[int, int], written: set[int], patched: set[int]
    ) -> None:
        self.img, self.seed, self.written, self._patched = img, seed_cells, written, patched
        # what `default` said of each cell since `stored` was last set (the answer depends on
        # nothing else, and the same object each time lets two states' cells compare at once)
        self._defaults: dict[int, AV] = {}
        self._stored: dict[int, AV] = {}
        # cells interrupt code writes: the interrupt kind and the join of the values written
        self.irq_values: dict[int, tuple[str, AV]] = {}
        # while a routine is computed, every answer this env gives is noted here (the routine's
        # results can be kept in a later sweep only when the same questions get the same answers)
        self.rec: dict[tuple[Any, ...], Any] | None = None
        # the values the CPU port's cells can hold anywhere (`port_values`, set per sweep)
        self.port_universe: dict[int, AV] = {}
        # the values the D flag can hold anywhere (`flag_d`, set per sweep)
        self.d_universe: AV = d.top(1)
        self._guard: frozenset[int] | None = None
        self.code: frozenset[int] = frozenset()  # every byte of a walked instruction
        # per store whose address no run lists or bounds: the cells it can reach (`StoreReach`);
        # a store not named reaches nothing yet, unless `reach_all` (the answer did not settle)
        self.reaches: dict[int, Reach] = {}
        self.reach_all = False
        # cells a wrapping counter keeps within a range (`cell_range`, `counters`)
        self.ranges: dict[int, frozenset[int]] = {}
        self._wild: Wild = {}
        self._wild_at: dict[int, tuple[str, tuple[str, ...], AV] | None] = {}

    @property
    def stored(self) -> dict[int, AV]:
        """The join of every value the program stores to each patched cell (set whole by the
        pass, never changed in place)."""
        return self._stored

    @stored.setter
    def stored(self, value: dict[int, AV]) -> None:
        self._stored = value
        self._defaults.clear()

    # what a store no program run has met yet reaches: nothing (the answer is found from below)
    unreached: Reach | None = None

    def reach(self, site: int | None, addr: AV) -> Reach | None:
        if site is None:
            return EVERY
        # (when the reaches did not settle every store reaches every cell: a traced answer
        # like the reach itself, so no run computed under one is kept under the other)
        v = EVERY if self.reach_all else self.reaches.get(site)
        if self.rec is not None:
            self.rec[("reach", site)] = v
        if v is not None:
            return v
        # (an address with known bits or a range reaches no further than its own bounds)
        return (addr.bounds(),) if addr.kind in ("set", "tnum") else self.unreached

    def decimal(self) -> AV:
        if self.rec is not None:
            self.rec[("flag_d",)] = self.d_universe
        return self.d_universe

    @property
    def irq_wild(self) -> Wild:
        """Handler stores to addresses no run could list (`irq_model`), per interrupt kind."""
        return self._wild

    @irq_wild.setter
    def irq_wild(self, value: Wild) -> None:
        self._wild = value
        self._wild_at.clear()

    def wild(self, addr: int) -> tuple[str, tuple[str, ...], AV] | None:
        """The interrupt kind, the handlers whose unlisted stores can land on `addr` and the
        join of the values they store. Such a
        store is one of the program's own: a bounded one spares the port and walked code as a
        sweep does; an unbounded one the port, I/O, the vectors and walked code as a havoc
        does. (The port is never interrupt-written: a handler hands it back, `_irq_cells`.)"""
        try:
            return self._wild_at[addr]
        except KeyError:
            pass
        kinds: set[str] = set()
        roots: set[str] = set()
        val: AV | None = None
        if addr >= 2 and addr not in self.code:
            for kind, entries in self._wild.items():
                for r, wide, by, v in entries:
                    if holds(r, addr) and not (wide and Env.protected(self, addr)):
                        kinds.add(kind)
                        roots.update(by)
                        val = v if val is None else d.join(val, v)
        got = None
        if val is not None:
            got = ("nmi" if "nmi" in kinds else "irq", tuple(sorted(roots)), val)
        self._wild_at[addr] = got
        return got

    def wild_store(self, st: AState) -> None:
        """`st` after every unlisted handler store (a handler's next entry holds them): each
        cell one can land on keeps its value or takes a stored one. An unbounded store's
        untracked cells cannot be named one by one, so the state is marked as after a store to
        an unknown address; the cells it tracks outside every reach keep their values."""
        for _kind, entries in sorted(self._wild.items()):
            for r, wide, _by, v in entries:
                if not wide:
                    for lo, hi in r:
                        AMachine(st, self).write(d.ranged(0, 0xFFFF, lo, hi, 16), v)
                    continue
                for c in [c for c in self.unguarded(st.mem.keys()) if holds(r, c)]:
                    st.mem[c] = d.join(st.mem[c], v)
                st.havoc, st.weak = True, ()

    def port_ddr(self, addr: int) -> AV:
        v = self.port_universe.get(addr, d.top())
        if self.rec is not None:
            self.rec[("port_ddr", addr)] = v
        return v

    def volatile(self, addr: int) -> tuple[str, AV] | None:
        v = self.irq_values.get(addr)
        if self._wild and (w := self.wild(addr)) is not None:
            kind = "nmi" if w[0] == "nmi" or (v is not None and v[0] == "nmi") else "irq"
            v = (kind, w[2] if v is None else d.join(v[1], w[2]))
        if self.rec is not None:
            self.rec[("volatile", addr)] = v
        return v

    def initial(self, addr: int) -> AV | None:
        if addr in self.seed:
            return d.const(self.seed[addr])
        if self.img.loaded(addr):
            return d.const(self.img.read(addr))
        return None

    def default(self, addr: int) -> AV:
        v = self._defaults.get(addr)
        if v is None:
            v = self._defaults[addr] = self.cell_default(addr)
        if self.rec is not None:
            self.rec[(self.tag, addr)] = v
        return v

    tag = "default"

    def cell_default(self, addr: int) -> AV:
        init = self.initial(addr)
        if addr not in self.written:
            return init if init is not None else d.top()
        if init is None or addr not in self.stored and addr not in self._patched:
            return d.of(self.ranges[addr]) if addr in self.ranges else d.top()
        return d.join(init, self.stored[addr]) if addr in self.stored else init

    def patched(self, addr: int) -> bool:
        v = addr in self._patched
        if self.rec is not None:
            self.rec[("patched", addr)] = v
        return v

    def walked(self, addr: int) -> bool:
        v = addr in self.code
        if self.rec is not None:
            self.rec[("code", addr)] = v
        return v

    # A store to an unknown address is taken never to change a walked instruction, as it never
    # changes the port, I/O or the vectors: a program that patches its code does so with stores
    # whose address is known. Without this, one such store makes every operand in reach of
    # an indexed store unknown, the address of the next `STA abs` among them.
    # That holds for every byte of a walked instruction, written by some store or not: an
    # instruction with one patched byte is read through the state, and its other bytes must not
    # read as unknown after an unknown store (a `JMP` with a patched low byte would go nowhere).
    def protected(self, addr: int) -> bool:
        if super().protected(addr):
            return True
        v = addr in self.code
        if self.rec is not None:
            self.rec[("code", addr)] = v
        return v

    def guarded(self) -> frozenset[int]:
        if self._guard is None:
            self._guard = super().guarded() | self.code
        return self._guard

    # What a run is told of the guarded set is noted cell by cell, not as the whole set: the set
    # grows with every walked instruction, and a run that never held the new cell is the same
    # run.
    def unguarded(self, cells: AbstractSet[int]) -> AbstractSet[int]:
        gone = cells - self.guarded()
        rec = self.rec
        if rec is not None:
            # (the method form walks `cells`; `&` with a dict view would walk all the code)
            for c in self.code.intersection(cells):
                rec[("code", c)] = True
            took = rec.get(SPARED)
            if took is None:
                rec[SPARED] = frozenset(gone)
            elif not gone <= took:
                rec[SPARED] = took | gone
        return gone


class SymbolicEnv(ProgramEnv):
    """Summary mode: every cell reads as its own entry symbol, except image constants that
    nothing writes (a table the routine reads is the same whoever calls it)."""

    tag = "symbolic"
    weak_sets = True
    # A summary's store whose address is an entry symbol has a reach only where a program run
    # could not list the address either. Where it could, nothing here says which cells: every
    # cell, as before the reach.
    unreached = EVERY

    def cell_default(self, addr: int) -> AV:
        if (
            self.img.loaded(addr)
            and addr not in self.written
            and addr not in self.seed
            or addr in self._patched
        ):
            return super().cell_default(addr)
        return d.symbol(hx(addr))
