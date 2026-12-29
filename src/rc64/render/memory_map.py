"""The memory map: every loaded byte in exactly one row, and the RAM nothing uses.

Rows come from the placement plan (one per object, in address order), so the map and the
rendered tree cannot disagree. A snapshot or cartridge row also shows its extent class. Free
RAM is `derived`: not loaded, touched by no access record in any context, and outside the
system areas; an indirect access the analysis did not resolve could still reach it, so the
number of such sites is given beside the list. When the workspace has recorded runs, each row
also says how many of its bytes a run executed (observed by VICE, or simulated only); without
a run the map is as before.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from rc64.analyze.util import hx, parse_hex, runs
from rc64.facts import Facts
from rc64.render import tree

if TYPE_CHECKING:
    from rc64.coverage import Coverage

EVIDENCE = {"observed": "Observed", "derived": "Code", "inferred": "Conclusion"}
# RAM a program can call its own: above the system variables and screen, outside ROM and I/O
RAM_AREAS = ((0x0800, 0xA000), (0xC000, 0xD000))
FREE_MIN = 16


class MapError(ValueError):
    pass


def rows(facts: Facts, items: list[tree.Item], names: dict[int, str]) -> list[dict[str, Any]]:
    ext = sorted(
        (parse_hex(r.data["start"]), parse_hex(r.data["end"]), str(r.data["class"]))
        for r in facts.of("extent")
    )
    out = []
    for it in items:
        o = it.obj
        classes = sorted({c for s, e, c in ext if s < it.end and it.start < e})
        row: dict[str, Any] = {
            "start": hx(it.start),
            "end": hx(it.end - 1),
            "size": it.end - it.start,
            "class": it.cls,
            "kind": (o.data.get("kind") if o is not None else None) or "",
            "label": names.get(it.start, ""),
            "file": it.file,
            "id": it.id,
            "authority": o.authority if o is not None else "observed",
        }
        row["evidence"] = EVIDENCE[row["authority"]]
        if classes:
            row["extent"] = "/".join(classes)
        out.append(row)
    return out


def check(facts: Facts, table: list[dict[str, Any]]) -> int:
    """The number of loaded bytes, after proving the rows cover each exactly once."""
    loaded = sum(1 for a in range(0x10000) if facts.image.loaded(a))
    at = -1
    for r in table:
        if parse_hex(r["start"]) <= at:
            raise MapError(f"memory map: {r['id']} at {r['start']} overlaps the row before it")
        at = parse_hex(r["end"])
    total = sum(int(r["size"]) for r in table)
    if total != loaded:
        raise MapError(f"memory map: rows cover {total} bytes, the input loads {loaded}")
    return loaded


def free_ram(facts: Facts) -> tuple[list[tuple[int, int]], int]:
    """(free ranges, unresolved indirect sites)."""
    used = bytearray(0x10000)
    for a in range(0x10000):
        if facts.image.loaded(a):
            used[a] = 1
    open_sites = 0

    def mark(s: int, e: int) -> None:
        used[s : min(e, 0x10000)] = b"\x01" * (min(e, 0x10000) - s)

    for x in facts.of("xref"):
        if not x.data.get("bounded", True):
            open_sites += 1
        for lo, hi in x.data.get("ranges", []):
            mark(parse_hex(lo), parse_hex(hi))
    for t, sk, ek in (("copy", "dst", None), ("fill", "start", "end"), ("role", "start", "end")):
        for r in facts.of(t):
            s = parse_hex(r.data[sk])
            e = parse_hex(r.data[ek]) if ek else s + int(r.data.get("len", 0))
            mark(s, e)
    for p in facts.of("pointer_store"):
        for s0 in p.data.get("starts", []):
            mark(parse_hex(s0), parse_hex(s0) + int(p.data.get("len", 0)))
    free = [
        (s, e)
        for lo, hi in RAM_AREAS
        for s, e in runs(a for a in range(lo, hi) if not used[a])
        if e - s >= FREE_MIN
    ]
    return free, open_sites


def build(
    facts: Facts, items: list[tree.Item], names: dict[int, str], cov: Coverage | None = None
) -> dict[str, Any]:
    table = rows(facts, items, names)
    loaded = check(facts, table)
    free, open_sites = free_ram(facts)
    out: dict[str, Any] = {
        "loaded": loaded,
        "rows": table,
        "free": [{"start": hx(s), "end": hx(e - 1), "size": e - s} for s, e in free],
        "open_indirect_sites": open_sites,
    }
    if cov is not None and cov.any:
        from rc64.coverage import exec_cell  # noqa: PLC0415

        out["runs"] = len(cov.runs)
        for r in table:
            r["executed"] = exec_cell(cov, parse_hex(r["start"]), parse_hex(r["end"]) + 1)
    return out


def markdown(title: str, m: dict[str, Any]) -> str:
    snap = any("extent" in r for r in m["rows"])
    ran = "runs" in m
    head = ["start", "end", "size", "class", "kind", "label", "file", "evidence"]
    if snap:
        head.insert(5, "extent")
    if ran:
        head.append("executed")
    out = [
        f"# Memory map: {title}",
        "",
        "Generated by `rc64 docs` from the facts. Evidence: Observed (seen in the input or a "
        "run), Code (follows from the program's code), Conclusion (a guess on evidence).",
        "",
        f"{m['loaded']} loaded bytes in {len(m['rows'])} rows; every byte is in exactly one row.",
        "",
    ]
    if ran:
        out += [
            f"Executed: the row's bytes that one of the {m['runs']} recorded runs executed, "
            "observed (a VICE run) or simulated (only the machine recorder); empty when no run "
            "reached the row.",
            "",
        ]
    out += [
        "| " + " | ".join(head) + " |",
        "|" + "|".join("---:" if h == "size" else "---" for h in head) + "|",
    ]
    for r in m["rows"]:
        cells = [str(r.get(h, "")) for h in head]
        cells[5 if not snap else 6] = f"`{r['label']}`" if r["label"] else ""
        if ran:
            from rc64.coverage import describe_exec  # noqa: PLC0415

            cells[-1] = describe_exec(r["executed"])
        out.append("| " + " | ".join(cells) + " |")
    out += ["", "## Free RAM", ""]
    if m["free"]:
        out += [
            "Not loaded, and no access the analysis resolved touches it (Code). "
            f"{m['open_indirect_sites']} indirect access sites are unresolved and could still "
            "reach it.",
            "",
            "| start | end | size |",
            "|---|---|---:|",
            *(f"| {f['start']} | {f['end']} | {f['size']} |" for f in m["free"]),
        ]
    else:
        out.append(
            "None: the input loads all RAM a program can call its own "
            f"({m['open_indirect_sites']} indirect access sites unresolved)."
        )
    return "\n".join(out) + "\n"


def header(facts: Facts, m: dict[str, Any], names: dict[int, str]) -> list[str]:
    """The condensed map for the top of `main.asm`: load ranges, what the bytes are, the data
    files, and the raster interrupt slots when the interrupt model found a chain."""
    img = facts.image
    spans = list(runs(a for a in range(0x10000) if img.loaded(a)))
    out = ["//", "// Loaded: " + ", ".join(f"{hx(s)}-{hx(e - 1)}" for s, e in spans[:8])]
    if len(spans) > 8:
        out[-1] += f" and {len(spans) - 8} more ranges"
    by: dict[str, int] = {}
    for r in m["rows"]:
        key = r["class"] if r["class"] != "data" else f"data ({r['kind'] or 'bytes'})"
        by[key] = by.get(key, 0) + int(r["size"])
    out.append("// Bytes:")
    out += [f"//   {n:6d}  {k}" for k, n in sorted(by.items())]
    files = sorted({r["file"] for r in m["rows"] if r["file"].startswith("src/data/")})
    if files:
        out.append(f"// Data files ({len(files)}, under src/data/):")
        out += [f"//   {f.removeprefix('src/data/')}" for f in files[:40]]
        if len(files) > 40:
            out.append(f"//   ... and {len(files) - 40} more")
    slots = [
        (c.id, i, s)
        for c in facts.of("irq_chain")
        for i, s in enumerate(c.data.get("schedule", []))
    ]
    if slots:
        out.append("// Raster interrupt slots (slot, line, handler):")
        for _cid, i, s in slots:
            lines = ", ".join(f"${int(x):02X}" for x in s.get("lines", [])) or "line not known"
            h = parse_hex(s["handler"])
            out.append(f"//   {i}  {lines:<16} {names.get(h) or s['handler']}")
    out.append("//")
    return out


def to_json(m: dict[str, Any]) -> str:
    return json.dumps(m, indent=1) + "\n"
