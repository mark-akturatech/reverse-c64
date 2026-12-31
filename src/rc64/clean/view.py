"""The clean version as a workspace of its own.

Its store is `.rc64/clean/`: the *healed* input (the program with the bytes a crack changed put
back), its own analysis, and `clean.json`, what was decided and proven. Its source is the readable
tree at the workspace's root; the exact source is then in `exact/`. Everything that renders,
lints or publishes reads it like any workspace: `Clean.adapt` gives the facts without what was
removed, `Clean.semantics` the answers without the words about it.
"""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path
from typing import Any

from rc64.analyze.util import hx, parse_hex
from rc64.clean import scrub
from rc64.facts import Facts
from rc64.semantics import tables
from rc64.store.records import Record
from rc64.store.workspace import Workspace

NAME = "clean.json"
HOMES = "homes.json"  # code of the program that was part of a removed routine
SHARED = ("ai", "start", "sound", "docs", "run", "release")
AT = ("addr", "site", "src", "entry", "ins", "start")  # where a record stands
CODE = ("ins", "block", "edge", "routine", "xref")
OF_OBJECT = ("layout", "preview", "table_formula", "table_near", "text_value")

Span = tuple[int, int]


def spans(cells: set[int]) -> list[Span]:
    out: list[Span] = []
    for a in sorted(cells):
        if out and out[-1][1] == a:
            out[-1] = (out[-1][0], a + 1)
        else:
            out.append((a, a + 1))
    return out


def end(v: Any) -> int:
    return parse_hex(str(v)) or 0x10000


def cells(rows: Any) -> set[int]:
    return {a for s, e in rows for a in range(parse_hex(s), end(e))}


def rows(got: set[int]) -> list[list[str]]:
    return [[hx(s), hx(e)] for s, e in spans(got)]


class Clean(Workspace):
    """`raw`: the healed program as it was analysed, nothing left out."""

    def __init__(
        self, ws: Workspace, state: dict[str, Any] | None = None, raw: bool = False
    ) -> None:
        super().__init__(ws.root)
        self.exact = ws
        self.dir = ws.clean_dir
        self.raw = raw
        self._state = state

    @property
    def source_root(self) -> Path:
        return self.root

    @property
    def state(self) -> dict[str, Any]:
        if self._state is None:
            self._state = json.loads((self.dir / NAME).read_text(encoding="utf-8"))
        return self._state

    def link(self) -> None:
        """What the passes keep beside the facts is the exact workspace's."""
        for n in SHARED:
            to, here = self.exact.dir / n, self.dir / n
            if to.exists() and not here.exists():
                here.symlink_to(Path("..") / n)

    def semantics(self) -> dict[str, Any]:
        sem = scrub.healed(self.exact.semantics(), self.exact.project())
        homes = self.dir / HOMES
        if homes.is_file():
            sem = scrub.rehomed(sem, json.loads(homes.read_text(encoding="utf-8")))
        return sem if self.raw else scrub.semantics(sem, self.state)

    def adapt(self, facts: Any) -> Any:  # (its `Facts`)
        return facts if self.raw else without(tables.joined(facts), self.state)


def homes(exact: Facts, clean: Facts) -> dict[str, dict[str, Any]]:
    """The routines only the clean program has, whose code an answer knew as part of another."""
    old = {r.id for r in exact.of("routine")}
    part: dict[int, str] = {}
    for o in exact.of("object"):
        if o.data.get("routine"):
            for a in range(parse_hex(o.data["start"]), end(o.data["end"])):
                part[a] = o.data["routine"]
    out = {}
    for r in clean.of("routine"):
        was = part.get(parse_hex(r.id.removeprefix("r:")))
        if r.id not in old and was and was != r.id:
            out[r.id] = {"from": was, "spans": [
                [o.data["start"], o.data["end"]] for o in clean.of("object")
                if o.data.get("routine") == r.id]}  # fmt: skip
    return out


def applied(ws: Workspace) -> bool:
    return (ws.clean_dir / NAME).is_file()


def shown(ws: Workspace) -> Workspace:
    """The workspace whose source is at the root: the clean one when there is one."""
    if isinstance(ws, Clean) or not applied(ws):
        return ws
    got = Clean(ws)
    got.link()
    return got


def without(facts: Facts, state: dict[str, Any]) -> Facts:
    """The facts with the `gone` bytes and what stands in them left out. Of the `unset` cells the
    program still uses the place, not the value they start with: their names stay, as places
    outside the source."""
    gone, unset = cells(state["gone"]), cells(state["unset"])
    if not gone and not unset:
        return facts
    out_ = gone | unset
    img = dataclasses.replace(facts.image, data=bytearray(facts.image.data),
                              mask=bytearray(facts.image.mask))  # fmt: skip
    for a in out_:
        img.mask[a] = 0
    recs: list[Record] = []
    cut: set[str] = set()
    for o in facts.of("object"):
        s, e = parse_hex(o.data["start"]), end(o.data["end"])
        left = spans(set(range(s, e)) - out_)
        if left == [(s, e)]:
            recs.append(o)
            continue
        cut.add(o.id)
        for a, b in left:
            oid = f"{o.id[:2]}{hx(a)}"
            recs.append(dataclasses.replace(o, id=oid, data={**o.data, "start": hx(a),
                                                             "end": hx(b)}))  # fmt: skip
            recs.append(Record(f"layout:{oid}", "layout", "inferred", {
                "object": oid, "start": hx(a), "end": hx(b), "source": "none",
                "rows": [{"bytes": b - a, "repeat": 1, "format": "hex"}]}))  # fmt: skip
    for r in facts.records:
        if r.type == "object" or (r.type in OF_OBJECT and r.data.get("object") in cut):
            continue
        if r.type in ("free_space", "pin"):
            if not set(range(parse_hex(r.data["start"]), end(r.data["end"]))) - out_:
                continue
        elif r.type in ("label", "label_under_io"):
            a = parse_hex(r.data["addr"])
            system = r.data["tier"] == "kb"  # (a ROM entry's name: what lay below the ROM went)
            if a in gone and (r.data["internal"] and not system or r.type == "label_under_io"):
                continue  # (a chip register's name stays: only the memory below it went)
            if a in unset or a in gone and system:
                r = dataclasses.replace(r, data={**r.data, "internal": False})
        elif _at(r) in (out_ if r.type in CODE else gone):
            continue
        recs.append(r)
    said = {"gone": gone, "unset": unset, "kept": state.get("kept") or [],
            "close": bool(state.get("close")), "places": _places(facts, unset)}  # fmt: skip
    out = Facts(recs, {**facts.meta, "clean": said}, img, facts.semantics)
    for k in (tables.MEMO, tables.PLACES):
        if k in facts.memo:
            out.memo[k] = facts.memo[k]
    return out


def _places(facts: Facts, unset: set[int]) -> dict[int, tuple[int, int]]:
    """A cell with no name of its own -> (the named cell before it in the same thing, how far)."""
    named = {parse_hex(r.data["addr"]) for t in ("label", "label_under_io") for r in facts.of(t)
             if r.data["internal"]}  # fmt: skip
    out: dict[int, tuple[int, int]] = {}
    for o in facts.of("object"):
        last = None
        for a in range(parse_hex(o.data["start"]), end(o.data["end"])):
            if a in named:
                last = a
            elif last is not None and a in unset and last in unset:
                out[a] = (last, a - last)
    return out


def _at(r: Record) -> int | None:
    for k in AT:
        v = r.data.get(k)
        if isinstance(v, str) and v.startswith("$"):
            return parse_hex(v)
    return None
