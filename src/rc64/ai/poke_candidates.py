"""Candidate pokes from the code: facts and semantics only, no model.

For every stepped profiled cell (`inc`, `dec`, `add` ops), every flag or state cell stored a
constant and tested (play on and off, game over, a mode), and every game variable the variable
pass marked: its init stores (a store of a constant whose value an immediate load in the same
block put in the stored register: the load's address and the immediate operand's), its step
sites with their bytes, and the branches that test it (address, bytes, target). Also the game
variables and the web pokes of A2a, which decide whether a program has a pokes task at all.
"""

from __future__ import annotations

import re
from typing import Any

from rc64.analyze.util import hx, parse_hex
from rc64.facts import Facts

LOAD_FOR = {"sta": "lda", "stx": "ldx", "sty": "ldy"}
STEP_OPS = ("inc", "dec", "add")
ADDR = re.compile(r"\$?([0-9A-Fa-f]{2,4})\b")
DEC_ADDR = re.compile(r"^\s*(\d{1,5})\s*$")


def _cell_of_key(key: str) -> int | None:
    if key[:2] not in ("v:", "d:", "u:"):
        return None
    try:
        return parse_hex(key[2:])
    except ValueError:
        return None


def game_variables(sem: dict[str, Any]) -> list[dict[str, Any]]:
    """The cells the variable pass marked as game variables, in address order."""
    out = []
    for key, rec in sem.items():
        a = _cell_of_key(key)
        gv = ((rec or {}).get("ai") or {}).get("game_variable") if isinstance(rec, dict) else None
        if a is None or not isinstance(gv, dict):
            continue
        out.append(
            {
                "cell": hx(a),
                "key": key,
                "label": rec.get("label"),
                "role": gv.get("role"),
                "text": gv.get("text", ""),
            }
        )
    return sorted(out, key=lambda g: parse_hex(g["cell"]))


def poke_address(text: Any) -> int | None:
    """A research poke's address: `$C000`, `C000` or a decimal `49152`."""
    s = str(text or "").strip()
    m = DEC_ADDR.match(s)
    if m and not s.startswith("$"):
        n = int(m.group(1))
        return n if n <= 0xFFFF else None
    m = ADDR.search(s)
    return int(m.group(1), 16) if m else None


def web_pokes(sem: dict[str, Any]) -> list[dict[str, Any]]:
    """The research items with a poke address (A2a), with their `research:N` ids."""
    rs = (sem.get("_program") or {}).get("research")
    items = rs.get("items", []) if isinstance(rs, dict) and rs.get("status") == "draft" else []
    out = []
    for n, it in enumerate(items):
        poke = it.get("poke") if isinstance(it, dict) else None
        if not isinstance(poke, dict):
            continue
        a = poke_address(poke.get("address"))
        if a is None:
            continue
        out.append(
            {
                "research": f"research:{n}",
                "address": hx(a),
                "value": poke.get("value"),
                "effect": poke.get("effect") or it.get("claim", ""),
                "claim": it.get("claim", ""),
            }
        )
    return out


def branch_target(d: dict[str, Any]) -> int:
    off = int(d["op"])
    return (parse_hex(d["addr"]) + 2 + (off - 256 if off > 127 else off)) & 0xFFFF


def _block_of(facts: Facts) -> dict[int, list[int]]:
    out: dict[int, list[int]] = {}
    for b in facts.of("block"):
        ins = [parse_hex(a) for a in b.data["ins"]]
        for a in ins:
            out[a] = ins
    return out


def imm_before(ins: dict[int, dict[str, Any]], block: dict[int, list[int]],
               a: int) -> int | None:  # fmt: skip
    """The address of the immediate load whose value the store at `a` writes (same block, the
    stored register not written in between), or None."""
    st = ins.get(a)
    if st is None or st["mn"] not in LOAD_FOR:
        return None
    reg = st["mn"][-1]
    for x in reversed([x for x in block.get(a, []) if x < a]):
        i = ins.get(x, {})
        mn = i.get("mn", "")
        if mn == LOAD_FOR[st["mn"]] and i.get("mode") == "imm":
            return x
        if mn in ("jsr", "brk") or _writes(mn, i.get("mode", ""), reg):
            return None  # the register came from elsewhere: not an immediate
    return None


def init_stores(
    facts: Facts, d: dict[str, Any], ins: dict[int, dict[str, Any]], block: dict[int, list[int]]
) -> list[dict[str, Any]]:
    """The profile's constant stores whose value an immediate load in the same block gave."""
    out = []
    for value, sites in sorted((d.get("stores") or {}).items()):
        for s in sites:
            x = imm_before(ins, block, parse_hex(s))
            if x is not None:
                out.append({"value": value, "store": s, "load": hx(x), "operand": hx(x + 1)})
    return out


_WRITES = {
    "a": {"lda", "txa", "tya", "pla", "adc", "sbc", "and", "ora", "eor"},
    "x": {"ldx", "tax", "tsx", "inx", "dex"},
    "y": {"ldy", "tay", "iny", "dey"},
}


def _writes(mn: str, mode: str, reg: str) -> bool:
    if reg == "a" and mode == "acc":
        return True
    return mn in _WRITES[reg]


def raw(facts: Facts, a: int, n: int) -> str:
    return " ".join(f"{facts.image.read(x):02X}" for x in range(a, a + n))


def candidates(facts: Facts) -> list[dict[str, Any]]:
    """Per candidate cell: init stores, step sites, tests, in address order."""
    gv = {parse_hex(g["cell"]): g for g in game_variables(facts.semantics)}
    ins = facts.ins()
    block = _block_of(facts)
    out = []
    profiled = {parse_hex(p.data["cell"]) for p in facts.of("cell_profile")}
    out += table_candidates(facts, gv, ins, block, profiled)
    for p in sorted(facts.of("cell_profile"), key=lambda r: parse_hex(r.data["cell"])):
        d = p.data
        cell = parse_hex(d["cell"])
        ops = d.get("ops") or {}
        stepped = any(ops.get(k) for k in STEP_OPS)
        # a flag or state stored a constant and tested: play on/off, game over, a mode switch
        state = bool({"flag", "enum"} & set(d.get("shapes") or {})) and bool(d.get("tests"))
        if not stepped and not state and cell not in gv:
            continue
        steps = []
        for amount, sites in sorted((d.get("steps") or {}).items()):
            for s in sites:
                i = ins.get(parse_hex(s))
                if i is not None:
                    steps.append(
                        {
                            "site": s,
                            "amount": amount,
                            "mn": i["mn"],
                            "bytes": raw(facts, parse_hex(s), int(i["len"])),
                        }
                    )
        tests = []
        after = []  # a branch right after a step tests the stepped value (DEC / BEQ)
        for st in steps:
            seq = block.get(parse_hex(st["site"]), [])
            at = seq.index(parse_hex(st["site"])) if parse_hex(st["site"]) in seq else -1
            nxt = ins.get(seq[at + 1]) if 0 <= at < len(seq) - 1 else None
            if nxt is not None and nxt["mode"] == "rel":
                after.append(nxt["addr"])
        for s in sorted(set(d.get("tests") or []) | set(after), key=parse_hex):
            i = ins.get(parse_hex(s))
            if i is None:
                continue
            t = {"site": s, "mn": i["mn"], "bytes": raw(facts, parse_hex(s), int(i["len"]))}
            if i["mode"] == "rel":
                t["target"] = hx(branch_target(i))
            tests.append(t)
        out.append(
            {
                "cell": hx(cell),
                "game_variable": gv.get(cell),
                "stores": d.get("stores") or {},
                "init": init_stores(facts, d, ins, block),
                "steps": steps,
                "tests": tests,
                "compares": d.get("compares") or {},
                "writers": d.get("writers", []),
                "readers": d.get("readers", []),
            }
        )
    return sorted(out, key=lambda c: parse_hex(c["cell"]))


FLOW_END = ("jsr", "rts", "rti", "jmp", "brk")


def _computed_from(ins: dict[int, dict[str, Any]], a: int, here: set[int], mine: set[str],
                   owner_of: dict[int, set[str]]) -> dict[str, Any] | None:  # fmt: skip
    """The `ADC`/`SBC` that computed the value the store at `a` writes back into its table: the
    instructions before it in address order, in its own routine, back to a load from the same
    table (a clamp's branch between them is crossed; a call, return or jump ends the walk)."""
    order = sorted(x for x in ins if x < a and owner_of.get(x, set()) & mine)
    op = None
    for x in reversed(order):
        d = ins[x]
        if d["mn"] in FLOW_END:
            return None
        if d["mn"] in ("adc", "sbc") and op is None:
            op = d
        if x in here and d["mn"] in ("lda", "ldx", "ldy"):
            return op
    return None


def table_candidates(
    facts: Facts,
    gv: dict[int, dict[str, Any]],
    ins: dict[int, dict[str, Any]],
    block: dict[int, list[int]],
    skip: set[int],
) -> list[dict[str, Any]]:
    """Game-variable tables the data pass found, with no cell profile: their init
    stores (an immediate stored into the table), steps (`INC`/`DEC` into it, or an `ADC`/`SBC`
    between a load from it and a store to it in one block) and tests (a branch after a load,
    compare or step of it in the same block)."""
    from rc64.ai import data_groups  # noqa: PLC0415

    out = []
    for cell, g in sorted(gv.items()):
        got = facts.semantics.get(g["key"])
        rec: dict[str, Any] = got if isinstance(got, dict) else {}
        t = (rec.get("ai") or {}).get("game_variable") or {}
        if cell in skip or not t.get("table"):
            continue
        end = cell + int(t["count"]) * int(t["stride"])
        obj = data_groups.records(facts).get(data_groups.key_of(facts, hx(cell)))
        if obj is not None:
            end = max(end, parse_hex(obj.data["end"]))
        xs = data_groups.access_sites(facts, cell, end)
        here = {parse_hex(x.data["site"]) for x in xs}
        init: list[dict[str, Any]] = []
        steps: list[dict[str, Any]] = []
        tests: list[dict[str, Any]] = []
        readers: set[str] = set()
        writers: set[str] = set()
        owners = data_groups._owners(facts)
        for x in xs:
            a = parse_hex(x.data["site"])
            i = ins.get(a)
            if i is None:
                continue
            (writers if x.data["kind"] != "read" else readers).update(owners.get(a, set()))
            seq = block.get(a, [a])
            nxt = ins.get(seq[seq.index(a) + 1]) if seq.index(a) + 1 < len(seq) else None
            if i["mn"] in ("inc", "dec"):
                steps.append({"site": hx(a), "amount": "+1" if i["mn"] == "inc" else "-1",
                              "mn": i["mn"], "bytes": raw(facts, a, int(i["len"]))})  # fmt: skip
            elif i["mn"] in LOAD_FOR:
                x0 = imm_before(ins, block, a)
                if x0 is not None:
                    init.append({"value": f"${facts.image.read(x0 + 1):02X}", "store": hx(a),
                                 "load": hx(x0), "operand": hx(x0 + 1)})  # fmt: skip
                    continue
                op = _computed_from(ins, a, here, owners.get(a, set()), owner_of=owners)
                if op is not None:
                    steps.append({"site": hx(a), "amount": op["mn"], "mn": f"{op['mn']}/sta",
                                  "bytes": raw(facts, a, int(i["len"]))})  # fmt: skip
            if nxt is not None and nxt["mode"] == "rel":  # (after a store: the flags of the
                # value just computed and stored)
                tests.append({"site": nxt["addr"], "mn": nxt["mn"], "target":
                              hx(branch_target(nxt)), "bytes": raw(facts, parse_hex(nxt["addr"]),
                                                                    2)})  # fmt: skip
        out.append({"cell": hx(cell), "game_variable": g, "stores": {}, "init": init,
                    "steps": steps, "tests": tests, "compares": {},
                    "writers": sorted(writers), "readers": sorted(readers),
                    "table": {"end": hx(end), "count": t["count"], "stride": t["stride"],
                              "index": t.get("index")}})  # fmt: skip
    return out
