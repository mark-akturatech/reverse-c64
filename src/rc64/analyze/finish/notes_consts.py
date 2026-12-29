"""Constants in context for the `notes` pass.

A constant is the immediate a register was loaded with in the same block (no write to it in
between), else the single value the `state` record at the site gives. It gets a meaning only
where its use supports it:
- `colour`: stored to colour RAM, or to a cell whose profile is `copied_to` a colour register;
- `chip`: stored to a cell copied to any other chip register (the register's KB decode);
- `char`: compared after a load from screen memory, or stored there (screen codes); not at a cell
  used as a variable (`_variable`), which a screen address set for a moment may cover;
- `bound`: 40, 39, 25 or 24 compared with a register or cell that indexes screen memory;
- `kernal`: a `JSR` or `JMP` to a KB KERNAL routine, with the registers known at the site.
Direct chip register writes are `annotate`'s `reg_write`, not notes. No names or purposes.
"""

from __future__ import annotations

import functools
import re
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

from rc64 import encodings, kbdata
from rc64.analyze.finish.cell_profiles import KEEP_REGS
from rc64.analyze.finish.decode import decode
from rc64.analyze.finish.routine_context import is_cell
from rc64.analyze.state.banking import layer
from rc64.analyze.state.windows import maybe_values, port_values
from rc64.analyze.util import hx, parse_hex
from rc64.cpu import domain_abstract as d

SCREEN = "screen"
COLOUR_RAM = "colour_ram"
BOUNDS = {40: "columns", 39: "columns", 25: "rows", 24: "rows"}
SCREEN_CODES = "screencode_upper"
PETSCII = "petscii_upper"
LOWEST_SCREEN = 0x0200  # nobody shows the zero page and the stack as text
VARIABLE_USES = ("steps", "tests", "indexes")  # of a cell's profile
COMPARES = {"cmp": "a", "cpx": "x", "cpy": "y"}
STORES = {"sta": "a", "stx": "x", "sty": "y"}


@dataclass(frozen=True)
class Reg:
    val: frozenset[int] | None = None  # the values the block gives it
    cell: int | None = None  # the cell it was loaded from, unchanged since
    load: int | None = None  # the load site


EMPTY = Reg()
Regs = dict[str, Reg]


def _fresh() -> Regs:
    return {"a": EMPTY, "x": EMPTY, "y": EMPTY}


def scan(
    sites: list[int], ins: dict[int, dict[str, Any]], xref: dict[int, dict[str, Any]]
) -> Iterator[tuple[int, dict[str, Any], Regs]]:
    """Each instruction of a block with A, X and Y as they are before it."""
    regs = _fresh()
    for site in sites:
        i = ins.get(site)
        if i is None:
            regs = _fresh()
            continue
        yield site, i, dict(regs)
        mn, mode, op = i["mn"], i["mode"], int(i.get("op") or 0)
        x = xref.get(site)
        if mn in ("lda", "ldx", "ldy", "lax"):
            cell = parse_hex(x["base"]) if x is not None and is_cell(x) else None
            got = Reg(frozenset({op}) if mode == "imm" else None, cell, site)
            for r in ("a", "x") if mn == "lax" else (mn[2],):
                regs[r] = got
        elif mn in ("tax", "tay", "txa", "tya"):
            regs[mn[2]] = regs[mn[1]]
        elif mn in ("inx", "dex", "iny", "dey"):
            r, step = mn[2], (1 if mn[0] == "i" else -1)
            v = regs[r].val
            regs[r] = Reg(None if v is None else frozenset((n + step) & 0xFF for n in v))
        elif mn in ("and", "ora", "eor") and mode == "imm" and regs["a"].val is not None:
            f = {"and": int.__and__, "ora": int.__or__, "eor": int.__xor__}[mn]
            regs["a"] = Reg(frozenset(f(v, op) for v in regs["a"].val))
        elif mn == "jsr" or mn not in KEEP_REGS:
            regs = _fresh()


@functools.cache
def colour_names() -> dict[int, str]:
    """The KB's colour names: the labels of the first register field that is a 16-value enum
    starting at black (the colour field of every VIC colour register)."""
    for _a, reg in sorted(kbdata.registers().items()):
        f = colour_field(reg.addr)
        if f is not None:
            return dict(f.labels)
    return {}


@functools.cache
def colour_field(addr: int) -> Any:
    reg = kbdata.register(addr)
    for f in reg.write if reg is not None else ():
        labels = dict(f.labels)
        if f.kind == "enum" and f.hi - f.lo == 3 and len(labels) == 16 and labels[0] == "black":
            return f
    return None


@functools.cache
def kernal_routines() -> dict[int, dict[str, Any]]:
    """Address -> KB record of a single-address KERNAL ROM entry with a symbol (the jump table
    first, as `kbdata.symbols` orders it)."""
    out: dict[int, dict[str, Any]] = {}
    for r in kbdata.records():
        if r.get("group") != "kernal-rom" or not r.get("symbol") or "-" in str(r["key"]):
            continue
        out.setdefault(parse_hex(r["addr"]), r)
    return out


def access_line(r: dict[str, Any]) -> str:
    acc = r.get("access") or {}
    return " ".join(str(acc[k]) for k in ("write", "read") if acc.get(k))


INPUT = re.compile(r"\b([AXY](?:/[AXY])*)\s*=")


def inputs(r: dict[str, Any]) -> set[str]:
    """The registers a KB routine's `access.write` line names as inputs (`A=`, `X/Y =`)."""
    text = str((r.get("access") or {}).get("write") or "")
    return {x.lower() for m in INPUT.findall(text) for x in m.split("/")}


def char_text(v: int, encoding: str) -> str | None:
    ch = encodings.char(v, encoding)
    if ch is not None and ch.isprintable():
        return "space" if ch == " " else f'"{ch}"'
    if encoding.startswith("petscii"):
        name = encodings.control(v)
        return f"{{{name}}}" if name else None
    return None


def kernal_mapped(port: str | None, addr: int) -> str | None:
    """`certain` when every banking the site can run with maps KERNAL ROM at `addr`, `maybe`
    when some do, None when none does."""
    vals = port_values(port) if port else None
    pats = [v & 7 for v in vals] if vals is not None else maybe_values(port or "?")
    got = {layer(p, addr, "exec") == "kernal" for p in pats}
    if got == {True}:
        return "certain"
    return "maybe" if True in got else None


class Constants:
    """The constant notes of one program: call `block` for every block, then read `notes`."""

    def __init__(
        self,
        ins: dict[int, dict[str, Any]],
        xref: dict[int, dict[str, Any]],
        states: dict[str, Any],
        roles: dict[int, list[Any]],
        profiles: dict[int, Any],
        ports: dict[int, Any],
        loop_blocks: dict[int, list[set[int]]],
        block_ins: dict[int, list[int]],
        seed_port: str | None,
        entries: set[int],
    ) -> None:
        self.ins, self.xref, self.states, self.roles = ins, xref, states, roles
        self.profiles, self.ports, self.loop_blocks = profiles, ports, loop_blocks
        self.block_ins, self.seed_port = block_ins, seed_port  # (no `state_port`: the seed's)
        self.entries = entries
        # (site, class) -> (values, text, cited record ids, authority override or None)
        self.notes: dict[tuple[int, str], tuple[dict[str, Any], str, list[str], str | None]] = {}

    def _role(self, site: int, access: tuple[str, ...]) -> Any:
        return next((r for r in self.roles.get(site, ()) if r.data["access"] in access), None)

    def _variable(self, site: int | None) -> bool:
        """`site` uses no place on a screen: the zero page or the stack, or one cell that is
        counted, tested or used as an index somewhere."""
        x = self.xref.get(site) if site is not None else None
        if x is None or not x.get("base"):
            return False
        cell = parse_hex(x["base"])
        prof = self.profiles.get(cell) if is_cell(x) else None
        # (a pointer in the zero page may well lead to the screen)
        low = cell < LOWEST_SCREEN and not str(x.get("mode") or "").startswith("ind")
        return low or (prof is not None and any(prof.data.get(k) for k in VARIABLE_USES))

    def _value(self, site: int, r: str, regs: Regs) -> tuple[int | None, list[str]]:
        """A single constant in register `r` at `site`, and the records it comes from."""
        v = regs[r].val
        if v is not None:
            return (next(iter(v)), []) if len(v) == 1 else (None, [])
        st = self.states.get(f"state:{hx(site)}")
        text = st.data["state"].get(r.upper()) if st is not None else None
        if st is not None and text and text.startswith("$"):
            return int(text[1:], 16), [st.id]
        return None, []

    def _add(
        self, site: int, cls: str, values: dict[str, Any], text: str, cited: list[str]
    ) -> None:
        self.notes[(site, cls)] = (values, text, [f"ins:{hx(site)}", *cited], None)

    def block(self, sites: list[int], block: int) -> None:
        for site, i, regs in scan(sites, self.ins, self.xref):
            mn = i["mn"]
            if mn in STORES:
                self._store(site, i, STORES[mn], regs)
            elif mn in COMPARES and i["mode"] == "imm":
                self._compare(site, int(i["op"]), COMPARES[mn], regs, block)
            elif mn in ("jsr", "jmp") and i["mode"] == "abs":
                self._kernal(site, int(i["op"]), regs)

    def _store(self, site: int, i: dict[str, Any], r: str, regs: Regs) -> None:
        v, cited = self._value(site, r, regs)
        if v is None:
            return
        role = self._role(site, ("write",))
        if role is not None and role.data["role"] == COLOUR_RAM:
            name = colour_names().get(v & 0x0F)
            if name:
                self._add(site, "colour", {"value": v, "colour": v & 0x0F}, name, [role.id, *cited])
            return
        if role is not None and role.data["role"] == SCREEN and not self._variable(site):
            ch = char_text(v, SCREEN_CODES)
            if ch:
                vals = {"value": v, "encoding": SCREEN_CODES}
                self._add(site, "char", vals, f"screen code {ch}", [role.id, *cited])
            return
        x = self.xref.get(site)
        if x is None or not is_cell(x):
            return
        prof = self.profiles.get(parse_hex(x["base"]))
        if prof is None or not prof.data.get("copied_to"):
            return
        copied = prof.data["copied_to"]
        reg = min(copied, key=parse_hex)  # (a cell copied to two registers: the first)
        self._shadow(site, v, parse_hex(reg), copied[reg], [prof.id, *cited])

    def _shadow(self, site: int, v: int, reg: int, at: list[str], cited: list[str]) -> None:
        values = {"value": v, "register": reg, "copied_at": [parse_hex(a) for a in at]}
        f = colour_field(reg)
        if f is not None:
            name = dict(f.labels).get(f.value(v))
            if name:
                self._add(site, "colour", values, f"{name} (copied to {hx(reg)})", cited)
            return
        r = kbdata.register(reg)
        got = decode(r, d.const(v), rmw=False) if r is not None else None
        if got is not None:
            self._add(site, "chip", values, f"{got.text} (copied to {hx(reg)})", cited)

    def _compare(self, site: int, n: int, r: str, regs: Regs, block: int) -> None:
        reg = regs[r]
        load = self._role(reg.load, ("read", "modify")) if reg.load is not None else None
        if load is not None and load.data["role"] == SCREEN and not self._variable(reg.load):
            ch = char_text(n, SCREEN_CODES)
            if ch:
                vals = {"value": n, "encoding": SCREEN_CODES, "load": reg.load}
                self._add(site, "char", vals, f"screen code {ch}", [load.id])
        if n in BOUNDS:
            why = self._screen_index(r, reg, block)
            if why is not None:
                what = BOUNDS[n]
                vals = {"value": n, "axis": what, "indexes": why[0]}
                self._add(site, "bound", vals, f"{n}: screen {what}", why[1])

    def _screen_index(self, r: str, reg: Reg, block: int) -> tuple[list[int], list[str]] | None:
        """Sites where the compared register (in the smallest loop holding the compare) or the
        cell it was loaded from indexes screen memory, with the records that show it."""
        sites: list[int] = []
        if reg.cell is not None:
            prof = self.profiles.get(reg.cell)
            for idx in (prof.data.get("indexes") or {}).values() if prof is not None else ():
                sites += [parse_hex(a) for a in idx]
            cited = [prof.id] if prof is not None else []
        elif r in ("x", "y"):
            loops = self.loop_blocks.get(block) or []
            body = min(loops, key=len) if loops else set()
            for b in body:
                for a in self.block_ins.get(b, []):
                    x = self.xref.get(a)
                    if x is not None and x.get("index") == r:
                        sites.append(a)
            cited = []
        else:
            return None
        hits = []
        for a in sorted(set(sites)):
            role = self._role(a, ("read", "write", "modify"))
            if role is not None and role.data["role"] == SCREEN:
                hits.append(a)
                cited.append(role.id)
        return (hits, cited) if hits else None

    def _kernal(self, site: int, target: int, regs: Regs) -> None:
        k = kernal_routines().get(target)
        if k is None or target in self.entries:
            return  # (a routine of the program's own is there: RAM under the ROM)
        port = self.ports.get(site)
        mapped = kernal_mapped(port.data["port"] if port is not None else self.seed_port, target)
        if mapped is None:
            return
        line = access_line(k)
        values: dict[str, Any] = {"routine": target, "symbol": k["symbol"], "access": line}
        cited: list[str] = [port.id] if port is not None else []
        parts = []
        for r in sorted(inputs(k), key="axy".index):
            v, why = self._value(site, r, regs)
            if v is None:
                continue
            values[r.upper()] = v
            cited += why
            part = f"{r.upper()}=${v:02X}"
            ch = char_text(v, PETSCII) if r == "a" and "PETSCII" in line else None
            parts.append(f"{part} {ch}" if ch else part)
        text = " ".join(str(k.get("name") or k["symbol"]).split())  # (the operand names it)
        if parts:
            text += ": " + ", ".join(parts)
        auth = None if mapped == "certain" else "inferred"
        self.notes[(site, "kernal")] = (values, text, [f"ins:{hx(site)}", *cited], auth)
