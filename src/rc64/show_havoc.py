"""The summary section of `rc64 show routine`: what a call does, and where a
summary's havoc comes from.

A summary that havocs names its causes (`summary.havoc_from`): each store whose address no run
lists, with its site, routine, instruction, the pointer bytes by label with their values at the
store and its reach (`store_reach`: ranges named as screen, colour RAM, I/O or pages) or, for a
store that reaches every cell, why; each callee whose summary havocs, with the callee's own
causes one level down (deeper callees by name only). "may write anywhere" heads the section
only when the havoc's reach is every cell.
"""

from __future__ import annotations

from typing import Any

from rc64.analyze.util import hx, parse_hex
from rc64.cpu.decode import decode
from rc64.facts import Facts
from rc64.render.source import Renderer

COLOUR = (0xD800, 0xDBE7)
IO = (0xD000, 0xDFFF)
WHY = {
    "no_state": "no run reaches it with a state",
    "mode": "an addressing mode with no reach",
    "index": "X unknown in (zp,x)",
    "unsettled": "the reaches did not settle",
}


def summary_lines(facts: Facts, s: dict[str, Any], labels: dict[int, str]) -> list[str]:
    regs = s.get("regs") or {}
    cells = s.get("cells") or {}
    reach = s.get("havoc_reach", "every") if s.get("havoc") else None
    out = [
        ";   --- summary (what a call does)"
        + ("" if s.get("returns", True) else "  never returns")
        + ("  may write anywhere (havoc)" if reach == "every" else "")
    ]
    if regs:
        out.append(";     " + "  ".join(f"{k} {v}" for k, v in sorted(regs.items())))
    eff = [f"{k} {v}" for k, v in sorted(cells.items()) if v != "preserves"]
    for i in range(0, len(eff), 4):
        out.append(";     " + "  ".join(eff[i : i + 4]))
    if reach is None or "havoc_from" not in s:
        return out
    p = _Packet(facts, labels)
    if reach != "every":
        out.append(f";     writes through pointers, only {p.ranges(reach)}")
    else:
        out.append(";     writes through pointers:")
    out += p.causes(s["havoc_from"], ";       ", 1)
    return out


class _Packet:
    def __init__(self, facts: Facts, labels: dict[int, str]) -> None:
        self.facts, self.labels = facts, labels
        self.reach = {r.data["site"]: r.data for r in facts.of("store_reach")}
        self.sums = {r.data["routine"]: r.data for r in facts.of("summary")}
        self.states = {r.data["addr"]: r.data["state"] for r in facts.of("state")}
        self.screens = sorted(
            {parse_hex(v.data["screen"]) for v in facts.of("vic_layout_fact") if v.data["screen"]}
        )
        self.rnd = Renderer(facts, packet=True)  # (the text the packets were keyed on)

    def name(self, a: str) -> str:
        return self.labels.get(parse_hex(a), a)

    def causes(self, rows: list[dict[str, str]], lead: str, depth: int) -> list[str]:
        out: list[str] = []
        for c in rows:
            kind = c["kind"]
            if kind == "unlisted":
                out.append(lead + self.store(c["site"]))
            elif kind == "call":
                sub = self.sums.get(c["routine"], {})
                r = sub.get("havoc_reach", "every")
                where = "may write anywhere" if r == "every" else f"writes {self.ranges(r)}"
                out.append(f"{lead}call {self.name(c['routine'][2:])}: {where}")
                if depth > 0:
                    out += self.causes(sub.get("havoc_from", []), lead + "  ", depth - 1)
                elif sub.get("havoc_from"):
                    names = sorted({self.cause_name(x) for x in sub["havoc_from"]})
                    out.append(f"{lead}  (from {', '.join(names)})")
            elif kind == "weak_overflow":
                at = f" at {c['site']}" if "site" in c else ""
                out.append(f"{lead}more bounded stores{at} than a state keeps (each one's range)")
            else:
                out.append(f"{lead}a transfer to code nothing knows: may write anywhere")
        return out

    def cause_name(self, c: dict[str, str]) -> str:
        if c["kind"] == "call":
            return self.name(c["routine"][2:])
        return c.get("site", c["kind"])

    def store(self, site: str) -> str:
        a = parse_hex(site)
        ins = decode(self.facts.image.read, a)
        text = self.rnd.text(ins) or ins.mnemonic
        sr = self.reach.get(site)
        if sr is None:  # (a program run lists the address: the summary, without callers, cannot)
            return f"{site}  {text}  every cell in the summary (the callers' runs list it)"
        owner = ", ".join(self.name(r[2:]) for r in sr["routines"]) or "?"
        st = self.states.get(site, {})
        ptr = "  ".join(f"{self.name(c)}={st.get(c, '?')}" for c in sr["pointer"])
        line = f"{site} in {owner}  {text}  {ptr}".rstrip()
        if sr["reach"] != "every":
            return f"{line}  reach {self.ranges(sr['reach'])}"
        return f"{line}  may write anywhere: {self.why(sr)}"

    def why(self, sr: dict[str, Any]) -> str:
        reason = str(sr.get("reason", "unsettled"))
        if reason != "pointer":
            return WHY.get(reason, reason)
        parts = []
        for b in sr["bytes"]:
            cell, why = self.name(b["cell"]), b["why"]
            if why == "writers":
                parts.append(f"{cell} stored unknown at {', '.join(b['writers'])}")
            elif why == "reached_by":
                parts.append(f"{cell} in the reach of {', '.join(b['reached_by'])}")
            elif why == "state":
                parts.append(f"{cell} every value at the store")
            else:
                parts.append(f"{cell} {why.replace('_', ' ')}")
        return "; ".join(parts)

    def ranges(self, rs: list[list[str]]) -> str:
        return ", ".join(self.span(parse_hex(lo), parse_hex(hi)) for lo, hi in rs)

    def span(self, lo: int, hi: int) -> str:
        text = f"{hx(lo)}-{hx(hi)}"
        for s in self.screens:
            if lo <= s + 0x3E7 and s <= hi:
                return f"{text} (screen {hx(s)})"
        if COLOUR[0] <= lo and hi <= COLOUR[1] + 0x18:
            return f"{text} (colour RAM)"
        if IO[0] <= lo and hi <= IO[1]:
            return f"{text} (I/O)"
        return f"{text} (pages ${lo >> 8:02X}-${hi >> 8:02X})" if lo >> 8 != hi >> 8 else text
