"""The obligation ledger (`rc64 audit`): what is still owed per routine and data object.

Four obligations each, `closed`, `open` or `not available` with a reason: the object
reproduces (a passing gate bound to the digest of the rendered tree as it is now), is named (a
label that is not an auto label), is documented (a purpose or header in `semantics.json`), and
was reviewed (`status: reviewed`). Then the review list: leftover auto labels, `[?]` banners in
the rendered tree, semantics records the facts moved under, routines with no purpose, naming
and comment linter findings, parked ranges and open questions. The ledger is a view: it is
computed from the stores, the manifest and `build/verify.json` on every call and writes nothing.
"""

from __future__ import annotations

import json
from typing import Any

from rc64.analyze.util import hx, parse_hex
from rc64.facts import Facts
from rc64.render import manifest, verification
from rc64.semantics import tables
from rc64.store.workspace import Workspace, semantics_records

OBLIGATIONS = ("reproduces", "named", "documented", "reviewed")


def _reproduces(ws: Workspace) -> tuple[str, str, dict[str, str]]:
    """(state for every object, reason, {object id: reason} for objects a failed gate names)."""
    g = verification.gate(ws)
    if g["status"] == "not run":
        return "open", "the gate has not run", {}
    if not g.get("source_digest"):
        return "open", "the gate result is not bound to a source digest (rebuild and verify)", {}
    if not g["applies"]:
        return "open", "the source digest changed since the gate ran", {}
    if g["status"] == "PASS":
        return "closed", "gate passed on the current source", {}
    named: dict[str, str] = {}
    v = json.loads((ws.build_dir / "verify.json").read_text())
    for d in [*(v.get("diffs") or []), *((v.get("readable") or {}).get("diffs") or [])]:
        if d.get("object"):  # (the orig tree's differences, else the readable tree's)
            named.setdefault(d["object"], f"first differing byte {d['address']}")
    return "open", "the gate failed elsewhere", named


def ledger(ws: Workspace) -> dict[str, Any]:
    facts = tables.load(ws)
    sem = semantics_records(facts.semantics)
    tiers = {parse_hex(r.data["addr"]): r.data for r in facts.of("label")}
    state, why, named_bad = _reproduces(ws)
    obligations: dict[str, Any] = {}
    objects = sorted(facts.of("object"), key=lambda o: parse_hex(o.data["start"]))
    for o in objects:
        if o.data["class"] not in ("code", "data"):
            continue
        s, e = parse_hex(o.data["start"]), parse_hex(o.data["end"])
        keys = [o.id, o.data.get("routine")]
        entry: dict[str, Any] = next(
            (sem[k] for k in keys if k and isinstance(sem.get(k), dict)), {}
        )
        lab = tiers.get(s)
        tier = lab.get("tier") if lab else None
        row: dict[str, Any] = {"start": hx(s), "end": hx(e - 1), "class": o.data["class"]}
        if o.id in named_bad:
            row["reproduces"] = {"state": "open", "reason": named_bad[o.id]}
        else:
            row["reproduces"] = {"state": state, "reason": why}
        row["named"] = (
            {"state": "closed", "reason": f"{lab['name']} ({tier})"}
            if lab and tier != "auto"
            else {"state": "open", "reason": f"auto label {lab['name']}" if lab else "no label"}
        )
        doc = entry.get("purpose") or entry.get("header")
        row["documented"] = (
            {"state": "closed", "reason": "purpose" if entry.get("purpose") else "header"}
            if doc
            else {"state": "open", "reason": "no purpose or header in semantics.json"}
        )
        st = entry.get("status")
        row["reviewed"] = (
            {"state": "closed", "reason": "status: reviewed"}
            if st == "reviewed"
            else {"state": "open", "reason": f"status: {st}" if st else "no status"}
        )
        obligations[o.id] = row
    return {
        "obligations": obligations,
        "review": review(ws, facts, sem, obligations),
        "totals": totals(obligations),
    }


def totals(obligations: dict[str, Any]) -> dict[str, Any]:
    open_by = {k: 0 for k in OBLIGATIONS}
    done = 0
    for row in obligations.values():
        states = [row[k]["state"] for k in OBLIGATIONS]
        done += all(s == "closed" for s in states)
        for k, s in zip(OBLIGATIONS, states, strict=True):
            open_by[k] += s == "open"
    return {"objects": len(obligations), "complete": done, "open": open_by}


def _banners(ws: Workspace) -> list[dict[str, Any]] | None:
    man = manifest.load(ws.source_root)
    if man is None:
        return None
    out = []
    for f in man["files"]:
        p = ws.source_root / f["path"]
        if f["kind"] != "source" or p.suffix != ".asm" or not p.is_file():
            continue
        for n, ln in enumerate(p.read_text().splitlines(), 1):
            if "[?]" in ln:
                out.append({"file": f["path"], "line": n, "evidence": ln.strip()[:100]})
    return out


def _lint(facts: Facts, sem: dict[str, Any]) -> list[dict[str, Any]]:
    from rc64.semantics import lint, naming  # noqa: PLC0415

    labels = facts.labels()
    ins = facts.ins()
    out = []

    def tried(key: str, what: str, call: Any) -> None:
        try:
            call()
        except naming.Refused as exc:
            out.append({"key": key, "what": what, "evidence": str(exc)})

    for key in sorted(sem):
        entry = sem[key]
        if not isinstance(entry, dict):
            continue
        if entry.get("label"):
            tried(key, "label", lambda k=key, e=entry: naming.check(e["label"], k, facts, sem))
        if entry.get("header"):
            tried(key, "header", lambda e=entry: lint.header(e["header"]))
        for at, text in sorted((entry.get("comments") or {}).items()):
            if isinstance(text, str):
                a = parse_hex(at) if at.startswith("$") else None
                tried(
                    key,
                    f"comment {at}",
                    lambda t=text, a=a: lint.comment(
                        t, ins.get(a) if a is not None else None, labels
                    ),
                )
    return out


def review(
    ws: Workspace, facts: Facts, sem: dict[str, Any], obligations: dict[str, Any]
) -> dict[str, Any]:
    auto = [
        {"id": oid, "start": row["start"], "end": row["end"], "evidence": row["named"]["reason"]}
        for oid, row in obligations.items()
        if row["named"]["state"] == "open"
    ]
    moved = [
        {"key": s.data["key"], "status": s.data["status"], "evidence": s.data.get("reason", "")}
        for s in sorted(facts.of("semantic_status"), key=lambda r: r.id)
        if s.data["status"] in ("stale", "absorbed", "orphaned")
    ]
    no_purpose = [
        {"id": r.id, "start": r.data["entry"], "evidence": "no purpose in semantics.json"}
        for r in sorted(facts.of("routine"), key=lambda r: parse_hex(r.data["entry"]))
        if not (isinstance(sem.get(r.id), dict) and sem[r.id].get("purpose"))
    ]
    parked = [
        {"id": r.id, "start": r.data["start"], "end": r.data["end"], "evidence": r.data["why"]}
        for r in sorted(facts.of("parked"), key=lambda r: r.id)
    ]
    questions = [
        {"id": u.get("id"), "where": u.get("where"), "evidence": u.get("why")}
        for u in ws.read_unknowns()
    ]
    banners = _banners(ws)
    return {
        "auto_labels": auto,
        "banners": banners if banners is not None else "not available: run `rc64 build`",
        "semantics_moved": moved,
        "no_purpose": no_purpose,
        "linter": _lint(facts, sem) if sem else "not available: no semantics records to check",
        "parked": parked,
        "open_questions": questions,
    }


def is_open(led: dict[str, Any]) -> bool:
    t = led["totals"]
    return t["complete"] != t["objects"] or any(
        isinstance(v, list) and v for v in led["review"].values()
    )


def totals_line(t: dict[str, Any]) -> str:
    return f"ledger: {t['complete']}/{t['objects']} complete; open: " + ", ".join(
        f"{k} {t['open'][k]}" for k in ("named", "documented", "reviewed", "reproduces")
    )


def lines(led: dict[str, Any], limit: int = 12) -> list[str]:
    out = [totals_line(led["totals"]), ""]
    for name, items in led["review"].items():
        title = name.replace("_", " ")
        if isinstance(items, str):
            out.append(f"{title}: {items}")
            continue
        out.append(f"{title}: {len(items)}")
        for it in items[:limit]:
            where = it.get("id") or it.get("key") or it.get("file") or ""
            rng = (
                f" {it['start']}" + (f"-{it['end']}" if it.get("end") else "")
                if it.get("start")
                else ""
            )
            line = f":{it['line']}" if it.get("line") else ""
            out.append(f"  {where}{line}{rng}  {it.get('evidence') or ''}".rstrip())
        if len(items) > limit:
            out.append(f"  ... {len(items) - limit} more (--json lists all)")
    return out


def to_json(led: dict[str, Any]) -> str:
    return json.dumps(led, indent=1, sort_keys=True) + "\n"
