"""The KickAssembler expression evaluator: the subset the renderer writes,
with the assembler's meaning, and the margin of values that rest on a maths library."""

from __future__ import annotations

import math

import pytest

from rc64 import kickexpr as k

PAL = k.Function(
    "noteFreqPal", ("i",), "min($ffff, round(440 * pow(2, (i - 57) / 12) * 16777216 / 985248))"
)


def test_numbers_operators_and_precedence() -> None:
    assert k.evaluate("$10 + %11 + 2.5")[0] == 21.5
    assert k.evaluate("2 + 3*4")[0] == 14
    assert k.evaluate("7/2")[0] == 3.5  # (floating point, as the assembler)
    assert k.evaluate("1 << 2 + 1")[0] == 8  # (`+` binds tighter than a shift)
    assert k.evaluate("$ff ^ (1 << 3)")[0] == 0xF7
    assert k.evaluate("$f0 | $0f & $3c")[0] == 0xFC
    assert k.evaluate("-i*2", 3)[0] == -6
    assert k.evaluate("base + 40*i", 2, {"base": 0x400})[0] == 0x450


def test_round_floor_and_bytes() -> None:
    assert k.evaluate("round(2.5)")[0] == 3
    assert k.evaluate("round(-2.5)")[0] == -2  # (half up, as Math.round)
    assert k.evaluate("floor(-0.5)")[0] == -1
    assert k.evaluate("<$1234")[0] == 0x34 and k.evaluate(">$1234")[0] == 0x12
    assert k.evaluate(">(-1)")[0] == 0xFF
    # a `.fill` value: toward zero, then masked
    assert k.fill("300 + i", 2)[0] == [0x2C, 0x2D]
    assert k.fill("2.7 + i", 2)[0] == [2, 3]
    assert k.fill("-2.7", 1)[0] == [0xFE]
    assert k.fill("70000 + i", 2, width=2)[0] == [0x1170, 0x1171]


def test_functions() -> None:
    got, margin = k.fill("<noteFreqPal(i + 56)", 4, functions={"noteFreqPal": PAL})
    assert got == [0xA0, 0x45, 0x02, 0xDA]  # (what KickAssembler gives)
    assert margin > k.MARGIN
    assert k.evaluate("noteFreqPal(57)", functions={"noteFreqPal": PAL})[0] == 0x1D45
    assert PAL.source().startswith(".function noteFreqPal(i) { .return min($ffff")


def test_margin_only_for_library_values() -> None:
    # exact arithmetic is never near an edge, however close the value
    assert k.evaluate("floor(i*i/4)", 2)[1] == math.inf
    # a library value on a rounding edge: 0.5 exactly from a sine
    _v, margin = k.evaluate("round(sin(toRadians(30)))")
    assert margin < k.MARGIN
    # sin 0 is exact in every library
    assert k.evaluate("floor(5 + 3*sin(toRadians(i*360/8)))", 0)[1] == math.inf


def test_errors_and_printing() -> None:
    for bad in ("1 +", "foo(1)", "x", "(1", "1 $"):
        with pytest.raises(k.ExprError):
            k.evaluate(bad)
    assert k.atom("noteFreqPal(i)") and not k.atom("a + 1")
    assert k.wrap("a + 1") == "(a + 1)" and k.wrap("$10") == "$10"
    assert k.number(5) == "$05" and k.number(0x400, 2) == "$0400" and k.number(-1) == "-$01"
    assert k.decimal(128.0) == "128" and k.decimal(127.5) == "127.5"
    assert k.index(0) == "i" and k.index(64) == "(i + 64)" and k.index(-3) == "(i - 3)"
