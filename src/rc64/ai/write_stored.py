"""Every carried or stored unit written in one process, with no model.

A rename by the architect, a new draft or a refreshed fact moves the packets of units whose
answers still stand. Writing those answers again needs no judgement: per unit, today's packet
either has an accepted answer in the store (`hit`) or the triage carries the earlier one
(`carry`). `run` does both through the passes' own `write` commands, routines callees first, then
the variable groups, the data groups and the architecture, round after round until a round writes
nothing. A unit that needs a question or a re-ask is left as it is and named: it is a session's
work. The same answer for the same packet is never written twice in one run, so two units that
move each other end the run instead of turning in circles.

A routine with no draft in this workspace (answers replayed from a store) is written only when the
store also answers its second naming, blind naming and prediction: nothing asks for them once the
routine is done. The checks of a routine that has a draft are not graded again: its answer did not
change, and a second grade would open items the architect has settled.
"""

from __future__ import annotations

import argparse
import contextlib
import io
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from rc64.store.workspace import Workspace

PASSES = ("routines", "variables", "data")
CHECKS = ("second", "blind", "predict")


@dataclass
class Result:
    written: dict[str, list[str]] = field(default_factory=lambda: {p: [] for p in PASSES})
    asks: dict[str, list[tuple[str, str]]] = field(default_factory=lambda: {p: [] for p in PASSES})
    refused: list[tuple[str, str]] = field(default_factory=list)
    circular: list[str] = field(default_factory=list)
    architecture: bool = False
    rounds: int = 0

    def total(self) -> int:
        return sum(len(v) for v in self.written.values()) + int(self.architecture)

    def lines(self) -> list[str]:
        n = ", ".join(f"{len(set(v))} {p}" for p, v in self.written.items() if v)
        if self.architecture:
            n += (", " if n else "") + "the architecture"
        out = [f"written from the store, no model call: {n or 'nothing'} ({self.rounds} round(s))"]
        for p, rows in self.asks.items():
            if rows:
                out.append(f"{p} a session must ask: {len(rows)}: "
                           + " ".join(f"{u}({why})" for u, why in rows))  # fmt: skip
        out += [f"refused by today's checks: {u}: {why}" for u, why in self.refused]
        if self.circular:
            out.append("move each other, left as they are: " + " ".join(self.circular))
        return out


def _args(ws: Workspace, unit: str, run: str | None, **kw: Any) -> argparse.Namespace:
    return argparse.Namespace(workspace=str(ws.root), routine=unit, group=unit, store=None,
                              tiers=None, answer=None, verdict=None, run=run, json=False,
                              as_recorded=False, **kw)  # fmt: skip


def _module(what: str) -> Any:
    from rc64 import cli_data, cli_routines, cli_variables  # noqa: PLC0415

    return {"routines": cli_routines, "variables": cli_variables, "data": cli_data}[what]


def _quiet(fn: Callable[[argparse.Namespace], int], ns: argparse.Namespace) -> tuple[int, str]:
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        code = fn(ns)
    text = [x for x in out.getvalue().splitlines() if x.strip()]
    return code, (text[0] if text else "")


def decide(c: dict[str, Any], what: str) -> str:
    """`hit` or `carry` (the store now answers today's packet), else what a session must do:
    `question`, `reask` or `first`. A question or a re-ask changes nothing here."""
    from rc64 import cli_routines, cli_triage  # noqa: PLC0415
    from rc64.ai import answers, carry  # noqa: PLC0415

    rec = answers.lookup(c["store"], c["key"])
    if rec is not None:
        if rec["outcome"] != "accepted":
            return "reask"
        if what == "routines" and (
            cli_routines._stale_done(c, [{"outcome": "accepted", "tier": "trivial"}])
            or cli_routines._disputed(c)
        ):
            return "reask"
        return "hit"
    if answers.mode() == "replay":
        return "first"
    sp = cli_triage._spec(c)
    got = carry.assess(c["ws"].root, c["store"], sp["task"], sp["subject"], sp["text"], c["key"],
                       sp["check"], sp["pv"])  # fmt: skip
    if got is None:
        return "first"
    o = carry.outcome(c["store"], sp["task"], sp["subject"], got)
    if o["do"] != "carry":
        return "question" if o["do"] == "ask" else "reask"
    cli_triage._carry(c, sp, got, o.get("question_key"))
    return "carry"


def _checks_stored(c: dict[str, Any]) -> bool:
    """Whether the store answers every check of a routine about to get its first draft."""
    from rc64.ai import answers, routine_checks  # noqa: PLC0415
    from rc64.cli_checks import _packet  # noqa: PLC0415

    rid, sem = c["rid"], c["facts"].semantics
    a = (answers.lookup(c["store"], c["key"]) or {}).get("answer") or {}
    draft = {**(sem.get(rid) or {}), **{k: a.get(k) for k in ("label", "purpose", "header")}}
    for k in ("comments", "blocks"):
        draft[k] = {x["at"]: x["text"] for x in a.get(k) or []}
    after = {**c, "facts": c["facts"].with_semantics({**sem, rid: draft})}
    for kind in CHECKS:  # (the prediction reads the names and comments the write puts there)
        try:
            _text, keytext = _packet(after if kind == "predict" else c, kind)
        except KeyError:
            return False
        key = answers.key(routine_checks.KINDS[kind], keytext, routine_checks.CHECKS_VERSION)
        rec = answers.lookup(c["store"], key)
        if rec is None or rec["outcome"] != "accepted":
            return False
    return True


def candidates(ws: Workspace, what: str, exclude: set[str]) -> list[tuple[str, bool]]:
    """(unit, has a draft) of every unit whose written answer is not today's packet's, in the
    pass's order."""
    from rc64.ai import answers, routine_packet, routine_queue  # noqa: PLC0415
    from rc64.semantics import rewritten  # noqa: PLC0415

    facts = rewritten.load(ws)
    if what != "routines":
        return [(r["group"], True) for r in _module(what).queue_rows(ws, facts)
                if not r["written"] and r["group"] not in exclude]  # fmt: skip
    out = []
    for r in routine_queue.state(facts, facts.semantics, ws.root):
        rid = r["subject"]
        ai = (facts.semantics.get(rid) or {}).get("ai") or {}
        if rid in exclude or ai.get("partial"):
            continue
        if not ai.get("key"):
            out.append((rid, False))
            continue
        full = routine_packet.build(ws, facts, rid)
        key = answers.key(routine_packet.TASK, routine_packet.key_text(facts, rid, full),
                          routine_packet.PROMPT_VERSION)  # fmt: skip
        if key != ai["key"] or r["requeued"]:
            out.append((rid, True))
    return out


def _ready(ws: Workspace, c: dict[str, Any]) -> bool:
    from rc64.ai import routine_queue  # noqa: PLC0415

    rows = routine_queue.state(c["facts"], c["facts"].semantics, ws.root)
    return next(bool(r["ready"]) for r in rows if r["subject"] == c["rid"])


def one_pass(ws: Workspace, what: str, res: Result, seen: set[tuple[str, str]],
             run: str | None, exclude: set[str], say: Callable[[str], None]) -> int:  # fmt: skip
    """One round over `what`; the units written."""
    from rc64 import cli_checks  # noqa: PLC0415

    m = _module(what)
    asks: list[tuple[str, str]] = []
    n = 0
    for unit, drafted in candidates(ws, what, exclude):
        c = m._context(_args(ws, unit, run))
        if not drafted and not _ready(ws, c):
            asks.append((unit, "after its callees"))
            continue
        do = decide(c, what)
        if do not in ("hit", "carry"):
            asks.append((unit, do))
            continue
        if not drafted and not _checks_stored(c):
            asks.append((unit, "its checks"))
            continue
        if (unit, c["key"]) in seen:
            if unit not in res.circular and unit not in {u for u, _ in res.refused}:
                res.circular.append(unit)
            continue
        seen.add((unit, c["key"]))
        if not drafted:
            _quiet(cli_checks.cmd_check, _check_args(ws, unit, "second", run))
        code, line = _quiet(m.cmd_write, _args(ws, unit, run))
        if code != 0:
            res.refused.append((unit, line))
            continue
        if "unchanged" in line:  # (re-queued, and the store has only the answer it stands on)
            asks.append((unit, "reask"))
            continue
        if not drafted:
            for kind in ("blind", "predict"):
                _quiet(cli_checks.cmd_check, _check_args(ws, unit, kind, run))
        n += 1
        res.written[what].append(unit)
        say(f"  {do:5} {line}")
    res.asks[what] = asks
    return n


def _check_args(ws: Workspace, rid: str, kind: str, run: str | None) -> argparse.Namespace:
    return _args(ws, rid, run, check=kind, record=True, agent=None, tokens=None, at_tier=None)


def _architecture(ws: Workspace, seen: set[tuple[str, str]], run: str | None) -> bool:
    """Write the architecture again when its packet moved and its answer still stands."""
    from rc64 import cli_architect  # noqa: PLC0415
    from rc64.ai import answers, architect, reconcile  # noqa: PLC0415
    from rc64.cli_program_triage import moved  # noqa: PLC0415

    cur = architect.current(ws.semantics())
    if cur is None or reconcile.items(ws, ws.semantics()):
        return False  # (a first architecture, or items only the architect settles)
    c = cli_architect._context(_args(ws, "program", run))
    if cur.get("answer_key") == c["key"] or ("program", c["key"]) in seen:
        return False
    rec = answers.lookup(c["store"], c["key"]) or moved("architect", c)[0]
    if rec is None or rec["outcome"] != "accepted":
        return False
    seen.add(("program", c["key"]))
    return _quiet(cli_architect.cmd_write, _args(ws, "program", run))[0] == 0


def run(ws: Workspace, passes: tuple[str, ...] = PASSES, architecture: bool = False,
        exclude: set[str] | None = None, run_id: str | None = None,
        say: Callable[[str], None] = print) -> Result:  # fmt: skip
    """Write everything that needs no model, to the fixpoint."""
    res = Result()
    seen: set[tuple[str, str]] = set()
    while True:
        res.rounds += 1
        n = sum(one_pass(ws, p, res, seen, run_id, exclude or set(), say) for p in passes)
        if n == 0 and architecture and not any(res.asks.values()):
            wrote = _architecture(ws, seen, run_id)
            res.architecture = res.architecture or wrote
            n += int(wrote)
        if n == 0:
            return res
