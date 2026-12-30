"""Named constants in the source: the immediates an `index_set` ties to
an entry somebody named are written `#MSG_SELECT_SPELL`, a loop's bound `#ENEMY_PLANE_COUNT`,
the command bytes of a decoded stream by name in their `.byte` rows, and a sprite pointer's
value as the expression the VIC uses. `src/const.asm` gets the definitions the source uses.

A value nothing names stays a number and is listed in `wanted`. Every definition and every use is
evaluated against the image before a line is written (PLAN 2.7 rule 14)."""

from __future__ import annotations

import itertools
import re
from dataclasses import dataclass, field
from typing import Any

from rc64 import kbdata, kickexpr
from rc64.analyze.util import hx, parse_hex
from rc64.facts import Facts
from rc64.render import chip_index, colours
from rc64.render.constant_names import CONST, Named, Namer, label_words, made_up, tool_name
from rc64.render.tree import PlanError
from rc64.values import record

BUILT_IN = {"DARK_GRAY", "DARK_GREY", "LIGHT_RED", "LIGHT_GREEN", "LIGHT_BLUE", "LIGHT_GRAY",
            "LIGHT_GREY"}  # fmt: skip


class ConstantError(PlanError):
    pass


@dataclass
class Constants:
    at: dict[int, str] = field(default_factory=dict)  # instruction -> its operand, without `#`
    data: dict[int, str] = field(default_factory=dict)  # data byte -> constant
    listed: set[int] = field(default_factory=set)  # those in a table: no row of its own for each
    coloured: set[int] = field(default_factory=set)  # stores of a color its load names
    unsure: set[int] = field(default_factory=set)  # stores where 8 and up may be no plain color
    refs: dict[int, set[int]] = field(default_factory=dict)  # instruction -> labels it names
    blocks: list[tuple[str, list[tuple[str, str, int]]]] = field(default_factory=list)
    wanted: list[dict[str, Any]] = field(default_factory=list)
    unused: list[str] = field(default_factory=list)  # overrides the facts do not hold
    values: dict[str, int] = field(default_factory=dict)
    counts: dict[int, tuple[str, int]] = field(default_factory=dict)  # a table -> its count

    def operand(self, site: int, value: int) -> str | None:
        """The operand text for the immediate at `site`, checked against its byte."""
        text = self.at.get(site)
        if text is None:
            return None
        self._check(hx(site), text, value)
        return text

    def _check(self, where: str, text: str, want: int) -> None:
        try:
            got, _margin = kickexpr.evaluate(text, 0, dict(self.values), {})
        except kickexpr.ExprError as exc:
            raise ConstantError(f"{where}: cannot evaluate {text!r}: {exc}") from exc
        if int(got) != want or got != int(got):
            raise ConstantError(f"{where}: the image holds ${want:02X}, {text!r} gives {got:g}")

    def row(self, text: str, s: int, e: int, read: Any) -> str:
        """A `.byte` row of [s, e) with its command bytes by name."""
        hits = [a for a in range(s, e) if a in self.data]
        if not hits or not text.startswith(".byte $"):
            return text
        vals = text.removeprefix(".byte ").split(",")
        if len(vals) != e - s:
            return text
        for a in hits:
            self._check(hx(a), self.data[a], read(a))
            vals[a - s] = self.data[a]
        return ".byte " + ",".join(vals)

    def lines(self) -> list[str]:
        out: list[str] = []
        for what, defs in self.blocks:
            out += ["", *([f"// {what}"] if what else [])]
            for name, expr, value in defs:
                self._check(name, expr, value)
                out.append(f".const {name} = {expr}")
        return out


def pieces(c: Constants | None, s: int, e: int) -> list[tuple[int, int]]:
    """[s, e) cut where a named command stands: it starts a row of its own."""
    if c is None:
        return [(s, e)]
    cuts = {a for a in range(s + 1, e) if a in c.data and a not in c.listed}
    return list(itertools.pairwise(
        sorted({s, *cuts, *record.rows(c.listed, c.data, s, e)}) + [e]))  # fmt: skip


def of(r: Any, flat: bool) -> Constants:
    """The constants of a program being rendered."""
    return build(r.f, r.labels, r.named, r.names(), flat, r.aliases.defs)


def build(
    facts: Facts,
    labels: dict[int, str],
    named: dict[int, str],
    written: dict[int, str] | None = None,
    flat: bool = False,
    second: dict[str, int] | None = None,
) -> Constants:
    """`flat`: without what the numbers were called later (`rc64.values`) and the colors.

    `labels`: every name an operand may use; `named`: those at byte positions; `written`: the same
    as `src/const.asm` writes them (a module's label with its module); `second`: the cells' names
    for one use of them."""
    written = written or named
    out = Constants(values={n: a for a, n in written.items()})
    given = {k: v for k, v in (facts.semantics.get("_constants") or {}).items()}
    taken = {*labels.values(), *named.values(), *BUILT_IN, *_kb(), *given}
    namer = Namer(facts, labels)
    sets = facts.of("index_set")
    plans = [(r, namer.named(r)) for r in sets]
    _overrides(out, given, {r.id: (r, n) for r, n in plans})
    chosen: dict[int, set[str]] = {}
    uses: dict[int, list[tuple[Named, str]]] = {}
    meaning: dict[str, set[int]] = {}
    for _r, n in plans:
        for v, name in n.names.items():
            meaning.setdefault(name, set()).add(v)
        if n.count:
            meaning.setdefault(n.count[0], set()).add(n.count[1])
    bad = {n for n, vs in meaning.items() if len(vs) > 1} | ((taken - set(given)) & set(meaning))
    for r, n in plans:
        for m in r.data["members"]:
            text = _use(n, m, bad)
            if text:
                site = parse_hex(m["site"])
                chosen.setdefault(site, set()).add(text)
                uses.setdefault(site, []).append((n, text.split(" ")[0]))
    used: dict[str, set[int]] = {}
    for site, texts in chosen.items():
        if len(texts) == 1:  # (two sets that name it differently: the number says less, not wrong)
            out.at[site] = next(iter(texts))
            for n, name in uses[site]:
                used.setdefault(name, set()).add(id(n))
    for r, n in plans:
        for b in r.data.get("bytes", []):
            byte = n.names.get(b["value"])
            if byte and byte not in bad:
                out.data[parse_hex(b["addr"])] = byte
                used.setdefault(byte, set()).add(id(n))
    _blocks(out, plans, used, bad)
    for r, n in plans:
        if n.count and n.count[0] in out.values:
            out.counts.update({parse_hex(t["base"]): n.count for t in r.data["tables"]})
    _frames(out, facts, named, written, taken)
    out.wanted = _wanted(plans, out, facts)
    if not flat:
        colours.apply(out, facts)
        chip_index.apply(out, facts, {**labels, **written})
        others = {**(second or {}), **{n: a for a, n in {**labels, **named}.items()}}
        record.apply(out, facts, {*others, *BUILT_IN, *_kb()}, others, written)
    return out


def _use(n: Named, m: dict[str, Any], bad: set[str]) -> str | None:
    """The operand of one member, None when nothing names it."""
    v = int(m["value"])
    if m["how"] in ("count", "last"):
        size = v + (m["how"] == "last")
        if n.count and n.count[1] == size and n.count[0] not in bad:
            return n.count[0] + (" - 1" if m["how"] == "last" else "")
        return None
    name = n.names.get(v)
    if name:
        return None if name in bad else name
    flagged = n.names.get(v & 0x7F) if n.flagged else None
    return f"{flagged} | $80" if flagged and flagged not in bad else None


def _overrides(out: Constants, given: dict[str, Any], sets: dict[str, tuple[Any, Named]]) -> None:
    """`_constants` entries tied to a set (`{set, value}`) name its entry over every source."""
    for name, v in sorted(given.items()):
        if not isinstance(v, dict) or "set" not in v:
            continue
        if v["set"] not in sets or not isinstance(v.get("value"), int) or not CONST.match(name):
            out.unused.append(name)
            continue
        n = sets[v["set"]][1]
        n.names[v["value"]] = name


def _blocks(
    out: Constants, plans: list[tuple[Any, Named]], used: dict[str, set[int]], bad: set[str]
) -> None:
    done: set[str] = set()
    counts: list[tuple[str, str, int]] = []
    for _r, n in plans:
        mine = {v: name for v, name in n.names.items() if id(n) in used.get(name, ())}
        if mine and n.whole:
            mine = {v: name for v, name in n.names.items() if name not in bad}
        hexed = n.what.endswith(" values")
        defs = [(name, f"${v:02X}" if hexed else str(v), v)
                for v, name in sorted(mine.items()) if name not in done]  # fmt: skip
        if n.count and id(n) in used.get(n.count[0], ()) and n.count[0] not in done:
            defs.append((n.count[0], str(n.count[1]), n.count[1]))
        if defs:
            if n.count and defs[0][0] == n.count[0]:
                counts += defs
            else:
                out.blocks.append((n.what or n.stem.replace("_", " ").lower(), defs))
            for name, _expr, v in defs:
                out.values[name] = v
                done.add(name)
    if counts:
        out.blocks.append(("how many entries the tables have", sorted(counts)))


def _frames(
    out: Constants, facts: Facts, named: dict[int, str], written: dict[int, str], taken: set[str]
) -> None:
    """Sprite pointer values: the frame's place in the VIC's bank, from its label; an unlabelled
    frame of nothing but zeros, which nothing draws into, is the blank one. The block at $0000
    starts with the processor port: a pointer to it is one that was cleared, not a frame."""
    defs: dict[str, tuple[str, int]] = {}
    for x in facts.of("sprite_frame_use"):
        a, v = parse_hex(x.data["frame"]), int(x.data["value"])
        if a == 0:
            continue
        label = named.get(a)
        if label and label.endswith("_list"):  # (the list's name says nothing of its first shape)
            continue
        if label and not tool_name(label) and label not in made_up(facts):
            name = "_".join([*label_words(label), "FRAME"])
            expr = f"({written[a]} & $3FFF) / 64"
        elif label is None and _stays_blank(facts, a):
            name, expr = "BLANK_SPRITE_FRAME", str(v)
        else:
            continue
        if name in taken or not CONST.match(name) or defs.get(name, (expr, v)) != (expr, v):
            continue
        defs[name] = (expr, v)
        out.at.setdefault(parse_hex(x.data["site"]), name)
    if defs:
        for name, (_expr, v) in defs.items():
            out.values[name] = v
        what = "sprite pointer values: the frame's place in the VIC's bank, in blocks of 64 bytes"
        out.blocks.append((what, [(n, x, v) for n, (x, v) in sorted(defs.items())]))


def _stays_blank(facts: Facts, a: int) -> bool:
    """The 63 bytes of the frame at `a` are zeros the program came with, and no store reaches
    them: a frame drawn at run time is zeros in the file too."""
    end = a + 63
    # (a frame inside a named list of shapes is one of them: drawn when the program runs)
    held = any(
        parse_hex(o.data["start"]) <= a and end <= parse_hex(o.data["end"])
        and not (parse_hex(o.data["end"]) - parse_hex(o.data["start"]) > 64
                 and (facts.semantics.get(o.id) or {}).get("label"))
        for o in facts.of("object")
    )  # fmt: skip
    if not held or any(facts.image.read(i) for i in range(a, end)):
        return False
    return not any(
        parse_hex(s) < end and a < parse_hex(e)
        for x in facts.of("xref")
        if x.data["kind"] in ("write", "modify") and x.data.get("bounded")
        for s, e in x.data.get("ranges") or []
    )


def _wanted(plans: list[tuple[Any, Named]], out: Constants, facts: Facts) -> list[dict[str, Any]]:
    """Entries the code selects that nothing names: set, value, sites and what each reaches. A
    table a formula gives is a function of a quantity (a screen row, an angle), not a set of
    entries, and a number something is added to is no entry by itself."""
    got = []
    computed = {
        a for r in facts.of("table_formula")
        for a in (r.data["start"], (r.data.get("pair") or {}).get("start"))
        if re.search(r"\bi\b", str(r.data["expr"]))
    }  # fmt: skip
    for r, n in plans:
        if computed & {t["base"] for t in r.data["tables"]}:
            continue
        by: dict[int, list[str]] = {}
        for m in r.data["members"]:
            if m["how"] in ("count", "last", "first") or parse_hex(m["site"]) in out.at:
                continue
            by.setdefault(m["value"], []).append(m["site"])
        if set(by) <= {0}:
            continue  # (entry 0 alone: a plain clear or start, no choice between entries)
        for v, sites in sorted(by.items()):
            item = {"set": r.id, "value": v, "sites": sorted(sites)}
            if v in n.reaches:
                item["reaches"] = n.reaches[v]
            got.append(item)
    return got


def _kb() -> set[str]:
    return {str(r["name"]) for r in kbdata.records() if r.get("name")}
