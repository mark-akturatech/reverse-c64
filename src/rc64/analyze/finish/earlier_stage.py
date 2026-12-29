"""The `earlier_stage` finish pass: what a stage that ran before the program (a crack, a trainer,
a loader) changed in it and added to it.

`rc64 start` saw the bytes being overwritten and keeps them with the saved machine (its origin's
`changes`); nothing here guesses at a change. `earlier_change` is one changed place: the bytes it
held, the bytes it holds, and in code the instructions both spell. `added_code` is the code that
only a changed instruction leads to: what is reached from the new target, less what the program
reaches with the original bytes in place. It is `inferred`, because code the analysis does not see
being entered (through a table, say) would look the same.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any

from rc64.analyze.base import Pass, RunContext, StoreView
from rc64.analyze.util import hx, image, parse_hex
from rc64.cpu.decode import Instruction, decode
from rc64.store.records import Record

FORMS = {"imm": "#{}", "zpx": "{},x", "zpy": "{},y", "abx": "{},x", "aby": "{},y",
         "ind": "({})", "izx": "({},x)", "izy": "({}),y"}  # fmt: skip


def spelled(ins: Instruction) -> str:
    """An instruction with its operand as a number."""
    if ins.mode == "acc" or ins.operand is None or ins.mode == "imp":
        return ins.mnemonic
    value = ins.branch_target if ins.mode == "rel" else ins.operand
    assert value is not None
    wide = ins.length == 3 or ins.mode == "rel"
    n = f"${value:04X}" if wide else f"${value:02X}"
    return f"{ins.mnemonic} {FORMS.get(ins.mode, '{}').format(n)}"


def _run(read: Callable[[int], int], s: int, e: int) -> list[Instruction] | None:
    """The instructions that fill [s, e) exactly."""
    out = []
    while s < e:
        ins = decode(read, s)
        out.append(ins)
        s += ins.length
    return out if s == e else None


def _next(ins: Instruction) -> list[int]:
    """Where an instruction leads: its target and the instruction after it."""
    to = [t for t in (ins.abs_target, ins.branch_target) if t is not None]
    return to if ins.ends_path else [*to, ins.next]


class EarlierStage(Pass):
    name = "earlier_stage"
    stage = "finish"
    needs = frozenset({"seed_state", "ins", "edge", "entry", "routine", "object"})
    produces = frozenset({"earlier_change", "added_code"})

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        seed = view.get("seed:main")
        origin = (seed.data.get("origin") if seed is not None else None) or {}
        rows = {parse_hex(c["addr"]): c for c in origin.get("changes") or []}
        if not rows:
            return
        self.read = image(view).read
        self.ins = {parse_hex(r.data["addr"]): int(r.data["len"]) for r in view.of("ins")
                    if not r.data.get("stored_at")}  # fmt: skip
        self.cover = {a: s for s, n in self.ins.items() for a in range(s, s + n)}
        places: list[tuple[int, int, list[Instruction] | None]] = []
        for s, e in self._places(sorted(rows)):
            old = {a: int(rows[a]["before"][1:], 16) for a in range(s, e) if a in rows}
            code = s in self.ins

            def before(a: int, old: dict[int, int] = old) -> int:
                return old.get(a, self.read(a))

            was = _run(before, s, e) if code else None
            now = _run(self.read, s, e) if code else None
            data: dict[str, Any] = {
                "start": hx(s), "end": hx(e), "code": code,
                "before": [f"${before(a):02X}" for a in range(s, e)],
                "after": [f"${self.read(a):02X}" for a in range(s, e)],
                "by": sorted({rows[a]["by"] for a in range(s, e) if a in rows}),
                "evidence": "rc64 start ran the earlier stages and saw them overwrite it",
            }  # fmt: skip
            if was is not None:
                data["was"] = [spelled(i) for i in was]
            if now is not None:
                data["now"] = [spelled(i) for i in now]
            ids = ["seed:main", *(f"ins:{hx(a)}" for a in range(s, e) if a in self.ins)]
            yield self.rec("earlier_change", f"earlier_change:{hx(s)}", "derived", data, ids)
            if code:
                places.append((s, e, was))
        yield from self._added(view, places)

    def _places(self, addrs: list[int]) -> list[tuple[int, int]]:
        """Neighbouring changed bytes together, widened to the instructions they lie in."""
        out: list[list[int]] = []
        for a in addrs:
            s = self.cover.get(a, a)
            e = s + self.ins[s] if s in self.ins else a + 1
            if out and s <= out[-1][1] and (out[-1][0] in self.ins) == (s in self.ins):
                out[-1][1] = max(out[-1][1], e)
            else:
                out.append([s, e])
        return [(s, e) for s, e in out]

    def _added(self, view: StoreView, places: list[tuple[int, int, list[Instruction] | None]]
               ) -> Iterable[Record]:  # fmt: skip
        succ: dict[int, list[int]] = {}
        entered: set[int] = set()
        for r in view.of("edge"):
            s, d = parse_hex(r.data["src"]), parse_hex(r.data["dst"])
            succ.setdefault(s, []).append(d)
            entered.add(d)
        roots = {parse_hex(r.data["addr"]) for r in view.of("entry")} | (set(self.ins) - entered)
        new: dict[int, list[int]] = {}  # the target of a changed instruction -> its sites
        plain = dict(succ)
        for s, e, was in places:
            old = {t for i in was or [] for t in _next(i)}
            for a in range(s, e):
                if a not in self.ins:
                    continue
                for t in succ.get(a, []):
                    if t not in old and not s <= t <= e:
                        new.setdefault(t, []).append(a)
                plain[a] = [t for t in succ.get(a, []) if a not in new.get(t, [])]
            plain[s] = [*plain.get(s, []), *old]  # (what the original bytes led to)
        own = self._reach(roots, plain)
        entries = {parse_hex(r.data["entry"]): r.id for r in view.of("routine")}
        for t, sites in sorted(new.items()):
            mine = self._reach({t}, succ) - own if t not in own else set()
            if not mine:
                continue
            spans: list[list[int]] = []
            for a in sorted(mine):
                if spans and spans[-1][1] == a:
                    spans[-1][1] = a + self.ins[a]
                else:
                    spans.append([a, a + self.ins[a]])
            froms = sorted({self._place(places, a) for a in sites})
            data = {
                "entry": hx(t), "via": [hx(a) for a in froms],
                "ranges": [[hx(a), hx(b)] for a, b in spans],
                "routines": sorted(entries[a] for a in mine if a in entries),
                "evidence": "only the changed instructions lead to it",
            }  # fmt: skip
            ids = [f"earlier_change:{hx(a)}" for a in froms]
            yield self.rec("added_code", f"added_code:{hx(t)}", "inferred", data,
                           [*ids, f"ins:{hx(t)}"])  # fmt: skip

    @staticmethod
    def _place(places: list[tuple[int, int, list[Instruction] | None]], a: int) -> int:
        return next(s for s, e, _w in places if s <= a < e)

    def _reach(self, roots: set[int], succ: dict[int, list[int]]) -> set[int]:
        seen: set[int] = set()
        todo = [a for a in roots if a in self.ins]
        while todo:
            a = todo.pop()
            if a not in seen:
                seen.add(a)
                todo += [t for t in succ.get(a, []) if t in self.ins and t not in seen]
        return seen
