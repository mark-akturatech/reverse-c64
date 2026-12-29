"""`rc64 show loads`: the files the program loads or opens by name (`part_load`), the transfers
into what they load (`part_target`) and, for a disk or tape image, what each file is known to be
(`disk_file`)."""

from __future__ import annotations

from rc64.facts import Facts
from rc64.store.workspace import Workspace


def loads(ws: Workspace) -> str:
    f = Facts.load(ws)
    out = []
    recs = f.of("part_load")
    if not recs:
        out.append("no LOAD or OPEN call found")
    for r in recs:
        d = r.data
        name = d.get("name")
        how = "opens" if d["how"] == "open" else "verifies" if d.get("verify") else "loads"
        line = f"{d['site']} {how} " + (f'"{name}"' if name else "a name it cannot read")
        line += f" [{r.authority}]"
        if d.get("file"):
            line += f" = {d['file']}"
        if d.get("range"):
            last = int(d["range"][1].lstrip("$"), 16) - 1
            line += f" to {d['range'][0]}-${last:04X}"
        elif d.get("load"):
            line += f" (load address {d['load']})"
        out.append(line)
        why = []
        if d.get("name_from") == "text_value":
            cited = [s for s in r.supports if s.startswith("text_value:")]
            why.append(f"name found in the program's text at {d['name_at']} ({', '.join(cited)})")
        elif d.get("name_from") == "setnam":
            why.append(f"name at {d['name_at']} given to SETNAM at {', '.join(d['setnam'])}")
        if d.get("assumes"):
            why.append("assumes " + ", ".join(d["assumes"]) + " as the call's block sets them")
        if d.get("device") is not None or d.get("secondary") is not None:
            dev, sa = (("?" if d.get(k) is None else d[k]) for k in ("device", "secondary"))
            why.append(f"device {dev}, secondary address {sa}")
        out += [f"    {w}" for w in why]
    for t in f.of("part_target"):
        out.append(
            f"{t.data['site']} transfers to {t.data['target']} in {', '.join(t.data['parts'])} "
            f"[{t.authority}]"
        )
    files = f.of("disk_file")
    if files:
        out.append("")
        out.append("files:")
        for x in files:
            d = x.data
            out.append(f"  {d['type']} {d['name']:18} {d['role']:12} {d['why']} [{x.authority}]")
    return "\n".join(out)
