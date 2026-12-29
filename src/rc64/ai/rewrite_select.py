"""The final rewrite's contexts and what each must settle.

A context is one module of the architect: what the module's file holds, and the cells outside the
program that only its routines use. `shared` holds the rest: the common file, the data files, the
cells several modules use, the bytes nobody explains. A program of one module is one context.
`docs`, the last one, is `rewrite_docs`. Every named subject is in exactly one context.

`Scene.of` renders the program as it stands without the rewrite (`semantics/rewritten.py`): the
rows, their files and the key each label is a name for. `settle` lists a context's subjects with
the reasons they need an answer. No model calls, nothing written.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from rc64.analyze.util import hx, parse_hex
from rc64.facts import Facts
from rc64.render import forms, tree
from rc64.render.output import Output
from rc64.render.source import Renderer
from rc64.semantics import naming
from rc64.semantics.shown import WORD
from rc64.store.workspace import Workspace
from rc64.style import tool_names, wording

SHARED = "shared"
DOCS = "docs"
SYSTEM_PASS = "variables-kb"  # (a cell the KB names: no answer of ours)
# words of a count's or a state's name that say it is a value: a position, a number, a colour
VALUE_WORDS = frozenset((
    "x", "y", "pos", "position", "row", "column", "col", "color", "colour", "speed", "velocity",
    "heading", "direction", "angle", "digit", "byte", "char", "address", "offset", "width",
    "height",
))  # fmt: skip
OPEN = re.compile(
    r"\?\?\?|\bnot settled\b|\bunsettled\b|\bnot known\b|\bunclear\b"
    r"|\bunknown purpose\b|\bpurpose (?:is )?unknown\b",
    re.IGNORECASE,
)
SHARED_USES = "Shared: every use"
PROSE = ("header", "purpose", "section_header", "summary")


@dataclass
class Scene:
    ws: Workspace
    facts: Facts
    r: Renderer
    out: Output
    partial: bool
    modules: list[str]
    files: dict[str, list[str]] = field(default_factory=dict)  # context -> its files
    home: dict[str, str] = field(default_factory=dict)  # subject -> context
    line: dict[int, str] = field(default_factory=dict)  # instruction -> its written line
    layer: str = "rewrite"  # the overlay an answer is written to: the deep rewrite's is `deep`
    records: dict[str, Any] = field(default_factory=dict)  # the semantics below that overlay

    @staticmethod
    def of(ws: Workspace, facts: Facts) -> Scene:
        """`facts`: without the rewrite (`rewritten.base_facts`)."""
        r = Renderer(facts)
        # (every copy of repeated code: each has subjects, and lines to cite)
        out = r.render(ws.input_path.name, flat=True)
        mods = [f.removeprefix("src/").removesuffix(".asm") for f in out.rows
                if f.startswith("src/") and f.count("/") == 1]  # fmt: skip
        fall = tree.fallback(facts)
        arch = (facts.semantics.get("_program") or {}).get("architecture") or {}
        order = [str(m["name"]) for m in arch.get("modules") or []]
        mods = [m for m in mods if m not in ("io", "const", "variables", "resources", fall)
                or m == tree.DEFAULT_MODULE]  # fmt: skip
        mods.sort(key=lambda m: (order.index(m) if m in order else len(order), m))
        one = len(mods) <= 1
        s = Scene(ws, facts, r, out, tool_names.partial(facts), mods or [SHARED],
                  records=facts.semantics)  # fmt: skip
        for f in out.rows:
            m = f.removeprefix("src/").removesuffix(".asm")
            if f in ("main.asm", "src/io.asm"):
                continue
            s.files.setdefault(s.modules[0] if one else m if m in mods else SHARED, []).append(f)
        s._homes(one)
        for rows in out.rows.values():
            for row in rows:
                if row.span is not None and row.text:
                    s.line.setdefault(row.span[0], row.text.strip())
        return s

    def _homes(self, one: bool) -> None:
        ctx = {f: c for c, fs in self.files.items() for f in fs}
        users = tree.accessor_modules(self.facts)
        labels = {parse_hex(x.data["addr"]): x.data for x in label_records(self.facts)}
        sem = self.facts.semantics
        for a, d in labels.items():
            k = str(d["for"]) if d.get("tier") == "human" else tool_names.key_at(self.facts, a)
            if (sem.get(k) or {}).get("ai", {}).get("pass") == SYSTEM_PASS or (
                    d.get("tier") == "kb" and not d.get("internal")):  # fmt: skip
                continue
            f = self.out.defined.get(a)
            if a > 0xFF and f in ctx and f != "src/variables.asm":
                self.home.setdefault(k, ctx[f])
                continue
            if a not in self.r.used_external | self.r.zero_page and a not in self.r.named \
                    and k not in sem:  # fmt: skip
                continue
            mods = users.get(a) or set()
            m = next(iter(mods)) if len(mods) == 1 else SHARED
            self.home.setdefault(k, self.modules[0] if one else m if m in self.modules else SHARED)
        for o in self.facts.of("object"):  # (an object whose label nothing uses)
            it = next((i for i in self.out.items if i.start == parse_hex(o.data["start"])), None)
            if it is not None and it.container in ctx:
                self.home.setdefault(tool_names.key_at(self.facts, it.start), ctx[it.container])
        for k, rec in sem.items():  # (a record of a cell with no label of its own)
            if k[:2] not in ("v:", "d:", "u:") or not isinstance(rec, dict) or k in self.home:
                continue
            if rec.get("label") and rec.get("ai", {}).get("pass") != SYSTEM_PASS:
                self.home[k] = self.modules[0] if one else SHARED

    @property
    def contexts(self) -> list[str]:
        """The contexts with something in them, in the architect's order; `shared` last."""
        used = set(self.home.values())
        return [c for c in [*self.modules, *([SHARED] if SHARED not in self.modules else [])]
                if c in used and any(self.shown(k) for k in self.subjects(c))]  # fmt: skip

    def subjects(self, ctx: str) -> list[str]:
        return sorted((k for k, c in self.home.items() if c == ctx), key=addr_key)

    def shown(self, key: str) -> bool:
        """Whether the subject is one a pass was asked about (every one, in a whole program)."""
        return not self.partial or tool_names.subject_asked(self.facts, addr_of(key))

    def name(self, key: str) -> str:
        rec = self.facts.semantics.get(key) or {}
        a = addr_of(key)
        return str(rec.get("label") or self.r.named.get(a) or self.r.labels.get(a) or key)


def label_records(facts: Facts) -> list[Any]:
    """The label records; at an address under the I/O area the program's own name, not the
    chip's."""
    return [*facts.of("label"), *facts.of("label_under_io")]


def addr_of(key: str) -> int:
    return parse_hex(key.split("$", 1)[1][:4]) if "$" in key else -1


def addr_key(key: str) -> tuple[int, str]:
    return addr_of(key), key


def texts(rec: dict[str, Any]) -> list[str]:
    """Every prose string of a record."""
    out = [str(rec[f]) for f in PROSE if isinstance(rec.get(f), str)]
    for f in ("comments", "blocks"):
        out += [str(v) for v in (rec.get(f) or {}).values()]
    return out + [str(w.get("purpose") or "") for w in rec.get("web") or []]


def open_items(rec: dict[str, Any]) -> list[dict[str, Any]]:
    """The review items a reader needs settled: refused or uncertain parts of the answer, and a
    second name graded as a different one."""
    return [it for it in rec.get("review") or [] if it.get("kind") != "CANDIDATES"
            or "differ" in str(it.get("text")) or "disagree" in str(it.get("text"))]  # fmt: skip


def _operands(s: Scene) -> list[int]:
    """The first operand bytes the program patches that a line writes as `label+N`."""
    named = set(s.r.named)
    got = set()
    for p in s.facts.of("patched_ins"):
        a = parse_hex(p.data["ins"]) + 1
        if p.data.get("role") != "opcode" and a not in named and a - 1 in s.line:
            got.add(a)
    return sorted(got)


def _prefix(s: Scene, key: str, label: str) -> str | None:
    pre, _, rest = label.partition("__")
    if pre not in ("cnt", "state") or not rest or key[0] not in "vd":
        return None
    hit = [w for w in rest.split("_") if w in VALUE_WORDS]
    if not hit:
        return None
    return (f"{pre}__ says how the cell is stepped; {', '.join(hit)} says it holds a value "
            "(`data__` is allowed for it)")  # fmt: skip


def settle(s: Scene, ctx: str) -> dict[str, list[tuple[str, str]]]:
    """Subject -> its reasons, for the context's subjects that need an answer."""
    from rc64.style import report, terms  # noqa: PLC0415

    sem = s.facts.semantics
    out: dict[str, list[tuple[str, str]]] = {}

    def add(k: str, why: str, detail: str) -> None:
        if (why, detail) not in out.setdefault(k, []):
            out[k].append((why, detail))

    mine = [k for k in s.subjects(ctx) if s.shown(k)]
    names = {str(r.data["name"]): r.data for r in label_records(s.facts)}
    printed = {w for ls in s.out.files.values() for ln in ls for w in WORD.findall(ln)}
    for k in mine:
        rec = sem.get(k) or {}
        label = str(rec.get("label") or "")
        if not label and (d := names.get(s.name(k))) and d.get("tier") in ("auto", "derived") \
                and d["name"] in printed:  # fmt: skip
            add(k, "tool_name", f"{d['name']}: nothing has named it")
        if label and (hexed := tool_names.in_name(s.facts, label, addr_of(k))):
            add(k, "tool_name", f"{label}: {hexed} is an address, which says nothing of what it is")
        if label and (why := _prefix(s, k, label)):
            add(k, "prefix", why)
        if str(rec.get("header") or "").startswith(SHARED_USES):
            add(k, "uses", "one name for several unrelated uses")
        body = "\n".join(texts(rec))
        for m in dict.fromkeys(OPEN.findall(body)):
            add(k, "open", f"{m!r} in its comments")
        for w in wording.tool_words(body):
            add(k, "wording", f"{w!r} speaks of the tool, not of the program")
        for w in wording.second_spellings(label):
            add(k, "wording", f"{w!r} in the name: this source writes {wording.spelled(w)!r}")
        for it in open_items(rec):
            why = f" - {it['reason']}" if it.get("reason") else ""
            add(k, "review", f"{it['kind']}: {it['text']}{why}")
    for k, why in forms.unexplained(s.facts):
        if k in mine:
            add(k, "tool_name", why)
    at = s.home
    for a in _operands(s):
        own = tool_names.owners(s.facts).get(a - 1) or set()
        k = f"l:{hx(a)}"
        home = {at.get(r) for r in own} or {SHARED}
        if ctx in home and s.shown(k) and len(home) == 1:
            add(k, "operand", f"`{s.line[a - 1]}`: the program patches its operand; an smc__ "
                "name says what it is")  # fmt: skip
    for f in report.workspace(s.facts, terms.load(terms.asked(s.ws.root))):
        k = f.key.split(" ")[0]
        if k in at and at[k] == ctx and s.shown(k) and f.rule != "raw_address":
            add(k, "style", f"{f.rule}: {f.detail}")
    return {k: out[k] for k in sorted(out, key=addr_key)}


def evidence(s: Scene, key: str) -> list[str]:
    """What the facts say of a listed cell or object: its shapes, stores and every site."""
    from rc64.ai.var_packet import sites  # noqa: PLC0415

    a, out = addr_of(key), []
    prof = next((p.data for p in s.facts.of("cell_profile") if parse_hex(p.data["cell"]) == a),
                None)  # fmt: skip
    if prof is not None:
        shapes = ", ".join(sorted(prof.get("shapes") or {})) or "none"
        stores = ", ".join(sorted(prof.get("stores") or {})) or "none known"
        out.append(f"shapes {shapes}; constants stored {stores}")
    if key[0] in "vd" or naming.patched_operand(s.facts, a):
        end = next((parse_hex(o.data["end"]) for o in s.facts.of("object")
                    if o.id == key and o.data["class"] != "code"), a + 1)  # fmt: skip
        near = {parse_hex(x.data["site"]) for x in s.facts.of("xref")
                if x.data.get("base") and a <= parse_hex(x.data["base"]) < end}  # fmt: skip
        other = 0
        for x in sites(s.facts, a):
            if x not in near:
                other += 1  # (an index on another table, or a pointer, whose range holds it)
                continue
            own = sorted(tool_names.owners(s.facts).get(x) or ())
            if s.partial and own and not any(tool_names.asked(s.facts.semantics, r) for r in own):
                continue
            who = ", ".join(s.name(r) for r in own) or "-"
            out.append(f"ins:{hx(x)} in {who}: {s.line.get(x, '')}")
        if other:
            out.append(f"{other} access(es) by pointer or another table's index may reach it")
    return out
