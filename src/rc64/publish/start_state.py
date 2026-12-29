"""The state a program that was taken from a running machine needs at its first instruction, as
lines of `run.asm`. What is needed was found and tested
by `rc64.clean.start`."""

from __future__ import annotations

import re
from typing import Any

from rc64.analyze.util import parse_hex
from rc64.render.prose import CODE_COL

NAMED = re.compile(r"^\.label ([A-Za-z_]\w*) = \$([0-9A-Fa-f]{2,4})\b", re.M)
RUN = 16  # so many cells of one value are written by a loop
AREAS = ((0xD000, "The video chip, where the program sets nothing itself."),
         (0xD400, "The sound chip, where the program sets nothing itself."),
         (0xDC00, "The first interface chip (keyboard, joysticks, timer), the same."),
         (0xDD00, "The second interface chip (the video chip's memory), the same."))  # fmt: skip
SYS = [
    "    lda #$37                            // the ROMs and the I/O chips again",
    "    sta $01",
    "    lda $030f                           // the registers SYS starts a program with",
    "    pha",
    "    lda $030c",
    "    ldx $030d",
    "    ldy $030e",
    "    plp",
]


def names(files: dict[str, bytes]) -> dict[int, str]:
    """Address -> the name the source gives a place outside itself."""
    out: dict[int, str] = {}
    for f in ("src/io.asm", "src/variables.asm"):
        for m in NAMED.finditer(files.get(f, b"").decode("utf-8")):
            out.setdefault(int(m.group(2), 16), m.group(1))
    return out


def _set(cells: dict[int, int], named: dict[int, str], tag: str) -> list[str]:
    """The cells written, those of one value together, long runs of one value by a loop."""
    out: list[str] = []
    left = dict(sorted(cells.items()))
    n = 0
    for a in list(left):
        e = a
        while e - a < 256 and left.get(e) is not None and left.get(e) == left.get(a):
            e += 1
        if e - a < RUN:
            continue
        n += 1
        out += [f"    lda #${left[a]:02x}", "    ldx #0", f"set_{tag}_{n}:",
                f"    sta {named.get(a, f'${a:04x}')},x", "    inx",
                f"    cpx #<{e - a}", f"    bne set_{tag}_{n}"]  # fmt: skip
        for x in range(a, e):
            left.pop(x)
    by: dict[int, list[int]] = {}
    for a, v in left.items():
        by.setdefault(v, []).append(a)
    for v, at in by.items():
        out.append(f"    lda #${v:02x}")
        out += [f"    sta {named.get(a, f'${a:04x}' if a > 0xFF else f'${a:02x}')}" for a in at]
    return out


def _cells(rows: dict[str, int]) -> dict[int, int]:
    return {parse_hex(a): v for a, v in rows.items()}


def before(state: dict[str, Any], named: dict[int, str]) -> list[str]:
    """What is set before the program is unpacked: the chips and the memory below it."""
    out: list[str] = []
    chips = _cells(state["chips"])
    for area, why in AREAS:
        mine = {a: v for a, v in chips.items() if area <= a < area + 0x400}
        if mine:
            out += [f"    // {why}", *_set(mine, named, f"chip_{area >> 8:x}")]
    if state["colors"]:
        out += ["    // Color RAM the program shows without having written it.",
                *_set(_cells(state["colors"]), named, "color")]  # fmt: skip
    if state["irq_mask"] is not None and state["irq_mask"] != 1:  # (1: as a started C64 has it)
        out += ["    // What the first interface chip may interrupt for.", "    lda #$7f",
                "    sta $dc0d"]  # fmt: skip
        if state["irq_mask"]:
            out += [f"    lda #${0x80 | state['irq_mask']:02x}", "    sta $dc0d"]
    cells = {a: v for a, v in _cells(state["cells"]).items() if a > 1}
    if cells:
        out += ["    // Memory below the program that it reads before it has written there.",
                *_set(cells, named, "cell")]  # fmt: skip
    return out


def last(state: dict[str, Any] | None) -> list[str]:
    """What is set when the program is in its place, in front of the jump into it."""
    if state is None:
        return SYS
    cells, regs = _cells(state["cells"]), state["regs"]

    def line(code: str, why: str) -> str:
        return f"    {code}".ljust(CODE_COL) + f"// {why}"

    out = [line(f"lda #${cells.get(1, 0x37):02x}", "the ROMs and chips the program starts with"),
           "    sta $01"]  # fmt: skip
    if 0 in cells:
        out += [f"    lda #${cells[0]:02x}", "    sta $00"]
    if "sp" in regs:
        out += [line(f"ldx #${regs['sp']:02x}", "the stack as the program expects it"), "    txs"]
    for r in "axy":
        if r in regs:
            out.append(line(f"ld{r} #${regs[r]:02x}", "the program uses it without setting it"))
    return out if regs.get("i") else [*out, "    cli"]
