"""Vector tracking's use of what runs saw (dynamic-coverage: observed transfers and handlers).

A `trace_transfer` record is an indirect jump, an `RTS`/`RTI` to a pushed address or a patched
`JMP`/`JSR` operand, with the targets a run took; a `trace_handler` record is an interrupt
entry with its sources and the `$01` values seen. What they become depends on who saw them.

- Where the stores already gave the same value or handler, the two are one record: the
  stronger authority, both supports, the runs under `seen`, a handler's sources and port.
- An **observed** run's (VICE) other targets are `vector_value` records at the site: an edge
  for the walker and an entry. They are marked `partial`: a run shows some of the places a
  jump goes, so the state walk still leaves such a site for an unknown routine too (what a
  run saw never narrows what is derived). Its handlers are `handler_root` records.
- A **simulated** run's (the machine recorder, which can be wrong) other targets and handlers
  are `vector_candidate` records and nothing else: no value at the site, no entry, no
  handler root. The code it executed there becomes inferred code through the walk
  (`exec_head`), which never splits a routine the program's own entries reach; an edge, an
  entry in the middle of proven code, or a handler root would change what the static
  analysis concluded about code that is already there.

A transfer into a ROM routine, or from a ROM's own jump, is no target and no site of the
program. The `RTS` of a routine that takes inline arguments returns past them: the walker
has that path already (`inline_arg_bytes`), so it is no dispatch.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from rc64.analyze.base import Pass, StoreView
from rc64.analyze.trace_use import about, in_program
from rc64.analyze.util import hx, parse_hex
from rc64.store.records import Record, stronger


def merge(
    p: Pass, view: StoreView, static: list[Record], hw: dict[int, str], defaults: set[int]
) -> Iterable[Record]:
    out: dict[str, Record] = {r.id: r for r in static}
    resumes = {parse_hex(r.data["end"]) for r in view.of("inline_arg_bytes")}

    def join(old: Record, rec: Record) -> None:
        """What a run saw, added to the record the stores gave."""
        auth = rec.authority if stronger(rec.authority, old.authority) else old.authority
        extra = {k: v for k, v in rec.data.items() if k not in old.data and k != "partial"}
        out[old.id] = p.rec(
            old.type, old.id, auth, {**old.data, **extra}, old.supports + rec.supports
        )

    def put(rec: Record, cell: str, src: Record) -> None:
        old = out.get(rec.id)
        if old is not None:
            join(old, rec)
        elif rec.authority == "observed":
            out[rec.id] = rec
        else:
            t = rec.data.get("target") or rec.data["addr"]
            cid = f"vector_candidate:{cell}>{t}"
            if cid not in out:
                out[cid] = p.rec(
                    "vector_candidate",
                    cid,
                    "inferred",
                    {
                        "cell": cell,
                        "target": t,
                        "writers": [],
                        "why": "a simulated run went there (the machine recorder can be wrong)",
                        "seen": {**about(src), "evidence": "simulated"},
                        **({"site": rec.data["site"]} if "site" in rec.data else {}),
                    },
                    [src.id],
                )

    def refused(t: int) -> bool:
        # (a transfer into a ROM routine is no entry of the program, whatever the image
        # holds beneath it)
        return t in defaults or not in_program(view, t)

    for tr in view.of("trace_transfer"):
        site = parse_hex(tr.data["site"])
        kind = tr.data["kind"]
        cell = (
            tr.data.get("cell") or "stack"
            if kind != "patched"
            else hx(site + 1)  # the operand of the patched JMP/JSR, as `smc` names it
        )
        at_site = in_program(view, site)  # (a ROM's own indirect jump is no site of the program)
        # an observed record's targets, then those only simulated runs took (`inferred`)
        both = [(x, tr.authority) for x in tr.data["targets"]]
        both += [(x, "inferred") for x in tr.data.get("targets_simulated", ())]
        for text, authority in both:
            t = parse_hex(text)
            if refused(t) or (kind == "rts" and t in resumes):
                continue
            data: dict[str, Any] = {
                "cell": cell,
                "target": hx(t),
                "hardware": not at_site and cell != "stack" and parse_hex(cell) in hw,
                "writers": [],
            }
            if at_site:
                data["site"] = hx(site)
            data["seen"] = about(tr)
            if authority != tr.authority:
                data["seen"] = {**data["seen"], "evidence": "simulated"}
            data["partial"] = True
            rid = f"vector_value:{cell}>{hx(t)}" + (f"@{hx(site)}" if at_site else "")
            put(p.rec("vector_value", rid, authority, data, [tr.id]), cell, tr)
    for h in view.of("trace_handler"):
        t = parse_hex(h.data["handler"])
        c = parse_hex(h.data["via"] or h.data["vector"])
        if refused(t):
            continue
        seen = about(h)
        put(
            p.rec(
                "vector_value",
                f"vector_value:{hx(c)}>{hx(t)}",
                h.authority,
                {"cell": hx(c), "target": hx(t), "hardware": True, "writers": [], "seen": seen},
                [h.id],
            ),
            hx(c),
            h,
        )
        root = p.rec(
            "handler_root",
            f"handler_root:{hx(t)}",
            h.authority,
            {
                "addr": hx(t),
                "vector": hw.get(c, hx(c)),
                "cell": hx(c),
                "sources": h.data["sources"],
                "port": h.data["port"],
                **(
                    {"port_simulated": h.data["port_simulated"]}
                    if "port_simulated" in h.data
                    else {}
                ),
                "seen": seen,
            },
            [h.id],
        )
        if root.id in out:
            join(out[root.id], root)
        elif root.authority == "observed":
            out[root.id] = root
    return [out[k] for k in out]
