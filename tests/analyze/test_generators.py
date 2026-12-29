"""The generator families of the `table_formulas` pass on synthetic bytes:
each family solved from its first entries and checked whole, the order and the tie-break, the
minimum counts, the rounding margin and near results."""

from __future__ import annotations

import math

from rc64 import kickexpr
from rc64.analyze.finish import generators as g


def fit(vals: list[int], width: int = 1) -> g.Fit | None:
    return g.fit(g.Series(vals, width))


def expr(vals: list[int], width: int = 1) -> str | None:
    f = fit(vals, width)
    return None if f is None else f.expr


def pal() -> list[int]:
    return list(g.note_functions()[0][1]["values"])


def test_stride() -> None:
    assert expr([(0x400 + 40 * i) & 0xFF for i in range(25)]) == "40*i"
    assert expr([0x400 + 40 * i for i in range(25)], 2) == "$0400 + 40*i"
    assert expr([7] * 12) == "$07"
    assert expr(list(range(16))) == "i"
    assert expr([0xFF - i for i in range(16)]) == "$FF - i"
    assert expr([0x10 + 8 * i for i in range(5)]) is None  # (fewer than STRIDE_MIN)
    assert g.stride_expr("screen", 40, 2, 5) == "screen + 40*(i + 5)"
    assert g.stride_expr(0x10, 8, 1, 2) == "$20 + 8*i"


def test_an_alternation_is_no_stride() -> None:
    assert expr([0, 128] * 16) is None
    assert expr([128 * i for i in range(32)], 2) == "128*i"  # (whole words do step)


def test_product() -> None:
    assert expr([(i * i // 4) & 0xFF for i in range(256)]) == "<floor(i*i/4)"
    assert expr([(i * i // 4) >> 8 for i in range(256)]) == ">floor(i*i/4)"
    assert expr([i * i // 4 for i in range(512)], 2) == "floor(i*i/4)"
    diff = [((i - 255) ** 2 // 4) & 0xFF for i in range(256)]
    assert expr(diff) == "<floor((i - 255)*(i - 255)/4)"


def test_sine_and_cosine() -> None:
    vals = [math.floor(128 + 100 * math.sin(math.radians(i * 360 / 256)) + 0.5) for i in range(256)]
    f = fit(vals)
    assert f is not None and f.family == "sine"
    assert f.expr == "round(128 + 100*sin(toRadians(i*360/256)))"
    assert f.params["centre"] == 128 and f.params["amplitude"] == 100 and f.params["phase"] == 0
    cos = [math.floor(100 * math.cos(math.radians(i * 360 / 64)) + 0.5) & 0xFF for i in range(64)]
    assert expr(cos) == "round(100*cos(toRadians(i*360/64)))"
    # three quarters of a period, from a power of two the span is not a multiple of
    part = vals[64:]
    assert expr(part) == "round(128 + 100*cos(toRadians(i*360/256)))"


def test_notes() -> None:
    table = pal()
    f = fit(table, 2)
    assert f is not None and f.expr == "noteFreqPal(i)" and f.params["machine"] == "PAL"
    assert f.functions[0].body.startswith("min($ffff")
    assert table[95] == 0xFFFF  # (B-7 clamped)
    assert expr([x & 0xFF for x in table]) == "<noteFreqPal(i)"
    high = g.Series([x >> 8 for x in table[12:]], 1, low_notes=("noteFreqPal",))
    got_high = g.fit(high)
    assert got_high is not None and got_high.expr == ">noteFreqPal(i + 12)"
    ntsc = list(g.note_functions()[2][1]["values"])
    got = fit(ntsc, 2)
    assert got is not None and got.params["machine"] == "NTSC"
    assert expr([round(268 * 2 ** (i / 12)) for i in range(36)], 2) == "round(268 * pow(2, i / 12))"


def test_masks() -> None:
    assert expr([1, 2, 4, 8, 16, 32, 64, 128]) == "1 << i"
    assert expr([0x80 >> i for i in range(8)]) == "$80 >> i"
    assert expr([0xFF ^ (1 << i) for i in range(8)]) == "$ff ^ (1 << i)"
    assert expr([0xC0, 0x30, 0x0C, 0x03]) == "$c0 >> (2*i)"
    assert expr([0x3F, 0xCF, 0xF3, 0xFC]) == "$ff ^ ($c0 >> (2*i))"


def test_order_and_nothing() -> None:
    # a constant is a stride, never a mask or a product
    assert fit([0] * 8) is not None and fit([0] * 8).family == "stride"  # type: ignore[union-attr]
    assert fit([5, 9, 1, 3, 7, 7, 2, 0, 1, 5, 6, 7, 1, 2, 3, 4]) is None


def test_near_names_the_typo() -> None:
    table = pal()
    table[40] += 1
    s = g.Series(table, 2)
    assert g.fit(s) is None
    near = g.best_near(s)
    assert near is not None and near.family == "notes" and near.missed == (40,)
    # a stride a few entries off is a coincidence, not a typo: no near result
    s = g.Series([8 * i for i in range(15)] + [3], 1)
    assert g.fit(s) is None and g.best_near(s) is None


def test_rounding_edge_refused() -> None:
    # 2*sin(30 degrees) + 0.5 is 1.5 in exact maths, on the edge of round: refused, not guessed
    s = g.Series([2] * 16, 1)  # (what both libraries give today)
    assert g.misses(s, "round(2*sin(toRadians(30)) + 0.5 + 0*i)") is None
    assert kickexpr.evaluate("round(2*sin(toRadians(30)) + 0.5)")[1] < kickexpr.MARGIN


def test_expression_for_an_inner_label() -> None:
    p = {"centre": 128, "amplitude": 100, "phase": 0, "period": 256, "curve": "sin"}
    p["rounding"] = "round"
    assert (
        g.expression("sine", p, 1, 64, None) == "round(128 + 100*sin(toRadians((i + 64)*360/256)))"
    )
    assert g.expression("mask", {"form": "1 << i"}, 1, 3, None) == "1 << (i + 3)"
    note = {"machine": "PAL", "hz": 440, "offset": 0, "part": "lo"}
    assert g.expression("notes", note, 1, 12, None) == "<noteFreqPal(i + 12)"


def test_few_distinct_values_fit_no_computed_family() -> None:
    # the high bytes of notes 8 to 22 (1 1 1 2 2 2 2 2 2 2 3 3 3 3 3) are a slowly rising
    # column of three values: too little to say "note table"
    col = [x >> 8 for x in pal()[8:23]]
    assert len(set(col)) == 3
    s = g.Series(col, 1)
    assert g.fit(s) is None and g.best_near(s) is None
    # a shallow curve of a few values is not a sine
    flat = [math.floor(104 + 3.5 * math.sin(math.radians(i * 360 / 64)) + 0.5) for i in range(64)]
    assert fit(flat) is None


def test_rounded_clock_and_preference() -> None:
    fns = {f.name: info for f, info in g.note_functions()}
    rounded = list(fns["noteFreqPal985"]["values"])
    assert expr(rounded, 2) == "noteFreqPal985(i)"
    hi = [x >> 8 for x in rounded]
    # the coarse high bytes fit the exact clock too, so alone they say no tuning
    exact = g.fit(g.Series(hi, 1, low_notes=("noteFreqPal",)))
    assert exact is not None and exact.expr == ">noteFreqPal(i)"
    assert expr(hi) is None
    got = g.fit(g.Series(hi, 1, low_notes=("noteFreqPal985", "noteFreqPal")))
    assert got is not None and got.expr == ">noteFreqPal985(i)"


def test_a_hump_that_nearly_is_a_sine_gives_nothing() -> None:
    vals = [math.floor(128 + 100 * math.sin(math.radians(i * 360 / 64)) + 0.5) for i in range(64)]
    vals[40] += 3
    s = g.Series(vals, 1)
    assert g.fit(s) is None and g.best_near(s) is None
