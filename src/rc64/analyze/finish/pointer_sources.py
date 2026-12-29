"""Where a zero-page pointer gets its addresses from: a constant, or a table of words copied into
it, directly or through a pair of cells. The finish stage's reading:
`stream_walk` needs start values, this needs the tables that hold them.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from rc64.analyze.util import Decoder, parse_hex
from rc64.load.image import Image
from rc64.store.records import Record

MAX_CELLS = 3  # cells an address goes through on its way from the table
WIDTH = 8  # how far from the start of an indexed store a pointer may lie (four pointers)
PLAIN = ("zp", "abs")
INDEXED = {"abx": "x", "zpx": "x", "aby": "y", "zpy": "y"}


@dataclass(frozen=True, order=True)
class Source:
    """`kind` `value`: the address itself (`at` the constant); `word`: one word at `at`;
    `table`: words from `at` on, their number not known here."""

    kind: str
    at: int
    site: int


@dataclass(frozen=True)
class Move:
    """A store of a byte loaded from memory or an immediate."""

    site: int
    to: int
    to_reg: str | None
    src: tuple[str, int, str | None]  # ("mem", base, register) or ("imm", value, None)


class Copies:
    def __init__(self, dec: Decoder, blocks: dict[int, Record], img: Image) -> None:
        self.dec, self.img = dec, img
        self.moves: dict[int, list[Move]] = {}
        self._scan(blocks)

    def _scan(self, blocks: dict[int, Record]) -> None:
        """Per block, each `sta` with what A was loaded from; A at the top of a block is what the
        blocks before it left there."""
        preds: dict[int, list[int]] = {}
        for at, b in blocks.items():
            for d, kind in b.data.get("succ", []):
                if kind in ("fallthrough", "branch", "jump"):
                    preds.setdefault(parse_hex(d), []).append(at)
        out: dict[int, set[Any]] = {}
        for final in (False, True):
            for at, b in blocks.items():
                held: set[Any] = {s for p in preds.get(at, []) for s in out.get(p, ())}
                moves: list[Move] = []
                for a in b.data["ins"]:
                    i = self.dec.at(parse_hex(a))
                    held = self._step(i, held, moves)
                if final:
                    self.moves[at] = moves
                else:
                    out[at] = held if len(held) <= 4 else set()

    @staticmethod
    def _step(i: Any, held: set[Any], moves: list[Move]) -> set[Any]:
        mn, mode, op = i.mnemonic, i.mode, i.operand
        if mn == "lda":
            if mode == "imm":
                return {("imm", op, None)}
            return {("mem", op, INDEXED.get(mode))} if mode in (*PLAIN, *INDEXED) else set()
        if mn == "sta" and mode in (*PLAIN, *INDEXED):
            moves += [Move(i.addr, op, INDEXED.get(mode), s) for s in held]
        elif mn in ("txa", "tya", "pla", "adc", "sbc", "and", "ora", "eor", "jsr") or mode == "acc":
            return set()
        return held

    def sources(self, lo: int, near: Iterable[int] | None = None) -> list[Source]:
        """What fills the pointer at `lo`; `near`: only stores in these blocks."""
        return sorted(self._sources(lo, lo + 1, None if near is None else set(near), 0))

    def _sources(self, lo: int, hi: int, near: set[int] | None, depth: int) -> set[Source]:
        out: set[Source] = set()
        for at, moves in self.moves.items():
            if near is not None and at not in near:
                continue
            for n, m in enumerate(moves):
                k = lo - m.to
                if not (k == 0 or (m.to_reg and 0 < k < WIDTH)):
                    continue
                if m.src[0] == "mem" and m.to_reg and m.src[2] == m.to_reg and hi == lo + 1:
                    beside = [q for q in moves if abs(q.to - m.to) == 1 and q.to_reg]
                    if not beside:  # (byte by byte: the word lies as far into the table)
                        out.add(Source("word", m.src[1] + k, m.site))
                        continue
                for q in moves[n + 1 :]:
                    if q.to == hi - k and (q.to_reg is None) == (m.to_reg is None):
                        out |= self._pair(m, q, k, depth)
                        break
        return out

    def _pair(self, lo: Move, hi: Move, k: int, depth: int) -> set[Source]:
        if lo.src[0] != hi.src[0]:
            return set()
        a, b = lo.src[1], hi.src[1]
        if lo.src[0] == "imm":
            return {Source("value", a | b << 8, lo.site)}
        if any(m.to == a for ms in self.moves.values() for m in ms):  # (cells, not a table)
            return self._sources(a, b, None, depth + 1) if depth < MAX_CELLS else set()
        if b != a + 1:
            return set()
        return {Source("table" if lo.src[2] else "word", a, lo.site)}

    def first_words(self, s: Source) -> list[int]:
        """The address a source surely gives: a table's first entry."""
        if s.kind == "value":
            return [s.at]
        if not (self.img.loaded(s.at) and self.img.loaded(s.at + 1)):
            return []
        return [self.img.byte(s.at) | self.img.byte(s.at + 1) << 8]
