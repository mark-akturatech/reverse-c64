"""`split_bitmap` on purpose-built programs (static-splitters group 9)."""

from __future__ import annotations

from conftest import needs_kickass
from programs import Ran, run
from rc64.analyze.split.common import row

pytestmark = needs_kickass


def ok(name: str) -> Ran:
    r = run(name)
    assert r.gate == "PASS", f"{name}: the rebuilt program is not byte-identical"
    assert r.res.converged, f"{name}: did not converge ({r.res.still_changing})"
    return r


def test_a_hires_bitmap_and_its_tail() -> None:
    r = ok("bitmap_hires")
    pieces = [
        (p.data["start"], p.data["end"], p.data["kind"], p.data["basis"], p.authority)
        for p in r.of("piece.bitmap")
    ]
    assert pieces == [
        ("$2000", "$3F40", "bitmap", "vic_window", "derived"),
        ("$3F40", "$4000", "bitmap_tail", "vic_window", "derived"),
    ]
    sp = r.get("split.bitmap:$2000")
    assert sp is not None and sp.data["rows"] == [row(8, 1000, "glyph", mode="hires")]
    assert r.obj(0x2000 + 4000).data["kind"] == "bitmap"
    tail = r.obj(0x3F80)
    assert (tail.data["start"], tail.data["end"], tail.data["kind"]) == (
        "$3F40",
        "$4000",
        "bitmap_tail",
    )
    pre = r.get("preview:d:$2000")
    assert pre is not None and pre.authority == "derived"
    assert (pre.data["generator"], pre.data["mode"], pre.data["count"]) == ("bitmap", "hires", 1000)
    assert pre.data["sources"] == {"bitmap": "d:$2000"}


def test_a_koala_picture_is_split_at_the_format_offsets() -> None:
    r = ok("bitmap_koala")
    pieces = [
        (p.data["start"], p.data["end"], p.data["kind"], p.data["part"])
        for p in r.of("piece.bitmap")
    ]
    assert pieces == [
        ("$6000", "$7F40", "bitmap", "bitmap"),
        ("$7F40", "$8328", "screen_data", "screen"),
        ("$8328", "$8710", "colours", "colour"),
        ("$8710", "$8711", "background_colour", "background"),
    ]
    assert {(p.data["basis"], p.data["format"], p.authority) for p in r.of("piece.bitmap")} == {
        ("template", "Koala", "derived")
    }
    # the screen part read through a store into the bitmap's 8K is not bitmap data
    assert not any(s.data["start"] == "$7F40" for s in r.of("sink") if s.data["kind"] == "bitmap")
    objs = [
        (o.data["start"], o.data["end"], o.data["kind"])
        for o in r.of("object")
        if o.data["start"] >= "$6000"
    ]
    assert objs == [
        ("$6000", "$7F40", "bitmap"),
        ("$7F40", "$8328", "screen_data"),
        ("$8328", "$8710", "colours"),
        ("$8710", "$8711", "background_colour"),
    ]
    pre = r.get("preview:d:$6000")
    assert pre is not None and pre.data["mode"] == "multicolour"
    src = pre.data["sources"]
    assert (src["bitmap"], src["screen"], src["colour"]) == ("d:$6000", "d:$7F40", "d:$8328")
    assert pre.data["colours"]["background"] == {"value": 6, "assumed": False}
