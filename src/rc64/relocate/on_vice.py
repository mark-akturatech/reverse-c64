"""The original and the moved program on VICE with the same input, through the
hidden display and the recorder `rc64 verify --run` uses.

A move by whole pages costs every instruction the same cycles, so at the last frame the chips'
registers, the colours and the memory the VIC shows must be equal, and the rest of memory equal but
for the halves of addresses that moved. Any other distance changes which indexed reads cross a page:
the two then drift apart by some cycles, and a program that times itself or draws random numbers
may do something else. There the run must still get to its last frame without a jam, inside the
program or the ROM; whether the picture was the same is reported, not required.
"""

from __future__ import annotations

import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from rc64.analyze.state import banking
from rc64.analyze.util import parse_hex
from rc64.load import crt, vsf
from rc64.relocate.move import Move
from rc64.trace import compare_vice, recorder
from rc64.trace.compare import CompareError, State, io_key
from rc64.trace.inputs import Script
from rc64.trace.shown import spans

SMALL = 250  # instructions between two polls on a second try
STACK = (0x0100, 0x0200)  # below the stack pointer lies what earlier calls left


def shown(facts: Any) -> set[int]:
    """The addresses of the program the VIC reads."""
    return {
        a
        for p in facts.of("pin")
        if p.data["reason"] == "vic"
        for a in range(parse_hex(p.data["start"]), parse_hex(p.data["end"]) or 0x10000)
    }


def booted(prg: bytes, rom: dict[str, bytes]) -> bytes:
    """The PRG in memory at its first instruction as a snapshot: what `LOAD` and `RUN` leave on
    rc64's machine. VICE's own autostart would load it through the KERNAL, which puts the part
    under the chips into the chips, and would run BASIC over two different `SYS` lines."""
    m = recorder.start(recorder.Recorder, prg, "prg", rom, None)
    io = m.io
    return vsf.build(
        bytes(m.ram),
        m.cpu(),
        port=(m.ram[1], m.ram[0]),
        vic=bytes(io[:0x40]),
        cia1=m.cia(1),
        cia2=m.cia(2),
        colour=bytes(m.colour),
        sid=bytes(io[0x400:0x420]),
    )


def run(
    a: bytes, b: bytes, fmt: str, rom: dict[str, bytes], scripts: list[tuple[str, Script]],
    frames: int, mv: Move, facts: Any, said: Callable[[str], None],
    open_: compare_vice.Opener = compare_vice.session,
) -> list[dict[str, Any]]:  # fmt: skip
    vic = shown(facts)
    out = []
    if fmt == "prg":
        a, b, fmt = booted(a, rom), booted(b, rom), "vsf"
    if fmt == "crt":  # (its ROM is no RAM: what the runs left in RAM is compared)
        cart = crt.parse_crt(a)[0]
        banking.set_lines(int(cart["game"]), int(cart["exrom"]))
        images = bytes(0x10000), bytes(0x10000)
    else:
        banking.set_lines(1, 1)
        images = bytes(vsf.parse(a).ram), bytes(vsf.parse(b).ram)
    with tempfile.TemporaryDirectory(prefix="rc64-move-vice-") as tmp:
        for name, script in scripts:
            states: list[State] = []
            got: dict[str, Any] = {"script": name}
            for which, data in (("original", a), ("moved", b)):
                path = Path(tmp) / f"{which}.{fmt}"
                path.write_bytes(data)
                try:
                    states.append(_side(open_, fmt, path, data, frames, script))
                except CompareError as exc:
                    if exc.reason != "vice_run":
                        raise
                    got |= {"ok": None, "said": f"not compared, the {which} program: {exc}"}
                    break
            else:
                got |= judge(states[0], states[1], mv, vic, images)
            said(f"VICE, {name}: {got['said']}")
            out.append(got)
    return out


def _side(
    open_: compare_vice.Opener, fmt: str, path: Path, data: bytes, frames: int, script: Script
) -> State:
    """One run; when the emulator fails it gets a second one in small steps. (VICE 3.10 can stop
    answering for good at one request for its CPU history, at the same frame in every run, while
    the program runs on well when less is asked for at a time; why is not known.)"""
    for step in (None, SMALL):
        try:
            with open_(None) as mon:
                return compare_vice.side(mon, fmt, path, data, None, frames, script, [], step=step)
        except CompareError as exc:
            if step or exc.reason != "vice_run":
                raise
    raise AssertionError


def judge(
    o: State, m: State, mv: Move, vic: set[int], images: tuple[bytes, bytes]
) -> dict[str, Any]:
    """`images`: both memories before the run; a byte no run changed is what the source says."""
    regs = sorted(k for k in o.regs if o.regs[k] != m.regs.get(k))
    deltas = {mv.at[p.name] - p.start for p in mv.pieces}
    # what a half of an address may have grown by: its low half, its high half with the carry
    grown = {n & 0xFF for d in deltas if d for n in (d, d >> 8, (d >> 8) + (d & 0xFF > 0))}
    picture = memory = 0
    first: int | None = None
    # what is on the screen now lies at the same address in both, or the picture is another
    now = {a for s, e, _what in spans(o.ram, lambda r: o.regs.get(io_key(r), 0), only=True)
           for a in range(s, e)}  # fmt: skip
    picture += sum(o.ram[a] != m.ram[a] for a in now)
    free = {x for p in mv.pieces if mv.given(p) for x in range(p.start, p.end)}
    for x in range(2, 0x10000):
        if STACK[0] <= x < STACK[1] or x in free or x in now:
            continue
        if mv.to(x) == x and x not in o.last and x not in m.last and x not in vic:
            continue  # (what BASIC and the KERNAL left before the program ran)
        va, vb = o.ram[x], m.ram[mv.to(x)]
        if va == vb:
            continue
        if x not in vic and (va, vb) == (images[0][x], images[1][mv.to(x)]):
            continue
        if x in vic:
            picture += 1
        elif vb - va & 0xFF not in grown:
            memory += 1
            first = x if first is None else first
    # (the PC is not compared: the emulator may stand one instruction past the last frame)
    same = not regs and not picture and not memory
    ran = o.stop[0] == m.stop[0] == "frames"
    paged = mv.by % 0x100 == 0
    said = f"{m.frames} frames, "
    if same:
        said += "the same picture, chips and memory"
    else:
        said += f"{len(regs)} chip and colour cells, {picture} picture cells and {memory} other "
        said += "cells differ" + (f" (first ${first:04X})" if first is not None else "")
        said += "" if paged else " (allowed: a move that breaks pages costs other cycles)"
    if not ran:
        said += f"; stopped: original {o.stop[0]}, moved {m.stop[0]}"
    return {"ok": ran and (same or not paged), "same": same, "said": said, "registers": len(regs),
            "picture": picture, "memory": memory}  # fmt: skip
