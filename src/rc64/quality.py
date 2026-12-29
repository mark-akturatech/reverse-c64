"""Quality scores for `rc64 status`, behind the byte gate.

Correctness first: with no passing gate on the current source nothing is scored. Then, from the
workspace alone: automatic labels left, immediate operands written as bare numbers, line
comments the linter refuses (the renderer's own held to raw addresses only), comment density,
routine headers, and the house-style findings over the semantics (`rc64.style`). The renderer
is only read (its line comments are what the source shows); `semantics.json` comments count
too, since the AI layer writes them there.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from typing import Any

from rc64.analyze.util import parse_hex
from rc64.facts import Facts
from rc64.store.workspace import Workspace

AUTO_KINDS = ("sub", "lbl", "dat", "u", "zp")
# values that are no magic: clears, single steps, `ldx #$FF / txs`, `eor #$FF`
PLAIN = frozenset({0, 1, 255})
IMMEDIATE = re.compile(r"^\s+[a-z]{3}(?:\.[a-z]+)?\s+#([^\s/;]+)", re.IGNORECASE)
LITERAL = re.compile(r"^(\$[0-9a-fA-F]+|%[01]+|[0-9]+)$")


def gate(ws: Workspace) -> str | None:
    """None when the last gate passed on the current source, else why quality is not scored."""
    vj = ws.build_dir / "verify.json"
    if not vj.is_file():
        return "the byte gate has not run; correctness first"
    if json.loads(vj.read_text()).get("status") != "PASS":
        return "the byte gate failed; correctness first"
    from rc64 import pipeline  # noqa: PLC0415

    if pipeline.source_state(ws):
        return "the source changed since the gate ran; run rc64 verify"
    return None


def _literal(text: str) -> int | None:
    if not LITERAL.match(text):
        return None
    if text.startswith("$"):
        return int(text[1:], 16)
    if text.startswith("%"):
        return int(text[1:], 2)
    return int(text)


def magic_numbers(ws: Workspace) -> tuple[int, int]:
    """(bare-number immediates other than 0, 1 and 255; all immediates) in the rendered source
    files the line map lists."""
    lm = ws.build_dir / "linemap.json"
    files = sorted({str(e["file"]) for e in json.loads(lm.read_text())}) if lm.is_file() else []
    magic = total = 0
    for f in files:
        p = ws.source_root / f
        if not p.is_file():
            continue
        for line in p.read_text(errors="replace").splitlines():
            m = IMMEDIATE.match(line)
            if not m:
                continue
            total += 1
            v = _literal(m.group(1))
            if v is not None and v not in PLAIN:
                magic += 1
    return magic, total


def labels(facts: Facts) -> tuple[Counter[str], int]:
    """(automatic labels by kind, every label the source defines but the KB's chip and ROM
    names)."""
    auto: Counter[str] = Counter()
    total = 0
    for r in facts.of("label"):
        if r.data.get("tier") == "kb":
            continue
        total += 1
        if r.data.get("tier") == "auto":
            kind = str(r.data["name"]).split("_", 1)[0]
            auto[kind if kind in AUTO_KINDS else "other"] += 1
    return auto, total


def comments(facts: Facts) -> dict[int, list[str]]:
    """Site -> every line comment there: the renderer's (annotations and notes) and
    `semantics.json`'s."""
    out: dict[int, list[str]] = {}
    for a, text, _tool in comment_list(facts):
        out.setdefault(a, []).append(text)
    return out


def comment_list(facts: Facts) -> list[tuple[int, str, bool]]:
    """(site, text, written by a tool) for every line comment: the renderer's first."""
    from rc64.render.source import Renderer  # noqa: PLC0415

    out = [(a, t, True) for a, t in Renderer(facts).comments.items() if t]
    for key, entry in facts.semantics.items():
        if key.startswith("_") or not isinstance(entry, dict):
            continue
        for at, text in (entry.get("comments") or {}).items():
            if isinstance(text, str) and text:
                out.append((parse_hex(at), text, False))
    return out


def lint_failures(facts: Facts, found: list[tuple[int, str, bool]]) -> Counter[str]:
    """Linter refusals by rule; a tool's comment is held to raw addresses only."""
    from rc64.semantics import lint  # noqa: PLC0415
    from rc64.semantics.naming import Refused  # noqa: PLC0415

    ins = facts.ins()
    names = facts.labels()
    out: Counter[str] = Counter()
    for a, t, tool in found:
        try:
            lint.comment(t, ins.get(a), names, tool=tool)
        except Refused as exc:
            out[exc.code] += 1
    return out


def style(ws: Workspace, facts: Facts) -> dict[str, dict[str, int]]:
    """House-style findings over the semantics, by group (naming, terminology, headers,
    comments) and rule."""
    from rc64.style import report, terms  # noqa: PLC0415

    found = report.workspace(facts, terms.load(terms.find(ws.root)))
    out: dict[str, dict[str, int]] = {g: {} for g in (*report.GROUPS, "comments")}
    for rule, n in sorted(report.counts(found).items()):
        out[report.group_of(rule)][rule] = n
    return out


def code_sites(facts: Facts) -> set[int]:
    spans = [
        (parse_hex(o.data["start"]), parse_hex(o.data["end"]))
        for o in facts.of("object")
        if o.data["class"] == "code"
    ]
    starts = sorted(spans)
    import bisect  # noqa: PLC0415

    keys = [s for s, _ in starts]
    out = set()
    for a in facts.ins():
        i = bisect.bisect_right(keys, a) - 1
        if i >= 0 and starts[i][0] <= a < starts[i][1]:
            out.add(a)
    return out


def scores(ws: Workspace, facts: Facts) -> dict[str, Any]:
    auto, defined = labels(facts)
    magic, imm = magic_numbers(ws)
    listed = comment_list(facts)
    found = {a for a, _, _ in listed}
    sites = code_sites(facts)
    commented = sum(1 for a in sites if a in found)
    routines = facts.of("routine")
    headed = sum(
        1
        for r in routines
        if isinstance(e := facts.semantics.get(r.id), dict)
        and (e.get("header") or e.get("purpose"))
    )
    return {
        "auto_labels": sum(auto.values()),
        "auto_by_kind": dict(auto),
        "labels": defined,
        "magic_numbers": magic,
        "immediates": imm,
        "comments": len(listed),
        "lint_failures": dict(lint_failures(facts, listed)),
        "commented": commented,
        "instructions": len(sites),
        "headers": headed,
        "routines": len(routines),
        "style": style(ws, facts),
    }


def _pct(n: int, d: int) -> str:
    return f"{100 * n / d:.1f}%" if d else "-"


def status_lines(ws: Workspace, facts: Facts) -> list[str]:
    why = gate(ws)
    if why:
        return [f"quality: not scored ({why})"]
    s = scores(ws, facts)
    by = ", ".join(f"{k} {s['auto_by_kind'][k]}" for k in sorted(s["auto_by_kind"]))
    lint = s["lint_failures"]
    return [
        "quality (behind a passing gate):",
        f"  automatic labels left {s['auto_labels']} of {s['labels']} "
        f"({_pct(s['auto_labels'], s['labels'])})" + (f": {by}" if by else ""),
        f"  magic numbers {s['magic_numbers']} of {s['immediates']} immediates "
        "(bare numbers other than 0, 1, 255)",
        f"  comment-linter failures {sum(lint.values())} of {s['comments']} comments"
        + (": " + ", ".join(f"{k} {lint[k]}" for k in sorted(lint)) if lint else ""),
        f"  comment density {s['commented']} of {s['instructions']} instructions "
        f"({_pct(s['commented'], s['instructions'])}); routine headers {s['headers']} of "
        f"{s['routines']}",
        "  house style: "
        + "; ".join(
            f"{g} {sum(r.values())}"
            + (" (" + ", ".join(f"{k} {r[k]}" for k in sorted(r)) + ")" if r else "")
            for g, r in s["style"].items()
        ),
    ]
