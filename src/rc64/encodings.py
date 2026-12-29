"""KickAssembler's text encodings, from the KB table probed from the pinned assembler
(`kb/tables/kick_encodings.json`): which character each byte is under each `.encoding`, and
back. rc64 never runs the assembler to decide whether bytes are text; it asks this table.
"""

from __future__ import annotations

import functools
from typing import Any

from rc64 import kbdata

TABLE = "kick_encodings"


@functools.cache
def _table() -> dict[str, Any]:
    return kbdata.table(TABLE)  # type: ignore[no-any-return]


def names() -> list[str]:
    return sorted(_table()["encodings"])


@functools.cache
def _maps(encoding: str) -> tuple[dict[int, str], dict[str, int]]:
    enc = _table()["encodings"].get(encoding)
    if enc is None:
        return {}, {}
    to_char = {int(k[1:], 16): v for k, v in enc["chars"].items()}
    # the byte the assembler writes for each character (several bytes may show one character;
    # only the one the assembler picks maps back)
    to_byte = {ch: int(v[1:], 16) for ch, v in enc["bytes"].items()}
    return to_char, to_byte


def char(byte: int, encoding: str) -> str | None:
    """The character `.text` would need to produce `byte`, None when there is none."""
    to_char, to_byte = _maps(encoding)
    ch = to_char.get(byte)
    return ch if ch is not None and to_byte.get(ch) == byte else None


def decode(data: bytes, encoding: str) -> str | None:
    """The string whose `.text` under `encoding` is exactly `data`, None when some byte has no
    character that maps back to it."""
    out = []
    for b in data:
        ch = char(b, encoding)
        if ch is None:
            return None
        out.append(ch)
    return "".join(out)


def roundtrip(data: bytes, encoding: str) -> bool:
    return bool(data) and decode(data, encoding) is not None


def control(byte: int) -> str | None:
    """The name of a PETSCII control code (`return`, `clear`, `white`, ...)."""
    return _table()["control_codes"].get(f"${byte:02X}")  # type: ignore[no-any-return]
