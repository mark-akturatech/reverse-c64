"""The data packet: what one data group's answer may depend on.

Facts with the tools' names (the variable packet's `tool_named` facts), so a packet is the same
whether or not an analysis ran since drafts were written; the overview, terminology, the brief
(outside the key) and the leads that meet the accessors' words; the program's colour-register
and colour RAM stores and its VIC modes; then per object its extent, static kind, bounds,
layout, static preview, strings, bytes as pictures or hex, every access site, address loads, VIC
facts, copies, streams, runs and the tool's cut-content candidates. Never the group's own
semantics records and never the workspace name. No caps.
"""

from __future__ import annotations

from typing import Any

from rc64.ai import (
    arrays,
    data_cut,
    data_groups,
    data_kb,
    names_wanted,
    routine_packet,
    var_packet,
)
from rc64.ai.overview_packet import _scrub
from rc64.analyze.util import hx, parse_hex
from rc64.facts import Facts
from rc64.render import preview_text
from rc64.semantics import name_against
from rc64.semantics.shown import for_packet
from rc64.store.records import Record
from rc64.store.workspace import Workspace

TASK = "data"
PROMPT_VERSION = "data/1"
HEAD = (
    "Cite fact ids as rc64 prints them: d:$XXXX (the object), layout:d:$XXXX, preview:d:$XXXX, "
    "text_value:d:$XXXX, ins:$XXXX (any instruction), xref:$XXXX (keyed by the accessing "
    "instruction), imm_link:$XXXX, r:$XXXX, and unknowns ids, `overview`, `research:N` or "
    "`kb:<what you looked up>`. Routine names are drafts and leads are hypotheses, not facts."
)
COLOUR_REGS = range(0xD020, 0xD02F)
COLOUR_RAM = range(0xD800, 0xDC00)
KERNAL_COLOUR = 0x0286
GLYPHS_PER_ROW = 8
HEX_ROW = 16
REG = {"sta": "A", "stx": "X", "sty": "Y"}


def own_keys(g: data_groups.Group) -> set[str]:
    return {o.oid for o in g.objects}


def colour_target(a: int) -> bool:
    return a in COLOUR_REGS or a in COLOUR_RAM or a == KERNAL_COLOUR


def stored_value(facts: Facts, site: int, mn: str) -> str | None:
    """The value a store writes, as the state before it gives the stored register."""
    st = data_groups.records(facts).get(f"state:{hx(site)}")
    reg = REG.get(mn)
    if st is None or reg is None:
        return None
    v = (st.data.get("state") or {}).get(reg)
    return str(v) if v is not None else None


def copied_bytes(facts: Facts, c: Any) -> dict[int, int | None]:
    """Target address -> the byte a copy puts there: the source byte as loaded, None when the
    source is not in the image or some instruction writes it (its value is then not known)."""
    d = c.data
    s0, s1, d0 = parse_hex(d["src"]), parse_hex(d["src_end"]), parse_hex(d["dst"])
    written = any(lo < s1 and s0 < hi for x in facts.of("xref")
                  if x.data.get("kind") in ("write", "modify")
                  for lo, hi in data_groups.direct_spans(facts, x))  # fmt: skip
    return {d0 + i: None if written or not facts.image.loaded(s0 + i) else facts.image.read(s0 + i)
            for i in range(s1 - s0)}  # fmt: skip


def colour_stores(facts: Facts) -> list[dict[str, Any]]:
    """Every store whose target is a colour register, colour RAM or the KERNAL text colour."""
    spans = data_groups._code_spans(facts)
    out = []
    for x in facts.of("xref"):
        d = x.data
        if d.get("kind") != "write" or d["mode"] in ("imm", "rel"):
            continue
        rs = data_groups.direct_spans(facts, x)
        if not any(colour_target(a) for lo, hi in rs for a in (lo, hi - 1)):
            continue
        site = parse_hex(d["site"])
        if not data_groups.real_code(spans, site):
            continue
        out.append({"site": site, "mn": d["mn"], "mode": d["mode"], "ranges": rs,
                    "value": stored_value(facts, site, d["mn"])})  # fmt: skip
    return sorted(out, key=lambda s: s["site"])


def _range(rs: list[tuple[int, int]]) -> str:
    return ", ".join(hx(lo) if hi - lo == 1 else f"{hx(lo)}-{hx(hi - 1)}" for lo, hi in rs)


def colour_lines(facts: Facts, pk: Any, lst: Any, sem: dict[str, Any],
                 tool: dict[int, str]) -> list[str]:  # fmt: skip
    stores = colour_stores(facts)
    out = [f"## colour registers ({len(stores)} stores to $D020-$D02E, colour RAM or $0286; "
           "the value is the stored register's as the state gives it)"]  # fmt: skip
    for s in stores:
        who = ", ".join(f"{r} {var_packet.routine_name(sem, tool, r)}"
                        for r in pk.owners(s["site"])) or "no routine"  # fmt: skip
        out.append(f"{hx(s['site'])} {s['mn']} {_range(s['ranges'])} value "
                   f"{s['value'] or '?'} in {who} [ins:{hx(s['site'])}]")  # fmt: skip
        out += lst.excerpt(s["site"])
    copies = 0
    for c in facts.of("copy"):
        d0, d1 = parse_hex(c.data["dst"]), parse_hex(c.data["dst_end"])
        if any(colour_target(a) for a in (d0, d1 - 1)):
            got = copied_bytes(facts, c)
            vals = ", ".join(f"{hx(a)}=" + ("?" if v is None else f"${v:02X}")
                             for a, v in sorted(got.items()))  # fmt: skip
            out.append(
                f"copy {c.data['src']}-{hx(parse_hex(c.data['src_end']) - 1)} to "
                f"{hx(d0)}-{hx(d1 - 1)} at {', '.join(c.data.get('sites', []))} [{c.id}]; "
                f"bytes copied (as loaded; ? = also written at run time): {vals}"
            )
            copies += 1
    if not stores and not copies:
        out.append("none")
    return out


def vic_lines(facts: Facts) -> list[str]:
    rs = sorted(facts.of("vic_layout_fact"), key=lambda r: r.id)
    out = [f"## vic modes ({len(rs)} layouts the program sets)"]
    for r in rs:
        d = r.data
        mode = (
            ("bitmap " if d.get("bitmap_mode") else "text ")
            + ("multicolour" if d.get("mcm") else "hires")
            + (" ecm" if d.get("ecm") else "")
        )
        out.append(f"bank {d.get('bank')} screen {d.get('screen')} charset {d.get('charset')}"
                   f"{' (ROM)' if d.get('charset_rom') else ''} bitmap {d.get('bitmap')}: {mode}; "
                   f"{', '.join(d.get('contexts') or [])}; set at {', '.join(d.get('sites') or [])}"
                   f" [{r.id}]")  # fmt: skip
    if not rs:
        out.append("none")
    return out


# ---- the bytes -------------------------------------------------------------------------------


def _row(v: int) -> str:
    return "".join("#" if v & (0x80 >> b) else "." for b in range(8))


def sprite_lines(read: Any, s: int, e: int, stride: int) -> list[str]:
    out = []
    for n, f0 in enumerate(range(s, e, stride)):
        out.append(f"frame {n} at {hx(f0)}:")
        for r in range(21):
            a = f0 + r * 3
            if a + 3 > min(e, f0 + stride):
                break
            out.append(f"  +{r * 3:02d} {''.join(_row(read(a + k)) for k in range(3))}")
    return out


def glyph_lines(read: Any, s: int, e: int) -> list[str]:
    out = []
    count = (e - s) // 8
    for g0 in range(0, count, GLYPHS_PER_ROW):
        g1 = min(count, g0 + GLYPHS_PER_ROW)
        out.append(f"glyphs {g0}-{g1 - 1} at {hx(s + g0 * 8)}:")
        for r in range(8):
            out.append("  " + " ".join(_row(read(s + g * 8 + r)) for g in range(g0, g1)))
    if (e - s) % 8:
        out += hex_lines(read, s + count * 8, e)
    return out


def hex_lines(read: Any, s: int, e: int) -> list[str]:
    return [f"  {hx(a)}  " + " ".join(f"{read(x):02X}" for x in range(a, min(e, a + HEX_ROW)))
            for a in range(s, e, HEX_ROW)]  # fmt: skip


def shapes_in(facts: Facts, s: int, e: int) -> list[Record]:
    return [v for v in facts.of("vic_sprite")
            if any(s <= parse_hex(x) < e for x in v.data.get("shapes") or [])]  # fmt: skip


def copies_of(facts: Facts, s: int, e: int) -> list[tuple[Record, int]]:
    """Copies whose source lies over the object, with the destination of the object's start."""
    out = []
    for c in facts.of("copy"):
        a, b = parse_hex(c.data["src"]), parse_hex(c.data["src_end"])
        if a < e and s < b:
            out.append((c, parse_hex(c.data["dst"]) + s - a))
    return out


def layouts_in(facts: Facts, s: int, e: int) -> list[tuple[Record, str]]:
    """VIC layouts whose charset, screen or bitmap lies in the object or a copy of it."""
    spans = [(s, e)] + [(d, d + e - s) for _c, d in copies_of(facts, s, e)]
    out = []
    for r in facts.of("vic_layout_fact"):
        for what in ("charset", "screen", "bitmap"):
            v = r.data.get(what)
            if isinstance(v, str) and v.startswith("$") and any(
                    a <= parse_hex(v) < b for a, b in spans):  # fmt: skip
                out.append((r, what))
    return out


def byte_lines(facts: Facts, ob: data_groups.Obj, preview: dict[str, Any] | None) -> list[str]:
    read = facts.image.read
    if not all(facts.image.loaded(a) for a in range(ob.start, ob.end)):
        return ["bytes: not in the loaded image (RAM the program fills at run time)"]
    gen = (preview or {}).get("generator")
    if gen == "sprites" or shapes_in(facts, ob.start, ob.end):
        stride = int((preview or {}).get("stride") or 64)
        return [
            f"bytes as sprite frames (stride {stride}; `#` a set bit, multicolour pairs "
            "read two bits at a time):",
            *sprite_lines(read, ob.start, ob.end, stride),
        ]
    if gen == "charset" or any(w == "charset" for _r, w in layouts_in(facts, ob.start, ob.end)):
        return ["bytes as 8x8 glyphs (`#` a set bit):", *glyph_lines(read, ob.start, ob.end)]
    return ["bytes:", *hex_lines(read, ob.start, ob.end)]


# ---- one object -----------------------------------------------------------------------------


def _bounds(d: dict[str, Any]) -> str:
    b = d.get("bounds") or {}
    parts = []
    for end in ("start", "end"):
        x = b.get(end) or {}
        by = " ".join(x.get("by") or [])
        parts.append(f"{end} {x.get('basis', '?')}" + (f" ({by})" if by else ""))
    return "; ".join(parts)


def _layout(r: Record | None) -> str:
    if r is None:
        return "none"
    rows = []
    for x in r.data.get("rows", []):
        extra = "".join(f" {x[k]}" for k in ("mode", "encoding") if x.get(k))
        rows.append(f"{x.get('repeat', 1)}x{x['bytes']} {x['format']}{extra}")
    return ", ".join(rows) + f" (from {r.data.get('source', 'none')})"


def _preview(p: dict[str, Any] | None) -> str:
    if not p:
        return "none"
    cols = ", ".join(f"{k} {v['value']}{' (assumed)' if v.get('assumed') else ''}"
                     for k, v in (p.get("colours") or {}).items())  # fmt: skip
    src = ", ".join(f"{k} {preview_text.source(v)}" for k, v in (p.get("sources") or {}).items())
    if p.get("runs"):
        runs = "; ".join(preview_text.runs(p))
        more = f"; drawn with {p['drawn_in']}" if p.get("drawn_in") else ""
        return f"{p['generator']} count {p.get('count')}; {runs}; colours {cols or '-'}{more}"
    return (f"{p['generator']} stride {p.get('stride')} count {p.get('count')} mode "
            f"{p.get('mode')}; colours {cols or '-'}" + (f"; drawn with {src}" if src else "")
            + (f"; assumed {', '.join(p['assumed'])}" if p.get("assumed") else ""))  # fmt: skip


def site_lines(facts: Facts, pk: Any, lst: Any, sem: dict[str, Any], tool: dict[int, str],
               ob: data_groups.Obj) -> list[str]:  # fmt: skip
    xs = data_groups.access_sites(facts, ob.start, ob.end)
    out = [f"accessed at ({len(xs)} sites):"]
    for x in xs:
        d = x.data
        a = parse_hex(d["site"])
        who = ", ".join(f"{r} {var_packet.routine_name(sem, tool, r)}" for r in pk.owners(a))
        idx = ""
        if d.get("index"):
            vals = data_cut.index_values(facts, x)
            shown = ("{" + ",".join(f"${v:02X}" for v in sorted(vals)) + "}") if vals else "?"
            idx = f"; index {d['index']} in {shown}" + (
                f" [{d['loop_index']}]" if d.get("loop_index") else ""
            )
        out.append(f"  in {who or 'no routine'}: {d['kind']} {d['mode']}{idx} [xref:{hx(a)}]")
        out += lst.excerpt(a)
    may = data_groups.access_sites(facts, ob.start, ob.end, maybe=True)
    if may:
        out.append(f"may also be reached by {len(may)} accesses whose operand names another "
                   "place and whose index is unknown: "
                   + ", ".join(f"{x.data['site']} {x.data['mn']} {x.data['base']},{x.data['index']}"
                               for x in may))  # fmt: skip
    for r in data_groups.address_loads(facts, ob.start, ob.end):
        a = parse_hex(r.data["site"])
        who = ", ".join(f"{x} {var_packet.routine_name(sem, tool, x)}" for x in pk.owners(a))
        out.append(
            f"  address {r.data['target']} ({r.data['half']} byte) loaded into pointer "
            f"{r.data.get('pointer')} in {who or 'no routine'} [{r.id}]"
        )
        out += lst.excerpt(a)
    return out


def related_lines(facts: Facts, ob: data_groups.Obj) -> list[str]:
    out = []
    for v in shapes_in(facts, ob.start, ob.end):
        d = v.data
        frames = sorted({(parse_hex(x) - ob.start) // 64 for x in d.get("shapes") or []
                         if ob.start <= parse_hex(x) < ob.end})  # fmt: skip
        out.append(
            f"sprite pointer {d['addr']} (slot {d.get('slot')}) set at {d['site']} shows "
            f"{', '.join(d.get('shapes') or [])} (frames {frames}); multicolour "
            f"{d.get('multicolour')} [{v.id}]"
        )
    for r, what in layouts_in(facts, ob.start, ob.end):
        out.append(
            f"the VIC reads its {what} here (or from a copy of it): {r.data.get('bank')} "
            f"screen {r.data.get('screen')} charset {r.data.get('charset')}, multicolour "
            f"{r.data.get('mcm')} [{r.id}]"
        )
    for c, dst in copies_of(facts, ob.start, ob.end):
        out.append(
            f"copied: {c.data['src']}-{hx(parse_hex(c.data['src_end']) - 1)} to "
            f"{c.data['dst']} (this object's start lands at {hx(dst)}) at "
            f"{', '.join(c.data.get('sites', []))} [{c.id}]"
        )
    for c in facts.of("copy"):
        a, b = parse_hex(c.data["dst"]), parse_hex(c.data["dst_end"])
        if a < ob.end and ob.start < b:
            out.append(
                f"filled by a copy from {c.data['src']} at "
                f"{', '.join(c.data.get('sites', []))} [{c.id}]"
            )
    for s in facts.of("stream_object"):
        if parse_hex(s.data["start"]) < ob.end and ob.start < parse_hex(s.data["end"]):
            out.append(
                f"stream {s.data['start']}-{s.data['end']} of {s.data.get('table')} "
                f"(walks {', '.join(s.data.get('walks') or [])}) [{s.id}]"
            )
    for t in facts.of("trace_access"):
        if parse_hex(t.data["start"]) < ob.end and ob.start < parse_hex(t.data["end"]):
            out.append(
                f"runs {t.data['access']} {t.data['start']}-{t.data['end']} "
                f"({', '.join(t.data.get('runs') or [])}; {t.data.get('evidence')}) "
                f"[{t.id}]"
            )
    return out


def command_lines(facts: Facts, g: data_groups.Group) -> list[str]:
    """The command tables whose streams lie in the group: their byte meanings as the tools
    walked them (the handler of each command byte)."""
    tabs = set()
    for s in facts.of("stream_object"):
        if any(parse_hex(s.data["start"]) < o.end and o.start < parse_hex(s.data["end"])
               for o in g.objects):  # fmt: skip
            tabs.add(s.data.get("table"))
    out = []
    for t in sorted(x for x in tabs if x):
        r = data_groups.records(facts).get(t)
        if r is None:
            continue
        out.append(f"## command table {t} (fetched by {r.data.get('fetch', {}).get('routine')})")
        for c in r.data.get("commands", []):
            v = c.get("value")
            byte = f"${int(v):02X}" if isinstance(v, int) else "any other"
            out.append(
                f"{byte}: handler {c.get('handler')}, {c.get('args', 0)} argument bytes, "
                f"{c.get('effect')}, then {', '.join(c.get('continues', []))}"
            )
    return out


def object_lines(facts: Facts, pk: Any, lst: Any, sem: dict[str, Any], tool: dict[int, str],
                 ob: data_groups.Obj) -> list[str]:  # fmt: skip
    by = data_groups.records(facts)
    o = by[ob.oid]
    p = by.get(f"preview:{ob.oid}")
    pd = p.data if p is not None else None
    out = [f"## object {hx(ob.start)}-{hx(ob.end - 1)}  tool name {tool.get(ob.start, '-')}  "
           f"kind {ob.kind}  {ob.end - ob.start} bytes  {o.authority}  [{ob.oid}]",
           f"bounds: {_bounds(o.data)}",
           f"layout: {_layout(by.get(f'layout:{ob.oid}'))} [layout:{ob.oid}]",
           f"static preview: {_preview(pd)}" + (f" [preview:{ob.oid}]" if pd else "")]  # fmt: skip
    tv = by.get(f"text_value:{ob.oid}")
    for s in tv.data.get("strings", []) if tv is not None else []:
        out.append(
            f"text {s['start']}-{s['end']} ({s.get('encoding')}, terminator "
            f"{s.get('terminator')}): {s.get('text')!r} [text_value:{ob.oid}]"
        )
    out += byte_lines(facts, ob, pd)
    nxt = by.get(f"u:{hx(ob.end)}")
    if nxt is not None and nxt.data.get("class") == "unknown":
        e = parse_hex(nxt.data["end"])
        shown = " ".join(f"{facts.image.read(a):02X}" for a in range(ob.end, e)
                         if facts.image.loaded(a))  # fmt: skip
        out.append(
            f"followed by unclassified bytes {hx(ob.end)}-{hx(e - 1)}: {shown} "
            f"[{nxt.id}] (more entries of this table, a terminator, or other data)"
        )
    out += site_lines(facts, pk, lst, sem, tool, ob)
    out += related_lines(facts, ob)
    cut = data_cut.candidate_lines(facts, ob)
    out += [f"cut-content candidates (tool): {len(cut)}", *(f"  {c}" for c in cut)]
    return out


def stream_readers(facts: Facts, pk: Any, g: data_groups.Group) -> set[str]:
    """The routines that walk the group's command streams (through a pointer, so no access site
    names the object): the owners of the reads a stream record rests on."""
    out: set[str] = set()
    for st in facts.of("stream_object"):
        s0, s1 = parse_hex(st.data["start"]), parse_hex(st.data["end"])
        if not any(o.start < s1 and s0 < o.end for o in g.objects):
            continue
        for x in st.supports:
            if x.startswith("xref:"):
                out |= set(pk.owners(parse_hex(x[5:])))
    return out


def build(ws: Workspace, facts: Facts, gid: str) -> str:
    """The packet text for one data group."""
    g = data_groups.group_of(facts, gid)
    mine = own_keys(g)
    sem = {k: v for k, v in for_packet(facts).items() if k not in mine}
    bare, pk, lst = var_packet._shared(ws, facts)
    tool = bare.labels()
    words: set[str] = set()
    for ob in g.objects:
        for r in ob.users:
            rec = sem.get(r) or {}
            words |= routine_packet.sig_words(
                f"{str(rec.get('label', '')).replace('_', ' ')} {rec.get('purpose', '')}"
            )
    brief = routine_packet.brief_lines(sem)
    n = len(g.objects)
    cells = {a for o in g.objects for a in range(o.start, o.end)}
    wanted = names_wanted.lines(bare, g, pk.owners, lambda r: var_packet.routine_name(sem, tool, r))
    lines = [
        f"# rc64 data packet ({names_wanted.VERSION if wanted else PROMPT_VERSION}): "
        f"{g.gid} ({n} object{'s' if n != 1 else ''}: "
        f"{', '.join(f'{hx(o.start)}-{hx(o.end - 1)}' for o in g.objects)})",
        HEAD, "", *var_packet.program_lines(sem), "",
        *routine_packet.terminology_lines(ws), "", *brief, *([""] if brief else []),
        *routine_packet.lead_lines(sem, words, cells),
        "", *colour_lines(bare, pk, lst, sem, tool), "", *vic_lines(bare),
    ]  # fmt: skip
    cmds = command_lines(bare, g)
    if cmds:
        lines += ["", *cmds]
    lines += name_against.section(facts.semantics, mine)
    recs = arrays.lines(bare, [(o.start, o.end) for o in g.objects])
    if recs:
        lines += ["", *recs[:-1]]
    if wanted:
        lines += ["", *wanted]
    users = sorted({r for o in g.objects for r in o.users} | stream_readers(bare, pk, g))
    lines += ["", *data_kb.lines(bare, users, sem, tool)]
    for ob in g.objects:
        lines += ["", *object_lines(bare, pk, lst, sem, tool, ob)]
    lines += var_packet.place_lines("\n".join(lines), sem, tool)
    return _scrub("\n".join(lines) + "\n", ws)


def key(text: str) -> str:
    from rc64.ai import answers  # noqa: PLC0415

    return answers.key(TASK, routine_packet.keyed(text), version(text))


def version(text: str) -> str:
    """The prompt version a packet is asked under (`names_wanted`)."""
    return names_wanted.version(text, PROMPT_VERSION)
