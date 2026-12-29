"""The arbiter's rules for single cells (snapshot-start 6.10): the cells the code names by their
own address, the CPU work pages the VIC claims give up, and the text kind over a terminator
extent. `resolve` applies them."""

from __future__ import annotations

from typing import Any

from rc64.analyze.base import StoreView
from rc64.analyze.resolve_claims import Cand
from rc64.analyze.split.common import PIECE_TYPES
from rc64.analyze.util import hx, parse_hex, runs
from rc64.store.records import Record

TEXT_KINDS = ("text", "screen_text")


# the CPU's own pages: zero page, the stack and the system work area up to the default screen
WORK_END = 0x400
DIRECT_ONE = ("zp", "abs")  # a cell addressed by its own address, no index
DIRECT_TWO = ("izx", "izy", "ind")  # a pointer or vector: the cell and the one after it


def direct_cells(view: StoreView) -> dict[int, tuple[int, str]]:
    """Cells the walked code addresses directly: start -> (size, first site). A plain `zp`
    or `abs` operand is one cell, a pointer or a vector two. `JMP`/`JSR` targets are code."""
    out: dict[int, tuple[int, str]] = {}
    for i in sorted(view.of("ins"), key=lambda r: parse_hex(r.data["addr"])):
        if i.authority == "inferred" or i.data.get("op") is None:
            continue
        mode, op = i.data["mode"], int(i.data["op"])
        if mode in DIRECT_ONE and i.data["mn"] not in ("jmp", "jsr"):
            n = 1
        elif mode in DIRECT_TWO:
            n = 2
        else:
            continue
        size, site = out.get(op, (0, i.id))
        out[op] = (max(size, n), site)
    # one cell, one variable: a pair that starts inside another is left to the first
    kept: dict[int, tuple[int, str]] = {}
    end = -1
    for a in sorted(out):
        if a < end:
            continue
        n, site = out[a]
        n = min(n, 0x10000 - a)
        kept[a] = (n, site)
        end = a + n
    return kept


def work_pages(direct: dict[int, tuple[int, str]]) -> set[int]:
    """Pages of the CPU work area ($0000-$03FF) that hold a cell the code addresses directly."""
    return {a >> 8 for a in direct if a < WORK_END}


def yield_work(cands: list[Cand], pages: set[int], vic: set[str]) -> list[Cand]:
    """A claim that only says the VIC reads the bytes (a VIC sink or window piece) gives up the
    work pages whose cells the CPU addresses directly: those pages hold its variables."""
    if not pages:
        return cands
    out: list[Cand] = []
    for c in cands:
        if c.source not in vic or c.start >= WORK_END:
            out.append(c)
            continue
        keep = (a for a in range(c.start, c.end) if a >= WORK_END or a >> 8 not in pages)
        for s, e in runs(keep):
            if e - s >= 2 or c.tier == 2:
                p = c.piece(s, e)
                out.append(p)
    return out


def variable_cands(
    direct: dict[int, tuple[int, str]], free: set[int], held: set[int]
) -> list[Cand]:
    """A directly addressed cell of the work area is a variable of its own (derived: the
    operand names it), unless code owns it or a proven accessor extent holds it (`held`)."""
    out = []
    for a, (n, site) in sorted(direct.items()):
        cells = range(a, a + n)
        if a >= WORK_END or not all(x in free for x in cells) or any(x in held for x in cells):
            continue
        out.append(Cand(a, a + n, "variable", "data", 2, site, "direct", "derived", 10))
    return out


def work_claims(
    view: StoreView, inferred_code: list[Record], free: set[int]
) -> tuple[dict[int, tuple[int, str]], list[Cand], set[int], set[str]]:
    """(direct cells, work-area variable candidates, the work pages they hold, the ids of the
    claims that only say the VIC reads bytes)."""
    direct = direct_cells(view)
    held = {
        a
        for r in view.of("accessor")
        if r.authority != "inferred" and parse_hex(r.data["end"]) - parse_hex(r.data["start"]) > 1
        for a in range(parse_hex(r.data["start"]), parse_hex(r.data["end"]))
    }
    for i in inferred_code:
        a0 = parse_hex(i.data.get("stored_at") or i.data["addr"])
        held.update(range(a0, a0 + int(i.data["len"])))
    variables = variable_cands(direct, free, held)
    pages = work_pages({v.start: (1, "") for v in variables})
    vic_ids = {
        r.id for r in view.of("sink") if any(str(e).startswith("vic:") for e in r.data["evidence"])
    } | {
        p.id for t in sorted(PIECE_TYPES) for p in view.of(t) if p.data.get("basis") == "vic_window"
    }
    return direct, variables, pages, vic_ids


def text_spans(view: StoreView) -> dict[int, tuple[int, str]]:
    """Start -> (end, id) of what the text detector or splitter reads as one string."""
    texts: dict[int, tuple[int, str]] = {}
    for r in sorted(
        [*view.of("piece.text"), *(c for c in view.of("cand") if c.data["kind"] == "text")],
        key=lambda r: r.id,
    ):
        texts.setdefault(parse_hex(r.data["start"]), (parse_hex(r.data["end"]), r.id))
    return texts


def text_over(c: Cand, texts: dict[int, tuple[int, str]]) -> str | None:
    """The text record whose string an accessor extent covers (its terminator too): the extent
    keeps its bounds, the kind is text."""
    t = texts.get(c.start)
    if c.cls == "data" and c.source.startswith("acc:") and c.kind not in TEXT_KINDS and t:
        return t[1] if t[0] in (c.end, c.end - 1) else None
    return None


def leftover_code(
    inferred: list[Record],
    routine_of: dict[int, str | None],
    objects: dict[str, dict[str, Any]],
    owner: dict[int, str],
    left: list[int],
) -> None:
    """Instructions of a routine's own blocks that no object holds are code: the walk's span is
    one claim, and islands that won its parts leave the bytes between them."""
    free = set(left)
    at: dict[int, Record] = {}
    for i in inferred:
        a = parse_hex(i.data.get("stored_at") or i.data["addr"])
        span = range(a, a + int(i.data["len"]))
        if routine_of.get(parse_hex(i.data["addr"])) and all(x in free for x in span):
            at.update({x: i for x in span})
    for s, e in runs(at):
        src = at[s].id
        objects[f"c:{hx(s)}"] = {
            "class": "code",
            "start": s,
            "end": e,
            "kind": "inferred_code",
            "authority": "inferred",
            "bounds": {
                "start": {"basis": "walk", "by": [src]},
                "end": {"basis": "walk", "by": [at[e - 1].id]},
            },
            "supports": [src],
            "inferred_code": True,
        }
        for x in range(s, e):
            owner[x] = f"c:{hx(s)}"


def leftover_variables(
    direct: dict[int, tuple[int, str]],
    objects: dict[str, dict[str, Any]],
    owner: dict[int, str],
    left: list[int],
) -> set[int]:
    """A cell an operand names is never a leftover: a `variable` object of its own. Returns the
    cuts the remaining leftover runs take at such cells."""
    free_left = set(left)
    for a, (n, site) in direct.items():
        if all(x in free_left for x in range(a, a + n)):
            objects[f"d:{hx(a)}"] = {
                "class": "data",
                "start": a,
                "end": a + n,
                "kind": "variable",
                "authority": "inferred",
                "bounds": {
                    "start": {"basis": "direct", "by": [site]},
                    "end": {"basis": "direct", "by": [site]},
                },
                "supports": [site],
            }
            for x in range(a, a + n):
                owner[x] = f"d:{hx(a)}"
    return {x for a, (n, _s) in direct.items() for x in (a, a + n)}
