"""`hwfields` reads register fields through the KB and fails loudly when one is missing."""

from __future__ import annotations

from rc64.analyze import hwfields as hw
from rc64.cpu import domain_abstract as d


def test_const_d018_decodes_both_fields() -> None:
    (p,) = hw.pairs(d.const(0x18))
    assert hw.of("screen", p) == 1 and hw.of("charset", p) == 4


def test_unknown_bit_makes_only_its_field_unknown() -> None:
    (p,) = hw.pairs(d.tnum(0x08, 0xF0))  # the screen bits unknown
    assert hw.of("screen", p) is None and hw.of("charset", p) == 4


def test_a_set_gives_one_value_per_member() -> None:
    ps = hw.pairs(d.of({0x15, 0x18}))
    assert [hw.of("charset", p) for p in ps] == [2, 4]


def test_bank_applies_the_direction_register() -> None:
    assert hw.bank((0x00, 0), (0x3C, 0)) == 0x0000  # inputs read as 1
    assert hw.bank((0x00, 0), (0x3F, 0)) == 0xC000
    assert hw.bank((0x02, 0), (0x3F, 0)) == 0x4000
    assert hw.bank((0x00, 0x03), (0x3F, 0)) is None
    assert hw.bank((0x00, 0x03), (0x3C, 0)) == 0x0000  # unknown latch behind an input


def test_flags_and_sprite_bits() -> None:
    assert hw.flag("bmm", (0x3B, 0)) is True and hw.flag("ecm", (0x3B, 0)) is False
    assert hw.flag("rst8", (0x9B, 0)) is True
    assert hw.flag("sprite_multicolour", (0x04, 0), 2) is True
    assert hw.flag("sprite_enable", (0x00, 0x01), 0) is None
