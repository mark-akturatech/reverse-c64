"""Where an IRQ can be taken in code a handler shares with mainline.

A routine a handler calls and mainline calls too is run once, from the join of its calling
contexts, so its states mix the handler's run (I set) with mainline's. Those states are where
the handler's next entry is joined from (`irq_entry`), and the handler's run carries what the
handler's last entry held: an unknown one early round leaves there keeps itself for good.

The state an IRQ can be taken in leaves the handler's runs out. Callers first, a routine that
is entered only by its calls and has a context with I known set, or one with I unknown from a
routine run this way, runs once more: without the contexts with I set, and with the state of
the caller's own run without the handler for a context with I unknown (a context with I known
clear had no handler's run in it). Any other way in keeps the joined run: wider,
never wrong.
"""

from __future__ import annotations

from functools import reduce
from typing import Any

from rc64.analyze.state.contexts import i_set
from rc64.analyze.state.inflow import add_known, guess_into_proven
from rc64.analyze.state.summaries import RunOut
from rc64.cpu.state import AState


def _mixed(st: AState) -> bool:
    """I is not known: the state may join a handler's run (I set) with mainline's (I clear). A
    known clear I had no handler's run in it (or one that cleared I, which can be interrupted)."""
    return not st.flags["i"].is_const


def _only_called(p: Any, e: int) -> bool:
    if p.routines[e].data["kind"] in ("program", "handler") or p.jump_in.get(e):
        return False
    sites = p.call_sites.get(e, set())
    return not (sites - p.reached_sites.get(e, set())) and not p.foreign_in.get(e)


def open_states(
    p: Any,
    sccs: list[list[int]],
    contexts: dict[int, dict[tuple[int, ...], AState]],
    outs: dict[int, RunOut],
) -> dict[int, AState | None]:
    """Instruction -> the state an IRQ can be taken in there, where it differs from the
    oracle's (None: only a handler's run reaches it)."""
    calls: dict[int, AState | None] = {}  # call site -> its state in its routine's open run
    runs: dict[int, dict[int, AState]] = {}
    for comp in reversed(sccs):
        for e in comp:
            mine = contexts.get(e)
            if not mine or e not in outs:
                continue
            if not any(i_set(c) or (_mixed(c) and k and k[0] in calls) for k, c in mine.items()):
                continue
            if not _only_called(p, e):
                continue
            # (as `inflow.entry_state`: what a guess's call brings is added last, `add_known`)
            given: list[AState] = []
            guesses: list[AState] = []
            for k, c in mine.items():
                s = None if i_set(c) else calls.get(k[0], c) if k and _mixed(c) else c
                if s is not None:
                    (guesses if k and p._guess(k[0], e) else given).append(s)
            got: RunOut | None = None
            if given or guesses:
                st = reduce(lambda x, y: x.join(y, p.env), given or guesses).copy()
                for g in guesses if given else ():
                    st = add_known(st, g, p.env)
                st.stack = ()
                got = p._run(e, p._port_clamp(st), p.env)
            runs[e] = got.pre if got is not None else {}
            for site in outs[e].calls:
                calls[site] = got.calls.get(site) if got is not None else None
    if not runs:
        return {}
    split = set().union(*(outs[e].pre.keys() for e in runs))
    found: dict[int, list[AState]] = {a: [] for a in split}
    guessed: dict[int, list[AState]] = {}  # (a guess's run: added as the oracle adds it)
    for e, out in outs.items():
        pre = runs.get(e)
        for a in out.pre.keys() & split:
            s = out.pre[a] if pre is None else pre.get(a)
            if s is None or i_set(s):
                continue
            if guess_into_proven(p.inferred_ins, e, a):
                guessed.setdefault(a, []).append(s)
            else:
                found[a].append(s)
    out_: dict[int, AState | None] = {}
    for a, sts in found.items():
        gs = guessed.get(a, [])
        if not sts and not gs:
            out_[a] = None
            continue
        st = reduce(lambda x, y: x.join(y, p.env), sts or gs)
        for g in gs if sts else gs[1:]:
            st = add_known(st, g, p.env) if sts else st.join(g, p.env)
        out_[a] = st
    return out_
