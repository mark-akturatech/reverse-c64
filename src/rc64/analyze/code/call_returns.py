"""Where the walk goes on after a call to a routine that does not return (call-returns).

A routine the `routines` pass flags `no_return` ends the path after every `JSR` to it, except
where the code that runs at the target is not that routine:
- the target is written at run time: it lies in a `generated_region`, or its image byte is
  `$00` (`BRK`, whose `RTI` comes back to the target + 2, never after the `JSR`) and a store of
  proven code may reach it. What runs there is not in the input: the return is walked
  (`callee: runtime_written`), `derived` where a proven copy or generator writes the target
  (as for a call to a target not loaded), `inferred` for zeros some store may reach;
- the port at the call maps the BASIC or KERNAL ROM over the target: the ROM call returns.
  Only the ROM mapped: an external call, its return walked as for any ROM call; the ROM or RAM:
  the return is walked at `inferred`.
A `no-return` directive or accepted proposal still ends the path.
"""

from __future__ import annotations

from typing import Any

from rc64.analyze.base import StoreView
from rc64.analyze.state.banking import layers
from rc64.analyze.util import parse_hex
from rc64.cpu import domain_abstract as d
from rc64.load.image import Image

ROMS = frozenset({"basic", "kernal"})


class Written:
    """Call targets written at run time, from the last round's stores."""

    def __init__(self, view: StoreView, img: Image, mask: bytearray, generated: set[int]):
        self.img, self.mask, self.generated = img, mask, generated
        # bytes a proven copy or generator writes (`generated_region`, not a patched opcode)
        self.regions: set[int] = set()
        for g in view.of("generated_region"):
            self.regions.update(range(parse_hex(g.data["start"]), parse_hex(g.data["end"])))
        self.wild = False  # a store of proven code whose reach is every cell
        self.ranges: list[tuple[int, int]] = []
        for x in view.of("xref"):
            if x.data["kind"] not in ("write", "modify") or x.authority == "inferred":
                continue
            if not x.data.get("bounded", True):
                self.wild = True
            else:
                self.ranges += [(parse_hex(lo), parse_hex(hi)) for lo, hi in x.data["ranges"]]

    def zeros(self, t: int) -> bool:
        """`t` holds a `BRK` that a store of proven code may overwrite."""
        if not self.mask[t] or self.img.read(t) != 0:
            return False
        return self.wild or any(lo <= t < hi for lo, hi in self.ranges)

    def __call__(self, t: int) -> bool:
        return t in self.generated or self.zeros(t)


def after_no_return(
    mode: str, port: d.AV, t: int, written: Written
) -> tuple[str, dict[str, Any]] | None:
    """The return edge (authority, extra) after a `JSR t` whose routine is `no_return`, or None
    where the path ends. `mode`: where the walk sends the call from this site (`Walk._target`)."""
    if mode == "external":
        return "derived", {"after_call": True}  # the ROM call, as for any ROM call
    if mode == "maybe" and layers(port, t) & ROMS:
        return "inferred", {"after_call": True}  # the ROM call returns, under one banking
    if mode == "walk" and t in written.regions:
        # written by a proven copy or generator: what runs is code the input does not hold,
        # as for a call to a target not loaded (derived)
        return "derived", {"after_call": True, "callee": "runtime_written"}
    if mode == "walk" and written(t):
        return "inferred", {"after_call": True, "callee": "runtime_written"}
    return None
