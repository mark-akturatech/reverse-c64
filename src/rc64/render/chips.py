"""Operands named from a place before them, by instruction: the chip register one reaches, or the
ROM entry a call lands in, and the offset from it. The analysis says
which accesses reach the chips (the xref's `io`)."""

from __future__ import annotations

from rc64 import kbdata
from rc64.analyze.data import io_view
from rc64.analyze.util import parse_hex
from rc64.cpu.decode import decode
from rc64.facts import Facts
from rc64.render import settled
from rc64.semantics.system_cells import kb_names

Named = tuple[int, str, int]  # register address, its name, the operand less that address


def operands(facts: Facts) -> dict[int, Named | None]:
    """Instruction -> the register its operand reaches; None: in the I/O area, but the KB names
    nothing there."""
    held = facts.memo.get("chip_operands")  # (the semantics it was made from, the answer)
    if held is None or held[0] is not facts.semantics:
        names = facts.labels()
        out: dict[int, Named | None] = {}
        for x in facts.of("xref"):
            if not io_view.chip_site(x.data) or x.data["mode"] not in ("abs", "abx", "aby"):
                continue
            op = parse_hex(x.data["base"])
            got = io_view.register_name(op, x.data["ranges"])
            if got is not None:
                out[parse_hex(x.data["site"])] = (got[0], names.get(got[0], got[1]), got[2])
            elif io_view.in_io(op):
                out[parse_hex(x.data["site"])] = None
        for a, (mn, mode, op) in unreached(facts).items():
            if mode in ("abs", "abx", "aby") and mn not in ("jsr", "jmp") and io_view.in_io(op):
                got = io_view.register_name(op)
                out[a] = got and (got[0], names.get(got[0], got[1]), got[2])
        for e in facts.of("edge"):  # a call into a ROM entry the KB knows, past its start
            d = e.data
            if d.get("external") and d.get("rom") and not d.get("symbol"):
                t = parse_hex(d["dst"])
                entry = kbdata.rom_entry(t)
                if entry is not None and entry[0] != t and entry[0] in names:
                    out[parse_hex(d["src"])] = (entry[0], names[entry[0]], t - entry[0])
        held = facts.memo["chip_operands"] = (facts.semantics, out)
    got_: dict[int, Named | None] = held[1]
    return got_


def unreached(facts: Facts) -> dict[int, tuple[str, str, int]]:
    """Address -> (mnemonic, mode, operand) of code no proven entry reaches, and of bytes an
    answer settled as code: it has no instruction or access records, the renderer decodes it as
    it goes. I/O is in there too."""
    held = facts.memo.get("unreached_code")
    got: dict[int, tuple[str, str, int]] = held[1] if held is not None else {}
    if held is None or held[0] is not facts.semantics:
        got = {}
        facts.memo["unreached_code"] = (facts.semantics, got)
        known = facts.ins()
        for o in facts.of("object"):
            if not o.data.get("inferred_code") and (
                o.data["class"] == "code" or settled.kind(facts.semantics, o.id, None) != "code"
            ):
                continue
            a, end = parse_hex(o.data["start"]), parse_hex(o.data["end"])
            while a < end and (i := decode(facts.image.read, a)) is not None:
                if a not in known and i.operand is not None:
                    got[a] = (i.mnemonic, i.mode, i.operand)
                a += i.length
    return got


def registers(facts: Facts) -> dict[int, str]:
    """Chip register -> the name the source gives it, where the program's own RAM beneath it has
    none (a comment's number there may mean either)."""
    beneath = {parse_hex(r.data["addr"]) for r in facts.of("label_under_io")}
    names = facts.labels()
    known = {a: n for a, n in kbdata.symbols().items() if io_view.in_io(a) and a < 0xDE00}
    known |= {a: n for a, (n, owner, _d) in kb_names().items() if owner == "vector" and a in names}
    return {a: names.get(a, n) for a, n in known.items() if a not in beneath}
