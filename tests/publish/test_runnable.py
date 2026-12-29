"""The program file that runs when it is opened (publish spec: A program that runs when it is
opened). Programs are made here; the packed ones run on rc64's core."""

from __future__ import annotations

import random
from pathlib import Path

import pytest

from conftest import needs_kickass
from rc64.publish import runnable

LINE = bytes((0x0B, 0x08, 0x0A, 0x00, 0x9E)) + b"2061" + bytes(3)  # 10 SYS2061, to $080C


def prg(load: int, body: bytes) -> bytes:
    return bytes((load & 0xFF, load >> 8)) + body


def packed(tmp: Path, exact: bytes) -> tuple[bytes, runnable.Plan]:
    p = runnable.plan("prg", exact)
    # (a program with names the loader has too)
    (tmp / "main.asm").write_text(f".label start = ${p.entry:04x}\n.const SIZE = 3\n")
    (tmp / "run.asm").write_text(runnable.source(p, "X", "main.prg", "x.prg", "start"))
    return runnable.packed(tmp, exact, tmp / "work"), p


def test_a_file_that_already_runs_is_plain() -> None:
    p = runnable.plan("prg", prg(0x0801, LINE + b"\x60" * 100))
    assert (p.kind, p.entry, p.two, p.why) == ("plain", 0x080D, False, "")


@needs_kickass
def test_a_program_over_the_chips_is_unpacked_byte_for_byte(tmp_path: Path) -> None:
    rng = random.Random(3)
    body = bytearray(LINE + bytes((0x4C, 0x0D, 0x08)))
    body += bytes(rng.randrange(256) for _ in range(9000)) + bytes(0x7000)
    body += b"\x01\x02\x03\x04" * 900 + bytes([0x77]) * 200
    body += bytes(0xF310 - 0x0801 - len(body))
    exact = prg(0x0801, bytes(body))
    got, p = packed(tmp_path, exact)
    assert p.kind == "packed" and "$F30F" in p.why
    assert got[:2] == b"\x01\x08" and len(got) + 0x07FF < 0xD000
    assert runnable.check_packed(got, exact, p) == []


@needs_kickass
@pytest.mark.parametrize("load", [0xC000, 0x0100, 0x0400, 0x0900])
def test_a_program_without_a_basic_line_gets_one(tmp_path: Path, load: int) -> None:
    exact = prg(load, bytes((0x4C, load & 0xFF, load >> 8)) + bytes(range(150)))
    got, p = packed(tmp_path, exact)
    assert (p.kind, p.entry) == ("packed", load) and "BASIC" in p.why
    assert runnable.check_packed(got, exact, p) == []


@needs_kickass
def test_a_wrong_byte_is_found(tmp_path: Path) -> None:
    exact = prg(0xC000, bytes((0x4C, 0x00, 0xC0)) + bytes(range(100)))
    got, p = packed(tmp_path, exact)
    other = bytearray(exact)
    other[50] ^= 1
    assert runnable.check_packed(got, bytes(other), p)[0].startswith(
        "1 bytes of the program differ"
    )


def test_no_place_for_the_unpacker() -> None:
    p = runnable.plan("prg", prg(0x0002, bytes(0xFFF0)))
    with pytest.raises(runnable.RunnableError, match="leaves no place"):
        runnable.home(p)


@needs_kickass
def test_a_snapshot_starts_with_what_it_needs_and_no_more(tmp_path: Path) -> None:
    rng = random.Random(5)
    body = bytes((0x4C, 0x00, 0x09)) + bytes(rng.randrange(256) for _ in range(0x7000))
    exact = prg(0x0900, body)
    needs = {"cells": {"$0001": 0x35, "$0021": 7}, "chips": {"$D020": 2}, "colors": {},
             "irq_mask": 0, "regs": {"sp": 0xF0, "x": 9, "i": 1}}  # fmt: skip
    p = runnable.plan("vsf", exact, {"entry": 0x0900, "first": 0x0900,
                                     "last": 0x0900 + len(body), "start": needs})  # fmt: skip
    (tmp_path / "main.asm").write_text(".label begin = $0900\n")
    text = runnable.source(p, "X", "main.prg", "x.prg", "begin", {0x21: "data__level"})
    assert "sta data__level" in text and "Memory below the program" in text
    (tmp_path / "run.asm").write_text(text.replace("sta data__level", "sta $21"))
    got = runnable.packed(tmp_path, exact, tmp_path / "work")
    assert runnable.check_packed(got, exact, p) == []
    core = runnable.execute(got, 0x0900)
    assert (core.mem[1], core.mem[0x21], core.sp, core.x) == (0x35, 7, 0xF0, 9)
    with pytest.raises(runnable.RunnableError, match="nobody has looked"):
        runnable.plan("vsf", exact)
