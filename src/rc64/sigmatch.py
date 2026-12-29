"""Byte-signature matching in SIDId's syntax, shared by the `signatures` pass and
`tools/sidid.py`.

A signature is a row of tokens: a two-digit hex byte, `??` (any one byte), `AND` (the bytes
that follow may start at or after the end of the bytes before, at any distance) and `END`. A
SIDId configuration file is whitespace-separated tokens: any token that is not one of those is
a player name, and the signatures after it (each closed by `END`) are alternatives for that
player. The matcher is our own code; the syntax and the meaning of `AND` follow SIDId's
readme ("skip any number of bytes and then continue when the next byte is matched").

The search is leftmost and deterministic: the first offset where the first segment matches and
every later segment occurs at or after the end of the one before it, each taken at its first
such occurrence. Taking the first occurrence loses no match, because a later segment only has
to come after the earlier one.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

Segment = tuple[int | None, ...]  # None is `??`
_HEX = re.compile(r"^[0-9A-Fa-f]{2}$")


class SigError(ValueError):
    pass


@dataclass(frozen=True)
class Signature:
    name: str
    segments: tuple[Segment, ...]
    line: int = 0  # where it starts in its file (0 for a KB table entry)

    @property
    def fixed_bytes(self) -> int:
        return sum(1 for s in self.segments for b in s if b is not None)


def parse_pattern(text: str) -> tuple[Segment, ...]:
    """One signature (`A9 ?? 8D 18 D4 AND 20 ?? ?? END`; the closing `END` may be left out)."""
    segs: list[Segment] = []
    cur: list[int | None] = []
    tokens = text.split()
    for n, tok in enumerate(tokens):
        up = tok.upper()
        if up == "END":
            if n != len(tokens) - 1:
                raise SigError("END before the end of the signature")
            break
        if up == "AND":
            if not cur:
                raise SigError("AND with no bytes before it")
            segs.append(tuple(cur))
            cur = []
        elif tok == "??":
            cur.append(None)
        elif _HEX.match(tok):
            cur.append(int(tok, 16))
        else:
            raise SigError(f"{tok!r} is not a hex byte, ??, AND or END")
    if not cur:
        raise SigError("AND with no bytes after it" if segs else "empty signature")
    segs.append(tuple(cur))
    if all(b is None for s in segs for b in s):
        raise SigError("a signature of wildcards only matches everywhere")
    return tuple(segs)


def parse_cfg(text: str) -> tuple[list[Signature], list[str]]:
    """A SIDId configuration: the signatures and one warning per skipped signature. A line
    starting with `#` or `;` is a comment (our addition). One bad signature never stops the
    rest."""
    sigs: list[Signature] = []
    warnings: list[str] = []
    name: str | None = None
    cur: list[str] = []
    start = 0

    def close(line: int, ended: bool) -> None:
        nonlocal cur
        if not cur:
            return
        try:
            if not ended:
                raise SigError("signature has no END")
            if name is None:
                raise SigError("signature before any player name")
            sigs.append(Signature(name, parse_pattern(" ".join(cur)), start))
        except SigError as exc:
            warnings.append(f"line {start}: {exc}")
        cur = []

    for ln, raw in enumerate(text.splitlines(), 1):
        if raw.lstrip().startswith(("#", ";")):
            continue
        for tok in raw.split():
            up = tok.upper()
            if up == "END":
                if not cur:
                    warnings.append(f"line {ln}: END with no signature")
                close(ln, True)
            elif up == "AND" or tok == "??" or _HEX.match(tok):
                if not cur:
                    start = ln
                cur.append(tok)
            else:
                close(ln, False)  # a name while a signature is open: the signature is cut off
                name = tok
    close(len(text.splitlines()), False)
    return sigs, warnings


_compiled: dict[Segment, re.Pattern[bytes]] = {}


def _regex(seg: Segment) -> re.Pattern[bytes]:
    r = _compiled.get(seg)
    if r is None:
        body = b"".join(b"." if b is None else re.escape(bytes([b])) for b in seg)
        r = _compiled[seg] = re.compile(body, re.DOTALL)
    return r


def _loaded(mask: bytes | bytearray | None, s: int, e: int) -> bool:
    return mask is None or all(mask[s:e])


def _first(
    seg: Segment, data: bytes, mask: bytes | bytearray | None, pos: int
) -> tuple[int, int] | None:
    rx = _regex(seg)
    while True:
        m = rx.search(data, pos)
        if m is None:
            return None
        if _loaded(mask, m.start(), m.end()):
            return m.start(), m.end()
        pos = m.start() + 1


def find(
    segments: tuple[Segment, ...],
    data: bytes,
    mask: bytes | bytearray | None = None,
    start: int = 0,
) -> tuple[int, int] | None:
    """The leftmost match at or after `start`: (offset, end of the last segment). With `mask`,
    every matched segment must lie in loaded bytes (the gaps need not)."""
    pos = start
    while True:
        head = _first(segments[0], data, mask, pos)
        if head is None:
            return None
        end = head[1]
        for seg in segments[1:]:
            nxt = _first(seg, data, mask, end)
            if nxt is None:
                # no later occurrence from here: none from any later start either
                return None
            end = nxt[1]
        return head[0], end


def find_all(
    segments: tuple[Segment, ...], data: bytes, mask: bytes | bytearray | None = None
) -> list[tuple[int, int]]:
    """Every match, leftmost first, each starting after the first segment of the one before."""
    out: list[tuple[int, int]] = []
    pos = 0
    while True:
        m = find(segments, data, mask, pos)
        if m is None:
            return out
        out.append(m)
        pos = m[0] + len(segments[0])
