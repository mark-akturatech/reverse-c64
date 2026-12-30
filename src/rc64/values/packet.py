"""The question "what are these numbers?" for a whole program: its source as its reader sees it,
with the address of every number that has no name, and the cells the code compares or sets to
several numbers, each of which needs an answer.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

from rc64.ai.deep_packet import FRAME
from rc64.analyze.util import hx, parse_hex
from rc64.facts import Facts
from rc64.render import settled, shapes, sprite_records
from rc64.render.source import Renderer
from rc64.store.workspace import Workspace

TASK = "values"
SUBJECT = "program"
PROMPT_VERSION = "values/3"
FILES = ("main.asm", "src/io.asm", "src/const.asm", "src/layout.asm")
PLAIN = {0x00, 0x01, 0xFF}  # clears, steps and minus one say what they are
MASKS = {0x0F, 0xF0, 0x7F, 0x80}  # halves and the top bit of a byte
MASKED = ("and", "ora", "eor", "bit")
CHIPS = range(0xD000, 0xDE00)
PORT = range(0x0000, 0x0002)
LOW = 0x0200  # (what lies below is the program's variables: a run left their values)
TWO = 2  # different numbers a cell is compared with (or three it is set to) before it is asked


@dataclass
class Desk:
    """What an answer may name, gathered once."""

    ws: Workspace
    facts: Facts
    labels: dict[int, str]
    taken: set[str]
    immediates: dict[int, int] = field(default_factory=dict)  # instruction -> its plain number
    data: dict[int, int] = field(default_factory=dict)  # byte written as a plain number
    tables: dict[int, tuple[int, str]] = field(default_factory=dict)  # plain data: end, name
    must: set[int] = field(default_factory=set)  # numbers in the code an answer accounts for
    asked: dict[str, dict[str, Any]] = field(default_factory=dict)  # cell -> its numbers
    lines: list[str] = field(default_factory=list)
    places: dict[str, int] = field(default_factory=dict)  # the labels in the source
    values: dict[str, int] = field(default_factory=dict)  # the labels and constants there are

    @staticmethod
    def of(ws: Workspace, facts: Facts) -> Desk:
        r = Renderer(facts)
        out = r.render(ws.input_path.name, flat=True)
        code = facts.ins()
        d = Desk(ws, facts, r.labels, {*r.labels.values(), *r.named.values(), *r.aliases.defs})
        if r.constants is not None:
            d.taken |= set(r.constants.values)
            d.values = dict(r.constants.values)
        d.values |= dict(r.aliases.defs)
        d.places = {n: a for a, n in r.named.items() if a in r.internal}
        d.values |= {n: a for a, n in {**r.labels, **r.named}.items()}
        for file, rows in out.rows.items():
            if file in FILES:
                continue
            d.lines += ["", f"# file {file}", ""]
            for row in rows:
                if row.text is None:
                    continue
                text = FRAME.sub("//---", row.text).rstrip()
                said = text.split("//")[0].strip()
                if row.span is not None and row.span[2] and said.startswith(".byte $"):
                    d._plain(row.span)
                if row.span is not None and row.raw is None:
                    text = d._row(text, row.span[0], row.span[1], code)
                if text or d.lines[-1]:
                    d.lines.append(text)
        d.asked = dict(_asked(facts, d))
        at, data = _named(facts, ws.input_path.name)
        d.must = {a for a in d.immediates if a not in at and _open(code, a)}
        d.tables = {s: x for s, x in d.tables.items()
                    if s >= LOW and x[0] - s > 1 and not data & set(range(s, x[0]))}  # fmt: skip
        return d

    def _plain(self, span: tuple[int, int, str | None]) -> None:
        o = next((x for x in self.facts.of("object") if x.id == span[2]), None)
        if o is not None and not _picture(self, o):
            s = parse_hex(o.data["start"])
            end = max(span[1], self.tables.get(s, (0, ""))[0])
            self.tables[s] = end, self.labels.get(s, hx(s))

    def _row(self, text: str, s: int, e: int, code: dict[int, Any]) -> str:
        said = text.split("//")[0]
        if s in code and code[s]["mode"] == "imm" and "#$" in said:
            self.immediates[s] = int(code[s]["op"])
        elif said.strip().startswith(".byte $"):
            self.data |= {a: self.facts.image.read(a) for a in range(s, e)}
        else:
            return text
        return f"{hx(s)} {text.strip()}"

    def packet(self) -> str:
        out = [
            f"# Numbers packet ({PROMPT_VERSION})",
            "",
            "The whole source of one finished Commodore 64 program. A line that begins with an "
            "address holds plain numbers: cite that address (a `.byte` row's first byte is there, "
            "the next one after it).",
            "",
            f"## Cells and tables that take several numbers ({len(self.asked)}): each is in a "
            "group's `cells` or in `left` with the reason",
        ]
        for cell, d in self.asked.items():
            numbers = "; ".join(f"{how} {', '.join(vs)}" for how, vs in d["said"].items())
            out.append(f"- {cell} {d['name']}: {numbers}")
        out += [
            "",
            f"## Tables written as plain numbers ({len(self.tables)}): each is in a group's "
            "`bytes`, in `tables`, or in `kept` with the reason",
            *(f"- {hx(a)}-{hx(e - 1)} {name}" for a, (e, name) in sorted(self.tables.items())),
            "",
            f"## Numbers in the code to account for ({len(self.must)}): each is in a group's "
            "`uses`, in `also`, or in `kept` with the reason",
            ", ".join(hx(a) for a in sorted(self.must)),
        ]
        return "\n".join([*out, *self.lines]) + "\n"


def _named(facts: Facts, title: str) -> tuple[set[int], set[int]]:
    """The numbers in the code and the bytes that have a name without an answer."""
    prog = {k: v for k, v in (facts.semantics.get("_program") or {}).items() if k != TASK}
    r = Renderer(facts.with_semantics({**facts.semantics, "_program": prog}))
    r.render(title)
    c = r.constants
    return (set(c.at), set(c.data)) if c is not None else (set(), set())


def _picture(d: Desk, o: Any) -> bool:
    """The source shows the object's bytes as a picture already."""
    name = d.labels.get(parse_hex(o.data["start"]), "").rpartition("__")[2]
    return (
        settled.kind(d.facts.semantics, o.id, None) in ("sprites", "charset", "bitmap")
        or sprite_records.pictures(name)
        or bool(shapes.PICTURE.search(name) and not shapes.VALUES.search(name))
    )


def _open(code: dict[int, Any], a: int) -> bool:
    """The number at `a` has to be accounted for: no plain step or mask, and no value that goes
    straight into a chip's register (its line says what that does)."""
    i = code[a]
    v = int(i["op"])
    if v in PLAIN or (i["mn"] in MASKED and v in MASKS):
        return False
    n = code.get(a + 2)
    if i["mn"] in ("lda", "ldx", "ldy") and n is not None and n["mn"] == f"st{i['mn'][2]}":
        to = n.get("op")
        return not (n["mode"] in ("abs", "zp") and to is not None
                    and (int(to) in CHIPS or int(to) in PORT))  # fmt: skip
    return True


def _asked(facts: Facts, d: Desk) -> Iterator[tuple[str, dict[str, Any]]]:
    """The cells that are compared with several plain numbers, or set to several and compared."""
    for p in facts.of("cell_profile"):
        cell = parse_hex(p.data["cell"])
        said: dict[str, dict[str, list[str]]] = {}
        for how, key in (("compared with", "compares"), ("set to", "stores")):
            for v, sites in (p.data.get(key) or {}).items():
                mine = [s for s in sites if parse_hex(s) in d.immediates]
                if key == "stores":  # (the load before the store holds the number)
                    mine = list(sites)
                if mine:
                    said.setdefault(how, {})[v] = mine
        n = {how: len(vs) for how, vs in said.items()}
        if n.get("compared with", 0) >= TWO or (
            n.get("compared with") and n.get("set to", 0) > TWO
        ):
            yield p.data["cell"], {
                "name": d.labels.get(cell, p.data["cell"]),
                "said": {how: [f"{v} at {', '.join(s)}" for v, s in vs.items()]
                         for how, vs in said.items()}}  # fmt: skip
