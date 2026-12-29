"""`rc64 show program`: the `program_digest` records, one line per row, capped for a prompt.

Sections print in a fixed order, each within its own line budget (its header included); budget
a section does not use passes to the next. A section with more rows than fit ends on a
`+N more (rc64 show program --section NAME)` line. Rows print in the pass's order (weight
first), except the memory map: its largest rows, in address order. A row whose authority is
not the section's says so in brackets.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from rc64.analyze.finish.program_digest import SECTIONS
from rc64.facts import Facts
from rc64.store.workspace import Workspace

LINES = 120
BUDGET = {
    "input": 10,
    "memory": 30,
    "irq": 12,
    "video": 10,
    "input_devices": 8,
    "system_calls": 8,
    "text": 20,
    "control": 22,
}  # (provisional: sums to LINES)
NO_DIGEST = "no program digest in this workspace: run `rc64 analyze`"


def _ls(xs: Any, n: int = 6) -> str:
    items = [str(x) for x in xs or [] if x is not None]
    more = f" +{len(items) - n}" if len(items) > n else ""
    return ", ".join(items[:n]) + more


def _last(end: str) -> str:
    return f"${int(end.lstrip('$'), 16) - 1:04X}"


def _who(label: Any, addr: Any) -> str:
    return f"{label} ({addr})" if label else str(addr)


def _input(r: dict[str, Any]) -> str:  # noqa: PLR0911
    k = r["row"]
    if k == "image":
        regions = _ls(f"{a}-{_last(b)}" for a, b in r["regions"] or [])
        load = f", load {r['load_address']}" if r.get("load_address") else ""
        return (
            f"{r['format']} {r['size']} bytes{load}, regions {regions}, sha256 {r['sha256'][:16]}"
        )
    if k == "cart":
        return (
            f'cartridge "{r["name"]}" {r["type"]}, EXROM {r["exrom"]} GAME {r["game"]}, '
            f"{r['chips']} chips in {r['banks']} banks"
        )
    if k == "seed":
        out = f"start state: {r['source']}" + (f", PC {r['pc']}" if r.get("pc") else "")
        return out + (f", from {r['origin']}" if r.get("origin") else "")
    if k == "tune":
        play = r["play"] or "its own interrupt"
        return (
            f'{r["kind"]} "{r["name"]}" by {r["author"]} ({r["released"]}): init {r["init"]}, '
            f"play {play}, {r['songs']} songs (start {r['start_song']})"
        )
    if k == "rom_set":
        return "ROMs: " + ", ".join(f"{p} {v}" for p, v in sorted(r["parts"].items()))
    if k == "disk":
        return f'{r["format"]} disk "{r["name"]}", {r["files"]} files, boot file {r["boot"]}'
    if k == "disk_file":
        by = f", loaded by {_ls(r['loaded_by'])}" if r.get("loaded_by") else ""
        return f'file {r["index"]} {r["type"]} "{r["name"]}": {r["role"]}{by}'
    if k == "part":
        return (
            f'part "{r["file"]}" ({r["role"]}) at {r["load"]}-{r["end"]}, loaded by '
            f"{r['loaded_by']} at {_ls(r['sites'])}"
        )
    if k == "load":
        name = f'"{r["name"]}"' if r.get("name") else "a name it cannot read"
        return f"{r['site']} {r['how']}s {name}" + (f" = {r['file']}" if r.get("file") else "")
    if k == "basic":
        return f"BASIC {r['kind']} {r['start']}-{_last(r['end'])}, {r['lines']} lines"
    if k == "sys":
        return f"SYS {r['argument']} -> {r['addr']} (line {r['line']})"
    if k == "entry":
        proven = "" if r.get("proven") else ", not proven"
        return f"entry {_who(r['label'], r['addr'])} {r['kind']} from {_ls(r['sources'])}{proven}"
    if k == "entries":
        return f"{r['count']} {r['kind']} entries: {_ls(r['addrs'], 8)}"
    if k == "packed":
        pay = "-".join(r["payload"] or [])
        return f"packed ({r['basis']}): packer {r['packer']}, entry {r['entry']}, payload {pay}"
    if k == "signature":
        ent = ", ".join(f"{n} {a}" for n, a in sorted((r.get("entries") or {}).items()))
        return f"{r['family']} {r['name']} at {r['start']}-{r['end']}" + (f": {ent}" if ent else "")
    if k == "profile":
        return (
            f"profile {_ls(r['scripts'])}: ran {r['ran']} of {r['frames']} frames, stop "
            f"{r['stop']} at {r['pc']}, {r['pictures']} pictures"
        )
    return json.dumps(r)


def _memory(r: dict[str, Any]) -> str:
    kinds = r.get("kinds")
    what = r["kind"] + (f" ({_ls(f'{k} {n}' for k, n in kinds.items())})" if kinds else "")
    vic = f", vic: {'/'.join(r['vic'])}" if r.get("vic") else ""
    player = f", player {_ls(r['player'])}" if r.get("player") else ""
    labels = f"  {_ls(r['labels'])}" if r.get("labels") else ""
    return f"{r['start']}-{_last(r['end'])} {r['bytes']:>6} {what}{vic}{player}{labels}"


def _irq(r: dict[str, Any]) -> str:
    k = r["row"]
    if k == "handler":
        lines = _ls(r["lines"]) or ("unknown" if r.get("line_unknown") else "none")
        nxt = f", installs {_ls(r['installs_next'])}" if r.get("installs_next") else ""
        acks = f", acks {_ls(r['acks'])}" if r.get("acks") else ""
        return (
            f"{r['kind']} handler {_who(r['label'], r['addr'])} via {_ls(r['vectors'])}, "
            f"lines {lines}, {r['routines']} routines{acks}{nxt}"
        )
    if k == "chain":
        steps = " -> ".join(f"{s['handler']} @{_ls(s['lines']) or '?'}" for s in r["schedule"])
        return f"chain {steps}" + (" (cycles)" if r.get("cycle") else "")
    if k == "sources":
        parts = [f"seed {'on' if r['seed'] else 'off' if r['seed'] is False else '?'}"]
        for key in ("enables", "disables", "acks"):
            if r.get(key):
                parts.append(f"{key} {_ls(r[key])}")
        return f"sources {_ls(r['sources'])}: " + ", ".join(parts)
    return json.dumps(r)


def _video(r: dict[str, Any]) -> str:
    k = r["row"]
    if k == "layout":
        flags = [f for f in ("mcm", "ecm") if r.get(f) is True]
        flags += [f"{u}?" for u in r.get("unknown") or []]
        flags += [f for f in ("seed", "weak", "seen") if r.get(f) is True]
        r = {key: "?" if v is None else v for key, v in r.items()}
        if r.get("bitmap_mode") is True:
            shows = f"bitmap {r['bitmap']}"
        else:
            shows = "charset ROM" if r.get("charset_rom") else f"charset {r['charset']}"
        extra = f" [{', '.join(flags)}]" if flags else ""
        sites = f", set at {_ls(r['sites'], 4)}" if r.get("sites") else ""
        return (
            f"bank {r['bank']}: screen {r['screen']}, {shows}{extra} in "
            f"{_ls(r['contexts'], 3)}{sites}"
        )
    if k == "sprite":
        return (
            f"sprite {r['slot']}: pointer {_ls(r['pointers'])} set at {_ls(r['sites'], 4)}, "
            f"shapes {_ls(r['shapes'], 4) or '?'}"
        )
    if k == "sprite_enable":
        unknown = f" ({r['unknown']} unknown)" if r.get("unknown") else ""
        return f"sprites enabled ($D015) = {_ls(r['values'])}{unknown} at {_ls(r['sites'])}"
    if k == "mode_seen":
        return (
            f"seen running: {r['mode']} in {r['pictures']} pictures ({_ls(r['scripts'])}) "
            f"from frame {r['first_frame']}"
        )
    return json.dumps(r)


def _devices(r: dict[str, Any]) -> str:
    if r["row"] == "device":
        rows = ""
        if r["device"] == "keyboard":
            rows = f", rows {_ls(r['rows']) or '?'}" + (" and unknown" if r["rows_unknown"] else "")
        who = _who(r["label"], r["routine"])
        return f"{r['device']}: {who} reads {_ls(r['names'])} at {_ls(r['sites'], 4)}{rows}"
    if r["row"] == "input_script":
        return f"only under {r['script']}: {len(r['routines'])} routines: {_ls(r['labels'], 5)}"
    return json.dumps(r)


def _calls(r: dict[str, Any]) -> str:
    maybe = " (if the ROM is mapped)" if r.get("possible") else ""
    return (
        f"{_who(r['name'], r['addr'])} {r['rom']}: {r['sites']} sites in "
        f"{_ls(r['labels'], 4)}{maybe}"
    )


def _text(r: dict[str, Any]) -> str:
    if r["row"] == "screen_text":
        return f"{r['start']} screen text, {r['bytes']} bytes"
    cut = "..." if r.get("cut") else ""
    raw = "" if r.get("rendered") == "text" else f" ({r.get('rendered')})"
    return f'{r["start"]} {r["encoding"]}{raw} "{r["text"]}{cut}"'


def _control(r: dict[str, Any]) -> str:
    k = r["row"]
    if k == "main_loop":
        calls = _ls((c["label"] or c["target"] for c in r["calls"]), 8)
        return (
            f"main loop {_who(r['label'], r['header'])} in {r['routine']}: calls "
            f"{calls or 'nothing'}; {r['steady']} routines steady in it"
        )
    if k == "handshake":
        return (
            f"handshake {_who(r['label'], r['cell'])}: handler {_ls(r['handlers'], 3)} writes "
            f"at {_ls(r['writers'], 4)}, main line waits at {_ls(r['waits'], 4)}"
        )
    if k == "state_machine":
        states = _ls(
            (s.get("label") or s.get("target") or s.get("handler") for s in r["states"]), 5
        )
        cell = _who(r["cell_label"], r["cell"]) if r.get("cell") else "a compare chain"
        table = f", table {r['table']}" if r.get("table") else ""
        return f"state machine {cell} ({r['form']}{table}): {len(r['states'])} states: {states}"
    if k == "known_algorithms":
        by: dict[str, list[str]] = {}
        for x in r["matches"]:
            by.setdefault(x["algorithm"], []).append(x["label"] or x["routine"])
        parts = [f"{a} {len(w)} ({_ls(w, 3)})" for a, w in by.items()]
        return "known algorithms: " + "; ".join(parts)
    if k == "seen_running":
        busy = _ls((f"{b['label'] or b['routine']} {b['frames']}" for b in r["busiest"]), 5)
        return f"seen running: {r['ran']} of {r['routines']} routines; most frames: {busy}"
    return json.dumps(r)


FORMAT: dict[str, Callable[[dict[str, Any]], str]] = {
    "input": _input,
    "memory": _memory,
    "irq": _irq,
    "video": _video,
    "input_devices": _devices,
    "system_calls": _calls,
    "text": _text,
    "control": _control,
}


def _rows(section: str, rows: list[dict[str, Any]], room: int) -> list[dict[str, Any]]:
    if section != "memory" or len(rows) <= room:
        return rows[:room]
    keep = sorted(range(len(rows)), key=lambda i: (-rows[i]["bytes"], i))[:room]
    return [rows[i] for i in sorted(keep)]


def _section(rec: Any, budget: int | None) -> list[str]:
    """The section's lines within `budget` (None: every row)."""
    section, rows = rec.data["section"], rec.data["rows"]
    head = f"{section} [{rec.authority}]" + ("" if rows else ": none")
    if budget is None or len(rows) + 1 <= budget:
        shown = rows
    else:
        shown = _rows(section, rows, max(budget - 2, 0))
    out = [head]
    for r in shown:
        tag = "" if r["authority"] == rec.authority else f" [{r['authority']}]"
        out.append("  " + FORMAT[section](r) + tag)
    if len(shown) < len(rows):
        out.append(f"  +{len(rows) - len(shown)} more (rc64 show program --section {section})")
    return out


def program(
    ws: Workspace, section: str | None = None, lines: int = LINES, as_json: bool = False
) -> str:
    f = Facts.load(ws)
    recs = {r.data["section"]: r for r in f.of("program_digest")}
    if not recs:
        return NO_DIGEST
    if section is not None and section not in SECTIONS:
        raise KeyError(f"no section {section!r}: one of {', '.join(SECTIONS)}")
    names = [section] if section is not None else [s for s in SECTIONS if s in recs]
    if as_json:
        return json.dumps([recs[s].to_json() for s in names if s in recs], indent=1)
    if section is not None:
        return "\n".join(_section(recs[section], None))
    out: list[str] = []
    spare = 0
    for s in names:
        budget = max(BUDGET[s] * lines // LINES, 2) + spare
        got = _section(recs[s], budget)
        spare = budget - len(got)
        out += got
    return "\n".join(out)
