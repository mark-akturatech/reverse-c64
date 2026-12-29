"""`rc64 show routine`: one routine with its banner (signature, callers, callees, the entry
state per calling context, what a call does, the chip registers it writes, decoded) and its
instructions as the renderer would print them.

When the workspace has recorded runs (`rc64 trace`), values name their source: an entry value
a run also saw is marked `derived, observed` (a VICE run) or `derived, simulated` (only the
machine recorder), one the run contradicts says so, and where the analysis has no value the
run's values are shown as `seen in a run`. Each instruction is marked with its authority,
whether a run executed it, the values seen where the state has none and any contradiction.
Without a run the output is as before."""

from __future__ import annotations

from typing import Any

from rc64 import coverage, earlier, show_havoc, show_packet
from rc64.analyze.trace_use import seen_value
from rc64.analyze.util import hx, parse_hex
from rc64.cpu.decode import decode
from rc64.facts import Facts
from rc64.render.source import Renderer
from rc64.semantics import tables
from rc64.store.workspace import Workspace

CHUNK = 120


def _name(labels: dict[int, str], a: str) -> str:
    return labels.get(parse_hex(a), a)


def routine(
    ws: Workspace, addr: int, part: int | str | None = None, facts: Facts | None = None
) -> str:
    """The listing and context packet of one routine (`facts`: already loaded, e.g. with the
    semantics left out for an AI packet). `part`: one chunk of `CHUNK` instructions, `"all"`
    for every instruction with a header per chunk (AI packets: nothing left out), or None for
    the first chunk and a note naming the others."""
    facts = facts if facts is not None else tables.load(ws)
    rid = f"r:{hx(addr)}"
    recs = {r.id: r for r in facts.of("routine")}
    if rid not in recs:
        raise KeyError(
            f"no routine {rid}; routines: "
            + ", ".join(sorted(recs)[:12])
            + (" ..." if len(recs) > 12 else "")
        )
    r = recs[rid]
    d = r.data
    labels = facts.labels()
    callers = sorted(
        {
            c
            for c, rr in recs.items()
            if d["entry"] in rr.data["calls"] or d["entry"] in rr.data["tail_calls"]
        }
    )
    lines = [
        f"; {_name(labels, d['entry'])}  {rid}  [{r.authority}]  kind {d['kind']}",
        f";   ranges {', '.join(f'{s}-{e}' for s, e in d['ranges'])}"
        + (f"  shared tails {', '.join(d['shared'])}" if d["shared"] else ""),
        f";   inputs {','.join(d['inputs']) or '-'}  outputs {','.join(d['outputs']) or '-'}"
        f"  stack min {d['stack_min']}"
        + ("  NO RETURN" if d["no_return"] else "")
        + ("  INLINE ARGS" if d["inline_args"] else ""),
        f";   calls {', '.join(_name(labels, c) for c in d['calls']) or '-'}"
        + (
            f"  tail calls {', '.join(_name(labels, c) for c in d['tail_calls'])}"
            if d["tail_calls"]
            else ""
        ),
        f";   called from {', '.join(callers) or '(entry)'}",
    ]
    tr = _Runs(ws, facts)
    entry = parse_hex(d["entry"])
    if tr.on:
        lines.append(tr.reached(entry))
    states = [s for s in facts.of("entry_state") if s.data.get("routine") == rid]
    lines += _banners([s.data for s in states], labels, tr.at_entry(entry))
    for s in facts.of("summary"):
        if s.data.get("routine") == rid:
            lines += show_havoc.summary_lines(facts, s.data, labels)
    lines += _registers_written(facts, d)
    blocks = {b.data["start"]: b for b in facts.of("block")}
    addrs = [parse_hex(a) for b in d["blocks"] for a in blocks[b].data["ins"]]
    addrs.sort()
    lines += earlier.routine_lines(facts, rid, set(addrs))
    heads: dict[int, str] = {}
    if part == "all":
        nparts = (len(addrs) + CHUNK - 1) // CHUNK
        if nparts > 1:
            heads = {addrs[i * CHUNK]: f";   --- part {i + 1} of {nparts} (instructions "
                     f"{i * CHUNK + 1}-{min((i + 1) * CHUNK, len(addrs))} of {len(addrs)})"
                     for i in range(nparts)}  # fmt: skip
    elif part is not None:
        p = int(part)
        addrs = addrs[p * CHUNK : (p + 1) * CHUNK]
    elif len(addrs) > CHUNK:
        lines.append(
            f";   {len(addrs)} instructions; showing the first {CHUNK} (part 0); the rest: "
            f"--part 1..{(len(addrs) - 1) // CHUNK}, or --part all"
        )
        addrs = addrs[:CHUNK]
    rnd = Renderer(facts, packet=True)  # (the text the packets were keyed on)
    for n in facts.of("note"):  # `bound` is shown here only, never rendered
        if n.data["class"] == "bound":
            at = parse_hex(n.data["site"])
            rnd.comments[at] = "; ".join(x for x in (rnd.comments.get(at), n.data["text"]) if x)
    for a in addrs:
        if a in heads:
            lines.append(heads[a])
        if a in labels:
            lines.append(f"{labels[a]}:")
        ins = decode(facts.image.read, a)
        raw = " ".join(f"{b:02X}" for b in ins.raw)
        txt = rnd.text(ins) or f".byte {','.join(f'${b:02X}' for b in ins.raw)}"
        note = rnd.comments.get(a, "")
        line = f"  {a:04X}  {raw:8}  {txt:28}" + (f"// {note}" if note else "")
        if tr.on:
            line = (f"{line.rstrip()}  " if note else line) + tr.mark(a)
        lines.append(line.rstrip())
    lines += show_packet.packet(ws, facts, rid, callers)
    return "\n".join(lines)


NAMES = (("a", "A"), ("x", "X"), ("y", "Y"), ("port", "$0001"))


class _Runs:
    """What the recorded runs say about one routine's addresses (`on` is False without any)."""

    def __init__(self, ws: Workspace, facts: Facts) -> None:
        self.executed = coverage.executed(facts)
        self.on = bool(self.executed) or bool(coverage.saved_runs(ws))
        if not self.on:
            return
        # instruction -> ({register: [(values, evidence)]}, the record's evidence, its runs):
        # an observed record's own values first, then what only simulated runs saw beyond them
        self.values: dict[int, tuple[dict[str, list[tuple[Any, str]]], str, list[str]]] = {}
        for r in facts.of("trace_value"):
            ev = "observed" if r.data.get("evidence") == "observed" else "simulated"
            names = list(r.data.get("runs", []))
            for key, kind in (("ins", ev), ("ins_simulated", "simulated")):
                for a, regs in r.data.get(key, {}).items():
                    got = self.values.setdefault(parse_hex(a), ({}, ev, names))[0]
                    for reg, obs in regs.items():
                        got.setdefault(reg, []).append((obs, kind))
        self.contra: dict[int, dict[str, str]] = {}
        for u in facts.records:
            if u.type.startswith("unknown.") and u.data.get("kind") == "contradiction":
                det = u.data.get("detail") or {}
                if "instruction" in det:
                    at = self.contra.setdefault(parse_hex(det["instruction"]), {})
                    at[str(det["name"])] = str(det["observed"])
        self.seen: dict[int, list[tuple[dict[str, str], str]]] = {}
        for r in facts.of("state"):
            for field in ("seen", "seen_simulated"):
                if field in r.data:
                    ev = "observed" if r.data[field]["authority"] == "observed" else "simulated"
                    got_at = self.seen.setdefault(parse_hex(r.data["addr"]), [])
                    got_at.append((r.data[field]["values"], ev))
        self.auth = {a: str(x["authority"]) for a, x in facts.ins().items()}

    def reached(self, entry: int) -> str:
        if entry not in self.values and entry not in self.executed:
            return ";   --- runs: no run reached this routine's entry"
        _regs, ev, names = self.values.get(entry, ({}, self.executed.get(entry, "?"), []))
        return f";   --- runs: entry executed ({ev}" + (f": {', '.join(names)})" if names else ")")

    def at_entry(
        self, entry: int
    ) -> tuple[dict[str, list[tuple[Any, str]]], dict[str, str]] | None:
        if not self.on or entry not in self.values:
            return None
        return self.values[entry][0], self.contra.get(entry, {})

    def mark(self, a: int) -> str:
        ran = self.executed.get(a)
        parts = [self.auth.get(a, "?"), f"ran {ran}" if ran else "not run"]
        text = "[" + ", ".join(parts) + "]"
        for seen, ev in self.seen.get(a, []):
            what = "seen" if len(self.seen[a]) == 1 else f"seen ({ev})"
            text += f" {what} " + " ".join(f"{k}={v}" for k, v in sorted(seen.items()))
        for name, saw in sorted(self.contra.get(a, {}).items()):
            text += f" contradiction {name}: a run saw {saw}"
        return text


def _ctx_text(ctx: list[str], labels: dict[int, str]) -> str:
    """'$0812<$0830' -> 'called at sub_0800+$12 ($0812) <- from $0830'."""
    if not ctx:
        return "program entry or interrupt"
    parts = []
    for c in ctx:
        chain = c.split("<")
        parts.append(" <- ".join(chain))
    return "; ".join(parts)


def _a(word: str) -> str:
    return ("an " if word[0] in "aeiou" else "a ") + word


_Ran = tuple[dict[str, list[tuple[Any, str]]], dict[str, str]]


def _tags(state: dict[str, str], ran: _Ran | None) -> tuple[dict[str, str], dict[str, str]]:
    """(name -> the mark after a derived value, name -> the values a run saw where the state
    has none) at a routine's entry. Each mark names the kind of run: `observed` (VICE) or
    `simulated` (only the machine recorder)."""
    tags: dict[str, str] = {}
    seen: dict[str, str] = {}
    if ran is None:
        return tags, seen
    regs, contra = ran
    for key, name in NAMES:
        got = regs.get(key)
        if not got:
            continue
        ev = got[0][1]
        if name in contra:
            tags[name] = f" (derived; a run saw {contra[name]}: contradiction)"
        elif name in state:
            tags[name] = (
                f" (derived, {ev}"
                + "".join(f"; {_a(e)} run also saw {seen_value(o)}" for o, e in got[1:])
                + ")"
            )
        else:
            seen[name] = (
                "? (" + "; ".join(f"seen in {_a(e)} run: {seen_value(o)}" for o, e in got) + ")"
            )
    return tags, seen


def _banners(states: list[dict[str, Any]], labels: dict[int, str], ran: _Ran | None) -> list[str]:
    """One banner per context; with two or more, the cells equal in every context print once
    first and each context then prints only the cells that differ."""
    if len(states) < 2:
        return [
            line
            for s in states
            for line in _banner(s.get("context", []), s.get("state", {}), labels, ran)
        ]
    first = states[0].get("state", {})
    same = {
        k
        for k, v in first.items()
        if k.startswith("$")
        and k != "$0001"
        and all(s.get("state", {}).get(k) == v for s in states[1:])
    }
    out = [f";   --- entry state, every context ({len(states)})"]
    cells = [f"{k}={first[k]}" for k in sorted(same)]
    for i in range(0, len(cells), 6):
        out.append(f";     {' '.join(cells[i : i + 6])}")
    for s in states:
        out += _banner(s.get("context", []), s.get("state", {}), labels, ran, same)
    return out


def _banner(
    ctx: list[str],
    state: dict[str, str],
    labels: dict[int, str],
    ran: _Ran | None = None,
    skip: set[str] | frozenset[str] = frozenset(),
) -> list[str]:
    tags, seen = _tags(state, ran)
    regs = [
        f"{k}={state[k]}{tags.get(k, '')}" if k in state else f"{k}={seen[k]}"
        for k in ("A", "X", "Y", "SP")
        if k in state or k in seen
    ]
    flags = "".join(
        f"{k}{state[k]}" for k in ("N", "V", "D", "I", "Z", "C") if k in state and state[k] != "0/1"
    )
    cells = [f"{k}={v}" for k, v in sorted(state.items()) if k.startswith("$") and k not in skip]
    out = [f";   --- entry state, context [{_ctx_text(ctx, labels)}]"]
    out.append(f";     regs {' '.join(regs) or 'unknown'}  flags {flags or 'unknown'}")
    port = state.get("$0001")
    if port:
        out.append(f";     banking $01={port}{tags.get('$0001', '')}")
    elif "$0001" in seen:
        out.append(f";     banking $01={seen['$0001']}")
    for i in range(0, len(cells), 6):
        out.append(f";     {' '.join(cells[i : i + 6])}")
    return out


def _registers_written(facts: Facts, d: dict[str, Any]) -> list[str]:
    """The chip registers the routine's own instructions write, decoded (`reg_write`)."""
    blocks = {b.data["start"]: b for b in facts.of("block")}
    mine = {a for b in d["blocks"] if b in blocks for a in blocks[b].data["ins"]}
    rows = sorted(
        {w.id: w for w in facts.of("reg_write") if w.data["site"] in mine}.values(),
        key=lambda w: (parse_hex(str(w.data["reg"]).split("-")[0]), parse_hex(w.data["site"])),
    )
    if not rows:
        return []
    out = [";   --- registers written"]
    for w in rows:
        out.append(f";     {w.data['reg']} at {w.data['site']}  {w.data['text']}  [{w.authority}]")
    return out
