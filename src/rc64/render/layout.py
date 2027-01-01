"""Where each piece of the program lies: the readable tree's
`src/layout.asm`.

A piece is a run of one file, cut where pinned or free bytes begin and end. Each is a KickAssembler
segment; the layout file lists them in memory order, every one after the one before, except those
that must keep their address. `solve` puts the pieces somewhere else for the proof of a move
(`rc64.relocate.prove`): it changes nothing but this file.
"""

from __future__ import annotations

import bisect
from collections import Counter
from collections.abc import Iterable
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, replace
from typing import Any

from rc64.analyze.util import hx, parse_hex
from rc64.render import tree
from rc64.semantics import tables

FILE = "src/layout.asm"
PAGE = 0x100


@dataclass
class Piece:
    name: str
    start: int
    end: int
    kind: str = "move"  # move | pin | page | free | spare
    why: str = ""
    holds: str = ""  # what it begins with
    elastic: bool = False  # free zero bytes in front of a pin: the assembler leaves the gap
    size: str | None = None  # the constant that gives a free piece's size
    joined: bool = False  # what lay in front was removed: it closes up on the piece before
    base: int | None = None  # ... or behind the memory the program fills itself, from here on

    @property
    def length(self) -> int:
        return self.end - self.start

    @property
    def fixed(self) -> bool:
        return self.kind == "pin"


def cut(facts: Any, items: list[tree.Item], named: dict[int, str]) -> list[tree.Item]:
    """The plan with each item marked `pin` (its reason), and free bytes as items of their own."""
    pins = [
        (parse_hex(p.data["start"]), parse_hex(p.data["end"]) or 0x10000, p.data)
        for p in facts.of("pin")
    ]
    out: list[tree.Item] = []
    free = _free(facts, named)
    paged = -1  # the end of the data that must begin a page
    for it in items:
        parts = [it]
        if it.form in ("inline", "own") and it.cls != "code":
            told = it.obj is not None and _told(facts, it.obj.id)
            parts = list(_parts(it, [f for f in free if not (told and f[2])]))
        for p in parts:
            if p.spare or p.free:
                out.append(p)
                continue
            hit = [d for s, e, d in pins if s < p.end and p.start < e]
            hard = [d for d in hit if d["reason"] != "page"]
            if hit:
                why = str((hard or hit)[0]["why"])
                if hard or (p.start % PAGE and p.start != paged):
                    p = replace(p, pin="pin", why=why)
                elif p.start != paged:
                    p = replace(p, pin="page", why=why)
                paged = -1 if hard else p.end
            out.append(p)
    return out


def stays(facts: Any, a: int) -> bool:
    """The byte at `a` keeps its address whatever moves."""
    hard: bytearray | None = facts.memo.get("stays")
    if hard is None:
        hard = facts.memo["stays"] = bytearray(0x10000)
        for p in facts.of("pin"):
            if p.data["reason"] != "page":
                s, e = parse_hex(p.data["start"]), parse_hex(p.data["end"]) or 0x10000
                hard[s:e] = b"\x01" * (e - s)
    return bool(hard[a])


def _free(facts: Any, named: dict[int, str]) -> list[tuple[int, int, bool]]:
    """The free ranges, cut at labels (each label keeps its place at the head of a piece)."""
    labels = sorted(named)
    out = []
    for r in facts.of("free_space"):
        s, e = parse_hex(r.data["start"]), parse_hex(r.data["end"]) or 0x10000
        i, j = bisect.bisect_right(labels, s), bisect.bisect_left(labels, e)
        edges = [s, *labels[i:j], e]
        spare = bool(r.data.get("spare"))
        out += [(a, b, spare) for a, b in zip(edges, edges[1:], strict=False) if b - a >= 16]
    return sorted(out)


def _told(facts: Any, oid: str) -> bool:
    """An answer says what the object is: a stretch of it that no run came by (the rest of a tune)
    is part of it, not bytes nothing explains."""
    return tables.is_joined(facts, oid) or bool((facts.semantics.get(oid) or {}).get("label"))


def _parts(it: tree.Item, free: list[tuple[int, int, bool]]) -> Iterable[tree.Item]:
    at = it.start
    for s, e, spare in free:
        s, e = max(s, it.start), min(e, it.end)
        if e - s < 16:
            continue
        if s > at:
            yield _part(it, at, s)
        yield replace(_part(it, s, e), free=not spare, spare=spare)
        at = e
    if at < it.end:
        yield _part(it, at, it.end)


def _part(it: tree.Item, s: int, e: int) -> tree.Item:
    return replace(it, start=s, end=e, id=it.id if s == it.start else f"{it.id}@{hx(s)}")


def pieces(r: Any, runs: list[tree.Run]) -> list[Piece]:
    """One piece per run. `r` is the renderer: its names say what a piece begins with."""
    keep = {a for a in r.keep() if a in r.named and a in r.tiers}
    camel = [_camel(run) for run in runs]
    many, seen = Counter(camel), Counter[str]()
    out: list[Piece] = []
    for base, run in zip(camel, runs, strict=True):
        seen[base] += 1
        first = run.items[0]
        kind = "free" if first.free else "spare" if first.spare else first.pin or "move"
        label = next((r.named[a] for a in range(run.start, run.end) if a in keep), "")
        out.append(Piece(f"{base}{seen[base]}" if many[base] > 1 else base, run.start, run.end,
                         kind, first.why, label))  # fmt: skip
    for i, p in enumerate(out):
        after = out[i + 1] if i + 1 < len(out) else None
        if p.kind == "free":
            zero = all(r.img.read(a) == 0 for a in range(p.start, p.end))
            p.elastic = zero and after is not None and (after.fixed or after.start != p.end)
            p.size = None if p.elastic else f"{_upper(p.name)}_SIZE"
    return out


CHIPS_END = 0xE000


def close(ps: list[Piece], gone: set[int], used: AbstractSet[int] = frozenset()) -> list[Piece]:
    """The pieces with those behind removed bytes closed up on the piece before (clean-source), or
    on the last of the `used` cells between them: memory the program fills itself."""
    out = []
    for a, b in zip([None, *ps], ps, strict=False):
        gap = set(range(a.end, b.start)) if a is not None else set()
        mine = gap & used
        # (never from above the chips to where they lie: the processor sees them there, not the RAM)
        over = a is not None and a.end <= CHIPS_END <= b.start
        shut = bool(gap) and gap <= gone | mine and not over
        out.append(replace(b, joined=shut and not mine,
                           base=max(mine) + 1 if shut and mine else None))  # fmt: skip
    return out


def _camel(run: tree.Run) -> str:
    first = run.items[0]
    if first.free:
        return "Free"
    if first.obj is not None and first.obj.data.get("kind") in ("basic_stub", "basic_program"):
        return "BasicStub"
    stem = run.container.rsplit("/", 1)[-1].removesuffix(".asm")
    return "".join(w[:1].upper() + w[1:] for w in stem.split("_"))


def _upper(name: str) -> str:
    return "".join(f"_{c}" if c.isdigit() and not name[i - 1].isdigit() else c.upper()
                   for i, c in enumerate(name))  # fmt: skip


def order(ps: list[Piece], shift: dict[str, int], sizes: dict[str, int]) -> dict[str, int]:
    """Each piece's start with the heads of chains `shift`ed and the free pieces' `sizes`."""
    at: dict[str, int] = {}
    pc = None
    for i, p in enumerate(ps):
        gap = i == 0 or ps[i - 1].end != p.start and not p.joined
        if p.fixed or gap or pc is None:
            pc = p.start if p.fixed or p.base is None else p.base
        if p.kind == "page" and not p.fixed:
            pc = (pc + PAGE - 1) // PAGE * PAGE
        pc += shift.get(p.name, 0)
        at[p.name] = pc
        pc += 0 if p.elastic else sizes.get(p.name, p.length)
    return at


def text(
    title: str, ps: list[Piece], shift: dict[str, int] | None = None,
    sizes: dict[str, int] | None = None,
) -> list[str]:  # fmt: skip
    """The lines of `src/layout.asm`. With `shift` a chain's first piece gets a start address; a
    spare piece in `sizes` is left out of the program."""
    shift, sizes = shift or {}, sizes or {}
    at = order(ps, shift, sizes)
    out = ["#importonce", f"// {title}: where each piece lies in memory", "//",
           "// Pieces follow one another; one with a start address must stay there, for the reason",
           "// beside it. Code may grow: the pieces behind it move up into the next free bytes.",
           "// The assembler reports an overlap when there are too few."]  # fmt: skip
    if any(p.size for p in ps):
        out += ["", "// free bytes inside the program: make them fewer to move what lies in front"]
        out += [f".const {p.size} = {sizes.get(p.name, p.length)}" for p in ps if p.size]
    out += [""]
    defs: list[tuple[str, str]] = []
    for i, p in enumerate(ps):
        before = ps[i - 1] if i else None
        gap = before is None or before.end != p.start and not p.joined
        behind = before is not None and before.kind == "spare" and before.name in sizes
        if p.kind == "spare" and p.name in sizes:
            where = f"start=${at[p.name]:04X}, virtual"
        elif p.fixed or gap or behind or before is None or shift.get(p.name):
            where = f"start=${at[p.name]:04X}"
        elif p.kind == "page":
            where = f'startAfter="{before.name}", align=$100'
        else:
            where = f'startAfter="{before.name}"'
        note = f"fixed: {p.why}" if p.fixed else "on a page boundary: " + p.why
        if p.kind == "free":
            note = f"{p.length} free bytes" + (" (not written)" if p.elastic else "")
        elif p.kind == "spare" and not p.holds:
            note = f"{p.length} bytes nothing explains and nothing touched"
        elif p.kind == "move":
            note = "behind a gap" if gap and before is not None else ""
            note = "behind memory the program fills itself" if p.base is not None else note
        said = "; ".join(x for x in (p.holds, note) if x)
        defs.append((f".segmentdef {p.name} [{where}]", said))
    col = max(len(line) for line, _said in defs) + 2
    out += [f"{line:<{col}}// {said}" if said else line for line, said in defs]
    out += ["", "// the program: every piece in one file", '.var SEGMENTS = ""']
    row: list[str] = []
    for p in ps:
        if p.kind == "spare" and p.name in sizes:
            continue
        if sum(len(x) + 1 for x in [*row, p.name]) > 60:
            out.append(f'.eval SEGMENTS += "{",".join(row)},"')
            row = []
        row.append(p.name)
    out.append(f'.eval SEGMENTS += "{",".join(row)}"')
    # (the file starts with the first piece that is written: a gap in front of it would shift it)
    written = [at[p.name] for p in ps
               if not p.elastic and not (p.kind == "spare" and p.name in sizes)]  # fmt: skip
    out += [f"*=${min(written or at.values()):04X}", ".segmentout [segments=SEGMENTS]"]
    return out
