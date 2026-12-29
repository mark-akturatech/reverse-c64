"""Cut content: code nothing reaches, text never shown, table entries never
indexed, each with its evidence, for the doc writer (A9). No model.

The tool finds candidates: an island of code whose class says it is a routine nothing calls; a
data object no instruction reads or writes, whose address no instruction loads and that no run
touched and the VIC does not read (a read through a table-loaded pointer, `pointer_read`,
counts as a read); the bytes of an indexed table that no access reaches when every access has
a known index. The data pass judges the data ones (a text settled with `shown: false`, `cut`
items on an object); the gathered list keeps the judgment beside the tool's evidence.
`rc64 ai data cut` writes it to `_program.cut_content` and `docs/CUT-CONTENT.md`.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from rc64.ai import data_groups
from rc64.analyze.util import hx, parse_hex
from rc64.facts import Facts
from rc64.store.workspace import Workspace

TASK = "data-cut"  # (a tool record in the answer store: the bench replays the gathering)
VERSION = "data-cut/1"
NOT_CUT = {"rom_copy", "unknown"}  # island classes that are no lost feature (a ROM copy, data)


index_values = data_groups.index_values


def never_indexed(facts: Facts, ob: data_groups.Obj) -> tuple[list[int], list[str]] | None:
    """(offsets no access reaches, the access ids) when every access to the object has a known
    index, it has at least one indexed access and some byte is never reached; else None."""
    xs = data_groups.access_sites(facts, ob.start, ob.end)
    if not xs or not any(x.data.get("index") for x in xs):
        return None
    if data_groups.access_sites(facts, ob.start, ob.end, maybe=True):
        return None  # (an access with an unknown index may reach any byte)
    reached: set[int] = set()
    for x in xs:
        d = x.data
        if d["mode"] in ("izy", "izx", "ind"):
            return None
        vals = index_values(facts, x)
        if vals is None:
            return None
        base = parse_hex(d.get("base") or d["site"])
        width = 2 if d["mn"] in ("jmp",) else 1
        for v in vals:
            for k in range(width):
                reached.add((base + v + k) & 0xFFFF)
    left = [a - ob.start for a in range(ob.start, ob.end) if a not in reached]
    if not left or len(left) == ob.end - ob.start:
        return None
    return left, [x.id for x in xs]


VIC_READS = ("vic:", "sprite_pointer")  # sink evidence: the VIC fetches these bytes


def unreferenced(facts: Facts, ob: data_groups.Obj) -> bool:
    """No code access (a read through a table-loaded pointer counts), no address load, no run
    touched it, and the VIC does not read it (a layout window or a sprite pointer's shape)."""
    if ob.users or data_groups.address_loads(facts, ob.start, ob.end):
        return False
    for t in facts.of("trace_access"):
        if parse_hex(t.data["start"]) < ob.end and ob.start < parse_hex(t.data["end"]):
            return False
    for k in facts.of("sink"):
        if (
            parse_hex(k.data["start"]) < ob.end
            and ob.start < parse_hex(k.data["end"])
            and any(str(e).startswith(VIC_READS) for e in k.data["evidence"])
        ):
            return False
    return not data_groups.access_sites(facts, ob.start, ob.end, maybe=True)


def spans(offsets: list[int]) -> list[tuple[int, int]]:
    out: list[tuple[int, int]] = []
    for o in offsets:
        if out and out[-1][1] == o - 1:
            out[-1] = (out[-1][0], o)
        else:
            out.append((o, o))
    return out


def candidate_lines(facts: Facts, ob: data_groups.Obj) -> list[str]:
    """The tool's cut-content candidates for one object, as packet lines."""
    out = []
    if unreferenced(facts, ob):
        out.append("no instruction reads or writes it, none loads its address, no run touched it "
                   "(read through a pointer the tools did not follow, or never used)")  # fmt: skip
    ni = never_indexed(facts, ob)
    if ni is not None:
        left, ids = ni
        sp = ", ".join(f"+{a}" if a == b else f"+{a}..+{b}" for a, b in spans(left))
        out.append(f"bytes no access reaches (every index known): {sp} "
                   f"[{' '.join(ids)}]")  # fmt: skip
    return out


# ---- the gathered list ---------------------------------------------------------------------


def islands(facts: Facts, sem: dict[str, Any]) -> list[dict[str, Any]]:
    # an island that lost to a data object is not code in the listing: no cut code
    isl = {i.id: i.data for i in facts.of("island") if not (i.prov or {}).get("rejected")}
    out = []
    for c in sorted(facts.of("dead_code_class"), key=lambda r: r.id):
        cls = c.data.get("class")
        d = isl.get(c.data["island"])
        if d is None or cls in NOT_CUT:
            continue
        r = sem.get(f"r:{d['start']}")
        name = r.get("label") if isinstance(r, dict) else None
        out.append({
            "kind": "unreached_code", "start": d["start"], "end": hx(parse_hex(d["end"]) - 1),
            "label": name, "status": "tool",
            "text": f"{d.get('instructions', '?')} instructions of {str(cls).replace('_', ' ')} "
                    f"nothing reaches ({c.data.get('why', '')}); "
                    + ("something refers to it" if d.get("referenced") else "nothing refers to it"),
            "evidence": [c.data["island"], c.id],
        })  # fmt: skip
    return out


def _text_of(facts: Facts, oid: str) -> str:
    tv = data_groups.records(facts).get(f"text_value:{oid}")
    if tv is None:
        return ""
    return " / ".join(str(s.get("text", "")) for s in tv.data.get("strings", []))


def gather(facts: Facts, sem: dict[str, Any]) -> list[dict[str, Any]]:
    """Every cut-content item, in address order: islands, the data pass's judgments, the tool's
    candidates the data pass has not judged."""
    out = islands(facts, sem)
    for ob in data_groups.objects(facts):
        got = sem.get(ob.oid)
        rec: dict[str, Any] = got if isinstance(got, dict) else {}
        a = rec.get("asset")
        view: dict[str, Any] = a if isinstance(a, dict) else {}
        label = rec.get("label")
        base = {"start": hx(ob.start), "end": hx(ob.end - 1), "label": label, "object": ob.oid}
        if view.get("by") == "ai-data":
            t = view.get("text") or {}
            if view.get("kind") == "text" and t.get("shown") is False:
                out.append({**base, "kind": "text_never_shown", "status": "draft",
                            "text": _text_of(facts, ob.oid) or "(text)",
                            "evidence": list(t.get("cites") or [])})  # fmt: skip
            for c in view.get("cut") or []:
                out.append({**base, "kind": c["kind"], "status": "draft", "text": c["text"],
                            "evidence": list(c.get("cites") or [])})  # fmt: skip
            continue
        if unreferenced(facts, ob):
            out.append({**base, "kind": "never_read", "status": "tool",
                        "text": f"{ob.kind} no instruction reads, no address load, no run",
                        "evidence": [ob.oid]})  # fmt: skip
        ni = never_indexed(facts, ob)
        if ni is not None:
            sp = ", ".join(f"+{a}" if a == b else f"+{a}..+{b}" for a, b in spans(ni[0]))
            out.append({**base, "kind": "entries_never_indexed", "status": "tool",
                        "text": f"bytes {sp} no access reaches", "evidence": ni[1]})  # fmt: skip
    return sorted(out, key=lambda i: (parse_hex(i["start"]), i["kind"]))


def doc_path(ws: Workspace) -> Path:
    return ws.root / "docs" / "CUT-CONTENT.md"


KIND_TEXT = {
    "unreached_code": "Code nothing reaches",
    "text_never_shown": "Text never shown",
    "entries_never_indexed": "Table entries never indexed",
    "never_read": "Data no instruction is seen to read (a pointer the tools did not follow may)",
    "other": "Other",
}


def markdown(items: list[dict[str, Any]]) -> str:
    out = ["# Cut content", "",
           "What the program file holds and the program is not seen to use.", ""]  # fmt: skip
    if not items:
        return "\n".join([*out, "Nothing found."]) + "\n"
    for kind, head in KIND_TEXT.items():
        mine = [i for i in items if i["kind"] == kind]
        if not mine:
            continue
        out += [f"## {head} ({len(mine)})", ""]
        out += ["| where | name | what |", "|---|---|---|"]
        for i in mine:
            text = str(i["text"]).replace("|", "\\|").replace("\n", " ")
            out.append(f"| `{i['start']}-{i['end']}` | {i.get('label') or '-'} | {text} |")
        out.append("")
    return "\n".join(out).rstrip("\n") + "\n"


def write(ws: Workspace, facts: Facts) -> dict[str, Any]:
    """`_program.cut_content` (versioned, history kept when the items change) and the doc."""
    from rc64.semantics.lock import locked  # noqa: PLC0415
    from rc64.semantics.lock import write as write_semantics  # noqa: PLC0415

    with locked(ws):
        sem = ws.semantics()
        items = gather(facts, sem)
        program = dict(sem.get("_program", {}))
        prev = program.get("cut_content") if isinstance(program.get("cut_content"), dict) else None
        changed = prev is None or prev.get("items") != items
        if changed:
            hist = list((prev or {}).get("history", []))
            if prev is not None:
                hist.append({k: v for k, v in prev.items() if k != "history"})
            program["cut_content"] = {"version": int((prev or {}).get("version", 0)) + 1,
                                      "items": items, "history": hist}  # fmt: skip
            sem["_program"] = program
            write_semantics(ws, sem)
        rec = program["cut_content"]
    doc_path(ws).parent.mkdir(parents=True, exist_ok=True)
    doc_path(ws).write_text(markdown(rec["items"]), encoding="utf-8")
    return {"version": rec["version"], "items": len(rec["items"]), "changed": changed}
