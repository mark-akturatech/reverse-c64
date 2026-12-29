"""The keys a program's input code tests, read from memory."""

from __future__ import annotations

from rc64.trace import keyscan


def mem(*parts: tuple[int, str]) -> bytearray:
    ram = bytearray(0x10000)
    for addr, code in parts:
        b = bytes.fromhex(code)
        ram[addr : addr + len(b)] = b
    return ram


def test_kernal_key_codes_along_both_branch_sides() -> None:
    # lda $c5 / cmp #$40 / bne +1 / rts / cmp #$03 / bne +3 / jmp $1000 / cmp #$06 / beq ...
    ram = mem((0x2000, "a5c5 c940 d001 60 c903 d003 4c0010 c906 f000 60"))
    assert keyscan.tested(ram) == ["f7", "f5"]


def test_a_write_of_the_register_ends_the_path() -> None:
    # lda $cb / lda #$00 / cmp #$3c: the compare is of another value
    ram = mem((0x2000, "a5cb a900 c93c 60"))
    assert keyscan.tested(ram) == []


def test_a_copy_to_x_keeps_the_value() -> None:
    ram = mem((0x2000, "a5c5 aa e03c 60"))
    assert keyscan.tested(ram) == ["space"]


def test_stop_and_its_row() -> None:
    # jsr STOP / beq +4 / cmp #$bf (Q, column 7 row 6) / bne +0 / rts
    ram = mem((0x3000, "20e1ff f004 c9bf d000 60"))
    assert keyscan.tested(ram) == ["stop", "q"]


def test_getin_petscii() -> None:
    ram = mem((0x4000, "20e4ff c920 f004 c988 f000 c959 60"))
    assert keyscan.tested(ram) == ["space", "f7", "y"]


def test_keyboard_buffer() -> None:
    ram = mem((0x4000, "ad7702 c90d 60"))
    assert keyscan.tested(ram) == ["return"]


def test_matrix_read_under_a_column() -> None:
    # lda #$7f / sta $dc00 / lda $dc01 / and #$10 (SPACE: column 7, row 4)
    ram = mem((0x0810, "a97f 8d00dc ad01dc 2910 d0f6 60"))
    assert keyscan.tested(ram) == ["space"]


def test_a_matrix_read_with_no_column_is_no_key() -> None:
    # $DC01 with no column store before it: joystick port 1, not a key
    ram = mem((0x0810, "ad01dc 2910 d0f9 60"))
    assert keyscan.tested(ram) == []


def test_no_key_values_name_nothing() -> None:
    ram = mem((0x2000, "a5c5 c940 60"), (0x3000, "a97f 8d00dc ad01dc c9ff 60"))
    assert keyscan.tested(ram) == []


def test_at_most_eight_keys_in_address_order() -> None:
    values = (0x3C, 0x01, 0x04, 0x03, 0x05, 0x06, 0x3E, 0x0A, 0x09)
    codes = "".join(f"c9{c:02x}d000" for c in values)
    ram = mem((0x5000, "a5c5" + codes + "60"), (0x1000, "a5c5 c907 60"))
    got = keyscan.tested(ram)
    assert got[0] == "crsr_down" and len(got) == keyscan.CAP


def test_empty_memory() -> None:
    assert keyscan.tested(bytearray(0x10000)) == []
