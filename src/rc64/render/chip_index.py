"""An index compared while it walks a chip's registers, by the register it asks for:
`lda SP0X,y` ... `cpy #RASTER-SP0X`. The number is the distance from the base the loop reads or
writes; with the register's name nobody has to count.
"""

from __future__ import annotations

from typing import Any

from rc64.analyze.data import io_view
from rc64.analyze.util import hx
from rc64.facts import Facts
from rc64.render import colours

REGISTERS = range(0xD000, 0xDE00)
COMPARES = {"cpx": ("abx", "x"), "cpy": ("aby", "y")}
ASKS = {"beq", "bne"}
BACK = 12  # instructions between the access and the compare


def apply(out: Any, facts: Facts, written: dict[int, str]) -> None:
    """Put the operands into `out` (`constants.Constants`)."""
    code = facts.ins()
    order = sorted(code)
    hidden = {str(x.data["site"]) for x in facts.of("xref") if x.data.get("io") == "no"}
    for k, a in enumerate(order[:-1]):
        ins = code[a]
        if ins["mn"] not in COMPARES or ins["mode"] != "imm" or a in out.at:
            continue
        if code[order[k + 1]]["mn"] not in ASKS:
            continue
        mode, reg = COMPARES[ins["mn"]]
        site = _access(code, order, k, mode, reg)
        if site is None or hx(site) in hidden:
            continue  # (or the RAM beneath the chip)
        base = int(code[site]["op"])
        at = base + int(ins["op"])
        there, first = (_register(x) or written.get(x) for x in (at, base))
        if there and first and at // 0x100 == base // 0x100 and at != base:
            names = {there: at, first: base}
            out.at[a] = f"{there}-{first}"
            out.values.update(names)
            out.refs[a] = {at, base}


def _register(a: int) -> str | None:
    got = io_view.register_name(a)
    return got[1] if got is not None and got[0] == a and not got[2] else None


def _access(code: dict[int, Any], order: list[int], k: int, mode: str, reg: str) -> int | None:
    """The access of a chip with the index, in the lines straight before the compare."""
    for j in range(k - 1, max(k - 1 - BACK, -1), -1):
        i = code[order[j]]
        if i["mn"] in colours.ENDS or i["mn"] in colours.CHANGES[reg] - {f"cp{reg}"}:
            return None
        if i["mode"] == mode and i.get("op") is not None:
            return order[j] if int(i["op"]) in REGISTERS else None
    return None
