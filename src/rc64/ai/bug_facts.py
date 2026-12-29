"""What the bug signals read from the facts: an address's routine, object,
block and state, the values a cell can hold, whether a routine ran. Facts only, no model."""

from __future__ import annotations

import re
from bisect import bisect_right
from functools import cached_property
from typing import Any

from rc64.analyze.util import hx, parse_hex
from rc64.facts import Facts
from rc64.store.records import Record

VALUE = re.compile(r"^\$([0-9A-F]{2})$")
SETS_C = {"clc", "sec", "adc", "sbc", "cmp", "cpx", "cpy", "asl", "lsr", "rol", "ror", "plp"}
SETS_NZ = {
    "lda", "ldx", "ldy", "adc", "sbc", "and", "ora", "eor", "inc", "dec", "inx", "dex", "iny",
    "dey", "tax", "tay", "txa", "tya", "tsx", "pla", "plp", "cmp", "cpx", "cpy", "bit", "asl",
    "lsr", "rol", "ror",
}  # fmt: skip


def values(text: Any) -> set[int] | None:
    """The values a state entry allows (`$05`, `{$01,$02}`), or None when it is not known."""
    s = str(text)
    parts = s[1:-1].split(",") if s.startswith("{") and s.endswith("}") else [s]
    got = [VALUE.match(p.strip()) for p in parts]
    return {int(m.group(1), 16) for m in got if m} if all(got) else None


class Known:
    def __init__(self, facts: Facts) -> None:
        self.facts = facts
        self.by = facts.by_id()
        self.ins = facts.ins()

    @cached_property
    def _spans(self) -> dict[str, list[tuple[int, int, str]]]:
        """Routine ranges and objects as sorted (start, end, id)."""
        r = [(parse_hex(a), parse_hex(b), x.id) for x in self.facts.of("routine")
             for a, b in x.data.get("ranges") or []]  # fmt: skip
        o = [(parse_hex(x.data["start"]), parse_hex(x.data["end"]), x.id)
             for x in self.facts.of("object")]  # fmt: skip
        return {"routine": sorted(r), "object": sorted(o)}

    @cached_property
    def _starts(self) -> dict[str, list[int]]:
        return {k: [s[0] for s in v] for k, v in self._spans.items()}

    def _at(self, what: str, a: int) -> str | None:
        """The innermost span holding `a`."""
        spans = self._spans[what]
        for i in range(bisect_right(self._starts[what], a) - 1, -1, -1):
            if spans[i][1] > a:
                return spans[i][2]
            if a - spans[i][0] > 0x1000:
                break
        return None

    def routine(self, a: int) -> str | None:
        return self._at("routine", a)

    def object(self, a: int) -> Record | None:
        got = self._at("object", a)
        return self.by[got] if got else None

    @cached_property
    def blocks(self) -> dict[int, dict[str, Any]]:
        """Instruction address -> its block."""
        return {parse_hex(i): b.data for b in self.facts.of("block") for i in b.data["ins"]}

    @cached_property
    def preds(self) -> dict[int, list[int]]:
        out: dict[int, list[int]] = {}
        for b in self.facts.of("block"):
            for to, _how in b.data.get("succ") or []:
                out.setdefault(parse_hex(to), []).append(parse_hex(b.data["start"]))
        return out

    def state(self, site: int, what: str) -> Any:
        rec = self.by.get(f"state:{hx(site)}")
        return rec.data["state"].get(what) if rec is not None else None

    def profile(self, cell: str) -> dict[str, Any]:
        rec = self.by.get(f"cell_profile:{cell}")
        return rec.data if rec is not None else {}

    @cached_property
    def seed(self) -> dict[int, int]:
        """What memory outside the program holds when it starts, as far as it is known."""
        recs = self.facts.of("seed_state")
        d = recs[0].data if recs else {}
        got = {**(d.get("cells") or {}), **((d.get("boot") or {}).get("cells") or {})}
        return {parse_hex(k): int(v) for k, v in got.items()}

    def first_value(self, cell: int) -> int | None:
        """The byte in `cell` before the program writes it."""
        if self.facts.image.loaded(cell):
            return int(self.facts.image.byte(cell))
        return self.seed.get(cell)

    def stored(self, cell: str) -> tuple[set[int], bool]:
        """(the constants stored in the cell, whether a store of an unknown value exists)."""
        p = self.profile(cell)
        got = {int(str(v)[1:], 16) for v in p.get("stores") or {} if VALUE.match(str(v))}
        return got, bool(p.get("unknown_stores"))

    def context(self, rid: str) -> dict[str, Any]:
        rec = self.by.get(f"routine_context:{rid}")
        return rec.data if rec is not None else {}

    @cached_property
    def dead(self) -> list[tuple[int, int]]:
        out = []
        for r in self.facts.of("dead_code_class"):
            isl = self.by.get(str(r.data.get("island")))
            if isl is not None and "start" in isl.data:
                out.append((parse_hex(isl.data["start"]), parse_hex(isl.data["end"])))
        return out

    def ran(self, rid: str) -> bool:
        rec = self.by.get(f"run_profile:{rid}")
        return rec is not None and any(s.get("ran") for s in rec.data["scripts"].values())

    def reach(self, rid: str, site: int) -> str:
        if any(a <= site < b for a, b in self.dead):
            return "dead"
        return "ran" if self.ran(rid) else "static"

    def after(self, site: int, n: int = 6) -> list[tuple[int, dict[str, Any]]]:
        """The next instructions of the site's block and the blocks it falls into."""
        out: list[tuple[int, dict[str, Any]]] = []
        a = site + int(self.ins[site]["len"])
        while len(out) < n and a in self.ins:
            i = self.ins[a]
            out.append((a, i))
            if i["mn"] in ("jmp", "rts", "rti", "jsr", "brk"):
                break
            a += int(i["len"])
        return out

    def carry_from(self, site: int) -> dict[int | None, str]:
        """Where the carry at `site` comes from: setting instruction (None: the routine's entry)
        -> its mnemonic (`entry`, `jsr`), over every path back inside the routine."""
        out: dict[int | None, str] = {}
        rid = self.routine(site)
        entry = parse_hex(rid[2:]) if rid else -1
        todo, seen = [(site, False)], set()
        while todo:
            a, whole = todo.pop()
            blk = self.blocks.get(a)
            if blk is None:
                continue
            sites = [parse_hex(i) for i in blk["ins"]]
            for i in reversed(sites if whole else [x for x in sites if x < a]):
                mn = self.ins[i]["mn"] if i in self.ins else ""
                if mn in SETS_C or mn == "jsr":
                    out[i] = mn
                    break
            else:
                start = sites[0]
                if start == entry or not self.preds.get(start):
                    out[None] = "entry"
                for p in self.preds.get(start, []):
                    if p not in seen:
                        seen.add(p)
                        todo.append((parse_hex(self.blocks[p]["ins"][-1]), True))
        return out
