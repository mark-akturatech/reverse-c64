"""The tests a removal has to pass.

On rc64's machine the program runs with each script and is written down; every other version is
held against that run instruction by instruction, address by address, chip value by chip value and
picture by picture (`rc64.relocate.step`). Versions: the bytes in place but overwritten with
another value (`fills`), then the assembled clean source, its pieces closed up. On VICE the last
frame of both is compared (`rc64.relocate.on_vice`). What no script runs is not shown to be right.
"""

from __future__ import annotations

from collections.abc import Callable, Collection
from dataclasses import dataclass
from typing import Any

from rc64.clean.runs import Forced, Scripts
from rc64.clean.view import spans
from rc64.cpu import opcodes
from rc64.load import crt, vsf
from rc64.relocate import step
from rc64.relocate.evidence import spread
from rc64.relocate.move import Move
from rc64.render.layout import Piece
from rc64.trace import recorder
from rc64.trace.inputs import Script

JAM = 0x02  # an opcode that stops the processor
OTHER = 0x5A
WORD = 3  # bytes of an instruction with an address


@dataclass
class Version:
    """A program file to hold against the original's run."""

    name: str
    data: bytes
    to: dict[int, int]  # where a byte went, for those that moved

    def where(self, a: int) -> int:
        return self.to.get(a, a)


def fills(data: bytes, fmt: str, cells: set[int]) -> list[Version]:
    """The program with the cells overwritten: once with a byte that stops the processor, once with
    every bit of the byte turned round."""
    ram = memory(data, fmt)

    def first(b: int) -> int:
        return OTHER if b == JAM else JAM

    stop = {a: first(ram[a]) for a in cells}
    turned = {a: ram[a] ^ 0xFF for a in cells}
    return [Version("a stop code in their place", patched(data, fmt, stop), {}),
            Version("their bits turned round", patched(data, fmt, turned), {})]  # fmt: skip


def memory(data: bytes, fmt: str) -> bytes:
    if fmt == "vsf":
        return bytes(vsf.parse(data).ram)
    if fmt == "crt":
        mem = bytearray(0x10000)
        for a, body in crt.parse_crt(data)[1]:
            mem[a : a + len(body)] = body
        return bytes(mem)
    load = data[0] | data[1] << 8
    return (bytes(load) + data[2:]).ljust(0x10000, b"\0")[:0x10000]


def patched(data: bytes, fmt: str, new: dict[int, int]) -> bytes:
    if fmt in ("vsf", "crt"):
        ram = bytearray(memory(data, fmt))
        for a, v in new.items():
            ram[a] = v
        if fmt == "crt":
            return crt.rebuild(crt.parse_crt(data)[0], data, bytes(ram))
        return with_memory(data, bytes(ram))
    out = bytearray(data)
    load = data[0] | data[1] << 8
    for a, v in new.items():
        out[2 + a - load] = v
    return bytes(out)


def with_memory(data: bytes, ram: bytes, pc: int | None = None) -> bytes:
    snap = vsf.parse(data)
    cpu = dict(snap.cpu) | ({"pc": pc} if pc is not None else {})
    port = (snap.port_data, snap.port_dir)
    return vsf.graft(vsf.complete(data), ram, cpu, port, snap.colour)


# ---- on rc64's machine --------------------------------------------------------------------------


@dataclass
class Row:
    script: str
    version: str
    frames: int
    steps: int
    same: bool
    at: str = ""  # the first difference


Job = tuple[bytes, str, dict[str, bytes], str, Script, int, list[Version], set[int]]


def _row(name: str, version: str, ls: step.Lockstep) -> Row:
    d = ls.detail
    at = "" if ls.same else "one run ended first"
    if "site" in d:
        at = f"${d['site']:04X} {d['what']} ${d['address']:04X}"
    return Row(name, version, ls.frames, ls.steps, ls.same, at)


def _held(job: Job) -> list[Row]:
    data, fmt, rom, name, script, frames, versions, highs = job
    one, stop = step.write_down(data, fmt, rom, script, frames)
    return [_row(name, v.name, step.follow(one, stop, v.data, fmt, rom, (name, script), frames,
                                           v.where, highs)) for v in versions]  # fmt: skip


def held(data: bytes, fmt: str, rom: dict[str, bytes], scripts: Scripts, frames: int,
         versions: list[Version], highs: set[int]) -> list[Row]:  # fmt: skip
    """Every version against the run of `data`, with every script."""
    jobs: list[Job] = [(data, fmt, rom, n, s, frames, versions, highs) for n, s in scripts]
    return [r for rows in spread(_held, jobs) for r in rows]


def follow(
    sets: tuple[tuple[int, int], ...], ram: bytes, to: dict[int, int], ins: Collection[int]
) -> list[tuple[int, int]]:
    """The bytes a scene sets, an address among them (both bytes of an instruction's) as it is where
    the program moved."""
    new = dict(sets)
    for a in sorted(new):
        code = new.get(a - 1, ram[a - 1])  # (a scene may put another instruction there)
        if a + 1 in new and a - 1 in ins and opcodes.table()[code].length == WORD:
            at = new[a] | new[a + 1] << 8
            new[a], new[a + 1] = to.get(at, at) & 0xFF, to.get(at, at) >> 8
    return sorted(new.items())


def held_forced(data: bytes, other: bytes, fmt: str, rom: dict[str, bytes], more: list[Forced],
                to: dict[int, int], highs: set[int],
                ins: Collection[int]) -> list[Row]:  # fmt: skip
    """The clean program `other` against the original in the scenes no input reaches: the same
    bytes set in both."""
    jobs: list[Job] = []
    ram = memory(data, fmt)
    for x in more:
        there = patched(other, fmt, {to.get(a, a): v for a, v in follow(x.sets, ram, to, ins)})
        jobs.append((patched(data, fmt, dict(x.sets)), fmt, rom, x.name, x.script, x.frames,
                     [Version("the clean source", there, to)], highs))  # fmt: skip
    return [r for rows in spread(_held, jobs) for r in rows]


Opened = tuple[bytes, str, dict[str, bytes], str, Script, int, recorder.Recorder,
               dict[int, int], set[int]]  # fmt: skip


def _started(job: Opened) -> Row:
    data, fmt, rom, name, script, frames, m, to, highs = job
    one, stop = step.write_down(data, fmt, rom, script, frames)
    two = step.Followed(rom, script)
    two._take(m)  # noqa: SLF001
    two.loaded[:] = b"\x01" * 0x10000
    ls = step.hold(one, stop, two, name, frames, Version("", b"", to).where, highs)
    return _row(name, "the file that is opened", ls)


def started(data: bytes, fmt: str, rom: dict[str, bytes], scripts: Scripts, frames: int,
            m: recorder.Recorder, to: dict[int, int], highs: set[int]) -> list[Row]:  # fmt: skip
    """The program file that is opened, `m` at the program's first instruction, from there on
    against the original."""
    return spread(_started, [(data, fmt, rom, n, s, frames, m, to, highs) for n, s in scripts])


def sift(units: list[Any], good: Callable[[list[Any]], bool]) -> tuple[list[Any], list[Any]]:
    """(the units that pass together, those that do not): a group that fails is halved until the
    unit at fault stands alone."""
    if not units or good(units):
        return units, []
    if len(units) == 1:
        return [], units
    half = len(units) // 2
    a, bad_a = sift(units[:half], good)
    b, bad_b = sift(units[half:], good)
    if a and b and not good(a + b):  # (each half alone is fine: keep the larger)
        a, b = sorted((a, b), key=lambda us: -sum(len(u.cells) for u in us))
        return a, bad_a + bad_b + b
    return a + b, bad_a + bad_b


# ---- on VICE ------------------------------------------------------------------------------------


def on_vice(data: bytes, other: bytes, fmt: str, rom: dict[str, bytes], scripts: Scripts,
            frames: int, facts: Any, pieces: list[Piece], at: dict[str, int],
            gone: set[int], said: Callable[[str], None]) -> list[dict[str, Any]]:  # fmt: skip
    """The last frame of both on VICE. The removed bytes are not compared."""
    from rc64.relocate import on_vice as vice  # noqa: PLC0415

    kept = {a for p in pieces for a in range(p.start, p.end)}
    holes = [Piece(f"gone{i}", s, e, "free") for i, (s, e) in enumerate(spans(gone - kept))]
    ps = sorted([*pieces, *holes], key=lambda p: p.start)
    where = {**{p.name: p.start for p in holes}, **at}
    shifts = {where[p.name] - p.start for p in ps}
    mv = Move(0 if all(n % 0x100 == 0 for n in shifts) else 1, where, {}, {}, [], ps)
    return vice.run(data, other, fmt, rom, scripts, frames, mv, facts, said)
