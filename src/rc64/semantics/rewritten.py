"""The final rewrite as an overlay.

A record the rewrite (`rc64 ai rewrite write`) changed keeps in `ai.rewrite` what stood before:
`{"key", "at", "before": {field: old value, or null when it had none}}`; a prose page's claim or
question it changed keeps its old text the same way (`was`). `base` gives the semantics without the
overlay and `base_facts` the facts whose labels follow it. Every AI pass builds its packets from
these, so a rewrite moves no stored answer's key, its own included, and the contexts do not depend
on the order they are written in. A pass that writes a record again replaces its `ai` block: the
overlay is gone with it and the record is that pass's answer. The passes after the rewrite (the bug
hunt, the docs, the sound) read the final names: `load_after`.

`relabel` puts the labels of any semantics into the facts' label records in memory, as an analysis
does, so a program can be rendered and assembled under new names before anything is written.

The answers to the open questions and the deep rewrite (`rc64 ai questions`, `rc64 ai deep`) are
more overlays of the same shape (`layers`): `below` takes off one and what stands on it, `base` all.
The answers also change the early pages' records; `_program.answers.before` holds the old ones.
"""

from __future__ import annotations

import copy
import dataclasses
import re
from typing import Any

from rc64.analyze.util import hx, parse_hex
from rc64.facts import Facts
from rc64.semantics import layers, tables
from rc64.store.records import Record

KEYED = ("r:", "c:", "d:", "u:", "v:", "l:")  # a routine's name wins at its address
PROSE_TYPES = ("annotation", "note")  # records whose text the finish stage wrote with names
WORD = re.compile(r"\b[A-Za-z_][A-Za-z0-9_]*\b")


def layer_of(rec: Any, layer: str) -> dict[str, Any] | None:
    ai = rec.get("ai") if isinstance(rec, dict) else None
    got = ai.get(layer) if isinstance(ai, dict) else None
    return got if isinstance(got, dict) else None


def overlay(rec: Any) -> dict[str, Any] | None:
    """The record's topmost overlay."""
    if not isinstance(rec, dict):
        return None
    names = reversed(layers.of_record(rec))
    return next((o for o in (layer_of(rec, x) for x in names) if o is not None), None)


def base_record(rec: dict[str, Any]) -> dict[str, Any] | None:
    """The record without its overlays; None when a rewrite made it."""
    got: dict[str, Any] | None = rec
    for layer in reversed(layers.of_record(rec)):
        got = _without(got, layer) if got is not None else None
    return got


def _without(rec: dict[str, Any], layer: str) -> dict[str, Any] | None:
    o = layer_of(rec, layer)
    if o is None:
        return rec
    out = {k: v for k, v in rec.items() if k not in o["before"]}
    out |= {k: v for k, v in o["before"].items() if v is not None}
    ai = {k: v for k, v in rec["ai"].items() if k != layer}
    out.pop("ai", None)
    if ai:
        out["ai"] = ai
    return out if set(out) - {"written_for"} else None


def stands(rec: dict[str, Any], field: str) -> None:
    """`field` of a rewritten record was set by hand: it is the record's own from now on."""
    for layer in layers.ALL:
        o = layer_of(rec, layer)
        if o is not None and field in o["before"]:
            before = {k: v for k, v in o["before"].items() if k != field}
            rec["ai"] = {**rec["ai"], layer: {**o, "before": before}}


def below(sem: dict[str, Any], layer: str) -> dict[str, Any]:
    """The semantics `layer` stands on (`sem` itself when neither it nor one over it was
    written)."""
    return _off(sem, layers.from_up(sem, layer))


def under(sem: dict[str, Any], layer: str) -> dict[str, Any]:
    """The semantics without what stands on `layer`."""
    return _off(sem, layers.over(sem, layer))


def _off(sem: dict[str, Any], names: tuple[str, ...]) -> dict[str, Any]:
    prog = sem.get("_program")
    if not isinstance(prog, dict) or not any(x in prog for x in names):
        return sem
    out: dict[str, Any] = {}
    for k, rec in sem.items():
        got = rec
        for layer in names if not k.startswith("_") else ():
            got = _without(got, layer) if got is not None else None
        if got is not None:
            out[k] = got
    if layers.ANSWERS in names:
        prog = early_pages(prog)
    out["_program"] = {k: v for k, v in prog.items() if k not in names}
    return out


ANSWERED = "answered"  # on a page's record the answers changed


def early_pages(prog: dict[str, Any]) -> dict[str, Any]:
    """The early pages' records as they were before the answers (one written anew since stays)."""
    was = (prog.get(layers.ANSWERS) or {}).get("before") or {}
    return {k: was[k] if k in was and isinstance(v, dict) and v.get(ANSWERED) else v
            for k, v in prog.items()}  # fmt: skip


def base(sem: dict[str, Any]) -> dict[str, Any]:
    """The semantics without the rewrite (`sem` itself when nothing is rewritten)."""
    prog = sem.get("_program")
    mine = isinstance(prog, dict) and any(x in prog for x in layers.ALL)
    if not mine and not any(overlay(r) for r in sem.values()):
        return sem
    out: dict[str, Any] = {}
    for k, rec in sem.items():
        got = rec if k.startswith("_") else base_record(rec)
        if got is not None:
            out[k] = got
    if isinstance(prog, dict):
        out["_program"] = _base_program(prog)
    return out


def _base_program(prog: dict[str, Any]) -> dict[str, Any]:
    out = {k: v for k, v in early_pages(prog).items() if k not in layers.ALL}
    if isinstance(out.get("docs"), dict):
        out["docs"] = _claims_back(copy.deepcopy(out["docs"]))
    return out


def _claims_back(x: Any) -> Any:
    """The prose pages' records with every `was` put back."""
    if isinstance(x, dict):
        was = x.pop("was", None)
        if isinstance(was, dict):
            for k, v in was.items():
                x.pop(k, None) if v is None else x.update({k: v})
        return {k: _claims_back(v) for k, v in x.items()}
    if isinstance(x, list):
        return [_claims_back(v) for v in x]
    return x


def names_in(facts: Facts, sem: dict[str, Any]) -> dict[int, tuple[str, str]]:
    """Address -> (label, key) as an analysis of `sem` would name it."""
    gone = {r.data["key"] for r in facts.of("semantic_status")
            if r.data.get("status") in ("absorbed", "orphaned")}  # fmt: skip
    out: dict[int, tuple[str, str]] = {}
    for pre in KEYED:
        for k, rec in sem.items():
            if k.startswith(pre) and k not in gone and isinstance(rec, dict) and rec.get("label"):
                out.setdefault(parse_hex(k[2:]), (str(rec["label"]), k))
    return out


def relabel(facts: Facts, sem: dict[str, Any]) -> Facts:
    """The facts with the labels of `sem`, and `sem` as their semantics."""
    want = names_in(facts, sem)
    text: dict[str, str] = {}  # a name that changed -> the new one (in notes' texts)
    swap: dict[int, Record | None] = {}  # record's place -> what it becomes
    seen: set[int] = set()
    for i, r in enumerate(facts.records):
        if r.type not in ("label", "label_under_io"):
            continue
        a, d = parse_hex(r.data["addr"]), r.data
        if d["tier"] == "kb" and d.get("for") == "external" and not d.get("internal"):
            if a not in want or want[a][0] == d["name"]:
                seen.add(a)
            continue  # (a chip's name: bytes under it have a record of their own)
        seen.add(a)
        human = d["tier"] == "human"
        if a in want:
            name, key = want[a]
            if human and name == d["name"]:
                continue
            tool = d.get("tool_name") if human else d["name"]
            new: dict[str, Any] | None = {**d, "name": name, "tier": "human", "for": key,
                                          "tool_name": tool}  # fmt: skip
        elif not human:
            continue
        else:
            tool = d.get("tool_name")
            new = {**{k: v for k, v in d.items() if k != "tool_name"}, "name": tool,
                   "tier": "auto"} if tool else None  # fmt: skip
        swap[i] = None if new is None else dataclasses.replace(r, data=new)
        if new is not None:
            text[str(d["name"])] = str(new["name"])
    added = [Record(f"label:{hx(a)}", "label", "derived",
                    {"addr": hx(a), "name": n, "tier": "human", "for": k,
                     "internal": bool(facts.image.loaded(a)), "tool_name": None})
             for a, (n, k) in sorted(want.items()) if a not in seen]  # fmt: skip
    if not swap and not added:
        return facts.with_semantics(sem)
    recs: list[Record] = []
    for i, r in enumerate(facts.records):
        got: Record | None = swap.get(i, r)
        if got is None:
            continue
        if text and got.type in PROSE_TYPES:
            was = str(got.data.get("text") or "")
            now = WORD.sub(lambda m: text.get(m.group(0), m.group(0)), was)
            if now != was:
                got = dataclasses.replace(got, data={**got.data, "text": now})
        recs.append(got)
    return Facts([*recs, *added], facts.meta, facts.image, sem)


_BASE: list[tuple[Any, dict[int, tuple[str, str]], Facts]] = []


def base_facts(facts: Facts) -> Facts:
    """The facts and semantics without the rewrite (`facts` itself when nothing is rewritten)."""
    facts = tables.apart(facts)
    sem = base(facts.semantics)
    if sem is facts.semantics:
        return facts
    want = names_in(facts, sem)
    if _BASE and _BASE[0][0] is facts.memo and _BASE[0][1] == want:
        return _BASE[0][2].with_semantics(sem)  # (one copy kept: the same records and names)
    got = relabel(facts, sem)
    _BASE[:] = [(facts.memo, want, got.with_semantics({}))]
    return got


FINAL = "final_names"  # on a record of a pass after the rewrite: its packet showed the final names


def on_final(facts: Facts) -> dict[str, bool]:
    """The mark for a record written from `facts`: they hold the rewrite."""
    return {FINAL: True} if "rewrite" in (facts.semantics.get("_program") or {}) else {}


def before_it(*recs: Any) -> bool:
    """A record of a later pass that was asked before the rewrite was written."""
    return any(isinstance(r, dict) and not r.get(FINAL) for r in recs)


def load_after(ws: Any, *recs: Any) -> Facts:
    """The facts a pass after the rewrite (bugs, docs, sound) builds its packets from: with the
    final names; but where its records `recs` were asked before the rewrite, without them, so
    those answers stand and the rewrite of the pages corrects their words."""
    facts = Facts.load(ws)
    if "rewrite" not in (facts.semantics.get("_program") or {}):
        return facts
    if before_it(*recs):
        return base_facts(facts)
    return tables.joined(relabel(facts, facts.semantics))


def load(ws: Any) -> Facts:
    """`Facts.load` without the rewrite: what every AI pass's packets are built from."""
    return base_facts(Facts.load(ws))
