"""The walk's use of observed execution: executed code wins, and the
loser is named.

An instruction an observed run (VICE) executed, from bytes that are the image's, is code: the
walk starts at every one of them at proven authority and marks it `observed`. A decode that
would start strictly inside such an instruction is not made; it is reported as a
`trace_conflict` open question naming the executed instruction, the run and where the dropped
decode was reached from, and the straight-line path that fell into it is demoted to `inferred`
back to the last branch or call, exactly as a path that reaches a JAM is. The executed BIT or
NOP of a skip (`.byte $2C` over a real instruction) keeps the instruction at its operand: both
are code. Two instructions that both executed over the same bytes both stay (`overlap_entry`).

What only a simulated run executed (the machine recorder, which can be wrong) is walked at
inferred authority and retracts nothing: the standing of an island promotion.

`heads` finds where execution entered code that the program's entries do not lead to: of the
executed instructions no entry reaches along the walk's own edges, the strongly connected
components nothing else executed leads into. Each gets one `exec_head` (where a transfer or an
interrupt was seen to arrive, else its lowest address), which `entries` turns into an entry:
`observed` for code an observed run executed, `inferred` for code only a simulated run did
and no observed instruction leads to. Entries that exist only because of a head are left out
of the reach, so the heads do not depend on themselves. They can still depend on what their
own routine brings (the banking its code sets decides whether a jump elsewhere reaches it): a
head that went away and comes back in a later round would do so for ever, so it then stays
for the rest of the run (`HEADS`), as a branch arm once seen feasible does.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from rc64.analyze.code.routines import tarjan
from rc64.analyze.trace_use import Ran
from rc64.analyze.util import hx, parse_hex
from rc64.store.records import Record

TRACE_SOURCES = frozenset({"trace_exec", "trace_exec_simulated"})


def seeds(walk: Any, starts: Any) -> list[int]:
    """The executed starts the walk can decode."""
    return [a for a in sorted(starts) if walk.mask[a]]


HEADS = "exec_heads"


def heads(walk: Any, ws: Any, ran: Ran, entries: list[Record], view: Any) -> Iterable[Record]:
    succ: dict[int, list[int]] = {}
    for (s, t, _kind), e in ws.edges.items():
        if t in ws.ins and not e.get("external"):
            succ.setdefault(s, []).append(t)
    own = [
        parse_hex(e.data["addr"])
        for e in entries
        if not TRACE_SOURCES.issuperset(e.data["sources"])
    ]
    reached: set[int] = set()
    _reach(own, succ, ws.ins, reached)
    # head -> "live" (found last round), "gone" (found once, not last round) or "kept"
    life: dict[int, str] = view.artifacts.setdefault(HEADS, {})
    found: set[int] = set()
    for starts, authority in ((ran.fixed, "observed"), (ran.weak, "inferred")):
        left = sorted(a for a in starts if a in ws.ins and a not in reached)
        member = set(left)
        inner = {a: [t for t in succ.get(a, ()) if t in member] for a in left}
        comps = tarjan(left, inner)
        comp_of = {a: i for i, c in enumerate(comps) for a in c}
        entered = {comp_of[t] for a in left for t in inner[a] if comp_of[t] != comp_of[a]}
        for i, c in sorted(enumerate(comps), key=lambda ic: ic[1]):
            if i in entered:
                continue
            arrived = [a for a in c if a in ran.targets]
            head = min(arrived) if arrived else c[0]
            found.add(head)
            if life.get(head) == "gone":
                life[head] = "kept"
        for head in sorted(a for a in starts if a in ws.ins):
            if head not in found and life.get(head) != "kept":
                continue
            life.setdefault(head, "live")
            by = starts[head]
            yield walk.rec(
                "exec_head",
                f"exec_head:{hx(head)}",
                authority,
                {"addr": hx(head)},
                [by[1] if isinstance(by, tuple) else by],
            )
        # what an observed run executed leads on like proven code: simulated code reached
        # from it needs no entry of its own
        _reach([a for a in starts if a in ws.ins], succ, ws.ins, reached)
    for head, state in life.items():
        if state == "live" and head not in found:
            life[head] = "gone"


def _reach(starts: list[int], succ: dict[int, list[int]], ins: Any, seen: set[int]) -> None:
    work = [a for a in starts if a in ins and a not in seen]
    seen.update(work)
    while work:
        for t in succ.get(work.pop(), ()):
            if t not in seen:
                seen.add(t)
                work.append(t)


def settle(walk: Any, ws: Any, ran: Ran, entries: list[Record], view: Any) -> Iterable[Record]:
    falls: dict[int, list[int]] = {}
    into: dict[int, list[int]] = {}
    for s, t, kind in ws.edges:
        if kind == "fallthrough":
            falls.setdefault(t, []).append(s)
        if t in ws.conflicts:
            into.setdefault(t, []).append(s)
    suspects: dict[int, set[int]] = {}
    for c in sorted(ws.conflicts):
        for p in falls.get(c, []):
            cur, seen = p, set()
            while cur not in seen:
                seen.add(cur)
                ins = ws.ins[cur]
                if cur in ran.fixed or ins.info.is_branch or ins.mnemonic == "jsr":
                    # what ran, or the choice that led here (an always-taken branch, a call
                    # that does not return): not demoted, named
                    suspects.setdefault(c, set()).add(cur)
                    break
                ws.auth[cur] = "inferred"
                before = falls.get(cur, [])
                if len(before) != 1:
                    suspects.setdefault(c, set()).add(cur)
                    break
                cur = before[0]
    for a, (n, _rid) in ran.fixed.items():
        ins = ws.ins.get(a)
        if ins is not None and ins.length == n and a not in ws.stored_at:
            ws.auth[a] = "observed"
    entry_at = {parse_hex(e.data["addr"]): e for e in entries}
    recs = view.map("trace_exec")
    for c, o in sorted(ws.conflicts.items()):
        n, rid = ran.fixed[o]
        ran_ins = walk.dec.at(o)
        srcs = sorted(set(into.get(c, [])))
        ent = entry_at.get(c)
        reached = [f"code at {hx(s)}" for s in srcs]
        if ent is not None:
            reached.append(f"the entry {ent.id} ({', '.join(ent.data['sources'])})")
        yield walk.unknown(
            "trace_conflict",
            hx(c),
            f"a decode at {hx(c)}, reached from {' and '.join(reached) or 'nothing known'}, "
            f"starts inside the instruction a run executed at {hx(o)} "
            f"({ran_ins.mnemonic}, {n} bytes): the decode is dropped",
            "nothing if the run is right: what led to the dropped decode is what to correct "
            "(an always-taken branch, a call that does not return, a wrong table entry)",
            "observed",
            supports=[rid, *(f"ins:{hx(s)}" for s in srcs), *([ent.id] if ent else [])],
            detail={
                "dropped": hx(c),
                "executed": hx(o),
                "by": rid,
                "runs": recs[rid].data["runs"],
                "from": [hx(s) for s in srcs],
                "suspects": [hx(s) for s in sorted(suspects.get(c, ()))],
            },
        )
