"""The `ram_windows` pass: RAM under a ROM or I/O that the program can see.

`region_map` classes bytes under the seed state only, so a snapshot taken before the program
banks BASIC out (Archon: `LDA $01 / AND #$FE / STA $01` in its init) would keep its own code at
$A000-$BFFF out of the partition. Here every reachable banking (the seed and every `state_port`
value) is checked: RAM at $A000-$BFFF is visible when LORAM or HIRAM is clear, at $E000-$FFFF
when HIRAM is clear, at $D000-$DFFF when both are clear. A window is `derived` from the state
records that open it. A port whose banking bits are unknown opens every window one of its
patterns can see, `inferred`: the bytes there can be program, and the walk's `maybe` rule keeps
the code it finds there inferred.
"""

from __future__ import annotations

from collections.abc import Iterable

from rc64.analyze.base import Pass, RunContext, StoreView
from rc64.analyze.state.banking import layer, seed_port
from rc64.analyze.util import hx, image
from rc64.store.records import Record

# the areas a ROM or I/O can cover; the RAM beneath is visible when the PLA table says "ram"
WINDOWS = ((0xA000, 0xC000, "basic"), (0xD000, 0xE000, "io"), (0xE000, 0x10000, "kernal"))


def visible(port: int, start: int) -> bool:
    return layer(port & 7, start) == "ram"


def port_values(text: str) -> list[int] | None:
    """The values of a printed abstract port value, or None when it is not a small set. A known-bits
    value (`%xx11x101`) counts when its banking bits 0-2 are all known."""
    if text.startswith("$"):
        return [int(text[1:], 16)]
    if text.startswith("{"):
        return [int(x.strip().lstrip("$"), 16) for x in text.strip("{}").split(",") if x.strip()]
    if text.startswith("%") and len(text) == 9 and "x" not in text[-3:]:
        return [int(text[-3:], 2)]  # bits 2-0; visibility reads only those
    return None


def maybe_values(text: str) -> list[int]:
    """Every banking pattern (bits 2-0) of a printed port value `port_values` does not resolve."""
    if text.startswith("%") and len(text) == 9:
        bits = text[-3:]
        return [
            p
            for p in range(8)
            if all(c == "x" or int(c) == (p >> (2 - i)) & 1 for i, c in enumerate(bits))
        ]
    return list(range(8))


class RamWindows(Pass):
    name = "ram_windows"
    needs = frozenset({"state_port", "seed_state", "region_class"})
    produces = frozenset({"ram_window"})

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        img = image(view)
        if img.format != "vsf":
            return
        seed = view.artifact("seed") or {}
        opened: dict[tuple[int, int, str], list[str]] = {}
        sources = [(seed_port(seed.get("cells", {})), "seed:main")]
        maybe: dict[int, str] = {}
        for r in view.of("state_port"):
            if r.authority == "inferred":
                continue  # junk decoded from data must not open a window
            got = port_values(r.data["port"])
            for v in got or []:
                sources.append((v, r.id))
            for v in maybe_values(r.data["port"]) if got is None else []:
                maybe.setdefault(v, r.id)
        for s, e, name in WINDOWS:
            for v, rid in sources:
                if visible(v, s):
                    opened.setdefault((s, e, name), []).append(rid)
        for s, e, name in WINDOWS:
            if (s, e, name) not in opened:
                why = sorted({rid for v, rid in maybe.items() if visible(v, s)})
                if why:
                    yield self.rec(
                        "ram_window",
                        f"ram_window:{hx(s)}",
                        "inferred",
                        {
                            "start": hx(s),
                            "end": hx(e),
                            "under": name,
                            "states": len(why),
                            "first": why[0],
                            "port_unknown": True,
                        },
                        why[:8],
                    )
        for (s, e, name), why in sorted(opened.items()):
            yield self.rec(
                "ram_window",
                f"ram_window:{hx(s)}",
                "derived",
                {
                    "start": hx(s),
                    "end": hx(e),
                    "under": name,
                    "states": len(why),
                    "first": sorted(why)[0],
                },
                sorted(why)[:8],
            )
