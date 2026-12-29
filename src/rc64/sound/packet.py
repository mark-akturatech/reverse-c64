"""The sound packet: everything about a program's sound the facts
and the earlier passes hold, deterministic, for one `sound-exporter` call.

Sections: the identity and terms; every routine that writes the SID (by site and register, the
player idiom, the profile scripts it ran in, the `$01` value at its entry) with its listing;
the routines that call them, two levels up, with every call site's argument values; the data
the sound routines read, with kinds, purposes and decoded formats; the interrupt handlers that
reach a sound routine; the image's loaded and free ranges; the answer's form and the order
rule. A program none of whose code writes the SID is `silent` (no task, no file).
"""

from __future__ import annotations

import json
from collections import defaultdict
from typing import Any

from rc64.ai.architect_packet import _owners, terminology_lines
from rc64.ai.code_labels import listing
from rc64.ai.overview_packet import _scrub
from rc64.ai.questions import ANSWER_HEAD, answer_lines, written
from rc64.analyze.util import hx, parse_hex
from rc64.facts import Facts
from rc64.store.workspace import Workspace

TASK = "sound"
SUBJECT = "program"
PROMPT_VERSION = "sound/2"
SID_FIRST, SID_LAST = 0xD400, 0xD7FF
FREE_MIN = 96  # bytes a free range needs to hold the proof's driver
CALLER_DEPTH = 2
GROUPS = ("intro", "ingame", "outro", "other", "player", "enemies", "world", "menus")
MUSIC_GROUPS = GROUPS[:4]


def _sid_reg(reg: str) -> bool:
    try:
        return SID_FIRST <= parse_hex(reg) <= SID_LAST
    except ValueError:
        return False


def _sid_stores(facts: Facts) -> set[tuple[str, str]]:
    """(site, register) of every store into the SID: annotated register writes and the
    cross-references whose written range lies in `$D400-$D7FF`."""
    out: set[tuple[str, str]] = set()
    for r in facts.of("reg_write"):
        reg = str(r.data.get("reg") or "")
        if _sid_reg(reg) and r.data.get("access") != "read":
            out.add((r.data["site"], reg))
    for x in facts.of("xref"):
        d = x.data
        if d.get("kind") not in ("write", "modify"):
            continue
        base = str(d.get("base") or "")
        rs = [(parse_hex(lo), parse_hex(hi) - 1) for lo, hi in d.get("ranges") or []]
        if _sid_reg(base):
            rs.append((parse_hex(base), parse_hex(base)))
        for a, b in rs:
            if SID_FIRST <= a <= SID_LAST:
                b = min(b, a + 0x1F, SID_LAST)
                out.add((d["site"], hx(a) if a == b else f"{hx(a)}-{hx(b)}"))
    return out


def writers(facts: Facts) -> dict[str, dict[str, Any]]:
    """Routine id -> {'sites': {site: [registers]}, 'idiom': [...], 'profile': {...}} for every
    routine that stores into the SID (by an annotated site, the profile or a player idiom)."""
    owner = _owners(facts)
    out: dict[str, dict[str, Any]] = defaultdict(lambda: {"sites": {}, "idiom": [], "profile": {}})
    for site, reg in _sid_stores(facts):
        rid = owner.get(parse_hex(site))
        if rid is not None:
            out[rid]["sites"].setdefault(site, []).append(reg)
    for r in facts.of("idiom_match"):
        if r.data.get("family") == "player" and r.data.get("routine"):
            out[r.data["routine"]]["idiom"] += list(r.data.get("rules") or [])
    for r in facts.of("run_profile"):
        own = (r.data.get("writes") or {}).get("sid")
        if own:
            rid = r.data["routine"]
            scripts = {k: v.get("frames_active") for k, v in (r.data.get("scripts") or {}).items()
                       if isinstance(v, dict) and v.get("ran")}  # fmt: skip
            out[rid]["profile"] = {"voices": sorted(own), "scripts": scripts}
    return {k: out[k] for k in sorted(out, key=lambda k: parse_hex(k.split("$", 1)[1]))}


def silent(facts: Facts) -> bool:
    return not writers(facts)


def _entries(facts: Facts) -> dict[int, str]:
    """Routine entries, and the addresses of `JMP abs` stubs that lead to one (a jump table at
    a player's start: `JMP $3010` at `$3006`)."""
    entries = {parse_hex(r.data["entry"]): r.id for r in facts.of("routine")}
    img = facts.image
    for i in facts.of("ins"):
        a = parse_hex(i.id.split(":", 1)[1])
        seen, at = 0, a
        while img.read(at) == 0x4C and seen < 4 and at not in entries:
            at = img.read(at + 1) | img.read(at + 2) << 8
            seen += 1
        if at != a and at in entries:
            entries.setdefault(a, entries[at])
    return entries


def _callers(facts: Facts, owner: dict[int, str]) -> dict[str, list[tuple[str, str, str]]]:
    """Routine id -> [(site, caller routine id, edge kind)] for calls and jumps into its entry
    (or a stub leading to it) from another routine."""
    entries = _entries(facts)
    out: dict[str, list[tuple[str, str, str]]] = defaultdict(list)
    for e in facts.of("edge"):
        kind = e.data.get("kind")
        if kind not in ("call", "jump", "tail"):
            continue
        dst = entries.get(parse_hex(e.data["dst"]))
        src = owner.get(parse_hex(e.data["src"]))
        if dst is None or src is None or src == dst:
            continue
        out[dst].append((e.data["src"], src, str(kind)))
    return {k: sorted(set(v), key=lambda t: parse_hex(t[0])) for k, v in out.items()}


def _spans(facts: Facts, owner: dict[int, str], mine: set[str]) -> set[tuple[int, int]]:
    """The data ranges routines in `mine` access: accessor claims at their sites and their
    own reads and writes outside zero page and the chips, as
    (start, end past the last byte)."""
    out: set[tuple[int, int]] = set()
    for c in facts.of("accessor"):
        if any(owner.get(parse_hex(s)) in mine for s in c.data.get("sites") or []):
            out.add((parse_hex(c.data["start"]), parse_hex(c.data["end"])))
    for x in facts.of("xref"):
        d = x.data
        if d.get("io") == "yes" or owner.get(parse_hex(d["site"])) not in mine:
            continue
        for lo, hi in d.get("ranges") or []:
            a, b = parse_hex(lo), parse_hex(hi) - 1
            if a >= 0x100 and b >= a and not 0xD000 <= a < 0xE000:
                out.add((a, b + 1))
    return out


def _feeders(facts: Facts, owner: dict[int, str], spans: set[tuple[int, int]]) -> set[str]:
    """Routines that store into the data the SID writers use (who starts a sound)."""
    out: set[str] = set()
    for x in facts.of("xref"):
        d = x.data
        if d.get("kind") not in ("write", "modify") or d.get("io") == "yes":
            continue
        for lo, hi in d.get("ranges") or []:
            a, b = parse_hex(lo), parse_hex(hi) - 1
            if a >= 0x100 and any(s <= b and a < e for s, e in spans):
                rid = owner.get(parse_hex(d["site"]))
                if rid is not None:
                    out.add(rid)
    return out


def _module(facts: Facts, writer_ids: set[str]) -> set[str]:
    """Every routine of the architect's module that holds the most SID writers."""
    arch = (facts.semantics.get("_program") or {}).get("architecture")
    mods = arch.get("modules") if isinstance(arch, dict) else None
    best: tuple[int, list[str]] = (0, [])
    for m in mods or []:
        rs = [r if str(r).startswith("r:") else f"r:{r}" for r in m.get("routines") or []]
        n = len(writer_ids & set(rs))
        if n > best[0]:
            best = (n, rs)
    return set(best[1])


def sound_routines(facts: Facts) -> tuple[list[str], dict[str, int]]:
    """The SID writers (level 0); the routines that call them, store into their data or share
    the architect's sound module with them (level 1); the callers of those (level 2). Ids in
    address order and each one's level."""
    if "sound_routines" in facts.memo:
        return facts.memo["sound_routines"]  # type: ignore[no-any-return]
    owner = _owners(facts)
    calls = _callers(facts, owner)
    known = {r.id for r in facts.of("routine")}
    level = dict.fromkeys(writers(facts), 0)
    one = {src for rid in level for _s, src, _k in calls.get(rid, [])}
    one |= _feeders(facts, owner, _spans(facts, owner, set(level)))
    one |= _module(facts, set(level))
    for rid in sorted(one & known - set(level)):
        level[rid] = 1
    for rid in [k for k, v in level.items() if v == 1]:
        for _s, src, _k in calls.get(rid, []):
            level.setdefault(src, CALLER_DEPTH)
    out = sorted(level, key=lambda k: parse_hex(k.split("$", 1)[1])), level
    facts.memo["sound_routines"] = out
    return out


def _name(sem: dict[str, Any], labels: dict[int, str], key: str) -> str:
    rec = sem.get(key) or {}
    lab = rec.get("label") if isinstance(rec, dict) else None
    return str(lab or labels.get(parse_hex(key.split("$", 1)[1])) or key)


def _port(facts: Facts, addr: str) -> str:
    rec = facts.by_id().get(f"state_port:{addr}")
    return str(rec.data.get("port")) if rec is not None else "-"


def routine_lines(facts: Facts, sem: dict[str, Any], labels: dict[int, str]) -> list[str]:
    ids, level = sound_routines(facts)
    w = writers(facts)
    owner = _owners(facts)
    calls = _callers(facts, owner)
    args = {r.data["site"]: r.data for r in facts.of("call_arg")}
    by = facts.by_id()
    listed: set[str] = set()
    out = [
        f"## sound routines: {len(ids)} (level 0 writes the SID, with its listing; level 1 "
        "calls one, stores into its data or shares its module; level 2 calls a level 1; "
        "read any with `rc64 show routine XXXX --part all`)"
    ]
    for rid in ids:
        rec = sem.get(rid) or {}
        r = by.get(rid)
        if r is None:
            continue
        out.append("")
        out.append(f"### {rid} {_name(sem, labels, rid)} (level {level[rid]}; $01 at entry "
                   f"{_port(facts, r.data['entry'])})")  # fmt: skip
        if rec.get("purpose"):
            out.append(f"purpose: {rec['purpose']}")
        info = w.get(rid)
        if info:
            for site, regs in sorted(info["sites"].items(), key=lambda t: parse_hex(t[0])):
                out.append(f"writes {', '.join(sorted(set(regs)))} at {site}")
            for rule in info["idiom"]:
                out.append(f"player idiom: {rule}")
            if info["profile"]:
                p = info["profile"]
                ran = ", ".join(f"{k} {v} frames" for k, v in sorted(p["scripts"].items()))
                out.append(f"profile: writes {', '.join(p['voices'])}; ran in {ran or '-'}")
        for site, src, kind in calls.get(rid, []):
            a = args.get(site) or {}
            regs = " ".join(f"{k}={v}" for k, v in sorted((a.get("inputs") or {}).items()))
            ctx = f" contexts {len(a.get('contexts') or [])}" if a.get("contexts") else ""
            out.append(f"called ({kind}) at {site} from {src} {_name(sem, labels, src)}"
                       + (f" with {regs}" if regs else "") + ctx)  # fmt: skip
        if level[rid] == 0:
            out.append("listing:")
            blocks = [b for b in [*r.data["blocks"], *(r.data.get("shared") or [])]
                      if b not in listed]  # fmt: skip
            listed.update(blocks)
            out += listing(facts, blocks)
            if len(blocks) < len(r.data["blocks"]) + len(r.data.get("shared") or []):
                out.append("(code shared with a routine listed above is not repeated)")
    return out


def data_lines(facts: Facts, sem: dict[str, Any]) -> list[str]:
    """The data objects the sound routines read or write (accessor claims at their sites)."""
    ids, level = sound_routines(facts)
    spans = _spans(facts, _owners(facts), {r for r in ids if level[r] == 0})
    objs = []
    for o in facts.of("object"):
        d = o.data
        if d.get("class") == "code":
            continue
        s, e = parse_hex(d["start"]), parse_hex(d["end"])
        if any(s < b and a < e for a, b in spans):
            objs.append((s, e, o.id, d))
    out = [f"## data the sound routines read or write: {len(objs)} objects"]
    for s, e, oid, d in sorted(objs):
        key = next((k for k in (f"d:{hx(s)}", f"v:{hx(s)}", f"u:{hx(s)}") if k in sem), None)
        rec = sem.get(key) or {} if key else {}
        asset = rec.get("asset") if isinstance(rec.get("asset"), dict) else {}
        out.append(f"{oid} {hx(s)}-{hx(e - 1)} {rec.get('label') or '-'} kind "
                   f"{(asset or {}).get('kind') or d.get('kind') or d.get('class')}: "
                   f"{rec.get('purpose') or ''}".rstrip())  # fmt: skip
    fm = sem.get("_formats") or {}
    out.append("")
    out.append(f"## decoded formats: {len(fm)} (from the data pass)")
    for name, v in sorted(fm.items()):
        if isinstance(v, dict):
            vals = "; ".join(f"{x.get('value')}={x.get('meaning')}" for x in v.get("values") or [])
            out.append(f"{name} ({v.get('object')}, {v.get('kind')}): {vals}")
    return out


def irq_lines(facts: Facts, sem: dict[str, Any], labels: dict[int, str]) -> list[str]:
    ids, _lv = sound_routines(facts)
    mine = {parse_hex(r.split("$", 1)[1]) for r in ids}
    out = ["## interrupt handlers that reach a sound routine (the play rate)"]
    for h in facts.of("irq_handler"):
        d = h.data
        reach = [r for r in d.get("routines") or [] if parse_hex(r) in mine]
        if reach:
            lines = ", ".join(str(x) for x in d.get("lines") or []) or "unknown"
            out.append(
                f"{h.id} {d.get('kind')} vectors {', '.join(d.get('vectors') or [])}, "
                f"raster lines {lines}: reaches "
                + ", ".join(f"r:{r} {_name(sem, labels, 'r:' + r)}" for r in reach)
            )
    return out


def _usable(a: int) -> bool:
    """RAM the CPU sees with the boot's banking: below `$A000` or `$C000-$CFFF`."""
    return a < 0xA000 or 0xC000 <= a < 0xD000


def free_ranges(facts: Facts) -> list[tuple[int, int]]:
    """Runs of at least `FREE_MIN` bytes nothing loaded, or loaded but no object but an
    `unknown` one claims (bytes no pass found a use for)."""
    used = bytearray(facts.image.mask)
    objs = [(parse_hex(o.data["start"]), parse_hex(o.data["end"]), o.data.get("class"))
            for o in facts.of("object")]  # fmt: skip
    for s, e, cls in objs:
        if cls == "unknown":
            used[s:e] = bytes(e - s)
    for s, e, cls in objs:
        if cls != "unknown":
            used[s:e] = b"\x01" * (e - s)
    out = []
    a = 0x0200
    while a < 0x10000:
        if used[a] or not _usable(a):
            a += 1
            continue
        b = a
        while b < 0x10000 and not used[b] and _usable(b):
            b += 1
        if b - a >= FREE_MIN:
            out.append((a, b - 1))
        a = b
    return out


def image_lines(facts: Facts) -> list[str]:
    img = facts.image
    runs, a = [], 0
    while a < 0x10000:
        if not img.mask[a]:
            a += 1
            continue
        b = a
        while b < 0x10000 and img.mask[b]:
            b += 1
        runs.append(f"{hx(a)}-{hx(b - 1)}")
        a = b
    free = [f"{hx(s)}-{hx(e)} ({e - s + 1})" for s, e in free_ranges(facts)]
    return [
        f"## image: format {img.format}; loaded {', '.join(runs) or '-'}",
        f"free for the proof's driver (>= {FREE_MIN} bytes below $A000 or in $C000-$CFFF, "
        f"nothing loaded or no use found): {', '.join(free) or 'none'}",
    ]


def identity_lines(sem: dict[str, Any]) -> list[str]:
    ov = (sem.get("_program") or {}).get("overview")
    ident = ov.get("identification") if isinstance(ov, dict) else None
    return ["## identification (draft overview; cite `overview`)",
            json.dumps(ident, indent=1, ensure_ascii=False, sort_keys=True)]  # fmt: skip


def build(ws: Workspace, facts: Facts) -> str:
    from rc64.ai.routine_packet import tool_named  # noqa: PLC0415
    from rc64.semantics.shown import for_packet  # noqa: PLC0415

    sem = for_packet(facts)
    bare, _back = tool_named(facts)
    labels = bare.labels()
    view = bare.with_semantics(sem)
    lines = [
        f"# rc64 sound packet ({PROMPT_VERSION})",
        "Every routine that writes the SID, what calls it and with what, the data it reads and "
        "the memory a driver may use. Cite routine ids (r:$XXXX), sites ($XXXX), data ids and "
        "`overview`.",
        "",
        *identity_lines(sem),
        "",
        *terminology_lines(ws, facts.semantics),
        "",
        *([ANSWER_HEAD, *answer_lines(sem), ""] if written(sem) else []),
        *routine_lines(view, sem, labels),
        "",
        *data_lines(view, sem),
        "",
        *irq_lines(view, sem, labels),
        "",
        *image_lines(facts),
        "",
        "## order of the tracks",
        "music groups "
        + ", ".join(MUSIC_GROUPS)
        + "; then effects grouped "
        + ", ".join(GROUPS[4:])
        + ".",
    ]
    return _scrub("\n".join(lines) + "\n", ws)


def tables(facts: Facts) -> int:
    """How many data ranges the SID writers access (the tier's `tables` measure)."""
    return len(_spans(facts, _owners(facts), set(writers(facts))))
