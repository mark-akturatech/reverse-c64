"""The proof that the source can move: each distance assembled, run in step
with the original on rc64's machine with every script, and on VICE when asked for."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

from rc64 import gate
from rc64.analyze.util import hx, parse_hex
from rc64.facts import Facts
from rc64.load import roms
from rc64.relocate import evidence, move, step
from rc64.render import layout, source
from rc64.semantics import tables
from rc64.store.workspace import Workspace
from rc64.trace.inputs import Script

DISTANCES = (0x100, 0x25)  # whole pages, and one that breaks every page
NAME = "relocate.json"
WORDS = {True: "PASS", False: "FAIL", None: "NOT PROVEN"}


class ProofError(RuntimeError):
    pass


def ready(ws: Workspace, title: str, ps: list[layout.Piece]) -> None:
    """The source on disk is the one the facts render, and it passed the gate."""
    runs = ws.dir / evidence.NAME
    if runs.is_file() and runs.stat().st_mtime > ws.facts_path.stat().st_mtime:
        raise ProofError("the runs are newer than the facts: run `rc64 analyze` and `rc64 build`")
    p = ws.source_root / layout.FILE
    want = "\n".join(layout.text(title, ps)) + "\n"
    if not p.is_file() or p.read_text() != want:
        raise ProofError("the source is older than the facts: run `rc64 build` and `rc64 verify`")
    v = ws.build_dir / "verify.json"
    if not v.is_file() or json.loads(v.read_text()).get("status") != "PASS":
        raise ProofError("the source has not passed the gate: run `rc64 verify`")
    if gate.source_state(ws):
        raise ProofError("the source changed since the gate: run `rc64 verify`")


def prove(
    ws: Workspace,
    scripts: list[tuple[str, Script]],
    frames: int,
    by: tuple[int, ...] = DISTANCES,
    vice: bool = False,
    said: Callable[[str], None] = lambda _s: None,
) -> dict[str, Any]:
    facts = tables.load(ws, moves=True)
    title = ws.input_path.name
    r = source.Renderer(facts)
    ps = r.render(title).pieces
    ready(ws, title, ps)
    data, fmt = ws.input_path.read_bytes(), ws.program_format
    rom = roms.locate().images
    got = evidence.load(ws.dir / evidence.NAME)
    out: dict[str, Any] = {"program": title, "traced": got is not None, "moves": []}
    ran: set[int] = set()
    built: list[tuple[dict[str, Any], move.Move, bytes]] = []
    for n in by:
        mv = move.solve(ps, n)
        entry: dict[str, Any] = {"by": n, "bytes": move.spans(mv.moved()), "runs": [], "ok": True,
                                 "chains": [_chain(c, mv) for c in mv.chains],
                                 "over": [[hx(p.start), hx(p.end)] for p in ps
                                          if p.kind == "spare" and mv.given(p)]}  # fmt: skip
        out["moves"].append(entry)
        if mv.moved():
            prg = move.assemble(ws.source_root, title, mv, ps)
            built.append((entry, mv, move.program(data, fmt, prg, mv)))
        else:
            entry |= {"ok": None, "why": "nothing can move this far"}
    highs = {parse_hex(x.data["hi"]) for x in facts.of("pointer")}
    for s in scripts if built else []:
        one, stop = step.write_down(data, fmt, rom, s[1], frames)
        for entry, mv, other in built:
            ls = step.follow(one, stop, other, fmt, rom, s, frames, mv.to, highs)
            ran |= ls.ran
            row = {"script": ls.script, "frames": ls.frames, "steps": ls.steps, "same": ls.same,
                   "stop": stop, "carries": ls.carries, "brief": ls.brief}  # fmt: skip
            if not ls.same:
                entry["ok"] = False
                row["missed"] = _missed(r, ws, data, fmt, rom, s[1], frames, ls)
            entry["runs"].append(row)
            said(f"by ${entry['by']:X}, {ls.script}: {ls.steps} instructions, "
                 f"{'the same' if ls.same else 'DIFFERENT'}")  # fmt: skip
    for entry, mv, other in built:
        if vice and entry["ok"]:
            from rc64.relocate import on_vice  # noqa: PLC0415

            entry["vice"] = on_vice.run(data, other, fmt, rom, scripts, frames, mv, facts, said)
            entry["ok"] = _all([v["ok"] for v in entry["vice"]])
    # (None: nothing moved, or a run VICE did not finish: nothing is proven)
    out["ok"] = _all([m["ok"] for m in out["moves"] if "why" not in m])
    out["code"] = _coverage(facts, built[0][1] if built else None, ran)
    out["suspects"] = _suspects(facts, built[0][1], ran) if built else []
    out["pinned"] = [{"start": hx(p.start), "end": hx(p.end), "why": p.why, "holds": p.holds}
                     for p in ps if p.kind == "pin"]  # fmt: skip
    (ws.build_dir / NAME).write_text(json.dumps(out, indent=1) + "\n")
    return out


def _all(oks: list[bool | None]) -> bool | None:
    if False in oks:
        return False
    return None if None in oks or not oks else True


def _chain(c: move.Chain, mv: move.Move) -> dict[str, Any]:
    return {"start": hx(c.start), "end": hx(c.end), "moved": c.moved, "why": c.why,
            "shifts": sorted({mv.at[p.name] - p.start for p in c.pieces if not mv.given(p)},
                             reverse=True)}  # fmt: skip


def _missed(
    r: source.Renderer, ws: Workspace, data: bytes, fmt: str, rom: dict[str, bytes],
    script: Script, frames: int, ls: step.Lockstep,
) -> dict[str, Any]:  # fmt: skip
    d = ls.detail
    if "site" not in d:
        return {"why": "one run ended before the other"}
    show = d["what"] == step.WHAT[step.SHOW]
    cells = [] if show else step.blame(data, fmt, rom, script, frames, d["site"], d["step"])
    return {
        "site": hx(d["site"]),
        "in": r.ref(d["site"])[0],
        "what": d["what"],
        "address": hx(d["address"]),
        "wanted": hx(d["wanted"]),
        "names": r.ref(d["address"])[0],
        "made_from": [{"at": hx(a), "in": r.ref(a)[0]} for a in cells],
    }


def _coverage(facts: Facts, mv: move.Move | None, ran: set[int]) -> dict[str, Any]:
    """Instructions that moved: those a script ran, and those none did, by routine."""
    if mv is None:
        return {"moved": 0, "ran": 0, "never": {}}
    owner: dict[int, str] = {}
    for x in facts.of("routine"):
        for b in x.data["blocks"]:
            owner.setdefault(parse_hex(b), x.data["entry"])
    block = {parse_hex(a): parse_hex(b.data["start"]) for b in facts.of("block")
             for a in b.data["ins"]}  # fmt: skip
    names = facts.labels()
    n = done = 0
    never: dict[str, int] = {}
    for a, d in facts.ins().items():
        st = parse_hex(d["stored_at"]) if d.get("stored_at") else a
        if mv.to(st) == st:
            continue
        n += 1
        if a in ran or st in ran:
            done += 1
            continue
        entry = owner.get(block.get(a, -1))
        key = names.get(parse_hex(entry), entry) if entry else "code no routine holds"
        never[key] = never.get(key, 0) + 1
    return {"moved": n, "ran": done, "never": dict(sorted(never.items(), key=lambda kv: -kv[1]))}


def _suspects(facts: Facts, mv: move.Move, ran: set[int]) -> list[dict[str, str]]:
    """Immediates no script ran that go into the high half of a pointer and are the page of
    something that moves, written as numbers: perhaps addresses. Listed, not decided."""
    ins, names = facts.ins(), facts.labels()
    halves = {parse_hex(p.data["hi"]) for p in facts.of("pointer")}
    known = {r.data["at"] for r in facts.of("address_byte")}
    linked = {r.data["site"] for r in facts.of("imm_link")}
    pages = {a >> 8 for p in mv.moved() for a in range(p.start, p.end, 0x80)}
    out = []
    for a, d in sorted(ins.items()):
        st = parse_hex(d["stored_at"]) if d.get("stored_at") else a
        if d["mode"] != "imm" or d["mn"] not in ("lda", "ldx", "ldy") or a in ran:
            continue
        nxt = ins.get(a + 2)
        if nxt is None or nxt.get("op") not in halves or not str(nxt["mn"]).startswith("st"):
            continue
        if d["op"] in pages and hx(a) not in linked and hx(st + 1) not in known:
            cell = names.get(int(nxt["op"]), hx(int(nxt["op"])))
            out.append({"site": hx(a), "text": f"{d['mn']} #${int(d['op']):02X}, stored in {cell}"})
    return out


def _joined(rows: list[dict[str, str]]) -> list[dict[str, str]]:
    """Pinned pieces side by side with one reason as one line, whatever files they are in."""
    out: list[dict[str, str]] = []
    for p in rows:
        if out and out[-1]["end"] == p["start"] and out[-1]["why"] == p["why"]:
            out[-1] = {**out[-1], "end": p["end"], "holds": out[-1]["holds"] or p["holds"]}
        else:
            out.append(p)
    return out


def _cause(x: dict[str, Any], script: str) -> str:
    moved = f", which moved to {x['wanted']}"
    if x["what"] == step.WHAT[step.SHOW]:
        if x["wanted"] == x["address"]:
            return ", with other bytes than the original there or in what goes with it"
        return f"{moved}; run `rc64 relocate find` with the script {script}, so that it stays"
    cells = ", ".join(f"{c['in']} ({c['at']})" for c in x["made_from"])
    return f"{moved}; the address was made from {cells or 'bytes no run traced'}"


def report(got: dict[str, Any]) -> list[str]:
    out = []
    if not got["traced"]:
        out.append("no `rc64 relocate find` run: addresses only from the static analysis")
    for m in got["moves"]:
        page = "whole pages" if m["by"] % 0x100 == 0 else "breaking pages"
        out.append(
            f"by ${m['by']:X} ({page}): {m['bytes']} bytes moved: "
            f"{WORDS[m['ok']]}{' - ' + m['why'] if m.get('why') else ''}"
        )
        for s, e in m["over"]:
            out.append(f"  over {s}-{e}: bytes nothing explains and no run touched")
        for r in m["runs"]:
            what = "in step" if r["same"] else "LEFT the original"
            out.append(f"  {r['script']}: {r['steps']} instructions, {r['frames']} frames, {what}"
                       + (f" ({r['carries']} page carries at another moment)"
                          if r["carries"] else "")
                       + (f" ({r['brief']} frames showed other leftovers for a moment)"
                          if r["same"] and r["brief"] else ""))  # fmt: skip
            if (x := r.get("missed")) and "site" in x:
                out.append(f"    {x['in']} ({x['site']}) {x['what']} {x['address']} ({x['names']})"
                           f"{_cause(x, r['script'])}")  # fmt: skip
        for v in m.get("vice", []):
            out.append(f"  VICE, {v['script']}: {v['said']}")
    for c in got["moves"][0]["chains"] if got["moves"] else []:
        if c["why"] and c["why"] != move.ONLY_FREE:
            out.append(f"stays: {c['start']}-{c['end']}: {c['why']}")
    for p in _joined(got["pinned"]):
        out.append(f"cannot move: {p['start']}-{p['end']}"
                   f"{' ' + p['holds'] if p['holds'] else ''}: {p['why']}")  # fmt: skip
    for x in got.get("suspects", []):
        out.append(f"perhaps an address, never run: {x['site']} {x['text']}")
    c = got["code"]
    out.append(f"instructions moved: {c['moved']}, run by a script {c['ran']}, never run (not "
               f"proven) {c['moved'] - c['ran']}")  # fmt: skip
    if c["never"]:
        top = list(c["never"].items())
        out.append("  never run: " + ", ".join(f"{k} {n}" for k, n in top[:12])
                   + (f" and {len(top) - 12} more" if len(top) > 12 else ""))  # fmt: skip
    return out


def path(ws: Workspace) -> Path:
    return ws.build_dir / NAME


def verdict(got: dict[str, Any]) -> str:
    """The last line: a move is proven as far as the scripts went, and no further."""
    c, word = got["code"], WORDS[got["ok"]]
    if not got["ok"] or c["moved"] == c["ran"]:
        return word
    return (
        f"{word} for what the scripts ran, NOT PROVEN for {c['moved'] - c['ran']} of "
        f"{c['moved']} moved instructions"
    )
