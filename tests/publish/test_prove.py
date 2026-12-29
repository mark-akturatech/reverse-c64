"""The proof on VICE with a faked monitor: what counts as the first screen and as the same."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from rc64.publish import prove
from rc64.trace.vice.monitor import JAM, STOPPED

W, H = 384, 272


def screen(back: int = 0, text: int = 0, shift: int = 0) -> bytes:
    """A window with `text` drawn lines in it (0: a plain screen)."""
    px = bytearray([14]) * (W * H)
    for y in range(36, 236):
        px[y * W + 32 : y * W + 352] = bytes([back]) * 320
    for n in range(text):
        for y in range(8):
            for x in range(0, 200, 2 + (n + y) % 3):
                px[(50 + n * 12 + y) * W + 40 + shift + x] = 1
    return bytes(px)


class Mon:
    """Shows the pictures one after the other, the last one for good."""

    def __init__(self, shots: list[bytes], jam_at: int | None = None) -> None:
        self.shots, self.at, self.jam_at = shots, 0, jam_at
        self.events: list[Any] = []

    def display(self) -> Any:
        return SimpleNamespace(width=W, height=H, inner=(32, 36, 320, 200),
                               pixels=self.shots[min(self.at, len(self.shots) - 1)])  # fmt: skip

    def advance(self, _n: int) -> None:
        self.at += 1

    def wait_event(self, _kinds: Any, _s: float) -> Any:
        return SimpleNamespace(type=JAM if self.at == self.jam_at else STOPPED)


@pytest.fixture(autouse=True)
def _no_text(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(prove, "text", lambda _mon: ())


BASIC, BLACK, TITLE = screen(6, 3), screen(0), screen(2, 9)


def first(mon: Mon, **kw: Any) -> bytes | None:
    got = prove.first_screen(mon, 12, **kw)[0]  # type: ignore[arg-type]
    return got[2] if got else None


def test_the_first_screen_is_drawn_settled_and_new() -> None:
    moving = [screen(2, 9, s) for s in (1, 3, 5)]
    assert first(Mon([BASIC, BASIC, BLACK, BLACK, *moving, TITLE, TITLE])) == TITLE
    assert first(Mon([TITLE])) == TITLE  # (nothing changes: that one)
    assert first(Mon([BASIC, TITLE], jam_at=1)) is None


def test_a_snapshot_shows_the_old_screen_first() -> None:
    old = screen(6, 6)
    assert first(Mon([BASIC, old, old, BLACK, TITLE, TITLE]), resumed=True) == TITLE
    assert first(Mon([BASIC, old, old]), resumed=True) == old


def watch(shots: list[bytes], **kw: Any) -> prove.Proof:
    return prove.watch(Mon(shots, **kw), (W, H, TITLE), [], 12)  # type: ignore[arg-type]


def test_the_release_shows_the_first_screen() -> None:
    got = watch([BASIC, BLACK, TITLE])
    assert got.ok and got.same == 1.0


def test_a_black_screen_a_plain_one_and_a_crash_are_refused() -> None:
    assert not watch([BASIC, BLACK]).ok
    few = screen(2, 1)
    # nearly every pixel is the same, nothing that is drawn is there
    assert prove.alike((W, H, screen(2)), (W, H, few)) > prove.SAME
    assert not prove.watch(Mon([BASIC, screen(2)]), (W, H, few), [], 12).ok  # type: ignore[arg-type]
    assert watch([BASIC, BLACK, TITLE], jam_at=1).why == "the CPU jammed"


def test_a_program_on_basics_own_screen_is_told_by_its_lines(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    lines = {0: ("READY.", "RUN"), 1: ("READY.", "RUN", "PRESS PLAY")}
    monkeypatch.setattr(prove, "text", lambda m: lines[min(m.at, 1)])
    mon = Mon([BASIC, screen(6, 5)])
    assert prove.watch(mon, (W, H, TITLE), ["PRESS PLAY"], 4).ok  # type: ignore[arg-type]
    assert prove.added(("A", "B", "B"), ("B",)) == ["A", "B"]


def test_the_release_is_opened_with_default_settings(tmp_path: Any) -> None:
    argv = prove.command("x64sc", 1, tmp_path / "x.prg")
    assert argv[1] == "-default" and "-autostartprgmode" not in argv
