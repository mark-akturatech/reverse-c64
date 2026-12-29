"""Routine shapes for the `idioms` pass: players, decrunchers and library routines.

Each is an `idiom_match` that names the rules that fired and cites the instructions (or the
signature) behind them. They are hints for naming and for the stream walker, never proof, so
all are `inferred`.
"""

from __future__ import annotations

from typing import Any

from rc64.analyze.base import StoreView
from rc64.analyze.util import hx, parse_hex
from rc64.store.records import Record

VOICES = ((0xD400, 0xD407), (0xD407, 0xD40E), (0xD40E, 0xD415))
Match = tuple[str, dict[str, Any], list[str]]  # id, data, supports


RLE_MAX = 120  # instructions: a run-length unpacker is a small routine


class Shapes:
    def __init__(self, view: StoreView, dec: Any, blocks: dict[int, Record]) -> None:
        self.view = view
        self.dec = dec
        self.blocks = blocks
        self.routines = {parse_hex(r.data["entry"]): r for r in view.of("routine")}
        self.xrefs = {parse_hex(x.data["site"]): x for x in view.of("xref")}
        self.pointers = {parse_hex(p.data["lo"]): p for p in view.of("pointer")}

    def _ins(self, entry: int) -> list[int]:
        r = self.routines[entry]
        out: list[int] = []
        for b in [*r.data["blocks"], *r.data.get("shared", [])]:
            blk = self.blocks.get(parse_hex(b))
            if blk is not None:
                out += [parse_hex(a) for a in blk.data["ins"]]
        return out

    def _callees(self, entry: int) -> list[int]:
        seen: list[int] = []
        todo = [entry]
        while todo:
            e = todo.pop()
            if e in seen or e not in self.routines:
                continue
            seen.append(e)
            d = self.routines[e].data
            todo += [parse_hex(c) for c in [*d.get("calls", []), *d.get("tail_calls", [])]]
        return sorted(seen)

    # ---- player ------------------------------------------------------------------------------

    def _voices(self, entry: int) -> dict[int, list[int]]:
        """Voice group -> the store sites of this routine (not its callees) that reach it."""
        out: dict[int, list[int]] = {}
        for a in self._ins(entry):
            x = self.xrefs.get(a)
            if x is None or x.data["kind"] not in ("write", "modify"):
                continue
            spans = [(parse_hex(lo), parse_hex(hi)) for lo, hi in x.data["ranges"]]
            if not spans and x.data.get("pointer_cells"):
                p = self.pointers.get(parse_hex(x.data["pointer_cells"][0]))
                idx = x.data.get("index_value")
                if p is not None and p.data.get("values_known"):
                    # one cell when the index is a constant, else every cell an index reaches
                    one = not idx or idx.startswith("$")
                    y, n = (parse_hex(idx) if idx else 0, 1) if one else (0, 256)
                    spans = [(parse_hex(v) + y, parse_hex(v) + y + n) for v in p.data["values"]]
            for n, (lo, hi) in enumerate(VOICES):
                if any(s < hi and e > lo for s, e in spans):
                    out.setdefault(n, []).append(a)
        return out

    def players(self) -> dict[int, tuple[list[str], list[int]]]:
        own = {e: self._voices(e) for e in self.routines}
        full: dict[int, dict[int, list[int]]] = {}
        for e in self.routines:
            got: dict[int, list[int]] = {}
            for c in self._callees(e):
                for n, sites in own[c].items():
                    got.setdefault(n, []).extend(sites)
            full[e] = got
        out: dict[int, tuple[list[str], list[int]]] = {}
        for e, got in sorted(full.items()):
            if len(got) < 3:
                continue
            # the routine that brings the three voices together, not each of its callers
            if any(len(full[c]) == 3 for c in self._callees(e) if c != e):
                continue
            sites = sorted({s for v in got.values() for s in v})
            if len(sites) < 3:  # one indexed store over the whole chip is a clear loop
                continue
            walk = any(self.dec.at(s).mode not in ("abs", "zp") for s in sites)
            rule = "stores into all three SID voice groups in one call"
            out[e] = ([rule + (" (indexed or indirect walk)" if walk else "")], sites)
        return out

    # ---- decruncher --------------------------------------------------------------------------

    def decrunchers(self) -> dict[int, tuple[list[str], list[int], dict[str, str]]]:
        """Routine -> (rules, sites, the source and destination pointer cells). Two shapes: an
        LZ unpacker (a copy from behind the write pointer) and a run-length unpacker (a byte
        read through the source pointer becomes a count, and the routine writes through
        another pointer)."""
        out: dict[int, tuple[list[str], list[int], dict[str, str]]] = {}
        for e in sorted(self.routines):
            seq = self._ins(e)
            reads: dict[int, int] = {}
            writes: dict[int, int] = {}
            counts: dict[int, int] = {}  # source pointer -> the read whose byte is a count
            for a in seq:
                ins = self.dec.at(a)
                if ins.mode != "izy":
                    continue
                p = int(ins.operand or 0)
                if ins.mnemonic == "lda":
                    reads.setdefault(p, a)
                    nxt = self.dec.at(a + 2) if a + 2 in seq else None
                    if nxt is not None and nxt.mnemonic in ("tax", "tay"):
                        counts.setdefault(p, a)
                elif ins.mnemonic == "sta":
                    writes.setdefault(p, a)
            if not reads or not writes:
                continue
            behind = self._behind(seq, set(writes))
            for dst, wsite in sorted(writes.items()):
                back = [p for p in reads if behind.get(p) == dst]
                src = [p for p in reads if p not in back and p not in writes]
                if back and src:
                    out[e] = (
                        [
                            f"reads through the pointer at {hx(src[0])}",
                            f"writes through the pointer at {hx(dst)}",
                            f"copies from behind the write pointer through {hx(back[0])}",
                        ],
                        sorted({reads[src[0]], wsite, reads[back[0]]}),
                        {"source": hx(src[0]), "dest": hx(dst)},
                    )
                    break
            if e in out:
                continue
            for p, rsite in sorted(counts.items()):
                dsts = sorted(d for d in writes if d != p)
                if p in writes or not dsts or len(seq) > RLE_MAX:
                    continue
                out[e] = (
                    [
                        f"reads through the pointer at {hx(p)}",
                        f"writes through the pointer at {hx(dsts[0])}",
                        "a byte read from the source is a run count",
                    ],
                    sorted({rsite, writes[dsts[0]]}),
                    {"source": hx(p), "dest": hx(dsts[0])},
                )
                break
        return out

    def _behind(self, seq: list[int], dsts: set[int]) -> dict[int, int]:
        """Pointer cell -> the write pointer it is computed from by a subtraction."""
        out: dict[int, int] = {}
        held: int | None = None
        sub = False
        for a in seq:
            ins = self.dec.at(a)
            mn, op = ins.mnemonic, int(ins.operand or 0)
            if mn == "lda":
                held, sub = (op if ins.mode == "zp" and op in dsts else None), False
            elif mn == "sbc":
                sub = True
            elif mn == "sta" and ins.mode == "zp" and held is not None and sub and op != held:
                out[op] = held
            elif mn in ("jsr", "jmp", "rts", "pla", "txa", "tya"):
                held = None
        return out

    # ---- all ---------------------------------------------------------------------------------

    def matches(self) -> list[Match]:
        found: dict[tuple[str, int], tuple[dict[str, Any], list[str]]] = {}

        def add(family: str, e: int, rules: list[str], supports: list[str], **more: Any) -> None:
            data, sup = found.setdefault(
                (family, e), ({"family": family, "routine": f"r:{hx(e)}", "rules": []}, [])
            )
            data["rules"] += rules
            data.update(more)
            sup += [s for s in supports if s not in sup]

        for e, (rules, sites) in self.players().items():
            add("player", e, rules, [f"ins:{hx(s)}" for s in sites])
        for e, (rules, sites, cells) in self.decrunchers().items():
            add("decruncher", e, rules, [f"ins:{hx(s)}" for s in sites], **cells)
        for m in self.view.of("signature_match"):
            family = m.data["family"] if m.data["family"] in ("player", "decruncher") else "library"
            for role, addr in sorted(m.data.get("entries", {}).items()):
                e = parse_hex(addr)
                if e in self.routines:
                    add(
                        family,
                        e,
                        [f"signature {m.data['name']} has its {role} entry here"],
                        [m.id],
                        name=m.data["name"],
                        entry=role,
                    )
        return [
            (f"idiom_match:{family}:{hx(e)}", data, sup)
            for (family, e), (data, sup) in sorted(found.items())
        ]
