"""Table samplers: byte series whose values follow a rule a program computes with.

Each sampler says whether the bytes at a position are one of five well-known tables, how far
the table runs and the parameters that fit it. They are guesses about values (every candidate
is `inferred`), but exact ones: a table is named only when every entry satisfies the rule.

- bit_masks: the eight single-bit masks in either order, their complements, or the four
  two-bit multicolour masks;
- row_table: `base + stride * i` exactly, as one byte column (the low bytes wrap), as a low
  column followed by its high column (or the reverse), or as words;
- sine: one byte per step of `centre + amplitude * sin(2 pi i / period + phase)`, rounded;
- freq_table: SID frequencies a semitone apart (each entry `2 ** (1/12)` times the last), as a
  low and a high column or as words;
- quarter_squares: `i * i / 4`, the low or the high byte, for the multiply-by-table trick.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Iterator
from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any

MASKS = {
    (1, 2, 4, 8, 16, 32, 64, 128): "rising",
    (128, 64, 32, 16, 8, 4, 2, 1): "falling",
    (254, 253, 251, 247, 239, 223, 191, 127): "rising, complemented",
    (127, 191, 223, 239, 247, 251, 253, 254): "falling, complemented",
    (3, 12, 48, 192): "two-bit, rising",
    (192, 48, 12, 3): "two-bit, falling",
    (252, 243, 207, 63): "two-bit, rising, complemented",
    (63, 207, 243, 252): "two-bit, falling, complemented",
}
ROW_MIN = 8  # entries of a row table
SINE_MIN = 32
SINE_AMP = 8
# a rounded or truncated sine is within half a step of the curve fitted to it
SINE_ERR = 0.6
NOTES_MIN = 12  # one octave
SEMITONE = 2 ** (1 / 12)
SQUARES_MIN = 32
RISE = 16  # the most a high byte steps between entries of a rising word column
STRIDE_MAX = 0x400


@dataclass
class Hit:
    kind: str
    start: int
    end: int
    score: int
    rules: list[str]
    params: dict[str, Any] = field(default_factory=dict)


Fit = tuple[int, dict[str, Any]]


class Bytes:
    """A run of bytes with what the samplers ask of every position, worked out once: how far
    an arithmetic series (modulo 256), a run of equal bytes and a slowly rising run (the high
    bytes of a rising word column) go from there."""

    def __init__(self, data: bytes) -> None:
        self.data = data
        n = len(data)
        self.arith = [1] * (n + 1)
        self.equal = [1] * (n + 1)
        self.rising = [1] * (n + 1)
        self.arith[n] = self.equal[n] = self.rising[n] = 0
        for i in range(n - 2, -1, -1):
            d = data[i + 1] - data[i]
            if d == 0:
                self.equal[i] = self.equal[i + 1] + 1
            elif i + 2 < n and (data[i + 2] - data[i + 1] - d) % 256 == 0:
                self.arith[i] = self.arith[i + 1] + 1
            else:
                self.arith[i] = 2
            if 0 <= d <= RISE:
                self.rising[i] = self.rising[i + 1] + 1

    def words(self, a: int, n: int, lo: int, hi: int) -> list[int]:
        """`n` words from a low column at `lo` and a high column at `hi` (offsets from `a`)."""
        d = self.data
        return [d[a + lo + i] | d[a + hi + i] << 8 for i in range(n)]

    def pairs(self, a: int, limit: int) -> list[int]:
        d = self.data
        return [d[i] | d[i + 1] << 8 for i in range(a, min(len(d) - 1, a + 2 * limit), 2)]


def bit_masks(b: Bytes, a: int) -> Fit | None:
    for seq, order in MASKS.items():
        if b.data[a] == seq[0] and tuple(b.data[a : a + len(seq)]) == seq:
            return len(seq), {"order": order, "bits": 1 if len(seq) == 8 else 2}
    return None


def _arith(vals: list[int]) -> int:
    """How many leading values step by one constant amount."""
    if len(vals) < 2:
        return 0
    step = vals[1] - vals[0]
    n = 2
    while n < len(vals) and vals[n] - vals[n - 1] == step:
        n += 1
    return n


def _row(vals: list[int], form: str) -> dict[str, Any] | None:
    if _arith(vals) != len(vals) or not 2 <= vals[1] - vals[0] <= STRIDE_MAX:
        return None
    return {"base": vals[0], "stride": vals[1] - vals[0], "count": len(vals), "form": form}


def row_table(b: Bytes, a: int) -> Fit | None:
    """The longest of: two byte columns, words, one byte column. A lone column must step by
    more than one (a count is not a row table) and pass 127 (rows of something)."""
    left = len(b.data) - a
    best: Fit | None = None
    # low column first: it is arithmetic modulo 256, and the high column behind it rises
    for k in range(min(b.arith[a], left // 2, 256), ROW_MIN - 1, -1):
        # (one series running through both columns is a count, not two columns)
        if b.rising[a + k] >= k and b.arith[a] < 2 * k:
            p = _row(b.words(a, k, 0, k), "lo_hi")
            if p:
                best = (2 * k, p)
                break
    # high column first: it rises (and is not one value), the low column follows
    if best is None and b.rising[a] >= ROW_MIN:
        for k in range(min(b.rising[a], left // 2, 256), max(b.equal[a], ROW_MIN - 1), -1):
            if b.arith[a + k] >= k and b.arith[a] < 2 * k:
                p = _row(b.words(a, k, k, 0), "hi_lo")
                if p:
                    best = (2 * k, p)
                    break
    d = b.data
    if (
        left >= 2 * ROW_MIN
        and 2 <= (d[a + 2] | d[a + 3] << 8) - (d[a] | d[a + 1] << 8) <= STRIDE_MAX
    ):
        words = b.pairs(a, 256)
        w = _arith(words)
        if w >= ROW_MIN and b.arith[a] < 2 * w and (best is None or 2 * w > best[0]):
            best = (2 * w, _row(words[:w], "words") or {})
    n = b.arith[a]
    step = (d[a + 1] - d[a]) % 256 if left > 1 else 0
    if best is None and n >= ROW_MIN and 2 <= step <= 128 and step * (n - 1) > 127:
        best = (n, {"base": d[a], "stride": step, "count": n, "form": "bytes"})
    return best


def _smooth(d: bytes, a: int) -> bool:
    """The first 16 bytes step like a sampled curve: small steps that change slowly."""
    last = d[a + 1] - d[a]
    if abs(last) > 26:
        return False
    for i in range(a + 1, a + SINE_MIN - 1):
        step = d[i + 1] - d[i]
        if abs(step) > 26 or abs(step - last) > 6:
            return False
        last = step
    return True


def sine(b: Bytes, a: int) -> Fit | None:
    """A rounded sine: 256, 128, 64, 32 or 16 bytes that one curve fits within a step of
    rounding, covering a whole period, half, a quarter or two periods."""
    d = b.data
    if len(d) - a < SINE_MIN or b.equal[a] >= 4 or not _smooth(d, a):
        return None
    for n in (256, 128, 64, 32):
        if len(d) - a < n or b.arith[a] >= n // 2:  # (a ramp is not a curve)
            continue
        xs = d[a : a + n]
        if (max(xs) - min(xs)) / 2 < SINE_AMP:
            continue
        for period in (n, 2 * n, 4 * n, n // 2):
            # part of a period needs more samples: a short slow rise fits many curves
            if period < 32 or (period > n and n < 64):
                continue
            w = 2 * math.pi / period
            got = _fit(xs, w)
            if got is None:
                continue
            amp, phase, centre = got
            if amp < SINE_AMP or amp > 128:
                continue
            err = max(abs(x - (centre + amp * math.sin(w * i + phase))) for i, x in enumerate(xs))
            if err <= SINE_ERR:
                return n, {
                    "period": period,
                    "amplitude": round(amp, 1),
                    "centre": round(centre, 1),
                    "phase": round(phase % (2 * math.pi), 3),
                }
    return None


def _fit(xs: bytes, w: float) -> tuple[float, float, float] | None:
    """Least squares of `centre + p sin(w i) + q cos(w i)` over `xs`, as (amplitude, phase,
    centre): the normal equations of the three unknowns, solved by Cramer's rule."""
    n = len(xs)
    ss = [math.sin(w * i) for i in range(n)]
    cs = [math.cos(w * i) for i in range(n)]
    m = [
        [sum(v * v for v in ss), sum(a * b for a, b in zip(ss, cs, strict=True)), sum(ss)],
        [0.0, sum(v * v for v in cs), sum(cs)],
        [0.0, 0.0, float(n)],
    ]
    m[1][0], m[2][0], m[2][1] = m[0][1], m[0][2], m[1][2]
    y = [
        sum(v * x for v, x in zip(ss, xs, strict=True)),
        sum(v * x for v, x in zip(cs, xs, strict=True)),
        float(sum(xs)),
    ]

    def det(t: list[list[float]]) -> float:
        return (
            t[0][0] * (t[1][1] * t[2][2] - t[1][2] * t[2][1])
            - t[0][1] * (t[1][0] * t[2][2] - t[1][2] * t[2][0])
            + t[0][2] * (t[1][0] * t[2][1] - t[1][1] * t[2][0])
        )

    base = det(m)
    if abs(base) < 1e-6:
        return None
    sol = []
    for k in range(3):
        t = [r[:] for r in m]
        for i in range(3):
            t[i][k] = y[i]
        sol.append(det(t) / base)
    p, q, centre = sol
    return math.hypot(p, q), math.atan2(q, p), centre


def _semitones(vals: list[int]) -> int:
    """How many leading values each follow the last by a semitone (within rounding)."""
    if not vals or vals[0] < 16:
        return 0
    n = 1
    while n < len(vals):
        want = vals[n - 1] * SEMITONE
        if abs(vals[n] - want) > max(1.5, want * 0.004):
            break
        n += 1
    return n


def freq_table(b: Bytes, a: int) -> Fit | None:
    left = len(b.data) - a
    top = min(left // 2, 128)
    # the high column of a semitone series rises slowly and doubles every 12 entries
    for lo, hi, form in ((0, 1, "lo_hi"), (1, 0, "hi_lo")):
        if form == "hi_lo" and b.rising[a] < NOTES_MIN:
            continue
        for k in range(top, NOTES_MIN - 1, -1):
            h = a + k * hi
            if b.rising[h] < k or b.equal[h] >= k:
                continue
            if _semitones(b.words(a, 3, lo * k, hi * k)) == 3:
                vals = b.words(a, k, lo * k, hi * k)
                if _semitones(vals) == k:
                    return 2 * k, {"notes": k, "first": vals[0], "form": form}
    if left >= 2 * NOTES_MIN and _semitones(b.pairs(a, 3)) == 3:
        words = b.pairs(a, 128)
        w = _semitones(words)
        if w >= NOTES_MIN:
            return 2 * w, {"notes": w, "first": words[0], "form": "words"}
    return None


def quarter_squares(b: Bytes, a: int) -> Fit | None:
    """`(i + k) ** 2 // 4` for `k` 0 (the sum table) or -255 (the difference table), one byte
    of it. The high byte of the sum table starts with 32 zeros, so it needs a longer match."""
    d = b.data
    left = len(d) - a
    for k in (0, -255):
        for part, shift in (("low", 0), ("high", 8)):
            need = SQUARES_MIN if (shift == 0 or k) else 4 * SQUARES_MIN
            if left < need or d[a + need - 1] != ((need - 1 + k) ** 2 // 4 >> shift) & 0xFF:
                continue
            n = 0
            while n < left and d[a + n] == ((n + k) ** 2 // 4 >> shift) & 0xFF:
                n += 1
            if n >= need:
                return n, {"byte": part, "offset": k, "count": n}
    return None


SAMPLERS: tuple[tuple[str, Callable[[Bytes, int], Fit | None], int], ...] = (
    ("bit_masks", bit_masks, 30),
    ("quarter_squares", quarter_squares, 40),
    ("freq_table", freq_table, 40),
    ("row_table", row_table, 30),
    ("sine", sine, 30),
)


def describe(kind: str, p: dict[str, Any]) -> str:
    """The fitted parameters as the comment a layout row carries."""
    if kind == "bit_masks":
        return f"bit masks, {p['order']}"
    if kind == "row_table":
        return f"${p['base']:04X} + {p['stride']} * i, {p['count']} rows ({p['form']})"
    if kind == "sine":
        return (
            f"sine: centre {p['centre']}, amplitude {p['amplitude']}, period {p['period']}, "
            f"phase {p['phase']}"
        )
    if kind == "freq_table":
        return f"{p['notes']} semitones from ${p['first']:04X} ({p['form']})"
    return f"(i{p['offset'] or ''})^2 / 4, {p['byte']} byte, {p['count']} entries"


def at(b: Bytes, a: int = 0) -> Hit | None:
    """The first sampler that fits the bytes from `a`."""
    if len(b.data) - a < 4 or b.equal[a] > 4 * SQUARES_MIN:
        return None
    for kind, fn, score in SAMPLERS:
        got = fn(b, a)
        if got is not None:
            n, params = got
            return Hit(kind, a, a + n, score, [describe(kind, params)], params)
    return None


def whole(data: bytes) -> Hit | None:
    """The sampler that fits all of `data` (a table whose extent is already known)."""
    b = Bytes(data)
    for kind, fn, score in SAMPLERS:
        got = fn(b, 0) if len(data) >= 4 else None
        if got is not None and got[0] == len(data):
            return Hit(kind, 0, len(data), score, [describe(kind, got[1])], got[1])
    return None


_SCANS: dict[bytes, tuple[Hit, ...]] = {}  # the tables of each run of bytes `scan` was given


def scan(data: bytes) -> Iterator[Hit]:
    """Every table in a free run, left to right, without overlap. Most free runs are the same
    bytes round after round, and the answer depends on nothing else: it is kept."""
    hits = _SCANS.get(data)
    if hits is None:
        if len(_SCANS) >= 1024:
            _SCANS.clear()
        hits = _SCANS[data] = tuple(_scan(data))
    for h in hits:
        yield deepcopy(h)  # (a caller owns its hit: the kept one is never handed out)


def _scan(data: bytes) -> Iterator[Hit]:
    b = Bytes(data)
    a = 0
    while a < len(data) - 3:
        hit = at(b, a)
        if hit is None:
            a += 1
            continue
        yield hit
        a = hit.end
