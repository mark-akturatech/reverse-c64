"""The `text_values` pass on `ctx_text.asm`, and the cutting rule on a
layout of `hex` rows only."""

from __future__ import annotations

from typing import Any

from conftest import needs_kickass
from programs import run
from rc64.analyze.finish.text_values import TextValues, decode_text
from rc64.analyze.util import hx


def _strings(r: Any, label: str) -> list[dict[str, Any]]:
    (o,) = r.objects_at(r.sym(label))
    t = r.get(f"text_value:{o.id}")
    assert t is not None, label
    assert t.supports == (o.id, f"layout:{o.id}") or set(t.supports) == {o.id, f"layout:{o.id}"}
    return list(t.data["strings"])


@needs_kickass
def test_two_terminated_petscii_strings() -> None:
    r = run("ctx_text")
    assert r.gate == "PASS"
    a, b = _strings(r, "msgs")
    assert (a["text"], b["text"]) == ("PRESS FIRE", "GAME OVER")
    assert a["start"] == hx(r.sym("msgs")) and a["end"] == b["start"]
    assert a["terminator"] == b["terminator"] == "$00"
    assert a["encoding"] == "petscii_upper" and a["rendered"] == "text"


@needs_kickass
def test_a_byte_outside_the_encoding() -> None:
    r = run("ctx_text")
    (s,) = _strings(r, "status")
    assert s["text"] == "SCORE{$A0}LIVES" and s["terminator"] == "$FF"
    assert s["encoding"].startswith("screencode")


@needs_kickass
def test_authority_follows_the_object() -> None:
    r = run("ctx_text")
    for t in r.of("text_value"):
        o = r.get(t.data["object"])
        assert o is not None and t.authority in (o.authority, "inferred")


class _Img:
    def __init__(self, at: int, data: bytes) -> None:
        self.at, self.data = at, data

    def read(self, a: int) -> int:
        return self.data[a - self.at]


def test_text_left_as_bytes() -> None:
    """A text object whose layout has only `hex` rows: the detector's encoding, `bytes`."""
    data = b"\x08\x05\x0c\x0c\x0f\x00\x02\x19\x05\x00"  # HELLO, BYE in screen codes
    rows = [(0x1000 + i, 0x1001 + i, {"bytes": 1, "repeat": 1, "format": "hex"}) for i in range(10)]
    got = TextValues._strings(_Img(0x1000, data), 0x1000, 0x100A, rows, 0, [], "screencode_upper")  # type: ignore[arg-type]
    assert [s["text"] for s in got] == ["HELLO", "BYE"]
    assert {s["rendered"] for s in got} == {"bytes"}
    assert got[1]["start"] == "$1006" and got[1]["end"] == "$100A"


def test_decode_marks_bytes_with_no_character() -> None:
    assert decode_text(b"\x01\xa0\x02", "screencode_upper") == "A{$A0}B"
