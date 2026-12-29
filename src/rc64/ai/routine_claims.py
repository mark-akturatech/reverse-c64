"""Claim checks on a routine answer: the claim-verifier's deterministic half.

(a) `claim_unreached`: the purpose or header names a ROM routine or chip register (an upper-case
label at `$A000-$BFFF` or `$D000-$FFFF`) that neither the routine's own instructions nor its
direct callees' reach. (b) `profile_contradicts`: the purpose says the routine draws or prints,
moves or shows sprites, or plays sound, and neither the profile (writes with callees) nor any
static store of the routine or the routines it reaches touches that target. (c)
`algorithm_contradicted`: the name holds a word of one algorithm family while the routine's
`algorithm_match` records name only other families.
"""

from __future__ import annotations

import functools
import json
import re
from typing import Any

from rc64.analyze.util import hx, parse_hex
from rc64.facts import Facts

ROM_IO = ((0xA000, 0xC000), (0xD000, 0x10000))
UPPER = re.compile(r"\b[A-Z][A-Z0-9_]{2,}\b")
# upper-case words prose uses for BASIC and KERNAL commands, not as a label: never a claim
PROSE_WORDS = {
    "RUN", "LOAD", "SAVE", "STOP", "OPEN", "CLOSE", "PLAY", "READY", "BASIC", "KERNAL", "LIST",
    "POKE", "PEEK", "SYS", "GET", "PRINT", "INPUT", "NEW", "CLR", "END", "VERIFY", "RESTORE",
    "SHIFT", "RETURN", "HOME", "CIA", "VIC", "SID", "RAM", "ROM", "IRQ", "NMI", "PAL", "NTSC",
}  # fmt: skip
SCREEN = re.compile(
    r"\b(draws?|prints?|clears?|fills?|scrolls?|plots?)\b[^.;]*\b(screen|text|rows?|columns?|"
    r"message|score|board|playfield|characters?)\b",
    re.IGNORECASE,
)
SPRITE = re.compile(
    r"\b(moves?|positions?|draws?|shows?|hides?|animates?|places?)\b[^.;]*\bsprites?\b",
    re.IGNORECASE,
)
SOUND = re.compile(r"\b(plays?|playing)\b[^.;]*\b(sound|music|tune|note|effect)s?\b", re.IGNORECASE)
SPRITE_REGS = (0xD000, 0xD02F)
SID = (0xD400, 0xD800)
FAMILIES = {
    "random": {"rand", "random", "rnd", "prng"},
    "multiply": {"mul", "multiply", "times", "product"},
    "divide": {"div", "divide", "quotient"},
    "bcd": {"bcd"},
}


def _family(algorithm: str) -> str | None:
    a = algorithm.lower()
    for fam, ws in FAMILIES.items():
        if any(w in a for w in ws):
            return fam
    return None


@functools.lru_cache(maxsize=1)
def kb_symbols() -> dict[str, tuple[int, int]]:
    """KB symbols (and their alternatives) of the C64 ROMs and I/O -> address range."""
    from rc64.kb.store import KB, KBError  # noqa: PLC0415
    from rc64.style.terms import _kb_dir  # noqa: PLC0415

    root = _kb_dir()
    if root is None:
        return {}
    try:
        kb = KB(root)
        rows = kb.db.execute("SELECT doc FROM rec WHERE space='c64' AND lo >= 40960").fetchall()
    except (KBError, OSError):
        return {}
    out: dict[str, tuple[int, int]] = {}
    for (doc,) in rows:
        d = json.loads(doc)
        lo, _, hi = str(d.get("key", "")).partition("-")
        try:
            span = (int(lo, 16), int(hi or lo, 16))
        except ValueError:
            continue
        for s in [d.get("symbol"), *(d.get("alt_symbols") or [])]:
            if isinstance(s, str) and s.isupper() and len(s) >= 3:
                out.setdefault(s, span)
    return out


class Reach:
    """What a routine and the routines it calls reach: operand labels, stores."""

    def __init__(self, facts: Facts, rid: str) -> None:
        self.facts = facts
        self.recs = {r.id: r.data for r in facts.of("routine")}
        blocks = {b.data["start"]: b.data for b in facts.of("block")}
        self.ins_of: dict[str, list[int]] = {
            r: [parse_hex(a) for b in d["blocks"] for a in blocks.get(b, {}).get("ins", [])]
            for r, d in self.recs.items()
        }
        self.rid = rid

    def callees(self, rid: str) -> list[str]:
        d = self.recs.get(rid, {})
        out = [f"r:{hx(parse_hex(a))}" for a in [*d.get("calls", []), *d.get("tail_calls", [])]]
        return [r for r in out if r in self.recs]

    def closure(self) -> set[str]:
        seen, todo = {self.rid}, [self.rid]
        while todo:
            for c in self.callees(todo.pop()):
                if c not in seen:
                    seen.add(c)
                    todo.append(c)
        return seen

    def reached(self) -> tuple[set[str], set[int]]:
        """Label names and operand addresses the routine and its direct callees use."""
        labels = self.facts.labels()
        ins = self.facts.ins()
        names: set[str] = set()
        ops: set[int] = set()
        for r in [self.rid, *self.callees(self.rid)]:
            for a in self.ins_of.get(r, []):
                d = ins.get(a)
                op = d.get("op") if d is not None else None
                if isinstance(op, int):
                    ops.add(op)
                    if op in labels:
                        names.add(labels[op])
        return names, ops

    def stores(self) -> tuple[list[tuple[int, int]], bool]:
        """Write ranges of every store in the closure, and whether any is unbounded."""
        mine = {a for r in self.closure() for a in self.ins_of.get(r, [])}
        ranges: list[tuple[int, int]] = []
        unbounded = False
        for x in self.facts.of("xref"):
            xd = x.data
            if xd["kind"] != "write" or parse_hex(xd["site"]) not in mine:
                continue
            if not xd.get("bounded"):
                unbounded = True
            ranges += [(parse_hex(lo), parse_hex(hi)) for lo, hi in xd.get("ranges", [])]
        return ranges, unbounded


def _profile(facts: Facts, rid: str) -> dict[str, Any] | None:
    return next((r.data for r in facts.of("run_profile") if r.data["routine"] == rid), None)


def _hits(ranges: list[tuple[int, int]], lo: int, hi: int) -> bool:
    return any(a < hi and lo < b for a, b in ranges)


def _targets(purpose: str, wrote: dict[str, Any], ranges: list[tuple[int, int]]) -> list[str]:
    """What the purpose says the routine draws, moves or plays that nothing reaches."""
    out = []
    screen = any(wrote.get(k) for k in ("screen", "colour", "bitmap"))
    beyond = any(b > 0x0400 and not (0xD000 <= a < 0xE000) for a, b in ranges)
    if SCREEN.search(purpose) and not screen and not beyond:
        out.append(
            "says it draws or prints, but it and its callees store nothing outside zero page "
            "and the stack, and the profile saw no screen write"
        )
    sprites = wrote.get("sprite") or wrote.get("sprite_pointer") or wrote.get("sprite_data")
    if SPRITE.search(purpose) and not sprites and not _hits(ranges, *SPRITE_REGS) and not beyond:
        out.append(
            "says it moves or shows sprites, but no store of it or its callees reaches the "
            "sprite registers or memory and the profile saw none"
        )
    if SOUND.search(purpose) and not wrote.get("sid") and not _hits(ranges, *SID):
        out.append(
            "says it plays sound, but no store of it or its callees reaches the SID and the "
            "profile saw no SID write"
        )
    return out


def check(facts: Facts, rid: str, answer: dict[str, Any]) -> list[tuple[str, str, str]]:
    """(code, path, detail) for every claim the facts contradict."""
    out: list[tuple[str, str, str]] = []
    reach = Reach(facts, rid)
    labels = facts.labels()
    rom = {
        n: (a, a)
        for a, n in labels.items()
        if any(lo <= a < hi for lo, hi in ROM_IO) and n.isupper()
    }
    rom = {**kb_symbols(), **rom}
    texts = [("purpose", answer.get("purpose") or ""), ("header", answer.get("header") or "")]
    got, ops = reach.reached()
    for path, text in texts:
        for w in dict.fromkeys(UPPER.findall(text)):
            span = rom.get(w)
            if w in PROSE_WORDS or span is None or w in got:
                continue
            if any(span[0] <= o <= span[1] for o in ops):
                continue
            out.append(
                (
                    "claim_unreached",
                    path,
                    f"{w} is named but neither this routine nor a callee reaches it",
                )
            )
    purpose = answer.get("purpose") or ""
    prof = _profile(facts, rid) or {}
    wrote = prof.get("writes_with_callees") or {}
    ranges, unbounded = reach.stores()
    if not unbounded:
        out += [("profile_contradicts", "purpose", why) for why in _targets(purpose, wrote, ranges)]
    algos = {m.data["algorithm"] for m in facts.of("algorithm_match") if m.data["routine"] == rid}
    fams = {f for f in (_family(a) for a in algos) if f}
    name_words = set(re.split(r"_+", str(answer.get("label") or "").lower()))
    for fam, ws in FAMILIES.items():
        if name_words & ws and fams and fam not in fams:
            out.append(("algorithm_contradicted", "label",
                        f"the name says {fam}, but the known algorithms here are "
                        f"{', '.join(sorted(algos))}"))  # fmt: skip
    return out
