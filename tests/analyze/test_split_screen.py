"""`split_screen` on purpose-built programs (static-splitters group 8)."""

from __future__ import annotations

from conftest import needs_kickass
from programs import Ran, run
from rc64.analyze.split.common import row
from rc64.analyze.util import hx

pytestmark = needs_kickass


def ok(name: str) -> Ran:
    r = run(name)
    assert r.gate == "PASS", f"{name}: the rebuilt program is not byte-identical"
    assert r.res.converged, f"{name}: did not converge ({r.res.still_changing})"
    return r


def test_vic_screen_window_is_three_pieces() -> None:
    r = ok("screen_window")
    pieces = [(p.data["start"], p.data["end"], p.data["kind"]) for p in r.of("piece.screen")]
    assert pieces == [
        ("$2000", "$23E8", "screen_data"),
        ("$23E8", "$23F8", "screen_unused"),
        ("$23F8", "$2400", "sprite_pointers"),
    ]
    assert {(p.data["basis"], p.authority) for p in r.of("piece.screen")} == {
        ("vic_window", "derived")
    }
    objs = [(o.data["start"], o.data["end"]) for o in r.of("object") if o.data["start"] >= "$2000"]
    assert objs == [("$2000", "$23E8"), ("$23E8", "$23F8"), ("$23F8", "$2400")]
    sp = r.get("split.screen:$2000")
    assert sp is not None and sp.data["rows"] == [row(40, 25, "hex", width=40)]
    ptr = r.get("split.screen:$23F8")
    assert ptr is not None and ptr.data["rows"] == [row(1, 8, "hex", comment="sprite pointers")]
    pre = r.get("preview:d:$2000")
    assert pre is not None and pre.data["generator"] == "screen"
    assert pre.data["sources"]["charset"] == "rom:upper" and "assumed" not in pre.data
    assert (pre.data["count"], pre.data["stride"], pre.data["mode"]) == (25, 40, "hires")


def test_screen_and_colour_images_copied_in_pages() -> None:
    r = ok("colour_image")
    chars, cols = r.sym("chars"), r.sym("cols")
    a, b = r.get(f"split.screen:{hx(chars)}"), r.get(f"split.screen:{hx(cols)}")
    assert a is not None and b is not None
    assert (a.data["kind"], a.data["end"]) == ("screen_data", hx(chars + 1000))
    assert (b.data["kind"], b.data["end"]) == ("colours", hx(cols + 1000))
    assert a.data["rows"] == b.data["rows"] == [row(40, 25, "hex", width=40)]
    assert r.of("piece.screen") == []
    # the four page copies of each image are one object
    o = r.obj(chars + 700)
    assert (o.data["start"], o.data["end"], o.data["kind"]) == (
        hx(chars),
        hx(chars + 1000),
        "screen_data",
    )
    pre = r.get(f"preview:d:{hx(cols)}")
    assert pre is not None and pre.data["role"] == "colour" and pre.data["count"] == 25


def test_window_drawn_row_by_row_through_pointer_tables() -> None:
    r = ok("screen_partial")
    (ps,) = r.of("pointer_store")
    first = 0x0400 + 5 * 40 + 15
    assert ps.data["starts"] == [hx(first + i * 40) for i in range(5)] and ps.data["len"] == 10
    assert ps.authority == "derived"
    w = r.sym("window")
    (sp,) = r.of("split.screen")
    assert (sp.data["start"], sp.data["end"], sp.data["kind"]) == (hx(w), hx(w + 50), "screen_data")
    assert sp.data["rows"] == [row(10, 5, "hex", width=10)]
    pre = r.get(f"preview:d:{hx(w)}")
    assert pre is not None and (pre.data["stride"], pre.data["count"]) == (10, 5)
