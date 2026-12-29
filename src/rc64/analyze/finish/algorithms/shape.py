"""The algorithm shape: a routine-shape listing without the assembler.

One line per instruction: the mnemonic, a mode class and an operand. Zero page and absolute are
one class `m`, since source text cannot tell them apart. An immediate keeps its value (`#0a`;
`#?` when source text gives an expression that cannot be read without its symbols). A branch or
jump whose target is an instruction of the same code run is written as an instruction-index
offset from itself (`@+3`); any other operand is masked (`*`).

The same lines come from `ins` records (`from_ins`) and from snippet text (`from_text`). The
text reader takes labels, `;` and `//` comments, monitor listings (an address and the bytes
before the mnemonic), anonymous labels (`-`, `+`, `!`) and `...` gaps, which split a snippet
into segments matched in order. A data directive ends a segment. A line it cannot read raises
`ShapeError` naming it.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable, Sequence
from typing import Any

from rc64.cpu import opcodes

CLASS = {
    "imp": "imp",
    "acc": "acc",
    "imm": "imm",
    "zp": "m",
    "abs": "m",
    "zpx": "m,x",
    "abx": "m,x",
    "zpy": "m,y",
    "aby": "m,y",
    "izy": "(m),y",
    "izx": "(m,x)",
    "ind": "(m)",
    "rel": "rel",
}
SHIFTS = {"asl", "lsr", "rol", "ror"}
JUMPS = {"jmp", "jsr"}
BREAK = "|"  # between two code runs: matches no snippet line
GAP_WINDOW = 256  # a snippet's segments lie within this many lines of its first (provisional)


class ShapeError(ValueError):
    pass


def mnemonics() -> frozenset[str]:
    return frozenset(o.mnemonic for o in opcodes.table())


# ---- from ins records ----------------------------------------------------------------------


def _target(i: dict[str, Any]) -> int | None:
    op = i.get("op")
    if op is None:
        return None
    if i["mode"] == "rel":
        a = int(i["addr"][1:], 16)
        off = int(op)
        return (a + 2 + (off - 0x100 if off >= 0x80 else off)) & 0xFFFF
    if i["mn"] in JUMPS and i["mode"] == "abs":
        return int(op)
    return None


def from_ins(seq: Sequence[dict[str, Any]]) -> list[str]:
    """The lines of `ins` records in address order; a break where one does not follow the
    last, and targets as offsets within a run."""
    out: list[str] = []
    index: dict[int, int] = {}
    run: list[int] = []
    runs: list[list[int]] = []
    last_end = None
    for n, i in enumerate(seq):
        a = int(i["addr"][1:], 16)
        if last_end is not None and a != last_end:
            runs.append(run)
            run = []
        run.append(n)
        last_end = a + int(i["len"])
    if run:
        runs.append(run)
    for r in runs:
        index = {int(seq[n]["addr"][1:], 16): k for k, n in enumerate(r)}
        if out:
            out.append(BREAK)
        for k, n in enumerate(r):
            i = seq[n]
            cls = CLASS[i["mode"]]
            if cls in ("imp", "acc"):
                out.append(f"{i['mn']} {cls}")
            elif cls == "imm":
                out.append(f"{i['mn']} imm #{int(i['op'] or 0):02x}")
            else:
                t = _target(i)
                opnd = f"@{index[t] - k:+d}" if t is not None and t in index else "*"
                out.append(f"{i['mn']} {cls} {opnd}")
    return out


def shape_hash(lines: Iterable[str]) -> str:
    return hashlib.sha1("\n".join(lines).encode()).hexdigest()[:12]


# ---- from text -----------------------------------------------------------------------------

_MONITOR = re.compile(
    r"^\s*(?:[.>]?[A-Za-z]?:)?([0-9A-Fa-f]{4})\s+((?:[0-9A-Fa-f]{2}\s+){1,3})([A-Za-z]{3})\b(.*)$"
)
_NUMBER = re.compile(r"^(\$[0-9A-Fa-f]+|%[01]+|[0-9]+|0x[0-9A-Fa-f]+)$")
_ANON = re.compile(r"^!?(-+|\++)$")
_LABEL = re.compile(r"^:?[!@._A-Za-z][\w.@]*:?$|^!:?$|^[-+]+$")


def _strip_comment(line: str) -> str:
    quote = None
    for n, ch in enumerate(line):
        if quote:
            if ch == quote:
                quote = None
        elif ch in "\"'":
            quote = ch
        elif ch == ";" or line.startswith("//", n):
            return line[:n]
    return line


def number(text: str) -> int | None:
    t = text.strip()
    if not _NUMBER.match(t):
        return None
    if t.startswith("$"):
        return int(t[1:], 16)
    if t.startswith("%"):
        return int(t[1:], 2)
    if t.lower().startswith("0x"):
        return int(t[2:], 16)
    return int(t)


def _is_directive(tok: str) -> bool:
    t = tok.lower()
    return (t.startswith((".", "!")) and len(t) > 1 and t[1].isalpha() and not t.endswith(":")) or (
        "=" in t
    )


class _Line:
    def __init__(self, mn: str, cls: str, opnd: str, target: str | None, addr: int | None):
        self.mn, self.cls, self.opnd, self.target, self.addr = mn, cls, opnd, target, addr


def _operand(mn: str, text: str, where: str) -> tuple[str, str, str | None]:
    """(mode class, operand, branch or jump target expression)."""
    t = text.strip()
    low = t.lower().replace(" ", "")
    if not t or low == "a":
        return ("acc" if mn in SHIFTS else "imp"), "", None
    if mn in opcodes.BRANCHES:
        return "rel", "*", t
    if low.startswith("#"):
        v = number(t[1:])
        return "imm", "#?" if v is None or v > 0xFF else f"#{v:02x}", None
    if low.startswith("(") and low.endswith("),y"):
        return "(m),y", "*", None
    if low.startswith("(") and low.endswith(",x)"):
        return "(m,x)", "*", None
    if low.startswith("(") and low.endswith(")") and mn == "jmp":
        return "(m)", "*", None
    if low.endswith(",x"):
        return "m,x", "*", None
    if low.endswith(",y"):
        return "m,y", "*", None
    if "," in low or "(" in low and mn != "jmp":
        raise ShapeError(f"{where}: operand {text!r} cannot be read")
    return "m", "*", (t if mn in JUMPS else None)


def from_text(code: str, ref: str = "snippet") -> list[list[str]]:
    """The snippet's lines as segments (split at `...` and data directives)."""
    known = mnemonics()
    segments: list[list[_Line]] = [[]]
    labels: dict[str, tuple[int, int]] = {}  # name -> (segment, index)
    anon: list[tuple[str, int, int]] = []  # (kind "-"/"+"/"!", segment, index)
    pending: list[str] = []

    def place(name: str) -> None:
        seg, idx = len(segments) - 1, len(segments[-1])
        if name in ("-", "+", "!"):
            anon.append((name, seg, idx))
        elif _ANON.match(name):
            anon.append((name[0] if name[0] != "!" else "!", seg, idx))
        else:
            labels[name] = (seg, idx)

    def brk() -> None:
        if segments[-1]:
            segments.append([])

    for raw in code.splitlines():
        where = f"{ref}: {raw.strip()!r}"
        if raw.strip().startswith("..."):
            brk()
            continue
        mon = _MONITOR.match(_strip_comment(raw))
        if mon:
            mn = mon.group(3).lower()
            if mn not in known:
                raise ShapeError(f"{where}: unknown mnemonic {mn}")
            cls, opnd, tgt = _operand(mn, mon.group(4), where)
            segments[-1].append(_Line(mn, cls, opnd, tgt, int(mon.group(1), 16)))
            continue
        line = _strip_comment(raw).rstrip()
        if not line.strip():
            continue
        toks = line.split(None, 1)
        head = toks[0]
        rest = toks[1] if len(toks) > 1 else ""
        labelled = not line[0].isspace() or head.endswith(":") or bool(_ANON.match(head))
        if labelled and (head.lower() not in known or head.endswith(":")):
            if _is_directive(head):
                brk()
                continue
            name = head.rstrip(":")
            if not _LABEL.match(head):
                raise ShapeError(f"{where}: cannot read label {head!r}")
            pending.append(name)
            if not rest.strip():
                continue
            toks = rest.split(None, 1)
            head = toks[0]
            rest = toks[1] if len(toks) > 1 else ""
        if _is_directive(head) or "=" in line:
            brk()
            pending.clear()
            continue
        mn = head.lower()
        if mn not in known:
            raise ShapeError(f"{where}: unknown mnemonic {head}")
        for name in pending:
            place(name)
        pending.clear()
        cls, opnd, tgt = _operand(mn, rest, where)
        segments[-1].append(_Line(mn, cls, opnd, tgt, None))
    for name in pending:  # a label at the end: a target past the last line
        place(name)
    if not segments[-1]:
        segments.pop()
    addr_at = {
        ln.addr: (s, k) for s, seg in enumerate(segments) for k, ln in enumerate(seg) if ln.addr
    }

    def resolve(expr: str, seg: int, idx: int) -> tuple[int, int] | None:
        e = expr.strip()
        if e in labels:
            return labels[e]
        m = _ANON.match(e)
        if m:
            kind = m.group(1)[0]
            n = len(m.group(1))
            if kind == "-":
                back = [(s, k) for c, s, k in anon if c in "-!" and (s, k) <= (seg, idx)]
                return back[-n] if len(back) >= n else None
            fwd = [(s, k) for c, s, k in anon if c in "+!" and (s, k) > (seg, idx)]
            return fwd[n - 1] if len(fwd) >= n else None
        v = number(e)
        if v is not None:
            return addr_at.get(v)
        return None

    out: list[list[str]] = []
    for s, seg in enumerate(segments):
        lines = []
        for k, ln in enumerate(seg):
            opnd = ln.opnd
            if ln.target is not None:
                at = resolve(ln.target, s, k)
                opnd = f"@{at[1] - k:+d}" if at is not None and at[0] == s else "*"
            lines.append(f"{ln.mn} {ln.cls} {opnd}".rstrip())
        out.append(lines)
    if not out:
        raise ShapeError(f"{ref}: no code")
    return out


# ---- matching ------------------------------------------------------------------------------


def line_matches(want: str, got: str) -> bool:
    if want == got:
        return True
    w, g = want.split(" "), got.split(" ")
    if len(w) != 3 or len(g) != 3 or w[:2] != g[:2]:
        return False
    if w[2] == "*":
        return not g[2].startswith("#")
    return w[2] == "#?" and g[2].startswith("#")


def _find(seg: Sequence[str], lines: Sequence[str], start: int, stop: int) -> int:
    n = len(seg)
    for p in range(start, min(stop, len(lines) - n + 1)):
        if all(line_matches(seg[k], lines[p + k]) for k in range(n)):
            return p
    return -1


def find(segments: Sequence[Sequence[str]], lines: Sequence[str]) -> list[tuple[int, int]]:
    """Every place the segments occur in `lines`, in order with gaps: (first line, past the
    last line). Matches do not overlap."""
    out: list[tuple[int, int]] = []
    first = segments[0]
    p = 0
    while True:
        p = _find(first, lines, p, len(lines))
        if p < 0:
            return out
        end, ok = p + len(first), True
        for seg in segments[1:]:
            q = _find(seg, lines, end, p + GAP_WINDOW)
            if q < 0:
                ok = False
                break
            end = q + len(seg)
        if ok:
            out.append((p, end))
            p = end
        else:
            p += 1
