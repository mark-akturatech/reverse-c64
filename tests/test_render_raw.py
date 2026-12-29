from __future__ import annotations

import tempfile
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from conftest import needs_kickass
from rc64 import toolchain
from rc64.render import raw


def test_render_shape() -> None:
    text = raw.render(bytes([0x00, 0xC0, *range(18)]), "t.prg")
    lines = text.splitlines()
    assert lines[0].startswith("// t.prg")
    assert lines[1] == "*=$C000"
    assert lines[2] == "    .byte " + ",".join(f"${b:02X}" for b in range(16))
    assert lines[3] == "    .byte $10,$11"
    assert text.endswith("\n")


@pytest.mark.parametrize("prg", [b"", b"\x01", b"\x01\x08"])
def test_render_refuses_prg_without_bytes(prg: bytes) -> None:
    with pytest.raises(raw.RawRenderError):
        raw.render(prg)


@st.composite
def prgs(draw: st.DrawFn) -> bytes:
    load = draw(st.integers(0, 0xFFFF))
    body = draw(st.binary(min_size=1, max_size=min(0x10000 - load, 2048)))
    return bytes([load & 0xFF, load >> 8]) + body


@needs_kickass
@given(prgs())
def test_raw_round_trip(prg: bytes) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "src" / "main.asm"
        src.parent.mkdir()
        src.write_text(raw.render(prg), encoding="ascii")
        result = toolchain.assemble(src, Path(tmp) / "out")
        assert result.ok, result.errors
        assert result.prg is not None
        assert result.prg.read_bytes() == prg
