"""A character set that is cut in the middle of a character: its lines count from its start."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from rc64.render import shapes


def _facts(*cuts: int) -> Any:
    objs = [SimpleNamespace(id=f"d:${a:04X}", data={"class": "data", "kind": "charset",
                                                    "start": f"${a:04X}", "end": f"${b:04X}"})
            for a, b in zip(cuts, cuts[1:], strict=False)]  # fmt: skip
    return SimpleNamespace(of=lambda _k: objs, semantics={})


def test_a_piece_cut_from_a_set_goes_on_with_it() -> None:
    f = _facts(0x4000, 0x4143, 0x4152, 0x4800)
    assert shapes.origin(f, "d:$4143") == shapes.origin(f, "d:$4152") == 0x4000
    assert shapes.origin(f, "d:$4000") is None
    assert shapes.is_characters(f, "d:$4143")


def test_a_set_of_its_own_counts_from_its_own_start() -> None:
    assert shapes.origin(_facts(0x4148, 0x4800), "d:$4148") is None
    assert shapes.origin(_facts(0x4001, 0x4143, 0x4800), "d:$4143") is None
