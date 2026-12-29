"""The keys a program's own input code tests, read from its memory.
The `keys` profile script presses these instead of a fixed list, so a title that
waits for F7 or RUN/STOP is left the way the program means.

A key value comes into a register at a load site:

- `LDA/LDX/LDY $C5` or `$CB` (the KERNAL's key code of the key held: `column * 8 + row` in the
  matrix of `rc64.trace.inputs`);
- `JSR $FFE4` (`GETIN`) or `LDA $0277` (the keyboard buffer): a PETSCII code;
- `JSR $FFE1` (`STOP`): Z set for RUN/STOP, and A the matrix row read under column 7;
- `LDA/LDX/LDY $DC01` after `LDA #col / STA $DC00` (or the X and Y forms) close before it: the
  matrix row under that column (active low).

From the instruction after a load site the code is walked along both sides of every branch (at
most `STEPS` instructions, stopping at `JSR`, `JMP`, `RTS`, `RTI`, `BRK`, an unstable opcode or a
write of every register holding the value); an immediate compare of a register holding it, or
an `AND #mask` of a matrix row, names keys. Values that mean "no key" name none. Joystick fire is
not a key here (the `fire` and `joystick` scripts press it). Bytes in data that happen to look
like a load site can add a key; presses are capped at `CAP`.
"""

from __future__ import annotations

from rc64.cpu.opcodes import info
from rc64.trace.inputs import _MATRIX

STEPS = 48  # instructions walked after one load site
CAP = 8  # keys returned at most
COLUMN_BACK = 16  # bytes searched before a `$DC01` read for the column store
REGS = {"lda": "a", "ldx": "x", "ldy": "y"}
LOAD = {0xA5: "a", 0xA6: "x", 0xA4: "y"}  # zero-page loads
LOAD_ABS = {0xAD: "a", 0xAE: "x", 0xAC: "y"}
STORE_ABS = {0x8D: 0xA9, 0x8E: 0xA2, 0x8C: 0xA0}  # STA/STX/STY abs -> LDA/LDX/LDY #
COMPARE = {"cmp": "a", "cpx": "x", "cpy": "y"}
WRITES = {
    "a": {"lda", "lax", "pla", "txa", "tya", "adc", "sbc", "usbc", "and", "ora", "eor", "asl",
          "lsr", "rol", "ror", "anc", "alr", "arr", "xaa", "lxa", "las", "slo", "rla", "sre",
          "rra", "isc"},
    "x": {"ldx", "lax", "tax", "tsx", "inx", "dex", "sbx", "las", "lxa"},
    "y": {"ldy", "tay", "iny", "dey"},
}  # fmt: skip
SHIFTS_A = {"asl", "lsr", "rol", "ror"}  # (only the accumulator mode writes A)
PETSCII_LOADS = {(0xAD, 0x77, 0x02), (0x20, 0xE4, 0xFF)}  # LDA $0277, JSR GETIN
ENDS = {"jsr", "jmp", "rts", "rti", "brk"}
CODE_KEYS = [k for row in _MATRIX for k in row]  # KERNAL key code -> key
PETSCII = {0x20: "space", 0x0D: "return", 0x03: "stop", 0x85: "f1", 0x86: "f3", 0x87: "f5",
           0x88: "f7"}  # fmt: skip


def petscii_key(v: int) -> str | None:
    if 0x41 <= v <= 0x5A:
        return chr(v).lower()
    if 0x30 <= v <= 0x39:
        return chr(v)
    return PETSCII.get(v)


def code_key(v: int) -> str | None:
    return CODE_KEYS[v] if 0 <= v < 64 else None


def row_keys(column: int, v: int, mask: bool) -> list[str]:
    """Keys of matrix row bits: the bits set in an AND mask, or the bits clear in a compared
    value (one or two bits; more is a "no key" or "any key" test)."""
    bits = [r for r in range(8) if (v >> r & 1) == (1 if mask else 0)]
    if not 1 <= len(bits) <= 2:
        return []
    return [_MATRIX[column][r] for r in bits]


def _column(ram: bytes | bytearray, site: int) -> int | None:
    """The single column a `$DC00` store close before `site` drives low, if any."""
    lo = max(0, site - COLUMN_BACK)
    for a in range(site - 3, lo - 1, -1):
        st = ram[a]
        if st in STORE_ABS and ram[a + 1] == 0x00 and ram[a + 2] == 0xDC:
            if a >= 2 and ram[a - 2] == STORE_ABS[st]:
                v = ram[a - 1]
                low = [c for c in range(8) if not v >> c & 1]
                return low[0] if len(low) == 1 else None
            return None
    return None


def _walk(ram: bytes | bytearray, start: int, regs: set[str], kind: str, column: int) -> list[str]:
    """The keys the code from `start` compares the value (held in `regs`) with."""
    out: list[str] = []
    todo = [(start & 0xFFFF, frozenset(regs))]
    seen: set[tuple[int, frozenset[str]]] = set()
    steps = 0
    while todo and steps < STEPS:
        pc, held = todo.pop()
        if (pc, held) in seen or not held:
            continue
        seen.add((pc, held))
        steps += 1
        op = info(ram[pc])
        if op.jam or not op.stable or op.mnemonic in ENDS:
            continue
        mn, imm = op.mnemonic, ram[pc + 1 & 0xFFFF]
        nxt = pc + op.length & 0xFFFF
        if op.mode == "imm" and COMPARE.get(mn) in held:
            got = (
                [code_key(imm)] if kind == "code"
                else [petscii_key(imm)] if kind == "petscii"
                else row_keys(column, imm, mask=False)
            )  # fmt: skip
            out += [k for k in got if k]
        if kind == "row" and mn == "and" and op.mode == "imm" and "a" in held:
            out += row_keys(column, imm, mask=True)
        now = set(held)
        for r, names in WRITES.items():
            if mn in names and (mn not in SHIFTS_A or op.mode == "acc"):
                now.discard(r)
        if mn in ("tax", "tay") and "a" in held:
            now.add(mn[2])
        if mn in ("txa", "tya") and mn[1] in held:
            now.add("a")
        if op.is_branch:
            off = imm - 0x100 if imm & 0x80 else imm
            todo.append((nxt + off & 0xFFFF, frozenset(now)))
        todo.append((nxt, frozenset(now)))
    return out


def _sites(ram: bytes | bytearray) -> list[tuple[int, int, set[str], str, int]]:
    """(site, first address after the load, registers, kind, column) of every load site."""
    out: list[tuple[int, int, set[str], str, int]] = []
    n = len(ram)
    for a in range(n - 3):
        b = ram[a]
        if b in LOAD and ram[a + 1] in (0xC5, 0xCB):
            out.append((a, a + 2, {LOAD[b]}, "code", 0))
        elif b in LOAD_ABS and ram[a + 2] == 0x00 and ram[a + 1] in (0xC5, 0xCB):
            out.append((a, a + 3, {LOAD_ABS[b]}, "code", 0))
        elif (b, ram[a + 1], ram[a + 2]) in PETSCII_LOADS:
            out.append((a, a + 3, {"a"}, "petscii", 0))
        elif b == 0x20 and ram[a + 2] == 0xFF and ram[a + 1] == 0xE1:
            out.append((a, a + 3, {"a"}, "stop", 7))
        elif b in LOAD_ABS and ram[a + 1] == 0x01 and ram[a + 2] == 0xDC:
            col = _column(ram, a)
            if col is not None:
                out.append((a, a + 3, {LOAD_ABS[b]}, "row", col))
    return out


def tested(ram: bytes | bytearray) -> list[str]:
    """The keys the program in `ram` tests, in address order of the tests (at most `CAP`)."""
    keys: list[str] = []
    for _site, start, regs, kind, column in _sites(ram):
        found: list[str] = []
        if kind == "stop":
            op = info(ram[start & 0xFFFF])
            if op.mnemonic in ("beq", "bne"):
                found.append("stop")
            kind = "row"
        found += _walk(ram, start, regs, kind, column)
        for k in found:
            if k not in keys:
                keys.append(k)
    return keys[:CAP]
