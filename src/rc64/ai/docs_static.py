"""The deterministic docs: CHEATS.md, PATTERNS.md and SOURCE_GUIDE.md,
written from the semantics and the facts with no model call, each ending in "Still open".

- CHEATS.md: the pokes the cheat-finder derived and rc64 tested on VICE, in the owner's table
  (cheat, address, change to, original, tested), grouped by the module of the code they
  change; then the game variables with their addresses, so a reader can set them.
- PATTERNS.md: per module, the techniques a reader of a routine cited (the KB topics in its
  claims, header or findings; a KB match no reader cited is counted, not listed), the known
  algorithms and the idioms rc64 matched, each with the routines it is in.
- SOURCE_GUIDE.md: the modules with their routines and purposes, a reading order (the main
  loop's routine, then callees depth first) and the module dependencies (cross-module calls);
  the source file of a module when the render wrote one. With no modules assigned, one module
  of every routine, said so.
"""

from __future__ import annotations

import re
from collections import defaultdict
from pathlib import Path
from typing import Any

from rc64.ai import docs_packet, findings, poke_tests, questions
from rc64.ai.docs_write import ORIGINAL, Shown, _title, render
from rc64.analyze.util import parse_hex
from rc64.facts import Facts
from rc64.store.workspace import Workspace
from rc64.style import wording

FILES = {"cheats": "CHEATS.md", "patterns": "PATTERNS.md", "source_guide": "SOURCE_GUIDE.md"}
PLAIN = {"copy-protection": "Copy protection"}  # (the topic is about cracks as well)
KB_TOPIC = re.compile(r"kb:topic:([a-z0-9-]+)")


def _key(rid: str) -> int:
    try:
        return parse_hex(rid.rsplit("$", 1)[-1][:4])
    except ValueError:
        return 1 << 20


def modules(facts: Facts) -> tuple[list[tuple[str, str, list[str]]], bool]:
    """(name, purpose, routine ids) per module, and whether the architect assigned them."""
    arch = docs_packet.program(facts.semantics).get("architecture")
    known = sorted((r.id for r in facts.of("routine")), key=_key)
    mods = arch.get("modules") or [] if isinstance(arch, dict) else []
    if not mods:
        return [("program", "every routine of the program", known)], False
    from rc64.render.output import module_heads  # noqa: PLC0415

    heads = module_heads(facts, lambda t: t)  # (as the source files say it)
    out, seen = [], set()
    for m in mods:
        rs = [r for r in m.get("routines") or [] if r in known]
        seen.update(rs)
        out.append((str(m.get("name")), heads.get(str(m.get("name")), ("", ""))[1], rs))
    rest = [r for r in known if r not in seen]
    if rest:
        out.append(("other", "routines in no module", rest))
    return out, True


def owner_of(facts: Facts) -> dict[int, str]:
    from rc64.ai.architect_packet import _owners  # noqa: PLC0415

    return _owners(facts)


def _still(ws: Workspace, sh: Shown, subjects: set[str]) -> list[str]:
    """The page's "Still open": the analysts' questions about what it lists, counted (they stay
    with their routines and variables)."""
    if questions.written(sh.sem):
        return []
    n = sum(1 for q in docs_packet.open_questions(ws, sh.sem) if q["subject"] in subjects)
    rows = [f"{n} question(s) about the variables listed here are in their comments."] if n else []
    return ["", "## Still open", "", *(rows or ["Nothing open."])]


# ---- CHEATS.md ---------------------------------------------------------------------------------


# (no `POKE` before `RUN`: a file that unpacks or moves itself writes over what it changed)
USE = ("To use a cheat, start the program, open the VICE monitor (`ALT+H`), enter "
       "`> address value` (several values fill the bytes from the address on) and `x` to "
       "go back.")  # fmt: skip
USE_CART = ("The program is a cartridge: its bytes are in ROM, where a `POKE` changes nothing. To "
            "use a cheat, change the bytes in the source and build it again.")  # fmt: skip


def _not_run(p: dict[str, Any]) -> bool:
    """No run of the poke's test gave a result: the page must not say it was tested."""
    t = p.get("test") or {}
    return not t.get("verdict") or str(t.get("reason") or "").startswith(poke_tests.NOT_RUN)


def cheats(ws: Workspace, facts: Facts, sh: Shown) -> str:
    prog = docs_packet.program(facts.semantics)
    pk = prog.get("pokes")
    pokes = list(pk.get("pokes") or []) if isinstance(pk, dict) else []
    owner = owner_of(facts)
    mods, _assigned = modules(facts)
    mod_of = {r: name for name, _p, rs in mods for r in rs}
    title = _title(facts.semantics)
    tried = [p for p in pokes if not _not_run(p)]
    how = ("Each cheat was tested on VICE from the program's own start, unless its row says "
           "otherwise." if tried or not pokes else
           "The cheats are worked out from the code; none has been tested on VICE.")  # fmt: skip
    cart = ws.program_format in ("crt", "cartrom")
    out = [
        f"# {title[:1].upper() + title[1:]}: cheats",
        "",
        f"{ORIGINAL} {how}",
        "",
        USE_CART if cart else USE,
    ]
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    failed = []
    for p in pokes:
        if (p.get("test") or {}).get("verdict") == "refuted":
            failed.append(p)
            continue
        addrs = [parse_hex(str(b["addr"])) for b in p.get("bytes") or []]
        rid = next((owner[a - k] for a in addrs for k in (0, 1, 2) if a - k in owner), None)
        if rid is None:
            rid = next((c for c in p.get("cites") or [] if c.startswith("r:")), None)
        groups[mod_of.get(rid or "", "data")].append(p)
    for name in [m[0] for m in mods] + ["data"]:
        mine = groups.get(name)
        if not mine:
            continue
        head = "Tables and start values" if name == "data" else name.replace("_", " ").capitalize()
        out += ["", f"## {head}", "",
                "| Cheat | Address | Change to | Original | Tested on VICE |",
                "| --- | --- | --- | --- | --- |"]  # fmt: skip
        for p in mine:
            t = p.get("test") or {}
            why = sh.text(str(t.get("reason") or "not run"))
            tested = ("not tested" if _not_run(p) else "yes" if t.get("verdict") == "confirmed"
                      else f"not confirmed ({why})")  # fmt: skip
            for i, (addr, new, old) in enumerate(runs(p.get("bytes") or [])):
                what = sh.text(str(p.get("effect") or p.get("id"))) if i == 0 else "(and)"
                out.append(f"| {what} | `{addr}` | `{new}` | `{old}` |"
                           f" {tested if i == 0 else ''} |")  # fmt: skip
    if failed:
        out += ["", "## Tried and did not work", ""]
        out += [f"- {sh.text(str(p.get('effect') or p.get('id')))} "
                f"({', '.join(f'`{a}` = `{n}`' for a, n, _o in runs(p.get('bytes') or []))}): "
                f"{sh.text(str((p.get('test') or {}).get('reason')))}" for p in failed]  # fmt: skip
    if not pokes:
        out += ["", "No cheats have been derived yet."]
    gv = [r for r in findings.current(ws.root, facts) if r["kind"] == "game_variable"
          and r["subject"].startswith("v:")]  # fmt: skip
    if gv:
        out += ["", "## Game variables", "",
                "Set one in the monitor to change the game while it runs.", "",
                "| Address | What it holds |", "| --- | --- |"]  # fmt: skip
        for r in sorted(gv, key=lambda r: _key(r["subject"])):
            role = f" ({r['role']})" if r.get("role") not in (None, "other") else ""
            out.append(f"| {sh.thing(r['subject'])} | {r['text']}{role} |")
    return "\n".join(out + _still(ws, sh, {r["subject"] for r in gv})) + "\n"


def runs(bs: list[dict[str, Any]]) -> list[tuple[str, str, str]]:
    """A poke's bytes as runs of neighbouring addresses: (first address, new bytes, old)."""
    out: list[list[Any]] = []
    for b in bs:
        a = parse_hex(str(b["addr"]))
        new, old = str(b["value"]).lstrip("$"), str(b.get("old") or "").lstrip("$")
        if out and out[-1][0] + len(out[-1][1]) == a:
            out[-1][1].append(new)
            out[-1][2].append(old)
        else:
            out.append([a, [new], [old]])
    return [(f"${a:04X}", " ".join(n), " ".join(o).strip()) for a, n, o in out]


# ---- PATTERNS.md -------------------------------------------------------------------------------


def cited_topics(ws: Workspace, facts: Facts) -> dict[str, set[str]]:
    """Routine -> KB topics a reader of it cited (claims, header, findings)."""
    out: dict[str, set[str]] = defaultdict(set)
    for k, v in facts.semantics.items():
        if not k.startswith("r:") or not isinstance(v, dict):
            continue
        text = str(v.get("header") or "")
        for c in (v.get("ai") or {}).get("claims") or []:
            text += " " + " ".join(c.get("cites") or [])
        out[k].update(KB_TOPIC.findall(text))
    for r in findings.current(ws.root, facts):
        out[r["subject"]].update(KB_TOPIC.findall(" ".join(r["cites"])))
    return out


def topic_title(slug: str) -> str:
    """A KB topic's title (its slug in words when the KB has none)."""
    if slug in PLAIN:
        return PLAIN[slug]
    from rc64.ai import data_kb  # noqa: PLC0415

    kb = data_kb._kb()
    try:
        rec = kb.topic(slug)[0] if kb is not None else None
    except Exception:  # noqa: BLE001 (a missing topic is shown by its slug)
        rec = None
    title = getattr(rec, "data", rec if isinstance(rec, dict) else {}) or {}
    got = title.get("title") if isinstance(title, dict) else None
    return str(got) if got else slug.replace("-", " ").capitalize()


# Reader titles for the known algorithms and idiom families (their ids are the tool's words).
ALGORITHMS = {
    "multiply_8x8": "8-bit multiply", "multiply_16": "16-bit multiply", "divide": "division",
    "prng": "pseudo-random numbers", "bcd_add": "decimal (BCD) addition", "checksum": "checksum",
    "hex_print": "printing hex numbers", "decimal_print": "printing decimal numbers",
    "joystick_decode": "joystick decoding", "keyboard_scan": "keyboard scan",
    "sprite_sort": "sprite sort", "line_draw": "line drawing", "circle_draw": "circle drawing",
}  # fmt: skip
IDIOMS = {"player": "music player", "decruncher": "decruncher", "library": "library code"}


def _said(ids: dict[str, str], key: object) -> str:
    return ids.get(str(key), str(key).replace("_", " "))


def patterns(ws: Workspace, facts: Facts, sh: Shown) -> str:
    from rc64.ai import program_kb  # noqa: PLC0415

    mods, _assigned = modules(facts)
    cited = cited_topics(ws, facts)
    idioms = defaultdict(list)
    for im in facts.of("idiom_match"):
        idioms[str(im.data.get("routine"))].append(im)
    title = _title(facts.semantics)
    out = [f"# {title[:1].upper() + title[1:]}: patterns", "",
           f"Techniques and idioms that recur in the program, per module. {ORIGINAL} A "
           "technique is listed when a reader of the routine named it; known algorithms and "
           "idioms are matched from the code's shape."]  # fmt: skip
    summ = program_kb.summary(facts, [(n, rs) for n, _p, rs in mods])
    for g in summ:
        rows = []
        for t in g["topics"]:
            mine = [r for r in t["routines"] if t["topic"] in cited.get(r, set())]
            if mine:
                rows.append(
                    f"- **{PLAIN.get(t['topic'], t['title'])}**: "
                    + ", ".join(sh.thing(r) for r in mine)
                )
        rids = [r for n, _p, rs in mods if n == g["name"] for r in rs]
        extra = sorted({t for r in rids for t in cited.get(r, set())}
                       - {t["topic"] for t in g["topics"]})  # fmt: skip
        for t in extra:
            mine = [r for r in rids if t in cited.get(r, set())]
            rows.append(f"- **{topic_title(t)}**: " + ", ".join(sh.thing(r) for r in mine))
        for a in g["algorithms"]:
            rows.append(f"- **{_said(ALGORITHMS, a['algorithm']).capitalize()}** (a known "
                        f"algorithm): {sh.thing(a['routine'])}")  # fmt: skip
        for r in rids:
            for im in idioms.get(r, []):
                rows.append(
                    f"- **{_said(IDIOMS, im.data.get('family')).capitalize()}** (an idiom: "
                    f"{'; '.join(im.data.get('rules') or [])}): {sh.thing(r)}"
                )
        if rows:
            out += ["", f"## {g['name'].replace('_', ' ').capitalize()}", "", *rows]
    if not any(ln.startswith("- ") for ln in out):
        out += ["", "No technique recurs."]
    return "\n".join(out + _still(ws, sh, set())) + "\n"


# ---- SOURCE_GUIDE.md ---------------------------------------------------------------------------


def _edges(facts: Facts) -> dict[str, list[str]]:
    out: dict[str, list[str]] = defaultdict(list)
    for cg in facts.of("call_graph"):
        for a, b in cg.data.get("edges") or []:
            if b not in out[a]:
                out[a].append(b)
    return out


def reading_order(facts: Facts) -> list[str]:
    arch = docs_packet.program(facts.semantics).get("architecture")
    start = ((arch or {}).get("main_loop") or {}).get("routine") if isinstance(arch, dict) else None
    known = sorted((r.id for r in facts.of("routine")), key=_key)
    edges = _edges(facts)
    roots = [start] if start in known else []
    roots += [r for r in known if not any(r in v for v in edges.values())]
    seen: list[str] = []

    def walk(r: str) -> None:
        if r in seen or r not in known:
            return
        seen.append(r)
        for c in sorted(edges.get(r, []), key=_key):
            walk(c)

    for r in [*roots, *known]:
        walk(r)
    return seen


def source_guide(ws: Workspace, facts: Facts, sh: Shown) -> str:
    mods, assigned = modules(facts)
    mod_of = {r: n for n, _p, rs in mods for r in rs}
    title = _title(facts.semantics)
    out = [f"# {title[:1].upper() + title[1:]}: source guide", "",
           f"Where the code is and the order to read it in. {ORIGINAL}"]  # fmt: skip
    if not assigned:
        out += ["", "Modules are not assigned yet: every routine is listed as one module."]
    out += ["", "## Modules"]
    for name, purpose, rs in mods:
        f = _file(ws.root, name)
        out += ["", f"### {name}" + (f" (`{f}`)" if f else ""), "", sh.text(purpose), ""]
        for r in rs:
            rec = facts.semantics.get(r) or {}
            p = sh.text(str(rec.get("purpose") or "")) if isinstance(rec, dict) else ""
            out.append(f"- {sh.thing(r)}" + (f": {p}" if p else ""))
    out += ["", "## Reading order", "",
            "The main loop first, then what it calls, depth first; then the routines nothing "
            "calls (interrupt handlers and entry points).", ""]  # fmt: skip
    out += [f"{i}. {sh.thing(r)} ({mod_of.get(r, '-')})"
            for i, r in enumerate(reading_order(facts), 1)]  # fmt: skip
    deps: dict[str, set[str]] = defaultdict(set)
    for a, bs in _edges(facts).items():
        for b in bs:
            ma, mb = mod_of.get(a), mod_of.get(b)
            if ma and mb and ma != mb:
                deps[ma].add(mb)
    out += ["", "## Module dependencies", ""]
    out += [f"- `{m}` calls into " + ", ".join(f"`{x}`" for x in sorted(deps[m]))
            for m, _p, _r in mods if deps.get(m)] or ["No module calls into another."]  # fmt: skip
    return "\n".join(out + _still(ws, sh, set())) + "\n"


def _file(root: Path, module: str) -> str | None:
    for p in (root / "src" / f"{module}.asm", root / "src" / module / f"{module}.asm"):
        if p.is_file():
            return str(p.relative_to(root))
    return None


def write(ws: Workspace, facts: Facts) -> list[Path]:
    sh = Shown(ws, facts)
    out = []
    for doc, fn in (("cheats", cheats), ("patterns", patterns), ("source_guide", source_guide)):
        p = ws.root / "docs" / FILES[doc]
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(wording.page(fn(ws, facts, sh)), encoding="utf-8")
        out.append(p)
    render(ws, facts, "readme")  # its docs table now lists these pages too
    return out
