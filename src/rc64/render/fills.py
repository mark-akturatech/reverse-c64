"""Computed tables written as the formula that made them (expressive-source): a data object the
`table_formulas` pass fitted becomes `.fill N, expr` (one byte column, or one column of a low and
high pair) or `.lohifill N, expr` (both columns in one object), under a comment that says what
the formula is. A label inside the table cuts the fill there and shifts the index (`i + k`); a
label at the start of a `.lohifill` high column is defined after it with `.label`.

Every line is evaluated with `rc64.kickexpr` against the image before it is emitted (PLAN 2.7
rule 14): a mismatch stops the render with an error naming the table, the entry and both bytes,
before any file is written. The `.function`s an expression calls are collected for
`src/const.asm`. Nothing here depends on the file the object is rendered into.
"""

from __future__ import annotations

import bisect
from typing import Any

from rc64 import kickexpr
from rc64.analyze.finish import generators
from rc64.analyze.util import hx, parse_hex
from rc64.kickexpr import Function, wrap
from rc64.render import prose
from rc64.render.tree import PlanError

PART = {"lo": "<", "hi": ">", "": ""}
SAY = {"lo": "low bytes", "hi": "high bytes"}
MIN_PIECE = 2  # entries in each piece a label cuts off; fewer and the table stays bytes


class FormulaError(PlanError):
    pass


def placed(facts: Any) -> dict[str, tuple[dict[str, Any], str]]:
    """Object id -> (its `table_formula` data, the column it holds: bytes, lo, hi, lohi, hilo)."""
    got: dict[str, tuple[dict[str, Any], str]] | None = facts.memo.get("fills")
    if got is None:
        got = {}
        facts.memo["fills"] = got
        for r in facts.of("table_formula"):
            d = r.data
            form = str(d["form"])
            got[d["object"]] = (d, form)
            if d.get("pair"):
                got[d["pair"]["object"]] = (d, {"lo": "hi", "hi": "lo"}[form])
    return got


def functions(facts: Any) -> dict[str, Function]:
    """The `.function`s the written tables call (for `src/const.asm`)."""
    out: dict[str, Function] = facts.memo.setdefault("fill_functions", {})
    return out


def write(r: Any, out: Any, file: str, o: Any) -> bool:
    """Write `o` as its formula; False (nothing written) when it has none."""
    got = placed(r.f).get(o.id)
    if got is None:
        _near(r, o)
        return False
    d, col = got
    s, e = parse_hex(o.data["start"]), parse_hex(o.data["end"])
    inner = sorted(a for a in r.internal if s < a < e and a in r.named)
    h = (e - s) // 2
    edges = sorted({s, e, *inner, *([s + h] if col in ("lohi", "hilo") else [])})
    if min(b - a for a, b in zip(edges, edges[1:], strict=False)) < MIN_PIECE * (
        2 if col == "words" else 1
    ):
        return False  # (labels cut it into single entries: `.byte` reads better than `.fill 1`)
    fns = {f["name"]: Function(f["name"], tuple(f["params"]), f["body"]) for f in d["functions"]}
    functions(r.f).update(fns)
    base = None
    if d.get("named_base"):
        at = parse_hex(d["named_base"])
        base = r.q(at) if at in r.internal and at in r.named else None
    labels = {base: parse_hex(d["named_base"])} if base else {}
    table = r.named.get(s, o.id)
    note = str(d.get("comment") or "")
    if col in ("lohi", "hilo"):
        mid = s + h
        if col == "lohi" and all(a == mid for a in inner) and (mid not in inner or mid > 0xFF):
            expr = generators.expression(d["family"], d["params"], 2, 0, base)
            _check(r, table, e - s, expr, s, labels, fns, lohi=True)
            r.label_line(out, file, s)
            if note:
                out.emit(file, f"{prose.INDENT}// {note} (low bytes, then high bytes)")
            r.line(out, file, f".lohifill {h}, {expr}", s, e, o.id)
            if mid in inner:
                prose.address_line(out, file, mid, r.prose)
                low = f"{r.named[s]} + {h}" if s in r.internal and s in r.named else f"* - {h}"
                out.emit(file, f".label {r.named[mid]} = {low}")
            return True
        parts = (
            [("lo", s, mid), ("hi", mid, e)] if col == "lohi" else [("hi", s, mid), ("lo", mid, e)]
        )
    elif col == "words":
        if any((a - s) % 2 for a in inner):
            return False  # (a label inside an entry: bytes)
        cuts = [s, *inner, e]
        entries = [r.img.read(a) | r.img.read(a + 1) << 8 for a in range(s, e, 2)]
        if all(v in r.named and v > 1 for v in entries):
            # every entry is a label: one name per entry says more than a stride
            for cs, ce in zip(cuts, cuts[1:], strict=False):
                r.label_line(out, file, cs)
                r.word_lines(out, file, o.id, cs, ce)
            return True
        for cs, ce in zip(cuts, cuts[1:], strict=False):
            expr = generators.expression(d["family"], d["params"], 2, (cs - s) // 2, base)
            _check(r, table, ce - cs, expr, cs, labels, fns, words=True)
            r.label_line(out, file, cs)
            if cs == s and note:
                out.emit(file, f"{prose.INDENT}// {note}")
            r.line(out, file, f".fillword {(ce - cs) // 2}, {expr}", cs, ce, o.id)
        return True
    else:
        parts = [("" if col == "bytes" else col, s, e)]
    width = 1 if col == "bytes" else 2
    for part, rs, re_ in parts:
        cuts = [rs, *[a for a in inner if rs < a < re_], re_]
        say = f"{note} ({SAY[part]})" if part and note and SAY[part] not in note else note
        for cs, ce in zip(cuts, cuts[1:], strict=False):
            expr = generators.expression(d["family"], d["params"], width, cs - rs, base)
            text = f"{PART[part]}{wrap(expr)}" if part else expr
            _check(r, table, ce - cs, text, cs, labels, fns)
            r.label_line(out, file, cs)
            if cs == rs and say:
                out.emit(file, f"{prose.INDENT}// {say}")
            r.line(out, file, f".fill {ce - cs}, {text}", cs, ce, o.id)
    return True


def _check(
    r: Any,
    table: str,
    n: int,
    text: str,
    s: int,
    labels: dict[str, int],
    fns: dict[str, Function],
    lohi: bool = False,
    words: bool = False,
) -> None:
    """The expression gives the image's bytes at `s` (rule 14), or the render stops."""
    try:
        if lohi or words:
            vals, margin = kickexpr.fill(text, n // 2, 2, labels, fns)
            if lohi:
                got = [w & 0xFF for w in vals] + [w >> 8 for w in vals]
            else:
                got = [x for w in vals for x in (w & 0xFF, w >> 8)]
        else:
            got, margin = kickexpr.fill(text, n, 1, labels, fns)
    except kickexpr.ExprError as exc:
        raise FormulaError(f"{table}: cannot evaluate {text!r}: {exc}") from exc
    for k, b in enumerate(got):
        want = r.img.read(s + k)
        if b != want:
            raise FormulaError(
                f"{table} entry {k} ({hx(s + k)}): the image holds ${want:02X}, "
                f"{text!r} gives ${b:02X}"
            )
    if margin < kickexpr.MARGIN:
        raise FormulaError(f"{table}: {text!r} lies within {margin:.1e} of a rounding edge")


def _near(r: Any, o: Any) -> None:
    """A table that nearly fits a formula: the formula and the entries that differ, as a comment
    line above its bytes (through the renderer's comment lines for bytes, `strings`)."""
    near: dict[str, dict[str, Any]] | None = r.f.memo.get("fills_near")
    if near is None:
        near = r.f.memo["fills_near"] = {x.data["object"]: x.data for x in r.f.of("table_near")}
    d = near.get(o.id)
    s = parse_hex(o.data["start"])
    if d is None or s in r.strings:
        return
    missed = [str(m) for m in d["missed"]]
    which = f"entry {missed[0]}" if len(missed) == 1 else f"entries {', '.join(missed)}"
    r.strings[s] = f"// {d['comment']}, except {which}"
    bisect.insort(r.string_starts, s)
