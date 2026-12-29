from __future__ import annotations

from rc64.analyze.state.summaries import apply_sym, describe_cell
from rc64.cpu import domain_abstract as d


def test_preserve_keeps_the_callers_value() -> None:
    keep = d.symbol("$0001")
    assert apply_sym(keep, d.const(0x35)) == d.const(0x35)
    assert apply_sym(keep, d.tnum(0x30, 0x05)) == d.tnum(0x30, 0x05)
    assert apply_sym(keep, d.symbol("$0001")) == d.symbol("$0001")
    assert describe_cell(keep, "$0001") == "preserves"


def test_partial_summary_keeps_the_known_bits() -> None:
    part = d.partial("$0001", 0x27, 0, 0xD8)
    r = apply_sym(part, d.const(0x35))
    assert r.kind == "tnum" and r.tv == 0x25 and r.tm == 0xD8
    assert describe_cell(part, "$0001") == "transforms and $27 bits $D8 unknown"


def test_partial_summary_composes_with_the_callers_symbol() -> None:
    part = d.partial("$0001", 0x27, 0, 0xD8)
    r = apply_sym(part, d.symbol("$0001"))
    assert r == part


def test_mask_summary_on_a_tnum() -> None:
    v = apply_sym(d.partial("$0001", 0xF8, 0x05, 0), d.tnum(0x30, 0x0F))
    assert v.kind == "tnum" and v.tv == 0x35 and v.tm == 0x08
