"""VICE's CPU history folded into a trace model.

The binary monitor's CPU history (`monitor.py`, command 0x86) gives, per executed instruction,
its address, its bytes, the registers and the CPU clock. Everything else the trace holds is
worked out here and handed to `rc64.trace.fold.Fold`, the code path the machine recorder uses:

- **Reads and writes** are computed from the instruction and its registers (`effects`): the
  effective address of every memory operand, the stack bytes a push, pull, call, return or
  interrupt touches, the pointer bytes of the indirect modes. Opcode and operand fetches are
  not reads, as on the machine recorder.
- **Pointers.** `(zp,X)` and `(zp),Y` need the pointer's bytes. The recorder reads the
  emulator's memory at every poll and keeps a shadow of it, moved forward in execution order
  by every write whose value it knows (a store of A, X or Y, a push, `INC`, `DEC`). A pointer
  byte whose value it does not know (written by another read-modify-write instruction since
  the poll) makes the access unknowable: it is left out and counted (`lost`), never guessed.
  This is narrower than "written inside the same interval": a pointer set up by
  `STA` and used straight away is followed.
- **The `$01` latch** is the shadow's byte 1, followed through the stores to it, so a value
  set holds what the program wrote (as on the machine recorder), not what the port pins read
  back. It is None (and joins nothing) from a write the recorder cannot value to the next
  poll.
- **Transfers and interrupts** come from consecutive items. With S the stack pointer the
  instruction leaves, the next item either has S (control went where the instruction sent it:
  a static successor, or the target of an `RTS`, `RTI` or `JMP (ind)`) or S-3 (an interrupt
  was taken first: the next item is the first instruction of whatever its vector reaches; S-6
  is two in a row). Anything else is not a consecutive instruction stream and fails the run.
  The vector is `$FFFA` when the target is a value the NMI vector was seen to hold and the IRQ
  vector was not, else `$FFFE`; the source is just `irq` or `nmi` (the history does not say
  which chip raised it).
- **Frames** are counted on the CPU clock from the first instruction of the run, `cycles` to
  a frame; a phase starts at the first instruction of the script's frame.

The registers of an item are taken to be those the instruction starts with. The manual does
not say so; `registers_lag` decides from the stream (an immediate load shows in the item after
it, or already in its own), and the recorder refuses a history that shows them afterwards.
"""

from __future__ import annotations

from collections.abc import Callable

from rc64.analyze.state.banking import layer
from rc64.cpu.decode import Instruction, decode, indirect_pointer_high
from rc64.cpu.opcodes import BRANCHES
from rc64.trace import inputs
from rc64.trace.fold import ANY, Fold
from rc64.trace.timed import ROM_AREAS
from rc64.trace.tracefile import hx
from rc64.trace.vice.monitor import Item

Peek = Callable[[int], "int | None"]
_STORES = {"sta": 0, "stx": 1, "sty": 2}
_LOADS = {0xA9: 2, 0xA2: 3, 0xA0: 4}  # LDA #, LDX #, LDY #: the item field each sets


class HistoryError(ValueError):
    """The history is not what the recorder takes it for; the run fails and nothing is saved."""


def effects(
    ins: Instruction, a: int, x: int, y: int, sp: int, peek: Peek
) -> tuple[list[int], list[tuple[int, int | None]], int | None, bool]:
    """What the instruction does to memory, given the registers it starts with: (addresses
    read, (address, value or None) written, the stack pointer it leaves, whether an access had
    to be left out because its pointer is unknown). The stack pointer is None when it cannot
    be known (`LAS` loads it from a byte the recorder has no value for)."""
    mn, mode, op = ins.info.mnemonic, ins.info.mode, ins.operand or 0
    reads: list[int] = []
    writes: list[tuple[int, int | None]] = []
    s = 0x100 + sp
    if mn == "jsr":
        ret = ins.addr + 2 & 0xFFFF
        return reads, [(s, ret >> 8), (0x100 + (sp - 1 & 0xFF), ret & 0xFF)], sp - 2 & 0xFF, False
    if mn == "rts":
        return [0x100 + (sp + 1 & 0xFF), 0x100 + (sp + 2 & 0xFF)], writes, sp + 2 & 0xFF, False
    if mn == "rti":
        return [0x100 + (sp + i & 0xFF) for i in (1, 2, 3)], writes, sp + 3 & 0xFF, False
    if mn == "brk":
        ret = ins.addr + 2 & 0xFFFF
        writes = [(s, ret >> 8), (0x100 + (sp - 1 & 0xFF), ret & 0xFF)]
        writes.append((0x100 + (sp - 2 & 0xFF), None))
        return [0xFFFE, 0xFFFF], writes, sp - 3 & 0xFF, False
    if mn == "pha" or mn == "php":
        return reads, [(s, a if mn == "pha" else None)], sp - 1 & 0xFF, False
    if mn == "pla" or mn == "plp":
        return [0x100 + (sp + 1 & 0xFF)], writes, sp + 1 & 0xFF, False
    if mn == "txs":
        return reads, writes, x, False
    if mn == "tas":
        sp = a & x
    if mn == "jmp":
        if mode == "ind":
            reads = [op, indirect_pointer_high(op)]
        return reads, writes, sp, False
    access = ins.info.access
    if access is None:
        return reads, writes, sp, False
    ea: int | None
    if mode == "zp" or mode == "abs":
        ea = op
    elif mode == "zpx":
        ea = op + x & 0xFF
    elif mode == "zpy":
        ea = op + y & 0xFF
    elif mode == "abx":
        ea = op + x & 0xFFFF
    elif mode == "aby":
        ea = op + y & 0xFFFF
    else:
        ptr = op + x & 0xFF if mode == "izx" else op
        reads = [ptr, ptr + 1 & 0xFF]
        lo, hi = peek(ptr), peek(ptr + 1 & 0xFF)
        if lo is None or hi is None:
            return reads, writes, sp, True
        ea = (hi << 8 | lo) + (y if mode == "izy" else 0) & 0xFFFF
    if access == "read":
        reads.append(ea)
        if mn == "las":
            got = peek(ea)
            return reads, writes, None if got is None else got & sp, False
        return reads, writes, sp, False
    value: int | None = None
    if access == "modify":
        reads.append(ea)
        old = peek(ea)
        if old is not None and (mn == "inc" or mn == "dec"):
            value = old + (1 if mn == "inc" else -1) & 0xFF
    elif mn in _STORES:
        value = (a, x, y)[_STORES[mn]]
    elif mn == "sax":
        value = a & x
    writes.append((ea, value))
    return reads, writes, sp, False


def registers_lag(items: list[Item]) -> bool | None:
    """Do the items carry the registers after their instruction (True) or before it (False)?
    Decided on the immediate loads that change their register (`LDA #`, `LDX #`, `LDY #`):
    read as "before", the load's own item has the old value and the next one the new; read as
    "after", the load's own item already has the new value and the one before it the old.
    None when the items do not say."""
    before = after = 0
    for i in range(1, len(items) - 1):
        cur = items[i]
        raw = cur[6]
        if len(raw) < 2 or raw[0] not in _LOADS:
            continue
        f, imm = _LOADS[raw[0]], raw[1]
        if cur[f] != imm:
            before += items[i + 1][f] == imm and items[i + 1][5] == cur[5]
        elif items[i - 1][f] != imm:
            after += 1
    if before:
        return False
    return True if after >= 2 else None


def ordered(items: list[Item]) -> list[Item]:
    """The items oldest first (the manual does not say which way round they are sent; VICE
    3.10 sends them oldest first). Decided by most neighbours, not the two ends: a reset or an
    undump moves the clock, so the oldest item may have the larger clock."""
    up = sum(1 for a, b in zip(items, items[1:], strict=False) if b[0] > a[0])
    if 2 * up < len(items) - 1:
        return items[::-1]
    return items


class ViceFold(Fold):
    def __init__(
        self,
        memory: bytes,
        script: inputs.Script | None = None,
        frames: int | None = None,
        cycles: int = 19656,
    ) -> None:
        """`memory`: the 64 KB the CPU sees where the run starts; `frames`: where the run ends
        (None: it has no set end); `cycles`: CPU cycles to a frame."""
        super().__init__("vice")
        self.shadow = bytearray(memory)
        self.known = bytearray(b"\x01" * 0x10000)
        self.pages: list[str] = []
        self._bank()
        self.player = inputs.Player(script)
        self.limit = frames
        self.cycles = cycles
        self.clock0: int | None = None
        self.clock = 0  # of the last instruction folded
        self.steps = 0
        self.lost = 0  # instructions with an access left out (pointer unknown)
        self.done = False
        self.last_pc = 0
        self._pending: Item | None = None
        self._resync: bytes | None = None
        self._decoded: dict[tuple[int, bytes], Instruction] = {}
        self._irq: set[int] = set()
        self._nmi: set[int] = set()
        self._vectors()
        name = self.player.at(0)
        if name is not None:
            self.enter(name)

    # ---- the machine as far as it is known -------------------------------------------------------

    def _bank(self) -> None:
        ddr, latch = self.shadow[0], self.shadow[1]
        port = (latch & ddr | ~ddr) & 0xFF
        self.pages = [layer(port, p << 12) for p in range(16)]

    def io_visible(self) -> bool:
        return self.pages[0xD] == "io"

    def in_rom(self, addr: int) -> bool:
        return self.pages[addr >> 12] in ROM_AREAS

    def _vectors(self) -> None:
        sh, kn = self.shadow, self.known
        for at, into in ((0xFFFA, self._nmi), (0xFFFE, self._irq)):
            if kn[at] and kn[at + 1]:
                into.add(sh[at] | sh[at + 1] << 8)

    def peek(self, addr: int) -> int | None:
        """The byte a read of `addr` gives, when the recorder knows it: RAM it has followed."""
        if self.known[addr] and (addr < 2 or self.pages[addr >> 12] == "ram"):
            return self.shadow[addr]
        return None

    def note_write(self, a: int, value: int | None) -> None:
        super().note_write(a, value)
        if a < 2 or self.pages[a >> 12] == "ram":
            if value is None:
                self.known[a] = 0
            else:
                self.shadow[a] = value
                self.known[a] = 1
            if a < 2:
                self._bank()
            elif a >= 0xFFFA:
                self._vectors()

    def _take(self, memory: bytes) -> None:
        """The emulator's memory at a poll replaces the shadow (but for a `$00`/`$01` latch the
        recorder has followed: the pins do not read back what was written)."""
        keep = [(i, self.shadow[i]) for i in (0, 1) if self.known[i]]
        self.shadow[:] = memory
        self.known[:] = b"\x01" * 0x10000
        for i, v in keep:
            self.shadow[i] = v
        self._bank()
        self._vectors()

    # ---- the stream -----------------------------------------------------------------------------

    def feed(self, items: list[Item], memory: bytes | None = None) -> None:
        """Fold the instructions that ran since the last call, oldest first; `memory` is the
        64 KB the CPU sees after the last of them. The newest item waits for its successor."""
        seq = items if self._pending is None else [self._pending, *items]
        if not seq:
            return
        for i in range(len(seq) - 1):
            if self.done:
                break
            self._one(seq[i], seq[i + 1])
            if i == 0 and self._pending is not None and self._resync is not None:
                self._take(self._resync)
                self._resync = None
        if not items:
            return
        self._pending = seq[-1]
        self._resync = memory

    def flush(self) -> None:
        """The run is over: fold the item still waiting (where it went is not known)."""
        if self._pending is not None and not self.done:
            self._one(self._pending, None)
        self._pending = None

    def _frame(self, clock: int) -> bool:
        """Move to the frame `clock` is in; False when that is past the run's end."""
        if self.clock0 is None:
            self.clock0 = clock
        frame = (clock - self.clock0) // self.cycles
        while self.frame < frame:
            if self.limit is not None and self.frame + 1 >= self.limit:
                self.frame += 1
                self.done = True
                return False
            self.frame += 1
            name = self.player.at(self.frame)
            if name is not None:
                self.enter(name)
        return True

    def _one(self, cur: Item, nxt: Item | None) -> None:
        clock, pc, a, x, y, sp, raw = cur
        if not self._frame(clock):
            self.last_pc = pc  # (where the run stands when its frames are done)
            return
        key = (pc, raw)
        ins = self._decoded.get(key)
        if ins is None:
            n = len(raw)
            ins = self._decoded[key] = decode(
                lambda at: raw[at - pc & 0xFFFF] if (at - pc & 0xFFFF) < n else 0, pc
            )
            if ins.length > n:
                raise HistoryError(f"the history gives {n} byte(s) for the instruction at {hx(pc)}")
        info = ins.info
        mn, mode = info.mnemonic, info.mode
        port = self.shadow[1] if self.known[1] else None
        self.note_exec(pc, ins.length, (a, x, y, sp, port))
        self.site = self.last_pc = pc
        self.clock = clock
        self.steps += 1
        patched = self.patched(pc, mn, mode)
        reads, writes, sp_after, lost = effects(ins, a, x, y, sp, self.peek)
        if lost:
            self.lost += 1
        if reads:
            self.ph.read.update(reads)
        for addr, value in writes:
            self.note_write(addr, value)
        if nxt is None:
            return
        after = nxt[5]
        if sp_after is None:
            sp_after = after
        target: int | None
        succ: tuple[int, ...] | None
        if mn in ("rts", "rti", "brk") or (mn == "jmp" and mode == "ind") or info.jam:
            succ = None
        elif mn in BRANCHES:
            succ = (ins.next, ins.branch_target or 0)
        elif mn in ("jmp", "jsr"):
            succ = (ins.operand or 0,)
        else:
            succ = (ins.next,)
        drop = sp_after - after & 0xFF
        entries = drop // 3 if drop in (0, 3, 6) else -1
        if entries == 0:
            if succ is not None and nxt[1] not in succ:
                raise HistoryError(
                    f"the history goes from {hx(pc)} to {hx(nxt[1])}, where that instruction "
                    "cannot go: not a consecutive instruction stream"
                )
            self.settle(pc, mn, mode, ins.operand, sp, nxt[1], patched, port)
            return
        if entries not in (1, 2):
            raise HistoryError(
                f"the stack pointer goes from ${sp_after:02X} to ${after:02X} between {hx(pc)} "
                f"and {hx(nxt[1])}: not a consecutive instruction stream"
            )
        target = succ[0] if succ is not None and len(succ) == 1 else None
        self.settle(pc, mn, mode, ins.operand, sp, target, patched, port)
        s = sp_after
        for k in range(entries):
            ret = target if k == 0 and target is not None else ANY
            last = k == entries - 1
            vector = 0xFFFE
            if last and nxt[1] in self._nmi and nxt[1] not in self._irq:
                vector = 0xFFFA
            self.note_write(0x100 + s, None if ret == ANY else ret >> 8)
            self.note_write(0x100 + (s - 1 & 0xFF), None if ret == ANY else ret & 0xFF)
            self.note_write(0x100 + (s - 2 & 0xFF), None)
            self.ret_slots[0x100 + (s - 1 & 0xFF)] = ret
            self.ph.read.update((vector, vector + 1))
            if last:
                self.entered(vector, "nmi" if vector == 0xFFFA else "irq", port, nxt[1])
            s = s - 3 & 0xFF
