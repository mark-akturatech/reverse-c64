"""The parts of a disk or tape image: one workspace per file analysed, and the outer rounds
between the boot file and its parts (disk-parts design P1-P6, re-check R1-R8).

The boot file's `part_loads` pass says what every file is (`disk_file`). A `code_part` (proven
code transfers into its loaded range) is analysed over the program that loads it: its workspace
`parts/<NAME>/` holds the file as its input and `.rc64/context.json`, made here from the loading
program's facts (its ranges outside the part, labels, summaries, its entries into the part and
the cells its states agree on there). A `data_part` gets the same workspace with `decode: false`:
its bytes are a data object at its load address, never decoded. A `program` (a separate PRG with
a BASIC `SYS` nothing loads) is analysed on its own, as a plain PRG. Every other file (BASIC
with no `SYS`, raw bytes, SEQ, REL, USR, DEL) is listed with its reason and kept as it is.

`rc64 analyze` on the container runs the boot file, then its parts, then the boot file again
while the parts' calls into it (`part_entries`) change, then the parts whose context changed:
at most `MAX_ROUNDS` rounds. A part is analysed again only when its input or context changed.
"""

from __future__ import annotations

import bisect
import json
import re
import shutil
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from rc64.analyze.util import hx, parse_hex
from rc64.load import formats
from rc64.store.records import Record, weakest
from rc64.store.workspace import Workspace

MAX_ROUNDS = 3
ANALYSED = ("code_part", "data_part", "program")
# a store the summary record cannot list (an indexed or indirect one): the importer writes
# every cell the summary does not name (`summaries.from_record`, `weak`)
STORES = {"sta", "stx", "sty", "inc", "dec", "asl", "lsr", "rol", "ror", "sax", "dcp", "isc",
          "slo", "rla", "sre", "rra", "shy", "shx", "sha", "tas"}  # fmt: skip
UNLISTED = {"abx", "aby", "zpx", "zpy", "izx", "izy"}


@dataclass
class Part:
    """A file of the container and what is done with it."""

    index: int
    file: str  # the file's name as listed
    role: str  # the `disk_file` role
    why: str
    dir: str | None = None  # `parts/<dir>/` when analysed
    load: int | None = None
    end: int | None = None  # exclusive
    sites: list[str] = field(default_factory=list)
    authority: str = "derived"
    note: str = ""  # why a file of an analysed role is not analysed


def slug(name: str) -> str:
    s = re.sub(r"\{\$([0-9A-Fa-f]{2})\}", r"_\1", name).lower()
    return re.sub(r"[^a-z0-9]+", "_", s).strip("_") or "file"


def plan(ws: Workspace) -> list[Part]:
    """Every file of the container with its role, and which are analysed where."""
    recs, _meta = ws.read_facts()
    disk = next((r for r in recs if r.type == "disk"), None)
    if disk is None:
        return []
    files = {int(f["index"]): f for f in disk.data["files"]}
    loads = [r for r in recs if r.type == "part_load" and r.data.get("range")]
    out: list[Part] = []
    used: set[str] = set()
    for r in sorted((r for r in recs if r.type == "disk_file"), key=lambda r: r.data["index"]):
        i, d = int(r.data["index"]), r.data
        p = Part(i, str(d["name"]), str(d["role"]), str(d["why"]), authority=r.authority)
        out.append(p)
        if p.role not in ANALYSED:
            continue
        f = files[i]
        own = parse_hex(f["load_address"]) if f.get("load_address") else None
        if p.role == "program":
            p.load = own
        else:
            mine = [x for x in loads if x.data.get("file_index") == i]
            at = sorted({parse_hex(x.data["range"][0]) for x in mine})
            p.sites = sorted({str(x.data["site"]) for x in mine})
            p.authority = weakest(p.authority, *(x.authority for x in mine))
            if at != [own]:
                p.note = (
                    f"loaded at {', '.join(hx(a) for a in at)}, not only at its own address "
                    f"{hx(own) if own is not None else '?'}: kept as raw bytes"
                )
                continue
            p.load = own
        if own is None or f.get("length") is None:
            p.note = "no bytes to analyse"
            continue
        p.end = own + int(f["length"]) - 2
        name = slug(p.file)
        p.dir = name if name not in used else f"{name}_{i}"
        used.add(p.dir)
    return out


# ---- the context a part is analysed over ----------------------------------------------------


def _states(
    recs: list[Record],
) -> tuple[dict[str, dict[str, str]], dict[str, list[dict[str, str]]]]:
    states = {r.data["addr"]: r.data["state"] for r in recs if r.type == "state"}
    entry: dict[str, list[dict[str, str]]] = {}
    for r in recs:
        if r.type == "entry_state":
            entry.setdefault(r.data["routine"], []).append(r.data["state"])
    return states, entry


def _agreed(states: list[dict[str, str]], lo: int, hi: int) -> dict[str, Any]:
    """The cells (outside `lo..hi`) and D and I every state holds one same value of."""
    if not states:
        return {}
    cells: dict[str, int] = {}
    flags: dict[str, int] = {}
    for k, v in states[0].items():
        if not all(s.get(k) == v for s in states[1:]):
            continue
        if k.startswith("$") and v.startswith("$") and len(v) == 3:
            if not lo <= parse_hex(k) < hi:
                cells[k] = int(v[1:], 16)
        elif k in ("D", "I") and v in ("0", "1"):
            flags[k] = int(v)
    return {"cells": cells, "flags": flags}


def _unlisted(recs: list[Record]) -> list[int]:
    """The instructions whose stores a summary record cannot list, or that move the stack."""
    return sorted(
        parse_hex(r.data["addr"])
        for r in recs
        if r.type == "ins"
        and (r.data["mn"] in STORES and r.data["mode"] in UNLISTED or r.data["mn"] == "txs")
    )


def _weak(routines: dict[int, Record], bad: list[int], entry: int) -> bool:
    """Whether the routine at `entry`, or one it calls, has such an instruction (`_unlisted`)."""
    todo, seen = [entry], set()
    while todo:
        e = todo.pop()
        if e in seen or e not in routines:
            continue
        seen.add(e)
        d = routines[e].data
        for s, t in d.get("ranges") or []:
            i = bisect.bisect_left(bad, parse_hex(s))
            if i < len(bad) and bad[i] < parse_hex(t):
                return True
        todo += [parse_hex(c[2:] if c.startswith("r:") else c)
                 for c in (d.get("calls") or []) + (d.get("tail_calls") or [])]  # fmt: skip
    return False


def context(ws: Workspace, p: Part) -> dict[str, Any]:
    """`context.json` for a part loaded by the container's boot file (`analyze/load/context`)."""
    recs, _meta = ws.read_facts()
    assert p.load is not None and p.end is not None
    lo, hi = p.load, p.end
    image = next(r for r in recs if r.type == "image")
    ranges = []
    for s, e in image.data["regions"]:
        a, b = parse_hex(s), parse_hex(e)
        for x, y in ((a, min(b, lo)), (max(a, hi), b)):
            if x < y:
                ranges.append([hx(x), hx(y)])
    inside = [(parse_hex(s), parse_hex(e)) for s, e in ranges]

    def ctx(a: int) -> bool:
        return any(s <= a < e for s, e in inside)

    labels = {
        r.data["addr"]: r.data["name"]
        for r in recs
        if r.type == "label" and r.data.get("internal") and ctx(parse_hex(r.data["addr"]))
    }
    summaries = {}
    routines = {parse_hex(r.data["entry"]): r for r in recs if r.type == "routine"}
    bad = _unlisted(recs)
    for r in recs:
        if r.type == "summary":
            e = parse_hex(r.data["routine"][2:])
            if ctx(e):
                weak = _weak(routines, bad, e)
                summaries[hx(e)] = {**r.data, **({"weak": True} if weak else {})}
    ins = {r.data["addr"]: r for r in recs if r.type == "ins"}
    states, entry_states = _states(recs)
    entries: list[dict[str, str]] = []
    seen: list[dict[str, str] | None] = []
    for r in recs:
        if r.type == "entry" and lo <= parse_hex(r.data["addr"]) < hi:
            entries.append({"addr": r.data["addr"], "kind": r.data["kind"],
                            "authority": r.authority, "why": r.id})  # fmt: skip
            seen += entry_states.get(f"r:{r.data['addr']}") or [None]
        if r.type == "pointer" and "hardware_vector" in r.data.get("kinds", ()):
            # a handler the loading program installs into the part's range (its vector tracking
            # gives no value for a target it does not load): entered by the interrupt, in a
            # state no install site shows
            for w in r.data.get("writers") or []:
                at = parse_hex(w["target"])
                if lo <= at < hi and not any(e["addr"] == hx(at) for e in entries):
                    auth = weakest(*(ins[w[k]].authority for k in ("lo_store", "hi_store")))
                    entries.append({"addr": hx(at), "kind": "handler", "authority": auth,
                                    "why": r.id})  # fmt: skip
                    seen += entry_states.get(f"r:{hx(at)}") or [None]
        if r.type == "part_target" and lo <= parse_hex(r.data["target"]) < hi:
            site = parse_hex(r.data["site"])
            if lo <= site < hi or r.data["site"] not in ins:
                continue  # (the loading program's own byte the part replaces: not its code)
            entries.append({"addr": r.data["target"], "kind": "program",
                            "authority": ins[r.data["site"]].authority, "why": r.id})  # fmt: skip
            seen.append(states.get(r.data["site"]))
    code = p.role == "code_part"
    known = [x for x in seen if x is not None]
    seed = _agreed(known, lo, hi) if len(known) == len(seen) else {}
    return {
        "part": {
            "file": p.file,
            "index": p.index,
            "role": p.role,
            "load": hx(lo),
            "end": hx(hi),
            "loaded_by": ws.project()["container"]["boot"],
            "sites": p.sites,
            "authority": p.authority,
        },
        "decode": code,
        "ranges": ranges,
        # (a data part is never run: what the loading program's code does is not its concern)
        "labels": dict(sorted(labels.items())) if code else {},
        "summaries": dict(sorted(summaries.items())) if code else {},
        "entries": entries if code else [],
        "seed": seed if code else {},
    }


# ---- making the part workspaces and the rounds --------------------------------------------


def part_workspace(ws: Workspace, p: Part) -> Workspace:
    assert p.dir is not None
    return Workspace(ws.parts_dir / p.dir)


def make(ws: Workspace, p: Part, data: bytes) -> tuple[Workspace, bool]:
    """The part's workspace with its file as the input and `context.json`; (workspace, whether
    its input or context changed since its last analysis)."""
    pw = part_workspace(ws, p)
    prg = formats.container(data).entries[p.index].program()
    assert prg is not None
    fresh = not pw.exists() or pw.input_path.read_bytes() != prg
    if fresh:
        with tempfile.TemporaryDirectory(prefix="rc64-part-") as tmp:
            src = Path(tmp) / f"{p.dir}.prg"
            src.write_bytes(prg)
            pw.init(src, "prg", p.load, [], force=True)
        proj = pw.project()
        proj["part_of"] = {
            "container": "../..",
            "file": p.file,
            "index": p.index,
            "role": p.role,
            "loaded_by": ws.project()["container"]["boot"] if p.role != "program" else None,
            "sites": p.sites,
            "load": hx(p.load) if p.load is not None else None,
            "authority": p.authority,
        }
        pw.write_json(pw.project_path, proj, "project")
    changed = fresh or not pw.facts_path.is_file()
    if p.role != "program":
        text = json.dumps(context(ws, p), indent=1) + "\n"
        old = pw.context_path.read_text() if pw.context_path.is_file() else None
        if old != text:
            pw.context_path.write_text(text)
            changed = True
    return pw, changed


@dataclass
class ContainerRun:
    rounds: int = 0
    parts: list[Part] = field(default_factory=list)
    results: dict[str, Any] = field(default_factory=dict)  # part dir -> its RunResult
    still_changing: list[str] = field(default_factory=list)
    log: list[str] = field(default_factory=list)


def _entries_of(ws: Workspace) -> list[tuple[str, dict[str, Any]]]:
    recs, _meta = ws.read_facts()
    return [(r.authority, r.data) for r in recs if r.type == "part_entry"]


def _calls(ws: Workspace) -> list[tuple[str, dict[str, Any]]]:
    """The `part_entry` records the boot file's next analysis would write."""
    from rc64.analyze.base import RunContext, StoreView  # noqa: PLC0415
    from rc64.analyze.load.part_entries import PartEntries  # noqa: PLC0415

    ctx = RunContext(b"", "", settings={"parts_dir": str(ws.parts_dir)})
    return [(r.authority, r.data) for r in PartEntries().run(StoreView(), ctx)]


def analyze(ws: Workspace, run: Callable[[Workspace], Any], boot_result: Any) -> ContainerRun:
    """The rounds after the boot file's first analysis (`boot_result`): its parts, the boot
    file again while their calls into it change, the parts whose context changed."""
    out = ContainerRun(rounds=1)
    data = ws.input_path.read_bytes()
    boot_changed = True
    # Every part is analysed at least once per container run: facts an earlier run left (an
    # older rc64, other settings, other directives) are never kept just because the part's
    # bytes and context are the same, so one input gives the same facts every time.
    ran: set[str] = set()
    for rnd in range(1, MAX_ROUNDS + 1):
        out.rounds = rnd
        if rnd > 1:
            boot_result = run(ws)
            out.log.append(f"round {rnd}: {ws.project()['container']['boot']} again")
        if boot_result.stopped is not None:
            return out  # (a packed boot file: its parts wait for the unpacked one)
        out.parts = plan(ws)
        changed = []
        for p in out.parts:
            if p.dir is None:
                continue
            pw, fresh = make(ws, p, data)
            if fresh or p.dir not in ran:
                out.results[p.dir] = run(pw)
                ran.add(p.dir)
                changed.append(p.dir)
        _drop_stale(ws, {p.dir for p in out.parts if p.dir})
        if changed:
            out.log.append(f"round {rnd}: parts {', '.join(changed)}")
        boot_changed = _calls(ws) != _entries_of(ws)
        if not boot_changed:
            return out
    out.still_changing = [ws.project()["container"]["boot"]] if boot_changed else []
    return out


def _drop_stale(ws: Workspace, keep: set[str]) -> None:
    """Part workspaces no file of the plan is analysed in any more (made here: `part_of`)."""
    if not ws.parts_dir.is_dir():
        return
    for d in sorted(ws.parts_dir.iterdir()):
        pw = Workspace(d)
        if d.name not in keep and pw.exists() and "part_of" in pw.project():
            shutil.rmtree(d)
