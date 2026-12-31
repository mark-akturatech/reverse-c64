"""The final write of a rewrite answer.

`gate` proves an answer keeps every byte before anything is written: the labels of the semantics
it makes are put into the facts in memory, the readable source is rendered into a temporary
directory and assembled. `write` then makes one locked write: the fields, the overlay that says
what stood before (`semantics/rewritten.py`), the old names in `name_history`, `status: final` on
every named subject of the context, its review items closed, the tool names it keeps as unknowns,
and the recorded second and blind namings graded again against the final names, with no call.
`status` says what is written, what moved and whose prediction to ask again.
"""

from __future__ import annotations

import copy
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from rc64 import toolchain, verify
from rc64.ai import agreement, answers, rewrite, rewrite_tables
from rc64.ai.overview import Finding
from rc64.ai.rewrite_select import Scene, settle
from rc64.ai.tiers import append_jsonl, read_jsonl, unknowns_path
from rc64.facts import Facts
from rc64.semantics import rewritten, tables
from rc64.semantics.lock import locked
from rc64.semantics.lock import write as write_semantics
from rc64.store.workspace import Workspace

BY = "rewrite"


class RewriteError(RuntimeError):
    def __init__(self, msg: str, found: list[Finding]) -> None:
        super().__init__(msg)
        self.findings = found


def program(sem: dict[str, Any]) -> dict[str, Any]:
    got = (sem.get("_program") or {}).get("rewrite")
    return got if isinstance(got, dict) else {}


def current(sem: dict[str, Any], ctx: str) -> dict[str, Any] | None:
    got = (program(sem).get("contexts") or {}).get(ctx)
    return got if isinstance(got, dict) else None


def assembled(ws: Workspace, facts: Facts) -> list[str]:
    """Faults of the readable source the facts and semantics give: none when it assembles to the
    reference bytes with no warning."""
    from rc64.gate import reference_bytes  # noqa: PLC0415
    from rc64.render import manifest, source  # noqa: PLC0415

    out = source.Renderer(facts).render(ws.input_path.name)
    with tempfile.TemporaryDirectory(prefix="rc64-rewrite-") as tmp:
        root = Path(tmp) / "source"
        manifest.write(root, out.files, manifest.source_blobs(out.binaries), out.linemap,
                       meta=root)  # fmt: skip
        b = toolchain.assemble(root / "main.asm", Path(tmp) / "out", toolchain.WORKSPACE_IGNORED)
        if not b.ok or b.prg is None:
            return [f"the assembler refuses it: {e}" for e in b.errors] or ["it did not assemble"]
        exp, act = reference_bytes(ws, b.prg.read_bytes())
    res = verify.compare(exp, act)
    if res.status is not verify.Status.PASS:
        return [f"the bytes differ: {len(res.diffs)} place(s)"]
    return [f"assembler warning: {w}" for w in b.warnings]


def gate(s: Scene, c: rewrite.Candidate) -> list[Finding]:
    try:
        facts = tables.joined(rewritten.relabel(tables.apart(s.facts), c.sem))
        bad = rewrite_tables.lost(facts, s.ws.input_path.name) or assembled(s.ws, facts)
    except (ValueError, KeyError) as exc:
        bad = [f"the source cannot be written: {type(exc).__name__}: {exc}"]
    return [Finding("byte_gate", "edits", b) for b in bad]


def regrade(s: Scene, c: rewrite.Candidate, store: answers.Store) -> list[dict[str, Any]]:
    """The second and blind namings recorded for each routine whose name or purpose changed, graded
    against the final one: those that agreed before and differ now."""
    base = s.records
    todo = {k for k, was in c.changed.items() if k[0] == "r" and {"label", "purpose"} & set(was)}
    last: dict[tuple[str, str], Any] = {}
    for r in store.records() if todo else []:
        if r.get("subject") in todo and r.get("outcome") == "accepted" \
                and str(r.get("task")).removeprefix("routine-") in ("second", "blind"):  # fmt: skip
            last[(r["subject"], r["task"])] = r["answer"]
    out = []
    for (k, task), a in sorted(last.items()):
        if not isinstance(a, dict) or not a.get("label"):
            continue
        was = agreement.compare(base.get(k) or {}, a)["level"]
        now = agreement.compare(c.sem.get(k) or {}, a)["level"]
        if now == "differ" and was != "differ":
            out.append({"subject": k, "check": task, "was": was, "now": now,
                        "question": f"the {task.removeprefix('routine-')} naming {a['label']!r} "
                        f"agreed with {(base.get(k) or {}).get('label')!r} and not with "
                        f"{(c.sem.get(k) or {}).get('label')!r}"})  # fmt: skip
    return out


def _final(s: Scene, ctx: str, c: rewrite.Candidate, checks: set[str]) -> None:
    """`status: final` and the review items closed, on every subject of the context a pass was
    asked about (in the deep rewrite: on what it changed); the fields before go into the
    overlay."""
    base = s.records
    for k in s.subjects(ctx):
        rec = c.sem.get(k)
        if not isinstance(rec, dict) or not s.shown(k) or (s.layer != BY and k not in c.changed):
            continue
        rec = dict(rec)
        why = "; ".join(c.why.get(k) or []) or "the final rewrite kept the name"
        before = c.changed.setdefault(k, {})
        if rec.get("label") and k not in checks:
            before.setdefault("status", (base.get(k) or {}).get("status"))
            rec["status"] = "final"
        if rec.get("review"):
            before["review"] = copy.deepcopy(rec["review"])
            before["review_resolved"] = copy.deepcopy(rec.get("review_resolved"))
            rec["review_resolved"] = [*(rec.get("review_resolved") or []), *(
                {**it, "resolution": why, "by": BY} for it in rec["review"])]  # fmt: skip
            del rec["review"]
        c.sem[k] = rec
        if not before:
            del c.changed[k]


def _overlay(s: Scene, c: rewrite.Candidate, key: str, at: str) -> None:
    base = s.records
    for k, was in c.changed.items():
        rec = dict(c.sem.get(k) or {})
        old = (base.get(k) or {}).get("label")
        if "label" in was and old:
            before = (base.get(k) or {}).get("name_history")
            was["name_history"] = copy.deepcopy(before)
            rec["name_history"] = [*(before or []), {"label": old, "by": s.layer, "why": "; ".join(
                c.why.get(k) or []), "at": at}]  # fmt: skip
        rec["ai"] = {**(rec.get("ai") or {}), s.layer: {"key": key, "at": at, "before": was}}
        c.sem[k] = rec


def write(s: Scene, ctx: str, answer: dict[str, Any], key: str, store: answers.Store,
          prove: bool = True) -> dict[str, Any]:  # fmt: skip
    """Write a checked answer. `prove=False` only where the caller proves the bytes itself (the
    bench replay builds and verifies after its last write)."""
    answer = rewrite.whole(answer)
    found = rewrite.check(answer, s, ctx)
    if found:
        raise RewriteError(f"{len(found)} finding(s): answer refused", found)
    return commit(s, ctx, answer, key, store, gate if prove else None)


def commit(s: Scene, ctx: str, answer: dict[str, Any], key: str, store: answers.Store,
           proof: Callable[[Scene, rewrite.Candidate], list[Finding]] | None,
           extra: dict[str, Any] | None = None) -> dict[str, Any]:  # fmt: skip
    """The one locked write of a checked answer to the scene's layer, refused where `proof` finds
    something; `extra`: more of the context's record."""
    with locked(s.ws):
        sem = s.ws.semantics()
        sem = rewritten.under(sem, s.layer)  # (what stands on this layer is due again)
        c = rewrite.candidate(s, ctx, answer, sem)
        checks = regrade(s, c, store)
        at = answers.now()
        keep = [{"kind": "unsettled_name", "label": s.name(x["subject"]), **x}
                for x in answer["keep"]]  # fmt: skip
        _final(s, ctx, c, {x["subject"] for x in checks})
        _overlay(s, c, key, at)
        prog = dict(c.sem.get("_program") or {})
        rw = dict(prog.get(s.layer) or {})
        had = (rw.get("contexts") or {}).get(ctx) or {}
        rec = {"key": key, "written": at, "prompt_version": rewrite.PROMPT_VERSION,
               "file_header": answer["file_header"], "keep": keep,
               "checks": [{"kind": "rewrite_check", **x} for x in checks],
               "changed": sorted(c.why),
               **({"tables": answer["tables"]} if answer["tables"] else {}),
               **(extra or {})}  # fmt: skip
        rw["contexts"] = {**(rw.get("contexts") or {}), ctx: rec}
        prog[s.layer] = rw
        c.sem["_program"] = prog
        if proof is not None and (bad := proof(s, c)):
            raise RewriteError("the answer does not keep the bytes", bad)
        write_semantics(s.ws, c.sem)
        if s.layer == BY:  # (the answers over it are due again: so are their terms)
            from rc64.ai.question_write import restore_terms  # noqa: PLC0415

            restore_terms(s.ws)
    if had.get("key") != key:
        for x in [*rec["keep"], *rec["checks"]]:
            append_jsonl(unknowns_path(s.ws.root), {**x, "context": ctx, "key": key, "at": at})
    return rec


# ---- what is left -------------------------------------------------------------------------------


def predictions(ws: Workspace, sem: dict[str, Any]) -> list[str]:
    """Routines whose header says something else since the rewrite: what a reader predicts from it
    has to be asked again."""
    from rc64.ai import routine_checks as rc  # noqa: PLC0415

    rows = [r for r in read_jsonl(rc.checks_path(ws.root)) if r.get("kind") == "predict"]
    asked, keys = {str(r.get("subject")) for r in rows}, {r.get("key") for r in rows}
    facts = Facts.load(ws).with_semantics(sem)
    return sorted(
        k
        for k in sem
        if k in asked
        and facts.by_id().get(k) is not None  # (else a routine no more)
        and reworded(sem, k)
        and answers.key(rc.KINDS["predict"], rc.predict_packet(facts, k), rc.CHECKS_VERSION)
        not in keys
    )


def reworded(sem: dict[str, Any], rid: str) -> bool:
    """The rewrite made the routine's header say something else."""
    from rc64.ai.routine_write import meaning  # noqa: PLC0415

    rec = sem.get(rid) or {}
    was = rewritten.base_record(rec) if rewritten.overlay(rec) else rec
    return meaning(rec) != meaning(was or {})


def counts(s: Scene) -> list[dict[str, Any]]:
    """Per context: its subjects, how many are listed and why."""
    from collections import Counter  # noqa: PLC0415

    out = []
    for ctx in s.contexts:
        st = settle(s, ctx)
        why = Counter(r for v in st.values() for r in dict.fromkeys(x for x, _ in v))
        out.append({"context": ctx, "subjects": sum(1 for k in s.subjects(ctx) if s.shown(k)),
                    "listed": len(st), "why": dict(sorted(why.items()))})  # fmt: skip
    return out
