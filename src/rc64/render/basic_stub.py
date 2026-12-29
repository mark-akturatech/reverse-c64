"""The BASIC start of a program: `BasicUpstart2` where it writes the same bytes, else the lines as
bytes with their text beside them, the digits behind `SYS` from the label they name."""

from __future__ import annotations

import re
from typing import Any

from rc64 import kickexpr
from rc64.analyze.util import parse_hex
from rc64.kickexpr import Function
from rc64.render import fills, tree
from rc64.render.output import Output

DIGIT = Function(
    "sys_digit",
    ("address", "n", "i"),
    "$30 + mod(floor(address / pow(10, n - 1 - i)), 10)",
)


def upstart_target(r: Any, o: Any, next_start: int | None) -> int | None:
    """The SYS target when the stub is byte for byte what `BasicUpstart2` writes: one line
    `10 SYS<target>` at $0801. The macro leaves the program counter at $080E, so it is used
    only when the next bytes of the file start there (or the file ends); not in the clean source,
    whose pieces close up."""
    if r.f.meta.get("clean"):
        return None
    s, e = parse_hex(o.data["start"]), parse_hex(o.data["end"])
    raw = bytes(r.img.read(a) for a in range(s, e))
    if s != 0x0801 or next_start not in (None, 0x080E) or len(raw) < 10:
        return None
    digits = raw[5:-3]
    if not digits.isdigit() or digits[:1] == b"0":
        return None
    want = bytes([0x07 + len(digits), 0x08, 10, 0, 0x9E]) + digits + bytes(3)
    if raw != want or any(a in r.internal for a in range(s + 1, e)):
        return None
    return int(digits)


def upstart(r: Any, out: Output, file: str, o: Any, next_start: int | None) -> bool:
    target = upstart_target(r, o, next_start)
    if target is None:
        return False
    s, e = parse_hex(o.data["start"]), parse_hex(o.data["end"])
    name = r.q(target) if target in r.internal else str(target)
    r.label_line(out, file, s)
    r.line(out, file, f"BasicUpstart2({name})", s, e, o.id, f"10 SYS{target}")
    return True


def basic(r: Any, out: Output, file: str, o: Any, s: int, e: int) -> None:
    lines = {parse_hex(x.data["addr"]): x.data for x in r.f.of("basic_line")}
    r.label_line(out, file, s)
    a = s
    for la in sorted(x for x in lines if s <= x < e):
        if la > a:
            r.bytes_line(out, file, a, la, o.id)
        link = r.img.read(la) | r.img.read(la + 1) << 8
        stop = min(link, e)
        d = lines[la]
        _line(r, out, file, la, stop, o.id, f"{d['number']} {d['text']}")
        a = stop
    if a < e:
        r.bytes_line(out, file, a, e, o.id, "end of BASIC program")


def _line(r: Any, out: Any, file: str, s: int, e: int, oid: str, said: str) -> None:
    """One BASIC line; the digits behind `SYS` worked out from the label they give the address of
    (`toIntString` would do, but the assembler must know a text's length before it knows where a
    label behind it lies)."""
    raw = bytes(r.img.read(a) for a in range(s, e))
    m = re.search(rb"\x9e *([1-9]\d*)", raw)
    target = int(m[1]) if m else 0
    if m is None or r.packet or r.flat or target not in r.named or target not in r.internal:
        r.bytes_line(out, file, s, e, oid, said)
        return
    a, b, name = s + m.start(1), s + m.end(1), r.q(target)
    expr = f"{DIGIT.name}({name}, {b - a}, i)"
    vals, _margin = kickexpr.fill(expr, b - a, 1, {name: target}, {DIGIT.name: DIGIT})
    if bytes(vals) != m[1]:
        raise fills.FormulaError(f"{oid}: {expr!r} gives {bytes(vals)!r}, not {m[1]!r}")
    r.functions[DIGIT.name] = DIGIT
    r.bytes_line(out, file, s, a, oid, said)
    # (not `.fill`: KickAssembler 5.25 gives up on one whose formula waits for a label behind it
    # when a later segment has a start address of its own)
    each = [f"{DIGIT.name}({name}, {b - a}, {i})" for i in range(b - a)]
    n = b - a if len(name) <= 10 else 2
    for i in range(0, b - a, n):
        said = "" if i else "the address behind SYS, in digits"
        r.line(
            out, file, f".byte {', '.join(each[i : i + n])}", a + i, min(a + i + n, b), oid, said
        )
    if b < e:
        r.bytes_line(out, file, b, e, oid)


def stub_file(r: Any, runs: list[tree.Run], items: list[tree.Item]) -> str | None:
    """The file whose `BasicUpstart2` call leaves the byte at $080D to the assembler."""
    starts = {it.start for it in items}
    for run in runs:
        for it in run.items:
            after = tree.after(items, it)
            if (
                it.cls == "data"
                and it.form == "inline"
                and it.obj.data.get("kind") == "basic_stub"
                and not (r.drop and all(a in r.drop for a in range(it.start, it.end)))
                and upstart_target(r, it.obj, after) is not None
                and 0x080E in starts
                and not r.drop
                and r.img.read(0x080D) == 0
            ):
                return run.container
    return None
