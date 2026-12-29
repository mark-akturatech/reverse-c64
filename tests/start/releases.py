"""The program-start examples: programs of `tests/data/start/` packed and linked into releases.

`game()` is the bare program for $2000. `packed(prg, entry)` puts a decruncher in front of any
PRG (twice: a chain), `release(...)` an intro, a question and a page. All of it is assembled by
KickAssembler from sources written here; nothing comes from a real release."""

from __future__ import annotations

import atexit
import functools
import shutil
import tempfile
from pathlib import Path

import pytest

from rc64 import toolchain
from rc64.start import idle, vice

DATA = Path(__file__).resolve().parents[1] / "data" / "start"
GAME = 0x2000
HOOKED = 0xC400


def _build(name: str, text: str | None, files: dict[str, bytes]) -> tuple[bytes, dict[str, int]]:
    from programs import _symbols  # noqa: PLC0415

    tmp = Path(tempfile.mkdtemp(prefix=f"rc64-start-{name}-"))
    atexit.register(shutil.rmtree, tmp, True)
    for f in DATA.iterdir():
        shutil.copy(f, tmp / f.name)
    for n, body in files.items():
        (tmp / n).write_bytes(body)
    if text is not None:
        (tmp / f"{name}.asm").write_text(text)
    b = toolchain.assemble(tmp / f"{name}.asm", tmp / "out")
    assert b.ok and b.prg is not None, f"{name}: {b.errors}"
    return b.prg.read_bytes(), _symbols(b.sym) if b.sym else {}


@functools.cache
def plain(name: str) -> bytes:
    return _build(name, None, {})[0]


@functools.cache
def game() -> tuple[bytes, dict[str, int]]:
    return _build("game", None, {})


def _payload(prg: bytes, key: int) -> tuple[bytes, str]:
    body = prg[2:]
    consts = (
        f".const DST = ${prg[0] | prg[1] << 8:04X}\n.const LEN = {len(body)}\n.const KEY = {key}\n"
        '.macro PAYLOAD_FILE() { .import binary "payload.bin" }\n'
    )
    return bytes(b ^ key for b in body), consts


@functools.cache
def packed(prg: bytes, entry: int, home: int = 0x0334, key: int = 0xC3) -> bytes:
    """A decruncher at $0801 that runs from `home`; its own payload must load above it."""
    body, consts = _payload(prg, key)
    text = f'{consts}.const ENTRY = ${entry:04X}\n.const HOME = ${home:04X}\n#import "packed.inc"\n'
    return _build("packed", text, {"payload.bin": body})[0]


@functools.cache
def release(trainer: bool = False, page: bool = False, hook: bool = False) -> bytes:
    """The game behind an intro, and a question or a page (`hook`: an added routine at HOOKED
    that a changed `JSR` of the game goes by)."""
    prg, sym = game()
    body, consts = _payload(prg, 0x5A)
    parts = {"TRAINER": trainer, "PAGE": page, "HOOK": hook}
    text = "".join(f"#define {n}\n" for n, on in parts.items() if on)
    text += f"{consts}.const ENTRY = ${GAME:04X}\n.const PATCH = ${sym['hit']:04X}\n"
    text += f".const HOOKED = ${HOOKED:04X}\n.const CALL = ${sym['call']:04X}\n"
    text += f".const LEVEL = ${sym['level']:04X}\n"
    return _build("release", text + '#import "release.inc"\n', {"payload.bin": body})[0]


def chain() -> bytes:
    """Two decrunchers: the second lies packed behind the first."""
    inner = packed(game()[0], GAME, 0x0334, 0xC3)
    return packed(inner, 0x080E, 0xC000, 0x3C)


@pytest.fixture(autouse=True)
def quick(monkeypatch: pytest.MonkeyPatch) -> None:
    """No pictures by VICE, and a short run with no input."""
    monkeypatch.setattr(vice, "pictures", lambda *a, **k: ([], "no emulator in tests"))
    monkeypatch.setattr(idle, "FRAMES", (10, 40))
