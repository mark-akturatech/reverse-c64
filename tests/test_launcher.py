"""The snapshot launcher, executed on the concrete core: memory, chips and CPU state come back."""

from __future__ import annotations

import random
import re
from pathlib import Path
from typing import Any

import pytest

from conftest import needs_kickass
from rc64.render import launcher
from rc64.render.launcher import LauncherError, Plan
from rc64.render.launcher_pack import pack, unpack

CPU = {"a": 0x11, "x": 0x22, "y": 0x33, "sp": 0xBF, "pc": 0x2345, "p": 0xED}
CIA = {"pra": 0x7F, "prb": 0xFF, "ddra": 0xFF, "ddrb": 0x00, "ta": 0x1234, "tb": 0xFFFF}
RESTORE: dict[str, Any] = {
    "port": {"data": 0x36, "dir": 0x2F},
    "vic": list(range(0x40, 0x40 + 47)),
    "sid": list(range(100, 132)),
    "cia1": CIA | {"icr_mask": 0x81, "cra": 0x11, "crb": 0x08, "ta_latch": 0x4025},
    "cia2": CIA | {"pra": 0x96, "ddra": 0x3F, "icr_mask": 0, "cra": 0, "crb": 0, "ta_latch": 3},
    "colour": [i % 16 for i in range(1000)],
}


def image(seed: int = 1) -> bytearray:
    rng = random.Random(seed)
    return bytearray(rng.randrange(256) for _ in range(0x10000))


def span(*ranges: tuple[int, int]) -> set[int]:
    return {a for lo, hi in ranges for a in range(lo, hi)}


def assert_restored(
    prg: bytes, target: bytes | bytearray, keep: set[int], cpu: dict[str, int], plan: Plan
) -> launcher.Run:
    """An independent check of what `build_runnable` already checked for itself."""
    assert prg[:2] == b"\x01\x08"
    assert prg[2:14] == bytes.fromhex("0b080a009e32303631000000")  # 10 SYS2061
    assert len(prg) == plan.end - 0x0801 + 2 <= 0xD000 - 0x0801 + 2
    assert plan.stream_start <= plan.launcher_end <= plan.image_end <= 0x10000
    run = launcher.execute(prg, 0x00)
    assert run.finished
    mem = bytearray(run.core.mem)
    if run.under_io is not None:
        mem[0xD000:0xE000] = run.under_io
    lost = set(plan.clobbered)
    assert [hex(a) for a in sorted(keep - lost) if mem[a] != target[a]] == []
    core = run.core
    got = {"a": core.a, "x": core.x, "y": core.y, "sp": core.sp, "pc": core.pc}
    assert got == {k: cpu[k] for k in got}
    assert core.p & 0xCF == cpu["p"] & 0xCF
    return run


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"x",
        bytes(64),
        bytes(65),
        bytes(256) + b"\x01" + bytes(257),
        bytes(70000),
        b"abcabcabd" * 40 + bytes(range(256)) * 3,
        image(9)[:3000] + image(9)[:3000],  # a far match
        image(8)[:1500],  # nothing to gain
    ],
)
def test_packer_round_trip_and_margin(data: bytes) -> None:
    stream, margin = pack(bytes(data))
    assert unpack(stream) == bytes(data)
    assert len(stream) <= len(data) + len(data) // 127 + 2
    # In place: with the output `margin` bytes above the stream, no unread byte is overwritten.
    # Unpack inside one buffer the way the 6510 depacker does, reading and writing downwards.
    mem = bytearray(stream) + bytearray(max(0, margin + len(data) - len(stream)))
    r, w = len(stream), margin + len(data)

    def get() -> int:
        nonlocal r
        r -= 1
        return mem[r]

    while token := get():
        length, source = token, 0
        if token >= 0x80:
            length = (token & 0x3F) + 2
            if length == 65:
                low = get()
                length = (get() - 1) * 256 + (low or 256)
            source = get() | (get() << 8 if token & 0x40 else 0)
        for _ in range(length):
            w -= 1
            mem[w] = mem[w + source] if source else get()
            assert w >= r
    assert bytes(mem[margin : margin + len(data)]) == bytes(data)


@needs_kickass
def test_restores_every_kind_of_region(tmp_path: Path) -> None:
    target = image()
    target[0x3000:0x5000] = bytes(0x2000)
    target[0xE040:0xE100] = bytes([0xEA]) * 0xC0
    keep = span((0, 0x100), (0x1C0, 0x200), (0x801, 0x901), (0x2000, 0x6000), (0xA000, 0xC000))
    keep |= span((0xD000, 0xD400), (0xE000, 0xE100))
    fills = [(0x3000, 0x5000, 0x00)]
    prg, plan = launcher.build_runnable(bytes(target), keep, fills, RESTORE, CPU, tmp_path)

    run = assert_restored(prg, target, keep, CPU, plan)
    assert (run.core.mem[0], run.core.mem[1]) == (0x2F, 0x36)
    assert plan.trampoline_in_stack
    assert plan.trampoline >= 0x100 and plan.trampoline + plan.trampoline_size <= 0x1BD
    assert plan.image_end == 0xE100  # kept bytes above $D000 are part of the image
    assert plan.stored == 0xFE + 0x40 + 0x100
    assert {c.phase for c in plan.chunks} == {"ram", "late"}
    assert len(prg) < 0x1000 + 0x1000 + 0x2000 + 0x400 + 0x1000  # the zeros cost nothing
    # Chip registers: the last value written with I/O banked in.
    io = run.io
    assert [io[0xD000 + i] for i in range(47) if i != 0x19] == [
        v for i, v in enumerate(RESTORE["vic"]) if i != 0x19
    ]
    assert io[0xD019] == 0x0F
    assert [io[0xD400 + i] for i in range(25)] == RESTORE["sid"][:25]
    assert 0xD419 not in io
    assert [io[0xD800 + i] for i in range(1000)] == RESTORE["colour"]
    assert (io[0xDC00], io[0xDC02], io[0xDC0D], io[0xDC0E]) == (0x7F, 0xFF, 0x81, 0x01)
    assert (io[0xDC04], io[0xDC05]) == (0x25, 0x40)  # the latch, written while running
    assert (io[0xDD00], io[0xDD02], io[0xDD0D]) == (0x96, 0x3F, 0x80)
    assert (io[0xDD04], io[0xDD05]) == (0x03, 0x00)  # stopped: counter and latch are the latch
    source = (tmp_path / "launcher.asm").read_text()
    assert "SYS 2061" in source and ".pseudopc TRAMP" in source and "depack:" in source
    assert (tmp_path / "launcher.prg").read_bytes() == prg


@needs_kickass
def test_chunk_edges_and_fragmented_holes(tmp_path: Path) -> None:
    target = image(2)
    # Moved runs of 1 byte, 2 bytes, 256 bytes across a page and 257 bytes, all below $0801.
    moved = span((2, 3), (0xFE, 0x100), (0x2F0, 0x3F0), (0x500, 0x601), (0x800, 0x801))
    # The image: everything up to $2000 with holes of 8, 9, 100 and 255 bytes, free RAM above.
    holes = span((0x1100, 0x1108), (0x1200, 0x1209), (0x1300, 0x1364), (0x1400, 0x14FF))
    keep = moved | (span((0x801, 0x2000)) - holes)
    cpu = CPU | {"sp": 0xF0}
    prg, plan = launcher.build_runnable(bytes(target), keep, [], {}, cpu, tmp_path)

    assert_restored(prg, target, keep, cpu, plan)
    assert plan.fills == []
    moves = [c for c in plan.chunks if c.kind == "move" and c.phase == "ram"]
    assert sum(c.length for c in moves) == len(moved)
    assert {c.dst: c.length for c in moves if c.dst in (0x0002, 0x0800)} == {0x0002: 1, 0x0800: 1}
    assert all(c.src >= plan.launcher_end and c.src + c.length <= plan.image_end for c in moves)
    # 257 bytes do not fit the largest hole below the last kept byte: the chunk is split.
    for lo, size in ((0x500, 257), (0x2F0, 256)):
        pieces = [c.length for c in moves if lo <= c.dst < lo + size]
        assert len(pieces) > 1 and sum(pieces) == size
    assert plan.image_end > 0x2000  # the rest went above the kept bytes
    late = [c for c in plan.chunks if c.phase == "late"]
    assert sum(c.length for c in late) == plan.launcher_end - 0x801


@needs_kickass
def test_full_memory_packs_and_uses_fill_runs(tmp_path: Path) -> None:
    target = bytearray(a * 7 % 251 for a in range(0x10000))  # no runs, but regular
    target[0x4000:0x4800] = bytes([0x55]) * 0x800
    holes = span((0x3000, 0x3080), (0x5000, 0x5101), (0x6000, 0x6007))
    kept = span((2, 0x10000)) - holes
    keep = bytearray(1 if a in kept else 0 for a in range(0x10000))  # a mask works as well
    cpu = CPU | {"sp": 0xFF, "p": 0x20}
    prg, plan = launcher.build_runnable(bytes(target), keep, [], {}, cpu, tmp_path)

    assert_restored(prg, target, kept, cpu, plan)
    assert plan.image_end == 0x10000 and len(prg) < 0x2000
    assert plan.capacity == 0x80 + 0x101 + 0x7FF
    moves = [c for c in plan.chunks if c.kind == "move"]
    assert all(not 0x6000 <= c.src < 0x6007 for c in moves)  # too small to be worth an entry
    assert not any(0xD000 <= c.src < 0xE000 for c in plan.chunks if c.phase == "late")
    # The run of $55 was found without being passed in, held stored bytes, and came back.
    assert plan.fills != [] and all(f[2] == 0x55 and f[0] >= 0x4000 for f in plan.fills)
    assert any(0x4000 <= c.src < 0x4800 for c in moves)


def test_does_not_fit_names_the_sizes(tmp_path: Path) -> None:
    target = image(4)
    keep = span((2, 0x10000))
    with pytest.raises(LauncherError) as err:
        launcher.build_runnable(bytes(target), keep, [], {}, CPU, tmp_path)
    text = str(err.value)
    assert re.match(r"does not fit: \d+ bytes to store, 0 bytes of holes in \$0[89A]", text)
    assert "largest stored ranges: $01C0-$0800 (1601), " in text and "$0002-" in text
    assert not (tmp_path / "launcher.asm").exists()


def test_packed_image_must_load_below_d000(tmp_path: Path) -> None:
    target = image(4)
    target[0x9000:0xA000] = bytes(0x1000)
    with pytest.raises(LauncherError, match=r"packed image is \d+ bytes .* past \$CFFF"):
        launcher.build_runnable(bytes(target), span((0x801, 0x10000)), [], {}, CPU, tmp_path)


@needs_kickass
def test_low_stack_pointer_puts_the_trampoline_in_free_ram(tmp_path: Path) -> None:
    target = image(5)
    keep = span((2, 0x200), (0x1000, 0x1800), (0x3000, 0x3010))
    cpu = CPU | {"sp": 0x10}
    prg, plan = launcher.build_runnable(bytes(target), keep, [], {}, cpu, tmp_path)
    assert not plan.trampoline_in_stack
    assert plan.trampoline >= 0x200 and plan.trampoline + plan.trampoline_size <= 0x801
    assert_restored(prg, target, keep, cpu, plan)
    # Only the three RTI frame slots of the stack page are lost.
    assert [a for a in plan.clobbered if 0x100 <= a < 0x200] == [0x10E, 0x10F, 0x110]


def test_low_stack_pointer_without_free_ram_is_an_error(tmp_path: Path) -> None:
    target = image(6)
    target[0x4000:0x8000] = bytes(0x4000)
    keep = span((2, 0xA000))
    with pytest.raises(LauncherError, match=r"trampoline: SP=\$05 leaves 3 bytes"):
        launcher.build_runnable(bytes(target), keep, [], {}, CPU | {"sp": 5}, tmp_path)


def test_missing_cpu_state_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(LauncherError, match="no CPU state"):
        launcher.build_runnable(bytes(0x10000), set(), [], {}, {}, tmp_path)


@needs_kickass
@pytest.mark.parametrize(
    "cpu",
    [
        {"a": 0x00, "x": 0xFF, "y": 0x80, "sp": 0xFF, "pc": 0x080D, "p": 0x2C},  # I and D set
        {"a": 0xFF, "x": 0x00, "y": 0x01, "sp": 0x30, "pc": 0xFFFE, "p": 0xC3},  # N V Z C
        {"a": 0x5A, "x": 0xA5, "y": 0x00, "sp": 0x00, "pc": 0xC000, "p": 0x00},  # frame wraps
    ],
)
def test_cpu_state_after_rti(tmp_path: Path, cpu: dict[str, int]) -> None:
    target = image(7)
    keep = span((0x0801, 0x0900), (0x2000, 0x2100))
    restore = {"port": {"data": 0x35}}
    prg, plan = launcher.build_runnable(bytes(target), keep, [], restore, cpu, tmp_path)
    run = assert_restored(prg, target, keep, cpu, plan)
    flags = run.core.flags
    assert (flags["i"], flags["d"]) == (cpu["p"] >> 2 & 1, cpu["p"] >> 3 & 1)
    assert run.core.p | 0x10 == cpu["p"] | 0x30
    assert (run.core.mem[0], run.core.mem[1]) == (0x2F, 0x35)
    frame = [0x100 + ((cpu["sp"] - i) & 0xFF) for i in range(3)]
    assert set(frame) <= set(plan.clobbered)
    assert [run.core.mem[a] for a in frame][:2] == [cpu["pc"] >> 8, cpu["pc"] & 0xFF]
    # The checker notices a wrong byte and a wrong register.
    target[0x2080] ^= 0xFF
    problems = launcher.check_runnable(prg, bytes(target), keep, restore, cpu | {"x": 7}, plan)
    assert any("$2080" in p for p in problems) and any(p.startswith("X is") for p in problems)


@needs_kickass
def test_a_snapshot_without_cia_state_gets_quiet_cias(tmp_path: Path) -> None:
    """The launcher runs in the machine `LOAD` and `RUN` leave, where CIA 1 raises the
    KERNAL's 60 Hz interrupt. A snapshot that holds no CIA state says nothing of one, so the
    launcher switches both chips' interrupt sources off: left on, the first interrupt after
    the handover goes through whatever the snapshot has at `$0314`."""
    target = image(5)
    keep = span((0x801, 0x1000))
    restore = {"port": {"data": 0x35, "dir": 0x2F}, "vic": [0] * 47}
    prg, _plan = launcher.build_runnable(bytes(target), keep, [], restore, CPU, tmp_path)
    io = launcher.execute(prg, 0x00).io
    assert (io.get(0xDC0D), io.get(0xDD0D)) == (0x7F, 0x7F)
    source = (tmp_path / "launcher.asm").read_text()
    assert source.count("no interrupt source") == 2
