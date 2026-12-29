"""Tables of address halves written as the addresses their entries give."""

from __future__ import annotations

from rc64.render import halves

NAMED = {0x1000: "x__addr_lo_list", 0x1003: "x__addr_hi_list", 0x2010: "first", 0x3020: "second",
         0x40FF: "third", 0x1100: "y_lo_list"}  # fmt: skip
MEM = dict(zip(range(0x1000, 0x1006), (0x10, 0x20, 0xFF, 0x20, 0x30, 0x40), strict=True))
ENDS = {0x1000: 0x1003, 0x1003: 0x1006, 0x1100: 0x1103}


def test_both_halves_name_their_targets() -> None:
    got = halves.pairs(NAMED, ENDS.get)
    assert got == {0x1000: (0x1003, "<"), 0x1003: (0x1000, ">")}
    low = list(halves.lines(MEM.__getitem__, 0x1000, 0x1003, got[0x1000], NAMED))
    high = list(halves.lines(MEM.__getitem__, 0x1003, 0x1006, got[0x1003], NAMED))
    assert low == [(0x1000, 0x1003, ".byte <first,<second,<third")]
    assert high == [(0x1003, 0x1006, ".byte >first,>second,>third")]


def test_an_entry_without_a_label_leaves_the_bytes() -> None:
    names = {a: n for a, n in NAMED.items() if n != "second"}
    assert not list(halves.lines(MEM.__getitem__, 0x1000, 0x1003, (0x1003, "<"), names))


def test_halves_of_two_lengths_are_no_pair() -> None:
    assert not halves.pairs(NAMED, {**ENDS, 0x1003: 0x1005}.get)


def test_long_names_go_on_more_lines() -> None:
    names = {a: n + "_" * 45 for a, n in NAMED.items()}
    rows = list(halves.lines(MEM.__getitem__, 0x1000, 0x1003, (0x1003, "<"), names))
    assert [(a, b) for a, b, _ in rows] == [(0x1000, 0x1001), (0x1001, 0x1002), (0x1002, 0x1003)]
