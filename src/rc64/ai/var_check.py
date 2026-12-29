"""The variable answer: its schema and the free checks run before any write.

An answer names every cell of one group: `label` and `purpose`, `webs` (a name per lifetime web
of a cell whose uses never share a value), `uses` (the uses of a truly shared cell, rendered as
its header), an optional `game_variable` (role and text) and the ids it rests on (`cites`);
then `open_questions` and `findings` for the logs. Labels, purposes and headers go through
`rc64 set`'s validators in one pass (house style, prefixes against `cell_profile`, duplicates);
web names through the naming validator against the same cell.
"""

from __future__ import annotations

import copy
import re
from typing import Any

from rc64.ai import arrays, var_groups
from rc64.ai.overview import Finding, schema_findings
from rc64.ai.routines import FINDING_KINDS, cite_kind
from rc64.analyze.util import hx, parse_hex
from rc64.facts import Facts
from rc64.semantics import naming, setter
from rc64.semantics.naming import Refused
from rc64.store.workspace import Workspace

S, SN = "str", "str?"
CITES = [S]
ROLES = ("lives", "score", "level", "energy", "time", "player", "other")
SCHEMA: dict[str, Any] = {
    "cells": [
        {
            "cell": S,
            "label": S,
            "purpose": S,
            "webs": [{"web": "int", "label": S, "purpose": S}],
            "uses": [S],
            "game_variable": ("obj?", {"role": ("enum", ROLES), "text": S}),
            "cites": CITES,
        }
    ],
    "open_questions": [{"question": S, "cites": CITES}],
    "findings": [{"kind": ("enum", FINDING_KINDS), "text": S, "cites": CITES}],
}
OPTIONAL: dict[str, Any] = {"webs": [], "uses": [], "game_variable": None}


def normalise(answer: Any) -> Any:
    """Optional cell fields filled with their empty value; `web` numbers kept as given."""
    if not isinstance(answer, dict):
        return answer
    out = copy.deepcopy(answer)
    for c in out.get("cells") or []:
        if isinstance(c, dict):
            for k, v in OPTIONAL.items():
                c.setdefault(k, copy.deepcopy(v))
    out.setdefault("open_questions", [])
    out.setdefault("findings", [])
    return out


def _schema(answer: Any) -> list[Finding]:
    out: list[Finding] = []
    answer = copy.deepcopy(answer)
    spec = copy.deepcopy(SCHEMA)
    webs = spec["cells"][0]["webs"][0]
    webs["web"] = S  # (checked below as an integer)
    if isinstance(answer, dict):
        for i, c in enumerate(answer.get("cells") or []):
            for j, w in enumerate(c.get("webs") or [] if isinstance(c, dict) else []):
                if not isinstance(w, dict) or not isinstance(w.get("web"), int):
                    out.append(Finding("schema", f"cells[{i}].webs[{j}].web", "an integer"))
                elif isinstance(w, dict):
                    w["web"] = str(w["web"])
    schema_findings(answer, spec, "", out)
    return out


def key_of(facts: Facts, cell: int) -> str:
    """The semantics key a cell's label follows: a `d:` record that carries the label at the
    cell (a variable data object), else `v:$XXXX`."""
    lab = next((r.data for r in facts.of("label") if parse_hex(r.data["addr"]) == cell), None)
    if lab and lab.get("tier") == "human" and str(lab.get("for", "")).startswith("d:"):
        return str(lab["for"])
    d = f"d:{hx(cell)}"
    if isinstance(facts.semantics.get(d), dict) and facts.semantics[d].get("label"):
        return d
    return f"v:{hx(cell)}"


def header(uses: list[str]) -> str:
    return "Shared: every use of this cell.\n" + "\n".join(f"- {u.strip()}" for u in uses)


def edits(facts: Facts, answer: dict[str, Any]) -> list[setter.Edit]:
    """The `rc64 set` writes of an answer's labels, purposes and headers."""
    out: list[setter.Edit] = []
    for c in answer["cells"]:
        key = key_of(facts, parse_hex(c["cell"]))
        out.append(("label", key, c["label"], None))
        out.append(("purpose", key, c["purpose"], None))
        if c["uses"]:
            out.append(("header", key, header(c["uses"]), None))
    return out


def _cites(
    a: dict[str, Any], facts: Facts, ws: Workspace, g: var_groups.Group, out: list[Finding]
) -> None:
    ids = set(facts.by_id())
    unknown_ids = {str(u.get("id")) for u in ws.read_unknowns() if u.get("id")}
    rs = (facts.semantics.get("_program") or {}).get("research")
    leads = len(rs.get("items", [])) if isinstance(rs, dict) else 0
    groups = [
        ("cells", [c for c in a["cells"]]),
        ("open_questions", a["open_questions"]),
        ("findings", a["findings"]),
    ]
    for name, items in groups:
        for i, it in enumerate(items):
            for c in it["cites"]:
                if cite_kind(c, ids, unknown_ids, leads) is None:
                    out.append(
                        Finding(
                            "unknown_cite",
                            f"{name}[{i}]",
                            f"{c!r} is not a fact id, "
                            "an unknowns id, overview, research:N or kb:...",
                        )
                    )
    for i, c in enumerate(a["cells"]):
        try:
            cell = parse_hex(c["cell"])
        except ValueError:
            continue
        own = {f"cell_profile:{hx(cell)}", f"cell_class:{hx(cell)}"}
        from rc64.ai.var_packet import sites  # noqa: PLC0415

        for s in sites(facts, cell):
            own |= {f"ins:{hx(s)}", f"xref:{hx(s)}"}
        if not own & set(c["cites"]):
            out.append(
                Finding(
                    "no_cite",
                    f"cells[{i}]",
                    "cite at least one of the cell's own "
                    "records (its profile, class, or an access site's ins/xref)",
                )
            )


def _webs(
    c: dict[str, Any],
    i: int,
    d: dict[str, Any],
    facts: Facts,
    sem: dict[str, Any],
    taken: set[str],
    out: list[Finding],
) -> None:
    webs = var_groups.webs_of(d)
    separate = len(webs) > 1 and not webs[0].get("all")
    if c["webs"] and not separate:
        out.append(
            Finding(
                "webs_not_separate",
                f"cells[{i}].webs",
                f"{c['cell']} has one web: its uses share one value",
            )
        )
        return
    if not separate:
        return
    seen = {w["web"] for w in c["webs"] if isinstance(w["web"], int)}
    for w in c["webs"]:
        if not 1 <= w["web"] <= len(webs):
            out.append(
                Finding(
                    "web_unknown",
                    f"cells[{i}].webs",
                    f"web {w['web']} is not one of 1..{len(webs)}",
                )
            )
    missing = sorted(set(range(1, len(webs) + 1)) - seen)
    if missing:
        out.append(
            Finding(
                "webs_missing",
                f"cells[{i}].webs",
                f"name every web: {', '.join(map(str, missing))} missing",
            )
        )
    key = f"v:{c['cell']}"
    for j, w in enumerate(c["webs"]):
        name = w["label"]
        if name == c["label"]:
            continue
        where = f"cells[{i}].webs[{j}]"
        if name.lower() in taken:
            out.append(Finding("duplicate_name", where, f"{name!r} is used twice in the answer"))
            continue
        taken.add(name.lower())
        n = w["web"]
        if (
            name.lower().startswith("temp__")
            and 1 <= n <= len(webs)
            and not webs[n - 1].get("local")
        ):
            out.append(Finding("temp_not_local", where, f"web {n} is not local to one routine"))
            continue
        try:
            naming.check(name, key, facts, sem)
        except Refused as exc:
            out.append(Finding(exc.code, where, exc.detail))


def check(answer: Any, facts: Facts, ws: Workspace, gid: str) -> list[Finding]:
    """Every free check; an empty list means the answer may be written."""
    answer = normalise(answer)
    out = _schema(answer)
    if out:
        return out
    g = var_groups.group_of(facts, gid)
    prof = var_groups.profiles(facts)
    want = {hx(c) for c in g.cells}
    got: list[str] = []
    for i, c in enumerate(answer["cells"]):
        try:
            got.append(hx(parse_hex(c["cell"])))
            c["cell"] = got[-1]
        except ValueError:
            out.append(Finding("extra_cell", f"cells[{i}].cell", f"{c['cell']!r} is not a cell"))
    for cell in sorted(want - set(got)):
        out.append(Finding("missing_cell", "cells", f"{cell} of {g.gid} is not named"))
    for cell in sorted(set(got) - want):
        out.append(Finding("extra_cell", "cells", f"{cell} is not in {g.gid}"))
    for cell in sorted({c for c in got if got.count(c) > 1}):
        out.append(Finding("extra_cell", "cells", f"{cell} is named twice"))
    if out:
        return out
    labels = [c["label"].lower() for c in answer["cells"]]
    for i, c in enumerate(answer["cells"]):
        if labels.count(c["label"].lower()) > 1:
            out.append(Finding("duplicate_name", f"cells[{i}].label", f"{c['label']!r} twice"))
        if "\n" in c["purpose"]:
            out.append(Finding("no_purpose", f"cells[{i}].purpose", "one line"))
    mine = {f"{p}:{c}" for c in want for p in ("v", "d")}
    sem = {k: v for k, v in facts.semantics.items() if k not in mine}
    sem_facts = facts.with_semantics(sem)
    eds = edits(sem_facts, answer)
    owner = {
        e[1]: i for i, c in enumerate(answer["cells"]) for e in eds if e[1].endswith(c["cell"])
    }
    for idx, refusal in setter.check_many(ws, eds, sem_facts):
        e = eds[idx]
        out.append(Finding(refusal.code, f"cells[{owner.get(e[1], '?')}].{e[0]}", refusal.detail))
    taken = set(labels)
    for i, c in enumerate(answer["cells"]):
        d = prof[parse_hex(c["cell"])].data
        _webs(c, i, d, sem_facts, sem, taken, out)
        users = var_groups.accessors(d)
        ws_ = var_groups.webs_of(d)
        one_web = not (len(ws_) > 1 and not ws_[0].get("all"))
        if c["uses"] and (len(c["uses"]) < 2 or len(users) < 2 or not one_web):
            out.append(
                Finding(
                    "uses_not_shared",
                    f"cells[{i}].uses",
                    "shared uses need two or "
                    "more lines on a cell of one web with two or more routines",
                )
            )
    out += arrays.entry_names(facts, [(f"cells[{i}].label", parse_hex(c["cell"]), c["label"])
                                      for i, c in enumerate(answer["cells"])])  # fmt: skip
    _pairs(answer, prof, out)
    _cites(answer, facts, ws, g, out)
    return out


PAIR_SUFFIX = re.compile(r"_(lo|hi)$", re.I)


def _pairs(answer: dict[str, Any], prof: dict[int, Any], out: list[Finding]) -> None:
    """The halves of a 16-bit pair are one value: one name, `<stem>_lo` and `<stem>_hi`."""
    at = {parse_hex(c["cell"]): (i, c) for i, c in enumerate(answer["cells"])}
    for cell, (i, c) in sorted(at.items()):
        pt = (prof[cell].data.get("partner") or {}) if cell in prof else {}
        if pt.get("half") != "lo" or parse_hex(pt["cell"]) not in at:
            continue
        j, h = at[parse_hex(pt["cell"])]
        lo, hi = c["label"], h["label"]
        stem_lo, stem_hi = PAIR_SUFFIX.sub("", lo), PAIR_SUFFIX.sub("", hi)
        if not (lo.lower().endswith("_lo") and hi.lower().endswith("_hi") and stem_lo == stem_hi):
            out.append(
                Finding(
                    "pair_names_differ",
                    f"cells[{i}].label",
                    f"{c['cell']} and {h['cell']} are one 16-bit value: name them "
                    f"<stem>_lo and <stem>_hi with one prefix (got {lo!r} and {hi!r})",
                )
            )
