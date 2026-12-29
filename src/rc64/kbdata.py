"""Read-only access to the knowledge base files the analysis needs (tables, symbols, registers).

The KB lives in `kb/` at the repository root. It is found from $RC64_KB, then the nearest
`kb/index.json` at or above the current directory, then above this package.
"""

from __future__ import annotations

import functools
import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any


class KBMissing(RuntimeError):
    """The knowledge base (or one of its tables) cannot be found."""


def kb_root() -> Path:
    env = os.environ.get("RC64_KB")
    if env:
        return Path(env)
    for start in (Path.cwd().resolve(), Path(__file__).resolve()):
        for d in (start, *start.parents):
            if (d / "kb" / "index.json").is_file():
                return d / "kb"
    raise KBMissing("knowledge base not found (set RC64_KB to the kb/ directory)")


@functools.cache
def table(name: str) -> Any:
    path = kb_root() / "tables" / f"{name}.json"
    if not path.is_file():
        raise KBMissing(f"KB table {name} missing from {path.parent}")
    return json.loads(path.read_text())


_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


@functools.cache
def records(space: str = "c64") -> list[dict[str, Any]]:
    index = json.loads((kb_root() / "index.json").read_text())
    out: list[dict[str, Any]] = []
    for f in index["spaces"][space]["files"]:
        out += json.loads((kb_root() / f["path"]).read_text())["records"]
    return out


def _key_range(key: str) -> tuple[int, int]:
    lo, _, hi = key.partition("-")
    return int(lo, 16), int(hi or lo, 16)


@functools.cache
def symbols(space: str = "c64") -> dict[int, str]:
    """Address -> KB symbol for single-address records whose symbol is a valid identifier.

    Zero page is left out on purpose: a program's use of $FB is its own variable (PLAN 2.4b).
    The first record (in file order) wins when two claim one address; a symbol used for two
    addresses is dropped for the second.
    """
    out: dict[int, str] = {}
    if space == "c64":  # (the chips' registers first: no routine takes `RANDOM` from `$D41B`)
        out = {a: r.symbol for a, r in registers().items() if a > 0xFF and r.symbol}
    used = {n.upper() for n in out.values()}

    def jump_table_first(r: dict[str, Any]) -> int:
        # the KERNAL jump table ($FF81-$FFF5) is the public name of a routine (CHROUT is
        # $FFD2); the internal entry it jumps to gets the name only when the table lacks it
        lo = _key_range(r["key"])[0]
        return 0 if 0xFF81 <= lo <= 0xFFF5 else 1

    for r in sorted(records(space), key=jump_table_first):
        sym = r.get("symbol")
        if not sym or r.get("alias_of") or not _IDENT.match(sym):
            continue
        lo, hi = _key_range(r["key"])
        if lo < 0x100 or (hi != lo and hi != lo + 1) or lo in out or sym.upper() in used:
            continue
        out[lo] = sym
        used.add(sym.upper())
    return out


def hexaddr(text: str) -> int:
    return int(text.lstrip("$"), 16)


# ---- chip and CPU-port registers (kb/tables/registers.json, io_chips.json) -------------------


def _bits(text: str) -> tuple[int, int]:
    a, _, b = str(text).partition("-")
    return int(a), int(b or a)


@dataclass(frozen=True)
class Field:
    """One field of a register write: bits lo..hi, what a value there means."""

    lo: int
    hi: int
    name: str
    kind: str  # flag | enum | number | address | unused
    labels: tuple[tuple[int, str], ...] = ()
    scale: int | None = None
    relative_to: str | None = None
    strobe: bool = False
    inverted: bool = False

    @property
    def mask(self) -> int:
        return ((1 << (self.hi - self.lo + 1)) - 1) << self.lo

    @property
    def bits(self) -> str:
        return str(self.lo) if self.lo == self.hi else f"{self.lo}-{self.hi}"

    def value(self, byte: int) -> int:
        return (byte & self.mask) >> self.lo

    def label(self, v: int) -> str | None:
        return dict(self.labels).get(v)

    def address(self, v: int) -> int | None:
        """The base an `address` field selects (relative to the VIC bank when `relative_to` says
        so); an inverted field counts down ($DD00: bank = (3 - value) * $4000)."""
        if self.kind != "address" or self.scale is None:
            return None
        top = (1 << (self.hi - self.lo + 1)) - 1
        return ((top - v) if self.inverted else v) * self.scale


@dataclass(frozen=True)
class ReadField:
    lo: int
    hi: int
    source: str  # written | fixed0 | fixed1 | live | clears | port
    ddr: int | None = None

    @property
    def mask(self) -> int:
        return ((1 << (self.hi - self.lo + 1)) - 1) << self.lo


@dataclass(frozen=True)
class Register:
    addr: int
    symbol: str | None
    chip: str
    write_mode: str  # plain | set_clear_mask | ack_on_1 | latch | strobe | read_only
    write: tuple[Field, ...]
    read: tuple[ReadField, ...]

    def field(self, name: str) -> Field:
        for f in self.write:
            if f.name == name:
                return f
        raise KeyError(f"${self.addr:04X} has no field {name}")

    def read_mask(self, source: str) -> int:
        return sum(f.mask for f in self.read if f.source == source)


@dataclass(frozen=True)
class Readback:
    """What a read of a register returns, by bit: `written` bits read back the last write,
    `fixed1`/`fixed0` bits are constant, `ports` are (mask, ddr address) pairs whose output bits
    read the latch and input bits are unknown, and every other bit is unknown (`live`)."""

    written: int
    fixed1: int
    fixed0: int
    ports: tuple[tuple[int, int], ...]
    clears: int

    @property
    def live(self) -> int:
        known = self.written | self.fixed1 | self.fixed0 | sum(m for m, _ in self.ports)
        return 0xFF & ~known


def _field(d: dict[str, Any]) -> Field:
    lo, hi = _bits(d["bits"])
    labels = tuple(sorted((int(k), str(v)) for k, v in (d.get("labels") or {}).items()))
    scale = d.get("scale")
    return Field(
        lo,
        hi,
        str(d.get("name", "")),
        str(d.get("kind", "number")),
        labels,
        hexaddr(scale) if scale else None,
        d.get("relative_to"),
        bool(d.get("strobe")),
        bool(d.get("inverted")),
    )


def _read_field(d: dict[str, Any]) -> ReadField:
    lo, hi = _bits(d["bits"])
    ddr = d.get("ddr")
    return ReadField(lo, hi, str(d["source"]), hexaddr(ddr) if ddr else None)


@functools.cache
def rom_names() -> dict[int, tuple[int, str]]:
    """Start -> (last address, name) of every KERNAL and BASIC ROM entry the KB has a record of:
    its symbol, or, where it has none of its own, the record's name as an identifier (`$E453`,
    "Copy BASIC vectors to RAM": `copy_basic_vectors_to_ram`)."""
    out: dict[int, tuple[int, str]] = {}
    syms = symbols()
    used = {n.lower() for n in syms.values()}
    for r in records():
        if r.get("group") not in ("basic-rom", "kernal-rom") or "-" in str(r["key"]):
            continue
        a = int(str(r["key"]), 16)
        end = hexaddr(str(r["end"])) if r.get("end") else a + 2
        name = syms.get(a)
        if name is None:
            words = re.split(r"[:;,(]", str(r.get("name") or ""))[0]
            name = re.sub(r"[^a-z0-9]+", "_", words.lower()).strip("_")
            if not name or name[0].isdigit():
                continue
            if name in used:
                name = f"{name}_{a:04x}"
            used.add(name)
        out.setdefault(a, (end, name))
    return out


def rom_entry(a: int) -> tuple[int, str] | None:
    """(start, name) of the KB's ROM entry that holds `a`: the nearest one at or below it."""
    names = rom_names()
    start = max((s for s, (end, _n) in names.items() if s <= a <= end), default=None)
    return None if start is None else (start, names[start][1])


@functools.cache
def registers() -> dict[int, Register]:
    """Every chip and CPU-port register the KB's checked register sheet describes."""
    out: dict[int, Register] = {}
    for key, e in table("registers")["registers"].items():
        a = hexaddr(key)
        out[a] = Register(
            a,
            e.get("symbol"),
            str(e["chip"]),
            str(e["write_mode"]),
            tuple(_field(f) for f in e["bits_write"]),
            tuple(_read_field(f) for f in e["bits_read"]),
        )
    return out


def register(addr: int) -> Register | None:
    """The register at `addr` (a base register: fold mirrors first, see `fold_io`)."""
    return registers().get(addr)


@functools.cache
def io_chips() -> list[dict[str, Any]]:
    return list(table("io_chips")["chips"])


def readback(addr: int) -> Readback | None:
    r = register(addr)
    if r is None:
        return None
    return Readback(
        r.read_mask("written"),
        r.read_mask("fixed1"),
        r.read_mask("fixed0"),
        tuple((f.mask, f.ddr) for f in r.read if f.source == "port" and f.ddr is not None),
        r.read_mask("clears"),
    )
