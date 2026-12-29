"""`rc64 show data`: one data object with what bounds it, what is inside it and how it would be
drawn: boundaries and their bases, the claims it beat, the splitter pieces and groups, the
layout rows with their offsets, the preview parameters, and the first bytes as a hex dump."""

from __future__ import annotations

from typing import Any

from rc64.analyze.split.common import PIECE_TYPES, SPLIT_TYPES
from rc64.analyze.util import hx, parse_hex
from rc64.facts import Facts
from rc64.render import preview_text
from rc64.store.records import Record
from rc64.store.workspace import Workspace

DUMP = 256
GRAPHIC_KINDS = ("sprites", "charset", "screen_data", "colours", "bitmap")


class NotData(KeyError):
    """The address is in no data object; the message names what holds it."""


def _span(r: Record) -> tuple[int, int]:
    return parse_hex(r.data["start"]), parse_hex(r.data["end"])


def find(facts: Facts, target: str) -> Record:
    objs = facts.of("object")
    if ":" in target:
        hit = next((o for o in objs if o.id == target), None)
        if hit is None:
            raise NotData(f"no object {target}")
    else:
        a = parse_hex(target)
        hit = next((o for o in objs if _span(o)[0] <= a < _span(o)[1]), None)
        if hit is None:
            raise NotData(f"{hx(a)} is in no object of the program")
    if hit.data["class"] != "data":
        what = "a code object" if hit.data["class"] == "code" else "unexplained bytes"
        raise NotData(f"{target} is in {hit.id} ({what}), not a data object")
    return hit


def row_text(r: dict[str, Any]) -> str:
    out = f"{r['bytes']} x {r['repeat']} {r['format']}"
    for k in ("encoding", "mode", "comment"):
        if r.get(k):
            out += f"  {k if k != 'comment' else ';'} {r[k]}"
    return out


def data(ws: Workspace, target: str) -> str:
    facts = Facts.load(ws)
    o = find(facts, target)
    s, e = _span(o)
    labels = facts.labels()
    d = o.data
    name = labels.get(s, "")
    lines = [
        f"{o.id}  {hx(s)}-{hx(e)}  {e - s} bytes  kind {d.get('kind') or 'bytes'}  "
        f"[{o.authority}]" + (f"  {name}" if name else "")
    ]
    for side in ("start", "end"):
        b = d.get("bounds", {}).get(side, {})
        by = ", ".join(b.get("by", [])) or "-"
        lines.append(
            f"  {side:5} {hx(s if side == 'start' else e)}  basis {b.get('basis')}  by {by}"
        )
    for b in d.get("beat", []):
        lost = f" (lost to {b['lost_to']})" if b.get("lost_to") else ""
        lines.append(f"  beat  {b.get('by')}  {b.get('kind')}{lost}")
    pieces = [
        r for t in sorted(PIECE_TYPES) for r in facts.of(t) if _span(r)[0] < e and s < _span(r)[1]
    ]
    for p in pieces:
        ps, pe = _span(p)
        lines.append(f"  piece {p.id}  {hx(ps)}-{hx(pe)}  basis {p.data['basis']}  [{p.authority}]")
    splits = [
        r for t in sorted(SPLIT_TYPES) for r in facts.of(t) if _span(r)[0] < e and s < _span(r)[1]
    ]
    for sp in splits:
        ss, se = _span(sp)
        lines.append(f"  split {sp.id}  {hx(ss)}-{hx(se)}  [{sp.authority}]")
        groups = [g for g in sp.data.get("groups", []) if s <= parse_hex(g["start"]) < e]
        for g in groups[:32]:
            lines.append(f"    group {g['start']}-{g['end']}  by {', '.join(g['by'])}")
        if len(groups) > 32:
            lines.append(f"    ... {len(groups) - 32} more groups")
    lay = next((r for r in facts.of("layout") if r.data["object"] == o.id), None)
    if lay is None:
        lines.append("layout: none (analyse again)")
    else:
        lines.append(f"layout  [{lay.authority}]  source {lay.data['source']}")
        at = s
        for r in lay.data["rows"]:
            lines.append(f"  +{at - s:<5} {hx(at)}  {row_text(r)}")
            at += int(r["bytes"]) * int(r["repeat"])
        for b in lay.data.get("beat", []):
            lines.append(f"  beat  {b['by']}  lost to {b['lost_to']} ({b['reason']})")
    lines += _text(facts, o, labels)
    pre = next((r for r in facts.of("preview") if r.data["object"] == o.id), None)
    if pre is not None:
        pd = pre.data
        lines.append(
            f"preview  [{pre.authority}]  generator {pd['generator']}  offset {pd['offset']}  "
            f"size {pd['size']}  stride {pd['stride']}  count {pd['count']}  mode {pd['mode']}"
        )
        if "height" in pd:
            lines.append(f"  frame {pd['width']} x {pd['height']}")
        lines += [f"  {line}" for line in preview_text.runs(pd)]
        if pd.get("drawn_in"):
            lines.append(f"  drawn with {pd['drawn_in']} (a copy moves the bytes)")
        for off, size, at in pd.get("content", []):
            lines.append(f"  bytes +{off}, {size} long: from {at}, which a copy brings")
        for k, v in pd.get("colours", {}).items():
            lines.append(f"  colour {k}: {v['value']}" + (" (assumed)" if v["assumed"] else ""))
        for k, v in pd.get("sources", {}).items():
            lines.append(f"  {k} source: {preview_text.source(v)}")
    elif d.get("kind") in GRAPHIC_KINDS:
        why = (lay.data.get("no_preview") if lay is not None else None) or "no parameters"
        lines.append(f"preview: none ({why})")
    n = min(e - s, DUMP)
    lines.append(f"bytes ({n} of {e - s}):")
    for a in range(s, s + n, 16):
        chunk = [facts.image.read(x) for x in range(a, min(a + 16, s + n))]
        lines.append(f"  {hx(a)}  " + " ".join(f"{b:02X}" for b in chunk))
    return "\n".join(lines)


def _text(facts: Facts, o: Record, labels: dict[int, str]) -> list[str]:
    """The object's decoded strings (`text_value`) and the call sites whose `call_arg`
    reaches it, with the arguments that select each string (context-packet)."""
    out: list[str] = []
    tv = next((r for r in facts.of("text_value") if r.data["object"] == o.id), None)
    if tv is not None:
        out.append(f"text  [{tv.authority}]")
        for st in tv.data["strings"]:
            out.append(
                f'  {st["start"]}-{st["end"]}  {st["encoding"]}  "{st["text"]}"'
                f"  terminator {st['terminator']}  rendered {st['rendered']}"
            )
    owners: dict[int, list[str]] = {}
    for r in facts.of("routine"):
        for s, e in r.data["ranges"]:
            for a in range(parse_hex(s), parse_hex(e)):
                owners.setdefault(a, []).append(r.data["entry"])
    sel = []
    for c in sorted(facts.of("call_arg"), key=lambda c: parse_hex(c.data["site"])):
        for reach in c.data.get("reaches", []):
            if reach["object"] != o.id:
                continue
            d = c.data
            site = parse_hex(d["site"])
            where = ",".join(labels.get(parse_hex(e), e) for e in owners.get(site, [])) or "-"
            callee = labels.get(parse_hex(d["callee"][2:]), d["callee"])
            args = [f"{k}={v}" for k, v in d.get("inputs", {}).items() if v != "unknown"]
            if d.get("written"):
                keep = ",".join(d.get("assumes", {}).get("handlers", []))
                args += [f"{k}={v} (if {keep} keeps it)" for k, v in d["written"].items()]
            text = f'  "{reach["text"]}"' if "text" in reach else ""
            sel.append(
                f"  {d['site']} in {where} -> {callee}  {' '.join(args) or 'no known input'}"
                f"  word {reach['word']}{text}  [{c.authority}]"
            )
    if sel:
        out.append(f"selected at ({len(sel)})")
        out += sel
    return out


def status_line(facts: Facts) -> list[str]:
    """The layout and preview counters of `rc64 status`."""
    objs = [o for o in facts.of("object") if o.data["class"] == "data"]
    described = covered = 0
    for lay in facts.of("layout"):
        n = sum(
            int(r["bytes"]) * int(r["repeat"])
            for r in lay.data["rows"]
            if r["format"] != "hex" or r.get("comment")
        )
        if lay.data["source"] != "none" and n:
            described += 1
            covered += n
    previews = {p.data["object"] for p in facts.of("preview")}
    graphics = [
        o
        for o in objs
        if o.data.get("kind") in GRAPHIC_KINDS
        and (o.data.get("kind") != "colours" or _span(o)[1] - _span(o)[0] == 1000)
    ]
    have = sum(1 for o in graphics if o.id in previews)
    return [
        f"layouts: {described} of {len(objs)} data objects described ({covered} bytes)",
        f"previews: {have} of {len(graphics)} graphics objects",
    ]
