"""`rc64 run --check`: where a sandbox run disagrees with the analysis.

A disagreement is an instruction run that the walk has no `ins` record for, an indirect jump
to a target outside the site's `vector_value` set, an infeasible branch arm taken, or, for a run
that returned, a register or cell outside what the routine's `summary` allows (`preserves`,
`sets` and `transforms` are evaluated against the concrete entry value; `clobbers` and `copies`
accept anything).
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

from rc64.analyze.util import hx, parse_hex
from rc64.store.records import Record

if TYPE_CHECKING:
    from rc64.trace.sandbox import Records, Run, Sandbox


def _summary(view: Records, routine: int) -> Record | None:
    rid = f"summary:{hx(routine)}"
    return next((s for s in view.of("summary") if s.id == rid), None)


def summary_cells(view: Records, routine: int) -> list[int]:
    s = _summary(view, routine)
    return [] if s is None else sorted(parse_hex(c) for c in s.data["cells"])


def allows(text: str, before: int, after: int) -> bool:
    """A summary's text for one cell or register allows this entry and exit value."""
    from rc64.trace.sandbox import parse_value  # noqa: PLC0415

    if text == "preserves":
        return before == after
    if text.startswith("sets "):
        kind, v = parse_value(text[5:])
        if kind == "const":
            return bool(after == v)
        if kind == "set":
            return after in v
        if kind == "tnum":
            return bool((after & ~v[1] & 0xFF) == v[0])
        return True
    if text.startswith("transforms"):
        x, unknown = before, 0
        for op, arg in re.findall(r"(and|or|bits) \$([0-9A-F]{2})", text):
            n = int(arg, 16)
            if op == "and":
                x &= n
            elif op == "or":
                x |= n
            else:
                unknown = n
        m = re.search(r" ([+-])(\d+)", text)
        if m:
            x = (x + int(m.group(2)) * (1 if m.group(1) == "+" else -1)) & 0xFF
        return (after & ~unknown & 0xFF) == (x & ~unknown & 0xFF)
    return True  # clobbers, copies


def _stack_writes(view: Records, routine: int) -> str:
    """The open question that makes this routine's summary a guess: a stack-page store in it
    or in a routine it calls (empty when there is none)."""
    routines = {r.data["entry"]: r for r in view.of("routine")}
    seen: set[str] = set()
    work = [hx(routine)]
    spans: list[tuple[int, int]] = []
    while work:
        e = work.pop()
        if e in seen or e not in routines:
            continue
        seen.add(e)
        d = routines[e].data
        spans += [(parse_hex(lo), parse_hex(hi)) for lo, hi in d["ranges"]]
        work += d["calls"] + d["tail_calls"]
    for u in view.of("unknown.state_propagation"):
        if u.data["kind"] == "stack_write":
            a = parse_hex(u.data["where"])
            if any(lo <= a < hi for lo, hi in spans):
                return f"{u.data['where']} writes the stack page ({u.id})"
    return ""


def _leaves_by_rts(view: Records, name: str) -> bool:
    """The routine's `RTS` goes elsewhere than after its call (`routine.exits`: a pushed target
    or its caller's caller): the sandbox's "returned" is that `RTS`, not a return."""
    r = next((x for x in view.of("routine") if x.id == name), None)
    exits = (r.data.get("exits") or ()) if r is not None else ()
    kinds = {x["kind"] for x in exits if x.get("via") != "kernal"}
    return bool(kinds) and kinds <= {"pushed", "above"}


def _run(view: Records, run: Run) -> list[dict[str, Any]]:
    got = _run_summary(view, run)
    why = _stack_writes(view, run.routine) if got else ""
    return [{**d, "open": why} for d in got] if why else got


def _run_summary(view: Records, run: Run) -> list[dict[str, Any]]:
    s = _summary(view, run.routine)
    if s is None or run.exit != "returned":
        return []
    name = f"r:{hx(run.routine)}"
    if not s.data["returns"] and not _leaves_by_rts(view, name):
        return [{"kind": "summary", "routine": name, "what": "returns", "summary": "never returns"}]
    out: list[dict[str, Any]] = []
    for reg, text in sorted(s.data["regs"].items()):
        if not allows(text, run.before[reg], run.after[reg]):
            out.append(
                {
                    "kind": "summary",
                    "routine": name,
                    "what": reg,
                    "before": f"${run.before[reg]:02X}",
                    "value": f"${run.after[reg]:02X}",
                    "summary": text,
                }
            )
    for cell, text in sorted(s.data["cells"].items()):
        c = parse_hex(cell)
        if c in run.cells_in and not allows(text, run.cells_in[c], run.cells_out[c]):
            out.append(
                {
                    "kind": "summary",
                    "routine": name,
                    "what": cell,
                    "before": f"${run.cells_in[c]:02X}",
                    "value": f"${run.cells_out[c]:02X}",
                    "summary": text,
                }
            )
    return out


def _open_exit(view: Records, box: Sandbox, via: int, targets: dict[int, set[int]]) -> str:
    """Why the analysis already says it does not know where the instruction at `via` goes
    (empty when it claims to know)."""
    ins = box.decoded(via)
    if ins is None:
        return ""
    if ins.mnemonic == "jmp" and ins.mode == "ind" and via not in targets:
        return "an indirect jump the analysis has no targets for"
    if ins.mnemonic in ("rts", "rti"):
        return "a return to an address the code pushed"
    for v in view.of("branch_value"):
        if parse_hex(v.data["site"]) == via and v.data.get("unknown"):
            return "a branch whose patched offset is not known"
    return ""


def disagreements(view: Records, box: Sandbox) -> list[dict[str, Any]]:
    """Every disagreement. One with `open` is something the analysis already records as not
    known (an open indirect jump, an inferred table bound, a rejected table entry): the run
    adds evidence there, it does not contradict a derived fact."""
    targets: dict[int, set[int]] = {}
    weakest: dict[int, bool] = {}  # site -> every vector_value there is inferred
    for v in view.of("vector_value"):
        if v.data.get("site") and v.data["cell"] != "stack":
            site = parse_hex(v.data["site"])
            targets.setdefault(site, set()).add(parse_hex(v.data["target"]))
            weakest[site] = weakest.get(site, True) and v.authority == "inferred"
    rejected = {
        (parse_hex(c.data["cell"]), parse_hex(c.data["target"]))
        for c in view.of("vector_contradiction")
    }
    # a packed input: what the decruncher writes and runs is the program, which no pass has seen
    packed = bool(view.of("packed_input"))
    out: list[dict[str, Any]] = []
    for a, n in sorted(box.unwalked.items()):
        d: dict[str, Any] = {"kind": "unwalked", "addr": hx(a), "count": n}
        via = box.via.get(a, 0)
        why = _open_exit(view, box, via, targets)
        if packed and a in box.m.log.written:
            why = "code the run wrote itself, in a packed input (packed_input: unpack it first)"
        taken = [k for k, got in box.indirect.items() if k[0] == via and got[1]]
        if taken:
            why = "an indirect jump through a cell the run had to assume"
        elif any(k[0] == via and (k[1], k[2]) in rejected for k in box.indirect):
            why = "a table entry the analysis rejected (vector_contradiction)"
        elif weakest.get(via) and any(k[0] == via for k in box.indirect):
            why = "an indirect jump whose targets are inferred"
        if why:
            d["open"] = f"reached from {hx(via)}: {why}"
        out.append(d)
    for (site, cell, t), (_n, assumed) in sorted(box.indirect.items()):
        if site not in targets or t in targets[site] or assumed:
            continue  # an assumed vector cell says nothing about the real target
        d = {
            "kind": "indirect_target",
            "site": hx(site),
            "cell": hx(cell),
            "target": hx(t),
            "known": [hx(x) for x in sorted(targets[site])],
        }
        if (cell, t) in rejected:
            d["open"] = "the analysis rejected this table entry (vector_contradiction)"
        elif weakest.get(site):
            d["open"] = "the site's targets are inferred (a table bound that is a guess)"
        out.append(d)
    for i in view.of("infeasible"):
        key = (parse_hex(i.data["site"]), i.data["arm"])
        if box.taken.get(key):
            out.append({"kind": "infeasible_taken", "site": i.data["site"], "arm": i.data["arm"]})
    for r in box.runs:
        out += _run(view, r)
    return out


def describe(d: dict[str, Any]) -> str:
    text = _plain(d)
    return f"{text} (open: {d['open']})" if d.get("open") else text


def _plain(d: dict[str, Any]) -> str:
    k = d["kind"]
    if k == "unwalked":
        return f"{d['addr']} ran {d['count']} times and has no ins record (not walked)"
    if k == "indirect_target":
        return (
            f"{d['site']} jumped through {d['cell']} to {d['target']}, not in its vector_value "
            f"set ({', '.join(d['known'])})"
        )
    if k == "infeasible_taken":
        return f"the {d['arm']} arm at {d['site']} ran, and the analysis calls it infeasible"
    if d["what"] == "returns":
        return f"{d['routine']} returned, and its summary says it never returns"
    return (
        f"{d['routine']}: {d['what']} is {d['value']} on return (entered with {d['before']}), "
        f"outside its summary ({d['summary']})"
    )


def text(report: dict[str, Any]) -> list[str]:
    """The run report as lines for the terminal."""
    out = ["seeding:"]
    for c in report["seeding"]:
        src = f"{c['abstract']} -> " if c["abstract"] else ""
        out.append(f"  {c['what']}: {src}{c['value']} ({c['reason']})")
    if not report["seeding"]:
        out.append("  every seeded value is a constant of the context")
    ex = report["exit"]
    out.append(f"exit: {ex['reason']} at {ex['pc']} after {ex['steps']} steps")
    if "hottest_block" in ex:
        out.append(f"  most-run block: {ex['hottest_block']} ({ex['hottest_count']} times)")
    if len(report["runs"]) > 1:
        for i, r in enumerate(report["runs"], 1):
            out.append(f"  run {i}: {r['routine']} {r['exit']} at {r['pc']} ({r['steps']} steps)")
    regs = report["registers"]
    out.append("registers: " + " ".join(f"{k}={v}" for k, v in regs.items()))
    out.append(f"memory changed: {len(report['memory'])} bytes")
    for d in report["memory"][:32]:
        out.append(f"  {d['addr']}: {d['before']} -> {d['after']}  by {', '.join(d['sites'])}")
    if len(report["memory"]) > 32:
        out.append(f"  ... {len(report['memory']) - 32} more (--json lists them all)")
    out.append("reads:")
    for r in report["reads"]:
        mark = "  (assumed: the register does not read back)" if r["assumed"] else ""
        out.append(f"  {r['start']}-{r['end']}{mark}")
    out.append(
        "path: "
        + " ".join(
            b["block"] + (f"x{b['count']}" if b["count"] > 1 else "") for b in report["path"]
        )
        + (" ..." if report.get("path_truncated") else "")
    )
    for i in report["indirect"]:
        out.append(f"indirect: {i['site']} through {i['cell']} to {i['target']} ({i['count']}x)")
    if report["unwalked"]:
        out.append("instructions not walked: " + ", ".join(report["unwalked"]))
    if "check" in report:
        if not report["check"]:
            out.append("check: agrees")
        for d in report["check"]:
            out.append("check: " + describe(d))
    return out
