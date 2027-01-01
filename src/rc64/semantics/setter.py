"""`rc64 set`: the only write path for record fields of semantics.json.

A string replaces, `null` deletes, structured fields take JSON. The id must exist in the current
facts. Labels go through the naming validator, comments and headers through the linter, layouts
through the byte-sum check; a refusal leaves the file untouched. Every write stamps `written_for`
with the facts the record was made against, so `semantics_migration` can tell when they moved.
"""

from __future__ import annotations

import copy
import json
from collections.abc import Callable
from typing import Any

from rc64.analyze.finish.migration import blocks_digest
from rc64.analyze.util import hx, parse_hex
from rc64.facts import Facts
from rc64.semantics import areas, lint, name_against, naming, rewritten
from rc64.semantics.lock import locked, write
from rc64.semantics.naming import Refused
from rc64.store.records import Record
from rc64.store.schema import SchemaError
from rc64.store.workspace import Workspace

TEXT = {
    "label", "purpose", "header", "group", "module", "status", "class", "summary", "encoding",
    "scope", "section_header",
}  # fmt: skip
JSON = {"requires", "sets", "evidence", "open_questions", "layout", "asset", "web", "name_history"}
FIELDS = TEXT | JSON | {"comment", "block", "confirm"}
TOOL_FIELDS = ("produced_by", "written_for", "ai")
KEYED = {"comment": "comments", "block": "blocks"}  # fields keyed by instruction start
Edit = tuple[str, str, str | None, str | None]  # field, key, value (None deletes), at


def facts_digest(ws: Workspace) -> str:
    return ws.facts_id()[0][:12]


def code_label_at(facts: Facts, a: int) -> str | None:
    """Why `l:$a` cannot be named, or None: it must be an instruction start inside a code
    object, or the first operand byte of a patched instruction. A routine's entry is
    named by the routine, an object's start by the object, except where a routine only runs
    through it (one of the routine's own instructions, with data or an island's edge before it)."""
    if any(parse_hex(r.data["entry"]) == a for r in facts.of("routine")):
        return f"{hx(a)} is a routine entry: name it as r:{hx(a)}"
    code = [o for o in facts.of("object") if o.data["class"] == "code"]
    if any(parse_hex(o.data["start"]) == a for o in code):
        own = {b for r in facts.of("routine") for b in r.data["blocks"]}
        own |= {t.data["block"] for t in facts.of("shared_tail")}
        if not any(hx(a) in b.data["ins"] for b in facts.of("block") if b.data["start"] in own):
            return f"{hx(a)} starts a code object: name it as c:{hx(a)}"
    if naming.patched_operand(facts, a):
        return None
    if a not in facts.ins():
        return f"{hx(a)} is not an instruction start or a patched operand"
    if not any(parse_hex(o.data["start"]) <= a < parse_hex(o.data["end"]) for o in code):
        return f"{hx(a)} is not inside a code object"
    return None


def subject(facts: Facts, key: str) -> Record | None:
    """The fact a semantics key names: an object, a routine, a variable's cell class, a memory area
    outside the program, or (an `l:` key) the instruction record a code label names."""
    by = facts.by_id()
    r = by.get(key)
    if r is not None and r.type in ("object", "routine"):
        return r
    if key.startswith("l:"):
        try:
            a = parse_hex(key[2:])
        except ValueError:
            return None
        why = code_label_at(facts, a)
        if why is not None:
            raise Refused("not_code_label", why)
        return Record(f"l:{hx(a)}", "code_label", "derived", {"addr": hx(a)})
    if key.startswith("v:"):
        try:
            a = parse_hex(key[2:])
        except ValueError:
            return None
        got = by.get(f"cell_class:{hx(a)}") or by.get(f"label:{hx(a)}")
        if got is None and areas.at(facts, a) is not None:  # (memory outside the program)
            return Record(f"area:{hx(a)}", "area", "derived", {"cell": hx(a)})
        return got
    return None


def stamp(rec: Record) -> dict[str, Any]:
    """The structured facts a semantics record is written against (compared by migration)."""
    if rec.type == "object":
        return {"class": rec.data["class"], "end": rec.data["end"], "kind": rec.data.get("kind")}
    if rec.type == "routine":
        return {"entry": rec.data["entry"], "blocks": blocks_digest(rec.data["blocks"])}
    if rec.type == "cell_class":
        return {"cell_class": rec.data["class"]}
    if rec.type == "code_label":
        return {"code_label": rec.data["addr"]}
    return {"cell_class": None}


def _ins_of(facts: Facts, rec: Record) -> set[int]:
    """Instruction starts a comment on this record may be keyed by."""
    ins = facts.ins()
    if rec.type == "routine":
        blocks = {b.data["start"]: b for b in facts.of("block")}
        return {
            parse_hex(a)
            for b in rec.data["blocks"] + rec.data.get("shared", [])
            if b in blocks
            for a in blocks[b].data["ins"]
        }
    if rec.type == "object":
        s, e = parse_hex(rec.data["start"]), parse_hex(rec.data["end"])
        if rec.data["class"] == "code":
            return {a for a in ins if s <= a < e}
        return set(range(s, e))  # a data row is commented by its address
    return set()


def apply(
    ws: Workspace,
    field: str,
    key: str,
    value: str | None,
    at: str | None = None,
    check: bool = False,
) -> dict[str, Any]:
    """Write one field; returns the record as written. Raises `Refused` and leaves the file.
    `check`: run every validator and write nothing (`rc64 set --check`)."""
    _field_ok(field)
    _fresh(ws)
    with locked(ws):
        facts = Facts.load(ws)
        sem = ws.semantics()
        entry = _one(ws, facts, sem, (field, key, value, at))
        rewritten.stands(entry, KEYED.get(field, field))  # (a person's word on a rewritten record)
        if check:
            return entry
        _write(ws, sem)
        return entry


def check_many(
    ws: Workspace, edits: list[Edit], facts: Facts | None = None
) -> list[tuple[int, Refused]]:
    """Every validator over `edits`, applied in order to an in-memory copy against one facts
    load; returns (index, refusal) for each refused edit and writes nothing."""
    _fresh(ws)
    facts = facts if facts is not None else Facts.load(ws)
    sem = copy.deepcopy(ws.semantics())
    out: list[tuple[int, Refused]] = []
    for i, e in enumerate(edits):
        try:
            _field_ok(e[0])
            _one(ws, facts, sem, e)
        except Refused as exc:
            out.append((i, exc))
    return out


def apply_many(
    ws: Workspace,
    edits: list[Edit],
    facts: Facts | None = None,
    extra: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Write all of `edits` in one locked, schema-checked write, or none (the first refusal is
    raised). `extra` may change the in-memory semantics last (a tool section such as `ai`).
    Returns the semantics as written."""
    _fresh(ws)
    with locked(ws):
        facts = facts if facts is not None else Facts.load(ws)
        sem = ws.semantics()
        for k in dict.fromkeys(e[1] for e in edits):
            # (a pass that writes a record again: the final rewrite's overlay on it goes)
            if rewritten.overlay(sem.get(k)) is not None:
                old = rewritten.base_record(sem[k])
                sem.pop(k) if old is None else sem.update({k: old})
        for e in edits:
            _field_ok(e[0])
            _one(ws, facts, sem, e)
        if extra is not None:
            extra(sem)
        _write(ws, sem)
        return sem


def _field_ok(field: str) -> None:
    if field in TOOL_FIELDS:
        raise Refused("tool_field", f"{field} is written only by tools")
    if field not in FIELDS:
        raise Refused("unknown_field", f"{field!r} (fields: {', '.join(sorted(FIELDS))})")


def _fresh(ws: Workspace) -> None:
    stale = ws.facts_stale()
    if stale:
        raise Refused("facts_stale", stale)


def _write(ws: Workspace, sem: dict[str, Any]) -> None:
    name_against.file(sem)  # (whatever pass renamed or described something)
    try:
        write(ws, sem)
    except SchemaError as exc:
        raise Refused("schema", str(exc)) from exc


def _one(ws: Workspace, facts: Facts, sem: dict[str, Any], e: Edit) -> dict[str, Any]:
    """Apply one edit to the in-memory `sem`; returns the record as it now stands."""
    field, key, value, at = e
    rec = subject(facts, key)
    if rec is None:
        raise Refused("unknown_id", f"{key} is not an object, routine or variable in the facts")
    if rec.type == "code_label" and field not in ("label", "confirm"):
        raise Refused("label_only", f"an l: key takes only `label` and `confirm`, not {field}")
    entry: dict[str, Any] = dict(sem.get(key, {}))
    if field == "confirm":
        if key not in sem:
            raise Refused("unknown_id", f"{key} has no semantics record to confirm")
    elif field in KEYED:
        _set_keyed(facts, rec, entry, at, value, KEYED[field])
    elif value is None:
        entry.pop(field, None)
    else:
        entry[field] = _checked(facts, sem, rec, key, field, value)
    entry["written_for"] = {**stamp(rec), "facts": facts_digest(ws)}
    if set(entry) == {"written_for"} and field != "confirm":
        sem.pop(key, None)  # the last field was deleted: no empty record stays behind
        return {}
    sem[key] = entry
    return entry


def _checked(
    facts: Facts, sem: dict[str, Any], rec: Record, key: str, field: str, value: str
) -> Any:
    if field == "label":
        naming.check(value, key, facts, sem)
        return value
    if field == "status":
        if value == "verified":
            raise Refused("tool_field", "only tools set status `verified`")
        if value == "final":
            raise Refused(
                "tool_field",
                "status `final` is set only by a confirmation (A8, a probe, a verifier)",
            )
        return value
    if field in ("header", "section_header") or field in TEXT:
        _stale(facts, value)
    if field in ("header", "section_header"):
        lint.header(value, routine=field == "header" and rec.type == "routine")
        if field == "header" and rec.type == "routine":
            _abi(facts, key, value)
        return value
    if field in TEXT:
        return value
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError as exc:
        raise Refused("bad_json", f"{field} takes JSON: {exc}") from exc
    if field == "layout":
        if rec.type != "object":
            raise Refused("not_data", f"a layout belongs to a data object, not {rec.id}")
        if not isinstance(parsed, list) or not all(isinstance(e, dict) for e in parsed):
            raise Refused("bad_json", "a layout is a list of entries")
        if not all(isinstance(e.get("bytes"), int) for e in parsed):
            raise Refused("bad_json", "every layout entry needs integer `bytes`")
        lint.layout(parsed, parse_hex(rec.data["end"]) - parse_hex(rec.data["start"]))
    return parsed


def _stale(facts: Facts, text: str) -> None:
    """Refuse prose naming a tool-shaped name that names nothing now and maps to nothing
    (`semantics/shown.py`): a name a re-analysis dropped, or a guess."""
    from rc64.semantics.shown import names_of  # noqa: PLC0415

    gone = names_of(facts).stale(text)
    if gone:
        raise Refused("stale_name", f"{', '.join(gone)}: no label has this name now and nothing "
                      "is at the address it encodes; use the current name (rc64 show)")  # fmt: skip


def _abi(facts: Facts, key: str, text: str) -> None:
    """Refuse a routine header whose register lists contradict the computed summary (the
    other completeness findings are reported by `rc64 style check`, not refused)."""
    from rc64.style import report  # noqa: PLC0415

    for code, detail in report.header_findings(facts, key, text):
        if code in ("preserves_contradicted", "mutates_contradicted"):
            raise Refused(code, detail)


def _fits(facts: Facts, a: int, text: str) -> None:
    """An inline comment never wraps: its rendered line fits in the house width."""
    from rc64.render import prose  # noqa: PLC0415

    room = prose.room_at(facts, a)
    if room is not None and len(text) > room:
        raise Refused(
            "inline_too_long",
            f"the line at {hx(a)} would be {len(text) - room + prose.WIDTH} characters "
            f"(at most {prose.WIDTH}; {room} for the comment): shorten it, or say it in a block "
            "or a header Notes item",
        )


def _set_keyed(
    facts: Facts,
    rec: Record,
    entry: dict[str, Any],
    at: str | None,
    value: str | None,
    name: str,
) -> None:
    """A comment (`comments`) or block comment (`blocks`) keyed by instruction start."""
    if at is None:
        raise Refused("bad_usage", f"{name} take <id> <instruction address> <text>")
    try:
        a = parse_hex(at)
    except ValueError:
        raise Refused("bad_usage", f"{at!r} is not an address") from None
    if a not in _ins_of(facts, rec):
        raise Refused("not_instruction_start", f"{hx(a)} is not an instruction start in {rec.id}")
    comments = dict(entry.get(name, {}))
    if value is None:
        comments.pop(hx(a), None)
    else:
        code = rec.type == "routine" or rec.data.get("class") == "code"
        ins = facts.ins().get(a) if code and name == "comments" else None
        lint.comment(value, ins, facts.labels())
        _stale(facts, value)
        if ins is not None:
            _fits(facts, a, value)
        comments[hx(a)] = value
    if comments:
        entry[name] = comments
    else:
        entry.pop(name, None)
