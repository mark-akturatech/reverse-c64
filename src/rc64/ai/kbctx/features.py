"""Code features: what a piece of code does to chip registers, ROM entries and vectors, as a set
of short strings. Routines and KB snippets get theirs the same way: from
the lines of the KB digest of their facts (`digest.Line`), so a snippet assembled and analysed by
rc64 and a routine of a program are compared in one vocabulary.

    W:D016        a write to the register (any value)
    W:D016=$18    a write of a known byte
    R:D012        a read
    M:D011        a read-modify-write (INC, DEC, shifts, or LDA/AND|ORA|EOR/STA of the register)
    M:D011.7=0    a read-modify-write that leaves bit 7 clear (=1: set)
    V:0314        a write to a system vector (the value is the program's own address: not kept)
    C:FFD2        a call (JSR) of a ROM entry
    J:EA31        a jump (JMP) to a ROM entry
    X:EA31        a call or a jump
    S:D016.XSCROLL  a field of the register written with three or more different values (a
                  counter or table stepped through it: a scroller's fine scroll, a colour cycle)

Only the digest's kinds count (chip registers and the CPU port, ROM and KERNAL entries, system
vectors); plain RAM and zero page give no feature, so placeholder addresses and a program's own
variables never match a KB entry.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

VECTORS = ((0x0300, 0x0334), (0xFFFA, 0x10000))


def kind(a: int) -> str | None:
    """The digest section an address belongs to (`registers`, `vectors`, `rom`) or None."""
    if any(s <= a < e for s, e in VECTORS):
        return "vectors"
    if a <= 1 or 0xD000 <= a < 0xE000:
        return "registers"
    if a >= 0xA000:
        return "rom"
    return None


def of_line(address: int, access: str, value: str | None = None, known: int = 0,
            bits: int = 0) -> set[str]:  # fmt: skip
    """The features of one digest line."""
    k = kind(address)
    if k is None:
        return set()
    a = f"{address:04X}"
    if k == "vectors":
        if access in ("write", "rmw"):
            return {f"V:{a}"}
        return {f"R:{a}"} if access == "read" else set()
    if k == "rom":
        if access == "call":
            return {f"C:{a}", f"X:{a}"}
        if access == "jump":
            return {f"J:{a}", f"X:{a}"}
        return {f"R:{a}"} if access == "read" else set()
    out: set[str] = set()
    if access == "read":
        out.add(f"R:{a}")
    elif access == "write":
        out.add(f"W:{a}")
        if value and value.startswith("$") and len(value) == 3:
            out.add(f"W:{a}={value.upper()}")
    elif access == "rmw":
        out.add(f"M:{a}")
        if known and known != 0xFF:
            out |= {f"M:{a}.{i}={bits >> i & 1}" for i in range(8) if known >> i & 1}
    return out


STEPPED = 3  # different values of one field that make it stepped


def of_lines(lines: Iterable[Any]) -> set[str]:
    """The features of digest lines (`digest.Line`), with the fields stepped through."""
    out: set[str] = set()
    written: dict[int, set[int]] = {}
    for ln in lines:
        out |= of_line(ln.address, ln.access, ln.value, ln.known, ln.bits)
        v = ln.value
        if ln.access == "write" and v and v.startswith("$") and len(v) == 3:
            written.setdefault(ln.address, set()).add(int(v[1:], 16))
    for a, vals in written.items():
        out |= stepped(a, vals)
    return out


def stepped(a: int, vals: set[int]) -> set[str]:
    """`S:` features: the register's fields that take STEPPED or more values among `vals`."""
    if kind(a) != "registers" or len(vals) < STEPPED:
        return set()
    from rc64 import kbdata  # noqa: PLC0415

    r = kbdata.register(a)
    if r is None:
        return set()
    out = set()
    for f in r.write:
        if f.kind == "unused":
            continue
        if len({(v & f.mask) for v in vals}) >= STEPPED:
            out.add(f"S:{a:04X}.{f.name}")
    return out


def unit(f: str) -> tuple[int, str]:
    """The piece of evidence a feature belongs to: its address and what was done there (a
    value, a bit or a field stepped is more of the same write; a call and a jump are one)."""
    code = {"X": "C", "J": "C"}.get(f[0], f[0])
    return address(f), code


def specific(f: str) -> bool:
    """The feature says what was done, not only which register was touched: a value, a bit, a
    stepped field, a ROM call or jump, a vector set."""
    return f[0] in "SCJXV" or "=" in f


def address(f: str) -> int:
    return int(f[2:6], 16)


def describe(f: str, symbol: str = "") -> str:
    """A feature in words (`$D016 SCROLX written $18`)."""
    code, a = f[0], f"${f[2:6]}" + (f" {symbol}" if symbol else "")
    rest = f[6:]
    if code == "W":
        return f"{a} written {rest[1:]}" if rest.startswith("=") else f"{a} written"
    if code == "S":
        return f"{a} field {rest[1:]} stepped through {STEPPED}+ values"
    if code == "M":
        if rest.startswith("."):
            bit, val = rest[1:].split("=")
            return f"{a} bit {bit} {'set' if val == '1' else 'cleared'} (read-modify-write)"
        return f"{a} read-modify-write"
    return {
        "R": f"{a} read",
        "V": f"{a} vector set",
        "C": f"{a} called",
        "J": f"{a} jumped to",
        "X": f"{a} called or jumped to",
    }.get(code, f)
