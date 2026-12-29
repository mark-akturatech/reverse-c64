"""Branch targets inside a routine, every one named (run-hardening 5a.2).

The routine packet lists them (outside its key: the listing already says where they are), the
live checks refuse an answer that leaves one (`missing`), and a routine answered before that rule is
asked for the missing names only: one small packet, one answer, stored and replayed like any other.
The question's key covers the code, as the tools name it, and the targets; the draft names an agent
also sees do not move it.
"""

from __future__ import annotations

import json
import re
from functools import partial
from typing import Any

from rc64.ai.overview import Finding, schema_findings
from rc64.analyze.util import hx, parse_hex
from rc64.facts import Facts
from rc64.store.workspace import Workspace

TASK = "routine-labels"
VERSION = "labels/1"
START = "## branch targets to name"
END = "## end of branch targets"
HOW = (
    "Name every branch target listed in `code_labels`: what the code from there on does or waits "
    "for (`wait_raster_line`, `next_sprite`, `skip_if_dead`), lower snake case, unique in the "
    "program, never the address, a number or a bare `loop`, `skip`, `done`, `exit`."
)


def tails(facts: Facts, rid: str) -> list[str]:
    """The code several routines run into and none of them owns, where `rid` is the first of
    them: the labels question of that one names its places (a routine packet does not list it)."""
    return [t.data["block"] for t in facts.of("shared_tail") if t.data["shared_by"][0] == rid]


def targets(facts: Facts, rid: str, shared: bool = False) -> list[str]:
    """Addresses of the routine's own inner code labels that only have a tool's name, in order:
    the places a branch or jump goes to, the entry and other routines' entries left out;
    `shared`: its `tails` too."""
    from rc64.ai.data_groups import _code_spans, real_code  # noqa: PLC0415

    r = facts.by_id().get(rid)
    if r is None or r.type != "routine":
        return []
    spans = _code_spans(facts)  # (a block other evidence holds as data is shown as bytes)
    entries = {x.data["entry"] for x in facts.of("routine")}
    blocks = {b.data["start"]: b.data["ins"] for b in facts.of("block")}
    own = [*r.data["blocks"], *(tails(facts, rid) if shared else [])]
    mine = {a for b in own for a in blocks.get(b, [])}
    out = set()
    for lab in facts.of("label"):
        a = lab.data["addr"]
        if a not in mine or a in entries or not lab.data.get("internal"):
            continue
        given = lab.data.get("tier") not in ("auto", "derived")
        tool = lab.data.get("tool_name") if given else lab.data["name"]
        if tool and tool.startswith("lbl_") and real_code(spans, parse_hex(a)):
            out.add(a)
    return sorted(out, key=parse_hex)


def named(facts: Facts, at: str) -> str | None:
    rec = facts.semantics.get(f"l:{at}") or {}
    return rec.get("label") if isinstance(rec, dict) else None


def unnamed(facts: Facts, rid: str) -> list[str]:
    return [a for a in targets(facts, rid, shared=True) if not named(facts, a)]


def missing(answer: dict[str, Any], facts: Facts, rid: str, shared: bool = False) -> list[Finding]:
    """`code_label_missing` for the targets an answer (a routine's, live) leaves unnamed. One
    another routine's answer named (shared code) is no fault."""
    rows = answer.get("code_labels")
    given = {str(c.get("at")) for c in rows or [] if isinstance(c, dict)}
    left = [a for a in targets(facts, rid, shared) if a not in given and not named(facts, a)]
    if not left:
        return []
    return [Finding("code_label_missing", "code_labels",
                    f"{', '.join(left)}: branch targets with no name: name all")]  # fmt: skip


PLAIN = re.compile(r"(loop|skip|done|exit|end|next|label|branch|lbl|loc|part|step|jump|code)"
                   r"(_?[0-9a-f]*)?|.*_[0-9a-f]{4}")  # fmt: skip


def plain(rows: Any) -> list[Finding]:
    """`code_label_plain`: a name that says nothing (a bare `loop_2`) or holds an address."""
    return [Finding("code_label_plain", f"code_labels[{i}]",
                    f"`{c['name']}` at {c['at']}: say what the code from there on does")
            for i, c in enumerate(rows or [])
            if isinstance(c, dict) and PLAIN.fullmatch(str(c.get("name") or ""))]  # fmt: skip


def live(answer: Any, facts: Facts, ws: Workspace, rid: str) -> list[Finding]:
    """The free checks on a routine answer as it comes in: what `routines.check` finds, then the
    unnamed branch targets. An answer recorded before the rule stands (the labels question asks
    for what it left), so the triage, `write` and the replays use `routines.check`."""
    from rc64.ai import routines  # noqa: PLC0415

    out = routines.check(answer, facts, ws, rid)
    if isinstance(answer, dict) and not any(f.code == "schema" for f in out):
        out += missing(answer, facts, rid) + plain(answer.get("code_labels"))
    return out


def section(facts: Facts, rid: str) -> list[str]:
    """The routine packet's section (outside its key)."""
    rows = targets(facts, rid)
    return [START, HOW, " ".join(rows), END, ""] if rows else []


# ---- the labels-only question ------------------------------------------------------------------


def _read(img: Any, shift: int, a: int) -> Any:
    return img.read(a - shift)


def listing(facts: Facts, blocks_of: list[str]) -> list[str]:
    from rc64.cpu.decode import decode  # noqa: PLC0415
    from rc64.render.source import Renderer  # noqa: PLC0415

    r = Renderer(facts, packet=True)  # (the text the packets were keyed on)
    blocks = {b.data["start"]: b.data["ins"] for b in facts.of("block")}
    names = r.named
    out = []
    for a in sorted({parse_hex(x) for b in blocks_of
                     for x in blocks.get(b, [])}):  # fmt: skip
        shift = a - parse_hex(r.ins[a].get("stored_at", hx(a)))
        ins = decode(partial(_read, r.img, shift), a)
        if a in names:
            out.append(f"{names[a]}:")
        note = r.comments.get(a)
        out.append(f"    {hx(a)}  {r.text(ins) or ins.mnemonic}" + (f"  ; {note}" if note else ""))
    return out


def question(facts: Facts, rid: str, asked: list[str] | None = None) -> tuple[str, str] | None:
    """(the text the agent reads, the text the key covers), None when nothing is left to name.
    `asked`: the targets of a recorded answer (is its packet still today's?)."""
    from rc64.ai.routine_packet import rename, tool_named  # noqa: PLC0415
    from rc64.semantics.shown import shown  # noqa: PLC0415

    left = asked if asked is not None else unnamed(facts, rid)
    if not left or rid not in facts.by_id():
        return None
    blocks_of = list(facts.by_id()[rid].data["blocks"])
    if set(left) - set(targets(facts, rid)):  # (the code it shares, only when that is asked)
        blocks_of += tails(facts, rid)
    bare, back = tool_named(facts)
    bare = bare.with_semantics({})
    keyed = "\n".join([f"# rc64 branch label question ({VERSION}): {rid}", "", START, HOW,
                       " ".join(left), "", "## listing",
                       *listing(bare, blocks_of), ""])  # fmt: skip
    rec = shown(facts).get(rid) or {}
    names = {tool: name for name, tool in back.items()}
    said = [f"- {at}: {t}" for at, t in sorted((rec.get("comments") or {}).items())]
    said += [f"- above {at}: {t}" for at, t in sorted((rec.get("blocks") or {}).items())]
    text = "\n".join([
        rename(keyed, names),
        "## what the routine's accepted answer says",
        f"{rec.get('label')}: {rec.get('header') or rec.get('purpose') or ''}",
        *said, "",
        "## the answer (JSON, exactly these fields)",
        json.dumps({"routine": rid, "code_labels": [{"at": a, "name": "..."} for a in left]}),
        "",
    ])  # fmt: skip
    return text, keyed


def check(answer: Any, facts: Facts, ws: Workspace, rid: str) -> list[Finding]:
    from rc64.semantics import setter  # noqa: PLC0415
    from rc64.style import terms  # noqa: PLC0415

    out: list[Finding] = []
    schema_findings(answer, {"routine": str, "code_labels": [{"at": str, "name": str}]}, "", out)
    if out:
        return out
    if answer["routine"] != rid:
        return [Finding("wrong_routine", "routine", f"the answer is for {answer['routine']}")]
    want = set(targets(facts, rid, shared=True))
    for i, c in enumerate(answer["code_labels"]):
        if c["at"] not in want:
            out.append(Finding("not_asked", f"code_labels[{i}]", f"{c['at']} was not asked for"))
    out += missing(answer, facts, rid, shared=True)
    out += plain(answer["code_labels"])
    words = terms.load(terms.find(ws.root))
    for i, c in enumerate(answer["code_labels"]):
        out += [Finding(code, f"code_labels[{i}]", detail)
                for code, detail in words.label(c["name"]) if code == "banned_synonym"]  # fmt: skip
    if not out:
        eds = _edits(answer["code_labels"])
        out += [Finding(exc.code, f"code_labels[{i}]", exc.detail)
                for i, exc in setter.check_many(ws, eds, facts)]  # fmt: skip
    return out


def _edits(rows: list[dict[str, Any]]) -> list[Any]:
    return [("label", f"l:{c['at']}", c["name"], None) for c in rows]


def write(ws: Workspace, answer: dict[str, Any], key: str, facts: Facts, rid: str) -> int:
    """Set the names still missing; how many were."""
    from rc64.semantics import setter  # noqa: PLC0415

    rows = [c for c in answer["code_labels"] if not named(facts, c["at"])]
    eds = _edits(rows)

    def extra(sem: dict[str, Any]) -> None:
        for _f, k, _n, _p in eds:
            sem[k]["status"] = "draft"
            sem[k]["ai"] = {"pass": TASK, "key": key, "routine": rid}

    if eds:
        setter.apply_many(ws, eds, facts, extra)
    return len(eds)
