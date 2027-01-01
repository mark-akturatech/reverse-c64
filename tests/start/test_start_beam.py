"""The search's own machine and its pictures: raster interrupts at their
lines, and a screen split into parts drawn as VICE draws it.

`split_text.png` and `split_sprites.png` are VICE 3.10's pictures of the two programs of the same
name in `tests/data/start/`, at the frame `FRAME` after power-on."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent)]
import releases as R  # noqa: E402

from conftest import needs_kickass  # noqa: E402
from rc64.render import png  # noqa: E402
from rc64.start import path, screen, vice  # noqa: E402
from rc64.start.beam import LINES  # noqa: E402

pytestmark = needs_kickass
FRAME = 90


@pytest.mark.parametrize("name", ["split_text", "split_sprites"])
def test_a_split_screen_is_drawn_as_vice_draws_it(name: str) -> None:
    w, h, want = png.read((R.DATA / f"{name}.png").read_bytes())
    m = path.open_machine(R.plain(name), "prg", None, None)
    best = 0.0
    for f in range(FRAME - 3, FRAME + 4):
        assert m.go(f)[0] == "frames"
        got = screen.picture(m)
        assert (len(got[0]), len(got)) == (w, h)
        same = sum(
            a == b for x, y in zip(got, want, strict=True) for a, b in zip(x, y, strict=True)
        )
        best = max(best, same / (w * h))
    assert best >= 0.99
    assert screen.doubt(m) is None


def test_each_part_of_a_frame_has_its_own_registers() -> None:
    m = path.open_machine(R.plain("split_text"), "prg", None, None)
    m.go(FRAME)
    lit = m.frame_lines()
    assert len(lit) == LINES
    assert [lit[y].regs[0x18] & 0xFE for y in (60, 130, 200)] == [0x14, 0x1C, 0x14]
    assert [lit[y].regs[0x21] & 15 for y in (60, 130, 200)] == [0, 11, 9]
    assert screen.modes(m).count(", then ") == 2


def test_a_machine_goes_on_from_its_saved_state_in_step() -> None:
    a = path.open_machine(R.plain("split_sprites"), "prg", None, None)
    a.go(40)
    b = path.open_machine(R.plain("split_sprites"), "prg", None, None)
    b.restore(a.state())
    a.go(60)
    b.go(60)
    assert (a.steps, a.pc, screen.picture(a)) == (b.steps, b.pc, screen.picture(b))


def test_a_set_up_that_changes_on_most_lines_is_in_doubt() -> None:
    text = """
BasicUpstart2(start)
start:  sei
wait:   lda $d012
        cmp #60
        bne wait
        ldx #60
line:   lda $d012
same:   cmp $d012
        beq same
        lda $d016
        eor #1
        sta $d016
        dex
        bne line
        jmp wait
"""
    m = path.open_machine(R._build("bars", text, {})[0], "prg", None, None)
    m.go(30)
    got = screen.doubt(m)
    assert got is not None and "lines" in got


def test_vices_colours_are_written_again_one_an_instruction() -> None:
    did: list[tuple[str, int]] = []

    class Mon:
        def banks_available(self) -> dict[str, int]:
            return {"io": 3}

        def memory_get(self, a: int, b: int, bank: int) -> bytes:
            return bytes([a & 0xFF])

        def memory_set(self, a: int, data: bytes, bank: int, as_cpu: bool = False) -> None:
            assert data == bytes([a & 0xFF]) and bank == 3
            did.append(("set", a))

        def advance(self, n: int) -> None:
            did.append(("run", n))

    vice._colours(Mon())
    assert did[::2] == [("set", a) for a in range(0xD020, 0xD02F)] and set(did[1::2]) == {
        ("run", 1)
    }


def test_a_program_finds_where_its_file_ended() -> None:
    """A packer takes the last packed byte from `$AE/$AF`, where the KERNAL's `LOAD` leaves the end
    of the file, as `$2D/$2E` has it for BASIC."""
    prg = R.plain("split_text")
    m = path.open_machine(prg, "prg", None, None)
    end = 0x0801 + len(prg) - 2
    assert [m.ram[a] | m.ram[a + 1] << 8 for a in (0x2D, 0xAE)] == [end, end]
