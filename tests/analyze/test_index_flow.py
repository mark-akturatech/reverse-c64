"""The join of `index_flow`: values only move up, so the walk of any routine ends."""

from __future__ import annotations

from rc64.analyze.finish.index_flow import MAX_TERMS, UNKNOWN, State, Term, Terms, _join


def test_unknown_takes_everything_in() -> None:
    def imm(n: int) -> Terms:
        return frozenset({Term(("imm", 0x1000 + n, n))})

    st: State = {"a": imm(0)}
    for n in range(1, MAX_TERMS):
        st = _join(st, {"a": imm(n)})
    assert len(st["a"]) == MAX_TERMS
    st = _join(st, {"a": imm(99)})
    assert st["a"] == UNKNOWN
    # (it used to grow again from here, and to overflow again, for ever)
    again: State = {"a": imm(3)}
    assert _join(st, again) == st == _join(again, st)
