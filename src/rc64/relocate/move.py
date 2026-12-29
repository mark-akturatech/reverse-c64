"""The program somewhere else: which pieces move how far when a chain gives up
its free bytes, the source assembled with that layout, and the map from the old addresses to the
new ones."""

from __future__ import annotations

import bisect
import shutil
import tempfile
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from rc64 import toolchain
from rc64.load import vsf
from rc64.render import layout
from rc64.render.layout import PAGE, Piece

ONLY_FREE = "holds only free bytes"


class MoveError(ValueError):
    pass


@dataclass
class Chain:
    """The pieces between two that must keep their address."""

    pieces: list[Piece]
    moved: int = 0  # bytes of the pieces that lie elsewhere
    why: str = ""  # why nothing moved

    @property
    def start(self) -> int:
        return self.pieces[0].start

    @property
    def end(self) -> int:
        return self.pieces[-1].end


@dataclass
class Move:
    by: int
    at: dict[str, int] = field(default_factory=dict)  # piece -> its new start
    shift: dict[str, int] = field(default_factory=dict)
    sizes: dict[str, int] = field(default_factory=dict)
    chains: list[Chain] = field(default_factory=list)
    pieces: list[Piece] = field(default_factory=list)

    def __post_init__(self) -> None:
        self._starts = [p.start for p in self.pieces]

    def to(self, a: int) -> int:
        """Where the byte at `a` went (an address outside the program stays)."""
        i = bisect.bisect_right(self._starts, a) - 1
        if i < 0 or a >= self.pieces[i].end:
            return a
        p = self.pieces[i]
        return a + self.at[p.name] - p.start

    def moved(self) -> list[Piece]:
        return [p for p in self.pieces if self.at[p.name] != p.start and not self.given(p)]

    def given(self, p: Piece) -> bool:
        """Free bytes, or a spare piece the moved program goes over."""
        return p.kind == "free" or (p.kind == "spare" and p.name in self.sizes)


def chains(ps: list[Piece]) -> list[Chain]:
    out: list[Chain] = []
    for i, p in enumerate(ps):
        if p.fixed:
            continue
        if out and i and ps[i - 1] is out[-1].pieces[-1] and ps[i - 1].end == p.start:
            out[-1].pieces.append(p)
        else:
            out.append(Chain([p]))
    return out


def solve(ps: list[Piece], by: int) -> Move:
    """Every chain moved up by `by` bytes where its free bytes allow. Whole pages stay whole
    pages: a free piece then gives up multiples of a page."""
    unit = PAGE if by % PAGE == 0 else 1
    shift: dict[str, int] = {}
    sizes: dict[str, int] = {}
    got = chains(ps)
    for c in got:
        if all(p.kind in ("free", "spare") for p in c.pieces):
            c.why = ONLY_FREE
            continue
        head = c.pieces[0].name
        trial = _give(c, {head: by}, unit)
        if trial is None:
            free = sum(p.length for p in c.pieces if p.kind in ("free", "spare"))
            c.why = f"has {free} free bytes, too few" if free else "has no free bytes"
            continue
        shift[head] = by
        sizes |= trial
    mv = Move(by, layout.order(ps, shift, sizes), shift, sizes, got, ps)
    for c in got:
        c.moved = sum(p.length for p in c.pieces if p in mv.moved())
        if not c.moved and not c.why:
            c.why = "has its free bytes in front of everything else"
    return mv


def _give(c: Chain, shift: dict[str, int], unit: int) -> dict[str, int] | None:
    """The free pieces' new sizes that let the chain end no later than it does now, the last
    free bytes given up first; None when they are too few."""
    sizes: dict[str, int] = {}

    def over() -> int:
        at = layout.order(c.pieces, shift, sizes)
        last = c.pieces[-1]
        length = 0 if last.elastic else sizes.get(last.name, last.length)
        return at[last.name] + length - c.end

    for p in sorted(reversed(c.pieces), key=lambda p: p.kind == "spare"):  # (free bytes first)
        need = over()
        if need <= 0:
            break
        if p.size is not None or p.kind == "spare":
            give = min(p.length // unit * unit, (need + unit - 1) // unit * unit)
            sizes[p.name] = p.length - give
    return sizes if over() <= 0 else None


def assemble(root: Path, title: str, mv: Move, ps: list[Piece]) -> bytes:
    """The readable source at `root` with only `src/layout.asm` changed, assembled."""
    with tempfile.TemporaryDirectory(prefix="rc64-move-") as tmp:
        tree = Path(tmp) / "tree"
        tree.mkdir()
        shutil.copyfile(root / "main.asm", tree / "main.asm")
        for d in ("src", "unprocessed"):
            if (root / d).is_dir():
                shutil.copytree(root / d, tree / d)
        text = "\n".join(layout.text(title, ps, mv.shift, mv.sizes)) + "\n"
        (tree / layout.FILE).write_text(text)
        b = toolchain.assemble(tree / "main.asm", Path(tmp) / "out")
        if not b.ok or b.prg is None:
            raise MoveError("the moved source does not assemble: " + "; ".join(b.errors[:4]))
        return b.prg.read_bytes()


def program(data: bytes, fmt: str, prg: bytes, mv: Move) -> bytes:
    """The input's file with the moved program in it: the PRG, or the snapshot with the moved
    memory and its program counter."""
    if fmt == "prg":
        return prg
    if fmt != "vsf":
        raise MoveError(f"a move is proved for PRG and snapshot inputs, not {fmt}")
    snap = vsf.parse(data)
    ram = bytearray(snap.ram)
    load = prg[0] | prg[1] << 8
    ram[load : load + len(prg) - 2] = prg[2 : 2 + 0x10000 - load]
    cpu = dict(snap.cpu) | {"pc": mv.to(snap.cpu["pc"])}
    port = (snap.port_data, snap.port_dir)
    return vsf.graft(vsf.complete(data), bytes(ram), cpu, port, snap.colour)


def spans(ps: Iterable[Any]) -> int:
    return sum(p.length for p in ps)
