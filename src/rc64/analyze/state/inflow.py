"""Where a routine's entry state comes from: its call sites, the jumps and fall-throughs into
its entry, and the jumps into its middle; and what a guess may add to it.

Code walked at inferred authority is a guess (an address-table target, an island, code that is
there only if RAM is mapped where a ROM may be). Its states are computed like any other. Where a
guess hands its state to an instruction proven code reaches (a call, a jump, a fall-through, a
shared tail), the state adds the values it knows and nothing else: a register, flag or cell the
guess has no value for is taken to be as the proven paths have it (`add_known`). So junk decoded
from data, which knows next to nothing, cannot erase what proven code proves, and a guess that
is real code still shows the values it passes (a handler address in A and X).

Stated limit: the states of proven code hold for every proven path, and for a guess as far as
the guess's own values go; they say nothing of what a right guess holds in a cell it has no
value for. A guess that is right shows up as proven code once something proven reaches it.
"""

from __future__ import annotations

from typing import Any

from rc64.analyze.base import StoreView
from rc64.analyze.util import parse_hex
from rc64.cpu import domain_abstract as d
from rc64.cpu.state import AState, Env


def guess_into_proven(inferred: set[int], src: int, dst: int) -> bool:
    """`src` hands its state to `dst`, and only `src` is a guess."""
    return src in inferred and dst not in inferred


def build(p: Any, view: StoreView, routines: dict[int, Any]) -> None:
    """Set the pass's `call_sites`, `jump_in`, `fall_in`, `jump_srcs`, `members` and
    `foreign_in` from the walk's edges and the routines."""
    edges = [
        (parse_hex(e.data["src"]), parse_hex(e.data["dst"]), e.data["kind"])
        for e in view.of("edge")
        if not e.data.get("external") or e.data["kind"] in ("indirect_jump", "rts_dispatch")
    ]
    p.call_sites = {}
    # a dispatch target's entry state is the state at the indirect jumps that reach it
    p.jump_in = {}
    for src, dst, kind in edges:
        if kind == "call":
            p.call_sites.setdefault(dst, set()).add(src)
        elif kind in ("indirect_jump", "rts_dispatch"):
            p.jump_in.setdefault(dst, set()).add(src)
    # a tail call (`JMP` to another routine's entry, or running off the end into one) hands
    # the routine its state too; a fall-through's state is the one after the last instruction
    p.fall_in = {}
    for t in view.of("tail_call"):
        src, dst = parse_hex(t.data["src"]), parse_hex(t.data["to"])
        p.jump_in.setdefault(dst, set()).add(src)
        if t.data.get("via") == "fallthrough":
            p.fall_in.setdefault(dst, set()).add(src)
    p.jump_srcs = {a for srcs in p.jump_in.values() for a in srcs}
    p.members = {}
    blocks = {b.data["start"]: b for b in view.of("block")}
    for e, r in routines.items():
        m: set[int] = set()
        for b in r.data["blocks"] + r.data["shared"]:
            if b in blocks:
                m.update(parse_hex(a) for a in blocks[b].data["ins"])
        p.members[e] = m
    # Jumps and branches into the middle of another routine (a restart path doing
    # `JMP main_loop`): the state they carry enters that routine at the target. The routine
    # that owns an address is the one whose own blocks hold it.
    owner: dict[int, int] = {}
    for e, r in routines.items():
        for b in r.data["blocks"]:
            if b in blocks:
                for a in blocks[b].data["ins"]:
                    owner.setdefault(parse_hex(a), e)
    p.foreign_in = {}  # routine -> [(target, src)]
    for src, dst, kind in edges:
        if kind not in ("jump", "branch", "fallthrough"):
            continue
        so, do = owner.get(src), owner.get(dst)
        if so is None or do is None or so == do or dst == do:
            continue  # inside one routine, or a tail call to an entry (handled as a call)
        if src in p.members.get(do, set()):
            continue  # shared code: the source runs inside the target routine too
        p.foreign_in.setdefault(do, []).append((dst, src))
        p.jump_srcs.add(src)


def add_known(st: AState, guess: AState, env: Env) -> AState:
    """`st` joined with what `guess` knows: `guess` is taken to differ from `st` only in the
    registers, flags and cells it has a value for (`st` itself when it knows nothing new)."""
    regs = [r for r in ("a", "x", "y", "sp") if not getattr(guess, r).is_top]
    flags = {f: v for f, v in guess.flags.items() if not v.is_top and v is not st.flags[f]}
    get = st.mem.get
    cells = {c: v for c, v in guess.mem.items() if get(c) is not v and not v.is_top}
    if not cells and not flags and all(getattr(guess, r) is getattr(st, r) for r in regs):
        return st
    g = st.copy()
    for r in regs:
        setattr(g, r, getattr(guess, r))
    g.flags.update(flags)
    g.mem.update(cells)
    return st.join(g, env)


def start_state(p: Any) -> AState:
    """The machine at the program's first instruction (`Start.at`): the seed, the registers
    and flags the boot or the snapshot left there, the start values of written zero-page
    cells. A program entry there starts with it; a snapshot's PC inside another routine's flow
    joins it there."""
    st: AState = p._base.copy()
    for r, v in p.start.regs.items():
        if r in ("a", "x", "y", "sp"):
            setattr(st, r, d.const(v))
        else:
            st.flags[r] = d.const(v, 1)
    for c, v in p.start_cells.items():
        st.mem.setdefault(c, d.const(v))
    return st


def entry_state(p: Any, e: int, contexts: dict[int, dict[tuple[int, ...], AState]]) -> Any:
    """Routine `e`'s entry state and whether its calling contexts are all that enters it."""
    kind = p.routines[e].data["kind"]
    if p._tr is not None:
        p._tr[("kind", e)] = kind
        p._tr[("call_sites", e)] = frozenset(p.call_sites.get(e, set()))
        p._tr[("jump_in", e)] = frozenset(p.jump_in.get(e, set()))
        p._tr[("fall_in", e)] = frozenset(p.fall_in.get(e, set()))
    st: AState | None
    if kind == "program":
        start = getattr(p, "start", None)
        # (untraced: the sweep's head holds the start)
        st = start_state(p) if start is not None and start.at == e else p._base.copy()
    elif kind == "handler":
        st = p._handler_entry(e)
    else:
        st = None
    guesses: list[AState] = []  # what guesses hand a proven entry: added last (`add_known`)
    for key, cs in contexts.get(e, {}).items():
        if key and p._guess(key[0], e):
            guesses.append(cs)
        else:
            st = cs.copy() if st is None else st.join(cs, p.env)
    sites = {s for s in p.call_sites.get(e, set()) if not p._guess(s, e)}
    unreached = sites - p.reached_sites.get(e, set())
    only_called = st is not None and kind not in ("program", "handler")
    only_called &= not p.jump_in.get(e) and not unreached
    if unreached:
        # A walked call site no propagated path reached (code after an unresolved
        # transfer, or not yet settled): its state is unknown, so the entry is too.
        # Joining only the reached callers would prune what the others need.
        unk = p._unknown_state()
        st = unk if st is None else st.join(unk, p.env)
    # every jump into the entry, whatever the routine's kind: indirect jumps, RTS
    # dispatch, and tail calls (a JMP, or a fall-through out of the routine before it)
    falls = p.fall_in.get(e, set())
    jumps = sorted(p.jump_in.get(e, ()))
    guessed = bool(guesses) or any([p._guess(site, e) for site in jumps])
    pending = False
    for site in jumps:
        # this sweep's state at the jump when its routine already ran, else the
        # previous round's (the jumping routine may come later in the order)
        js = p.jump_state(site)
        if js is not None and site in falls:
            js = p._after_last(site, e, js)
            if js is None:
                continue  # no path through the last instruction reaches the entry
        if p._guess(site, e):
            if js is not None:
                guesses.append(js)
        elif js is None and guessed:
            pending = True  # (a proven jump no run has reached yet: see below)
        else:
            js = js.copy() if js is not None else p._unknown_state()
            st = js if st is None else st.join(js, p.env)
    if st is None and guesses:
        # Nothing proven brings a state and guesses do: theirs is all there is, and a proven
        # jump no run has reached waits for it (a loop only a guess enters would otherwise
        # start from an unknown state and keep it for good).
        st = guesses[0].copy()
        for g in guesses[1:]:
            st = st.join(g, p.env)
    else:
        if st is None or pending:
            unk = p._unknown_state()  # reached only through an unresolved transfer
            st = unk if st is None else st.join(unk, p.env)
        for g in guesses:
            st = add_known(st, g, p.env)
    st.stack = ()
    return st, only_called
