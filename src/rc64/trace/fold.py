"""Folding executed instructions into a trace model: the one code path both recorders use.

A recorder knows how it learns what ran (the machine recorder from its own core's bus, the VICE
recorder from the emulator's CPU history); `Fold` is what they then do with it, so that a
record means the same thing whichever recorder saw it:

- `note_exec`: an instruction ran. Its bytes are executed, its start is an instruction start,
  and the values A, X, Y, SP and the `$01` latch held when it started join its value sets;
- `note_write`: a byte was written. It joins the phase's writes and the writes kept as patches
  (a write into a byte that executes anywhere in the run), it forgets a return address the
  stack slot held, and a tracked configuration cell gets the frame;
- `settle`: the instruction has run and the next PC is known. A `JSR` or `BRK` remembers the
  return address it pushed; an `RTS`/`RTI` to an address nothing pushed, a `JMP (ind)` and a
  `JSR`/`JMP` whose operand the run wrote are transfers; an interrupt that entered a ROM is
  resolved to the handler the ROM reaches;
- `entered`: an interrupt (or `BRK`) reached its vector's target;
- `enter`: the run is in another phase from here on;
- `finish`: keep, per phase, the writes into bytes that executed.

Reads are `self.ph.read.add(addr)`: nothing more happens to one.

The host supplies two answers about the machine as it stands: `io_visible()` (is the I/O area
banked in, so that a write to `$D000-$DFFF` is a register write) and `in_rom(addr)`.
"""

from __future__ import annotations

from rc64.analyze.data.memory_roles import fold_io
from rc64.trace import inputs
from rc64.trace.tracefile import REGS, Handler, Patch, Phase, Trace, Transfer, Values

# configuration cells whose writes are kept by frame: the port, the VIC-II mode, bank and
# interrupt registers, the CIA interrupt masks and the interrupt vectors in RAM
TRACKED = frozenset(
    {0x0001, 0xD011, 0xD015, 0xD016, 0xD018, 0xD01A, 0xDC0D, 0xDD00, 0xDD02, 0xDD0D}
    | set(range(0x0314, 0x031A))
    | set(range(0xFFFA, 0x10000))
)
ANY = -1  # a return address an interrupt pushed that the recorder could not see


class Fold:
    def __init__(self, recorder: str) -> None:
        self.trace = Trace(recorder, "")
        self.frame = 0
        self.site = 0  # the instruction running (the writer of a patch)
        self.written = bytearray(0x10000)
        self.ret_slots: dict[int, int] = {}  # stack slot of a pushed return's low byte -> target
        self.irq_open: tuple[int, str, int | None, int] | None = None  # vector, source, port, at
        self._writes: dict[str, dict[int, Patch]] = {}
        self._lens: dict[str, dict[int, int]] = {}
        self._last: dict[str, dict[int, tuple[int | None, ...]]] = {}
        self.enter(inputs.DEFAULT_PHASE)

    # ---- what the host knows --------------------------------------------------------------------

    def io_visible(self) -> bool:
        raise NotImplementedError

    def in_rom(self, addr: int) -> bool:
        raise NotImplementedError

    # ---- phases ---------------------------------------------------------------------------------

    def enter(self, name: str) -> None:
        self.ph: Phase = self.trace.phase(name, self.frame)
        self._wv = self._writes.setdefault(name, {})
        self._len = self._lens.setdefault(name, {})
        self._seen = self._last.setdefault(name, {})

    # ---- one instruction ------------------------------------------------------------------------

    def note_exec(self, pc: int, n: int, state: tuple[int | None, ...]) -> None:
        """The `n`-byte instruction at `pc` starts with `state` (A, X, Y, SP, the `$01` latch; a
        value the recorder does not know is None and joins nothing)."""
        if self._len.get(pc) != n:
            self._len[pc] = n
            self.ph.starts.add(pc)
            self.ph.exec.update((pc + i) & 0xFFFF for i in range(n))
        if self._seen.get(pc) != state:
            self._seen[pc] = state
            regs = self.ph.values.get(pc)
            if regs is None:
                regs = self.ph.values[pc] = {r: Values() for r in REGS}
            for r, v in zip(REGS, state, strict=True):
                if v is not None:
                    regs[r].add(v)

    def note_write(self, a: int, value: int | None) -> None:
        """The instruction at `site` wrote `value` to `a` (None: a value the recorder does not
        know; the write and its writer are kept, the value is not)."""
        ph = self.ph
        ph.write.add(a)
        self.written[a] = 1
        p = self._wv.get(a)
        if p is None:
            p = self._wv[a] = Patch()
        if value is not None:
            p.values.add(value)
        p.sites.add(self.site)
        if 0x100 <= a < 0x200 and self.ret_slots:
            self.ret_slots.pop(a, None)
            self.ret_slots.pop(a - 1, None)
        if value is None:
            return
        cell = fold_io(a)[0] if 0xD000 <= a < 0xE000 and self.io_visible() else a
        if cell in TRACKED:
            ph.config.setdefault((cell, value), set()).add(self.frame)

    def patched(self, pc: int, mn: str, mode: str) -> bool:
        """Is this a `JSR`/`JMP` whose operand bytes the run wrote? (Asked before it runs.)"""
        return (
            mode == "abs"
            and (mn == "jsr" or mn == "jmp")
            and bool(self.written[pc + 1 & 0xFFFF] or self.written[pc + 2 & 0xFFFF])
        )

    def settle(
        self,
        pc: int,
        mn: str,
        mode: str,
        operand: int | None,
        sp0: int,
        nxt: int | None,
        patched: bool,
        port: int | None,
    ) -> None:
        """The instruction at `pc` (stack pointer `sp0` before it) has run and control is at
        `nxt` (None: the recorder could not see where it went, an interrupt came first)."""
        if mn == "jsr":
            self.ret_slots[0x100 + (sp0 - 1 & 0xFF)] = pc + 3 & 0xFFFF
        elif mn == "rts" or mn == "rti":
            slot = 0x100 + (sp0 + (1 if mn == "rts" else 2) & 0xFF)
            pushed = self.ret_slots.pop(slot, None)
            if nxt is not None and pushed != nxt and pushed != ANY:
                self._transfer(pc, mn, nxt)
            if mn == "rti" and self.irq_open is not None:
                vector, src, at_port, target = self.irq_open
                self._handler(target, vector, None, src, at_port)
                self.irq_open = None
        elif mn == "jmp" and mode == "ind":
            if nxt is None:
                return
            self._transfer(pc, "jmp_ind", nxt, operand)
            if self.irq_open is not None:
                vector, src, at_port, _t = self.irq_open
                self._handler(nxt, vector, operand, src, at_port)
                self.irq_open = None
        elif mn == "brk":
            self.ret_slots[0x100 + (sp0 - 1 & 0xFF)] = pc + 2 & 0xFFFF
            if nxt is not None:
                self.entered(0xFFFE, "brk", port, nxt)
        if patched and nxt is not None:
            self._transfer(pc, "patched", nxt)

    def entered(self, vector: int, src: str, port: int | None, target: int) -> None:
        """An interrupt through `vector` reached `target`: the handler, unless that is ROM, in
        which case the handler is where the ROM goes (`settle` sees it)."""
        if self.in_rom(target):
            self.irq_open = (vector, src, port, target)
        else:
            self._handler(target, vector, None, src, port)

    def _handler(
        self, target: int, vector: int, via: int | None, src: str, port: int | None
    ) -> None:
        h = Handler(target, vector, via)
        got = self.ph.handlers.setdefault(h.key, h)
        got.sources.add(src)
        if port is not None:
            got.port.add(port)

    def _transfer(self, site: int, kind: str, target: int, cell: int | None = None) -> None:
        t = self.ph.transfers.get(site)
        if t is None:
            t = self.ph.transfers[site] = Transfer(kind, cell)
        t.targets.add(target)

    # ---- the end --------------------------------------------------------------------------------

    def finish(self) -> None:
        """Keep, per phase, the writes into bytes that executed anywhere in the run."""
        ran: set[int] = set()
        for ph in self.trace.phases:
            ran |= ph.exec
        for ph in self.trace.phases:
            ph.patches = {a: p for a, p in self._writes.get(ph.name, {}).items() if a in ran}
        self.trace.phases = [
            ph for ph in self.trace.phases if ph.exec or ph.read or ph.write or ph.config
        ]
