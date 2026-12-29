"""Graphics of every kind as the program shows them (graphics-decode): what a profile run saw on
the screen, the sets and images its copies make, and the mode, stride and colours of each."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from conftest import needs_kickass
from programs import Ran, run
from rc64.analyze.finish.shapes_look import bytes_a_line, likely
from rc64.analyze.util import hx
from tracehelp import with_profile

pytestmark = needs_kickass


@pytest.fixture(autouse=True)
def _cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RC64_CACHE_DIR", str(tmp_path / "cache"))


def pre(r: Ran, label: str | int) -> dict[str, Any]:
    a = r.sym(label) if isinstance(label, str) else label
    got = r.get(f"preview:d:{hx(a)}")
    assert got is not None, f"no preview at {hx(a)}"
    return dict(got.data)


def values(p: dict[str, Any]) -> dict[str, int]:
    return {k: v["value"] for k, v in p["colours"].items()}


def extent(r: Ran, at: int) -> tuple[str, str, str]:
    o = r.obj(at).data
    return o["start"], o["end"], o["kind"]


def test_sprites_copied_to_the_block_the_vic_shows() -> None:
    r = with_profile(run("gfx_shown"), 60)
    assert r.gate == "PASS"
    f = r.sym("frames")
    uses = [x for x in r.of("display_use") if x.data["what"] == "sprites"]
    assert [x.data["start"] for x in uses] == [hx(f + 54 * i) for i in range(4)]
    assert all(x.authority == "inferred" for x in uses)
    p = pre(r, "frames")
    (one,) = p["runs"]
    assert (one["stride"], one["count"], one["width"]) == (54, 4, 3)
    assert (one["mode"], one["basis"]) == ("multicolour", "shown")
    assert values(one) == {"background": 6, "sprite": 7, "multicolour0": 2, "multicolour1": 3}
    assert not any(c["assumed"] for c in one["colours"].values())


def test_multicolour_is_chosen_per_character() -> None:
    r = with_profile(run("gfx_shown"), 60)
    p = pre(r, "glyphs")
    # (every other character of the screen has a colour below 8 and is hires)
    assert [(x["mode"], values(x)["foreground"]) for x in p["runs"][:3]] == [
        ("hires", 1),
        ("multicolour", 2),
        ("hires", 1),
    ]
    s = pre(r, "cells")
    assert s["mode"] == "multicolour" and s["inks"][:4] == "1A1A"
    assert s["sources"]["charset"]["segments"][0] == [0, 32, "image", hx(r.sym("glyphs"))]


def test_a_screen_moved_in_overlapping_quarters_is_one_image() -> None:
    r = run("gfx_shown")
    cells, inks = r.sym("cells"), r.sym("inks")
    c = r.get(f"copy:{hx(cells)}>$0400")
    assert c is not None and (c.data["form"], c.data["len"]) == ("parallel", 1006)
    assert extent(r, cells + 600) == (hx(cells), hx(cells + 1000), "screen_data")
    assert extent(r, inks + 600) == (hx(inks), hx(inks + 1000), "colours")


def test_whole_pages_bring_more_than_the_screen() -> None:
    r = run("gfx_parts")
    assert r.gate == "PASS"
    cells, shapes = r.sym("cells"), r.sym("shapes")
    assert extent(r, cells + 999) == (hx(cells), hx(cells + 1000), "screen_data")
    # three shapes copied to a block each are one sheet, the bytes the last page brings too
    assert extent(r, shapes + 22) == (hx(shapes), hx(shapes + 63), "sprites")
    (one,) = pre(r, "shapes")["runs"]
    assert (one["stride"], one["count"], one["width"]) == (21, 3, 3)


def test_a_counter_left_at_zero_and_a_test_inside_the_loop() -> None:
    r = run("gfx_parts")
    g, col = r.sym("glyphs"), r.sym("colour")
    second = r.get(f"copy:{hx(g + 0x200)}>$2200")
    assert second is not None and second.data["len"] == 8
    assert extent(r, g + 0x204) == (hx(g), hx(g + 0x208), "charset")  # two loops, one set
    c = r.get(f"copy:{hx(col)}>$D027")
    assert c is not None and c.data["len"] == 4


def test_the_sprite_editors_marker_says_mode_and_colour() -> None:
    r = run("gfx_stored")  # (no run: the marker is in the bytes)
    assert r.gate == "PASS"
    m = r.sym("marked")
    assert extent(r, m) == (hx(m), hx(m + 640), "sprites")
    runs = pre(r, "marked")["runs"]
    assert {x["basis"] for x in runs} == {"marker"} and sum(x["count"] for x in runs) == 10
    frames = [(x["mode"], values(x)["sprite"]) for x in runs for _ in range(x["count"])]
    assert frames[:3] == [("multicolour", 1), ("multicolour", 2), ("multicolour", 3)]
    assert frames[4] == ("hires", 7)


def test_bytes_a_copy_brings_are_the_picture() -> None:
    r = with_profile(run("gfx_stored"), 30)
    pics = pre(r, "pics")
    assert (pics["stride"], pics["count"], pics["mode"]) == (64, 3, "multicolour")
    assert [x["basis"] for x in pics["runs"]] == ["shown", "neighbours"]
    home = pre(r, "home")
    assert home["drawn_in"] == f"d:{hx(r.sym('pics'))}"


def test_a_lone_lookalike_gets_no_picture_and_says_why() -> None:
    r = run("gfx_stored")
    lay = r.get(f"layout:d:{hx(r.sym('chance'))}")
    assert lay is not None and lay.data["no_preview"].startswith("a guess")
    assert r.get(f"preview:d:{hx(r.sym('chance'))}") is None


def test_an_unknown_mode_names_the_likely_one() -> None:
    assert likely(bytes([0b11001100, 0b00110011] * 20))[0] == "multicolour"
    assert likely(bytes([0b11101110, 0b01000100, 0b00011000] * 20))[0] == "hires"
    assert "too few" in likely(bytes(60))[1]
    assert [bytes_a_line(n) for n in (64, 63, 54, 32, 16, 12)] == [3, 3, 3, 2, 2, 3]


def test_registers_crossed_with_a_bank_nothing_is_shown_from() -> None:
    """The interrupt's $D018 meets the start's bank before the mainline selects the other one: the
    run showed the other bank's glyphs, so the bytes at $2000 get no picture."""
    r = with_profile(run("gfx_bank"), 60)
    assert r.gate == "PASS"
    pre(r, "glyphs")
    assert r.get("preview:d:$2000") is None
