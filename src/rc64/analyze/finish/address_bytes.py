"""The `address_bytes` pass: which image bytes hold half of an address.

`address_byte` (at the byte): the `half` (lo, hi) of `target`; `plus` a distance beyond it (a
comparison with the end of what `target` starts; -1 where a jump through the stack wants it);
`basis`:

- `run`: a run used an address made from this byte (`.rc64/origins.json`, `rc64 relocate find`);
- `table`: the entry beside such entries, in the same table (not in a list that mixes addresses
  with other things);
- `pointer`: an immediate stored where a run saw the same page stored as half of an address;
- `loaded`: an entry of a table two instructions side by side load into the halves of a known
  pointer, run or not;
- `code`: the operand of an instruction a run executed in bytes the analysis calls data;
- `dispatch`: an entry of a dispatch table the analysis found.

`imm_link` stays the record of the immediates the analysis links itself; an `address_byte` is
written for its bytes only where it says another target.
"""

from __future__ import annotations

from collections.abc import Iterable
from itertools import pairwise
from typing import Any

from rc64.analyze.base import Pass, RunContext, StoreView
from rc64.analyze.util import hx, image, parse_hex, program_mask
from rc64.relocate import evidence
from rc64.store.records import Record

OUTSIDE = 0x0200  # below: zero page and the stack, which no pointer to the program names
SYSTEM = 0x0800  # below: the system's cells and its screen, which stay where they are


class AddressBytes(Pass):
    name = "address_bytes"
    stage = "finish"
    needs = frozenset({"object", "ins"})
    uses = frozenset({"imm_link", "dispatch_table", "pointer"})
    produces = frozenset({"address_byte"})

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        got = evidence.of(ctx)
        if got is None and evidence.load(ctx.origins) is not None:
            yield self.unknown("origins_input", evidence.NAME, "it was recorded from another input",
                               "run `rc64 relocate find` again", "inferred")  # fmt: skip
        self.img, self.mask = image(view), program_mask(view)
        self.ins = {parse_hex(i.data["addr"]): i.data for i in view.of("ins")}
        # the storage address of an instruction's bytes (relocated code is run elsewhere)
        self.code: dict[int, tuple[int, str, int]] = {}  # byte -> (its instruction, mode, offset)
        for a, d in self.ins.items():
            st = parse_hex(d["stored_at"]) if d.get("stored_at") else a
            for k in range(int(d["len"])):
                self.code[st + k] = (a, str(d["mode"]), k)
        # where the program's indexed instructions start counting: the starts of its tables
        self.bases = {int(d["op"]) for d in self.ins.values() if d["mode"] in ("abx", "aby")}
        self.objects = sorted(
            (parse_hex(o.data["start"]), parse_hex(o.data["end"]) or 0x10000, o)
            for o in view.of("object")
        )
        self.owner: dict[int, int] = {}
        for i, (s, e, _o) in enumerate(self.objects):
            for a in range(s, e):
                self.owner[a] = i
        linked = {
            parse_hex(r.data["site"]) + 1: parse_hex(r.data["target"]) for r in view.of("imm_link")
        }
        self.out: dict[int, dict[str, Any]] = {}
        pairs = [
            (parse_hex(p["lo"]) if p["lo"] else -1, parse_hex(p["hi"]), parse_hex(p["target"]),
             p["sites"], int(bool(p.get("pushed"))))
            for p in (got["pairs"] if got else [])
        ]  # fmt: skip
        for lo, hi, target, sites, less in pairs:
            self._pair(lo, hi, target, "run", sites, less)
        mixed = self._mixed(pairs)
        for lo, hi, _target, sites, less in pairs:
            if lo >= 0 and lo not in self.code and hi not in self.code and lo not in mixed:
                pages = [
                    self.img.read(h) for at, h, _t, by, _l in pairs
                    if h - at == hi - lo and set(by) & set(sites)
                ]  # fmt: skip
                self._table(lo, hi, sites, less, (min(pages), max(pages)))
        for disp in view.of("dispatch_table"):
            step = 2 if disp.data.get("words") else 1
            lo, hi = parse_hex(disp.data["lo"]), parse_hex(disp.data["hi"])
            for k in range(0, int(disp.data["count"]) * step, step):
                target = self._word(lo + k, hi + k)
                less = int(bool(disp.data.get("rts")))
                if target + less in self.ins:
                    self._pair(lo + k, hi + k, target, "dispatch", [disp.data["site"]], less)
        self._into_pointers({(parse_hex(p.data["lo"]), parse_hex(p.data["hi"]))
                             for p in view.of("pointer")})  # fmt: skip
        for e in got["ends"] if got else []:
            at = parse_hex(e["at"])
            if self._holds(at):
                self.out.setdefault(at, {"half": "hi", "target": e["target"], "plus": e["plus"],
                                         "basis": "run", "sites": [hx(at - 1)]})  # fmt: skip
        self._shared(pairs)
        self._same_cell()
        self._in_data(evidence.cells(got["ran"]) if got else set())
        for at, data in sorted(self.out.items()):
            if linked.get(at) != parse_hex(data["target"]) or data.get("plus"):
                yield self.rec(
                    "address_byte", f"address_byte:{hx(at)}", "inferred", {"at": hx(at), **data}
                )

    # ---- address bytes ----------------------------------------------------------------------

    def _word(self, lo: int, hi: int) -> int:
        return self.img.read(lo & 0xFFFF) | self.img.read(hi & 0xFFFF) << 8

    def _holds(self, at: int) -> bool:
        """The byte is data or an immediate; an absolute operand is written as a label anyway."""
        if not 0 <= at < 0x10000 or not self.mask[at]:
            return False
        c = self.code.get(at)
        return c is None or (c[1] == "imm" and c[2] == 1)

    def _pair(
        self, lo: int, hi: int, target: int, basis: str, sites: list[str], less: int = 0
    ) -> None:
        """`less`: the bytes hold the address less one, as a jump through the stack wants it."""
        target += less
        if target < OUTSIDE or 0xD000 <= target < 0xE000 or not self.mask[target]:
            # (outside the program; colour RAM or a chip, not the RAM under them)
            return
        for at, half in ((lo, "lo"), (hi, "hi")):
            if self._holds(at):
                old = self.out.get(at)
                if old is None:
                    self.out[at] = {
                        "half": half,
                        "target": hx(target),
                        "basis": basis,
                        "sites": list(sites),
                        **({"plus": -1} if less else {}),
                    }
                elif old["target"] == hx(target) and basis == "run":
                    old["sites"] = sorted({*old["sites"], *sites})

    def _mixed(self, pairs: list[tuple[int, int, int, list[str], int]]) -> set[int]:
        """The low halves of words in a list of other things (`1`, an address, letters, colors),
        read by the same instructions: they lie an odd distance apart, or three or more of them
        and never two side by side. What is beside such a word is no address."""
        rows: dict[tuple[int | None, tuple[str, ...]], set[int]] = {}
        for lo, hi, _target, sites, _less in pairs:
            if hi - lo == 1 and lo not in self.code and hi not in self.code:
                rows.setdefault((self.owner.get(lo), tuple(sites)), set()).add(lo)
        out: set[int] = set()
        for row in rows.values():
            apart = [b - a for a, b in pairwise(sorted(row))]
            if any(d % 2 for d in apart) or len(row) > 2 and min(apart) > 2:
                out |= row
        return out

    def _shared(self, pairs: list[tuple[int, int, int, list[str], int]]) -> None:
        """A page several low bytes share (`lda #>screen` for every row): it is the page of the
        object they point into, not of the row the run happened to use most."""
        lows: dict[int, set[int]] = {}
        for lo, hi, _target, _sites, _less in pairs:
            lows.setdefault(hi, set()).add(lo)
        for hi, los in lows.items():
            d = self.out.get(hi)
            i = self.owner.get(parse_hex(d["target"])) if d is not None else None
            if d is None or i is None or len(los) < 2 or d.get("plus"):
                continue
            start = self.objects[i][0]
            if start >> 8 == parse_hex(d["target"]) >> 8:
                d["target"] = hx(start)

    def _same_cell(self) -> None:
        """An immediate no run reached that puts into a pointer's high half the very page a run
        proved to be an address there (`lda #>buffer / sta ptr+1` on the way back to the start)."""
        known: dict[tuple[int, int], dict[str, Any]] = {}
        for at, d in self.out.items():
            cell = self._stored(at) if d["half"] == "hi" and not d.get("plus") else None
            if cell is not None and d["basis"] == "run":
                known[cell, self.img.read(at)] = d
        for a, d in self.ins.items():
            if known and d["mode"] == "imm":
                at = (parse_hex(d["stored_at"]) if d.get("stored_at") else a) + 1
                cell = self._stored(at) if at not in self.out else None
                like = known.get((cell, self.img.read(at))) if cell is not None else None
                if like is not None:
                    self.out[at] = {**like, "basis": "pointer", "sites": [hx(a)]}

    def _into_pointers(self, pointers: set[tuple[int, int]]) -> None:
        """`lda table,y / sta ptr,y / lda table+1,y / sta ptr+1,y`: the table holds addresses. Not
        a table the program writes: what an image has there is one moment's values."""
        written = {int(d["op"]) for d in self.ins.values()
                   if str(d["mn"])[:2] == "st" and d["op"] is not None}  # fmt: skip
        for a, d in sorted(self.ins.items()):
            row = [d]
            while len(row) < 4 and (nxt := self.ins.get(a + sum(int(r["len"]) for r in row))):
                row.append(nxt)
            if len(row) < 4 or [r["mn"] for r in row] != ["lda", "sta", "lda", "sta"]:
                continue
            lo, hi = row[0], row[2]
            if lo["mode"] not in ("abx", "aby") or hi["mode"] != lo["mode"]:
                continue
            cells = (row[1]["op"], row[3]["op"])
            at, up = int(lo["op"]), int(hi["op"])
            if cells not in pointers or at == up or {at, up} & written or at in self.out:
                continue
            if self._kind(self._word(at, up)) is not None:
                self._pair(at, up, self._word(at, up), "loaded", [hx(a)])
                page = self._word(at, up) >> 8
                self._table(at, up, [hx(a)], 0, (page, page), "loaded")

    def _in_data(self, ran: set[int]) -> None:
        """The operands of instructions a run executed in bytes the analysis calls data: the source
        writes those as bytes, so their addresses need labels like any other."""
        for a, d in self.ins.items():
            if int(d["len"]) != 3 or a not in ran or self._class(a) == "code":
                continue
            st, op = parse_hex(d["stored_at"]) if d.get("stored_at") else a, int(d["op"])
            if op < OUTSIDE or 0xD000 <= op < 0xE000 or not self.mask[op]:
                continue
            for at, half in ((st + 1, "lo"), (st + 2, "hi")):
                self.out[at] = {"half": half, "target": hx(op), "basis": "code", "sites": [hx(a)]}

    def _stored(self, at: int) -> int | None:
        """The cell the next instruction stores the immediate at `at` in."""
        c = self.code.get(at)
        if c is None or c[1] != "imm":
            return None
        load, store = self.ins[c[0]], self.ins.get(c[0] + 2)
        if store is None or store["mode"] not in ("zp", "abs"):
            return None
        pair = {"lda": "sta", "ldx": "stx", "ldy": "sty"}.get(str(load["mn"]))
        return int(store["op"]) if store["mn"] == pair else None

    def _table(
        self, lo: int, hi: int, sites: list[str], less: int, pages: tuple[int, int],
        basis: str = "table",
    ) -> None:  # fmt: skip
        """The entries beside a used one: two columns, or words, while each gives an address in the
        kind of thing the used entry points at. Bytes nobody has explained belong to the table
        too when their address is in the `pages` the used entries point into. The table starts where
        a load of the low halves and one of the high halves start counting, and ends where an
        instruction starts counting that has no such partner: another table. Where no run says how
        long it is (`loaded`), it also ends at the first thing it points at. It ends at an
        address below $0800, which small numbers look like and which cannot move, unless the used
        entry has one."""
        apart = hi - lo
        step = 2 if abs(apart) == 1 else 1
        paired = {b for b in self.bases if b + apart in self.bases}
        first = max((b for b in paired if b <= lo and (lo - b) % step == 0), default=-1)
        others = self.bases - paired - {b + apart for b in paired}
        kind = self._kind(self._word(lo, hi) + less)

        def entry(a: int, b: int) -> bool:
            t = self._word(a, b) + less
            there, here = ([self.owner.get(x) for x in p] for p in ((a, b), (lo, hi)))
            # (words lie in turn: where each half has an object of its own, the next word is in one)
            if there == here or (step == 2 and set(there) <= set(here)):
                return self._kind(t) == kind
            loose = all(x not in self.code and self._class(x) == "unknown" for x in (a, b))
            return (
                loose
                and pages[0] <= t >> 8 <= pages[1]
                and (self._kind(t) == kind or self._class(t) == "unknown")
            )

        loaded, seen = basis == "loaded", {self._word(lo, hi)}
        low = not loaded and self._word(lo, hi) < SYSTEM
        for way in (step, -step):
            a, b = lo + way, hi + way
            while (
                (step == 2 or abs(a - lo) < abs(apart))
                and a >= first
                and not (way > 0 and others & {a, b})
                and a not in self.out
                and b not in self.out
                and entry(a, b)
                and not (loaded and seen & {a, b})
                and (self._word(a, b) >= SYSTEM or low)
            ):
                seen.add(self._word(a, b))
                self._pair(a, b, self._word(a, b), basis, sites, less)
                a, b = a + way, b + way

    def _class(self, a: int) -> str | None:
        i = self.owner.get(a)
        return str(self.objects[i][2].data["class"]) if i is not None else None

    def _kind(self, t: int) -> str | None:
        """What an address points at: an instruction, a data object, or nothing."""
        if t in self.ins:
            return "code"
        i = self.owner.get(t)
        if i is None or t < OUTSIDE or t in self.code:
            return None
        return "data" if self.objects[i][2].data["class"] != "code" else None
