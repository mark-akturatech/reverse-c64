"""The screen picture (state-probes spec, "The step report" / "The picture"): golden pictures of
a text screen with sprites and of a multicolour bitmap, rendered from hand-built machines, and
the picture a `machine` step saves. Set RC64_UPDATE_GOLDEN=1 to rewrite the golden files."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from conftest import needs_kickass
from programs import assembled
from rc64.load import roms
from rc64.probe import picture, session
from rc64.probe.backends import StepRequest
from rc64.probe.machine import Machine
from rc64.render import png
from rc64.store.workspace import Workspace

GOLDEN = Path(__file__).parent.parent / "data" / "golden"


@pytest.fixture(autouse=True)
def no_roms(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(roms, "search_dirs", list)


def golden(name: str, data: bytes) -> None:
    path = GOLDEN / name
    if os.environ.get("RC64_UPDATE_GOLDEN"):
        path.write_bytes(data)
    assert path.is_file(), f"missing golden file {path} (set RC64_UPDATE_GOLDEN=1)"
    assert data == path.read_bytes(), f"{name} differs from its golden file"


def text_machine() -> Machine:
    """Screen `$0400`, charset `$2000` (bank 0), hires text; sprite 0 hires at 100,80, sprite 1
    multicolour and expanded at 200,120 behind the text, sprite 2 off."""
    m = Machine()
    m.cia2[0], m.cia2[2] = 0x03, 0x3F  # bank 0
    m.vic[0x11], m.vic[0x16], m.vic[0x18] = 0x1B, 0xC8, 0x18
    m.vic[0x20], m.vic[0x21] = 14, 6
    for code in range(4):  # glyphs 0-3: empty, full, stripes, a frame
        glyph = (bytes(8), b"\xff" * 8, b"\xaa\x55" * 4, b"\xff" + b"\x81" * 6 + b"\xff")[code]
        m.ram[0x2000 + code * 8 : 0x2008 + code * 8] = glyph
    for i in range(1000):
        m.ram[0x0400 + i] = (i // 40 + i % 40) % 4
        m.colour[i] = i % 16
    m.ram[0x07F8], m.ram[0x07F9], m.ram[0x07FA] = 0x0D, 0x0E, 0x0E  # data at $0340, $0380
    m.ram[0x0D * 64 : 0x0D * 64 + 63] = bytes((0xF0, 0x0F, 0x3C) * 21)
    m.ram[0x0E * 64 : 0x0E * 64 + 63] = bytes((0x1B, 0xE4, 0x55) * 21)
    m.vic[0x00], m.vic[0x01] = 100, 80
    m.vic[0x02], m.vic[0x03] = 200, 120
    m.vic[0x04], m.vic[0x05] = 30, 60
    m.vic[0x15], m.vic[0x1C], m.vic[0x1D], m.vic[0x17], m.vic[0x1B] = 0x03, 0x02, 0x02, 0x02, 0x02
    m.vic[0x25], m.vic[0x26], m.vic[0x27], m.vic[0x28] = 2, 5, 1, 7
    return m


def test_a_text_screen_with_sprites() -> None:
    m = text_machine()
    pix, notes = picture.render(m, None)
    assert notes == [] and (len(pix[0]), len(pix)) == (picture.WIDTH, picture.HEIGHT)
    assert pix[0][0] == 14  # the border
    # sprite 0's top left pixel at X + 8, Y - 14; its first byte $F0 draws 4 pixels of colour 1
    assert pix[80 - 14][100 + 8 : 100 + 12] == bytes([1] * 4)
    assert pix[80 - 14][100 + 12] != 1
    golden("probe_text_sprite.png", png.encode(pix))


def test_a_multicolour_bitmap() -> None:
    m = Machine()
    m.cia2[0], m.cia2[2] = 0x03, 0x3F
    m.vic[0x11], m.vic[0x16], m.vic[0x18] = 0x3B, 0xD8, 0x18  # bitmap $2000, screen $0400
    m.vic[0x20], m.vic[0x21] = 0, 11
    for i in range(8000):
        m.ram[0x2000 + i] = (i * 7 + i // 320) & 0xFF
    for i in range(1000):
        m.ram[0x0400 + i] = (i * 3) & 0xFF
        m.colour[i] = (i // 40) % 16
    pix, notes = picture.render(m, None)
    assert notes == []
    golden("probe_mc_bitmap.png", png.encode(pix))


def test_blank_and_missing_charset() -> None:
    m = text_machine()
    m.vic[0x18] = 0x14  # charset $1000: the character ROM in bank 0
    _pix, notes = picture.render(m, None)
    assert notes == ["charset: rom missing (cells drawn as blocks)"]
    m.vic[0x11] = 0x0B
    pix, notes = picture.render(m, None)
    assert notes == ["display blanked ($D011 bit 4 clear)"] and pix[100][100] == 14


@needs_kickass
def test_the_picture_of_a_machine_step(tmp_path: Path) -> None:
    prg = tmp_path / "probe_frames.prg"
    prg.write_bytes(assembled("probe_frames")[0])
    ws = Workspace(tmp_path / "ws")
    ws.init(prg, "prg", 0x0801, [])
    st = tmp_path / "state.json"
    st.write_text(json.dumps({"base": {"kind": "post_boot"}}))
    s = session.start(ws, st, "machine", "p")
    (v,) = session.step(s, StepRequest(frames=1))["variants"]
    assert v["picture"] == {"file": "steps/0001-0.png", "kind": "rendered"}
    # the post-boot screen's charset is the character ROM, not installed here
    assert v["picture_notes"] == ["charset: rom missing (cells drawn as blocks)"]
    w, h, pix = png.read((s.dir / v["picture"]["file"]).read_bytes())
    assert (w, h) == (picture.WIDTH, picture.HEIGHT)
    # sprite 0 at 100,80, white, a full block of 24 by 21
    assert pix[80 - 14][108 : 108 + 24] == bytes([1] * 24) and pix[80 - 14 + 20][108] == 1
    assert pix[80 - 14 + 21][108] != 1
