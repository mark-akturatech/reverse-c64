"""Which addresses a record touches: the rule a citation is judged by.

A cited record must touch the proposal's subject. The fields read are the address fields every
record type uses (`addr`, `site`, `target`, `start`/`end`, `ranges`, `lo`/`hi`, `targets`, block
`ins` lists, ...). An instruction also touches what it decodes into: its fall-through, its
branch target and its absolute operand. A probe result touches what it ran, its transfers,
its pointers and its watches (`probe_spans`).
"""

from __future__ import annotations

from typing import Any

from rc64.analyze.util import parse_hex
from rc64.store.records import Record

Span = tuple[int, int]  # start, end exclusive

SINGLE = (
    "addr", "site", "target", "cell", "entry", "header", "base", "to", "from", "block", "at",
    "inside", "jsr", "callee", "ins", "test", "src", "dst",
)  # fmt: skip
PAIRS = (("start", "end"), ("src", "src_end"), ("dst", "dst_end"))
LISTS = (
    "targets", "sites", "ins", "blocks", "shared", "uses", "latches", "exits", "islands",
    "loads", "cites", "cells", "writers", "adopted",
)  # fmt: skip
NO_FALLTHROUGH = {"jmp", "rts", "rti", "brk", "jam", "kil"}


def _a(v: Any) -> int | None:
    if isinstance(v, str) and v.startswith("$"):
        try:
            return parse_hex(v)
        except ValueError:
            return None
    return None


def ins_successors(d: dict[str, Any]) -> list[int]:
    """The addresses an instruction can transfer to or continue at (from its record)."""
    a, n = parse_hex(d["addr"]), int(d["len"])
    out = [] if d["mn"] in NO_FALLTHROUGH else [(a + n) & 0xFFFF]
    op = d.get("op")
    if op is not None and d["mode"] == "rel":
        out.append((a + n + (op - 256 if op >= 128 else op)) & 0xFFFF)
    elif op is not None and d["mn"] in ("jmp", "jsr") and d["mode"] == "abs":
        out.append(op)
    return out


def spans(rec: Record) -> list[Span]:
    d = rec.data
    out: list[Span] = []
    if rec.type == "ins":
        a, n = parse_hex(d["addr"]), int(d["len"])
        out.append((a, a + n))
        if d.get("stored_at"):
            s = parse_hex(d["stored_at"])
            out.append((s, s + n))
        out += [(t, t + 1) for t in ins_successors(d)]
        if d.get("op") is not None and d["mode"] not in ("imm", "rel", "imp", "acc"):
            out.append((d["op"], d["op"] + 1))
        return out
    if rec.type == "probe_result":
        return probe_spans(d)
    if rec.type == "command_table":  # the handlers its commands name
        hs = [_a(c.get("handler")) for c in d.get("commands", [])]
        out += [(h, h + 1) for h in hs if h is not None]
    for k in SINGLE:
        one = _a(d.get(k))
        if one is not None:
            out.append((one, one + 1))
    for ks, ke in PAIRS:
        ps, pe = _a(d.get(ks)), _a(d.get(ke))
        if ps is not None and pe is not None:
            out.append((ps, max(pe, ps + 1)))
    for k in ("lo", "hi"):
        b = _a(d.get(k))
        if b is not None:
            n = int(d.get("count", 1)) * (2 if d.get("words") else 1)
            out.append((b, b + max(n, 1)))
    for lo, hi in d.get("ranges", []) or []:
        rs, re_ = _a(lo), _a(hi)
        if rs is not None and re_ is not None:
            out.append((rs, max(re_, rs + 1)))
    for k in LISTS:
        for v in d.get(k, []) or []:
            if isinstance(v, dict):  # pointer writers: {lo_store, hi_store, target}
                out += [(x, x + 1) for x in map(_a, v.values()) if x is not None]
            else:
                b = _a(v)
                if b is not None:
                    out.append((b, b + 1))
    for v in d.get("values", []) or []:
        if isinstance(v, int) and 0 <= v <= 0xFFFF and rec.type == "pointer":
            out.append((v, v + 1))
    isl = d.get("island")
    if isinstance(isl, str) and isl.startswith("island:"):
        b = _a(isl[7:])
        if b is not None:
            out.append((b, b + 1))
    return out


def probe_spans(d: dict[str, Any]) -> list[Span]:
    """A probe result touches what it ran (executed ranges), its transfers (site, vector cell,
    targets), its pointers and its watches."""
    out: list[Span] = []
    for v in d.get("variants", []):
        for r in v.get("executed", []):
            s, e = _a(r.get("start")), _a(r.get("end"))
            if s is not None and e is not None:
                out.append((s, e + 1))
        for t in v.get("transfers", []):
            for x in (_a(t.get("site")), _a(t.get("cell"))):
                if x is not None:
                    out.append((x, x + 1))
            out += [(x, x + 1) for x in map(_a, t.get("targets", [])) if x is not None]
        for p in v.get("pointers", []):
            b = _a(p)
            if b is not None:
                out.append((b, b + 2))
        for w in v.get("timeline", []):
            lo, _, hi = str(w.get("range", "")).partition("-")
            s, e = _a(lo), _a(hi) if hi else _a(lo)
            if s is not None and e is not None:
                out.append((s, e + 1))
    return out


def touches(rec: Record, subject: list[Span]) -> bool:
    return any(s < e2 and s2 < e for s, e in spans(rec) for s2, e2 in subject)
