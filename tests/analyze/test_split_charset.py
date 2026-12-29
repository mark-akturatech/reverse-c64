"""`split_charset` on purpose-built programs (static-splitters group 5)."""

from __future__ import annotations

from conftest import needs_kickass
from programs import Ran, run
from rc64.analyze.split.charset import glyph_rows
from rc64.analyze.split.common import row

pytestmark = needs_kickass


def ok(name: str) -> Ran:
    r = run(name)
    assert r.gate == "PASS", f"{name}: the rebuilt program is not byte-identical"
    assert r.res.converged, f"{name}: did not converge ({r.res.still_changing})"
    return r


def test_glyph_rows_number_from_the_character_base() -> None:
    rom = bytes(range(256)) * 16
    data = rom[8:24] + bytes(8)
    # the first whole glyph is screen code 1: two ROM glyphs, then one that is not
    assert glyph_rows(data, 1, "hires", rom) == [
        row(8, 1, "glyph", mode="hires", comment="rom_identical"),
        row(8, 1, "glyph", mode="hires", comment="rom_identical"),
        row(8, 1, "glyph", mode="hires"),
    ]
    # a region cut inside a glyph: the tail of the cut glyph and the odd end are hex
    assert glyph_rows(bytes(21), None, "unknown", rom, lead=3) == [
        row(3),
        row(8, 1, "glyph", mode="unknown"),
        row(8, 1, "glyph", mode="unknown"),
        row(2),
    ]


def test_set_trimmed_by_code_is_32_glyphs() -> None:
    r = ok("charset_partial")
    (sp,) = r.of("split.charset")
    assert (sp.data["start"], sp.data["end"], sp.data["base"]) == ("$2000", "$2100", "$2000")
    assert sp.data["rows"] == [row(8, 32, "glyph", mode="hires")]
    assert sp.authority == "derived" and r.of("piece.charset") == []
    pre = r.get("preview:d:$2000")
    assert pre is not None
    assert (pre.data["generator"], pre.data["count"], pre.data["mode"]) == ("charset", 32, "hires")
    assert r.obj(0x2100).data["class"] == "code"


def test_rom_identical_half() -> None:
    r = ok("charset_rom_half")
    (sp,) = r.of("split.charset")
    assert sp.data["rows"] == [
        row(8, 128, "glyph", mode="hires"),
        row(8, 128, "glyph", mode="hires", comment="rom_identical"),
    ]
    # nothing references the second half on its own: one object, no piece
    assert r.of("piece.charset") == []
    o = r.obj(0x2400)
    assert (o.data["start"], o.data["end"], o.data["kind"]) == ("$2000", "$2800", "charset")


def test_tile_table_read_in_records_of_four() -> None:
    r = ok("charset_tiles")
    tiles = r.sym("tiles")
    (sp,) = r.of("split.charset")
    assert sp.data["kind"] == "screen_data" and sp.data["start"] == f"${tiles:04X}"
    assert sp.data["rows"] == [row(4, 6, "tile", shape="2x2")]
    assert sp.authority == "derived" and sp.data["stride"] == 4
    assert r.of("split.text") == []
    pre = r.get(f"preview:d:${tiles:04X}")
    assert pre is not None and (pre.data["tiles"], pre.data["count"]) == ("2x2", 6)
