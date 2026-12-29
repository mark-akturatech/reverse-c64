"""The `program_digest` finish pass: what the program is, on one screen.

One `program_digest` record per section (`digest:<section>`), folded from records other passes
wrote; it reads no record it writes, so a re-run gives the same rows. Each row lists the ids it
rests on (`supports`) and the weakest authority among them; a row whose classification is the
digest's own rule (a joystick read, the main loop, a handshake) is `inferred` whatever its
evidence. A section's authority is the weakest of its rows' (`observed` with no rows) and its
supports the union of its rows'. Rows are sorted by weight within a section (bytes, sites,
string length, then address), so `rc64 show program` can cut them deterministically.

This module holds the record model, the shared lookups and the `input` and `memory` sections;
`digest_sections` the others. No names beyond the labels that exist, no prose.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from rc64.analyze.base import Pass, RunContext, StoreView
from rc64.analyze.finish import digest_sections as ds
from rc64.analyze.finish.digest_facts import Facts
from rc64.analyze.util import hx, parse_hex
from rc64.store.records import Record, weakest

SECTIONS = (
    "input",
    "memory",
    "irq",
    "video",
    "input_devices",
    "system_calls",
    "text",
    "control",
)
FOLD_MIN = 16  # a memory run shorter than this folds into its larger neighbour (provisional)
MAX_RUNS = 40  # then the smallest runs fold while there are more than this (provisional)
CODE_KINDS = {"None": "code", "island": "code_island", "inferred_code": "code_inferred"}
TOP_LABELS = 3  # labels kept per memory row: its largest objects'
# needs: what every program has; uses: what a section reads when a pass gives it (a registry
# without that pass still runs the digest)
NEEDS = frozenset({"image", "object", "label", "routine", "block"})
USES = frozenset(
    {
        "seed_state", "rom_set", "entry", "edge", "xref", "loop", "irq_handler", "irq_chain",
        "irq_sources", "irq_cells", "vic_layout_fact", "vic_sprite", "routine_context",
        "cell_profile", "text_value", "reg_write", "run_profile", "profile_run", "run_picture",
        "part_load", "disk_file", "cart", "disk", "part_context", "basic_program", "sys_entry",
        "packed_input", "signature_match", "state_machine", "algorithm_match",
    }
)  # fmt: skip


class ProgramDigest(Pass):
    name = "program_digest"
    stage = "finish"
    needs = NEEDS
    uses = USES
    produces = frozenset({"program_digest"})

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        f = Facts(view)
        build = {
            "input": input_rows,
            "memory": memory_rows,
            "irq": ds.irq_rows,
            "video": ds.video_rows,
            "input_devices": ds.device_rows,
            "system_calls": ds.call_rows,
            "text": ds.text_rows,
            "control": ds.control_rows,
        }
        for section in SECTIONS:
            rows = build[section](f)
            sup = {s for r in rows for s in r["supports"]}
            auth = weakest(*(r["authority"] for r in rows))
            data = {"section": section, "rows": rows}
            yield self.rec("program_digest", f"digest:{section}", auth, data, sup)


# ---- input ---------------------------------------------------------------------------------


def input_rows(f: Facts) -> list[dict[str, Any]]:
    v = f.view
    out: list[dict[str, Any]] = []
    data: dict[str, Any]
    img = v.get("image:main")
    if img is not None:
        d = img.data
        keep = ("format", "load_address", "size", "sha256", "regions")
        out.append(f.row("image", {k: d.get(k) for k in keep}, [img.id]))
    cart = v.get("cart:main")
    if cart is not None:
        d = cart.data
        chips = d.get("chips") or []
        data = {
            "name": d.get("name"),
            "type": d.get("type_name"),
            "exrom": d.get("exrom"),
            "game": d.get("game"),
            "chips": len(chips),
            "banks": len({c.get("bank") for c in chips}),
        }
        out.append(f.row("cart", data, [cart.id]))
    seed = v.get("seed:main")
    if seed is not None:
        d = seed.data
        data = {"source": d.get("source")}
        pc = (d.get("cpu") or {}).get("pc")
        if pc is not None:
            data["pc"] = hx(int(pc))
        origin = d.get("origin")
        if isinstance(origin, dict):
            data["origin"] = {k: origin[k] for k in ("tool", "route", "from") if k in origin}
        out.append(f.row("seed", data, [seed.id]))
        tune = d.get("tune")
        if isinstance(tune, dict):
            fields = ("kind", "name", "author", "released", "songs", "start_song", "speed")
            data = {k: tune.get(k) for k in fields}
            data["init"] = hx(int(tune["init"]))
            data["play"] = hx(int(tune["play"])) if tune.get("play") else None
            out.append(f.row("tune", data, [seed.id]))
    rom = v.get("rom_set:main")
    if rom is not None:
        out.append(f.row("rom_set", {"parts": rom.data.get("parts", {})}, [rom.id]))
    out += _disk_rows(f)
    for b in v.of("basic_program"):
        data = {k: b.data.get(k) for k in ("start", "end", "kind", "lines")}
        out.append(f.row("basic", data, [b.id]))
    for s in v.of("sys_entry"):
        data = {k: s.data.get(k) for k in ("addr", "line", "argument")}
        out.append(f.row("sys", data, [s.id]))
    out += _entry_rows(f)
    for p in v.of("packed_input"):
        data = {k: p.data.get(k) for k in ("basis", "packer", "entry", "payload")}
        out.append(f.row("packed", data, [p.id]))
    for m in v.of("signature_match"):
        data = {k: m.data.get(k) for k in ("family", "name", "start", "end", "entries")}
        out.append(f.row("signature", data, [m.id]))
    same: dict[tuple[Any, ...], list[Record]] = {}
    for p in v.of("profile_run"):
        d = p.data
        stop = d.get("stop") or {}
        key = (d.get("frames"), d.get("ran"), stop.get("reason"), stop.get("pc"))
        same.setdefault(key, []).append(p)
    for (frames, ran, reason, pc), ps in same.items():
        data = {
            "scripts": [p.data.get("script") for p in ps],
            "frames": frames,
            "ran": ran,
            "stop": reason,
            "pc": pc,
            "pictures": sum(int(p.data.get("pictures") or 0) for p in ps),
        }
        out.append(f.row("profile", data, [p.id for p in ps]))
    return out


def _disk_rows(f: Facts) -> list[dict[str, Any]]:
    v = f.view
    out: list[dict[str, Any]] = []
    disk = v.get("disk:main")
    if disk is not None:
        d = disk.data
        files = v.of("disk_file")
        boot = [x.data["name"] for x in files if x.data.get("role") == "boot"]
        data = {
            "format": d.get("format"),
            "name": d.get("name"),
            "files": len(d.get("files") or []),
            "boot": boot[0] if boot else None,
        }
        out.append(f.row("disk", data, [disk.id]))
        for x in files:
            keep = ("index", "name", "type", "role", "loaded_by")
            out.append(f.row("disk_file", {k: x.data.get(k) for k in keep}, [x.id]))
    part = v.get("part_context:main")
    if part is not None:
        fields = ("file", "role", "load", "end", "loaded_by", "sites")
        out.append(f.row("part", {k: part.data.get(k) for k in fields}, [part.id]))
    for p in v.of("part_load"):
        keep = ("site", "how", "name", "file", "load")
        out.append(f.row("load", {k: p.data.get(k) for k in keep}, [p.id]))
    return out


def _entry_rows(f: Facts) -> list[dict[str, Any]]:
    """Program and handler entries one row each; every other kind one row with its addresses."""
    out: list[dict[str, Any]] = []
    grouped: dict[str, list[Record]] = {}
    for e in f.view.of("entry"):
        kind = str(e.data.get("kind"))
        if kind in ("program", "handler"):
            a = parse_hex(e.data["addr"])
            data = {
                "addr": e.data["addr"],
                "kind": kind,
                "sources": e.data.get("sources", []),
                "proven": e.data.get("proven"),
                "label": f.name(a),
            }
            out.append(f.row("entry", data, [e.id]))
        else:
            grouped.setdefault(kind, []).append(e)
    out.sort(key=lambda r: (r["kind"] != "program", parse_hex(r["addr"])))
    for kind, es in sorted(grouped.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        data = {"kind": kind, "count": len(es), "addrs": [e.data["addr"] for e in es]}
        out.append(f.row("entries", data, [e.id for e in es]))
    return out


# ---- memory --------------------------------------------------------------------------------


class _Run:
    def __init__(self, start: int, end: int, cls: str, kind: str, obj: Record) -> None:
        self.start, self.end, self.cls = start, end, cls
        self.kinds: dict[str, int] = {kind: end - start}
        self.objs = [obj]

    @property
    def size(self) -> int:
        return self.end - self.start

    @property
    def kind(self) -> str:
        return next(iter(self.kinds)) if len(self.kinds) == 1 else "mixed"

    def take(self, other: _Run) -> None:
        self.start, self.end = min(self.start, other.start), max(self.end, other.end)
        for k, n in other.kinds.items():
            self.kinds[k] = self.kinds.get(k, 0) + n
        self.objs += other.objs
        if other.cls != self.cls:
            self.cls = "mixed"


def _kind(o: Record) -> tuple[str, str]:
    cls = str(o.data["class"])
    kind = o.data.get("kind")
    if cls == "code":
        return cls, CODE_KINDS.get(str(kind), f"code_{kind}")
    return cls, str(kind) if kind is not None else cls


def fold(objects: list[Record]) -> list[_Run]:
    """Objects in address order as runs of one class and kind; a run under `FOLD_MIN` bytes
    folds into its larger adjacent neighbour (which becomes `mixed`), smallest first, and so
    does the smallest run while there are more than `MAX_RUNS`."""
    runs: list[_Run] = []
    for o in sorted(objects, key=lambda o: parse_hex(o.data["start"])):
        s, e = parse_hex(o.data["start"]), parse_hex(o.data["end"])
        cls, kind = _kind(o)
        last = runs[-1] if runs else None
        if last is not None and last.end == s and last.cls == cls and last.kind == kind:
            last.end = e
            last.kinds[kind] += e - s
            last.objs.append(o)
        else:
            runs.append(_Run(s, e, cls, kind, o))
    while True:
        small = [
            i
            for i, r in enumerate(runs)
            if (r.size < FOLD_MIN or len(runs) > MAX_RUNS) and _neighbours(runs, i)
        ]
        if not small:
            return runs
        i = min(small, key=lambda i: (runs[i].size, runs[i].start))
        j = max(_neighbours(runs, i), key=lambda j: (runs[j].size, -runs[j].start))
        runs[j].take(runs[i])
        del runs[i]


def _neighbours(runs: list[_Run], i: int) -> list[int]:
    out = []
    if i > 0 and runs[i - 1].end == runs[i].start:
        out.append(i - 1)
    if i + 1 < len(runs) and runs[i + 1].start == runs[i].end:
        out.append(i + 1)
    return out


def _vic_marks(f: Facts) -> list[tuple[int, int, str, str]]:
    """(start, end, mark, record id) for what the VIC layouts and sprite pointers use."""
    out: list[tuple[int, int, str, str]] = []
    for lay in f.view.of("vic_layout_fact"):
        d = lay.data
        if d.get("weak") or d.get("seen"):
            continue  # a layout only an early interrupt or a run gives: listed under `video`
        if d.get("screen"):
            s = parse_hex(d["screen"])
            out.append((s, s + 1000, "screen", lay.id))
        if d.get("charset") and not d.get("charset_rom"):
            s = parse_hex(d["charset"])
            out.append((s, s + 0x800, "charset", lay.id))
        if d.get("bitmap"):
            s = parse_hex(d["bitmap"])
            out.append((s, s + 8000, "bitmap", lay.id))
    for spr in f.view.of("vic_sprite"):
        for a in spr.data.get("shapes") or []:
            s = parse_hex(a)
            out.append((s, s + 63, "sprites", spr.id))
    return out


def memory_rows(f: Facts) -> list[dict[str, Any]]:
    objects = f.view.of("object")
    marks = _vic_marks(f)
    players = [
        (parse_hex(m.data["start"]), parse_hex(m.data["end"]), str(m.data["name"]), m.id)
        for m in f.view.of("signature_match")
        if m.data.get("family") == "player" and m.data.get("start") and m.data.get("end")
    ]
    out: list[dict[str, Any]] = []
    for run in fold(objects):
        biggest = sorted(
            run.objs, key=lambda o: (-(parse_hex(o.data["end"]) - parse_hex(o.data["start"])),
                                     parse_hex(o.data["start"]))
        )  # fmt: skip
        labels = [n for o in biggest if (n := f.name(parse_hex(o.data["start"]))) is not None]
        sup = [o.id for o in run.objs]
        vic: set[str] = set()
        for s, e, mark, rid in marks:
            # a VIC use marks data and unknown runs, not code (a screen base over code is a
            # layout the program never shows there, or one the analysis cannot place)
            if s < run.end and run.start < e and run.cls != "code":
                vic.add(mark)
                sup.append(rid)
        data: dict[str, Any] = {
            "start": hx(run.start),
            "end": hx(run.end),
            "bytes": run.size,
            "class": run.cls,
            "kind": run.kind,
            "labels": labels[:TOP_LABELS],
        }
        if len(run.kinds) > 1:
            data["kinds"] = dict(sorted(run.kinds.items(), key=lambda kv: (-kv[1], kv[0])))
        if vic:
            data["vic"] = sorted(vic)
        player = [(n, rid) for s, e, n, rid in players if s < run.end and run.start < e]
        if player and run.cls != "code" and run.cls != "unknown":
            data["player"] = sorted({n for n, _ in player})
            sup += [rid for _, rid in player]
        out.append(f.row("run", data, sup))
    return out
