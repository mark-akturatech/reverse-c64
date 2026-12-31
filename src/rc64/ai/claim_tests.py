"""Claim tests on VICE.

A behaviour claim or a bug in the docs carries a test: an input script, frames, watches, an
expectation and optional state overrides. rc64 runs it through the poke tests' runner (a probe
session on the `vice` backend from the program's start, the run stored in the answer store as a
tool record keyed by its request and replayed with no VICE), under its own task, so a stored
poke run keeps its key. A claim test is one run, no baseline: its expectation reads that run.

- `value`: confirmed when the cell held the value, refuted when it never did;
- `changes` / `steady`: the cell changed (in `direction`) / never did;
- `reach` / `avoid`: the address ran / never ran;
- `write`: confirmed by a change of the watched range made by one of `sites` (an exact watch,
  every writer of a frame), refuted when the run ran its frames with no such change;
- `at`: the run stops at `addr`; confirmed when the cell holds the value there, refuted when it
  holds another, unconfirmed (not exercised) when the run never reached `addr`;
- `jam`: the CPU jammed (at `addr` when given) / the run ran its frames.

A test may name the state it is about in `given` (`[{cell, value}]`): what it confirms counts only
when every one of those cells held its value at the same time (for `at`, at the stop).

A run that could not finish (no VICE, cut short by its time limit) is unconfirmed.

A test with overrides is `forced`, one without `natural`. A test that cannot fail is refused
before any run: an override that writes a byte the expectation reads, or patches the address a
`reach` or `avoid` names. No agent starts VICE and no model is called here.
"""

from __future__ import annotations

import json
from typing import Any

from rc64.ai import answers, poke_tests, pokes
from rc64.analyze.util import parse_hex
from rc64.store.workspace import Workspace

TASK = "claim-test"
PROMPT_VERSION = "claim-test/1"
PREFIX = "claim"
KINDS = ("value", "changes", "steady", "reach", "avoid", "write", "at", "jam")
CELL_KINDS = ("value", "changes", "steady", "write", "at")
ADDR_KINDS = ("reach", "avoid", "at")
NOT_EXERCISED = poke_tests.NOT_EXERCISED
NOT_RUN = poke_tests.NOT_RUN
MAX_FRAMES = 20000
CHANGES = 100  # changes of one watch told one by one


def span(text: str) -> tuple[int, int]:
    """`$C000` or `$C000-$C007` as (first, last)."""
    lo, _, hi = str(text).partition("-")
    a = parse_hex(lo.strip())
    b = parse_hex(hi.strip()) if hi.strip() else a
    return a, b


def watch_name(text: str) -> str:
    a, b = span(text)
    return f"c{a:04X}" if a == b else f"c{a:04X}_{b:04X}"


def watch_text(text: str) -> str:
    a, b = span(text)
    return f"{watch_name(text)}=${a:04X}" + (f"-${b:04X}" if b != a else "")


def overrides(test: dict[str, Any]) -> list[dict[str, str]]:
    """The test's overrides as the probe takes them (`{cell, value}` with `$` hex)."""
    out = []
    for o in test.get("overrides") or []:
        a = parse_hex(str(o["addr"]))
        out.append({"cell": f"${a:04X}", "value": f"${pokes.value_of(o['value']):02X}"})
    return out


def forced(test: dict[str, Any]) -> bool:
    return bool(test.get("overrides"))


def problems(test: Any, scripts: set[str]) -> list[str]:
    """What is wrong with a test as written (empty: it can run and can fail)."""
    if not isinstance(test, dict):
        return ["a test is an object"]
    out = []
    ex = test.get("expect")
    if not isinstance(ex, dict) or ex.get("kind") not in KINDS:
        return [f"`expect.kind` is one of {', '.join(KINDS)}"]
    k = ex["kind"]
    if test.get("script") not in scripts:
        out.append(f"script {test.get('script')!r} is not one the packet lists "
                   f"({', '.join(sorted(scripts)) or 'none'})")  # fmt: skip
    fr = test.get("frames")
    if not isinstance(fr, int) or isinstance(fr, bool) or not 1 <= fr <= MAX_FRAMES:
        out.append(f"`frames` is a whole number from 1 to {MAX_FRAMES}")
    try:
        over = overrides(test)
        if k in CELL_KINDS:
            span(ex["cell"])
        if k in ADDR_KINDS or (k == "jam" and ex.get("addr")):
            parse_hex(str(ex["addr"]))
        if k in ("value", "at"):
            pokes.value_of(ex["value"])
        sites = [parse_hex(str(s)) for s in ex.get("sites") or []]
        for g in test.get("given") or []:
            span(g["cell"])
            pokes.value_of(g["value"])
    except (KeyError, ValueError, TypeError) as exc:
        return [*out, f"a test field is missing or not hex: {exc}"]
    if k == "write" and not sites:
        out.append("a `write` test names the instructions it expects (`sites`)")
    poked = {parse_hex(o["cell"]) for o in over}
    if k in CELL_KINDS:
        a, b = span(ex["cell"])
        if b - a > 255:
            out.append(f"{ex['cell']}: a watch is at most 256 bytes")
        hit = sorted(x for x in poked if a <= x <= b)
        if hit:
            out.append(f"the test cannot fail: its overrides write ${hit[0]:04X}, which the "
                       "expectation reads")  # fmt: skip
    if k in ("reach", "avoid") and parse_hex(str(ex["addr"])) in poked:
        out.append(f"the test cannot fail: its overrides patch {ex['addr']}, the address it "
                   "expects")  # fmt: skip
    return out


def request(ws: Workspace, test: dict[str, Any]) -> dict[str, Any]:
    """The probe request of a test (the poke tests' request with exact watches and a stop)."""
    ex = test["expect"]
    cells = [str(c) for c in test.get("watch") or []]
    if ex["kind"] in CELL_KINDS:
        cells.append(str(ex["cell"]))
    cells += [str(g["cell"]) for g in test.get("given") or []]
    seen: dict[str, str] = {}
    for c in cells:
        seen.setdefault(watch_name(c), watch_text(c))
    req = {
        "program": ws.project()["sha256"],
        "base": poke_tests.base(ws),
        "overrides": overrides(test),
        "script": poke_tests.script(ws, test["script"], test["frames"]),
        "frames": test["frames"],
        "watch": [seen[k] for k in sorted(seen)],
        "backend": poke_tests.BACKEND,
    }
    if ex["kind"] == "write":
        req["exact"] = [watch_name(ex["cell"])]
        # (where each site stored: a store of the value already there changes nothing)
        req["stores"] = sorted({f"${parse_hex(str(x)):04X}" for x in ex.get("sites") or []})
    if ex["kind"] == "at":
        req["until"] = [f"pc=${parse_hex(str(ex['addr'])):04X}"]
        req["stop"] = "exact"  # (a run from before the stop was exact is another request)
    return req


def run(ws: Workspace, store: answers.Store, cid: str, test: dict[str, Any]) -> poke_tests.Run:
    """The test's run: stored, or live on VICE (replay mode raises `poke_tests.TestMiss`). A run
    the probe refuses to start is a run with an error: unconfirmed, never a crash of the rest."""
    from rc64.probe import state  # noqa: PLC0415

    req = request(ws, test)
    try:
        return poke_tests.run(ws, store, f"{PREFIX}:{cid}", req, TASK, PROMPT_VERSION, PREFIX)
    except (state.StateError, ValueError, OSError) as exc:
        return poke_tests.Run(poke_tests.session_name(cid, req, PREFIX), {}, None, "live",
                              f"the probe refused the test: {exc}")  # fmt: skip


def ahead(ws: Workspace, store: answers.Store, tests: list[tuple[str, dict[str, Any]]]) -> int:
    """`poke_tests.ahead` for tests by their claim's id."""
    jobs = [poke_tests.Job(f"{PREFIX}:{cid}", request(ws, t), TASK, PROMPT_VERSION, PREFIX)
            for cid, t in tests]  # fmt: skip
    return poke_tests.ahead(ws, store, jobs)


def req_key(ws: Workspace, test: dict[str, Any]) -> str:
    return poke_tests.req_key(request(ws, test), TASK, PROMPT_VERSION)


# ---- verdicts ---------------------------------------------------------------------------------


def _entry(run: poke_tests.Run, cell: str) -> dict[str, Any] | None:
    name = watch_name(cell)
    return next((t for t in run.variant.get("timeline", []) if t.get("watch") == name), None)


def _vals(text: str) -> list[int]:
    return [int(x.strip().lstrip("$"), 16) for x in str(text).split(",") if x.strip()]


def held(run: poke_tests.Run, cell: str) -> list[list[int]]:
    """Every value the watched range held, in order (each a list of bytes)."""
    w = _entry(run, cell)
    if w is None:
        return []
    frames = w.get("frames") or []
    if not frames:
        return [_vals(w.get("value", ""))]
    return [_vals(frames[0]["old"]), *(_vals(f["new"]) for f in frames)]


def writers(run: poke_tests.Run, cell: str) -> set[int]:
    """The instructions that changed the watched range (an exact watch names every one)."""
    out: set[int] = set()
    for f in (_entry(run, cell) or {}).get("frames") or []:
        for p in f.get("pcs") or [f.get("pc")]:
            if p:
                out.add(parse_hex(str(p)))
    return out


def stored_in(run: poke_tests.Run, cell: str) -> set[int]:
    """The named instructions whose stores (`stores` in the step) fell in the watched range."""
    a, b = span(cell)
    out = set()
    for pc, rs in (run.variant.get("stores") or {}).items():
        if any(parse_hex(r["start"]) <= b and a <= parse_hex(r["end"]) for r in rs):
            out.add(parse_hex(pc))
    return out


def _stop(run: poke_tests.Run) -> tuple[str, str]:
    st = run.variant.get("stop") or {}
    return str(st.get("reason") or ""), str(st.get("detail") or "")


def _given(test: dict[str, Any], run: poke_tests.Run) -> bool:
    """The cells of `given` held their values together: at the stop of an `at`, else in some
    frame."""
    want = [(str(g["cell"]), pokes.value_of(g["value"])) for g in test.get("given") or []]
    ent = {c: _entry(run, c) or {} for c, _v in want}
    if test["expect"]["kind"] == "at":
        return all(_vals(ent[c].get("value", ""))[:1] == [v] for c, v in want)

    def at(c: str, frame: int) -> list[int]:
        rows = ent[c].get("frames") or []
        past = [r for r in rows if r["frame"] <= frame]
        return _vals(past[-1]["new"] if past else rows[0]["old"] if rows
                     else ent[c].get("value", ""))[:1]  # fmt: skip

    frames = {0, *(r["frame"] for e in ent.values() for r in e.get("frames") or [])}
    return any(all(at(c, f) == [v] for c, v in want) for f in frames)


def empty(test: dict[str, Any], run: poke_tests.Run) -> str | None:
    """Why a confirmed test shows nothing going wrong: what it expects was so from the start of
    the run, and it does not say in which state (`given`) that is wrong."""
    ex = test["expect"]
    if test.get("given") or ex["kind"] not in ("value", "at", "steady", "avoid"):
        return None
    if ex["kind"] in ("value", "at"):
        vs = held(run, str(ex["cell"]))
        if len(vs) > 1 and vs[0][:1] != [pokes.value_of(ex["value"])]:
            return None
        if len(vs) > 1 and ex["kind"] == "at":
            return None
    return ("the run does not show the fault: what the test expects was so from the start of the "
            "run, and it names no state in which that is wrong")  # fmt: skip


def watched(run: poke_tests.Run) -> list[str]:
    """What every watch held, for a fix round's packet: each change, and of a cell that changes
    all the time the first ones and every value it ever held."""
    out = []
    for w in run.variant.get("timeline") or []:
        rows = w.get("frames") or []
        if not rows:
            out.append(f"{w['watch']} started {w.get('value')}, never changed")
            continue
        text = f"{w['watch']} started {rows[0]['old']}" + "".join(
            f"; frame {r['frame']}: {r['new']} (by {r.get('pc')})" for r in rows[:CHANGES]
        )
        if len(rows) > CHANGES:
            held = " ".join(sorted({r["new"] for r in rows}))
            text += (f"; {len(rows) - CHANGES} more changes, at the end {w.get('value')}; every "
                     f"value held: {held}")  # fmt: skip
        out.append(text)
    return out


def verdict(test: dict[str, Any], run: poke_tests.Run) -> tuple[str, str]:
    """(confirmed | refuted | unconfirmed, the reason), with the state of `given` checked."""
    v, why = _verdict(test, run)
    if v == "confirmed" and not _given(test, run):
        state = ", ".join(f"{g['cell']} = {g['value']}" for g in test["given"])
        return "unconfirmed", f"{NOT_EXERCISED}: {state} never held together in the run"
    return v, why


def _verdict(test: dict[str, Any], run: poke_tests.Run) -> tuple[str, str]:  # noqa: PLR0911, PLR0912
    """(confirmed | refuted | unconfirmed, the reason) by the table above; `forced` is said in
    the reason of a test with overrides."""
    how = " (forced: the overrides put the machine in the claimed state)" if forced(test) else ""
    if run.error:
        return "unconfirmed", f"{NOT_RUN}: {run.error}"
    ex = test["expect"]
    k, frames = ex["kind"], test["frames"]
    within = f"within {frames} frames of the `{test['script']}` input"
    reason, detail = _stop(run)
    if k == "jam":
        if reason == "jam":
            want = ex.get("addr")
            if want and f"${parse_hex(str(want)):04X}" not in detail:
                return "refuted", f"the CPU jammed {detail}, not at {want}"
            return "confirmed", f"the CPU jammed {detail}{how}"
        return "refuted", f"the CPU did not jam {within}{how}"
    if k == "at":
        addr = parse_hex(str(ex["addr"]))
        if reason != f"pc ${addr:04X}":
            return "unconfirmed", f"{NOT_EXERCISED}: the run never reached ${addr:04X} {within}"
        got = _vals((_entry(run, ex["cell"]) or {}).get("value", ""))
        v = pokes.value_of(ex["value"])
        if got[:1] == [v]:
            return "confirmed", f"{ex['cell']} held ${v:02X} when ${addr:04X} first ran{how}"
        shown = f"${got[0]:02X}" if got else "nothing"
        return "refuted", f"{ex['cell']} held {shown}, not ${v:02X}, when ${addr:04X} first ran"
    if k in ("reach", "avoid"):
        ran = poke_tests.executed(run, str(ex["addr"]))
        if (k == "reach") == ran:
            what = "ran" if ran else "never ran"
            return "confirmed", f"{ex['addr']} {what} {within}{how}"
        what = "never ran" if k == "reach" else "ran"
        return "refuted", f"{ex['addr']} {what} {within}{how}"
    cell = str(ex["cell"])
    if k == "write":
        sites = {parse_hex(str(s)) for s in ex.get("sites") or []}
        by = (writers(run, cell) | stored_in(run, cell)) & sites
        if by:
            return "confirmed", (f"{cell} was written by "
                                 f"{', '.join(f'${p:04X}' for p in sorted(by))}{how}")  # fmt: skip
        return (
            "refuted",
            f"no instruction of {', '.join(map(str, ex['sites']))} wrote {cell} {within}",
        )
    vs = held(run, cell)
    if k == "value":
        v = pokes.value_of(ex["value"])
        if any(x[:1] == [v] for x in vs):
            return "confirmed", f"{cell} held ${v:02X} {within}{how}"
        return "refuted", f"{cell} never held ${v:02X} {within}{how}"
    d = ex.get("direction") or "any"
    firsts = [x[0] for x in vs if x]
    pairs = list(zip(firsts, firsts[1:], strict=False))
    n = sum(1 for a, b in pairs if (b < a if d == "down" else b > a if d == "up" else b != a))
    if k == "changes":
        if n:
            return "confirmed", f"{cell} changed {n} time(s) ({d}) {within}{how}"
        return "refuted", f"{cell} never changed ({d}) {within}{how}"
    if n:
        return "refuted", f"{cell} changed {n} time(s) ({d}) {within}{how}"
    return "confirmed", f"{cell} never changed ({d}) {within}{how}"


def summary(run: poke_tests.Run) -> str:
    """One line on how the run ended, for a fix round's packet."""
    reason, detail = _stop(run)
    return (f"stopped: {reason or 'unknown'} {detail}".strip()
            + f"; frames run {run.variant.get('frames')}")  # fmt: skip


def result(ws: Workspace, store: answers.Store, cid: str, test: dict[str, Any],
           bug: bool = False) -> dict[str, Any]:  # fmt: skip
    """Run (or restore) the test and give its verdict record (`poke_tests.TestMiss` in replay
    mode with no stored run). A `bug`'s run must show the fault (`empty`), and its record keeps
    what the watches held."""
    r = run(ws, store, cid, test)
    v, why = verdict(test, r)
    more: dict[str, Any] = {"watched": watched(r)} if bug else {}
    if bug and test["expect"]["kind"] != "jam" and _stop(r)[0] == "jam":
        why = (f"the program crashed in the test (the CPU jammed {_stop(r)[1]}): correct what the "
               f"overrides patch; before that: {why}")  # fmt: skip
        v, more["empty"] = "unconfirmed", True
    if bug and v == "unconfirmed" and _verdict(test, r)[0] == "confirmed":
        more["empty"] = True  # (it got there, but not in the state it names)
    if bug and v == "confirmed" and (nothing := empty(test, r)):
        v, why, more["empty"] = "unconfirmed", nothing, True
    pic = poke_tests.picture_path(ws, r.session).parent.parent / "claims" / f"{cid}.png"
    shot = None
    if r.picture:
        pic.parent.mkdir(parents=True, exist_ok=True)
        pic.write_bytes(r.picture)
        shot = str(pic.relative_to(ws.root))
    return {
        "verdict": v, "reason": why, "forced": forced(test), "session": r.session,
        "probe_result": f"probe_result:{r.session}>1", "picture": shot, "source_run": r.source,
        "run": summary(r), "key": req_key(ws, test), **more,
    }  # fmt: skip


def dumps(test: dict[str, Any]) -> str:
    return json.dumps(test, sort_keys=True)
