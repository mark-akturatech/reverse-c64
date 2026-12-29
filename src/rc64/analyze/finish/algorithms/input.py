"""The input rules: joystick decode and keyboard scan.
Both start from the CIA 1 ports: `$DC00` (port A: joystick port 2, the keyboard's column
select) and `$DC01` (port B: joystick port 1, the keyboard's rows). What tells them apart is the
column drive: a keyboard scan stores more than one column value to `$DC00` with a `$DC01` read
after each; a joystick read has no column store, or only `#$FF`, which drives none.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from rc64.analyze.finish.algorithms.match import (
    Ctx,
    Match,
    calls,
    cells,
    chip,
    merge,
    reach,
    reg,
    table,
)
from rc64.analyze.finish.algorithms.view import CELL_CLASSES, Ins, Region, RoutineView

PORT_A, PORT_B = 0xDC00, 0xDC01
PORTS = {PORT_A: "joystick_port_2", PORT_B: "joystick_port_1"}
IDLE = "#ff"  # a column value that drives no column
DIRECTIONS = {0, 1, 2, 3}  # up, down, left, right; bit 4 is fire
MIN_DIRECTIONS = 3  # direction bits a decode tests (some games leave one out)
MIN_COLUMNS = 4  # distinct column values an unrolled scan selects
STORES = {"sta": "a", "stx": "x", "sty": "y"}
READS = {"lda", "ldx", "ldy", "and", "ora", "eor", "cmp", "cpx", "cpy", "bit", "lax"}
SHIFT_R = {"lsr", "ror"}
WRITES = {"sta", "stx", "sty", "inc", "dec", "rol", "ror", "asl", "lsr"}


def _column_stores(v: RoutineView) -> list[tuple[Ins, frozenset[Any]]]:
    """Stores to `$DC00` other than `#$FF`, with the value's origin."""
    out = []
    for i in v.ins:
        if i.mn in STORES and i.plain == PORT_A:
            got = v.origin(i, STORES[i.mn])
            if got != {IDLE}:
                out.append((i, got))
    return out


def port_cells(views: Iterable[RoutineView]) -> dict[int, int]:
    """The cells a joystick port read is stored into, over the program (cell -> port)."""
    out: dict[int, int] = {}
    for v in views:
        drive = bool(_column_stores(v))
        for i in v.ins:
            if i.mn not in STORES or i.cls not in CELL_CLASSES or i.cell is None:
                continue
            if 0xD000 <= i.cell <= 0xDFFF:
                continue
            got = v.origin(i, STORES[i.mn])
            if PORT_A in got:
                out.setdefault(i.cell, PORT_A)
            elif PORT_B in got and not drive:
                out.setdefault(i.cell, PORT_B)
    return out


def _io(a: int | None) -> bool:
    """No plain cell, or a chip register."""
    return a is None or 0xD000 <= a <= 0xDFFF


def _port(tags: frozenset[Any], ctx: Ctx, drive: bool) -> int | None:
    if PORT_A in tags:
        return PORT_A
    if PORT_B in tags and not drive:
        return PORT_B
    return next((ctx.port_cells[t] for t in tags if isinstance(t, int) and t in ctx.port_cells),
                None)  # fmt: skip


def _effects(v: RoutineView, b: Ins) -> tuple[set[int], set[int], list[Ins]]:
    """The cells written and routines called in either arm of a test's branch."""
    cs: set[int] = set()
    cl: set[int] = set()
    sites: list[Ins] = []
    for taken in (True, False):
        for j in v.arm(b, taken):
            if j.mn in WRITES and j.cell is not None and j.cls in CELL_CLASSES:
                cs.add(j.cell)
                sites.append(j)
            elif j.target is not None and (
                j.mn == "jsr" or j.mn == "jmp" and j.target not in v.blocks
            ):
                cl.add(j.target)
                sites.append(j)
    return cs, cl, sites


def _shift_chain(v: RoutineView, start: Ins) -> list[tuple[int, Ins, Ins | None]]:
    """From a right shift of a port value: (bit, shift, the carry's branch or rotate into a
    cell) per shift, following the arm that shifts on."""
    out: list[tuple[int, Ins, Ins | None]] = []
    i: Ins | None = start
    seen: set[int] = set()
    while i is not None and i.mn in SHIFT_R and i.cls == "acc" and i.a not in seen:
        seen.add(i.a)
        nxt = v.next_ins(i) if not v.after(i) else v.after(i)[0]
        if nxt is not None and nxt.mn in ("bcc", "bcs"):
            out.append((len(out), i, nxt))
            heads = [nxt.target, nxt.a + 2]
            i = next(
                (v.blocks[h][0] for h in heads if h in v.blocks and v.blocks[h]
                 and v.blocks[h][0].mn in SHIFT_R and v.blocks[h][0].cls == "acc"), None
            )  # fmt: skip
        elif nxt is not None and nxt.mn in ("rol", "ror") and nxt.cell is not None:
            out.append((len(out), i, nxt))
            i = v.next_ins(nxt)
        else:
            out.append((len(out), i, None))
            i = nxt
    return out


STEP_UP = {0x01, 0x02}  # a move one way
STEP_DOWN = {0xFF, 0xFE}  # and the other
DIRECTION_RUN = 8  # table bytes in a row that are moves or zero


def _direction_table(ctx: Ctx, i: Ins) -> bool:
    """The table a port value indexes holds moves: a run of at least `DIRECTION_RUN` bytes
    within the index's reach (or the page from its base) that are 0 or a step either way, with
    steps both ways (a jump table's addresses or a sound table's pitches are not moves)."""
    base = int(i.cell or 0)
    spans = ctx.xref_ranges.get(i.a) or [(base, base + 0x100)]
    for lo, hi in spans:
        run: list[int] = []
        for a in range(lo, min(hi, lo + 0x100)):
            b = ctx.read(a)
            if b is not None and (b == 0 or b in STEP_UP or b in STEP_DOWN):
                run.append(b)
                continue
            if _moves(run):
                return True
            run = []
        if _moves(run):
            return True
    return False


def _moves(run: list[int]) -> bool:
    return len(run) >= DIRECTION_RUN and bool(STEP_UP & set(run)) and bool(STEP_DOWN & set(run))


def joystick_decode(v: RoutineView, r: Region, ctx: Ctx) -> list[Match]:
    """A port value whose bits are tested one at a time (`AND` single-bit masks, or right
    shifts each with a carry branch or a rotate into a cell), at least three of the four
    direction bits; or a port value used as the index of a table of moves."""
    if r.loop is not None:
        return []
    drive = bool(_column_stores(v))
    bits: dict[int, list[Ins]] = {}
    moved: set[int] = set()
    called: set[int] = set()
    effect_sites: list[Ins] = []
    reads: list[Ins] = []
    ports: set[int] = set()
    tables: list[Ins] = []
    chained: set[int] = set()
    for i in v.ins:
        if i.mn == "and" and i.imm(0x01, 0x02, 0x04, 0x08, 0x10):
            p = _port(v.origin(i, "a", depth=8), ctx, drive)
            if p is None:
                continue
            ports.add(p)
            bit = int(i.op or 0).bit_length() - 1
            bits.setdefault(bit, []).append(i)
            tail = v.after(i)
            if tail and tail[0].mn in ("beq", "bne"):
                cs, cl, ss = _effects(v, tail[0])
                moved |= cs
                called |= cl
                effect_sites += ss
                bits[bit].append(tail[0])
            elif tail and tail[0].mn == "sta" and not _io(tail[0].plain):
                moved.add(int(tail[0].plain or 0))  # the masked bit kept as a flag
                effect_sites.append(tail[0])
        elif i.mn in SHIFT_R and i.cls == "acc" and i.a not in chained:
            p = _port(v.origin(i, "a", depth=8), ctx, drive)
            if p is None:
                continue
            ports.add(p)
            for bit, s, t in _shift_chain(v, i):
                chained.add(s.a)
                if t is None:  # a bit shifted out and not tested
                    continue
                bits.setdefault(bit, []).extend([s, t])
                if t.mn in ("bcc", "bcs"):
                    cs, cl, ss = _effects(v, t)
                    moved |= cs
                    called |= cl
                    effect_sites += ss
                elif t.cell is not None:
                    moved.add(t.cell)
                    effect_sites.append(t)
        elif i.cls in ("m,x", "m,y") and i.mn in ("lda", "ldx", "ldy") and i.cell is not None:
            p = _port(v.origin(i, "x" if i.cls == "m,x" else "y"), ctx, drive)
            if p is not None and _direction_table(ctx, i):
                ports.add(p)
                tables.append(i)
    for i in v.ins:
        if i.mn in READS and i.cell is not None and (i.plain in ports or i.cell in ctx.port_cells):
            reads.append(i)
    dirs = DIRECTIONS & set(bits)
    if not tables and len(dirs) < MIN_DIRECTIONS:
        return []
    if not ports or not reads:
        return []
    variant = "table" if tables else ("shift" if chained else "mask")
    m = Match("joystick_decode", variant, r)
    m.rule("port_read", reads)
    if bits:
        m.rule("bit_tests", [x for b in sorted(bits) for x in bits[b]])
    if tables:
        m.rule("direction_table", tables)
    for p in sorted(ports):
        m.role("in", "port", chip(p) | {"name": PORTS[p]}, [x for x in reads if x.plain == p]
               or reads)  # fmt: skip
    moved -= set(ctx.port_cells)
    if moved:
        m.role("out", "state", cells(moved), [x for x in effect_sites if x.cell in moved])
    if called:
        m.role("out", "actions", calls(called), [x for x in effect_sites if x.target in called])
    if tables:
        m.role("out", "direction", merge(table(ctx, t) for t in tables), tables)
        outs = [x for x in v.record.get("outputs", []) if x in ("a", "x", "y")]
        if outs:
            m.role("out", "registers", reg(*outs), [t for t in tables])
    m.detail = {"bits": sorted(bits), "ports": [f"${p:04X}" for p in sorted(ports)]}
    return [m]


# ---- keyboard ------------------------------------------------------------------------------


def _rotations(v: RoutineView, st: Ins) -> int:
    """Shifts of A since A was last loaded, in the store's block."""
    n = 0
    for j in reversed(v.before(st)):
        if j.shifts_a:
            n += 1
        elif j.mn in ("lda", "txa", "tya", "pla", "lax"):
            break
    return n


def _rows_reads(ins: Iterable[Ins]) -> list[Ins]:
    return [i for i in ins if i.mn in READS and i.plain == PORT_B]


def _walked(v: RoutineView, r: Region, st: Ins, tags: frozenset[Any], ctx: Ctx) -> bool:
    """The column value a loop stores changes every pass: a cell or A the loop shifts, a table
    read by an index, or an immediate whose operand the program patches."""
    own = [i for i in r.ins]
    cs = {t for t in tags if isinstance(t, int)}
    if any(i.mn in ("rol", "ror", "asl", "lsr") and i.plain in cs for i in own):
        return True
    if STORES[st.mn] == "a" and any(i.shifts_a for i in own):
        return True
    if any(i.cls in ("m,x", "m,y") and i.cell in cs and i.mn.startswith("ld") for i in own):
        return True
    load = next((j for j in reversed(v.before(st)) if j.mn.startswith("ld")), None)
    return load is not None and load.cls == "imm" and load.a in ctx.patched


def keyboard_scan(v: RoutineView, r: Region, ctx: Ctx) -> list[Match]:
    """Column selects stored to `$DC00` one at a time, a `$DC01` read after each: a loop whose
    column value is walked, or straight-line code selecting at least four distinct columns."""
    if r.loop is not None:
        return []
    stores = _column_stores(v)
    if not stores or not _rows_reads(v.ins):
        return []
    for reg_ in v.regions():
        if reg_.loop is None:
            continue
        here = [(s, t) for s, t in stores if reg_.has(s)]
        walked = [s for s, t in here if _walked(v, reg_, s, t, ctx)]
        rows = _rows_reads(reg_.ins)
        if walked and rows:
            return [_scan(v, reg_, ctx, "loop", walked, rows)]
    order = sorted(v.ins, key=lambda i: i.a)
    pairs: list[Ins] = []
    keys: set[tuple[frozenset[Any], int]] = set()
    by_addr = {s.a: t for s, t in stores}
    pending: Ins | None = None
    for i in order:
        if i.a in by_addr:
            pending = i
        elif pending is not None and i.mn in READS and i.plain == PORT_B:
            keys.add((by_addr[pending.a], _rotations(v, pending)))
            pairs.append(pending)
            pending = None
    if len(keys) < MIN_COLUMNS:
        return []
    return [_scan(v, r, ctx, "unrolled", pairs, _rows_reads(v.ins))]


def _scan(
    v: RoutineView, r: Region, ctx: Ctx, variant: str, cols: list[Ins], rows: list[Ins]
) -> Match:
    m = Match("keyboard_scan", variant, r)
    m.rule("column_select", cols)
    m.rule("row_read", rows)
    m.role("in", "rows", chip(PORT_B) | {"name": "keyboard_rows"}, rows)
    m.role("out", "columns", chip(PORT_A) | {"name": "keyboard_columns"}, cols)
    region = r.ins if r.loop is not None else v.ins
    kept = [
        i for i in region
        if i.mn in STORES and i.cell is not None and i.cls != "imm"
        and not 0xD000 <= i.cell <= 0xDFFF and PORT_B in v.origin(i, STORES[i.mn])
    ]  # fmt: skip
    if kept:
        m.role("out", "matrix", merge(reach(ctx, i) if i.cls != "m" else cells([i.cell or 0])
                                      for i in kept), kept)  # fmt: skip
    else:
        outs = [x for x in v.record.get("outputs", []) if x in ("a", "x", "y")]
        found = [
            i for i in region
            if i.mn in STORES and i.plain is not None and not 0xD000 <= i.plain <= 0xDFFF
        ]  # fmt: skip
        if found:
            m.role("out", "key", cells(i.plain for i in found if i.plain is not None), found)
        elif outs:
            m.role("out", "key", reg(*outs), [i for i in v.ins if i.mn == "rts"] or rows)
    if variant == "unrolled":
        m.detail = {"columns": len(cols)}
    elif r.count:
        m.detail = {"passes": r.count}
    return m
