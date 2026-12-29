"""Packet lines that say the same thing with other names (run-hardening 5a.3): a tool's name, the
KB's name and the bare number of one address are one place, and a decoded register write is the same
note in the sheet's notation and as prose. The triage carries an answer over such a change, but asks
when a place that was shown as the program's memory is a chip register now: that says more."""

from __future__ import annotations

import functools
import re

from rc64.analyze.data.io_view import in_io

WORD = re.compile(r"\b([A-Za-z][A-Za-z0-9_]*)([+-]\d+)?(?![0-9A-Za-z_])")
TOOL = re.compile(r"[a-z][a-z0-9_]*_([0-9a-f]{4})$")
ZP = re.compile(r"(?:zp|ptr)_([0-9a-f]{2})(_hi)?$")
# notes the source once had and no longer needs: a move no loop makes, what the `lda #` above
# says, an index with no end
SAID = re.compile(r"(?:copies|fills) \d+ bytes (?:from|at) [^;]*|set to \$[0-9A-F]{2}"
                  r"|[AXY] from [^;]*bound unknown")  # fmt: skip
NOTE = re.compile(r"\s+// (.*)$")

# an instruction shown with its three bytes: the bytes say the operand's address, whatever name
# stands there (`copy_to_0983` is a name for the place the bytes go to, not for where it sits)
BYTES = re.compile(r"(\b[0-9A-F]{4}\s+[0-9A-F]{2} ([0-9A-F]{2}) ([0-9A-F]{2})\s+[a-z]{3}\s+\(?)"
                   r"([A-Za-z_][A-Za-z0-9_]*)(?:[+-]\d+)?(?![0-9A-Za-z_])")  # fmt: skip


@functools.cache
def kb_places() -> dict[str, int]:
    from rc64 import kbdata  # noqa: PLC0415
    from rc64.semantics.system_cells import kb_names  # noqa: PLC0415

    out = {n: a for a, (n, owner, _d) in kb_names().items() if owner == "vector"}
    out |= {n: a for a, (_e, n) in kbdata.rom_names().items()}
    out |= {n: a for a, n in kbdata.symbols().items()}
    out |= {str(r.symbol): a for a, r in kbdata.registers().items() if r.symbol}
    return {**{f"maybe_{n}": a for n, a in out.items()}, **out}


def _place(name: str) -> tuple[int, bool] | None:
    """(address, named by the KB)."""
    got = kb_places().get(name)
    if got is not None:
        return got, True
    if m := TOOL.match(name):
        return int(m.group(1), 16), False
    if m := ZP.match(name):
        return int(m.group(1), 16) + (1 if m.group(2) else 0), False
    return None


def _note(ln: str) -> str:
    from rc64.render.comments import WRITE, write_notes  # noqa: PLC0415

    m = NOTE.search(ln)
    if m is None:
        return ln
    head = ln[: m.start()]
    said, _, run = m.group(1).partition("  [")  # (what a run showed is the line's own)
    parts = [p for p in dict.fromkeys(said.split("; ")) if not SAID.fullmatch(p)]
    tail = f"  [{run}" if run else ""
    if not parts:
        return head + tail
    operand = re.split(r"[ ,+]", head.split("  ")[-1].strip().partition(" ")[2])[0]
    writes = [p for p in parts if (w := WRITE.fullmatch(p)) and w.group(1) in kb_places()]
    words = write_notes(writes, operand) if writes else []
    return "  // ".join([head, "; ".join([*words, *(p for p in parts if p not in writes)])]) + tail


def _operand(m: re.Match[str]) -> str:
    """The operand as its address; a KB name stays, it says the place is a chip register."""
    if m.group(4) in kb_places():
        return m.group(0)
    return f"{m.group(1)}${m.group(3)}{m.group(2)}"


def norm(ln: str) -> tuple[str, frozenset[int]]:
    """The line with every place as its address, and the chip addresses the KB names in it."""
    chips: set[int] = set()

    def sub(m: re.Match[str]) -> str:
        got = _place(m.group(1))
        if got is None:
            return m.group(0)
        a = got[0] + int(m.group(2) or 0)
        if got[1] and in_io(a):
            chips.add(a)
        return f"${a:04X}"

    text = WORD.sub(sub, BYTES.sub(_operand, _note(ln)))
    return " ".join(text.split()), frozenset(chips)


def same(a: list[str], b: list[str]) -> str | None:
    """`names` when the changed lines are the same places and notes under other names, `chips` when
    some of them are chip registers now and were not named so before, else None."""
    na, nb = sorted(map(norm, a)), sorted(map(norm, b))
    if [x for x, _c in na] != [x for x, _c in nb]:
        return None
    return "chips" if any(cb - ca for (_x, ca), (_y, cb) in zip(na, nb, strict=True)) else "names"


OBJECT = re.compile(r"^;     [a-z]:\$([0-9A-F]{4}) ")


def beneath_io(lines: list[str]) -> list[str]:
    """The data neighbours without the bytes beneath the I/O area: they were listed for every
    routine that reaches a chip; the packet says per register who else does now."""
    out, inside = [], False
    for ln in lines:
        if m := OBJECT.match(ln):
            inside = in_io(int(m.group(1), 16))
        if not inside:
            out.append(ln)
    return out
