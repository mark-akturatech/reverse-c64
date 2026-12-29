"""The `islands` pass: code that no walk reaches, scored from the bytes the evidence leaves open.

Open bytes are those no proven instruction, pinned range, BASIC chain or derived data extent
claims. Decodes start at likely boundaries: the start of each open run, after a decoded `RTS`,
`RTI` or `JMP`, and at pointer and linked-immediate targets. Each decode runs straight on to a
terminator. The rules are recorded as they fire, with these weights (the old repo's table,
kept as the starting point):

for:     instructions (2 each, at most 20), reaches a terminator (10), calls or jumps into proven
         code (15 each, at most 30), a branch that lands inside the decode (5), falls into proven
         code (10), referenced from code (40), uses cells proven code uses (8 each, at most 24),
         writes the same hardware registers as proven code (5), zero-page use (3), a load followed
         by a store (5);
against: each undocumented opcode (10); three undocumented in a row end the decode; more than
         40% undocumented rejects it.
hard:    a JAM, a branch or jump into the middle of a proven instruction, bytes running into a
         proven instruction other than at its start, a pinned range, or a start where the
         banking at the program start shows ROM or I/O.

An accepted island (score at least `ACCEPT`) is `inferred`, is never an entry, and renders as
code under a `[?]` banner. Bytes matching a ROM image at the same address are classed
`rom_copy` instead.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from rc64.analyze.base import Pass, RunContext, StoreView
from rc64.analyze.state import banking
from rc64.analyze.state.banking import layers
from rc64.analyze.util import decoder, hx, parse_hex, program_mask, runs
from rc64.cpu import domain_abstract as d
from rc64.cpu.decode import Instruction
from rc64.store.records import Record

ACCEPT = 30
MIN_INS = 3
TERMINATORS = {"rts", "rti", "jmp"}
HW = range(0xD000, 0xE000)


@dataclass
class Decode:
    start: int
    end: int = 0
    ins: list[Instruction] = field(default_factory=list)
    score: int = 0
    rules: list[str] = field(default_factory=list)
    shared: list[int] = field(default_factory=list)
    calls: list[int] = field(default_factory=list)
    reject: str | None = None


class Islands(Pass):
    name = "islands"
    needs = frozenset({"ins", "block", "xref"})
    uses = frozenset(
        {"accessor", "copy", "pinned", "basic_program", "pointer", "imm_link", "rom_copy"}
    )
    produces = frozenset({"island"})

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        self.dec = decoder(view)
        mask = program_mask(view)
        seed = view.artifact("seed") or {}
        port = d.const(banking.seed_port(seed.get("cells", {})))
        self.proven_start: set[int] = set()
        self.proven_byte: set[int] = set()
        for r in view.of("ins"):
            if r.authority == "inferred":
                continue
            a = parse_hex(r.data.get("stored_at") or r.data["addr"])
            self.proven_start.add(a)
            self.proven_byte.update(range(a, a + int(r.data["len"])))
        self.entries = {parse_hex(r.data["entry"]) for r in view.of("routine")}
        closed = set(self.proven_byte)
        for p in view.of("pinned"):
            if "start" in p.data:
                closed.update(range(parse_hex(p.data["start"]), parse_hex(p.data["end"])))
        for t, s_key, e_key in (
            ("basic_program", "start", "end"),
            ("copy", "src", "src_end"),
            ("accessor", "start", "end"),
        ):
            for r in view.of(t):
                if r.authority == "inferred":
                    continue
                closed.update(range(parse_hex(r.data[s_key]), parse_hex(r.data[e_key])))
        self.open = [a for a in range(0x10000) if mask[a] and a not in closed]
        open_set = set(self.open)
        # cells and hardware registers the proven program uses
        self.cells: dict[int, int] = {}
        self.hw_written: set[int] = set()
        for x in view.of("xref"):
            if x.authority == "inferred" or x.data["mode"] in ("rel", "imm"):
                continue
            if x.data["mn"] in ("jmp", "jsr"):
                continue
            base = parse_hex(x.data["base"])
            if base in self.proven_byte:
                continue
            self.cells[base] = self.cells.get(base, 0) + 1
            if base in HW and x.data["kind"] == "write":
                self.hw_written.add(base)
        self.referenced: set[int] = set()
        for p in view.of("pointer"):
            self.referenced.update(parse_hex(v) for v in p.data.get("values", []))
        for link in view.of("imm_link"):
            self.referenced.add(parse_hex(link.data["target"]))
        for x in view.of("xref"):
            if x.data["mn"] in ("jmp", "jsr"):
                self.referenced.add(parse_hex(x.data["base"]))
        rom_ranges = [
            (parse_hex(r.data["start"]), parse_hex(r.data["end"]))
            for r in view.of("rom_copy")
            if "start" in r.data
        ]
        cands: list[Decode] = []
        turned: list[dict[str, Any]] = []
        for s, e in runs(self.open):
            starts = {s} | {t for t in self.referenced if s <= t < e}
            tried: set[int] = set()
            work = sorted(starts)
            while work:
                a = work.pop(0)
                if a in tried or a >= e:
                    continue
                tried.add(a)
                if "ram" not in layers(port, a) or layers(port, a) != {"ram"}:
                    turned.append({"start": a, "end": a + 1, "why": "ROM or I/O at the start"})
                    continue
                dc = self._decode(a, e, open_set)
                if dc.reject is None and dc.end > a:
                    self._score(dc)
                    cands.append(dc)
                    if dc.end < e:
                        work.append(dc.end)
                        work.sort()
                else:
                    last = dc.ins[-1].addr + dc.ins[-1].length if dc.ins else a + 1
                    turned.append({"start": a, "end": max(last, a + 1), "why": dc.reject or ""})
                    if a + 1 < e and a == s:
                        work.append(a + 1)
        chosen: list[Decode] = []
        used: set[int] = set()
        for dc in sorted(cands, key=lambda c: (-c.score, c.start)):
            if dc.score < ACCEPT or len(dc.ins) < MIN_INS:
                why = (
                    f"score {dc.score} below {ACCEPT}"
                    if dc.score < ACCEPT
                    else f"{len(dc.ins)} instructions, fewer than {MIN_INS}"
                )
                turned.append({"start": dc.start, "end": dc.end, "why": why, "score": dc.score})
                continue
            span = set(range(dc.start, dc.end))
            if span & used:
                turned.append(
                    {
                        "start": dc.start,
                        "end": dc.end,
                        "why": "overlaps a better island",
                        "score": dc.score,
                    }
                )
                continue
            used |= span
            chosen.append(dc)
        # what was turned down, for the provenance step (never read by a pass)
        ctx.notes[self.name] = {"rejected": turned, "threshold": ACCEPT}
        for dc in sorted(chosen, key=lambda c: c.start):
            kind = (
                "rom_copy"
                if any(lo <= dc.start and dc.end <= hi for lo, hi in rom_ranges)
                else "code"
            )
            data: dict[str, Any] = {
                "start": hx(dc.start),
                "end": hx(dc.end),
                "score": dc.score,
                "rules": dc.rules,
                "kind": kind,
                "instructions": len(dc.ins),
                "shared_cells": [hx(c) for c in dc.shared],
                "calls": [hx(c) for c in dc.calls],
                "referenced": dc.start in self.referenced,
            }
            yield self.rec("island", f"island:{hx(dc.start)}", "inferred", data)

    # ---- one decode ---------------------------------------------------------------------------

    def _decode(self, a: int, e: int, open_set: set[int]) -> Decode:
        dc = Decode(a)
        undoc_run = undoc = 0
        pos = a
        while pos < e:
            ins = self.dec.at(pos)
            if ins.info.jam:
                dc.reject = "jam"
                return dc
            if not ins.info.documented:
                undoc += 1
                undoc_run += 1
                if undoc_run >= 3:
                    dc.ins = dc.ins[: len(dc.ins) - 2]
                    break
            else:
                undoc_run = 0
            nxt = pos + ins.length
            # bytes beyond the open run: only a clean fall into a proven instruction is allowed
            for b in range(pos, nxt):
                if b not in open_set:
                    if b in self.proven_start and b > pos:
                        break
                    dc.reject = "overlaps proven bytes"
                    return dc
            t = ins.branch_target if ins.info.is_branch else None
            if ins.mnemonic in ("jmp", "jsr") and ins.mode == "abs":
                t = ins.operand
            if t is not None and t in self.proven_byte and t not in self.proven_start:
                dc.reject = f"transfer into the middle of a proven instruction at {hx(t)}"
                return dc
            dc.ins.append(ins)
            pos = nxt
            if ins.mnemonic in TERMINATORS or ins.mnemonic == "brk":
                dc.rules.append(f"terminator {ins.mnemonic}")
                break
            if pos in self.proven_start:
                dc.rules.append("falls into proven code")
                break
        if not dc.ins:
            dc.reject = "nothing decodes"
            return dc
        if undoc > 0.4 * len(dc.ins):
            dc.reject = "more than 40% undocumented opcodes"
            return dc
        dc.end = dc.ins[-1].addr + dc.ins[-1].length
        return dc

    def _score(self, dc: Decode) -> None:
        n = len(dc.ins)
        score = min(2 * n, 20)
        rules = [f"{n} instructions"]
        if any(r.startswith("terminator") for r in dc.rules) and dc.ins[-1].mnemonic != "brk":
            score += 10
        if "falls into proven code" in dc.rules:
            score += 10
        calls = 0
        shared: set[int] = set()
        hw = zp = loadstore = 0
        undoc = 0
        prev: Instruction | None = None
        for ins in dc.ins:
            if not ins.info.documented:
                undoc += 1
            t = ins.branch_target if ins.info.is_branch else None
            inside = t is not None and dc.start <= t < dc.ins[-1].addr + dc.ins[-1].length
            if inside and "branch inside" not in rules:
                rules.append("branch inside")
                score += 5
            if (
                ins.mnemonic in ("jsr", "jmp")
                and ins.mode == "abs"
                and ins.operand is not None
                and (ins.operand in self.entries or ins.operand in self.proven_start)
            ):
                calls += 1
                dc.calls.append(ins.operand)
            if ins.info.access and ins.operand is not None and ins.mnemonic not in ("jmp", "jsr"):
                op = ins.operand
                if op in self.cells:
                    shared.add(op)
                if op in self.hw_written and ins.info.access == "write":
                    hw += 1
                if ins.mode in ("zp", "zpx", "zpy", "izx", "izy"):
                    zp += 1
            if (
                prev is not None
                and prev.mnemonic in ("lda", "ldx", "ldy")
                and ins.mnemonic in ("sta", "stx", "sty")
            ):
                loadstore += 1
            prev = ins
        if calls:
            score += min(15 * calls, 30)
            rules.append(f"calls proven code x{calls}")
        if shared:
            score += min(8 * len(shared), 24)
            rules.append(f"shared cells x{len(shared)}")
            dc.shared = sorted(shared)
        if hw:
            score += 5
            rules.append("writes the program's hardware registers")
        if zp:
            score += 3
            rules.append("zero-page use")
        if loadstore:
            score += 5
            rules.append("load/store pair")
        if dc.start in self.referenced:
            score += 40
            rules.append("referenced from code")
        if undoc:
            score -= 10 * undoc
            rules.append(f"undocumented x{undoc}")
        dc.score = score
        dc.rules = rules + dc.rules
