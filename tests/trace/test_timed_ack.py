"""The timed machine's `$D019`: an instruction that reads, changes and writes back acknowledges
the interrupts it read, because the CPU first writes the old value back."""

from __future__ import annotations

import pytest

from rc64.trace.timed import FRAME, Timed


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


@pytest.mark.parametrize(
    ("control", "frames"),
    [
        (0x11, 1),  # counts cycles: $4cc7 of them are a frame
        (0x19, 1),  # once
        (0x51, 2),  # counts how often timer A runs out: every frame / 9,828 cycles, 4 times
        (0x10, None),  # stands
        (0x31, None),  # counts pulses nothing sends
    ],
)
def test_a_loop_that_waits_for_timer_b_goes_on(control: int, frames: int | None) -> None:
    """`LDA $DC0D` / `AND #$02` / `BEQ` back: programs tell the model of the machine, or wait, by
    it."""
    m = Timed({})
    latch_b, latch_a = (3, 9827) if control & 0x40 else (0x4CC7, 0)
    for at, v in ((0xDC04, latch_a), (0xDC06, latch_b)):
        m.write(at, v & 0xFF)
        m.write(at + 1, v >> 8)
    m.write(0xDC0F, control)
    for i, b in enumerate(bytes.fromhex("ad0ddc2902f0f9ea")):
        m.write(0x1000 + i, b)
    m.pc = 0x1000
    end = m.run(3 * FRAME, stop=0x1007)
    assert end == (frames is not None)
    if frames is None:
        return
    assert abs(m.steps - frames * FRAME) < 10
    m.pc = 0x1000  # (read once, the flag is gone; the timer starts again unless it ran once)
    assert m.run(3 * FRAME, stop=0x1007) == (not control & 8)
