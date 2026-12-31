"""Writing a checked data answer.

Each object goes under its own key `d:$XXXX`: label, purpose, the data header, `asset` (the
settled view the renderer draws from: kind, mode, colours with their cites, charset, width,
frames, text, elements, format, cut), `status: draft`, its cites as `evidence`, through `rc64 set`
in one locked write; the tool block `ai` holds version, key, answer digest, prompt version, the
group, the game variable and the history (revision rule 3: a label taken back needs a new cite).
Decoded formats also go to `_formats` as structured records (A7b reads them). Game variables,
cut content and findings go to `.rc64/ai/findings.jsonl`, open questions to the AI unknowns.
Nothing here calls a model or writes facts.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from rc64.ai import data_check, data_groups, merged, name_memory, var_packet
from rc64.ai.answers import now
from rc64.ai.data_packet import PROMPT_VERSION
from rc64.ai.names_wanted import VERSION as NAMES_VERSION
from rc64.ai.names_wanted import asked
from rc64.ai.overview import Finding
from rc64.ai.routine_write import findings_path
from rc64.ai.tiers import append_jsonl, read_jsonl, unknowns_path
from rc64.analyze.util import hx, parse_hex
from rc64.facts import Facts
from rc64.semantics import setter, shown
from rc64.store.workspace import Workspace

HISTORY_FIELDS = ("label", "purpose", "header", "asset", "evidence")
VIEW = ("kind", "mode", "colours", "charset", "width", "frames", "text", "elements", "format",
        "cut")  # fmt: skip
BY = "ai-data"


class DataError(RuntimeError):
    def __init__(self, msg: str, findings: list[Finding]) -> None:
        super().__init__(msg)
        self.findings = findings


def _digest(o: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(o, sort_keys=True).encode()).hexdigest()[:16]


def view(o: dict[str, Any], key: str) -> dict[str, Any]:
    """The settled view of one answered object (the `asset` field)."""
    out = {k: o[k] for k in VIEW if o.get(k) not in (None, [], {})}
    return {**out, "kind": o["kind"], "by": BY, "key": key}


def _flip_back(prev: dict[str, Any], o: dict[str, Any], facts: Facts) -> Finding | None:
    # (a version of this pass; a name a routine's answer gave the cell first has none)
    hist = [h for h in (prev.get("ai") or {}).get("history", []) if h.get("version")]
    if (o["label"] == prev.get("label") or shown.stands(prev, o["label"])
            or not any(h.get("label") == o["label"] for h in hist)):  # fmt: skip
        return None
    ids = set(data_groups.records(facts))
    old = {x for h in [*hist, prev] for x in h.get("evidence") or []}
    if {x for x in o["cites"] if x in ids} - old:
        return None
    return Finding("flip_back", f"{o['object']}.label",
                   f"{o['label']} was an earlier name; taking it back needs a fact no earlier "
                   "version cited")  # fmt: skip


def _game_variable(o: dict[str, Any]) -> dict[str, Any] | None:
    e = o.get("elements") or {}
    gv = e.get("game_variable") if isinstance(e, dict) else None
    if not isinstance(gv, dict):
        return None
    return {"role": gv["role"], "text": gv["text"], "count": e["count"], "stride": e["stride"],
            "index": e["index"], "table": True}  # fmt: skip


def write(ws: Workspace, answer: Any, key: str, facts: Facts, gid: str,
          carried: dict[str, Any] | None = None,
          stored: bool = False) -> dict[str, Any]:  # fmt: skip
    """Check and write; returns versions per object, whether nothing changed, and the counts
    logged. `carried`: the answer was carried from an earlier packet by the triage;
    `stored`: it comes from the answer store."""
    given = answer
    answer = merged.cites(answer, facts)
    found = data_check.check(shown.as_today(answer, facts.semantics), facts, ws, gid)
    if found:
        raise DataError(f"{len(found)} finding(s): answer refused", found)
    answer = data_check.normalise(answer)
    g = data_groups.group_of(facts, gid)
    for o in answer["objects"]:
        o["object"] = hx(parse_hex(o["object"]))
    sem = facts.semantics
    keys = {o["object"]: data_groups.key_of(facts, o["object"]) for o in answer["objects"]}
    prevs: dict[str, dict[str, Any]] = {
        a: r if isinstance(r := sem.get(k), dict) else {} for a, k in keys.items()
    }
    if all((p.get("ai") or {}).get("key") == key and (p.get("ai") or {}).get("answer")
           == _digest(o) for o in answer["objects"] for p in [prevs[o["object"]]]):  # fmt: skip
        return {"versions": {}, "unchanged": True, "group": g.gid}
    digests = {o["object"]: _digest(o) for o in answer["objects"]}
    flips = [f for o in answer["objects"] if (f := _flip_back(prevs[o["object"]], o, facts))
             and not name_memory.keeps(prevs[o["object"]], o, key, carried, stored)]  # fmt: skip
    if flips:
        raise DataError("answer refused", flips)
    eds: list[setter.Edit] = shown.standing(facts.semantics, list(data_check.edits(answer, facts)))
    asked_under = NAMES_VERSION if asked(var_packet._shared(ws, facts)[0], g) else PROMPT_VERSION
    blocks: dict[str, dict[str, Any]] = {}
    formats: dict[str, dict[str, Any]] = {}
    old_names = name_memory.called(ws.root, facts, given)
    for o in answer["objects"]:
        k, prev = keys[o["object"]], prevs[o["object"]]
        eds += [("asset", k, json.dumps(view(o, key)), None), ("status", k, "draft", None),
                ("evidence", k, json.dumps(o["cites"]), None)]  # fmt: skip
        ai = prev.get("ai") or {}
        hist = list(ai.get("history", []))
        if prev.get("label") or ai:
            hist.append({"version": ai.get("version"), "key": ai.get("key"),
                         **{f: prev.get(f) for f in HISTORY_FIELDS}})  # fmt: skip
        blocks[k] = {
            "version": int(ai.get("version", 0)) + 1, "key": key, "answer": digests[o["object"]],
            "prompt_version": asked_under, "group": g.gid, "pass": "data",
            "game_variable": _game_variable(o), "history": hist,
            **({"cell_names": old_names} if old_names else {}),
            **({"carried": {x: carried[x] for x in ("from", "decision", "reasons", "question")
                            if x in carried}} if carried else {}),
        }  # fmt: skip
        f = o["format"]
        if isinstance(f, dict):
            formats[f["name"]] = {"object": k, "kind": o["kind"], "values": f["values"],
                                  "cites": f.get("cites") or [], "by": BY, "status": "draft",
                                  "key": key}  # fmt: skip
    own = set(keys.values())

    def extra(s: dict[str, Any]) -> None:
        for k, b in blocks.items():
            s[k]["ai"] = b
        fm = {n: v for n, v in (s.get("_formats") or {}).items()
              if not (isinstance(v, dict) and v.get("object") in own)}  # fmt: skip
        fm.update(formats)
        if fm:
            s["_formats"] = dict(sorted(fm.items()))
        else:
            s.pop("_formats", None)

    setter.apply_many(ws, eds, facts, extra)
    logged = _log(ws, g.gid, keys, blocks, key, answer)
    return {"versions": {k: b["version"] for k, b in blocks.items()}, "unchanged": False,
            "group": g.gid, "formats": sorted(formats), **logged}  # fmt: skip


def _log(ws: Workspace, gid: str, keys: dict[str, str], blocks: dict[str, dict[str, Any]],
         key: str, answer: dict[str, Any]) -> dict[str, int]:  # fmt: skip
    games = cuts = 0
    for o in answer["objects"]:
        k = keys[o["object"]]
        gv = blocks[k]["game_variable"]
        base = {"subject": k, "label": o["label"], "version": blocks[k]["version"], "key": key,
                "at": now()}  # fmt: skip
        if gv:
            append_jsonl(
                findings_path(ws.root),
                {
                    "kind": "game_variable",
                    "role": gv["role"],
                    "text": gv["text"],
                    "cites": o["cites"],
                    "table": gv,
                    **base,
                },
            )
            games += 1
        t = o["text"]
        items = list(o["cut"])
        if isinstance(t, dict) and t.get("shown") is False:
            items.append({"kind": "text_never_shown", "text": "text never shown",
                          "cites": t.get("cites") or []})  # fmt: skip
        for c in items:
            append_jsonl(findings_path(ws.root), {"kind": "cut_content", "cut": c["kind"],
                         "text": c["text"], "cites": c["cites"], **base})  # fmt: skip
            cuts += 1
    version = max((b["version"] for b in blocks.values()), default=1)
    for f in answer["findings"]:
        append_jsonl(findings_path(ws.root), {"kind": f["kind"], "text": f["text"],
                     "cites": f["cites"], "subject": gid, "version": version, "key": key,
                     "at": now()})  # fmt: skip
    for q in answer["open_questions"]:
        append_jsonl(unknowns_path(ws.root), {"kind": "data_question", "subject": gid,
                     "question": q["question"], "cites": q["cites"], "version": version,
                     "key": key, "at": now()})  # fmt: skip
    return {"game_variables": games, "cut_items": cuts, "findings": len(answer["findings"]),
            "questions": len(answer["open_questions"])}  # fmt: skip


def current(ws: Workspace, facts: Facts, gid: str) -> dict[str, Any]:
    """The group's objects as written by this pass: key -> record."""
    g = data_groups.group_of(facts, gid)
    sem = ws.semantics()
    out = {}
    for o in g.objects:
        rec = sem.get(o.oid)
        if isinstance(rec, dict) and (rec.get("ai") or {}).get("pass") == "data":
            out[o.oid] = rec
    return out


def written(sem: dict[str, Any], g: data_groups.Group, key: str) -> bool:
    return all(((sem.get(o.oid) or {}).get("ai") or {}).get("key") == key for o in g.objects)


def game_tables(ws: Workspace) -> list[dict[str, Any]]:
    """The game-variable findings on data objects, last per subject."""
    last: dict[str, dict[str, Any]] = {}
    for r in read_jsonl(findings_path(ws.root)):
        if r.get("kind") == "game_variable" and str(r.get("subject", "")).startswith(("d:", "u:")):
            last[r["subject"]] = r
    return [last[k] for k in sorted(last)]
