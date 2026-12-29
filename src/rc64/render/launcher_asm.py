"""The 6510 source of the snapshot launcher: the copy engine, chip restore and trampoline.

`rc64.render.launcher` plans the layout and calls `code()` and `trampoline()` here. `Asm`
collects source lines and counts the bytes they assemble to, so the planner knows the size of
the launcher before KickAssembler runs; the generated source asserts that the count was right.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

_BRANCHES = {"bpl", "bmi", "bne", "beq", "bcc", "bcs", "bvc", "bvs"}
_ZP = re.compile(r"\$[0-9a-f]{2}|\(?zp_.*")


@dataclass(frozen=True)
class Chunk:
    """One copy of `length` bytes from `src` to `dst`, done in `phase`: ram | io | late."""

    src: int
    dst: int
    length: int
    phase: str
    kind: str  # move | colour | fill | trampoline

    def entry(self) -> tuple[int, int, int, int]:
        """Table form: page count, first Y, and both addresses biased by that Y."""
        y0 = -self.length & 0xFF
        return (self.length + 255) >> 8, y0, (self.src - y0) & 0xFFFF, (self.dst - y0) & 0xFFFF

    def describe(self) -> str:
        return f"${self.src:04x} -> ${self.dst:04x}, {self.length} bytes ({self.kind})"


class Asm:
    """Source lines plus the number of bytes they assemble to."""

    def __init__(self) -> None:
        self.lines: list[str] = []
        self.size = 0

    def asm(self, text: str) -> None:
        """Add labels, comments and instructions, one per line, counting instruction bytes.

        An operand is absolute (three bytes) unless it is immediate, a branch target, a
        two-digit zero-page address or a `zp_` name; `.fill n, 0` counts n.
        """
        for raw in text.splitlines():
            line = raw.strip()
            if not line:
                continue
            if line.startswith("//") or line.endswith(":"):
                self.lines.append(line if line.endswith(":") else f"        {line}")
                continue
            code, _, note = line.partition("//")
            mnemonic, _, arg = code.strip().partition(" ")
            arg = arg.strip()
            if mnemonic == ".fill":
                self.size += int(arg.split(",")[0])
            else:
                short = arg.startswith("#") or mnemonic in _BRANCHES or _ZP.fullmatch(arg)
                self.size += 1 if not arg else 2 if short else 3
            text_ = f"        {mnemonic} {arg}".rstrip()
            self.lines.append(f"{text_:<32}// {note.strip()}" if note.strip() else text_)

    def data(self, data: bytes) -> None:
        for i in range(0, len(data), 16):
            self.lines.append("        .byte " + ",".join(f"${b:02x}" for b in data[i : i + 16]))
        self.size += len(data)

    def table(self, name: str, chunks: list[Chunk], reserve: int) -> None:
        self.asm(f"{name}:")
        for c in chunks:
            pages, y0, src, dst = c.entry()
            self.lines.append(
                f"        .byte ${pages:02x},${y0:02x}; .word ${src:04x},${dst:04x}"
                f"    // {c.describe()}"
            )
        self.lines.append("        .byte 0                             // end of table")
        self.asm(f".fill {6 * (reserve - len(chunks))}, 0" if reserve > len(chunks) else "")
        self.size += 6 * len(chunks) + 1


_ENGINE = """
{p}_ld:
    lda $ffff,y             // source, patched
{p}_st:
    sta $ffff,y             // destination, patched
    iny
    bne {p}_ld
    inc {p}_ld+2
    inc {p}_st+2
    dec {count}             // pages left
    bne {p}_ld
"""

_MAIN = """
start:
    sei
    cld
    lda #$2f
    sta $00                 // processor port direction, the stock value
{colour}
    lda #$34
    sta $01                 // all RAM: ROMs and I/O banked out
    lda #<STREAM_END
    sta zp_rp
    lda #>STREAM_END
    sta zp_rp+1
    lda #<IMAGE_END
    sta zp_wp
    lda #>IMAGE_END
    sta zp_wp+1
    jsr depack              // the program image, in place, from the top down
// The copy engine. A table entry is: pages, first Y, source - Y, destination - Y.
// It patches its own operands, so it uses neither zero page nor the stack.
m_next:
    ldx #5
m_get:
    lda table_a,x           // this operand walks the table
    sta m_ent,x
    dex
    bpl m_get
    lda m_ent
    beq io_phase            // page count 0 ends the table
    lda m_ent+2
    sta m_ld+1
    lda m_ent+3
    sta m_ld+2
    lda m_ent+4
    sta m_st+1
    lda m_ent+5
    sta m_st+2
    ldy m_ent+1
{loop}
    clc
    lda m_get+1
    adc #6
    sta m_get+1
    bcc m_next
    inc m_get+2
    bne m_next              // always
m_ent:
    .fill 6, 0
io_phase:
    lda #$35
    sta $01                 // I/O visible, ROMs still out
"""

_COLOUR = """
    lda #$35
    sta $01                 // I/O visible: colour RAM first, while zero page is still free
    lda #<colour_end
    sta zp_rp
    lda #>colour_end
    sta zp_rp+1
    lda #<COLOUR_TOP
    sta zp_wp
    lda #>COLOUR_TOP
    sta zp_wp+1
    jsr depack
"""

# The depacker works from high addresses to low: zp_rp and zp_wp point one past the next byte
# to read and to write. Tokens: 0 ends; 1-127 is a literal run; 128+ is a match, bit 6 set
# for a two-byte offset, the low six bits the length - 2, or 63 for a count and page byte.
_DEPACK = """
// The depacker: LZ, from the top of the stream and of the output downwards. It runs before
// zero page and the stack are restored, so it may use both.
depack:
    jsr d_get
    beq d_done              // token 0: end of stream
    bmi d_match
    tax                     // 1-127: that many literal bytes, read from the stream
    lda zp_rp
    sta zp_mp
    lda zp_rp+1
    sta zp_mp+1
    lda #1
    sta zp_pages
    jsr d_copy
    lda zp_mp
    sta zp_rp
    lda zp_mp+1
    sta zp_rp+1
    jmp depack
d_done:
    rts
d_match:
    sta zp_tok
    and #$3f
    cmp #$3f
    bne d_short
    jsr d_get               // long match: count low byte (0 = 256), then pages
    tax
    jsr d_get
    bne d_len               // always
d_short:
    adc #2                  // carry is clear: length 2-64
    tax
    lda #1
d_len:
    sta zp_pages
    jsr d_get               // offset low
    clc
    adc zp_wp
    sta zp_mp
    lda #0
    bit zp_tok
    bvc d_near
    jsr d_get               // offset high (d_get keeps the carry)
d_near:
    adc zp_wp+1
    sta zp_mp+1             // source = destination + offset
    jsr d_copy
    jmp depack
d_copy:
    stx zp_cnt              // move both pointers down by X bytes (0 = 256), then copy
    txa
    beq d_whole
    sec
    lda zp_mp
    sbc zp_cnt
    sta zp_mp
    bcs d_copy1
    dec zp_mp+1
d_copy1:
    sec
    lda zp_wp
    sbc zp_cnt
    sta zp_wp
    bcs d_copy2
    dec zp_wp+1
d_copy2:
    ldy zp_cnt
    bne d_go                // always
d_whole:
    dec zp_mp+1
    dec zp_wp+1
    ldy #0
d_go:
    dey
    beq d_last
d_loop:
    lda (zp_mp),y           // highest address first: a match may overlap its own output
    sta (zp_wp),y
    dey
    bne d_loop
d_last:
    lda (zp_mp),y
    sta (zp_wp),y
    ldx #0
    dec zp_pages
    bne d_copy
    rts
d_get:
    lda zp_rp
    bne d_get1
    dec zp_rp+1
d_get1:
    dec zp_rp
    ldy #0
    lda (zp_rp),y
    rts
"""

ZP = {"zp_tok": 0xF6, "zp_pages": 0xF7, "zp_cnt": 0xF8, "zp_mp": 0xF9, "zp_rp": 0xFB, "zp_wp": 0xFD}

_REGS = """
// {name} registers, highest first
    ldx #{last}
{name}_loop:
    lda {name}_tab,x
    sta ${base:04x},x
    dex
    bpl {name}_loop
"""

_LATE = """
    ldx #0
t_next:
    lda t_tab,x
    beq t_done              // page count 0 ends the table
    lda t_tab+2,x
    sta t_ld+1
    lda t_tab+3,x
    sta t_ld+2
    lda t_tab+4,x
    sta t_st+1
    lda t_tab+5,x
    sta t_st+2
    ldy t_tab+1,x
{loop}
    txa
    clc
    adc #6
    tax
    bne t_next              // always
t_done:
"""

_FINISH = """
    lda #${pch:02x}
    sta ${s0:04x}               // RTI frame: PCH
    lda #${pcl:02x}
    sta ${s1:04x}               // RTI frame: PCL
    lda #${p:02x}
    sta ${s2:04x}               // RTI frame: P
    ldx #${sp3:02x}
    txs
    lda #${dir:02x}
    sta $00                 // processor port direction
    lda #${data:02x}
    sta $01                 // processor port: the snapshot's banking
    lda #${a:02x}
    ldx #${x:02x}
    ldy #${y:02x}
    rti                     // continue at ${pc:04x} with SP = ${sp:02x}
"""


def code(restore: dict[str, Any], colour: bool) -> tuple[Asm, dict[int, int]]:
    """The launcher code up to the jump to the trampoline, and the I/O values it leaves."""
    a = Asm()
    expect: dict[int, int] = {}

    def poke(addr: int, value: int, note: str = "") -> None:
        a.asm(f"lda #${value & 0xFF:02x}\nsta ${addr:04x} // {note}")
        expect[addr] = value & 0xFF

    a.asm(_MAIN.format(loop=_ENGINE.format(p="m", count="m_ent"), colour=_COLOUR * colour))
    tables: list[tuple[str, bytes]] = []
    for name, base, limit in (("sid", 0xD400, 25), ("vic", 0xD000, 47)):
        regs = bytearray(v & 0xFF for v in (restore.get(name) or [])[:limit])
        if not regs:
            continue
        if name == "vic" and len(regs) > 0x19:
            regs[0x19] = 0x0F  # acknowledge every latched raster interrupt source
        a.asm(_REGS.format(name=name, last=len(regs) - 1, base=base))
        tables.append((f"{name}_tab", bytes(regs)))
        expect.update({base + i: v for i, v in enumerate(regs)})
    for name, base in (("cia1", 0xDC00), ("cia2", 0xDD00)):
        cia: dict[str, int] = restore.get(name) or {}
        if not cia:
            # no state for this chip in the snapshot: it must not keep the interrupt the
            # machine was loaded in (the KERNAL's 60 Hz tick on CIA 1) past the handover
            a.asm(f"// {name}: the snapshot holds no state for it")
            poke(base + 13, 0x7F, "no interrupt source enabled")
            a.asm(f"lda ${base + 13:04x} // read the ICR to acknowledge")
            continue
        a.asm(f"// {name}: mask and stop, ports, timers, then the interrupt mask")
        mask = cia.get("icr_mask")
        if mask is not None:
            poke(base + 13, 0x7F, "disable every interrupt source")
        for key, reg in (("cra", 14), ("crb", 15)):
            if key in cia:
                poke(base + reg, 0, "stop the timer")
        for key, reg in (("ddra", 2), ("ddrb", 3), ("pra", 0), ("prb", 1)):
            if key in cia:
                poke(base + reg, cia[key], key)
        for t, lo, reg in (("ta", 4, 14), ("tb", 6, 15)):
            ctl, count, latch = cia.get(f"cr{t[1]}"), cia.get(t), cia.get(f"{t}_latch")
            latch = count if latch is None else latch
            count = latch if count is None else count
            running = ctl is not None and bool(ctl & 1)
            if count is not None and latch is not None:
                first = count if running else latch
                poke(base + lo, first, f"{t}: a stopped timer loads its counter from")
                poke(base + lo + 1, first >> 8, "the latch when the high byte is written")
            if ctl is not None:
                poke(base + reg, ctl & 0xEF, f"cr{t[1]} without the force-load strobe")
            if running and latch is not None and latch != count:
                poke(base + lo, latch, f"{t} is running: only the latch changes now")
                poke(base + lo + 1, latch >> 8)
        if mask is not None:
            a.asm(f"lda ${base + 13:04x} // read the ICR to acknowledge")
            poke(base + 13, 0x80 | (mask & 0x1F), "enable the snapshot's sources")
    a.asm("jmp TRAMP")
    a.asm(_DEPACK)
    for label, data in tables:
        a.asm(f"{label}:")
        a.data(data)
    return a, expect


def trampoline(late: list[Chunk], reserve: int, cpu: dict[str, int], port: dict[str, int]) -> Asm:
    """The last stage. With `reserve` table entries it first restores the launcher's cells."""
    a = Asm()
    if reserve:
        a.asm(_LATE.format(loop=_ENGINE.format(p="t", count="t_tab,x")))
    sp, pc = cpu["sp"], cpu["pc"]
    slots = {f"s{i}": 0x100 + ((sp - i) & 0xFF) for i in range(3)}
    a.asm(
        _FINISH.format(
            pch=pc >> 8,
            pcl=pc & 0xFF,
            sp3=(sp - 3) & 0xFF,
            dir=port.get("dir", 0x2F) & 0xFF,
            data=port.get("data", 0x37) & 0xFF,
            **slots,
            **cpu,
        )
    )
    if reserve:
        a.table("t_tab", late, reserve)
    return a
