from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from rc64.cpu import opcodes, semantics
from rc64.cpu.decode import decode

needs_kickass = pytest.mark.skipif(shutil.which("kickass") is None, reason="no KickAssembler")

OPERAND = {
    "imp": "",
    "acc": "",
    "imm": "#$12",
    "zp": "$12",
    "zpx": "$12,x",
    "zpy": "$12,y",
    "abs": "$1234",
    "abx": "$1234,x",
    "aby": "$1234,y",
    "ind": "($1234)",
    "izx": "($12,x)",
    "izy": "($12),y",
    "rel": "*+2",
}


def expected_bytes(o: opcodes.OpInfo) -> bytes:
    if o.mode == "rel":
        return bytes([o.opcode, 0])
    return bytes([o.opcode] + {1: [], 2: [0x12], 3: [0x34, 0x12]}[o.length])


def test_table_has_256_entries_in_order() -> None:
    t = opcodes.table()
    assert len(t) == 256 and [o.opcode for o in t] == list(range(256))
    assert sum(o.documented for o in t) == 151
    assert {o.opcode for o in t if o.jam} == {
        0x02,
        0x12,
        0x22,
        0x32,
        0x42,
        0x52,
        0x62,
        0x72,
        0x92,
        0xB2,
        0xD2,
        0xF2,
    }


def test_every_mnemonic_has_semantics() -> None:
    names = {o.mnemonic for o in opcodes.table()}
    handled = set(semantics.EXEC) | set(semantics.BRANCH_FLAG) | semantics.CONTROL | {"jmp"}
    assert names <= handled, names - handled


@needs_kickass
def test_kickassembler_spellings_emit_the_table_bytes(tmp_path: Path) -> None:
    lines, want = [], b""
    for o in opcodes.table():
        if o.kick_name is not None:
            lines.append(f"    {o.kick_name} {OPERAND[o.mode]}".rstrip())
            want += expected_bytes(o)
        if o.kick_suffix is not None:
            lines.append(
                f"    {o.kick_name or o.mnemonic}{o.kick_suffix} {OPERAND[o.mode]}".rstrip()
            )
            want += expected_bytes(o)
    (tmp_path / "t.asm").write_text("*=$1000\n" + "\n".join(lines) + "\n")
    proc = subprocess.run(
        ["kickass", "t.asm", "-o", "t.prg"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
        stdin=subprocess.DEVNULL,
    )
    assert proc.returncode == 0, proc.stdout[-2000:]
    got = (tmp_path / "t.prg").read_bytes()[2:]
    assert got == want


def test_decode_lengths_and_jam() -> None:
    mem = {0x1000: 0x02, 0x1001: 0xAD, 0x1002: 0x34, 0x1003: 0x12, 0x2000: 0x00, 0x2001: 0x42}
    ins = decode(lambda a: mem.get(a, 0xEA), 0x1000)
    assert ins.length == 1 and ins.info.jam
    ins = decode(lambda a: mem.get(a, 0xEA), 0x1001)
    assert ins.mnemonic == "lda" and ins.mode == "abs" and ins.operand == 0x1234
    brk = decode(lambda a: mem.get(a, 0xEA), 0x2000)
    assert brk.length == 2 and brk.operand == 0x42


def test_decode_wraps_at_ffff() -> None:
    mem = {0xFFFF: 0x4C, 0x0000: 0x00, 0x0001: 0xC0}
    ins = decode(lambda a: mem.get(a, 0), 0xFFFF)
    assert ins.operand == 0xC000 and ins.next == 0x0002
