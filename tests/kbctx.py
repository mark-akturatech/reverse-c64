"""Helpers for the KB context builder's tests: the context test KB (`tests/data/kb_ctx/`, a
scratch copy so its SQLite cache never lands in the tree) and views built in memory."""

from __future__ import annotations

import atexit
import functools
import shutil
import tempfile
from pathlib import Path
from typing import Any

from programs import run
from rc64.ai import kb_context
from rc64.ai.kb_context import KbContext, Scope, Selection
from rc64.kb.store import KB
from rc64.store.records import Record

DATA = Path(__file__).parent / "data" / "kb_ctx"
PROGRAMS = (
    "kbctx_cia_mask",
    "kbctx_cia_mask_read",
    "kbctx_raster_irq",
    "kbctx_banking",
    "irq_install",
    "sta_d400_x",
    "call_rom",
    "bank_out_copy",
    "player_sink",
    "patched_jsr",
    "irq_chain_two",
    "shape_player",
    "table_dispatch_six",
    "int_pattern_player",
)


def copy_kb() -> Path:
    tmp = Path(tempfile.mkdtemp(prefix="rc64-kbctx-"))
    atexit.register(shutil.rmtree, tmp, True)
    shutil.copytree(DATA, tmp / "kb")
    return tmp / "kb"


@functools.cache
def kb() -> KB:
    return KB(copy_kb())


def ctx(
    name: str, target: str = "program", profile: str = "debug", floor: Selection | None = None
) -> KbContext:
    """The context of a routine (`r:$080E`), an object id, or the whole test program."""
    view = run(name).res.view
    if target == "program":
        scope = Scope.program()
    elif target.startswith("r:"):
        scope = Scope.routine(target)
    else:
        scope = Scope.object(target)
    return kb_context.build(view, scope, profile, kb(), floor)


def entry(c: KbContext, eid: str) -> str:
    """The text of one entry of a block."""
    for part in c.block.split("\n\n"):
        if part.startswith(f"[{eid} ") or part.startswith(f"[{eid}]"):
            return part.rstrip("\n")
    return ""


class View:
    """Facts built in memory (never written to a workspace)."""

    def __init__(self, records: list[Record]) -> None:
        self.records = records

    def of(self, rtype: str) -> list[Record]:
        return sorted((r for r in self.records if r.type == rtype), key=lambda r: r.id)


def rec(rtype: str, rid: str, data: dict[str, Any], supports: tuple[str, ...] = ()) -> Record:
    return Record(id=rid, type=rtype, authority="derived", data=data, supports=tuple(supports))


def routine_view(sites: dict[int, dict[str, Any]], extra: list[Record] | None = None) -> View:
    """One routine `r:$1000` whose instructions are `sites`: addr -> {mn, mode, and for a memory
    access: kind, ranges[, index, role, state, port]}."""
    recs: list[Record] = list(extra or [])
    addrs = sorted(sites)
    for a in addrs:
        d = sites[a]
        h = f"${a:04X}"
        recs.append(rec("ins", f"ins:{h}", {"addr": h, "len": 3, "mn": d["mn"], "mode": d["mode"]}))
        if "ranges" in d:
            recs.append(
                rec(
                    "xref",
                    f"xref:{h}",
                    {
                        "site": h,
                        "mn": d["mn"],
                        "mode": d["mode"],
                        "kind": d["kind"],
                        "index": d.get("index"),
                        "bounded": d.get("bounded", True),
                        "ranges": d["ranges"],
                    },
                )
            )
        for lo, hi, role in d.get("roles", []):
            recs.append(
                rec(
                    "role",
                    f"role:{h}:{lo}",
                    {"site": h, "start": lo, "end": hi, "role": role, "access": d["kind"]},
                )
            )
        if "state" in d:
            recs.append(rec("state", f"state:{h}", {"addr": h, "state": d["state"]}))
        if "port" in d:
            recs.append(rec("state_port", f"state_port:{h}", {"addr": h, "port": d["port"]}))
    first = f"${addrs[0]:04X}"
    recs.append(
        rec(
            "block",
            f"block:{first}",
            {"start": first, "end": first, "ins": [f"${a:04X}" for a in addrs], "succ": []},
        )
    )
    recs.append(
        rec(
            "routine",
            f"r:{first}",
            {"entry": first, "blocks": [first], "calls": [], "tail_calls": []},
        )
    )
    return View(recs)
