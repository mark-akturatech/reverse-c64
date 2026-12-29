"""The timed machine's `$D019`: an instruction that reads, changes and writes back acknowledges
the interrupts it read, because the CPU first writes the old value back."""

from __future__ import annotations

import pytest

from rc64.trace.timed import Timed


@pytest.mark.parametrize(
    ("code", "left"),
    [
        ("4e19d0", 0),  # lsr
        ("ee19d0", 0),  # inc
        ("0e19d0", 0),  # asl
        ("ce19d0", 0),  # dec
        ("4f19d0", 0),  # sre
        ("ad19d0", 1),  # lda: a read alone acknowledges nothing
        ("ae19d0", 1),  # ldx
        ("8e19d0", 1),  # stx of 0: no bit written
    ],
)
def test_what_acknowledges_the_raster_interrupt(code: str, left: int) -> None:
    m = Timed({})
    for i, b in enumerate(bytes.fromhex(code)):
        m.write(0x1000 + i, b)
    m.pc, m.vic_irq = 0x1000, 1
    m.step()
    assert m.vic_irq == left


def test_lsr_tells_the_handler_a_raster_interrupt_by_the_carry() -> None:
    m = Timed({})
    for i, b in enumerate(bytes.fromhex("4e19d04e19d0")):
        m.write(0x1000 + i, b)
    m.pc, m.vic_irq = 0x1000, 1
    m.step()
    assert m.flags["c"] == 1
    m.step()
    assert m.flags["c"] == 0  # (the timer's interrupt behind it goes on to the KERNAL)
