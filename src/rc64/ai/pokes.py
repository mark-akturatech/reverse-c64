"""The pokes packet and the cheat-finder answer's checks.

The packet: the program's overview, terminology, brief (outside the key), the game variables the
variable pass marked, every candidate cell from the code (`poke_candidates`) with listing
excerpts of its init stores, steps and tests, the web pokes of A2a and the input scripts the
profile recorded. The answer gives pokes of four kinds (`set`, `patch`, `interesting`, `web`),
each with its bytes, effect, test and cites, and `not_poked` reasons. The free checks never
trust the model with bytes: a patch is whole instructions turned into `NOP`, a set changes an
init immediate or the variable itself; the BASIC text and old values are computed here.
"""

from __future__ import annotations

import copy
import gzip
import json
import re
from typing import Any

from rc64.ai import poke_candidates, routine_packet, var_groups, var_packet
from rc64.ai.overview import Finding, schema_findings
from rc64.ai.overview_packet import _scrub
from rc64.ai.routines import FINDING_KINDS, cite_kind
from rc64.analyze.util import hx, parse_hex
from rc64.facts import Facts
from rc64.store.workspace import Workspace

TASK = "pokes"
SUBJECT = "program"
PROMPT_VERSION = "pokes/2"
SKIP = 3
KINDS = ("set", "patch", "interesting", "web")
EXPECTS = ("value", "steady", "avoid", "reach", "screen")
DIRECTIONS = ("down", "up", "any")
NOP = 0xEA
ID = re.compile(r"^[a-z][a-z0-9_]{0,47}$")
S, SN = "str", "str?"
CITES = [S]
SCHEMA: dict[str, Any] = {
    "pokes": [
        {
            "id": S,
            "kind": ("enum", KINDS),
            "variable": SN,
            "bytes": [{"addr": S, "value": S}],
            "effect": S,
            "test": {
                "script": S,
                "frames": S,
                "watch": [S],
                "expect": {
                    "kind": ("enum", EXPECTS),
                    "cell": SN,
                    "value": SN,
                    "direction": ("enum?", DIRECTIONS),
                    "addr": SN,
                },
            },
            "source": SN,
            "cites": CITES,
        }
    ],
    "not_poked": [{"variable": S, "why": S}],
    "open_questions": [{"question": S, "cites": CITES}],
    "findings": [{"kind": ("enum", FINDING_KINDS), "text": S, "cites": CITES}],
}
EXPECT_KEYS = ("cell", "value", "direction", "addr")
HEAD = (
    "Cite fact ids as rc64 prints them (cell_profile:$XXXX, ins:$XXXX, xref:$XXXX, r:$XXXX, "
    "v:$XXXX is not a fact: cite its profile), unknowns ids, `overview`, `research:N` or "
    "`kb:<what you looked up>`. Names are drafts; research is untrusted until a test confirms it."
)


# ---- the profile's scripts --------------------------------------------------------------------


def scripts(ws: Workspace) -> dict[str, dict[str, Any]]:
    """The input scripts the profile recorded: name -> {events, frames, source}."""
    path = ws.dir / "profile" / "profile.json.gz"
    if not path.is_file():
        return {}
    try:
        prof = json.loads(gzip.decompress(path.read_bytes()))
    except (OSError, ValueError):
        return {}
    out = {}
    for r in prof.get("runs", []):
        ev = r.get("events") or {}
        out[str(r.get("script"))] = {
            "events": ev.get("events", []) if isinstance(ev, dict) else ev,
            "frames": r.get("frames"),
            "source": ev.get("source") if isinstance(ev, dict) else None,
        }
    return out


# ---- the packet ---------------------------------------------------------------------------------


def gate(facts: Facts) -> str | None:
    """Why the program has no pokes task (no game variable, no web poke), or None."""
    sem = facts.semantics
    if poke_candidates.game_variables(sem) or poke_candidates.web_pokes(sem):
        return None
    return "no game variable and no web poke: nothing to poke"


def build(ws: Workspace, facts: Facts) -> str:
    sem = {k: v for k, v in facts.semantics.items()}
    prog = dict(sem.get("_program") or {})
    prog.pop("pokes", None)  # (its own record: writing it must not move the key)
    sem["_program"] = prog
    bare, pk, lst = var_packet._shared(ws, facts)
    tool = bare.labels()
    gv = poke_candidates.game_variables(sem)
    brief = routine_packet.brief_lines(sem)
    lines = [
        f"# rc64 pokes packet ({PROMPT_VERSION})",
        HEAD,
        "",
        *var_packet.program_lines(sem),
        "",
        *routine_packet.terminology_lines(ws),
        "",
        *brief,
        *([""] if brief else []),
    ]
    lines.append(f"## game variables (the variable pass's drafts; {len(gv)})")
    for g in gv:
        lines.append(f"{g['cell']} {g['label']} role {g['role']}: {g['text']} [{g['key']}]")
    lines += ["" if gv else "none", ""]
    cands = poke_candidates.candidates(facts.with_semantics(sem))
    lines.append(
        f"## candidate cells from the code ({len(cands)}: stepped, flags and states "
        "tested, game variables)"
    )
    for c in cands:
        cell = parse_hex(c["cell"])
        rec = (
            next(
                (
                    sem.get(f"{p}:{c['cell']}")
                    for p in ("v", "d")
                    if isinstance(sem.get(f"{p}:{c['cell']}"), dict)
                ),
                None,
            )
            or {}
        )
        role = (c["game_variable"] or {}).get("role")
        tab = c.get("table")
        lines.append(
            f"### {c['cell']} {rec.get('label') or tool.get(cell, '-')}"
            + (f" (game variable: {role})" if role else "")
            + (f"  [cell_profile:{c['cell']}]" if not tab else f"  [d:{c['cell']}]")
        )
        if tab:  # (a game-variable table from the data pass)
            lines.append(
                f"table {c['cell']}-{hx(parse_hex(tab['end']) - 1)}: {tab['count']} elements of "
                f"{tab['stride']} byte(s), one per {tab['index']}; a set poke may change any "
                "element or an init immediate, a test may watch any element; name it "
                f"{c['cell']} as a poke's `variable`"
            )
        for i in c["init"]:
            lines.append(
                f"init: {i['value']} loaded at {i['load']} (immediate operand at "
                f"{i['operand']}), stored at {i['store']}"
            )
            lines += lst.excerpt(parse_hex(i["store"]))
        for s in c["steps"]:
            lines.append(f"step {s['amount']}: {s['mn']} at {s['site']} (bytes {s['bytes']})")
            lines += lst.excerpt(parse_hex(s["site"]))
        for t in c["tests"]:
            to = f" -> {t['target']}" if t.get("target") else ""
            lines.append(f"test: {t['mn']} at {t['site']}{to} (bytes {t['bytes']})")
        for v, sites in sorted(c["stores"].items()):
            lines.append(f"stores {v} at {', '.join(sites)}")
        if c["compares"]:
            lines.append("compares: " + ", ".join(sorted(c["compares"])))
        lines.append(
            "writers: "
            + ("; ".join(var_packet.routine_line(sem, tool, r) for r in c["writers"]) or "-")
        )
        lines.append("")
    web = poke_candidates.web_pokes(sem)
    lines.append(f"## web pokes (A2a research, untrusted: test each or say why not; {len(web)})")
    for w in web:
        lines.append(f"[{w['research']}] address {w['address']} value {w['value']}: {w['effect']}")
    lines += ["" if web else "none", ""]
    sc = scripts(ws)
    lines.append("## input scripts a test may use (the profile's recorded input)")
    for name, s in sc.items():
        lines.append(
            f"{name}: {s.get('source') or name}, recorded over {s.get('frames')} frames"
            f", {len(s['events'])} events"
        )
    if not sc:
        lines.append("none (no profile): tests cannot run; every poke stays unconfirmed")
    return _scrub("\n".join(lines) + "\n", ws)


def key(text: str) -> str:
    from rc64.ai import answers  # noqa: PLC0415

    return answers.key(TASK, routine_packet.keyed(text), PROMPT_VERSION)


# ---- the answer ---------------------------------------------------------------------------------


def normalise(answer: Any) -> Any:
    if not isinstance(answer, dict):
        return answer
    out = copy.deepcopy(answer)
    for p in out.get("pokes") or []:
        if isinstance(p, dict):
            p.setdefault("variable", None)
            p.setdefault("source", None)
            t = p.get("test")
            if isinstance(t, dict):
                if isinstance(t.get("frames"), int):
                    t["frames"] = str(t["frames"])
                ex = t.get("expect")
                if isinstance(ex, dict):
                    for k in EXPECT_KEYS:
                        ex.setdefault(k, None)
    for k in ("not_poked", "open_questions", "findings"):
        out.setdefault(k, [])
    return out


def basic(bytes_: list[dict[str, Any]]) -> str:
    """`POKE 6699,234: POKE 6700,234` for the poke's bytes."""
    return ": ".join(f"POKE {parse_hex(b['addr'])},{parse_hex(b['value'])}" for b in bytes_)


def value_of(text: str) -> int:
    t = str(text).strip()
    return int(t[1:], 16) if t.startswith("$") else int(t, 0) if t.isdigit() else int(t, 16)


def _patch(
    p: dict[str, Any], i: int, facts: Facts, ins: dict[int, dict[str, Any]], out: list[Finding]
) -> None:
    """Whole instructions turned into `NOP`: each run of bytes starts at an instruction start
    and ends where an instruction ends."""
    if any(value_of(b["value"]) != NOP for b in p["bytes"]):
        out.append(Finding("patch_not_nop", f"pokes[{i}].bytes", "a patch writes $EA only"))
    addrs = sorted({parse_hex(b["addr"]) for b in p["bytes"]})
    runs: list[list[int]] = []
    for a in addrs:
        if runs and a == runs[-1][-1] + 1:
            runs[-1].append(a)
        else:
            runs.append([a])
    for run in runs:
        a, end = run[0], run[-1] + 1
        while a < end:
            d = ins.get(a)
            if d is None:
                break
            a += int(d["len"])
        if a != end:
            out.append(
                Finding(
                    "patch_splits",
                    f"pokes[{i}].bytes",
                    f"{hx(run[0])}-{hx(end - 1)} is not whole instructions",
                )
            )


def _set(p: dict[str, Any], i: int, facts: Facts, out: list[Finding]) -> None:
    var = p.get("variable")
    try:
        cell = parse_hex(var or "")
    except ValueError:
        out.append(Finding("set_not_init", f"pokes[{i}].variable", "a set poke names its cell"))
        return
    try:
        cells = set(var_groups.group_of(facts, hx(cell)).cells)
    except KeyError:
        cells = {cell}
    ok = set(cells)
    for c in poke_candidates.candidates(facts):
        if parse_hex(c["cell"]) in cells:
            ok |= {parse_hex(x["operand"]) for x in c["init"]}
            if c.get("table"):  # (any element of a game-variable table)
                ok |= set(range(parse_hex(c["cell"]), parse_hex(c["table"]["end"])))
    for b in p["bytes"]:
        if parse_hex(b["addr"]) not in ok:
            out.append(
                Finding(
                    "set_not_init",
                    f"pokes[{i}].bytes",
                    f"{b['addr']} is neither an init immediate of {hx(cell)} nor the variable",
                )
            )


def _addr(text: Any) -> int | None:
    try:
        return parse_hex(str(text))
    except ValueError:
        return None


def removed(p: dict[str, Any], ins: dict[int, dict[str, Any]]) -> set[int]:
    """What a patch takes out by construction: its bytes and the targets of the calls and jumps
    it turns into `NOP`s (an `avoid` test on one of them cannot fail)."""
    if p.get("kind") != "patch":
        return set()
    out = set()
    for b in p.get("bytes", []):
        a = _addr(b.get("addr"))
        if a is None:
            continue
        out.add(a)
        d = ins.get(a)
        if d is not None and d["mn"] in ("jsr", "jmp") and d["mode"] == "abs":
            out.add(int(d.get("op") or 0))
    return out


def _test(p: dict[str, Any], i: int, names: set[str], out: list[Finding]) -> None:
    t = p["test"]
    ex = t["expect"]
    why = []
    if t["script"] not in names:
        why.append(
            f"script {t['script']!r} is not one the profile recorded "
            f"({', '.join(sorted(names)) or 'none'})"
        )
    if not str(t["frames"]).isdigit() or int(t["frames"]) < 1:
        why.append("frames is a positive number")
    need = {
        "value": ("cell", "value"),
        "steady": ("cell", "direction"),
        "avoid": ("addr",),
        "reach": ("addr",),
        "screen": (),
    }[ex["kind"]]
    why += [f"expect {ex['kind']} needs {k}" for k in need if not ex.get(k)]
    for w in [
        *t["watch"],
        *([ex["cell"]] if ex.get("cell") else []),
        *([ex["addr"]] if ex.get("addr") else []),
    ]:
        try:
            parse_hex(w)
        except ValueError:
            why.append(f"{w!r} is not an address")
    for w in why:
        out.append(Finding("bad_test", f"pokes[{i}].test", w))


def check(answer: Any, facts: Facts, ws: Workspace) -> list[Finding]:  # noqa: PLR0912
    answer = normalise(answer)
    out: list[Finding] = []
    schema_findings(answer, SCHEMA, "", out)
    if out:
        return out
    ins = facts.ins()
    names = set(scripts(ws))
    seen: set[str] = set()
    for i, p in enumerate(answer["pokes"]):
        if not ID.match(p["id"]) or p["id"] in seen:
            out.append(Finding("schema", f"pokes[{i}].id", "unique, lower case [a-z0-9_]"))
        seen.add(p["id"])
        bad = False
        for b in p["bytes"]:
            try:
                a, v = parse_hex(b["addr"]), value_of(b["value"])
            except ValueError:
                out.append(Finding("schema", f"pokes[{i}].bytes", f"{b} is not $addr/$value"))
                bad = True
                continue
            if not 0 <= v <= 0xFF or not facts.image.loaded(a):
                out.append(
                    Finding(
                        "outside_program",
                        f"pokes[{i}].bytes",
                        f"{b['addr']}={b['value']} is not a byte of the program",
                    )
                )
                bad = True
        if not p["bytes"]:
            out.append(Finding("schema", f"pokes[{i}].bytes", "at least one byte"))
            bad = True
        if not bad and p["kind"] == "patch":
            _patch(p, i, facts, ins, out)
            ex = p["test"]["expect"]
            if ex.get("kind") == "avoid" and _addr(ex.get("addr")) in removed(p, ins):
                out.append(
                    Finding(
                        "test_cannot_fail",
                        f"pokes[{i}].test",
                        f"{ex['addr']} is a patched instruction or the target of a patched call: "
                        "the poked run can never reach it, so the test proves nothing; test what "
                        "the removed code does (a steady cell, a value, a reach of what follows "
                        "it, or the screen)",
                    )
                )
        if not bad and p["kind"] == "set":
            _set(p, i, facts, out)
        if p["kind"] == "web" and not re.fullmatch(r"research:\d+", p.get("source") or ""):
            out.append(
                Finding("web_unaccounted", f"pokes[{i}].source", "a web poke names its research:N")
            )
        _test(p, i, names, out)
    covered: dict[str, set[str]] = {}
    for p in answer["pokes"]:
        covered.setdefault((p.get("variable") or "").upper(), set()).add(p["kind"])
    excused = {n["variable"].upper() for n in answer["not_poked"]}
    for g in poke_candidates.game_variables(facts.semantics):
        kinds = covered.get(g["cell"].upper(), set())
        if not {"set", "patch"} <= kinds and g["cell"].upper() not in excused:
            out.append(
                Finding(
                    "variable_unpoked",
                    "pokes",
                    f"{g['cell']} ({g['role']}) needs a "
                    "set and a patch poke, or a not_poked reason",
                )
            )
    sources = {p.get("source") for p in answer["pokes"] if p["kind"] == "web"}
    for w in poke_candidates.web_pokes(facts.semantics):
        if w["research"] not in sources and w["research"].upper() not in excused:
            out.append(
                Finding(
                    "web_unaccounted",
                    "pokes",
                    f"{w['research']} ({w['address']}) is neither tested nor in not_poked",
                )
            )
    ids = set(facts.by_id())
    unknown_ids = {str(u.get("id")) for u in ws.read_unknowns() if u.get("id")}
    rs = (facts.semantics.get("_program") or {}).get("research")
    leads = len(rs.get("items", [])) if isinstance(rs, dict) else 0
    for name in ("pokes", "open_questions", "findings"):
        for i, it in enumerate(answer[name]):
            for c in it["cites"]:
                if cite_kind(c, ids, unknown_ids, leads) is None:
                    out.append(
                        Finding(
                            "unknown_cite",
                            f"{name}[{i}]",
                            f"{c!r} is not a fact id, "
                            "an unknowns id, overview, research:N or kb:...",
                        )
                    )
            if name == "pokes" and not it["cites"] and it["kind"] != "web":
                out.append(
                    Finding("no_cite", f"pokes[{i}]", "every poke cites the code it rests on")
                )
    return out
