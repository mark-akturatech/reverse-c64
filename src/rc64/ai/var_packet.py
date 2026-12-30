"""The variable packet: what one group's answer may depend on.

Facts with the tools' names (`routine_packet.tool_named`), so a packet is the same whether or
not an analysis ran since drafts were written; the overview, terminology, the brief (outside
the key) and the research leads that poke a member; then per cell its profile, numbered webs,
readers and writers with their draft names and purposes, and every access site as a short
listing excerpt. Never the group's own semantics records (writing them would move the key) and
never the workspace name. No caps: every site is shown.
"""

from __future__ import annotations

from typing import Any

from rc64 import show_packet
from rc64.ai import arrays, routine_packet, var_groups
from rc64.ai.overview_packet import _scrub
from rc64.analyze.util import hx, parse_hex
from rc64.cpu.decode import decode
from rc64.facts import Facts
from rc64.render.source import Renderer
from rc64.semantics import areas, name_against
from rc64.semantics.shown import WORD, for_packet, in_packet_file
from rc64.store.workspace import Workspace

TASK = "variables"
PROMPT_VERSION = "variables/1"
HEAD = (
    "Cite fact ids as rc64 prints them: cell_profile:$XXXX, cell_class:$XXXX, ins:$XXXX (any "
    "instruction), xref:$XXXX (keyed by the accessing instruction), r:$XXXX, and unknowns ids, "
    "`overview`, `research:N` or `kb:<what you looked up>`. Routine names are drafts and leads "
    "are hypotheses, not facts."
)
BEFORE, AFTER = 1, 2  # instructions shown around an access
KB_SPAN = 16  # a KB record about this cell, not a whole area (`0800-9FFF` BASIC text)


def own_keys(facts: Facts, g: var_groups.Group) -> set[str]:
    """The semantics keys a group's answer writes: `v:` and `d:` of each member."""
    return {f"{p}:{hx(c)}" for c in g.cells for p in ("v", "d")}


def routine_name(sem: dict[str, Any], tool: dict[int, str], rid: str) -> str:
    rec = sem.get(rid) or {}
    name = rec.get("label") if isinstance(rec, dict) else None
    try:
        a = parse_hex(rid[2:])
    except ValueError:
        return rid
    return str(name or tool.get(a) or rid)


def routine_line(sem: dict[str, Any], tool: dict[int, str], rid: str) -> str:
    rec = sem.get(rid) or {}
    purpose = rec.get("purpose") if isinstance(rec, dict) else None
    return f"{rid} {routine_name(sem, tool, rid)}" + (f' "{purpose}"' if purpose else "")


def program_lines(sem: dict[str, Any]) -> list[str]:
    """The overview, between markers the key leaves out."""
    return routine_packet.overview_lines(sem)


IO = range(0xD000, 0xE000)


def _code_spans(facts: Facts) -> list[tuple[int, int, str]]:
    return [(parse_hex(o.data["start"]), parse_hex(o.data["end"]), o.authority)
            for o in facts.of("object") if o.data["class"] == "code"]  # fmt: skip


def real_code(spans: list[tuple[int, int, str]], a: int) -> bool:
    """An instruction the program runs as code: inside a code object, and not a guess of code
    over the I/O registers (data decoded as code is no access of a cell)."""
    for s, e, auth in spans:
        if s <= a < e:
            return not (a in IO and auth == "inferred")
    return False


def sites(facts: Facts, cell: int) -> list[int]:
    """Every instruction that reads or writes the cell: xrefs whose ranges hold it, but for
    sites inside data objects (or inferred code over the I/O registers)."""
    area = var_groups.profiles(facts).get(cell)
    if area is not None and area.data.get("area"):
        here = areas.at(facts, cell)
        return list(here.sites) if here is not None else []
    spans = _code_spans(facts)
    got: set[int] = set()
    for x in facts.of("xref"):
        d = x.data
        if d["mode"] in ("imm", "rel"):
            continue
        if any(parse_hex(lo) <= cell < parse_hex(hi) for lo, hi in d.get("ranges") or []):
            a = parse_hex(d["site"])
            if real_code(spans, a):
                got.add(a)
    return sorted(got)


class Listing:
    """Instruction text in tool names, and each instruction's block and routines."""

    def __init__(self, facts: Facts, pk: show_packet.Packet) -> None:
        self.facts = facts
        self.pk = pk
        self.rnd = Renderer(facts, packet=True)  # (the text the packets were keyed on)
        self.block: dict[int, list[int]] = {}
        for b in facts.of("block"):
            ins = [parse_hex(a) for a in b.data["ins"]]
            for a in ins:
                self.block[a] = ins

    def text(self, a: int) -> str:
        ins = decode(self.facts.image.read, a)
        raw = " ".join(f"{b:02X}" for b in ins.raw)
        txt = self.rnd.text(ins) or f".byte {','.join(f'${b:02X}' for b in ins.raw)}"
        return f"{a:04X}  {raw:8}  {txt}"

    def excerpt(self, a: int) -> list[str]:
        seq = self.block.get(a, [a])
        i = seq.index(a) if a in seq else 0
        out = []
        for x in seq[max(0, i - BEFORE) : i + AFTER + 1]:
            out.append(("  > " if x == a else "    ") + self.text(x))
        return out


def web_lines(d: dict[str, Any], sem: dict[str, Any], tool: dict[int, str]) -> list[str]:
    webs = var_groups.webs_of(d)
    if len(webs) < 2 or webs[0].get("all"):
        return ["webs: 1 (every reader and writer shares one value)"]
    out = [f"webs: {len(webs)} (uses in different webs never share a value: name each web)"]
    for n, w in enumerate(webs, 1):
        names = ", ".join(routine_line(sem, tool, r) for r in w["routines"])
        out.append(f"  web {n}{' (local)' if w.get('local') else ''}: {names}")
        if w.get("sites"):
            out.append(f"    sites {' '.join(w['sites'])}")
    return out


def kb_lines(cell: int) -> list[str]:
    """What the KB says about the cell's address (a system cell the program may use as such)."""
    from rc64 import kbdata  # noqa: PLC0415

    out = []
    for r in kbdata.records():
        if r.get("space") != "c64" or not r.get("name"):
            continue
        lo, _, hi = str(r["key"]).partition("-")
        try:
            a, b = int(lo, 16), int(hi or lo, 16)
        except ValueError:
            continue
        if a <= cell <= b and b - a < KB_SPAN:
            out.append(f"kb {r['key']}: {' '.join(str(r['name']).split())} [kb:addr {hx(cell)}]")
    return out


def area_lines(facts: Facts, cell: int) -> list[str]:
    """What an area holds, and how its name is used."""
    a = areas.at(facts, cell)
    if a is None:
        return []
    size = f", {a.end - a.start} bytes ({hx(a.start)}-{hx(a.end - 1)})" if a.end else ""
    at = ", ".join(hx(p) for p in a.places)
    out = [f"a memory area outside the program{size}, not one cell: name what the whole area "
           "holds (a list ends in _list). The source writes every address in it as this name plus "
           f"a distance. The code names {at}."]  # fmt: skip
    for c in facts.of("copy"):
        s, d = parse_hex(c.data["src"]), parse_hex(c.data["dst"])
        for x, way, y in ((s, "to", d), (d, "from", s)):
            if x in a.places or a.end and a.start <= x < a.end:
                name = facts.labels().get(y, hx(y))
                out.append(f"  {hx(x)}: {c.data['len']} bytes copied {way} {name} [{c.id}]")
    for v in facts.of("vic_layout_fact"):
        if any(v.data.get(k) == hx(cell) for k in ("screen", "charset", "bitmap")):
            what = next(k for k in ("screen", "charset", "bitmap") if v.data.get(k) == hx(cell))
            out.append(f"  the VIC can show it as its {what} [{v.id}]")
    return out


def cell_lines(
    facts: Facts,
    pk: show_packet.Packet,
    lst: Listing,
    sem: dict[str, Any],
    tool: dict[int, str],
    cell: int,
) -> list[str]:
    prof = pk.profiles[cell]
    d = prof.data
    cls = next((c.data for c in facts.of("cell_class") if parse_hex(c.data["cell"]) == cell), {})
    out = [
        f"## cell {hx(cell)}  tool name {tool.get(cell, '-')}  class "
        f"{cls.get('class', '-')}  write class {d['write_class']}  [{prof.id}]"
    ]
    if d.get("area"):
        out[0] = f"## cell {hx(cell)}"
        out += area_lines(facts, cell)
    else:
        out += show_packet.cell_line(pk, prof, "profile")
    out += kb_lines(cell)
    out += web_lines(d, sem, tool)
    for what in ("readers", "writers"):
        rs = d.get(what, [])
        out.append(f"{what}: " + ("; ".join(routine_line(sem, tool, r) for r in rs) or "-"))
    at = sites(facts, cell)
    out.append(f"sites ({len(at)}):")
    for a in at:
        owners = pk.owners(a)
        who = ", ".join(f"{r} {routine_name(sem, tool, r)}" for r in owners) or "no routine"
        out.append(f"  in {who}")
        out += lst.excerpt(a)
    return out


def _shared(ws: Workspace, facts: Facts) -> tuple[Facts, show_packet.Packet, Listing]:
    """The tool-named facts, packet index and listing, built once per loaded facts."""
    if "var_packet" not in facts.memo:
        named, _back = routine_packet.tool_named(facts)
        bare = named.with_semantics({})
        pk = show_packet.Packet(ws, bare)
        pk.profiles = var_groups.profiles(bare)
        facts.memo["var_packet"] = (bare, pk, Listing(bare, pk))
    got: tuple[Facts, show_packet.Packet, Listing] = facts.memo["var_packet"]
    return got


def place_lines(text: str, sem: dict[str, Any], tool: dict[int, str]) -> list[str]:
    """What the other places the packet's code names are called by now and why (the listings keep
    the tools' names). Only in the file the agent reads: a neighbour's name moves no key."""
    if not in_packet_file():
        return []
    at = {name: a for a, name in tool.items()}
    said = sorted({at[w] for w in WORD.findall(text) if w in at})
    out = []
    for a in said:
        rec = next((r for k in ("v", "d", "u") if isinstance(r := sem.get(f"{k}:{hx(a)}"), dict)
                    and r.get("label")), None)  # fmt: skip
        if rec is not None:
            out.append(f"{tool[a]} is {rec['label']}: {rec.get('purpose') or '-'}")
    head = "## places the code above names (drafts of the other groups)"
    return ["", head, *out] if out else []


def build(ws: Workspace, facts: Facts, gid: str) -> str:
    """The packet text for one variable group."""
    g = var_groups.group_of(facts, gid)
    mine = own_keys(facts, g)
    sem = {k: v for k, v in for_packet(facts).items() if k not in mine}
    bare, pk, lst = _shared(ws, facts)
    tool = bare.labels()
    words: set[str] = set()
    for c in g.cells:
        for r in var_groups.accessors(pk.profiles[c].data):
            rec = sem.get(r) or {}
            words |= routine_packet.sig_words(
                f"{str(rec.get('label', '')).replace('_', ' ')} {rec.get('purpose', '')}"
            )
    brief = routine_packet.brief_lines(sem)
    lines = [
        f"# rc64 variable packet ({PROMPT_VERSION}): {g.gid} "
        f"({len(g.cells)} cell{'s' if len(g.cells) != 1 else ''}: "
        f"{', '.join(hx(c) for c in g.cells)})",
        HEAD,
        "",
        *program_lines(sem),
        "",
        *routine_packet.terminology_lines(ws),
        "",
        *brief,
        *([""] if brief else []),
        *routine_packet.lead_lines(sem, words, set(g.cells)),
    ]
    lines += name_against.section(facts.semantics, mine)
    recs = arrays.lines(bare, [(c, c + 1) for c in g.cells])
    if recs:
        lines += ["", *recs[:-1]]
    for c in g.cells:
        lines += ["", *cell_lines(bare, pk, lst, sem, tool, c)]
    lines += place_lines("\n".join(lines), sem, tool)
    return _scrub("\n".join(lines) + "\n", ws)


def key(text: str) -> str:
    from rc64.ai import answers  # noqa: PLC0415

    return answers.key(TASK, routine_packet.keyed(text), PROMPT_VERSION)
