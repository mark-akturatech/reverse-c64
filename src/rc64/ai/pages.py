"""The pages the AI passes wrote, drawn again from their records.

A page written before the program was named shows the tools' names; its record has not changed,
only what the subjects are called. `redraw` writes every page whose record exists with today's
names, an id in backquotes (`r:$0919`) as the name it has now, and one spelling. No model calls.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

from rc64.analyze.util import parse_hex
from rc64.facts import Facts
from rc64.semantics.shown import names_of, shown
from rc64.store.workspace import Workspace
from rc64.style import wording

ID = re.compile(r"\b[rvduc]:\$[0-9A-F]{4}\b(?!:)")


def named(sem: dict[str, Any], text: str) -> str:
    """`text` with each id of a named subject as its name (in backquotes)."""

    def sub(m: re.Match[str]) -> str:
        return str((sem.get(m.group(0)) or {}).get("label") or m.group(0))

    return ID.sub(sub, text)


EARLY = re.compile(r"^Draft,? version .*$", re.MULTILINE)
EARLIER = ("An early reading of the program, kept as it was made: where it differs from "
           "[WORKINGS.md](WORKINGS.md) and the source, those are right.")  # fmt: skip


def early(md: str, sem: dict[str, Any]) -> str:
    """A working paper's page once the finished docs are written: it says what it is."""
    docs = ((sem.get("_program") or {}).get("rewrite") or {}).get("contexts") or {}
    if "docs" not in docs:
        return md
    return EARLY.sub(EARLIER, md, count=1) if EARLY.search(md) else f"{md.rstrip()}\n\n{EARLIER}\n"


def architecture(facts: Facts, rec: dict[str, Any]) -> dict[str, Any]:
    """The architecture with each module described as its source file is."""
    from rc64.render.output import module_heads  # noqa: PLC0415

    heads = module_heads(facts, lambda t: t)
    mods = []
    for m in rec.get("modules") or []:
        title, purpose = heads.get(str(m["name"]), ("", ""))
        mods.append({**m, "title": title or m["title"], "purpose": purpose or m["purpose"]})
    return {**rec, "modules": mods}


def cut(facts: Facts, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The cut-content items that still stand: no code other code runs into, and nothing the final
    rewrite has said the use of."""
    from rc64.render.comments import entered  # noqa: PLC0415
    from rc64.semantics.rewritten import overlay  # noqa: PLC0415

    out = []
    for i in items:
        s, e = parse_hex(i["start"]), parse_hex(i["end"]) + 1
        k = i.get("object") or f"c:{i['start']}"
        rec = facts.semantics.get(k) or {}
        if i["kind"] == "unreached_code" and entered(facts, s, e):
            continue
        used = overlay(rec) and "unused" not in str(rec.get("label"))
        if i["kind"] == "never_read" and used:
            continue
        out.append({**i, "label": rec.get("label") or i.get("label")})
    return out


def redraw(ws: Workspace, facts: Facts) -> list[Path]:
    from rc64.ai import (  # noqa: PLC0415
        architect,
        brief,
        data_cut,
        docs_packet,
        docs_static,
        docs_write,
        overview_write,
        pokes_write,
        review,
    )

    now = shown(facts)
    prog = now.get("_program") or {}
    names = names_of(facts)
    drafts: list[tuple[str, Path, Callable[[Any], str]]] = [
        ("overview", overview_write.overview_path(ws),
         lambda rec: early(overview_write.overview_md(rec), now)),
        ("brief", brief.brief_path(ws), lambda rec: early(brief.brief_md(rec), now)),
        ("architecture", ws.root / "docs" / "ARCHITECTURE.md",
         lambda rec: early(architect.architecture_md(architecture(facts, rec), now), now)),
        ("pokes", pokes_write.doc_path(ws), pokes_write.pokes_md),
        ("cut_content", data_cut.doc_path(ws),
         lambda rec: data_cut.markdown(cut(facts, rec["items"]))),
    ]  # fmt: skip
    out = []
    for key, p, md in drafts:
        rec = prog.get(key)
        if not isinstance(rec, dict) or not p.is_file():
            continue
        text = wording.page(named(now, names.text(md(rec))))
        p.write_text(text, encoding="utf-8")
        out.append(p)
    if (ws.root / "docs" / "REVIEW.md").is_file():
        out.append(review.docs(ws, facts.semantics))
    docs = [d for d in docs_packet.DOCS if docs_write.current(facts.semantics, d) is not None]
    if docs:
        out += docs_static.write(ws, facts)
        out += [w for d in docs if (w := docs_write.render(ws, facts, d)) is not None]
    return out
