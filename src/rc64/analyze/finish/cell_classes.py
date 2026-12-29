"""The `cell_classes` pass: which side of the program touches each variable cell.

An instruction runs in interrupt context when an interrupt handler root reaches its block, and on
the main line when a main-line root does (`sides`, irq-sides: both is possible). A cell
is `mainline`, `irq` or `shared` by the routines whose instructions access it with a
single-address operand. A shared cell written
on one side and read on the other is how the two talk (a tick counter, a flag); it is named as
such, not flagged.
"""

from __future__ import annotations

from collections.abc import Iterable

from rc64.analyze.base import Pass, RunContext, StoreView
from rc64.analyze.state.sides import MAINLINE, ins_sides
from rc64.analyze.util import hx, parse_hex
from rc64.store.records import Record


class CellClasses(Pass):
    name = "cell_classes"
    stage = "finish"
    needs = frozenset({"object", "routine", "xref"})
    uses = frozenset(
        {"handler_root", "block", "irq_handler", "ins", "edge", "vector_value", "dispatch_table",
         "trace_transfer"}
    )  # fmt: skip
    produces = frozenset({"cell_class"})

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        side_of = {
            a: {MAINLINE if n == MAINLINE else "irq" for n in names}
            for a, names in ins_sides(view).items()
        }
        touch: dict[int, dict[str, set[str]]] = {}
        for x in view.of("xref"):
            if x.data["mode"] not in ("abs", "zp") or x.data["mn"] in ("jmp", "jsr"):
                continue
            cell = parse_hex(x.data["base"])
            if 0xD000 <= cell < 0xE000:
                continue  # I/O registers are roles, not variables
            for side in side_of.get(parse_hex(x.data["site"]), set()):
                t = touch.setdefault(cell, {})
                t.setdefault(
                    f"{side}_{'write' if x.data['kind'] != 'read' else 'read'}", set()
                ).add(x.data["site"])
        for cell, t in sorted(touch.items()):
            sides = {k.split("_")[0] for k in t}
            cls = "shared" if len(sides) == 2 else next(iter(sides))
            data = {"cell": hx(cell), "class": cls, **{k: sorted(v) for k, v in sorted(t.items())}}
            if cls == "shared":
                talks = ("irq_write" in t and "mainline_read" in t) or (
                    "mainline_write" in t and "irq_read" in t
                )
                data["note"] = (
                    "interrupt and mainline talk through it" if talks else "both sides use it"
                )
            yield self.rec("cell_class", f"cell_class:{hx(cell)}", "derived", data)
