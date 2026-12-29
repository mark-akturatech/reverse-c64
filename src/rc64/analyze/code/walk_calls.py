"""The walk's successors of a `JSR`: the call, and where the walk goes on after it.

After a call to a routine that returns, the walk goes on at the next instruction; past its
inline arguments where the callee takes them (their size from a directive, a proposal, a
terminator scan, or a run of the callee from the call site: `call_return`); not at all where
the callee does not return or returns only above its caller (`frames`: an exit `above`); and
only on a guess where the callee's return address is not known to be the one pushed.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from rc64.analyze.code.call_returns import after_no_return
from rc64.cpu.decode import Instruction

if TYPE_CHECKING:
    from rc64.analyze.code.walk import Walk, WalkState

Succ = list[tuple[int, str, str, dict[str, Any]]]


def successors(
    w: Walk, ws: WalkState, ins: Instruction, patched: list[tuple[int, str, str]]
) -> Succ:
    a = ins.addr
    t = ins.operand or 0
    out: list[tuple[int, str, str, dict[str, Any]]] = [(t, "call", "derived", {})]
    if patched:
        out = [(pt, "call", auth, {"via": vid, "patched": True}) for pt, auth, vid in patched] + [
            (t, "call", "inferred", {"image_operand": True})
        ]
        return [*out, (ins.next, "fallthrough", "derived", {"after_call": True})]
    if a in w.call_return:
        skip, how = w.call_return[a]
        ws.inline[a] = skip
        extra = {"after_call": True, **({"skips": skip} if skip else {})}
        return [*out, ((ins.next + skip) & 0xFFFF, "fallthrough", how, extra)]
    if t in w.no_return:
        back = None
        if t not in w.told_no_return:
            back = after_no_return(w._target(a, t)[0], w._port(a), t, w.written)
        if back is None:
            ws.stops[a] = "callee does not return"
            return out
        return [*out, (ins.next, "fallthrough", *back)]
    if t in w.inline_args:
        size = w.inline_args[t]
        edge_auth = "inferred" if t in w.proposed else "derived"
        term = w.terminator.get(t, 0 if t in w.zero_term else None)
        if size is None and term is not None:
            # the callee reads through its return address until the terminator ($00
            # when detected) and returns past it: the arguments run to the first such
            # byte after this JSR (inferred)
            z = next(
                (
                    k
                    for k in range(256)
                    if w.mask[(ins.next + k) & 0xFFFF]
                    and w.img.read((ins.next + k) & 0xFFFF) == term
                ),
                None,
            )
            if z is not None:
                size, edge_auth = z + 1, "inferred"
        if size is None:
            ws.stops[a] = "callee takes inline arguments of unknown size"
            return out
        ws.inline[a] = size
        if t in w.proposed:
            ws.inline_by[a] = w.proposed[t]
        out.append(
            (
                (ins.next + size) & 0xFFFF,
                "fallthrough",
                edge_auth,
                {"after_call": True, "skips": size},
            )
        )
        return out
    kinds = w.exit_kinds.get(t)
    if kinds and not kinds & {"return", "rti", "pushed"}:
        # the callee's return address is not known to be the one this JSR pushed
        w.guessed.add(a)
        return [*out, (ins.next, "fallthrough", "inferred", {"after_call": True})]
    return [*out, (ins.next, "fallthrough", "derived", {"after_call": True})]
