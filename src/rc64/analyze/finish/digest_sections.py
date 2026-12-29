"""The `program_digest` sections after `input` and `memory`: `irq`, `video`, `input_devices`,
`system_calls`, `text` and `control`.

Each function takes the shared lookups (`program_digest.Facts`) and returns its rows, sorted.
"""

from __future__ import annotations

from typing import Any

from rc64.analyze.finish.digest_facts import Facts, kb_name
from rc64.analyze.util import hx, parse_hex
from rc64.store.records import Record

TEXT_CUT = 64  # characters of a string a row keeps
BUSIEST = 8  # routines the `seen_running` row names
JOY2, JOY1_KEYS = 0xDC00, 0xDC01
DEVICE_REGS = {
    0xDC00: "joystick_2",
    0xDC01: "joystick_1",  # or a keyboard scan: decided per routine
    0xD419: "paddles",
    0xD41A: "paddles",
    0xD013: "light_pen",
    0xD014: "light_pen",
    # the KERNAL's keyboard cells (KB: LSTX, NDX, SFDX, KEYD, SHFLAG)
    0x00C5: "kernal_keyboard",
    0x00C6: "kernal_keyboard",
    0x00CB: "kernal_keyboard",
    0x0277: "kernal_keyboard",
    0x028D: "kernal_keyboard",
}
KEYBOARD_CALLS = {0xFFE4, 0xFF9F}  # GETIN, SCNKEY
DEVICE_ORDER = ("joystick_2", "joystick_1", "keyboard", "paddles", "light_pen", "kernal_keyboard")


def _hexes(xs: Any) -> list[str]:
    return [str(x) for x in xs or []]


# ---- irq -----------------------------------------------------------------------------------


def irq_rows(f: Facts) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    handlers = sorted(f.view.of("irq_handler"), key=lambda h: (h.data["kind"], h.data["addr"]))
    for h in handlers:
        d = h.data
        data = {
            "addr": d["addr"],
            "label": f.name(parse_hex(d["addr"])),
            "kind": d["kind"],
            "vectors": d.get("vectors", []),
            "lines": d.get("lines", []),
            "line_unknown": d.get("line_unknown", False),
            "routines": len(d.get("routines") or []),
            "acks": d.get("acks", []),
            "enables": d.get("enables", []),
            "installs_next": d.get("installs_next", []),
        }
        out.append(f.row("handler", data, [h.id]))
    for c in f.view.of("irq_chain"):
        d = c.data
        if len(d.get("members") or []) < 2 and not d.get("cycle"):
            continue  # one handler on its own: its handler row says it all
        data = {
            "members": d["members"],
            "schedule": d.get("schedule", []),
            "cycle": d.get("cycle", False),
            "order": d.get("order"),
        }
        out.append(f.row("chain", data, [c.id]))
    for s in f.view.of("irq_sources"):
        # sources set alike (the same seed, enabling, disabling and acknowledging sites) fold
        same: dict[str, list[str]] = {}
        what: dict[str, dict[str, Any]] = {}
        for name, src in sorted((s.data.get("sources") or {}).items()):
            if not (src.get("enables") or src.get("disables") or src.get("acks")):
                continue  # (a source only the start state enables is the machine's, not ours)
            sig = {k: src.get(k) or [] for k in ("enables", "disables", "acks")}
            sig["seed"] = src.get("seed")
            key = repr(sorted(sig.items()))
            same.setdefault(key, []).append(name)
            what[key] = sig
        for key, names in sorted(same.items(), key=lambda kv: kv[1]):
            data = {"sources": names, **what[key]}
            out.append(f.row("sources", data, [s.id]))
    return out


# ---- video ---------------------------------------------------------------------------------


def video_rows(f: Facts) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    lays = sorted(
        f.view.of("vic_layout_fact"), key=lambda r: (-len(r.data.get("sites") or []), r.id)
    )
    for lay in lays:
        d = lay.data
        data = {
            "bank": d.get("bank"),
            "screen": d.get("screen"),
            "charset": d.get("charset"),
            "bitmap": d.get("bitmap"),
            "charset_rom": d.get("charset_rom"),
            "bitmap_mode": d.get("bitmap_mode"),
            "mcm": d.get("mcm"),
            "ecm": d.get("ecm"),
            "unknown": d.get("unknown", []),
            "contexts": d.get("contexts", []),
            "sites": d.get("sites", []),
            "seed": d.get("seed", False),
        }
        for k in ("weak", "seen"):
            if d.get(k):
                data[k] = True
        out.append(f.row("layout", data, [lay.id]))
    slots: dict[int, list[Record]] = {}
    for s in f.view.of("vic_sprite"):
        slots.setdefault(int(s.data["slot"]), []).append(s)
    for slot, recs in sorted(slots.items()):
        shapes = sorted({a for r in recs for a in r.data.get("shapes") or []}, key=parse_hex)
        data = {
            "slot": slot,
            "sites": sorted({r.data["site"] for r in recs}, key=parse_hex),
            "pointers": sorted({r.data["addr"] for r in recs}, key=parse_hex),
            "shapes": shapes,
            "enabled": sorted({str(r.data.get("enabled")) for r in recs}),
        }
        out.append(f.row("sprite", data, [r.id for r in recs]))
    enable = [w for w in f.view.of("reg_write") if w.data.get("reg") == "$D015"]
    if enable:
        data = {
            "sites": sorted({w.data["site"] for w in enable}, key=parse_hex),
            "values": sorted({v for w in enable for v in w.data.get("values") or []}),
            "unknown": sum(1 for w in enable if not w.data.get("values")),
        }
        out.append(f.row("sprite_enable", data, [w.id for w in enable]))
    modes: dict[str, list[Record]] = {}
    for p in f.view.of("run_picture"):
        modes.setdefault(str(p.data.get("mode")), []).append(p)
    for mode, ps in sorted(modes.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        data = {
            "mode": mode,
            "pictures": len(ps),
            "scripts": sorted({str(p.data["script"]) for p in ps}),
            "first_frame": min(int(p.data["frame"]) for p in ps),
        }
        out.append(f.row("mode_seen", data, [p.id for p in ps]))
    return out


# ---- input devices -------------------------------------------------------------------------


def _callees(f: Facts, rid: str) -> set[str]:
    seen = {rid}
    todo = [rid]
    while todo:
        r = f.routines.get(todo.pop())
        if r is None:
            continue
        for c in [*r.data.get("calls", []), *r.data.get("tail_calls", [])]:
            cid = f"r:{c}"
            if cid not in seen and cid in f.routines:
                seen.add(cid)
                todo.append(cid)
    return seen


def device_rows(f: Facts) -> list[dict[str, Any]]:
    """Reads of the input registers, classed per routine by D4's rule (`inferred`)."""
    found: dict[tuple[str, str], dict[str, Any]] = {}

    def add(device: str, rid: str, site: str, reg: int, sup: list[str]) -> None:
        g = found.setdefault((device, rid), {"sites": set(), "regs": set(), "sup": set()})
        g["sites"].add(site)
        g["regs"].add(reg)
        g["sup"].update(sup)

    col_writes: dict[str, list[Record]] = {}  # routine -> its writes to $DC00
    for w in f.view.of("reg_write"):
        if w.data.get("reg") == "$DC00":
            rid = f.routine_of(parse_hex(w.data["site"]))
            if rid is not None:
                col_writes.setdefault(rid, []).append(w)
    for x in f.view.of("xref"):
        d = x.data
        if d.get("kind") not in ("read", "modify") or d.get("mn") in ("jmp", "jsr"):
            continue
        cells = [a for s, e in d.get("ranges") or [] for a in range(parse_hex(s), parse_hex(e))]
        if not cells or len(cells) > 2:
            continue
        site = parse_hex(d["site"])
        rid = f.routine_of(site)
        if rid is None:
            continue
        for reg in cells:
            dev = DEVICE_REGS.get(reg)
            if dev is None:
                continue
            sup = [x.id]
            if reg == JOY1_KEYS:
                writes = [w for c in sorted(_callees(f, rid)) for w in col_writes.get(c, [])]
                if any(w.data.get("values") != ["$FF"] for w in writes):
                    dev = "keyboard"
                    sup += [w.id for w in writes]
            add(dev, rid, d["site"], reg, sup)
    for e in f.view.of("edge"):
        d = e.data
        to = parse_hex(d["dst"])
        if d.get("external") and d.get("kind") in ("call", "jump") and to in KEYBOARD_CALLS:
            rid = f.routine_of(parse_hex(d["src"]))
            if rid is not None:
                add("kernal_keyboard", rid, d["src"], to, [e.id])
    out: list[dict[str, Any]] = []
    for (dev, rid), g in sorted(
        found.items(), key=lambda kv: (DEVICE_ORDER.index(kv[0][0]), parse_hex(kv[0][1][2:]))
    ):
        data: dict[str, Any] = {
            "device": dev,
            "routine": rid,
            "label": f.name(parse_hex(rid[2:])),
            "sites": sorted(g["sites"], key=parse_hex),
            "names": [kb_name(r) or hx(r) for r in sorted(g["regs"])],
        }
        if dev == "keyboard":
            writes = [w for c in sorted(_callees(f, rid)) for w in col_writes.get(c, [])]
            # (`$FF` selects no row: the scan's release, not a row)
            rows = {v for w in writes for v in w.data.get("values") or []} - {"$FF"}
            data["rows"] = sorted(rows)
            data["rows_unknown"] = any(not w.data.get("values") for w in writes)
        out.append(f.row("device", data, g["sup"], rule=True))
    out += _input_scripts(f)
    return out


def _input_scripts(f: Facts) -> list[dict[str, Any]]:
    """Per input script of the profile, the routines that ran under it but not when idle."""
    profs = f.view.of("run_profile")
    runs = {p.data["script"]: p for p in f.view.of("profile_run")}
    if "idle" not in runs:
        return []
    out: list[dict[str, Any]] = []
    for script in sorted(runs):
        if script == "idle":
            continue
        only = [
            p
            for p in profs
            if (p.data["scripts"].get(script) or {}).get("ran")
            and not (p.data["scripts"].get("idle") or {}).get("ran")
        ]
        if not only:
            continue
        rids = [p.data["routine"] for p in only]
        data = {
            "script": script,
            "routines": rids,
            "labels": [f.name(parse_hex(r[2:])) for r in rids],
        }
        sup = [p.id for p in only] + [runs[script].id, runs["idle"].id]
        out.append(f.row("input_script", data, sup, rule=True))
    return out


# ---- system calls --------------------------------------------------------------------------


def call_rows(f: Facts) -> list[dict[str, Any]]:
    groups: dict[int, list[Record]] = {}
    for e in f.view.of("edge"):
        d = e.data
        rom = str(d.get("rom") or "")
        if not d.get("external") or rom.removeprefix("maybe_") not in ("kernal", "basic"):
            continue
        groups.setdefault(parse_hex(d["dst"]), []).append(e)
    out: list[dict[str, Any]] = []
    for dst, es in groups.items():
        sym = next((e.data["symbol"] for e in es if e.data.get("symbol")), None) or kb_name(dst)
        callers = sorted(
            {r for e in es if (r := f.routine_of(parse_hex(e.data["src"]))) is not None},
            key=lambda r: parse_hex(r[2:]),
        )
        data = {
            "addr": hx(dst),
            "name": sym,
            "rom": str(es[0].data["rom"]).removeprefix("maybe_"),
            "sites": len({e.data["src"] for e in es}),
            "kinds": sorted({str(e.data["kind"]) for e in es}),
            "callers": callers,
            "labels": [f.name(parse_hex(r[2:])) for r in callers],
            "possible": all(str(e.data["rom"]).startswith("maybe_") for e in es),
        }
        out.append(f.row("call", data, [e.id for e in es]))
    out.sort(key=lambda r: (-r["sites"], parse_hex(r["addr"])))
    return out


# ---- text ----------------------------------------------------------------------------------


def text_rows(f: Facts) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    told: set[str] = set()
    for t in f.view.of("text_value"):
        told.add(str(t.data.get("object")))
        for s in t.data.get("strings") or []:
            text = str(s.get("text", ""))
            data = {
                "start": s["start"],
                "bytes": parse_hex(s["end"]) - parse_hex(s["start"]),
                "encoding": s.get("encoding"),
                "text": text[:TEXT_CUT],
                "cut": len(text) > TEXT_CUT,
                "rendered": s.get("rendered"),
            }
            out.append(f.row("string", data, [t.id]))
    for o in f.view.of("object"):
        if o.data.get("kind") == "screen_text" and o.id not in told:
            s, e = parse_hex(o.data["start"]), parse_hex(o.data["end"])
            data = {"start": hx(s), "bytes": e - s, "encoding": "screen", "text": None}
            out.append(f.row("screen_text", data, [o.id]))
    # strings that render as text first (`text_values`), then screens and byte strings;
    # longest first in each
    out.sort(key=lambda r: (r.get("rendered") != "text", -r["bytes"], parse_hex(r["start"])))
    return out


# ---- control -------------------------------------------------------------------------------


def _loop_ins(f: Facts, lp: Record) -> list[int]:
    return sorted(
        parse_hex(a) for b in lp.data.get("blocks", []) for a in f.blocks.get(b, {}).get("ins", [])
    )


def _main_loop(f: Facts) -> tuple[Record, list[str]] | None:
    """D5: the loop most mainline routines are steady in, else an `entry_in_loop` loop, else
    the largest loop of a program entry's routine."""
    loops = f.view.map("loop")
    named: dict[str, list[str]] = {}
    inside: dict[str, list[str]] = {}
    for c in f.contexts.values():
        why = c.data.get("why") or {}
        if c.data.get("side") == "irq" or why.get("loop") not in loops:
            continue
        if why.get("reason") == "loop":
            named.setdefault(why["loop"], []).append(c.id)
        elif why.get("reason") == "entry_in_loop":
            inside.setdefault(why["loop"], []).append(c.id)
    program = {f"r:{e.data['addr']}" for e in f.view.of("entry") if e.data.get("kind") == "program"}

    def best(cands: dict[str, list[str]]) -> tuple[Record, list[str]] | None:
        if not cands:
            return None
        lid = min(
            cands,
            key=lambda i: (
                -len(cands[i]),
                loops[i].data.get("routine") not in program,
                parse_hex(loops[i].data["header"]),
            ),
        )
        return loops[lid], sorted(cands[lid])

    got = best(named) or best(inside)
    if got is not None:
        return got
    own = [lp for lp in loops.values() if lp.data.get("routine") in program]
    if not own:
        return None
    lp = min(own, key=lambda x: (-len(x.data.get("blocks", [])), parse_hex(x.data["header"])))
    return lp, []


def control_rows(f: Facts) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    main = _main_loop(f)
    if main is not None:
        lp, steady = main
        calls = []
        for b in sorted(lp.data.get("blocks", []), key=parse_hex):
            blk = f.blocks.get(b, {})
            for t in blk.get("calls", []):
                ins = blk.get("ins", [])
                a = parse_hex(t)
                calls.append({"site": ins[-1] if ins else b, "target": t,
                              "label": f.name(a) or kb_name(a)})  # fmt: skip
        data = {
            "loop": lp.id,
            "header": lp.data["header"],
            "routine": lp.data.get("routine"),
            "label": f.name(parse_hex(lp.data["header"])),
            "calls": calls,
            "steady": len(steady),
        }
        out.append(f.row("main_loop", data, [lp.id, *steady], rule=True))
    out += _handshakes(f)
    sms = sorted(
        f.view.of("state_machine"),
        key=lambda s: (-len(s.data.get("states") or []), s.data.get("cell") or "", s.id),
    )
    for sm in sms:
        d = sm.data
        states = [
            {**s, "label": f.name(parse_hex(s["target"]))} if s.get("target") else dict(s)
            for s in d.get("states") or []
        ]
        data = {
            "cell": d.get("cell"),
            "cell_label": f.name(parse_hex(d["cell"])) if d.get("cell") else None,
            "form": d.get("form"),
            "table": d.get("table"),
            "states": states,
            "sites": d.get("sites", []),
        }
        out.append(f.row("state_machine", data, [sm.id]))
    out += _algorithms(f)
    out += _busiest(f)
    return out


def _algorithms(f: Facts) -> list[dict[str, Any]]:
    """One row for the known algorithms matched (`algorithm_match`), by algorithm."""
    recs = sorted(f.view.of("algorithm_match"), key=lambda m: (m.data["algorithm"], m.id))
    if not recs:
        return []
    matches = [
        {
            "algorithm": m.data["algorithm"],
            "variant": m.data["variant"],
            "at": m.data["at"],
            "routine": m.data["routine"],
            "label": f.name(parse_hex(m.data["routine"][2:])),
        }
        for m in recs
    ]
    return [f.row("known_algorithms", {"matches": matches}, [m.id for m in recs])]


def _handshakes(f: Facts) -> list[dict[str, Any]]:
    """Cells a handler writes (`irq_cells`) from code only the handler runs (`side: irq`), by
    a store to the cell itself, that a loop the main line runs tests or compares, the loop
    itself not writing them."""
    loop_at: dict[int, list[str]] = {}
    loop_sites: dict[str, set[int]] = {}
    for lp in f.view.of("loop"):
        ctx = f.contexts.get(str(lp.data.get("routine")))
        if ctx is None or ctx.data.get("side") == "irq":
            continue
        loop_sites[lp.id] = set(_loop_ins(f, lp))
        for a in loop_sites[lp.id]:
            loop_at.setdefault(a, []).append(lp.id)
    profiles = f.view.map("cell_profile")
    found: dict[str, dict[str, Any]] = {}
    for ic in f.view.of("irq_cells"):
        roots = ic.data.get("roots", [])
        for cell, w in sorted((ic.data.get("cells") or {}).items()):
            prof = profiles.get(f"cell_profile:{cell}")
            if prof is None:
                continue
            # the sites that write the cell itself (an indexed store's wide reach is not one)
            stores = {parse_hex(s) for ss in (prof.data.get("stores") or {}).values() for s in ss}
            stores |= {parse_hex(s) for s in prof.data.get("unknown_stores") or []}
            stores |= {parse_hex(s) for ss in (prof.data.get("ops") or {}).values() for s in ss}
            writers = [
                s for s in w.get("writers") or [] if parse_hex(s) in stores and _irq_only(f, s)
            ]
            if not writers:
                continue
            sites = set(prof.data.get("tests") or [])
            sites |= {s for ss in (prof.data.get("compares") or {}).values() for s in ss}
            waits: dict[str, list[str]] = {}
            for s in sites:
                for lid in loop_at.get(parse_hex(s), []):
                    if not loop_sites[lid] & stores:
                        waits.setdefault(s, []).append(lid)
            if not waits:
                continue
            g = found.setdefault(cell, {"writers": set(), "handlers": set(), "sup": set()})
            g["writers"].update(writers)
            g["handlers"].update(roots)
            g["waits"] = sorted(waits, key=parse_hex)
            g["loops"] = sorted({lid for ls in waits.values() for lid in ls})
            g["sup"].update([ic.id, prof.id, *g["loops"]])
    out = []
    for cell, g in sorted(found.items(), key=lambda kv: parse_hex(kv[0])):
        data = {
            "cell": cell,
            "label": f.name(parse_hex(cell)),
            "writers": sorted(g["writers"], key=parse_hex),
            "handlers": sorted(g["handlers"], key=parse_hex),
            "waits": g["waits"],
            "loops": g["loops"],
        }
        out.append(f.row("handshake", data, g["sup"], rule=True))
    return out


def _irq_only(f: Facts, site: str) -> bool:
    """A site in a routine only an interrupt handler runs."""
    rid = f.routine_of(parse_hex(site))
    ctx = f.contexts.get(rid) if rid is not None else None
    return ctx is not None and ctx.data.get("side") == "irq"


def _busiest(f: Facts) -> list[dict[str, Any]]:
    """The routines the profile saw active in the most frames (all scripts summed)."""
    profs = f.view.of("run_profile")
    ran = [p for p in profs if any(s.get("ran") for s in p.data["scripts"].values())]
    if not profs:
        return []

    def frames(p: Record) -> int:
        return sum(int(s.get("frames_active") or 0) for s in p.data["scripts"].values())

    top = sorted(ran, key=lambda p: (-frames(p), p.data["routine"]))[:BUSIEST]
    data = {
        "ran": len(ran),
        "routines": len(profs),
        "busiest": [
            {"routine": p.data["routine"], "label": f.name(parse_hex(p.data["routine"][2:])),
             "frames": frames(p)}
            for p in top
        ],
    }  # fmt: skip
    runs = [r.id for r in f.view.of("profile_run")]
    return [f.row("seen_running", data, [p.id for p in top] + runs, rule=True)]
