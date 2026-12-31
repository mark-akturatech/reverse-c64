"""Writing a checked variable answer.

Each cell goes under the key its label follows (`var_check.key_of`): label, purpose, the shared
uses as its header, the web names (`web`), `status: draft`, its cites as `evidence`, through
`rc64 set` in one locked write; the tool block `ai` holds version, key, answer digest, prompt
version, the group, the game variable and the history (revision rule 3: a label taken back
needs a new cite). Game variables and findings go to `.rc64/ai/findings.jsonl`, open questions
to the AI unknowns. Nothing here calls a model or writes facts.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from rc64.ai import merged, name_memory, var_check, var_groups
from rc64.ai.answers import now
from rc64.ai.overview import Finding
from rc64.ai.routine_write import findings_path
from rc64.ai.tiers import append_jsonl, unknowns_path
from rc64.ai.var_packet import PROMPT_VERSION
from rc64.analyze.util import parse_hex
from rc64.facts import Facts
from rc64.semantics import setter, shown
from rc64.store.workspace import Workspace

HISTORY_FIELDS = ("label", "purpose", "header", "web", "evidence")


class VariableError(RuntimeError):
    def __init__(self, msg: str, findings: list[Finding]) -> None:
        super().__init__(msg)
        self.findings = findings


def _digest(cell: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(cell, sort_keys=True).encode()).hexdigest()[:16]


def web_list(facts: Facts, c: dict[str, Any]) -> list[dict[str, Any]]:
    """The distinct web names with their routines (a web named as the cell is no alias)."""
    prof = var_groups.profiles(facts)[parse_hex(c["cell"])].data
    webs = var_groups.webs_of(prof)
    out = []
    for w in sorted(c["webs"], key=lambda w: w["web"]):
        if w["label"] == c["label"] or not 1 <= w["web"] <= len(webs):
            continue
        out.append(
            {
                "web": w["web"],
                "routines": list(webs[w["web"] - 1].get("routines", [])),
                "sites": list(webs[w["web"] - 1].get("sites", [])),
                "label": w["label"],
                "purpose": w["purpose"],
            }
        )
    return out


def _flip_back(prev: dict[str, Any], c: dict[str, Any], facts: Facts) -> Finding | None:
    # (a version of this pass; a name a routine's answer gave the cell first has none)
    hist = [h for h in (prev.get("ai") or {}).get("history", []) if h.get("version")]
    if (c["label"] == prev.get("label") or shown.stands(prev, c["label"])
            or not any(h.get("label") == c["label"] for h in hist)):  # fmt: skip
        return None
    ids = set(facts.by_id())
    old = {x for h in [*hist, prev] for x in h.get("evidence") or []}
    if {x for x in c["cites"] if x in ids} - old:
        return None
    return Finding(
        "flip_back",
        f"{c['cell']}.label",
        f"{c['label']} was an earlier name; taking it back needs a fact no earlier version cited",
    )


def write(ws: Workspace, answer: Any, key: str, facts: Facts, gid: str,
          carried: dict[str, Any] | None = None,
          stored: bool = False) -> dict[str, Any]:  # fmt: skip
    """Check and write; returns versions per cell, whether nothing changed, and the counts of
    game variables, findings and questions logged. `carried`: the answer was carried from an
    earlier packet by the triage (ai-token-economy), kept in each cell's `ai` block.
    `stored`: it comes from the answer store."""
    given = answer
    answer = merged.cites(answer, facts)
    found = var_check.check(shown.as_today(answer, facts.semantics), facts, ws, gid)
    if found:
        raise VariableError(f"{len(found)} finding(s): answer refused", found)
    answer = var_check.normalise(answer)
    for c in answer["cells"]:
        c["cell"] = f"${parse_hex(c['cell']):04X}"
    sem = facts.semantics
    g = var_groups.group_of(facts, gid)
    keys = {c["cell"]: var_check.key_of(facts, parse_hex(c["cell"])) for c in answer["cells"]}
    prevs = {cell: sem.get(k) or {} for cell, k in keys.items()}
    if all(
        (p.get("ai") or {}).get("key") == key and (p.get("ai") or {}).get("answer") == _digest(c)
        for c in answer["cells"]
        for p in [prevs[c["cell"]]]
    ):
        return {"versions": {}, "unchanged": True, "group": g.gid}
    digests = {c["cell"]: _digest(c) for c in answer["cells"]}
    flips = [
        f
        for c in answer["cells"]
        if (f := _flip_back(prevs[c["cell"]], c, facts))
        and not name_memory.keeps(prevs[c["cell"]], c, key, carried, stored)
    ]
    if flips:
        raise VariableError("answer refused", flips)
    eds: list[setter.Edit] = shown.standing(facts.semantics, list(var_check.edits(facts, answer)))
    blocks: dict[str, dict[str, Any]] = {}
    old_names = name_memory.called(ws.root, facts, given)
    for c in answer["cells"]:
        k, prev = keys[c["cell"]], prevs[c["cell"]]
        if not c["uses"] and prev.get("header") and (prev.get("ai") or {}).get("group"):
            eds.append(("header", k, None, None))  # (a shared header this pass wrote before)
        webs = web_list(facts, c)
        eds.append(("web", k, json.dumps(webs) if webs else None, None))
        eds += [("status", k, "draft", None), ("evidence", k, json.dumps(c["cites"]), None)]
        ai = prev.get("ai") or {}
        hist = list(ai.get("history", []))
        if prev.get("label") or ai:
            hist.append(
                {
                    "version": ai.get("version"),
                    "key": ai.get("key"),
                    **{f: prev.get(f) for f in HISTORY_FIELDS},
                }
            )
        blocks[k] = {
            "version": int(ai.get("version", 0)) + 1,
            "key": key,
            "answer": digests[c["cell"]],
            "prompt_version": PROMPT_VERSION,
            "group": g.gid,
            "pass": "variables",
            "game_variable": c["game_variable"],
            "history": hist,
            **({"cell_names": old_names} if old_names else {}),
            **(
                {
                    "carried": {
                        x: carried[x]
                        for x in ("from", "decision", "reasons", "question")
                        if x in carried
                    }
                }
                if carried
                else {}
            ),
        }

    def extra(s: dict[str, Any]) -> None:
        for k, b in blocks.items():
            s[k]["ai"] = b

    setter.apply_many(ws, eds, facts, extra)
    logged = _log(ws, g.gid, keys, blocks, key, answer)
    return {
        "versions": {k: b["version"] for k, b in blocks.items()},
        "unchanged": False,
        "group": g.gid,
        **logged,
    }


def _log(
    ws: Workspace,
    gid: str,
    keys: dict[str, str],
    blocks: dict[str, dict[str, Any]],
    key: str,
    answer: dict[str, Any],
) -> dict[str, int]:
    games = 0
    for c in answer["cells"]:
        gv = c["game_variable"]
        if gv:
            k = keys[c["cell"]]
            append_jsonl(
                findings_path(ws.root),
                {
                    "kind": "game_variable",
                    "role": gv["role"],
                    "text": gv["text"],
                    "cites": c["cites"],
                    "subject": f"v:{c['cell']}",
                    "label": c["label"],
                    "version": blocks[k]["version"],
                    "key": key,
                    "at": now(),
                },
            )
            games += 1
    version = max((b["version"] for b in blocks.values()), default=1)
    for f in answer["findings"]:
        append_jsonl(
            findings_path(ws.root),
            {
                "kind": f["kind"],
                "text": f["text"],
                "cites": f["cites"],
                "subject": gid,
                "version": version,
                "key": key,
                "at": now(),
            },
        )
    for q in answer["open_questions"]:
        append_jsonl(
            unknowns_path(ws.root),
            {
                "kind": "variable_question",
                "subject": gid,
                "question": q["question"],
                "cites": q["cites"],
                "version": version,
                "key": key,
                "at": now(),
            },
        )
    return {
        "game_variables": games,
        "findings": len(answer["findings"]),
        "questions": len(answer["open_questions"]),
    }


def current(ws: Workspace, facts: Facts, gid: str) -> dict[str, Any]:
    """The group's cells as written: key -> record (only cells this pass wrote)."""
    g = var_groups.group_of(facts, gid)
    sem = ws.semantics()
    out = {}
    for c in g.cells:
        k = var_check.key_of(facts, c)
        rec = sem.get(k)
        if isinstance(rec, dict) and (rec.get("ai") or {}).get("pass") == "variables":
            out[k] = rec
    return out


def game_variables(ws: Workspace) -> list[dict[str, Any]]:
    """The game-variable findings, last per subject."""
    from rc64.ai.tiers import read_jsonl  # noqa: PLC0415

    last: dict[str, dict[str, Any]] = {}
    for r in read_jsonl(findings_path(ws.root)):
        if r.get("kind") == "game_variable" and str(r.get("subject", "")).startswith("v:"):
            last[r["subject"]] = r
    return [last[k] for k in sorted(last)]


def system_names(ws: Workspace, facts: Facts) -> list[str]:
    """Write the KB's name for every KB system cell the program uses as such that
    does not carry it yet: label, the KB's description as purpose, the profile as evidence, the
    `ai` block's `pass` `variables-kb`. No model; returns the keys written."""
    from rc64.semantics.system_cells import kb_names, system_cells  # noqa: PLC0415

    sem = facts.semantics
    eds: list[setter.Edit] = []
    blocks: dict[str, dict[str, Any]] = {}
    for a, name in sorted(system_cells(facts).items()):
        k = var_check.key_of(facts, a)
        prev = sem.get(k) or {}
        if prev.get("label") == name:
            continue
        text = kb_names()[a][2]
        eds += [
            ("label", k, name, None),
            ("purpose", k, f"{text} (the KB's name: the program uses it as such).", None),
            ("status", k, "draft", None),
            ("evidence", k, json.dumps([f"cell_profile:${a:04X}"]), None),
        ]
        hist = list((prev.get("ai") or {}).get("history", []))
        if prev.get("label"):
            hist.append({f: prev.get(f) for f in HISTORY_FIELDS})
        blocks[k] = {"pass": "variables-kb", "history": hist}
    if not eds:
        return []

    def extra(s: dict[str, Any]) -> None:
        for k, b in blocks.items():
            s[k]["ai"] = b

    setter.apply_many(ws, eds, facts, extra)
    return sorted(blocks)
