"""The data answer: its schema and the free checks run before any write.

An answer settles every object of one data group: `label`, `purpose` and a house-style data
`header`; the `kind`; for graphics the `mode`, the `colours` (each with the stores that set it),
the `charset` a screen is drawn with, its row `width` and animation `frames`; for strings
whether the `text` is shown; for tables the `elements` (count, stride, what an index selects, a
game variable); a decoded `format` (byte values and their meanings) and `cut` content, each with
the ids it rests on. Labels, purposes and headers go through `rc64 set`'s validators in one pass.
"""

from __future__ import annotations

import copy
import re
from typing import Any

from rc64.ai import arrays, data_groups, names_wanted
from rc64.ai.overview import Finding, schema_findings
from rc64.ai.routines import FINDING_KINDS, cite_kind
from rc64.ai.var_check import ROLES
from rc64.analyze.util import hx, parse_hex
from rc64.facts import Facts
from rc64.semantics import setter
from rc64.store.workspace import Workspace

S, SN = "str", "str?"
KINDS = ("sprites", "charset", "bitmap", "screen", "colours", "text", "table", "state", "pointers",
         "music", "sound", "stream", "code", "unused", "other")  # fmt: skip
GRAPHICS = {"sprites": "sprites", "charset": "charset", "bitmap": "bitmap", "screen": "screen",
            "colours": "screen"}  # fmt: skip
MODES = ("hires", "multicolour", "ecm")
CUT_KINDS = ("text_never_shown", "entries_never_indexed", "never_read", "other")
ELEMENT_KINDS = ("table", "state", "pointers")
FORMAT_KINDS = ("music", "sound", "stream", "table")
NAME = re.compile(r"^[a-z][a-z0-9_]*$")
COLOUR_RAM = set(range(0xD800, 0xDC00)) | {0x0286}
# colour name -> the registers that set it, per generator
COLOUR_REGS: dict[str, dict[str, set[int]]] = {
    "sprites": {"background": {0xD021}, "sprite": set(range(0xD027, 0xD02F)),
                "multicolour0": {0xD025}, "multicolour1": {0xD026}},
    "charset": {"background": {0xD021}, "foreground": COLOUR_RAM, "multicolour1": {0xD022},
                "multicolour2": {0xD023}, "background3": {0xD024}},
    "screen": {"background": {0xD021}, "foreground": COLOUR_RAM, "multicolour1": {0xD022},
               "multicolour2": {0xD023}, "background3": {0xD024}},
    "bitmap": {"background": {0xD021}, "foreground": COLOUR_RAM},
}  # fmt: skip
MIN_SIZE = {"sprites": 63, "charset": 8, "bitmap": 8, "screen": 1, "colours": 1}
SCHEMA: dict[str, Any] = {
    "objects": [{"object": S, "label": S, "purpose": S, "header": S, "kind": ("enum", KINDS),
                 "cites": [S]}],
    "open_questions": [{"question": S, "cites": [S]}],
    "findings": [{"kind": ("enum", FINDING_KINDS), "text": S, "cites": [S]}],
}  # fmt: skip
OPTIONAL: dict[str, Any] = {"mode": None, "colours": {}, "charset": None, "width": None,
                            "frames": [], "text": None, "elements": None, "format": None,
                            "cut": []}  # fmt: skip


def normalise(answer: Any) -> Any:
    if not isinstance(answer, dict):
        return answer
    out = copy.deepcopy(answer)
    for o in out.get("objects") or []:
        if isinstance(o, dict):
            for k, v in OPTIONAL.items():
                if o.get(k) is None:
                    o[k] = copy.deepcopy(v)
    out.setdefault("open_questions", [])
    out.setdefault("findings", [])
    return out


def _schema(answer: Any) -> list[Finding]:
    out: list[Finding] = []
    if not isinstance(answer, dict):
        return [Finding("schema", "answer", "an object")]
    bare = {k: v for k, v in answer.items()}
    objs = answer.get("objects")
    if isinstance(objs, list):
        bare["objects"] = [{k: v for k, v in o.items() if k not in OPTIONAL}
                           if isinstance(o, dict) else o for o in objs]  # fmt: skip
    schema_findings(bare, SCHEMA, "", out)
    return out


def _int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _byte(v: Any) -> int | None:
    try:
        n = parse_hex(str(v)) if isinstance(v, str) else int(v)
    except (ValueError, TypeError):
        return None
    return n if 0 <= n <= 0xFF else None


def _stores(facts: Facts, cite: str) -> tuple[Any, int | None] | None:
    """(registers a cited store writes, the stored value when known), or for a copy (register ->
    byte copied there when known, None); None if the cite is neither."""
    from rc64.ai.data_packet import copied_bytes, stored_value  # noqa: PLC0415

    by = data_groups.records(facts)
    if cite.startswith("copy:") and cite in by:
        return copied_bytes(facts, by[cite]), None
    if not cite.startswith("ins:"):
        return None
    try:
        a = parse_hex(cite[4:])
    except ValueError:
        return None
    x = by.get(f"xref:{hx(a)}")
    if x is None or x.data.get("kind") not in ("write", "modify"):
        return None
    regs = {r for lo, hi in data_groups.direct_spans(facts, x) for r in range(lo, hi)}
    v = stored_value(facts, a, x.data["mn"])
    known = None
    if v and re.fullmatch(r"\$[0-9A-Fa-f]{2}", v):
        known = parse_hex(v)
    return regs, known


def _colours(o: dict[str, Any], i: int, gen: str, facts: Facts, out: list[Finding]) -> None:
    regs = COLOUR_REGS[gen]
    for name, c in o["colours"].items():
        where = f"objects[{i}].colours.{name}"
        if name not in regs:
            out.append(Finding("colour_unknown", where,
                               f"{gen} colours are {', '.join(regs)}"))  # fmt: skip
            continue
        if not isinstance(c, dict) or not _int(c.get("value")) or not 0 <= c["value"] <= 15 \
                or not isinstance(c.get("cites"), list) or not c["cites"]:  # fmt: skip
            out.append(Finding("schema", where, '{"value": 0-15, "cites": ["ins:$XXXX", ...]}'))
            continue
        setting = [(cite, got) for cite in c["cites"] if (got := _stores(facts, str(cite)))
                   and set(got[0]) & regs[name]]  # fmt: skip
        if not setting:
            out.append(Finding("colour_not_stored", where, "cite a store (ins:$XXXX) or copy "
                               f"that writes {name}'s register"))  # fmt: skip
            continue
        for cite, (r, known) in setting:
            if isinstance(r, dict):  # a copy: the bytes it puts in this colour's registers
                vals = [r[a] for a in sorted(regs[name]) if a in r]
                if None not in vals and not any(v & 15 == c["value"] for v in vals):
                    out.append(Finding("colour_value", where, f"{cite} copies "
                                       f"{', '.join(f'${v:02X}' for v in vals)} there, "
                                       f"not colour {c['value']}"))  # fmt: skip
                continue
            if known is not None and known & 15 != c["value"]:
                out.append(Finding("colour_value", where, f"{cite} stores ${known:02X} "
                                   f"(colour {known & 15}), not {c['value']}"))  # fmt: skip


def _charset_ok(ref: Any, facts: Facts, sem: dict[str, Any], answer: dict[str, Any]) -> bool:
    if ref in ("rom:upper", "rom:lower"):
        return True
    try:
        a = parse_hex(str(ref))
    except ValueError:
        return False
    for o in answer["objects"]:
        try:
            if parse_hex(str(o["object"])) == a and o["kind"] == "charset":
                return True
        except ValueError:
            continue
    rec = sem.get(f"d:{hx(a)}")
    view = rec.get("asset") if isinstance(rec, dict) else None
    if isinstance(view, dict) and view.get("by") == "ai-data":
        return view.get("kind") == "charset"
    obj = data_groups.records(facts).get(f"d:{hx(a)}")
    return obj is not None and obj.data.get("kind") == "charset"


def _frames(o: dict[str, Any], i: int, size: int, facts: Facts, out: list[Finding]) -> None:
    if not o["frames"]:
        return
    total = (size + 1) // 64 if o["kind"] == "sprites" else size // 8
    pre = facts.by_id().get(f"preview:d:{o['object']}")
    if o["kind"] == "sprites" and pre is not None and pre.data["generator"] == "sprites":
        total = max(total, int(pre.data["count"]))  # (frames of fewer bytes than a VIC block)
    used: set[int] = set()
    for j, f in enumerate(o["frames"]):
        ok = (isinstance(f, dict) and isinstance(f.get("label"), str) and _int(f.get("first"))
              and _int(f.get("count")) and f["count"] >= 1 and f["first"] >= 0
              and f["first"] + f["count"] <= total)  # fmt: skip
        mine = set(range(f["first"], f["first"] + f["count"])) if ok else set()
        if not ok or mine & used:
            out.append(
                Finding(
                    "frames_bad",
                    f"objects[{i}].frames[{j}]",
                    f"label, first and count inside 0..{total - 1}, not overlapping",
                )
            )
        used |= mine


def _elements(o: dict[str, Any], i: int, size: int, out: list[Finding]) -> None:
    e = o["elements"]
    where = f"objects[{i}].elements"
    if o["kind"] not in ELEMENT_KINDS:
        out.append(Finding("elements_bad", where, f"only on {', '.join(ELEMENT_KINDS)}"))
        return
    ok = (isinstance(e, dict) and _int(e.get("count")) and _int(e.get("stride"))
          and e["count"] >= 1 and e["stride"] >= 1 and e["count"] * e["stride"] <= size
          and isinstance(e.get("index"), str) and isinstance(e.get("meaning"), str))  # fmt: skip
    if not ok:
        out.append(Finding("elements_bad", where, f"count and stride with count * stride <= "
                           f"{size}, index and meaning as text"))  # fmt: skip
        return
    gv = e.get("game_variable")
    if gv is not None and (not isinstance(gv, dict) or gv.get("role") not in ROLES
                           or not isinstance(gv.get("text"), str)):  # fmt: skip
        out.append(Finding("schema", f"{where}.game_variable",
                           f"null or {{role: {', '.join(ROLES)}, text}}"))  # fmt: skip


def _format(o: dict[str, Any], i: int, names: dict[str, str], out: list[Finding]) -> None:
    f = o["format"]
    where = f"objects[{i}].format"
    if o["kind"] not in FORMAT_KINDS:
        out.append(Finding("format_bad", where, f"only on {', '.join(FORMAT_KINDS)}"))
        return
    if not isinstance(f, dict) or not isinstance(f.get("name"), str) or not NAME.match(
            f["name"]) or not isinstance(f.get("values"), list) or not f["values"]:  # fmt: skip
        out.append(Finding("format_bad", where, "name (lower snake case) and a list of values"))
        return
    me = f"d:{o['object']}"
    if names.get(f["name"], me) != me:
        out.append(Finding("format_bad", f"{where}.name", f"{f['name']!r} names another format"))
    names[f["name"]] = me
    seen = set()
    for j, v in enumerate(f["values"]):
        b = _byte(v.get("value")) if isinstance(v, dict) else None
        m = _byte(v.get("mask", "$FF")) if isinstance(v, dict) else None
        if b is None or m is None or not isinstance(v.get("meaning"), str) or (
                "args" in v and not _int(v["args"])):  # fmt: skip
            out.append(Finding("format_bad", f"{where}.values[{j}]",
                               'value "$XX", meaning, optional mask "$XX" and args'))  # fmt: skip
            continue
        if (b & m, m) in seen:
            out.append(Finding("format_bad", f"{where}.values[{j}]", "a value given twice"))
        seen.add((b & m, m))


def _cites(answer: dict[str, Any], facts: Facts, ws: Workspace, out: list[Finding]) -> None:
    ids = set(data_groups.records(facts))
    unknown_ids = {str(u.get("id")) for u in ws.read_unknowns() if u.get("id")}
    rs = (facts.semantics.get("_program") or {}).get("research")
    leads = len(rs.get("items", [])) if isinstance(rs, dict) else 0

    def bad(c: Any) -> bool:
        return cite_kind(str(c), ids, unknown_ids, leads) is None

    for name in ("objects", "open_questions", "findings"):
        for i, it in enumerate(answer[name]):
            lists = [("cites", it["cites"])]
            if name == "objects":
                lists += [(f"colours.{k}", c.get("cites") or []) for k, c in
                          it["colours"].items() if isinstance(c, dict)]  # fmt: skip
                lists += [(f"cut[{j}]", c.get("cites") or []) for j, c in enumerate(it["cut"])
                          if isinstance(c, dict)]  # fmt: skip
                for k in ("text", "format"):
                    if isinstance(it[k], dict):
                        lists.append((k, it[k].get("cites") or []))
            for where, cs in lists:
                for c in cs:
                    if bad(c):
                        out.append(Finding("unknown_cite", f"{name}[{i}].{where}",
                                           f"{c!r} is not a fact id, an unknowns id, overview, "
                                           "research:N or kb:..."))  # fmt: skip


def own_ids(facts: Facts, ob: data_groups.Obj) -> set[str]:
    out = {ob.oid, f"layout:{ob.oid}", f"preview:{ob.oid}", f"text_value:{ob.oid}"}
    for x in data_groups.access_sites(facts, ob.start, ob.end):
        out |= {f"ins:{x.data['site']}", x.id}
    out |= {r.id for r in data_groups.address_loads(facts, ob.start, ob.end)}
    return out


def edits(answer: dict[str, Any], facts: Facts) -> list[setter.Edit]:
    out: list[setter.Edit] = []
    for o in answer["objects"]:
        k = data_groups.key_of(facts, str(o["object"]))
        out += [("label", k, o["label"], None), ("purpose", k, o["purpose"], None),
                ("header", k, o["header"], None)]  # fmt: skip
    return out


def _object(o: dict[str, Any], i: int, ob: data_groups.Obj, facts: Facts, sem: dict[str, Any],
            answer: dict[str, Any], names: dict[str, str], out: list[Finding]) -> None:  # fmt: skip
    kind, size = o["kind"], ob.end - ob.start
    gen = GRAPHICS.get(kind)
    if gen is None and o["mode"] is not None:
        out.append(Finding("mode_not_graphics", f"objects[{i}].mode", f"{kind} has no mode"))
    if gen is not None:
        if o["mode"] not in MODES or (o["mode"] == "ecm" and gen != "screen" and kind != "charset"):
            out.append(
                Finding(
                    "mode_missing",
                    f"objects[{i}].mode",
                    "hires or multicolour (ecm only on charset and screen)",
                )
            )
        if size < MIN_SIZE[kind]:
            out.append(
                Finding(
                    "kind_size",
                    f"objects[{i}].kind",
                    f"{kind} needs at least {MIN_SIZE[kind]} bytes, it has {size}",
                )
            )
        if not isinstance(o["colours"], dict):
            out.append(Finding("schema", f"objects[{i}].colours", "an object"))
        else:
            _colours(o, i, gen, facts, out)
    elif o["colours"]:
        out.append(Finding("colour_unknown", f"objects[{i}].colours", f"{kind} has no colours"))
    if o["charset"] is not None and (gen != "screen" or not _charset_ok(o["charset"], facts, sem,
                                                                         answer)):  # fmt: skip
        out.append(
            Finding(
                "charset_unknown",
                f"objects[{i}].charset",
                "only on screen and colours: a charset object's $XXXX, rom:upper or rom:lower",
            )
        )
    if o["width"] is not None and (gen != "screen" or not _int(o["width"])
                                   or not 1 <= o["width"] <= 255):  # fmt: skip
        out.append(Finding("schema", f"objects[{i}].width", "cells per row, screen only"))
    if o["frames"] and kind not in ("sprites", "charset"):
        out.append(Finding("frames_bad", f"objects[{i}].frames", "only on sprites and charset"))
    elif isinstance(o["frames"], list):
        _frames(o, i, size, facts, out)
    t = o["text"]
    if t is not None and (kind != "text" or not isinstance(t, dict)
                          or not isinstance(t.get("shown"), bool)
                          or (t["shown"] is False and not t.get("cites"))):  # fmt: skip
        out.append(Finding("text_bad", f"objects[{i}].text", 'only on text: {"shown": true} or '
                           '{"shown": false, "cites": [...]}'))  # fmt: skip
    if o["elements"] is not None:
        # (a table may run on into the group's next objects: the static pass cuts per-side
        # tables at each indexed base; the answer's open question names the bounds)
        _elements(o, i, max(size, answer["_span"].get(o["object"], size)), out)
    if o["format"] is not None:
        _format(o, i, names, out)
    for j, c in enumerate(o["cut"] if isinstance(o["cut"], list) else [None]):
        if not isinstance(c, dict) or c.get("kind") not in CUT_KINDS or not isinstance(
                c.get("text"), str) or not c.get("cites"):  # fmt: skip
            out.append(Finding("cut_bad", f"objects[{i}].cut[{j}]",
                               f"kind ({', '.join(CUT_KINDS)}), text and cites"))  # fmt: skip
    if not own_ids(facts, ob) & set(o["cites"]):
        out.append(Finding("no_cite", f"objects[{i}]", "cite at least one of the object's own "
                           "records (d:, layout:, preview:, text_value:, an access site's "
                           "ins:/xref:, an imm_link:)"))  # fmt: skip


def check(answer: Any, facts: Facts, ws: Workspace, gid: str) -> list[Finding]:
    """Every free check; an empty list means the answer may be written."""
    answer = normalise(answer)
    out = _schema(answer)
    if out:
        return out
    g = data_groups.group_of(facts, gid)
    want = {hx(o.start): o for o in g.objects}
    got: list[str] = []
    for i, o in enumerate(answer["objects"]):
        try:
            got.append(hx(parse_hex(o["object"])))
            o["object"] = got[-1]
        except ValueError:
            out.append(Finding("extra_object", f"objects[{i}].object", f"{o['object']!r}"))
    for a in sorted(set(want) - set(got)):
        out.append(Finding("missing_object", "objects", f"{a} of {g.gid} is not described"))
    for a in sorted(set(got) - set(want)):
        out.append(Finding("extra_object", "objects", f"{a} is not an object of {g.gid}"))
    for a in sorted({a for a in got if got.count(a) > 1}):
        out.append(Finding("extra_object", "objects", f"{a} is described twice"))
    if out:
        return out
    said: dict[str, int] = {}
    for i, o in enumerate(answer["objects"]):
        out += [Finding("const_name", f"objects[{i}].{where}", what)
                for where, what in names_wanted.faults(o, said)]  # fmt: skip
    mine = {o.oid for o in g.objects}
    sem = {k: v for k, v in facts.semantics.items() if k not in mine}
    sem_facts = facts.with_semantics(sem)
    eds = edits(answer, facts)
    for idx, refusal in setter.check_many(ws, eds, sem_facts):
        e = eds[idx]
        i = next(n for n, o in enumerate(answer["objects"]) if e[1][2:] == o["object"])
        out.append(Finding(refusal.code, f"objects[{i}].{e[0]}", refusal.detail))
    labels = [o["label"].lower() for o in answer["objects"]]
    end = max(o.end for o in g.objects)
    answer["_span"] = {hx(o.start): end - o.start for o in g.objects}
    names = {str(k): str(v.get("object")) for k, v in
             (facts.semantics.get("_formats") or {}).items() if isinstance(v, dict)}  # fmt: skip
    for i, o in enumerate(answer["objects"]):
        if labels.count(o["label"].lower()) > 1:
            out.append(Finding("duplicate_name", f"objects[{i}].label", f"{o['label']!r} twice"))
        if "\n" in o["purpose"]:
            out.append(Finding("no_purpose", f"objects[{i}].purpose", "one line"))
        _object(o, i, want[o["object"]], facts, sem, answer, names, out)
    out += arrays.entry_names(facts, [(f"objects[{i}].label", parse_hex(o["object"]), o["label"])
                                      for i, o in enumerate(answer["objects"])])  # fmt: skip
    answer.pop("_span", None)
    _cites(answer, facts, ws, out)
    return out
