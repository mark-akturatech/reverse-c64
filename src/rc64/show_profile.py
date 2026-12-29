"""The profile in what `rc64 show` prints: the `seen running` section of
the context packet (`rc64 show routine`) and `rc64 show pictures`. Both restate `run_profile`,
`profile_run` and `run_picture` records: what the program did on rc64's timed machine under
the profile's input scripts, `inferred`."""

from __future__ import annotations

from typing import Any

from rc64.facts import Facts
from rc64.store.records import Record
from rc64.store.workspace import Workspace

SCRIPTS = ("idle", "joystick", "fire", "keys")  # (`rc64.trace.profile.SCRIPTS`, in their order)
PICS = 8  # pictures named in the packet; `show pictures` lists all
HEAD = ";     rc64's timed machine, not a C64 (inferred): seeded input scripts, no emulator"


def cell_text(kind: str, rects: list[list[int]]) -> list[str]:
    """`screen row 0 cols 30-35 (6 cells)` per rectangle."""
    out = []
    for r0, r1, c0, c1, n in rects:
        rows = f"row {r0}" if r0 == r1 else f"rows {r0}-{r1}"
        cols = f"col {c0}" if c0 == c1 else f"cols {c0}-{c1}"
        out.append(f"{kind} {rows} {cols} ({n} cell{'s' if n != 1 else ''})")
    return out


def write_lines(w: dict[str, Any], lead: str) -> list[str]:
    """What a `run_profile`'s writes hold, one kind to a line."""
    if not w:
        return [f"{lead}-"]
    body: list[str] = []
    for kind in ("screen", "colour", "bitmap"):
        body += cell_text(kind if kind != "colour" else "colour RAM", w.get(kind, []))
    for kind, what in (("sprite_pointer", "sprite pointers"), ("sprite_data", "sprite data")):
        if w.get(kind):
            body.append(f"{what} of sprite {','.join(str(n) for n in w[kind])}")
    same: dict[str, list[str]] = {}  # sprites that wrote the same register groups, together
    for n, groups in w.get("sprite", {}).items():
        same.setdefault(", ".join(groups), []).append(n)
    for groups, ns in same.items():
        body.append(f"sprite{'s' if len(ns) > 1 else ''} {','.join(ns)} {groups}")
    if w.get("vic"):
        body.append(f"VIC {' '.join(w['vic'])}")
    if w.get("sid"):
        body.append(f"SID {', '.join(w['sid'])}")
    if w.get("via_rom"):
        body.append("(some through ROM code it called)")
    return [(lead if i == 0 else ";         ") + line for i, line in enumerate(body)]


def seen_running(facts: Facts, rid: str) -> list[str]:
    """The packet's `seen running` section for routine `rid`."""
    rec = next((r for r in facts.of("run_profile") if r.data["routine"] == rid), None)
    if rec is None:
        return [";   --- seen running  -"]
    d = rec.data
    body = [HEAD]
    for name, s in d["scripts"].items():
        if not s["ran"]:
            body.append(f";     {name}: not seen")
            continue
        body.append(
            f";     {name}: first frame {s['first_frame']}, active in {s['frames_active']} "
            f"frames, calls {s['calls']}, instructions {s['instructions']:,}"
        )
    body += write_lines(d["writes"], ";     wrote ")
    body += write_lines(d["writes_with_callees"], ";     with callees ")
    pics = [
        f"{p.data['script']}@{p.data['frame']}"
        for p in _pictures(facts)
        if rid in p.data["routines"]
    ]
    more = f" (+{len(pics) - PICS} more, `rc64 show pictures`)" if len(pics) > PICS else ""
    body.append(f";     pictures {' '.join(pics[:PICS]) or '-'}{more}")
    return [";   --- seen running", *body]


def _order(script: str) -> tuple[int, str]:
    return (SCRIPTS.index(script) if script in SCRIPTS else len(SCRIPTS), script)


def _pictures(facts: Facts) -> list[Record]:
    return sorted(
        facts.of("run_picture"), key=lambda p: (_order(p.data["script"]), p.data["frame"])
    )


def pictures(ws: Workspace) -> str:
    """`rc64 show pictures`: every picture, its script, frame, why, mode, file and routines."""
    facts = Facts.load(ws)
    runs = sorted(facts.of("profile_run"), key=lambda r: _order(r.data["script"]))
    if not runs:
        return "no profile (record one with `rc64 profile`, then `rc64 analyze`)"
    labels = facts.labels()
    out = [HEAD.lstrip("; ")]
    for r in runs:
        d = r.data
        stop = d["stop"]
        why = "" if stop["reason"] == "frames" else f", stopped: {stop['reason']} at {stop['pc']}"
        out.append(
            f"{d['script']}: {d['ran']} of {d['frames']} frames{why}, {d['pictures']} pictures "
            f"({d['equal_pictures']} equal to the one before, not saved)"
        )
    for p in _pictures(facts):
        d = p.data
        names = [labels.get(int(x[3:], 16), x) for x in d["routines"]]
        out.append(
            f"{d['script']}@{d['frame']}  {d['why']}  {d['mode']}  {d['file']}  "
            f"ran since the last: {' '.join(names) or '-'}"
        )
    return "\n".join(out)
