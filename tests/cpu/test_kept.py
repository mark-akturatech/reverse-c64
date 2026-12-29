"""The D and I flags of a summary run: the entry value, a constant, or one of the two."""

from rc64.cpu import domain_abstract as d
from rc64.cpu import kept

ZERO, ONE, TOP = d.const(0, 1), d.const(1, 1), d.top(1)
ENTRY = kept.ENTRY["i"]


def test_the_entry_value_and_a_constant_meet_as_one_of_the_two() -> None:
    either = kept.join(ENTRY, ZERO)
    assert either.kind == "sym" and either != ENTRY
    assert kept.join(ZERO, ENTRY) == either and kept.join(either, ZERO) == either
    assert kept.join(either, ENTRY) == either
    assert kept.after(either, ZERO) == ZERO  # the caller had 0: 0 either way
    assert kept.after(either, ONE) == d.join(ZERO, ONE)  # (either value)
    assert kept.after(ENTRY, ONE) == ONE and kept.after(ZERO, ONE) == ZERO
    assert kept.after(either, ENTRY) == either  # (a caller that is itself being summarised)


def test_anything_more_is_unknown() -> None:
    either = kept.join(ENTRY, ZERO)
    assert kept.join(either, ONE).is_top and kept.join(ENTRY, TOP).is_top
    assert kept.join(ENTRY, kept.ENTRY["d"]).is_top  # (two flags never meet; unknown if they do)
    assert kept.after(TOP, ZERO).is_top
    assert kept.join(ZERO, ONE) == d.join(ZERO, ONE)


def test_order() -> None:
    either = kept.join(ENTRY, ZERO)
    assert kept.leq(ENTRY, either) and kept.leq(ZERO, either) and kept.leq(either, TOP)
    assert not kept.leq(either, ENTRY) and not kept.leq(ONE, either) and not kept.leq(ZERO, ENTRY)
    assert kept.leq(ZERO, TOP) and not kept.leq(TOP, ZERO)


def test_flags_join_by_these_values() -> None:
    a = {"n": ZERO, "d": ENTRY, "i": ENTRY}
    b = {"n": ONE, "d": ENTRY, "i": ONE}
    out = kept.join_flags(a, b)
    assert out["n"] == d.join(ZERO, ONE) and out["d"] is ENTRY
    assert kept.after(out["i"], ONE) == ONE
