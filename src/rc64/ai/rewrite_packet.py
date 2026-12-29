"""The final rewrite's packet: one context of the program as its reader sees it.

First the program in short, the same for every context (what it is, its modules, main loop, states,
interrupts, terms, and a line for each named subject), then `## settle` with each listed subject,
its reasons and what the facts say of it, then `## source`: the context's files as the readable
tree has them, each line behind its address, each label behind its key. Rows of pictures are
counted, not shown; in a program only partly asked about, what no pass was asked about is counted
too. Built from the state without the rewrite, so writing an answer moves no packet.
"""

from __future__ import annotations

import json
from typing import Any

from rc64.ai import docs_packet
from rc64.ai.rewrite_select import SHARED, Scene, addr_key, addr_of, evidence, settle
from rc64.analyze.util import hx, parse_hex
from rc64.semantics.shown import shown
from rc64.style import tool_names

PROMPT_VERSION = "rewrite/1"
TASK = "module-rewrite"
GUTTER = 10
PICTURES = ("sprites", "charset", "bitmap", "screen", "screen_data", "colours")


def program_lines(s: Scene) -> list[str]:
    """The whole program in short: the same bytes for every context."""
    sem = shown(s.facts)
    prog = sem.get("_program") or {}
    ov = prog.get("overview") or {}
    arch = prog.get("architecture") or {}
    what = json.dumps(ov.get("identification"), ensure_ascii=False, sort_keys=True)
    out = [
        "## the program (cite `overview`)",
        what,
        "",
        *docs_packet.terminology_lines(s.ws, s.records),
        "",
        "## modules (cite `architecture`)",
    ]
    for m in arch.get("modules") or []:
        out.append(f"- {m['name']} ({m.get('title')}): {m.get('purpose')}")
    if (ml := arch.get("main_loop")) is not None:
        out.append(f"- main loop {ml['routine']} {s.name(ml['routine'])}: {ml['claim']}")
    for sm in arch.get("state_machines") or []:
        out.append(f"- states of {sm['name']} ({sm['machine']}): " + ", ".join(
            f"{x['value']} {x['name']}" for x in sm["states"]))  # fmt: skip
    for q in arch.get("irq_map") or []:
        out.append(f"- interrupts, {q['phase']}: {', '.join(s.name(h) for h in q['handlers'])}: "
                   f"{q['claim']}")  # fmt: skip
    out += ["", "## directory: every named routine, cell and data object, by context"]
    for ctx in s.contexts:
        rows = [k for k in s.subjects(ctx) if k[0] in "rvdu" and (sem.get(k) or {}).get("label")]
        if rows:
            out.append(f"### {ctx}")
            out += [f"{k} {sem[k]['label']}: {sem[k].get('purpose') or ''}".rstrip() for k in rows]
    return out


def settle_lines(s: Scene, ctx: str, st: dict[str, list[tuple[str, str]]]) -> list[str]:
    sem = shown(s.facts)
    out = [f"## settle: {len(st)} subject(s); each needs an edit, a use, a move, a keep or a "
           "settled entry"]  # fmt: skip
    for k, why in st.items():
        rec = sem.get(k) or {}
        out.append(f"### {k} {s.name(k)}: {rec.get('purpose') or '-'}")
        out += [f"- {r}: {d}" for r, d in why]
        out += [f"  {x}" for x in evidence(s, k)]
    return out if st else [*out, "none listed: read the source below all the same"]


def cell_lines(s: Scene, ctx: str, listed: set[str]) -> list[str]:
    """The context's cells that no file of it shows with their code: those outside the program,
    and in `shared` every cell and data object, with their sites."""
    sem = shown(s.facts)
    rows: list[str] = []
    for k in s.subjects(ctx):
        a = addr_of(k)
        if k[0] not in "vd" or k in listed or not s.shown(k) or (a > 0xFF and ctx != SHARED
                                                                 and k[0] == "d"):  # fmt: skip
            continue
        rec = sem.get(k) or {}
        rows.append(f"### {k} {s.name(k)}: {rec.get('purpose') or '-'}")
        for w in rec.get("web") or []:
            who = ", ".join(s.name(r) for r in w["routines"])
            rows.append(f"- also `{w.get('label')}` in {who}: {w.get('purpose')}")
        rows += [f"  {x}" for x in evidence(s, k)]
    return ["## cells of this context and where they are used", *(rows or ["none"])]


def _key(s: Scene, a: int) -> str:
    rec = next((r.data for r in s.facts.of("label") if parse_hex(r.data["addr"]) == a), None)
    if rec is not None and rec.get("tier") == "human":
        return str(rec["for"])
    return tool_names.key_at(s.facts, a)


def _visible(s: Scene) -> Any:
    """Whether the bytes at an address are shown: all in a whole program; else those of routines
    and data a pass was asked about."""
    if not s.partial:
        return lambda _a: True
    spans = []
    sem = s.facts.semantics
    for o in s.facts.of("object"):
        if o.data["class"] != "code" and tool_names.asked(
                sem, tool_names.key_at(s.facts, parse_hex(o.data["start"]))):  # fmt: skip
            spans.append((parse_hex(o.data["start"]), parse_hex(o.data["end"])))
    own = tool_names.owners(s.facts)

    def ok(a: int) -> bool:
        if a in own:
            return any(tool_names.asked(sem, r) for r in own[a])
        return any(lo <= a < hi for lo, hi in spans) or tool_names.asked(
            sem, tool_names.key_at(s.facts, a))  # fmt: skip

    return ok


def source_lines(s: Scene, ctx: str) -> list[str]:
    ok = _visible(s)
    pics = {i.id for i in s.out.items if i.form in ("sprites", "binary")
            or (i.obj is not None and i.obj.data.get("kind") in PICTURES)}  # fmt: skip
    back = {parse_hex(d["stored_at"]): a for a, d in s.r.ins.items() if d.get("stored_at")}
    keys = {parse_hex(r.data["addr"]): str(r.data["for"]) for r in s.facts.of("label")
            if r.data.get("tier") == "human"}  # fmt: skip
    # (an object whose first byte has no label: its key stands at its first row)
    bare = {parse_hex(o.data["start"]) for o in s.facts.of("object")
            if o.data["class"] != "code"} - set(s.r.named)  # fmt: skip
    out = [f"## source: context `{ctx}` as the readable source has it (address or key, then the "
           "line; cite a line as ins:$XXXX, a subject by its key)"]  # fmt: skip
    for f in s.files.get(ctx, []):
        body: list[str] = []
        held: list[str] = []  # lines above the next label or bytes: its header, its blocks
        hidden = pic = 0

        def flush(body: list[str] = body) -> None:
            nonlocal hidden, pic
            if hidden:
                body.append(f"{'':<{GUTTER}}... {hidden} line(s) no pass was asked about")
            if pic:
                body.append(f"{'':<{GUTTER}}... {pic} row(s) of picture data")
            hidden = pic = 0

        for row in s.out.rows[f]:
            if row.text is None:
                continue
            at = row.label[0] if row.label is not None else None
            if row.span is not None:
                at = back.get(row.span[0], row.span[0])
            if at is None:
                held.append(f"{'':<{GUTTER}}{row.text}")
                continue
            if not ok(at):
                hidden += len(held) + 1
                held.clear()
                continue
            if row.span is not None and row.span[2] in pics:
                pic += 1
                body += held
                held.clear()
                continue
            flush()
            body += held
            held.clear()
            left = hx(at)
            if row.label is not None or at in bare:
                left = keys.get(at) or tool_names.key_at(s.facts, at)
            body.append(f"{left:<{GUTTER}}{row.text}")
        flush()
        body += held if not s.partial else []
        if any("..." not in x for x in body if x.strip()):
            out += ["", f"### {f}", *body]
    return out


def build(s: Scene, ctx: str) -> str:
    from rc64.ai.overview_packet import _scrub  # noqa: PLC0415

    st = settle(s, ctx)
    lines = [
        f"# rc64 rewrite packet ({PROMPT_VERSION})",
        "The finished program, one context at a time: write it as one person who understands the "
        "whole program would.",
        "",
        *program_lines(s),
        "",
        f"# context `{ctx}`: "
        + ("what several modules use, the data files, the bytes nobody explains"
           if ctx == SHARED else f"the module `{ctx}`"),
        "",
        *settle_lines(s, ctx, st),
        "",
        *cell_lines(s, ctx, set(st)),
        "",
        *source_lines(s, ctx),
    ]  # fmt: skip
    return _scrub("\n".join(lines) + "\n", s.ws)


__all__ = ["PROMPT_VERSION", "TASK", "addr_key", "build", "settle"]
