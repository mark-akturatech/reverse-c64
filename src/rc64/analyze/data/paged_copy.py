"""Paged pointer copies (a form of the `copy_fill` pass).

The usual way to move more than a page:

        LDX #pages          ; the pointers and Y are set from constants first
        LDY #0
    l:  LDA (p),Y
        STA (q),Y
        INY
        BNE l
        INC p+1
        INC q+1
        DEX
        BNE l
    t:  LDA (p),Y           ; an optional last part page
        STA (q),Y
        INY
        CPY #n
        BCC t               ; (or BNE)

Neither pointer has one value, so `xref` bounds neither access and the pair rule of `copy_fill`
sees nothing. The shape is exact, though: the copy is `pages * 256 + n` bytes from the
constants the block before the loop puts in the pointers.
"""

from __future__ import annotations

from typing import Any

from rc64.analyze.base import StoreView
from rc64.analyze.util import parse_hex


def _setup(dec: Any, seq: list[int]) -> tuple[dict[int, int], dict[str, int]]:
    """Cell -> constant and register -> constant at the end of a straight block."""
    cells: dict[int, int] = {}
    regs: dict[str, int] = {}
    for a in seq:
        ins = dec.at(a)
        mn, op = ins.mnemonic, int(ins.operand or 0)
        if mn in ("lda", "ldx", "ldy") and ins.mode == "imm":
            regs[mn[2]] = op
        elif mn in ("sta", "stx", "sty") and ins.mode in ("zp", "abs"):
            if mn[2] in regs:
                cells[op] = regs[mn[2]]
            else:
                cells.pop(op, None)
        elif mn in ("tay", "tax") and "a" in regs:
            regs[mn[2]] = regs["a"]
        elif mn in ("txa", "tya") and mn[1] in regs:
            regs["a"] = regs[mn[1]]
        elif mn in ("clc", "sec", "cld", "sei", "cli", "nop"):
            continue
        elif mn in ("inx", "iny", "dex", "dey"):
            r = mn[2]
            if r in regs:
                regs[r] = (regs[r] + (1 if mn[0] == "i" else -1)) & 0xFF
        elif mn in ("inc", "dec") and ins.mode in ("zp", "abs"):
            cells.pop(op, None)
        else:
            # anything else may change A, a cell or the flow: forget the registers it writes
            regs.pop("a", None)
            if mn in ("jsr", "pla", "plp", "rti", "rts"):
                regs.clear()
                cells.clear()
    return cells, regs


def _body(dec: Any, seq: list[int]) -> tuple[int, int, int, int] | None:
    """(load site, store site, p, q) when the block starts `LDA (p),Y / STA (q),Y / INY`."""
    if len(seq) < 4:
        return None
    a, b, c = (dec.at(x) for x in seq[:3])
    if (a.mnemonic, a.mode, b.mnemonic, b.mode, c.mnemonic) != ("lda", "izy", "sta", "izy", "iny"):
        return None
    return seq[0], seq[1], int(a.operand or 0), int(b.operand or 0)


def paged_copies(view: StoreView, dec: Any) -> list[dict[str, Any]]:
    blocks = {parse_hex(b.data["start"]): b for b in view.of("block")}
    preds: dict[int, list[int]] = {}
    for s, b in blocks.items():
        for d, _k in b.data.get("succ", []):
            preds.setdefault(parse_hex(d), []).append(s)

    def seq_of(s: int) -> list[int]:
        return [parse_hex(x) for x in blocks[s].data["ins"]]

    def succ(s: int, kind: str) -> int | None:
        return next((parse_hex(d) for d, k in blocks[s].data.get("succ", []) if k == kind), None)

    out: list[dict[str, Any]] = []
    for s in sorted(blocks):
        seq = seq_of(s)
        got = _body(dec, seq)
        if got is None or len(seq) != 4:
            continue
        load, store, p, q = got
        last = dec.at(seq[3])
        if last.mnemonic != "bne" or succ(s, "branch") != s:
            continue
        nxt = succ(s, "fallthrough")
        if nxt is None or nxt not in blocks:
            continue
        nseq = seq_of(nxt)
        ops = [(dec.at(x).mnemonic, dec.at(x).mode, int(dec.at(x).operand or 0)) for x in nseq]
        if (
            len(ops) != 4
            or sorted(ops[:2]) != sorted([("inc", "zp", p + 1), ("inc", "zp", q + 1)])
            or ops[2][0] != "dex"
            or ops[3][0] != "bne"
            or succ(nxt, "branch") != s
        ):
            continue
        outside = [b for b in preds.get(s, []) if b not in (s, nxt)]
        if len(outside) != 1:
            continue
        cells, regs = _setup(dec, seq_of(outside[0]))
        if regs.get("y") != 0 or not regs.get("x"):
            continue
        if not all(c in cells for c in (p, p + 1, q, q + 1)):
            continue
        src = cells[p] | cells[p + 1] << 8
        dst = cells[q] | cells[q + 1] << 8
        n = regs["x"] * 256
        sites = [load, store]
        # the part page that follows
        tail = succ(nxt, "fallthrough")
        if tail is not None and tail in blocks:
            tseq = seq_of(tail)
            tb = _body(dec, tseq)
            if tb is not None and len(tseq) == 5 and tb[2:] == (p, q):
                cpy, br = dec.at(tseq[3]), dec.at(tseq[4])
                if (
                    cpy.mnemonic == "cpy"
                    and cpy.mode == "imm"
                    and br.mnemonic in ("bcc", "bne")
                    and succ(tail, "branch") == tail
                ):
                    n += int(cpy.operand or 0)
                    sites += [tb[0], tb[1]]
        if src + n > 0x10000 or dst + n > 0x10000:
            continue
        out.append({"src": src, "dst": dst, "len": n, "form": "paged", "sites": sites})
    return out
