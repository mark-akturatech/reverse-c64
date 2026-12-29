"""Every value a chip register can hold: what the seed leaves there and what the program stores
or copies into it. Used where a single-valued register gives a parameter (a preview colour)."""

from __future__ import annotations

from collections.abc import Iterable

from rc64.analyze import hwfields as hw
from rc64.analyze.base import StoreView
from rc64.analyze.util import image, parse_hex


def held(view: StoreView, regs: Iterable[int]) -> dict[int, list[hw.Pair]]:
    """Register -> the (known bits, unknown mask) values it is given. An empty list means the
    program never sets it and the seed does not hold it."""
    want = set(regs)
    out: dict[int, list[hw.Pair]] = {r: [] for r in want}
    seed = (view.artifact("seed") or {}).get("cells", {})
    for r in want:
        v = seed.get(f"${r:04X}")
        if v is not None:
            out[r].append((int(v) & 0xFF, 0))
    for _site, lst in sorted((view.artifact("stores") or {}).items()):
        for addr, v, _post in lst:
            m = addr.members(16)
            if m is None:
                continue
            for a in {x & 0xFFFF for x in m} & want:
                out[a].extend(hw.pairs(v))
    img = image(view)
    for c in view.of("copy"):
        d0, d1 = parse_hex(c.data["dst"]), parse_hex(c.data["dst_end"])
        src = parse_hex(c.data["src"])
        for r in want:
            if d0 <= r < d1 and img.loaded(src + r - d0):
                out[r].append((img.read(src + r - d0), 0))
    return {r: sorted(set(ps)) for r, ps in out.items()}


def single(pairs: list[hw.Pair], mask: int = 0xFF) -> int | None:
    """The one value the masked bits take, None when there are several, none or an unknown."""
    vals = {v & mask for v, m in pairs if not m & mask}
    if len(vals) != 1 or any(m & mask for _v, m in pairs):
        return None
    return vals.pop()
