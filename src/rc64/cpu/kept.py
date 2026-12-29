"""The D and I flags in a routine's summary: a flag the routine may leave alone.

A summary run enters with D and I as symbols (`ENTRY`), so its exits can say "as the caller had
it". Where paths meet, the plain join of a symbol and a constant is unknown; here it is a third
kind of value, "the entry value or that constant" (`_OR`). A routine that sets D on one path and
leaves it on another then still tells a caller whose D is that constant what it returns with.
Anything else that meets (two constants and the entry value, a pulled status byte) is unknown.
"""

from __future__ import annotations

from rc64.cpu import domain_abstract as d
from rc64.cpu.domain_abstract import AV

ENTRY = {"d": d.symbol("flag d", 1), "i": d.symbol("flag i", 1)}
_OR = {f: tuple(d.symbol(f"flag {f} or {c}", 1) for c in (0, 1)) for f in ENTRY}
_PARTS: dict[AV, tuple[str | None, int]] = {d.const(0, 1): (None, 1), d.const(1, 1): (None, 2)}
for _f in ENTRY:
    _PARTS.update({ENTRY[_f]: (_f, 0), _OR[_f][0]: (_f, 1), _OR[_f][1]: (_f, 2)})

# The status byte a `PHP` pushes while D or I is one of these values: a value of its own, one per
# pair, so the `PLP` that pulls it gives both back. It stays on the stack (`held`, `AMachine.pull`).
_VALUES = {f: (d.top(1), d.const(0, 1), d.const(1, 1), ENTRY[f], *_OR[f]) for f in ENTRY}
_PUSHED = {
    (dv, iv): d.symbol(f"status {a}{b}")
    for a, dv in enumerate(_VALUES["d"])
    for b, iv in enumerate(_VALUES["i"])
}
_HELD = {v: key for key, v in _PUSHED.items()}


def pushed(flags: dict[str, AV]) -> AV | None:
    """The status byte for `flags`, when D or I is a symbol (else the plain byte does)."""
    dv, iv = flags["d"], flags["i"]
    if dv.kind != "sym" and iv.kind != "sym":
        return None
    return _PUSHED[dv if dv in _VALUES["d"] else d.top(1), iv if iv in _VALUES["i"] else d.top(1)]


def held(v: AV) -> tuple[AV, AV] | None:
    """The D and I a pushed status byte holds; None for any other value."""
    return _HELD.get(v) if v.kind == "sym" else None


def join(a: AV, b: AV) -> AV:
    if a is b:
        return a
    if a.kind != "sym" and b.kind != "sym":
        return d.join(a, b)
    pa, pb = _PARTS.get(a), _PARTS.get(b)
    if pa is None or pb is None or (pa[0] and pb[0] and pa[0] != pb[0]):
        return d.top(1)
    f, consts = pa[0] or pb[0], pa[1] | pb[1]
    assert f is not None  # (one of the two is a symbol)
    return ENTRY[f] if not consts else d.top(1) if consts == 3 else _OR[f][consts - 1]


def leq(a: AV, b: AV) -> bool:
    if a.kind != "sym" and b.kind != "sym":
        return d.leq(a, b)
    if b.kind == "top" or a == b:
        return True
    pa, pb = _PARTS.get(a), _PARTS.get(b)
    if pa is None or pb is None:
        return False
    return pa[0] in (None, pb[0]) and not pa[1] & ~pb[1]


def join_flags(sf: dict[str, AV], of: dict[str, AV]) -> dict[str, AV]:
    """Two states' flags joined: D and I by `join` where either is a symbol."""
    out = {f: v if v is of[f] else d.join(v, of[f]) for f, v in sf.items()}
    for f in ENTRY:
        if sf[f].kind == "sym" or of[f].kind == "sym":
            out[f] = join(sf[f], of[f])
    return out


def after(v: AV, caller: AV) -> AV:
    """A summary's flag `v` for a caller that had `caller`."""
    p = _PARTS.get(v)
    if p is None:
        return d.top(1)
    if p[0] is None:
        return v
    return caller if not p[1] else join(caller, d.const(p[1] - 1, 1))
