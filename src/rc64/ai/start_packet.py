"""The packet of the program-start question: the path so far, as text.

Deterministic, and built from the path only. It never prints the input's name or an absolute
path: a program is judged by what it does and shows.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from rc64.ai import answers, plan, tiers
from rc64.analyze.util import hx, parse_hex
from rc64.cpu.decode import decode
from rc64.start import rule
from rc64.start.scout import LINE_WAIT
from rc64.start.search import Search

TASK = "start"
SUBJECT = "program"
AGENT = "start-finder"
PROMPT_VERSION = "start/2"
CODE_LINES = 10
FORM = {"imm": "#{}", "ind": "({})", "zpx": "{},x", "zpy": "{},y", "abx": "{},x", "aby": "{},y",
        "izx": "({},x)", "izy": "({}),y"}  # fmt: skip


def measures(s: Search) -> dict[str, int]:
    return {
        "base": 1,
        "rests": len(s.route.rests),
        "handovers": len(s.path()["handovers"]),
        "failed_proof": len(s.state["failed"]),
    }


def task(cfg: tiers.Tiers, s: Search, key: str) -> dict[str, Any]:
    """The plan row of this question: scored from the path, its ladder the packet key's."""
    total, reasons = plan.score(cfg, TASK, measures(s))
    base = cfg.for_score(total)
    events = tiers.task_events(s.ws.root, TASK, SUBJECT, key)
    lad = tiers.fold(cfg, base.name, events)
    now = cfg.by_name[lad.tier]
    return {
        "kind": TASK, "subject": SUBJECT, "agent": cfg.agent(TASK), "score": total,
        "base_tier": base.name, "reasons": reasons, **now.brief(),
        "attempts_left": 0 if lad.state != "open" else now.attempts - lad.failures,
        "state": lad.state, "attempts_made": len(lad.attempts), "events": events,
    }  # fmt: skip


def _code(raw: str, at: int) -> list[str]:
    data = bytes.fromhex(raw)
    out: list[str] = []
    a = at
    while a < at + len(data) - 2 and len(out) < CODE_LINES:
        i = decode(lambda x: data[x - at] if 0 <= x - at < len(data) else 0, a)
        n = i.operand
        arg = "" if n is None else FORM.get(i.mode, "{}").format(f"${n:0{2 * (i.length - 1)}X}")
        if i.branch_target is not None:
            arg = hx(i.branch_target)
        out.append(f"{hx(a)} {i.mnemonic} {arg}".rstrip())
        a = i.next
    return out


def _handover(h: dict[str, Any], uses: tuple[int, int] | None) -> list[str]:
    out = [
        f"{h['id']}  frame {h['frame']}: {h['from']} {h['how']} -> {h['to']}"
        + ("  (out of the ROM: BASIC's SYS)" if h["from_rom"] else ""),
        "    target: " + ("written by the stage before, in the written run "
                          if h["kind"] == "written" else "already in memory, in the run ")
        + f"{h['run'][0]}-{h['run'][1]}",
    ]  # fmt: skip
    if h["written"]:
        out.append(f"    bytes the stage before wrote: {h['written']}")
    out.append(f"    stack pointer {h['sp']}, interrupt handler {h['handler']}")
    out.append("    first code: " + " | ".join(_code(h["code"], parse_hex(h["to"]))))
    ran = h["ran"]
    out.append(f"    this stage ran {ran['instructions']} instructions in "
               + ", ".join(f"{a}-{b}" for a, b in ran["spans"][:12]))  # fmt: skip
    if uses is not None:
        out.append(f"    of the memory as it was here, the path after its last hand-over runs "
                   f"{uses[0]} instructions and reads {uses[1]} bytes")  # fmt: skip
    return out


def _rest(r: dict[str, Any], answer: dict[str, Any] | None, unused: list[str]) -> list[str]:
    why = {"input": "it waits for input", "nothing polled": "it polls no input",
           "busy": "it keeps changing", "limit": "it ran its limit of frames",
           "stopped": "the run stopped here"}[r["why"]]  # fmt: skip
    sha = r["picture_sha256"][:16]
    out = [f"{r['id']}  frame {r['frame']}: a screen; {why}",
           f"    picture {r['picture']} (sha256 {sha}), {r['mode']}"]  # fmt: skip
    if r.get("doubt"):
        # (the same words with and without VICE: the packet is the answer's key)
        out.append(f"    {r['doubt']}: the picture is VICE's, or there is none in your list")
    if r["unchanged"]:
        out.append("    the same picture as the screen before: the last answer changed nothing")
    out += ["    text on screen:"] + [f"      | {t}" for t in r["text"] or ["(none readable)"]]
    for t in r["texts_read"]:
        out.append(f"    text the code read at {t['at']} ({t['as']}): {t['text']}")
    for p in r["polls"]:
        want = f"; it compares {', '.join(p['wants'])}" if p["wants"] else ""
        out.append(f"    polls {p['what']} at {p['site']}{want}")
    if r["wants"]:
        out.append("    inputs its code tests: " + ", ".join(r["wants"]))
    if r["words"]:
        out.append("    words often used in added parts: " + ", ".join(r["words"]))
    if answer is not None:
        did = "pressed " + ", ".join(answer["keys"]) if answer["do"] == "press" else "waited"
        out.append(f"    ANSWER GIVEN: {did}. {answer.get('why') or ''}".rstrip())
        if unused:
            out.append(f"    not pressed: {', '.join(unused)}: the next stage had taken over")
    return out


def build(s: Search) -> str:
    path = s.path()
    m = s.route.m
    assert m is not None
    cands = m.handovers()
    dec = s.state["decision"] or {}
    out = [
        "PROGRAM START: where does the real program take over?", "",
        ("The disk was booted in VICE up to the end of a loading, and its machine then run on "
         "rc64's, " if s.route.fmt == "vsf" and s.legs else
         "The file was run from power-on on rc64's machine, ")
        + ("as LOAD and a typed RUN start it." if LINE_WAIT[0] <= parse_hex(path["entry"])
           <= LINE_WAIT[1] else f"from {path['entry']}."),
        "Why this is asked: " + "; ".join(dec.get("reasons") or ["-"]),
    ]  # fmt: skip
    tried = dec.get("try")
    if tried:
        out.append("A try from the first screen pressed " + ", ".join(tried["pressed"]))
    if path["files"]:
        out.append("Files loaded, in order: " + ", ".join(path["files"]))
    for leg in s.legs:
        if leg["answers"] == len(s.route.prior) and s.route.fmt == "vsf":
            out.append(f"{leg['why'][0].upper()}{leg['why'][1:]}. It was given the first "
                       f"{leg['answers']} answer(s) below, and the path goes on from the "
                       "machine at the end of that loading. A hand-over during the loading is "
                       "not listed; if the program was already running "
                       "then, its start is `loaded`.")  # fmt: skip
    out += ["", "THE PATH, in order (h: hand-overs, s: screens)", ""]
    rows: list[tuple[int, list[str]]] = []
    for h, c in zip(path["handovers"], cands, strict=True):
        uses = rule.survives(m, c.step, cands[-1])
        rows.append((h["step"], _handover(h, uses)))
    for i, r in enumerate(path["rests"]):
        rows.append(
            (
                r["step"],
                _rest(
                    r, s.answers[i] if i < len(s.answers) else None, s.route.unused.get(r["id"], [])
                ),
            )
        )
    for _step, lines in sorted(rows, key=lambda t: t[0]):
        out += [*lines, ""]
    if path["stop"]:
        st = path["stop"]
        out += [f"THE RUN STOPPED: {st['reason']} at {st['pc']} {st['detail']}".rstrip(), ""]
    for f in s.state["failed"]:
        out += [f"AN EARLIER ANSWER FAILED ITS PROOF: start {f['answer'].get('start')}: "
                f"{f['proof'].get('why')}", ""]  # fmt: skip
    out += ["THE QUESTION", "",
            f"The path stands at {path['rests'][-1]['id']}. Give the next input (press or wait), "
            "name the start, or say none."]  # fmt: skip
    return "\n".join(out) + "\n"


def path_key(s: Search) -> str:
    """The question by what never varies: the input, the answers so far and the failed proofs.

    Two VICE boots of one disk start some cycles apart, so the machines they save differ in a few
    bytes and the packets with them. On a path with such a stretch a stored answer is found by
    this key; the free checks and the proof run on it as on a new one."""
    given = [[a["do"], a.get("keys"), a.get("frames")] for a in s.answers]
    body = [
        s.state["input_sha256"],
        given,
        len(s.state["failed"]),
        s.state["final"]["start"] if s.state["final"] and s.state.get("idle") else None,
    ]
    return hashlib.sha256(json.dumps(body).encode()).hexdigest()


def stored(s: Search, store: answers.Store, key: str) -> dict[str, Any] | None:
    """The record of this question in the store, under the current mode."""
    rec = answers.lookup(store, key)
    if rec is not None or not s.legs or answers.mode() == "refresh":
        return rec
    want = path_key(s)
    same = [r for r in store.records() if r.get("task") == TASK and r.get("path_key") == want
            and r["prompt_version"] == PROMPT_VERSION and r["outcome"] == "accepted"]  # fmt: skip
    return same[-1] if same else None


def view_list(s: Search) -> list[str]:
    """The pictures to look at: the newest, and the others of the path it stands on."""
    return [str((s.dir / r["picture"]).relative_to(s.ws.root)) for r in reversed(s.route.rests)
            if not r["unchanged"] and (r.get("picture_by") or not r.get("doubt"))]  # fmt: skip
