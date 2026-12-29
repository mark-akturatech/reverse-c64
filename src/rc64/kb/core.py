"""The core sheet: a compact C64 reference generated from the KB, for every AI call's prefix.

`generate` assembles every line from record fields, following the section spec
(`kb/core/spec.json`): the memory map at page granularity, the `$01` configurations, one line
per VIC-II, SID and CIA register, the KERNAL jump table with each entry's register contract,
and one `re_signal` per most-linked topic. Nothing is written by hand and nothing is cut
silently: a section over its budget is an error naming it. The manifest lists every KB entry
the sheet mentions, with `line` or `full` coverage; the packet builder never sends an entry the
sheet covers in full.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from rc64.kb.store import KB, KBError
from rc64.store import schema

SECTIONS = ("memory_map", "port", "registers", "kernal", "signals")
JUMP_TABLE = (0xFF81, 0xFFF3)


class CoreError(KBError):
    pass


def load_spec(root: Path) -> dict[str, Any]:
    p = root / "core" / "spec.json"
    if not p.is_file():
        raise CoreError(f"no core sheet spec at {p}")
    spec = json.loads(p.read_text())
    errs = schema.errors(spec, schema.load("kb-core-spec"))
    if errs:
        raise CoreError(f"{p}: " + "; ".join(errs[:5]))
    ids = [s.get("id") for s in spec.get("sections", [])]
    if ids != list(SECTIONS):
        raise CoreError(f"{p}: sections must be {', '.join(SECTIONS)} in that order, got {ids}")
    for s in spec["sections"]:
        if not isinstance(s.get("budget"), int) or not s.get("title"):
            raise CoreError(f"{p}: section {s.get('id')} needs a title and a byte budget")
    if not isinstance(spec.get("cap"), int):
        raise CoreError(f"{p}: no size cap")
    return spec  # type: ignore[no-any-return]


def _records(kb: KB, space: str = "c64") -> list[dict[str, Any]]:
    rows = kb.db.execute(
        "SELECT doc FROM rec WHERE space=? ORDER BY lo, hi, key", (space,)
    ).fetchall()
    return [json.loads(r[0]) for r in rows]


def _span(rec: dict[str, Any]) -> tuple[int, int]:
    lo, _, hi = str(rec["key"]).partition("-")
    return int(lo, 16), int(hi or lo, 16)


def _clip(text: object, n: int) -> str:
    s = " ".join(str(text or "").split())
    return s if len(s) <= n else s[:n].rstrip()


def _memory_map(
    recs: list[dict[str, Any]], width: int, skip: set[str]
) -> tuple[list[str], list[str]]:
    """One line per run of pages that lie in the same smallest record (records of the groups
    in `skip`, one program's own use of an area, are left out)."""
    whole = [(*_span(r), r) for r in recs if not r.get("alias_of") and r.get("group") not in skip]
    pages: list[dict[str, Any] | None] = []
    for page in range(256):
        lo, hi = page << 8, (page << 8) | 0xFF
        inside = [(b - a, a, r) for a, b, r in whole if a <= lo and b >= hi]
        pages.append(min(inside, key=lambda t: (t[0], t[1]))[2] if inside else None)
    lines, ids = [], []
    start = 0
    for page in range(1, 257):
        if page < 256 and pages[page] is pages[start]:
            continue
        rec = pages[start]
        rng = f"${start << 8:04X}-${(page << 8) - 1:04X}"
        if rec is None:
            lines.append(f"{rng}  (many small records: rc64 kb addr)")
        else:
            lines.append(_clip(f"{rng}  {rec.get('name', '')}", width))
            ids.append(f"c64:{rec['key']}")
        start = page
    return lines, ids


def _port(root: Path) -> list[str]:
    table = json.loads((root / "tables" / "memory_config.json").read_text())
    areas = [a for a in table["areas"] if a in ("$8000", "$A000", "$D000", "$E000")]
    out = []
    for row in table["rows"]:
        cells = ", ".join(f"{a} {row['areas'][a]}" for a in areas)
        out.append(f"$01 bits {row['port']} game {row['game']} exrom {row['exrom']}: {cells}")
    return out


def _direction(rec: dict[str, Any]) -> str:
    acc = rec.get("access") or {}
    return ("r" if "read" in acc else "") + ("w" if "write" in acc else "") or "-"


def _registers(
    recs: list[dict[str, Any]], width: int, ranges: list[tuple[int, int]]
) -> tuple[list[str], list[str]]:
    lines, ids = [], []
    for r in recs:
        lo, hi = _span(r)
        if lo != hi or r.get("alias_of") or not any(a <= lo <= b for a, b in ranges):
            continue
        head = f"${r['key']} {r.get('symbol') or '-'} [{_direction(r)}]"
        lines.append(_clip(f"{head} {r.get('name', '')}", width))
        ids.append(f"c64:{r['key']}")
    return lines, ids


def _kernal(recs: list[dict[str, Any]]) -> tuple[list[str], list[str]]:
    lines, ids = [], []
    for r in recs:
        lo, hi = _span(r)
        if not (JUMP_TABLE[0] <= lo <= JUMP_TABLE[1]) or r.get("alias_of") or (lo - 0xFF81) % 3:
            continue
        acc = r.get("access") or {}
        contract = " ".join(" ".join(str(acc[k]).split()) for k in ("write", "read") if k in acc)
        lines.append(f"${lo:04X} {r.get('symbol') or '-'}: {r.get('name', '')}. {contract}".strip())
        ids.append(f"c64:{r['key']}")
        _ = hi
    return lines, ids


def _signals(
    kb: KB, recs: list[dict[str, Any]], count: int, width: int
) -> tuple[list[str], list[str]]:
    linked: dict[str, int] = {}
    for r in recs:
        for t in r.get("topics") or []:
            linked[t] = linked.get(t, 0) + 1
    topics = {}
    for (doc,) in kb.db.execute("SELECT doc FROM topic WHERE alias_of IS NULL ORDER BY id"):
        t = json.loads(doc)
        if not t.get("pull_only") and t.get("re_signals"):
            topics[t["id"]] = t
    order = sorted(topics, key=lambda i: (-linked.get(i, 0), i))[:count]
    lines, ids = [], []
    for tid in sorted(order):
        first = topics[tid]["re_signals"][0]
        text = first.get("text") if isinstance(first, dict) else first
        lines.append(_clip(f"{tid}: {text}", width))
        ids.append(f"topic:{tid}")
    return lines, ids


def generate(kb: KB, spec: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """(the sheet as Markdown, its manifest). Raises `CoreError` naming a section over budget."""
    recs = _records(kb)
    width = int(spec.get("line_width", 100))
    made = {
        "memory_map": _memory_map(recs, width, set(spec.get("memory_map_skip_groups") or [])),
        "port": (_port(kb.root), []),
        "registers": _registers(
            recs,
            width,
            [(int(a[1:], 16), int(b[1:], 16)) for a, b in spec.get("register_ranges") or []],
        ),
        "kernal": _kernal(recs),
        "signals": _signals(
            kb, recs, int(spec.get("signals", 40)), int(spec.get("signal_width", 160))
        ),
    }
    full = set(spec.get("full") or [])
    for g in spec.get("full_sections") or []:
        full |= set(made[g][1])
    out = [f"# {spec.get('title', 'C64 core sheet')}", ""]
    entries: list[dict[str, str]] = []
    for sec in spec["sections"]:
        lines, ids = made[sec["id"]]
        body = "\n".join(lines) + "\n"
        size = len(body.encode())
        if size > sec["budget"]:
            raise CoreError(
                f"core sheet: section {sec['id']} is {size} bytes, over its budget of "
                f"{sec['budget']}"
            )
        out += [f"## {sec['title']}", "", body]
        entries += [
            {"id": i, "section": sec["id"], "coverage": "full" if i in full else "line"}
            for i in ids
        ]
    text = "\n".join(out)
    if len(text.encode()) > spec["cap"]:
        raise CoreError(f"core sheet: {len(text.encode())} bytes, over the cap of {spec['cap']}")
    seen: dict[str, dict[str, str]] = {}
    for e in entries:
        seen.setdefault(e["id"], e)
    manifest = {
        "sha256": hashlib.sha256(text.encode()).hexdigest(),
        "bytes": len(text.encode()),
        "entries": sorted(seen.values(), key=lambda e: e["id"]),
    }
    return text, manifest


def paths(root: Path) -> tuple[Path, Path]:
    """(sheet, manifest) as `index.json` names them; `CoreError` when it names none."""
    index = json.loads((root / "index.json").read_text())
    core = index.get("core")
    if not isinstance(core, dict) or not core.get("sheet") or not core.get("manifest"):
        raise CoreError(
            f"the knowledge base at {root} has no core sheet (no `core` entry in index.json)"
        )
    return root / core["sheet"], root / core["manifest"]


def manifest(root: Path) -> dict[str, Any]:
    return json.loads(paths(root)[1].read_text())  # type: ignore[no-any-return]


def covered_full(root: Path) -> frozenset[str]:
    return frozenset(e["id"] for e in manifest(root)["entries"] if e["coverage"] == "full")


def check(kb: KB) -> tuple[bool, str, str]:
    """(up to date, committed sheet, fresh sheet). The manifest is compared too."""
    sheet_path, man_path = paths(kb.root)
    text, man = generate(kb, load_spec(kb.root))
    old = sheet_path.read_text() if sheet_path.is_file() else ""
    old_man = json.loads(man_path.read_text()) if man_path.is_file() else {}
    return old == text and old_man == man, old, text
