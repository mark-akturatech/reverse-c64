"""The abstract value domain: constants, sets of at most 8 values, known-bits masks (tnums),
unknown, and a symbolic form used only while computing routine summaries.

Lattice, from most to least precise: Const < Set (<= 8) < Tnum < Top. A Set join beyond 8 members
becomes the tnum that covers them; a tnum with every bit unknown is Top. A tnum can carry a range
(`lo..hi`, `hi >= 0`): its values are the mask's values inside the range. A counted index keeps
its bound that way (`0..9`), and `base + index` then names ten cells. An operation that
knows nothing of ranges reads the mask alone, which holds every value, so it stays sound.
`Sym(loc, and_, or_, add, unk)` stands for "the value `loc` had at routine entry" transformed
by `((v & and_) | or_) + add` with the bits in `unk` unknown (`unk` only without an offset):
per bit the entry value's bit, a constant, or unknown. It lets a summary say `preserves`,
`transforms +1`, `transforms &$F8|$05` or "the entry value with bits 3-4 unknown" (a register
read back through its read model).

`lift` evaluates the concrete integer function on every combination of members when the product
is at most LIFT_LIMIT, so abstract results contain the concrete ones by construction. Larger or
non-set inputs use the known-bits rules registered for that function, else Top.
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass

from rc64.cpu import alu as s
from rc64.cpu.value import IntFn

MAX_SET = 8
RANGE_SHOWN = 16  # a range of at most this many values prints as its values
RANGE_LIST = 4096  # the widest range whose values are listed
LIFT_LIMIT = 256
LIFT_KEPT = 100_000  # answers `lift` keeps before it starts again


class _Kept:
    """Room for what is worked out once per value (its hash, its bounds); not part of the
    value: never compared, never pickled."""

    __slots__ = ("_all", "_bounds", "_hash")
    _all: frozenset[int] | None
    _bounds: tuple[int, int]
    _hash: int


@dataclass(frozen=True, slots=True)
class AV(_Kept):
    """An abstract value of `width` bits. Kinds: set, tnum, top, sym."""

    width: int
    kind: str
    vals: frozenset[int] = frozenset()
    tv: int = 0  # tnum: known bit values (0 where unknown)
    tm: int = 0  # tnum: unknown bits
    sym: tuple[str, int, int, int, int] | None = None  # (loc, and_, or_, add, unk)
    lo: int = 0  # tnum with a range: the smallest value
    hi: int = -1  # tnum with a range: the largest value (-1: no range)

    def __hash__(self) -> int:
        try:
            return self._hash
        except AttributeError:
            h = hash((self.width, self.kind, self.vals, self.tv, self.tm, self.sym, self.hi))
            object.__setattr__(self, "_hash", h)
            return h

    @property
    def full(self) -> int:
        return (1 << self.width) - 1

    @property
    def is_const(self) -> bool:
        return self.kind == "set" and len(self.vals) == 1

    @property
    def const(self) -> int | None:
        return next(iter(self.vals)) if self.is_const else None

    @property
    def is_top(self) -> bool:
        return self.kind == "top"

    def members(self, limit: int = MAX_SET) -> frozenset[int] | None:
        """Every concrete value, when there are at most `limit` (tnums are enumerated too)."""
        if self.kind == "set":
            return self.vals if len(self.vals) <= limit else None
        if self.hi >= 0:  # (a ranged value has more than MAX_SET members: `ranged`)
            got = self._listed() if limit > MAX_SET else None
            return got if got is not None and len(got) <= limit else None
        if self.kind == "tnum" and bin(self.tm).count("1") <= max(limit - 1, 0).bit_length():
            if (self, limit) not in _FEW:  # (asked again and again of the same value)
                out, sub = {self.tv}, self.tm
                while sub:  # (every subset of the unknown bits)
                    out.add(self.tv | sub)
                    sub = (sub - 1) & self.tm
                _FEW[self, limit] = frozenset(out) if len(out) <= limit else None
            return _FEW[self, limit]
        return None

    def _listed(self) -> frozenset[int] | None:
        """A ranged value's members (None when the range is too wide to list)."""
        if hasattr(self, "_all"):
            return self._all
        keep, tv, wide = ~self.tm & self.full, self.tv, self.hi - self.lo >= RANGE_LIST
        got = None if wide else frozenset(v for v in range(self.lo, self.hi + 1) if v & keep == tv)
        object.__setattr__(self, "_all", got)
        return got

    def bounds(self) -> tuple[int, int]:
        """Smallest and largest possible value (unsigned)."""
        try:
            return self._bounds
        except AttributeError:
            pass
        if self.kind == "set":
            b = min(self.vals), max(self.vals)
        elif self.kind == "tnum":
            b = (self.lo, self.hi) if self.hi >= 0 else (self.tv, self.tv | self.tm)
        else:
            b = 0, self.full
        object.__setattr__(self, "_bounds", b)
        return b

    def contains(self, n: int) -> bool:
        n &= self.full
        if self.kind == "set":
            return n in self.vals
        if self.kind == "tnum":
            return (n & ~self.tm & self.full) == self.tv and (
                self.hi < 0 or self.lo <= n <= self.hi
            )
        return True

    def __str__(self) -> str:
        few = self.members(RANGE_SHOWN) if self.hi >= 0 else None  # a short range: its values
        if self.kind == "set" or few is not None:
            if self.width == 8 and len(self.vals) == 1:
                return _BYTE_TEXT[next(iter(self.vals))]  # (a known byte: most values)
            digits = 1 if self.width == 1 else (2 if self.width <= 8 else 4)
            vs = sorted(few or self.vals)
            if self.width == 1:
                return "/".join(str(v) for v in vs)
            return (
                "{" + ",".join(f"${v:0{digits}X}" for v in vs) + "}"
                if len(vs) > 1
                else f"${vs[0]:0{digits}X}"
            )
        if self.kind == "tnum" and self.tm != self.full:
            return "%" + "".join(
                "x" if self.tm >> i & 1 else str(self.tv >> i & 1)
                for i in reversed(range(self.width))
            )
        if self.kind == "sym" and self.sym:
            loc, a, o, d, u = self.sym
            out = f"<{loc}>"
            if a != self.full or o:
                out += f"&${a:02X}|${o:02X}"
            if d:
                out += f"{'+' if d < 0x80 else '-'}{d if d < 0x80 else 0x100 - d}"
            if u:
                out += f"?${u:02X}"
            return out
        return "?"


_BYTE_TEXT = tuple(f"${v:02X}" for v in range(256))
_FEW: dict[tuple[AV, int], frozenset[int] | None] = {}
_B8 = tuple(AV(8, "set", frozenset({v})) for v in range(256))  # (one object per byte value)


def const(n: int, width: int = 8) -> AV:
    return _B8[n & 255] if width == 8 else AV(width, "set", frozenset({n & ((1 << width) - 1)}))


_TOPS: dict[int, AV] = {}


def top(width: int = 8) -> AV:
    t = _TOPS.get(width)
    if t is None:
        t = _TOPS[width] = AV(width, "top")
    return t  # one shared instance per width (AV is immutable)


def of(values: set[int] | frozenset[int], width: int = 8) -> AV:
    mask = (1 << width) - 1
    if not values:
        raise ValueError("an abstract value needs at least one member")
    if min(values) >= 0 and max(values) <= mask:  # (nothing to wrap: the usual case)
        vs = values if type(values) is frozenset else frozenset(values)
    else:
        vs = frozenset(v & mask for v in values)
    if len(vs) <= MAX_SET:
        return AV(width, "set", vs)
    t = _tnum_of(vs, width)
    return ranged(*as_tnum(t), min(vs), max(vs), width)


def tnum(tv: int, tm: int, width: int = 8) -> AV:
    full = (1 << width) - 1
    tm &= full
    if tm == full:
        return top(width)
    if tm == 0:
        return const(tv, width)
    return AV(width, "tnum", tv=tv & ~tm & full, tm=tm)


def ranged(tv: int, tm: int, lo: int, hi: int, width: int = 8) -> AV:
    """The values of the mask (`tv`, `tm`) that lie in `lo..hi`: a set when there are few, the
    mask alone when the range takes nothing from it."""
    full = (1 << width) - 1
    tm &= full
    tv &= ~tm & full
    lo, hi = max(lo, tv), min(hi, tv | tm)
    if lo > hi:
        return tnum(tv, tm, width)  # (no value: the range is not of this mask; keep the mask)
    vary = (1 << (lo ^ hi).bit_length()) - 1  # the bits that differ somewhere in lo..hi
    if (tv ^ lo) & ~tm & ~vary:
        return tnum(tv, tm, width)
    tm, tv = tm & vary, (tv | (lo & ~vary)) & ~(tm & vary) & full
    if tm != vary and hi - lo < RANGE_LIST:  # some values in the range are not of the mask
        vs = [v for v in range(lo, hi + 1) if v & ~tm & full == tv]
        if not vs:
            return tnum(tv, tm, width)
        if len(vs) <= MAX_SET:
            return AV(width, "set", frozenset(vs))
        lo, hi = vs[0], vs[-1]
    elif hi - lo < MAX_SET:
        return AV(width, "set", frozenset(range(lo, hi + 1)))
    if lo <= tv and hi >= tv | tm or width <= 8 and tm == full and hi - lo >= RANGE_SHOWN:
        return tnum(tv, tm, width)  # (a byte with no known bit prints as unknown: it is)
    return AV(width, "tnum", tv=tv, tm=tm, lo=lo, hi=hi)


def _grown(tv: int, tm: int, a: AV, b: AV, width: int) -> AV:
    """The join of `a` and `b` under the mask (`tv`, `tm`). A range is kept only when it is one
    of theirs: a join never makes a range that grows a step at a time (a loop that counts would
    be visited once per step); the state walk gives a counted register its bound instead."""
    ba, bb = a.bounds(), b.bounds()
    lo, hi = min(ba[0], bb[0]), max(ba[1], bb[1])
    if (lo, hi) == ba or (lo, hi) == bb:
        return ranged(tv, tm, lo, hi, width)
    return tnum(tv, tm, width)


def symbol(loc: str, width: int = 8) -> AV:
    return AV(width, "sym", sym=(loc, (1 << width) - 1, 0, 0, 0))


def partial(loc: str, and_: int, or_: int, unk: int, width: int = 8) -> AV:
    """`loc`'s entry value in the `and_` bits, `or_` constant ones, `unk` unknown, the rest zero;
    a tnum when no bit is the entry value's."""
    full = (1 << width) - 1
    unk &= full
    and_ &= full & ~unk
    or_ &= full & ~unk & ~and_
    if not and_:
        return tnum(or_, unk, width)
    return AV(width, "sym", sym=(loc, and_, or_, 0, unk))


def sym_bits(v: AV) -> tuple[str, int, int, int] | None:
    """(loc, from-entry, ones, unknown) of a symbol without an offset."""
    if v.kind != "sym" or v.sym is None or v.sym[3]:
        return None
    loc, a, o, _d, u = v.sym
    return loc, a, o & ~a, u


def _tnum_of(vals: frozenset[int], width: int) -> AV:
    full = (1 << width) - 1
    ones = full
    zeros = full
    for v in vals:
        ones &= v
        zeros &= ~v & full
    return tnum(ones, full & ~(ones | zeros), width)


def as_tnum(v: AV) -> tuple[int, int]:
    if v.kind == "set":
        t = _tnum_of(v.vals, v.width)
        return (
            (t.tv, t.tm) if t.kind == "tnum" else ((t.const or 0, 0) if t.is_const else (0, v.full))
        )
    if v.kind == "tnum":
        return v.tv, v.tm
    sb = sym_bits(v)
    if sb is not None:  # the constant bits of a symbol are known
        _loc, a, o, u = sb
        unknown = (a | u) & v.full
        return o & ~unknown, unknown
    return 0, v.full


def join(a: AV, b: AV) -> AV:
    if a is b:
        return a
    if a.kind == "top" or b.kind == "top":
        return top(max(a.width, b.width))  # (before the field-by-field comparison: common)
    if a == b:
        return a
    w = max(a.width, b.width)
    if a.kind == "sym" or b.kind == "sym":
        return _join_sym(a, b, w)
    if a.kind == "set" and b.kind == "set":
        both = a.vals | b.vals
        if len(both) == len(a.vals) and a.width == w:
            return a  # (b adds nothing: the same value, and the same object for the next join)
        if len(both) <= MAX_SET:
            return of(both, w)
    av, am = as_tnum(a)
    bv, bm = as_tnum(b)
    m = am | bm | (av ^ bv)
    return _grown(av & ~m, m, a, b, w)


def _join_sym(a: AV, b: AV, w: int) -> AV:
    """Per bit: kept where both take the entry value's bit or agree on a constant, else unknown;
    Top for two locations or an offset."""
    full = (1 << w) - 1
    sa, sb = sym_bits(a), sym_bits(b)
    if a.kind == "sym" and sa is None or b.kind == "sym" and sb is None:
        return top(w)
    if sa is not None and sb is not None:
        if sa[0] != sb[0] or a.width != b.width:
            return top(w)
        loc = sa[0]
        fa, oa, ua = sa[1:]
        fb, ob, ub = sb[1:]
    else:
        s_, other = (a, b) if sa is not None else (b, a)
        loc, fa, oa, ua = sym_bits(s_)  # type: ignore[misc]
        ov, om = as_tnum(other)
        fb, ob, ub = 0, ov & ~om, om
    keep_from = fa & fb
    ones = oa & ob
    zeros = full & ~(fa | oa | ua) & ~(fb | ob | ub)
    unk = full & ~(keep_from | ones | zeros)
    return partial(loc, keep_from, ones, unk, w)


def leq(a: AV, b: AV) -> bool:
    """a is at least as precise as b (every value of a is a value of b)."""
    if a is b or b.kind == "top" or a == b:
        return True
    if a.kind == "sym" or b.kind == "sym":
        sa, sb = sym_bits(a), sym_bits(b)
        if sa is None or a.width != b.width:
            return False  # a concrete value never fits a symbol's entry bits; offsets are exact
        mask = a.full & ~(sb[3] if sb is not None else as_tnum(b)[1])
        if sb is not None:
            return (
                sa[0] == sb[0]
                and (sa[1] ^ sb[1]) & mask == 0
                and (sa[2] ^ sb[2]) & mask == 0
                and sa[3] & mask == 0
            )
        bv, _bm = as_tnum(b)
        varying = sa[1] | sa[3]
        return varying & mask == 0 and (sa[2] ^ bv) & mask == 0
    if a.kind == "top":
        return False
    if b.hi >= 0:  # inside b's range (a's bounds are tight, or the answer is a safe no)
        lo, hi = a.bounds()
        if lo < b.lo or hi > b.hi:
            return False
    if a.kind == "tnum" and b.kind == "tnum" and a.width == b.width:
        # exact for two tnums: a's unknown bits are unknown in b, and its known bits agree
        if (a.tm & ~b.tm) == 0 and (a.tv & ~b.tm) == b.tv:
            return True
        if a.hi < 0:
            return False
    m = a.members(LIFT_LIMIT)
    if m is not None:
        return all(b.contains(x) for x in m)
    av, am = as_tnum(a)
    bv, bm = as_tnum(b)
    return (am & ~bm) == 0 and (av & ~bm) == bv


# ---- known-bits fallbacks for large inputs ------------------------------------------------------


def _t_add(a: AV, b: AV, carry: int, width: int) -> AV:
    av, am = as_tnum(a)
    bv, bm = as_tnum(b)
    full = (1 << (width + 1)) - 1
    sv = av + bv + carry
    sm = am + bm
    sigma = sv + sm
    chi = sigma ^ sv
    mu = (chi | am | bm) & full
    return tnum(sv & ~mu & full, mu, width + 1)


def _bit(v: AV, i: int) -> AV:
    tv, tm = as_tnum(v)
    if tm >> i & 1:
        return top(1)
    return const(tv >> i & 1, 1)


def _nz_of(r: AV) -> tuple[AV, AV]:
    tv, tm = as_tnum(r)
    z = const(0, 1) if tv else top(1)
    return _bit(r, r.width - 1), z


def _fb_logic(op: str):  # type: ignore[no-untyped-def]
    def go(args: tuple[AV, ...], widths: tuple[int, ...]) -> tuple[AV, ...]:
        a, b = args
        av, am = as_tnum(a)
        bv, bm = as_tnum(b)
        w = widths[0]
        if op == "and":
            v = av & bv
            m = (av | am) & (bv | bm) & ~v
        elif op == "or":
            v = av | bv
            m = (am | bm) & ~v
        else:
            m = am | bm
            v = (av ^ bv) & ~m
        return (tnum(v, m, w),)

    return go


def _fb_nz(args: tuple[AV, ...], widths: tuple[int, ...]) -> tuple[AV, ...]:
    return _nz_of(args[0])


def _fb_asl(args: tuple[AV, ...], widths: tuple[int, ...]) -> tuple[AV, ...]:
    v = args[0]
    tv, tm = as_tnum(v)
    return tnum(tv << 1, tm << 1, 8), _bit(v, 7)


def _fb_lsr(args: tuple[AV, ...], widths: tuple[int, ...]) -> tuple[AV, ...]:
    v = args[0]
    tv, tm = as_tnum(v)
    return tnum(tv >> 1, tm >> 1, 8), _bit(v, 0)


def _fb_add(width: int):  # type: ignore[no-untyped-def]
    def go(args: tuple[AV, ...], widths: tuple[int, ...]) -> tuple[AV, ...]:
        a, b = args
        t = _t_add(a, b, 0, width)
        tv, tm = as_tnum(t)
        (la, ha), (lb, hb) = a.bounds(), b.bounds()
        if (ha + hb) >> width:
            # the sum can wrap: its mask, without the carry out of `width`
            return (tnum(tv & ~(1 << width), tm & ~(1 << width), widths[0]),)
        # `base + 0..9`: ten cells; an index with no range of its own: `base` to `base + 255`
        return (ranged(tv, tm, la + lb, ha + hb, widths[0]),)

    return go


def _fb_word(args: tuple[AV, ...], widths: tuple[int, ...]) -> tuple[AV, ...]:
    lo, hi = args
    lv, lm = as_tnum(lo)
    hv, hm = as_tnum(hi)
    return (tnum(lv | hv << 8, lm | hm << 8, 16),)


def _fb_incdec(delta: int):  # type: ignore[no-untyped-def]
    def go(args: tuple[AV, ...], widths: tuple[int, ...]) -> tuple[AV, ...]:
        t = _t_add(args[0], const(delta & 0xFF), 0, 8)
        tv, tm = as_tnum(t)
        lo, hi = args[0].bounds()
        if lo + delta >= 0 and hi + delta <= 0xFF:  # (no wrap: the range moves with the value)
            return (ranged(tv, tm, lo + delta, hi + delta),)
        return (tnum(tv, tm, 8),)

    return go


def _fb_adc(args: tuple[AV, ...], widths: tuple[int, ...]) -> tuple[AV, ...]:
    a, b, c, d = args
    if not (d.is_const and d.const == 0 and c.is_const):
        return tuple(top(w) for w in widths)
    t = _t_add(a, b, c.const or 0, 8)
    tv, tm = as_tnum(t)
    hi = a.bounds()[1] + b.bounds()[1] + (c.const or 0)
    r = tnum(tv, tm, 8)
    if hi <= 0xFF:
        r = ranged(tv, tm, a.bounds()[0] + b.bounds()[0] + (c.const or 0), hi)
    n, z = _nz_of(r)
    return r, n, top(1), z, _bit(t, 8)


FALLBACK = {
    s.f_and: _fb_logic("and"),
    s.f_ora: _fb_logic("or"),
    s.f_eor: _fb_logic("xor"),
    s.f_nz: _fb_nz,
    s.f_asl: _fb_asl,
    s.f_lsr: _fb_lsr,
    s.f_add16: _fb_add(16),
    s.f_add8: _fb_add(8),
    s.f_word: _fb_word,
    s.f_inc: _fb_incdec(1),
    s.f_dec: _fb_incdec(-1),
    s.f_adc: _fb_adc,
}


# ---- symbolic rules (summary mode) -------------------------------------------------------------


def _sym_rule(fn: IntFn, args: tuple[AV, ...]) -> tuple[AV, ...] | None:
    """Exact results for a symbolic input under the operations a summary can express."""
    syms = [a for a in args if a.kind == "sym"]
    if len(syms) != 1 or syms[0].sym is None:
        return None
    v = syms[0]
    assert v.sym is not None
    loc, and_, or_, add, unk = v.sym
    others = [a for a in args if a.kind != "sym"]

    def with_(a2: int, o2: int, d2: int) -> AV:
        return AV(v.width, "sym", sym=(loc, a2, o2, d2 & 0xFF, 0))

    if fn in (s.f_inc, s.f_dec) and len(args) == 1 and not unk:
        return (with_(and_, or_, add + (1 if fn is s.f_inc else -1)),)
    if fn in (s.f_and, s.f_ora) and len(others) == 1 and others[0].is_const and add == 0:
        k = others[0].const or 0
        if unk:
            if fn is s.f_and:
                return (partial(loc, and_ & k, or_ & k, unk & k, v.width),)
            return (partial(loc, and_ & ~k, or_ | k, unk & ~k, v.width),)
        if fn is s.f_and:
            return (with_(and_ & k, or_ & k, 0),)
        return (with_(and_ & ~k & 0xFF, or_ | k, 0),)
    if fn is s.f_adc and args[0].kind == "sym" and all(x.is_const for x in args[1:]):
        b, c, d = (x.const or 0 for x in args[1:])
        if d == 0 and and_ == 0xFF and or_ == 0 and not unk:
            return (with_(and_, or_, add + b + c), top(1), top(1), top(1), top(1))
    return None


# ---- the domain --------------------------------------------------------------------------------


_LIFTED: dict[tuple[IntFn, tuple[AV, ...], tuple[int, ...]], tuple[AV, ...]] = {}


class AbstractDomain:
    def const(self, n: int, width: int = 8) -> AV:
        return const(n, width)

    def lift(self, fn: IntFn, args: tuple[AV, ...], widths: tuple[int, ...]) -> tuple[AV, ...]:
        """`fn` over abstract values. The result depends on nothing but the arguments, and an
        analysis asks the same few questions over and over (the same instruction on the same
        values), so the answers are kept; a function made for one call (a closure) is not."""
        if getattr(fn, "__closure__", fn) is not None:
            return self._lift(fn, args, widths)
        key = (fn, args, widths)
        got = _LIFTED.get(key)
        if got is None:
            if len(_LIFTED) >= LIFT_KEPT:
                _LIFTED.clear()
            got = _LIFTED[key] = self._lift(fn, args, widths)
        return got

    def _lift(self, fn: IntFn, args: tuple[AV, ...], widths: tuple[int, ...]) -> tuple[AV, ...]:
        if any(a.kind == "sym" for a in args):
            r = _sym_rule(fn, args)
            if r is not None:
                return r
            args = tuple(top(a.width) if a.kind == "sym" else a for a in args)
        sets = [a.members(MAX_SET) for a in args]
        if all(m is not None for m in sets):
            total = 1
            for m in sets:
                total *= len(m or ())
            if total <= LIFT_LIMIT:
                outs: list[set[int]] = [set() for _ in widths]
                for combo in itertools.product(*[sorted(m or ()) for m in sets]):
                    for i, r_ in enumerate(fn(*combo)):
                        outs[i].add(r_)
                return tuple(of(o, w) for o, w in zip(outs, widths, strict=True))
        fb = FALLBACK.get(fn)
        if fb is not None:
            return fb(args, widths)  # type: ignore[no-any-return]
        return tuple(top(w) for w in widths)

    def truth(self, flag: AV) -> frozenset[bool]:
        m = flag.members(2)
        if m is None:
            return frozenset({False, True})
        return frozenset(bool(x) for x in m)

    def refine(self, flag: AV, value: bool) -> AV:
        return const(int(value), 1)


ABSTRACT = AbstractDomain()
