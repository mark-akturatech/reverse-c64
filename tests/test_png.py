"""The stdlib PNG writer: a round trip through the test reader, and determinism."""

from __future__ import annotations

import hashlib

import pytest

from rc64.render import png


def test_round_trip_of_a_small_image() -> None:
    pix = [bytearray([0, 1, 2]), bytearray([15, 14, 13])]
    data = png.encode(pix)
    assert png.read(data) == (3, 2, pix)
    assert hashlib.sha256(png.encode(pix)).digest() == hashlib.sha256(data).digest()
    assert b"tIME" not in data and b"tEXt" not in data


def test_a_damaged_chunk_is_refused() -> None:
    data = bytearray(png.encode(png.canvas(4, 4, 6)))
    data[-20] ^= 1
    with pytest.raises(ValueError):
        png.read(bytes(data))


def test_rows_must_agree_and_colours_must_exist() -> None:
    with pytest.raises(ValueError, match="one width"):
        png.encode([bytearray(2), bytearray(3)])
    with pytest.raises(ValueError, match="16 colours"):
        png.encode([bytearray([16])])
