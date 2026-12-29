"""Generator families for computed tables: each is a pure function over a
series of values that solves its parameters from the first entries, then checks every entry with
the KickAssembler expression it would be written as (`rc64.kickexpr`), so a fit is exact by
construction and a near result names the entries that differ.

A series is bytes (`width` 1: one column, what a `.fill` line gives) or words (`width` 2: the
values a `.fillword`, a `.lohifill` or a low and high column pair gives). Families, in the order
they are tried (the first exact fit wins; within a family the fewest and roundest parameters):

- stride: `a + b*i`, modulo the width (`b = 0` is a constant fill);
- product: `i*i` and the quarter squares `floor((i+o)*(i+o)/4)`, `o` 0 or -255 (the sum and
  difference tables of the multiply trick), the low or high byte of one in a byte column;
- sine: `round(c + a*sin(toRadians((i+p)*360/T)))` or `floor(...)`, `cos` at a quarter period;
- notes: SID note frequencies from the KB `note_tunings` clocks and tunings, through one
  `.function` per clock and tuning, or the generic `round(f*pow(2, i/12))`;
- mask: the one-bit and two-bit masks and their complements.
"""

from __future__ import annotations

import functools
import math
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from typing import Any

from rc64 import kbdata, kickexpr
from rc64.analyze.data.samplers import _fit
from rc64.kickexpr import Function, decimal, index, number, wrap

# Minimum entries per family, with the reason: fewer entries fit by accident too often.
STRIDE_MIN = 8  # a run of 8 even steps is a rule, not a coincidence of a few values
PRODUCT_MIN = 8  # as for strides (squares grow fast, so 8 entries pin the formula)
SINE_MIN = 16  # a quarter of a 64-entry period: enough curve to pin centre, amplitude and phase
NOTES_MIN = 12  # one octave
MASK1_MIN, MASK2_MIN = 8, 4  # a whole set of one-bit or two-bit masks
SINE_AMP = 4  # a smaller amplitude is a few steps, not a curve
# a computed family (product, sine, notes) must explain at least this many distinct values: a
# column of a few repeated values (the high bytes of low notes, 1 1 1 2 2 2 3) fits by chance
INFO_MIN = 8
COMPUTED = ("product", "sine", "notes")
NEAR = 8  # a near result misses at most one entry in this many
# families a near result is kept for: published tables, where a typo is plausible (a stride, a mask
# or a sine a few entries off is a coincidence: a sine has enough parameters to come near any hump)
NEAR_FAMILIES = ("product", "notes")
PREFIX = 4  # entries checked before the whole series
PREFIX_MISSES = 1  # a near result may get one of them wrong (the rest solve the parameters)

FAMILIES = ("stride", "product", "sine", "notes", "mask")


@dataclass(frozen=True)
class Fit:
    family: str
    params: dict[str, Any]
    expr: str  # the value expression in `i` (a word for word series, a byte for byte columns)
    comment: str
    functions: tuple[Function, ...] = ()
    missed: tuple[int, ...] = ()  # the entries a near result gets wrong


@dataclass
class Series:
    values: list[int]
    width: int  # 1 bytes, 2 words
    addresses: bool = False  # a fact says the entries are addresses (a base may be a label)
    # note functions a low column of the program fits, the likeliest first. High bytes are coarse
    # (several tunings fit one), so a lone high column is fitted to these only
    low_notes: tuple[str, ...] = ()
    near: list[Fit] = field(default_factory=list)

    @property
    def mask(self) -> int:
        return 0xFF if self.width == 1 else 0xFFFF


def misses(s: Series, expr: str, functions: tuple[Function, ...] = ()) -> list[int] | None:
    """The entries `expr` gets wrong (None when a tainted value is too near a rounding edge or
    the expression cannot be evaluated)."""
    fns = {f.name: f for f in functions}
    try:
        head, m1 = kickexpr.fill(expr, min(PREFIX, len(s.values)), s.width, None, fns)
        if sum(a != b for a, b in zip(head, s.values, strict=False)) > PREFIX_MISSES:
            return list(range(len(s.values)))
        got, margin = kickexpr.fill(expr, len(s.values), s.width, None, fns)
    except (kickexpr.ExprError, OverflowError, ValueError):
        return None
    if min(m1, margin) < kickexpr.MARGIN:
        return None
    return [i for i, (a, b) in enumerate(zip(got, s.values, strict=True)) if a != b]


def _try(s: Series, fit: Fit) -> bool:
    """True when `fit` is exact; a near result is kept in `s.near`."""
    if fit.family in COMPUTED and len(set(s.values)) < INFO_MIN:
        return False
    missed = misses(s, fit.expr, fit.functions)
    if missed is None:
        return False
    if not missed:
        return True
    if len(missed) <= len(s.values) // NEAR and fit.family in NEAR_FAMILIES:
        s.near.append(
            Fit(fit.family, fit.params, fit.expr, fit.comment, fit.functions, tuple(missed))
        )
    return False


# ---- stride ----------------------------------------------------------------------------------


def stride_expr(a: int | str, b: int, width: int, offset: int = 0) -> str:
    """`a + b*i` as written: `$XX` for a constant, `i` for a count, the base a label or a number
    (a label base keeps its offset in the index: `screen + 40*(i + 5)`)."""
    t = "i"
    if isinstance(a, int):
        a += b * offset
        base = number(a, width) if a else ""
    else:
        base, t = a, index(offset)
    if b == 0:
        return base or number(0, width)
    term = t if abs(b) == 1 else f"{abs(b)}*{t}"
    if not base:
        return term if b > 0 else f"-{term}"
    return f"{base} {'+' if b > 0 else '-'} {term}"


def even(v: list[int]) -> bool:
    """The bytes are constant or step by one amount."""
    return len({(b - a) % 256 for a, b in zip(v, v[1:], strict=False)}) < 2


def stride(s: Series) -> Iterator[Fit]:
    v, m = s.values, s.mask + 1
    if len(v) < STRIDE_MIN:
        return
    b = (v[1] - v[0]) % m
    if b > m // 2:
        b -= m
    if s.width == 1 and b and len(set(v)) < STRIDE_MIN:
        return  # (`128*i` is `0 128 0 128`: an alternation, not a run of steps)
    # (no comment: `a + b*i` says all a comment would)
    yield Fit("stride", {"base": v[0], "step": b}, stride_expr(v[0], b, s.width), "")


# ---- product ---------------------------------------------------------------------------------


def product_expr(kind: str, offset: int, part: str) -> str:
    t = index(offset)
    body = f"{t}*{t}" if kind == "square" else f"floor({t}*{t}/4)"
    return {"": body, "lo": f"<{wrap(body)}", "hi": f">{wrap(body)}"}[part]


def product(s: Series) -> Iterator[Fit]:
    if len(s.values) < PRODUCT_MIN:
        return
    parts = ("lo", "hi") if s.width == 1 else ("",)
    for kind, off, say in (
        ("square", 0, "squares, i*i"),
        ("quarter", 0, "quarter squares, floor(i*i/4), for multiplying with a table"),
        ("quarter", -255, "quarter squares of i-255, the difference table of the multiply"),
    ):
        for part in parts:
            which = {"lo": ", low bytes", "hi": ", high bytes", "": ""}[part]
            yield Fit(
                "product",
                {"kind": kind, "offset": off, "part": part or "word"},
                product_expr(kind, off, part),
                f"{say}{which}",
            )


# ---- sine ------------------------------------------------------------------------------------


def sine_expr(c: float, a: float, p: int, period: int, fn: str, rnd: str, offset: int = 0) -> str:
    t = index(p + offset)
    curve = f"{fn}(toRadians({t}*360/{period}))"
    body = f"{decimal(abs(a))}*{curve}" if abs(a) != 1 else curve
    if c == 0:
        inner = body if a > 0 else f"-{body}"
    else:
        inner = f"{decimal(c)} {'+' if a > 0 else '-'} {body}"
    return f"{rnd}({inner})"


def _halves(x: float) -> list[float]:
    h = round(x * 2) / 2
    return [h, h - 0.5, h + 0.5]


def _phase(a: float, p: int, period: int) -> tuple[float, int, str]:
    """Sine at a sample offset as the plainest form: `cos` at a quarter period, a negative
    amplitude at half."""
    p %= period
    if p == 0:
        return a, 0, "sin"
    if 4 * p == period:
        return a, 0, "cos"
    if 2 * p == period:
        return -a, 0, "sin"
    if 4 * p == 3 * period:
        return -a, 0, "cos"
    return a, p, "sin"


def _close(v: list[int], c: float, a: float, p: int, period: int, fn: str, rnd: str) -> bool:
    """The first entries agree in plain Python maths (a cheap filter; the evaluator decides)."""
    f = math.sin if fn == "sin" else math.cos
    r = (lambda x: math.floor(x + 0.5)) if rnd == "round" else math.floor
    misses = 0
    for i in range(PREFIX):
        x = c + a * f(math.radians((i + p) * 360 / period))
        misses += (int(r(x)) & 0xFF) != v[i]
    return misses <= PREFIX_MISSES


def _periods(n: int) -> list[int]:
    """The periods tried for `n` entries: the span as a whole, half, a quarter or two periods,
    and every power of two a table of `n` entries can show a quarter of."""
    out = [n, 2 * n, n // 2, 4 * n]
    out += [1 << k for k in range(3, 13) if n // 4 <= 1 << k <= 4 * n]
    return [p for p in dict.fromkeys(out) if p >= 8]


def sine(s: Series) -> Iterator[Fit]:
    v = s.values
    n = len(v)
    if s.width != 1 or n < SINE_MIN or len(set(v)) < 4:
        return
    cands: list[tuple[tuple[int, ...], str, dict[str, Any]]] = []
    for signed in (False, True):
        vals = [x - 256 if signed and x > 127 else x for x in v]
        for period in _periods(n):
            w = 2 * math.pi / period
            got = _fit_signed(vals, w) if signed else _fit(bytes(v), w)
            if got is None or got[0] < SINE_AMP:
                continue
            amp, ph, centre = got
            p0 = round(ph / w)
            for dp in (0, -1, 1):
                for c in _halves(centre):
                    for a in _halves(amp):
                        if a < SINE_AMP:
                            continue
                        aa, p, fn = _phase(a, p0 + dp, period)
                        for rnd in ("round", "floor"):
                            if not _close(v, c, aa, p, period, fn, rnd):
                                continue
                            # the roundest first: round, whole centre and amplitude, no phase
                            key = (rnd != "round", c % 1 != 0, aa % 1 != 0, p != 0, abs(dp))
                            params: dict[str, Any] = {
                                "centre": c,
                                "amplitude": aa,
                                "phase": p,
                                "period": period,
                                "curve": fn,
                                "rounding": rnd,
                            }
                            cands.append((key, sine_expr(c, aa, p, period, fn, rnd), params))
    seen: set[str] = set()
    for _key, expr, params in sorted(cands, key=lambda x: x[0]):
        if expr in seen:
            continue
        seen.add(expr)
        c, aa = float(params["centre"]), float(params["amplitude"])
        curve = "sine" if params["curve"] == "sin" else "cosine"
        say = f"{curve}: centre {decimal(c)}, amplitude {decimal(abs(aa))}"
        yield Fit("sine", params, expr, f"{say}, period {params['period']} entries")


def _fit_signed(vals: list[int], w: float) -> tuple[float, float, float] | None:
    """`samplers._fit` over signed values (it takes bytes): shift into 0..255 and back."""
    got = _fit(bytes(x + 128 for x in vals), w)
    return None if got is None else (got[0], got[1], got[2] - 128)


# ---- notes -----------------------------------------------------------------------------------

NOTE_NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")


@functools.cache
def note_functions() -> tuple[tuple[Function, dict[str, Any]], ...]:
    """One `.function` per clock and tuning of the KB `note_tunings` table, in its order, with
    the 96 values it gives (from the evaluator)."""
    t = kbdata.table("note_tunings")
    a4 = int(t["a4_index"])
    out = []
    for clock in t["clocks"]:
        for tune in t["tunings"]:
            name = f"noteFreq{clock['name']}{tune['suffix']}"
            body = (
                f"min($ffff, round({tune['hz']} * pow(2, (i - {a4}) / 12) * 16777216 / "
                f"{clock['clock']}))"
            )
            fn = Function(name, ("i",), body)
            table = kickexpr.fill(f"{name}(i)", 96, 2, None, {name: fn})[0]
            info = {
                "machine": clock["machine"],
                "hz": tune["hz"],
                "clock": int(clock["clock"]),
                "a4": a4,
                "values": table,
            }
            out.append((fn, info))
    return tuple(out)


def notes_expr(name: str, offset: int, part: str) -> str:
    call = f"{name}({index(offset).strip('()')})"
    return {"": call, "lo": f"<{call}", "hi": f">{call}"}[part]


def _note(k: int) -> str:
    return f"{NOTE_NAMES[k % 12]}-{k // 12}"


def notes(s: Series) -> Iterator[Fit]:
    v = s.values
    if len(v) < NOTES_MIN:
        return
    head = v[:PREFIX]
    rank = {name: k for k, name in enumerate(s.low_notes)}
    for fn, info in sorted(note_functions(), key=lambda x: rank.get(x[0].name, len(rank))):
        hz, machine, table = int(info["hz"]), str(info["machine"]), info["values"]
        parts = [""] if s.width == 2 else ["lo", "hi"] if fn.name in rank else ["lo"]
        for part in parts:
            col = [x if not part else (x & 0xFF if part == "lo" else x >> 8) for x in table]
            for k in range(0, 97 - len(v)):
                misses = sum(a != b for a, b in zip(col[k : k + PREFIX], head, strict=False))
                if misses > PREFIX_MISSES:
                    continue
                say = {"": "", "lo": ", low bytes", "hi": ", high bytes"}[part]
                yield Fit(
                    "notes",
                    {"machine": machine, "hz": hz, "offset": k, "part": part or "word"},
                    notes_expr(fn.name, k, part),
                    f"{len(v)} note frequencies from {_note(k)}, {machine}, A4 = {hz} Hz{say}",
                    (fn,),
                )
    if s.width == 2 and v[0] > 0:
        yield Fit(
            "notes",
            {"first": v[0], "part": "word"},
            f"round({v[0]} * pow(2, i / 12))",
            f"{len(v)} frequencies a semitone apart from {v[0]}",
        )


# ---- mask ------------------------------------------------------------------------------------

MASKS = (
    ("1 << i", "one-bit masks, bit 0 first"),
    ("$80 >> i", "one-bit masks, bit 7 first"),
    ("$ff ^ (1 << i)", "one-bit masks complemented, bit 0 first"),
    ("$ff ^ ($80 >> i)", "one-bit masks complemented, bit 7 first"),
    ("3 << (2*i)", "two-bit masks, bits 0-1 first"),
    ("$c0 >> (2*i)", "two-bit masks, bits 6-7 first"),
    ("$ff ^ (3 << (2*i))", "two-bit masks complemented, bits 0-1 first"),
    ("$ff ^ ($c0 >> (2*i))", "two-bit masks complemented, bits 6-7 first"),
)


def mask_expr(expr: str, offset: int) -> str:
    return expr.replace("i", index(offset)) if offset else expr


def mask(s: Series) -> Iterator[Fit]:
    n = len(s.values)
    if s.width != 1:
        return
    for k, (expr, say) in enumerate(MASKS):
        need = MASK1_MIN if k < 4 else MASK2_MIN
        if n == need and kickexpr.fill(expr, n)[0] == s.values:
            yield Fit("mask", {"form": expr}, expr, say)


FITTERS: tuple[Callable[[Series], Iterator[Fit]], ...] = (stride, product, sine, notes, mask)


def fit(s: Series) -> Fit | None:
    """The first exact fit in family order; else None (`s.near` then holds the near results)."""
    for family in FITTERS:
        for f in family(s):
            if _try(s, f):
                return f
    return None


def best_near(s: Series) -> Fit | None:
    """The near result with the fewest misses (the earliest family on a tie)."""
    if not s.near:
        return None
    return min(s.near, key=lambda f: (len(f.missed), FAMILIES.index(f.family)))


def expression(
    family: str, params: dict[str, Any], width: int, offset: int, base: str | None
) -> str:
    """The value expression of a stored fit for the entries from `offset` on (a table cut at an
    inner label), with the base named `base` when the record allows it."""
    if family == "stride":
        if base is not None:
            return stride_expr(base, int(params["step"]), width, offset)
        return stride_expr(int(params["base"]), int(params["step"]), width, offset)
    if family == "product":
        part = "" if params["part"] == "word" else str(params["part"])
        return product_expr(str(params["kind"]), int(params["offset"]) + offset, part)
    if family == "sine":
        return sine_expr(
            float(params["centre"]),
            float(params["amplitude"]),
            int(params["phase"]),
            int(params["period"]),
            str(params["curve"]),
            str(params["rounding"]),
            offset,
        )
    if family == "notes":
        if "first" in params:
            return f"round({params['first']} * pow(2, {index(offset)} / 12))"
        name = next(
            f.name
            for f, info in note_functions()
            if info["machine"] == params["machine"] and int(info["hz"]) == int(params["hz"])
        )
        part = "" if params["part"] == "word" else str(params["part"])
        return notes_expr(name, int(params["offset"]) + offset, part)
    if family == "mask":
        return mask_expr(str(params["form"]), offset)
    raise ValueError(f"unknown family {family}")


def functions(family: str, params: dict[str, Any]) -> tuple[Function, ...]:
    if family != "notes" or "first" in params:
        return ()
    return tuple(
        f
        for f, info in note_functions()
        if info["machine"] == params["machine"] and int(info["hz"]) == int(params["hz"])
    )
