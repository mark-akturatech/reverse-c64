"""The `part_entries` load-stage pass: entries the parts of a disk give back to the program that
loads them.

A part is analysed over the program that loads it (`rc64.parts`), and a transfer from the part
into that program's bytes is an external edge (`rom: context`). Each such proven transfer is an
entry of the loading program: code only the parts call (an unpacker, an interrupt installer, an
exit routine) is walked there. The parts' facts are tool-written files read like a trace
(`.rc64/` of each `parts/<NAME>/` workspace); with no part workspaces nothing is written.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from pathlib import Path

from rc64.analyze.base import Pass, RunContext, StoreView
from rc64.analyze.util import hx, parse_hex
from rc64.store.records import Record, weakest


def part_calls(parts_dir: Path) -> dict[int, list[tuple[str, str, str, bool]]]:
    """Per target in the loading program: (part, site, authority, from a handler) of each
    proven transfer a part loaded by it makes there. A `JMP` from a part's interrupt handler
    leaves the handler through the target: there the target runs as the handler's tail."""
    out: dict[int, list[tuple[str, str, str, bool]]] = {}
    for facts in sorted(parts_dir.glob("*/.rc64/facts.json")):
        ws = facts.parent
        ctx = ws / "context.json"
        if not ctx.is_file():
            continue  # (a separate program on the disk: nothing loads it)
        name = str(json.loads(ctx.read_text())["part"]["file"])
        obj = json.loads(facts.read_text())
        recs = [r for lay in ("evidence", "claims") for r in obj.get(lay, [])]
        handlers = [
            (parse_hex(s), parse_hex(e))
            for r in recs
            if r["type"] == "routine" and r["data"]["kind"] == "handler"
            for s, e in r["data"].get("ranges") or []
        ]
        for r in recs:
            d = r["data"]
            if r["type"] != "edge" or d.get("rom") != "context" or r["authority"] == "inferred":
                continue
            src = parse_hex(d["src"])
            tail = d["kind"] == "jump" and any(s <= src < e for s, e in handlers)
            out.setdefault(parse_hex(d["dst"]), []).append((name, d["src"], r["authority"], tail))
    return out


class PartEntries(Pass):
    name = "part_entries"
    stage = "load"
    needs = frozenset({"image"})
    produces = frozenset({"part_entry"})

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        where = ctx.setting("parts_dir", None)
        if not where or not Path(where).is_dir():
            return
        for t, calls in sorted(part_calls(Path(where)).items()):
            yield self.rec(
                "part_entry",
                f"part_entry:{hx(t)}",
                weakest(*(c[2] for c in calls)),
                {
                    "addr": hx(t),
                    "reason": "part_call",
                    # (only handlers jump there: it runs as their tail, in the interrupt)
                    "kind": "handler" if all(c[3] for c in calls) else "dispatch",
                    "from": sorted({f"{p}:{s}" for p, s, _a, _h in calls}),
                },
            )
