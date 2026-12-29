"""The pokes record and the cheat sheet.

`semantics.json` `_program.pokes` (one writer, versioned with history): the answer key, the
game variables, and per poke its id, kind, variable, bytes (address, value, old value), the
BASIC text, what it patches, effect, source, cites and `test` (verdict, reason, sessions,
`probe_result` ids, picture). `docs/POKES.md` lists confirmed pokes first. A9 and A12 read the
record. Nothing here calls a model or starts VICE; `test` fills in the verdicts.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from rc64.ai import merged, poke_candidates, pokes
from rc64.ai.answers import now
from rc64.ai.overview import Finding
from rc64.analyze.util import hx, parse_hex
from rc64.facts import Facts
from rc64.semantics import layers
from rc64.semantics.lock import locked
from rc64.semantics.lock import write as write_semantics
from rc64.store.workspace import Workspace

UNTESTED = {"verdict": "unconfirmed", "reason": "not tested yet (rc64 ai pokes test)"}
ORDER = ("confirmed", "unconfirmed", "refuted")


class PokesError(RuntimeError):
    def __init__(self, message: str, findings: list[Finding] | None = None) -> None:
        super().__init__(message)
        self.findings = findings or []


def doc_path(ws: Workspace) -> Path:
    return ws.root / "docs" / "POKES.md"


def current(ws: Workspace) -> dict[str, Any] | None:
    rec = ws.semantics().get("_program", {}).get("pokes")
    return rec if isinstance(rec, dict) else None


def _store(ws: Workspace, body: dict[str, Any], new_version: bool = True) -> dict[str, Any]:
    with locked(ws):
        sem = ws.semantics()
        program = dict(sem.get("_program", {}))
        prev = program.get("pokes")
        history: list[dict[str, Any]] = []
        version = 1
        if isinstance(prev, dict):
            history = list(prev.get("history", []))
            version = int(prev.get("version", 0))
            if new_version:
                history.append({k: v for k, v in prev.items() if k != "history"})
                version += 1
        rec = {
            "version": version,
            "prompt_version": pokes.PROMPT_VERSION,
            "written": now(),
            **body,
            "history": history,
        }
        program["pokes"] = rec
        sem["_program"] = program
        write_semantics(ws, sem)
    doc_path(ws).parent.mkdir(parents=True, exist_ok=True)
    doc_path(ws).write_text(pokes_md(rec), encoding="utf-8")
    return rec


def poke_record(facts: Facts, p: dict[str, Any]) -> dict[str, Any]:
    by = [
        {
            "addr": hx(parse_hex(b["addr"])),
            "value": f"${pokes.value_of(b['value']):02X}",
            "old": f"${facts.image.read(parse_hex(b['addr'])):02X}",
        }
        for b in p["bytes"]
    ]
    first = min(parse_hex(b["addr"]) for b in p["bytes"])
    ins = facts.ins().get(first)
    return {
        "id": p["id"],
        "kind": p["kind"],
        "variable": p.get("variable"),
        "bytes": by,
        "basic": pokes.basic(by),
        "patches": hx(first) if p["kind"] == "patch" and ins else None,
        "effect": p["effect"],
        "source": p.get("source"),
        "cites": p["cites"],
        "test": {
            "script": p["test"]["script"],
            "frames": int(p["test"]["frames"]),
            "watch": p["test"]["watch"],
            "expect": p["test"]["expect"],
            **UNTESTED,
        },
    }


def write(ws: Workspace, facts: Facts, answer: Any, key: str) -> dict[str, Any]:
    answer = merged.cites(answer, facts)
    found = pokes.check(answer, facts, ws)
    if found:
        raise PokesError(f"{len(found)} finding(s): answer refused", found)
    answer = pokes.normalise(answer)
    prev = current(ws) or {}
    if prev.get("answer_key") == key and prev.get("status") == "draft":
        return prev  # (written already: a test's verdicts stay)
    body = {
        "status": "draft",
        "answer_key": key,
        "variables": poke_candidates.game_variables(facts.semantics),
        "pokes": [poke_record(facts, p) for p in answer["pokes"]],
        "not_poked": answer["not_poked"],
        "open_questions": answer["open_questions"],
        "findings": answer["findings"],
    }
    return _store(ws, body)


def none(ws: Workspace, reason: str) -> dict[str, Any]:
    prev = current(ws) or {}
    if prev.get("status") == "none" and prev.get("reason") == reason:
        return prev
    return _store(ws, {"status": "none", "reason": reason, "variables": [], "pokes": []})


def set_tests(ws: Workspace, tests: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """The verdicts of `rc64 ai pokes test` into the current version (tool output, no new
    version)."""
    rec = current(ws)
    if rec is None:
        raise PokesError("no pokes record: run rc64 ai pokes write first")
    body = {
        k: v for k, v in rec.items() if k not in ("version", "prompt_version", "written", "history")
    }
    for p in body.get("pokes", []):
        if p["id"] in tests:
            p["test"] = {**p["test"], **tests[p["id"]]}
    body["baselines"] = tests.get("_baselines", {}).get("runs", body.get("baselines", []))
    body["tested"] = now()
    rec = _store(ws, body, new_version=False)
    _beneath(ws, rec)
    return rec


def _beneath(ws: Workspace, rec: dict[str, Any]) -> None:
    """The same verdicts in the copy the answers to the open questions keep of the record: they are
    taken off and put on again from it."""
    with locked(ws):
        sem = ws.semantics()
        kept = ((sem.get("_program") or {}).get(layers.ANSWERS) or {}).get("before") or {}
        old = kept.get("pokes")
        if not isinstance(old, dict) or old.get("answer_key") != rec.get("answer_key"):
            return
        tests = {p["id"]: p["test"] for p in rec["pokes"]}
        for p in old.get("pokes", []):
            p["test"] = tests.get(p["id"], p["test"])
        old |= {k: rec[k] for k in ("baselines", "tested")}
        write_semantics(ws, sem)


def pokes_md(rec: dict[str, Any]) -> str:
    out = [
        "# Pokes",
        "",
        f"Draft version {rec['version']} ({rec['prompt_version']}), written by `rc64 ai pokes "
        "write` and tested by `rc64 ai pokes test` on VICE (each test a probe session, its "
        "result an observed `probe_result` record). Addresses are decimal in the POKE text; "
        "type them before starting the program (a snapshot: into its memory).",
        "",
    ]
    if rec.get("status") == "none":
        return "\n".join([*out, f"No pokes: {rec.get('reason')}.", ""])
    if rec.get("variables"):
        out += ["## Game variables", ""]
        for v in rec["variables"]:
            out.append(f"- `{v['cell']}` {v.get('label') or ''} ({v.get('role')}): {v.get('text')}")
        out.append("")
    for verdict in ORDER:
        group = [p for p in rec.get("pokes", []) if p["test"].get("verdict") == verdict]
        if not group:
            continue
        out += [f"## {verdict.capitalize()}", ""]
        for p in group:
            src = f" Source: {p['source']} (web, untrusted)." if p.get("source") else ""
            out += [
                f"### {p['id']} ({p['kind']})",
                "",
                f"`{p['basic']}`",
                "",
                f"{p['effect']}{src}",
                "",
                f"Test: {p['test']['script']} input, {p['test']['frames']} frames; "
                f"{p['test'].get('reason', '')}.",
            ]
            if p["test"].get("picture"):
                out += ["", f"![{p['id']}](pokes/{Path(p['test']['picture']).name})"]
            if p["test"].get("probe_results"):
                out += ["", "Observed: " + ", ".join(f"`{x}`" for x in p["test"]["probe_results"])]
            out.append("")
    if rec.get("not_poked"):
        out += ["## Not poked", ""]
        out += [f"- {n['variable']}: {n['why']}" for n in rec["not_poked"]]
        out.append("")
    return "\n".join(out)
