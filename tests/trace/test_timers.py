"""The CIA timers a program reads as a source of chance (`rc64.trace.recorder`)."""

from __future__ import annotations

from rc64.trace import recorder


def _machine(cra: int, crb: int) -> recorder.Recorder:
    m = recorder.start(recorder.Recorder, b"\x00\x10\x60", "prg", {}, None, entry=0x1000)
    for r, v in ((4, 0xFF), (5, 0x01), (6, 0x3F), (7, 0), (0xE, cra), (0xF, crb)):
        m.io[0xC00 + r] = v
    return m


def _seen(m: recorder.Recorder, addr: int) -> set[int]:
    got = set()
    for n in range(0, 60_000, 7):
        m.steps = n
        got.add(m._io_read(addr))  # noqa: SLF001
    return got


def test_a_started_timer_counts_and_stays_within_its_latch() -> None:
    assert _seen(_machine(1, 1), 0xDC06) == set(range(0x40))
    assert _seen(_machine(1, 1), 0xDC05) == {0, 1}
    # timer B counting the times A runs out
    assert len(_seen(_machine(1, 0x41), 0xDC06)) > 0x20


def test_a_timer_that_stands_reads_as_it_was_set() -> None:
    assert _seen(_machine(0, 0), 0xDC06) == {0x3F}
    assert _seen(_machine(1, 0x21), 0xDC06) == {0x3F}  # (pulses from outside never come)
