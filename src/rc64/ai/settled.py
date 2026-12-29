"""Names the whole-program pass has settled.

The architect sees every name of the program at once and puts each routine in a module; from then
on a routine's name is settled. A routine asked again later keeps it unless the re-ask rests on
something new: its own facts moved, a callee's meaning changed, a caller found its draft wrong, or
it was re-queued about the name itself. The analyst's other name is reported, never lost silently.
"""

from __future__ import annotations

import re
from typing import Any

from rc64.ai import answers, carry, routine_queue
from rc64.store.workspace import Workspace

AGAIN = carry.AGAIN + ":"


def label(sem: dict[str, Any], rid: str) -> str | None:
    """The settled name of `rid`, None before the whole-program pass."""
    rec = sem.get(rid) or {}
    arch = (sem.get("_program") or {}).get("architecture")
    if not isinstance(arch, dict) or not rec.get("module") or not rec.get("label"):
        return None
    return str(rec["label"])


def about_name(ws: Workspace, rid: str, name: str) -> bool:
    """A re-queue by hand that speaks of the name itself."""
    asks = [str(r["why"]) for r in routine_queue.requeues_for(ws.root, rid)]
    return any(re.search(rf"\b{re.escape(name)}\b", w) for w in asks)


def packet_lines(ws: Workspace, sem: dict[str, Any], rid: str) -> list[str]:
    """For the file the agent reads (never the key): the name that stands."""
    name = label(sem, rid)
    if name is None or about_name(ws, rid, name):
        return []
    return ["## this routine's name is settled",
            f"The whole-program pass settled `{name}`. Give it as `label` again unless the facts "
            "contradict it; if they do, say which in `evidence`.", ""]  # fmt: skip


def kept(ws: Workspace, sem: dict[str, Any], rid: str, answer: dict[str, Any],
         packet: str) -> str | None:  # fmt: skip
    """The settled name when `answer` gives another one and nothing new was behind the re-ask
    (the reasons the triage recorded for `packet`, the keyed text the answer was asked on); None
    when the answer's own name is written."""
    name = label(sem, rid)
    if name is None or answer["label"] == name or about_name(ws, rid, name):
        return None
    try:
        store = answers.Store(answers.store_path(ws.root))
        rec = answers.lookup(store, answers.key(carry.REASK["routine"], packet, carry.VERSION))
    except (OSError, answers.AnswerError):
        return None
    reasons = [str(x) for x in ((rec or {}).get("answer") or {}).get("reasons") or []]
    return name if reasons and all(x.startswith(AGAIN) for x in reasons) else None
